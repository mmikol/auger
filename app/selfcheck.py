"""The self-check (GET /api/selfcheck): a quick, honest health report to open before an interview.

    run() -> {"ok", "verdict", "ms", "version", "checked_at", "database", "data", "lines"}

    ok        False as soon as one line failed
    verdict   one plain sentence for the whole report
    ms        how long the whole check took (it is meant to stay under LIMIT_S seconds)
    database  {"version", "threads", "memory", "time_zone", "temporary_files", "add_ons"}: the
              settings in force, read back from a connection opened the way every case opens one
    data      {"folder", "writable", "free_bytes"}
    lines     [{"id", "title", "status": "ok" | "warn" | "fail" | "skipped", "ok", "verdict", "ms"}]
              in the order they ran; "ok" is False only for "fail"

The lines: database, folder, then a round trip on a tiny throwaway EDA made in code, whose numbers
are known by heart - import, a step, undo, a pivot table and a chart read at a node of the
pipeline, the table saved as a file, a step written as Python, changed, saved and reset to its
form - and last the time it all took. The app ships no data of its own: nothing here reads a file.

The EDA is made in DATA_DIR/selfcheck, outside the folder the list of EDAs reads, and is
removed again whatever happens; what an earlier check left behind (the app was stopped half-way)
is removed first. One check runs at a time. A line that fails never stops the report: its verdict
says in plain words what did not work, and the technical reason goes to the log.
"""

from __future__ import annotations

import csv
import io
import logging
import secrets
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable

import duckdb

from app import __version__, charts, codegen, engine, exports, ingest, rows, steps
from app.case import Case, now
from app.config import settings
from app.errors import UserError
from app.sqlutil import connect

log = logging.getLogger("auger.selfcheck")

LIMIT_S = 5.0  # the whole check should take less than this
LOW_SPACE = 1 << 30  # less free space than this in the data folder is worth a warning
FOLDER = "selfcheck"  # under DATA_DIR: where the throwaway cases live while a check runs
# The throwaway table, made in code with neutral names: half its rows in part Alpha, half in part Beta;
# the yes / no column `flag` is yes on 30 of the 60 Alpha rows and on 6 of the 60 Beta rows.
TINY_COLUMNS = ["item", "part", "flag", "day", "amount"]
TINY_ROWS = 120
FIRST, SECOND = "Alpha", "Beta"
IS_FLAGGED = {"col": "flag", "op": "=", "value": True}
TINY_PIVOT = {"rows": [{"col": "part"}], "across": {"col": "flag"}, "values": [{"agg": "count"}]}
TINY_CHART = {"plain": True, "type": "bar", "node": "n1", "x": {"col": "part"}, "measures": [{"kind": "agg", "agg": "count", "name": "Rows"}]}

_one_at_a_time = threading.Lock()


class _Failed(Exception):
    """A line found something wrong; the message is its verdict."""


class _Warned(Exception):
    """A line passed with a remark; the message is its verdict."""


def _line(lines: list[dict], line_id: str, title: str, work: Callable[[], str]) -> bool:
    """Run one line and add it to the report. `work` returns the verdict of a pass, or raises
    _Failed / _Warned with theirs. True when the line did not fail."""
    started = time.perf_counter()
    status = "ok"
    try:
        verdict = work()
    except _Warned as remark:
        status, verdict = "warn", str(remark)
    except _Failed as failure:
        status, verdict = "fail", str(failure)
    except UserError as refused:
        status, verdict = "fail", f"It did not work. {refused.sentence()}"
    except Exception:  # noqa: BLE001 - the report must be given whatever breaks
        log.exception("self-check line %s failed", line_id)
        status, verdict = "fail", "It did not work, for a reason that is written to the log of the app."
    lines.append({"id": line_id, "title": title, "status": status, "ok": status != "fail", "verdict": verdict,
                  "ms": round(1000 * (time.perf_counter() - started))})  # fmt: skip
    return status != "fail"


def _skip(lines: list[dict], line_id: str, title: str, why: str) -> None:
    lines.append({"id": line_id, "title": title, "status": "skipped", "ok": True, "verdict": f"Not run: {why}", "ms": 0})


def _size(count: int) -> str:
    return f"{count / (1 << 30):,.1f} GB" if count >= 1 << 30 else f"{count / (1 << 20):,.0f} MB"


# ---------------------------------------------------------------- the database and the folder


def _database() -> dict:
    """The settings in force on a connection opened the way every case opens one."""
    con = connect()
    try:
        asked = ("threads", "memory_limit", "TimeZone", "temp_directory", "autoinstall_known_extensions", "autoload_known_extensions")
        threads, memory, zone, temporary, install, load = (con.execute("SELECT current_setting(?)", [name]).fetchone()[0] for name in asked)
        loaded = con.execute("SELECT count(*) FROM duckdb_extensions() WHERE loaded AND install_mode IS DISTINCT FROM 'STATICALLY_LINKED'").fetchone()[0]
    finally:
        con.close()
    return {
        "version": duckdb.__version__, "threads": int(threads), "memory": str(memory), "time_zone": str(zone),
        "temporary_files": str(temporary or ""), "add_ons": {"install": bool(install), "load": bool(load), "loaded": int(loaded)},
    }  # fmt: skip


def _database_verdict(found: dict) -> str:
    add_ons = found["add_ons"]
    if found["threads"] != settings.THREADS:
        raise _Failed(f"The database uses {found['threads']} processor cores where the settings ask for {settings.THREADS}.")
    if found["time_zone"] != "UTC":
        raise _Failed(f"The database keeps time in {found['time_zone']} instead of UTC, so dates could shift by a day.")
    if add_ons["install"] or add_ons["load"] or add_ons["loaded"]:
        raise _Failed("The database is allowed to fetch add-ons from the internet. It must work without a connection.")
    return (
        f"DuckDB {found['version']} using up to {found['threads']} processor cores and {found['memory']} of memory, "
        "time kept in UTC, nothing fetched from the internet."
    )


def _folder() -> dict:
    """Whether the data folder can be written to, and how much room it has."""
    folder = settings.DATA_DIR
    found = {"folder": str(folder), "writable": False, "free_bytes": None}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        probe = folder / f".selfcheck-{secrets.token_hex(4)}"
        probe.write_text("auger", encoding="utf-8")
        found["writable"] = probe.read_text(encoding="utf-8") == "auger"
        probe.unlink()
        found["free_bytes"] = shutil.disk_usage(folder).free
    except OSError:
        log.exception("the data folder %s cannot be used", folder)
    return found


def _folder_verdict(found: dict) -> str:
    if not found["writable"]:
        raise _Failed(f"The data folder {found['folder']} cannot be written to, so no work can be saved. Check the folder and its permissions.")
    free = found["free_bytes"]
    if free is not None and free < LOW_SPACE:
        raise _Warned(f"The data folder {found['folder']} can be written to, but only {_size(free)} are free. Make room before loading large files.")
    return f"The data folder {found['folder']} can be written to; {_size(free)} free."


# ---------------------------------------------------------------- the round trip


def _rows(case: Case, nid: str) -> int | None:
    return engine.statuses(case)[nid]["rows"]


def _tiny_file() -> bytes:
    lines = [",".join(TINY_COLUMNS)]
    for i in range(TINY_ROWS):
        first = i % 2 == 0
        flagged = i % 4 == 0 if first else i % 20 == 1
        lines.append(f"R{i:03d},{FIRST if first else SECOND},{'yes' if flagged else 'no'},2026-03-{1 + i % 28:02d},{10 + i}")
    return ("\n".join(lines) + "\n").encode()


def _import(case: Case) -> str:
    added = ingest.add_files(case, [("selfcheck.csv", io.BytesIO(_tiny_file()))])
    if added["failed"] or added["added"] != ["n1"]:
        raise _Failed("A small test file could not be added as a table.")
    kinds = {column["name"]: column["family"] for column in engine.columns(case, "n1")}
    if _rows(case, "n1") != TINY_ROWS or kinds != dict(zip(TINY_COLUMNS, ("text", "text", "bool", "date", "int"))):
        raise _Failed(f"A test file of {TINY_ROWS} rows and 5 columns was not read as written.")
    return f"A test file was read: {TINY_ROWS} rows, with its yes / no, date and number columns recognised."


def _step(case: Case) -> str:
    steps.add_step(case, "n1", "filter", {"where": {"col": "part", "op": "=", "value": FIRST}})
    kept = _rows(case, "n1")
    if kept != TINY_ROWS // 2:
        raise _Failed(f"A filter that should keep {TINY_ROWS // 2} rows kept {kept}.")
    return f"A filter step kept the {kept} rows it should."


def _undo(case: Case) -> str:
    case.undo()
    back = _rows(case, "n1")
    if back != TINY_ROWS or case.recipe["nodes"]["n1"]["steps"] and case.recipe["nodes"]["n1"]["steps"][-1]["op"] == "filter":
        raise _Failed(f"Undo should bring back all {TINY_ROWS} rows; the table has {back}.")
    return f"Undo brought back all {back} rows."


def _pivot(case: Case) -> str:
    found = rows.pivot_at(case, "n1", TINY_PIVOT)
    flagged = {row[1]: row[1 + found["across"]["keys"].index(True) + 1] for row in found["rows"]}
    if flagged != {FIRST: TINY_ROWS // 4, SECOND: TINY_ROWS // 20}:
        raise _Failed(f"A pivot table of the test table gave other counts than the ones worked out by hand ({FIRST} 30 yes, {SECOND} 6 yes).")
    return f"A pivot table gave the counts worked out by hand: {FIRST} 30 yes, {SECOND} 6 yes."


def _chart(case: Case) -> str:
    steps.add_step(case, "n1", "filter", {"where": IS_FLAGGED, "mode": "keep"})
    board = steps.add_step(case, "n1", "view", {"type": "chart"})
    steps.add_step(case, "n1", "filter", {"where": {"col": "part", "op": "=", "value": FIRST}, "mode": "keep"})
    data = charts.chart_data(case, TINY_CHART, at=board)
    bars = dict(zip((cat["label"] for cat in data["cats"]), data["series"][0]["values"]))
    if bars != {FIRST: TINY_ROWS // 4, SECOND: TINY_ROWS // 20}:
        raise _Failed(f"A bar chart of the test table shows other numbers than the ones worked out by hand ({FIRST} 30, {SECOND} 6).")
    return f"A chart view shows the rows as they reach it, with the numbers worked out by hand: {FIRST} 30, {SECOND} 6."


def _export(case: Case) -> str:
    made = exports.export(case, "n1", "csv")
    try:
        with open(made.path, newline="", encoding="utf-8-sig") as file:
            header, *lines = list(csv.reader(file))
    finally:
        made.path.unlink(missing_ok=True)
        for folder in (made.path.parent, made.path.parent.parent):  # the folders the file was written in, when nothing else is in them
            if not any(folder.iterdir()):
                folder.rmdir()
    if header != TINY_COLUMNS or len(lines) != TINY_ROWS // 4 or {line[1] for line in lines} != {FIRST}:
        raise _Failed("The test table saved as a CSV file does not read back as the table after its last step.")
    return f"The table was saved as a CSV file and reads back as it is after its last step: {len(lines)} rows, 5 columns."


def _python(case: Case) -> str:
    """The last filter written as Python (the Map view's code), changed, saved as a Python step, then reset to its form."""
    sid = case.recipe["nodes"]["n1"]["steps"][-1]["id"]
    code, before = codegen.step_code(case, "n1", sid)["code"], engine.statuses(case)["n1"]["hash"]
    quoted = next((f"{mark}{FIRST}{mark}" for mark in ('"', "'") if f"{mark}{FIRST}{mark}" in code), None)  # pandas writes "x", SQL 'x'
    if quoted is None:
        raise _Failed("The code of a filter step does not hold the value the filter keeps.")
    codegen.edit_step(case, "n1", sid, code.replace(quoted, quoted.replace(FIRST, SECOND)))
    edited, kept = case.recipe["nodes"]["n1"]["steps"][-1], _rows(case, "n1")
    if edited["op"] != "python" or kept != TINY_ROWS // 20:
        raise _Failed(f"A filter changed in Python to keep part {SECOND} should keep {TINY_ROWS // 20} rows; it kept {kept}.")
    codegen.reset_step(case, "n1", sid)
    back = _rows(case, "n1")
    if case.recipe["nodes"]["n1"]["steps"][-1]["op"] != "filter" or back != TINY_ROWS // 4 or engine.statuses(case)["n1"]["hash"] != before:
        raise _Failed(f"Reset to form should give the filter and its {TINY_ROWS // 4} rows back; the table has {back}.")
    return f"A filter step changed in Python kept the {kept} rows worked out by hand; reset to its form, it gave its {back} rows back."


# ---------------------------------------------------------------- the report


def _throwaway(scratch: Path, name: str) -> Case:
    return Case.create(scratch / f"c_{secrets.token_hex(4)}", name)


def _with_case(lines: list[dict], scratch: Path, name: str, planned: list[tuple[str, str, Callable[[Case], str]]]) -> None:
    """Run the lines of one throwaway case in order; after a failure the rest are skipped, since
    each builds on the one before."""
    case: Case | None = None
    try:
        case = _throwaway(scratch, name)
    except Exception:  # noqa: BLE001
        log.exception("self-check: no throwaway case could be made")
    usable = case is not None
    for line_id, title, work in planned:
        if usable:
            usable = _line(lines, line_id, title, lambda work=work: work(case))
        else:
            _skip(lines, line_id, title, "an earlier line of this check did not work.")
    if case is not None:
        case.close()


def run() -> dict:
    """The whole report (see the module docstring)."""
    with _one_at_a_time:
        started = time.perf_counter()
        lines: list[dict] = []
        database: dict = {}
        data = _folder()

        def read_database() -> str:
            database.update(_database())
            return _database_verdict(database)

        _line(lines, "database", "Database", read_database)
        writable = _line(lines, "folder", "Data folder", lambda: _folder_verdict(data))
        round_trip = [
            ("import", "Round trip: add a file", _import),
            ("step", "Round trip: a step", _step),
            ("undo", "Round trip: undo", _undo),
            ("pivot", "Round trip: a pivot table", _pivot),
            ("chart", "Round trip: a chart", _chart),
            ("export", "Round trip: a file", _export),
            ("python", "Round trip: Python", _python),
        ]
        scratch = settings.DATA_DIR / FOLDER
        if not writable:
            for line_id, title, _ in round_trip:
                _skip(lines, line_id, title, "the data folder cannot be written to.")
        else:
            shutil.rmtree(scratch, ignore_errors=True)  # what a check that was cut off left behind
            try:
                _with_case(lines, scratch, "Self-check", round_trip)
            finally:
                shutil.rmtree(scratch, ignore_errors=True)
        seconds = time.perf_counter() - started

        def speed() -> str:
            if seconds > LIMIT_S:
                raise _Warned(f"Everything above took {seconds:.1f} seconds; it should take less than {LIMIT_S:.0f}. This computer is busy or slow right now.")
            return f"Everything above took {seconds:.1f} seconds."

        _line(lines, "speed", "Speed", speed)
        lines[-1]["ms"] = round(1000 * seconds)
        failed = [line for line in lines if line["status"] == "fail"]
        remarks = [line for line in lines if line["status"] in ("warn", "skipped")]
        if failed:
            verdict = f"Not ready: {len(failed)} of {len(lines)} checks failed. Read the lines marked as failed."
        elif remarks:
            verdict = f"Ready, with {len(remarks)} {'remark' if len(remarks) == 1 else 'remarks'} to read."
        else:
            verdict = f"Ready: all {len(lines)} checks passed."
        return {
            "ok": not failed, "verdict": verdict, "ms": round(1000 * seconds), "version": __version__, "checked_at": now(),
            "database": database, "data": data, "lines": lines,
        }  # fmt: skip


def as_text(report: dict[str, Any]) -> str:
    """The report as plain lines, for a terminal (`python -m tools.selfcheck`)."""
    marks = {"ok": "ok     ", "warn": "remark ", "fail": "FAILED ", "skipped": "skipped"}
    body = [f"{marks[line['status']]} {line['title']}: {line['verdict']} ({line['ms']:,} ms)" for line in report["lines"]]
    return "\n".join([f"Auger {report['version']} self-check, {report['checked_at']}", *body, report["verdict"]])
