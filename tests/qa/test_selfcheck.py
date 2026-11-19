"""QA: GET /api/selfcheck, the health report a user opens before an interview. It must be quick,
it must leave nothing behind, and above all it must be honest: every kind of trouble is planted
here and has to show up as a plain line, never as a pass and never as a crash."""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
from pathlib import Path

import duckdb
import pytest

from app import cases, charts, selfcheck
from app.config import settings
from tests.helpers import add_table

LINES = ["database", "folder", "import", "step", "undo", "pivot", "chart", "export", "python", "speed"]
BANNED = re.compile(
    r"\b(null|tuple|cardinality|predicate|p-value|significant|standard deviation|standard error|outlier|regex|schema|query|dataframe|node|simpson|blend"
    r"|exception|traceback|binder|catalog|parser|errno)\b",
    re.I,
)
# The self-check's own table, worked out here: rows 0..119, even rows in the first part, odd in the second;
# yes on even rows divisible by 4 and on odd rows with i % 20 == 1.
FIRST_YES = sum(1 for i in range(0, 120, 2) if i % 4 == 0)
SECOND_YES = sum(1 for i in range(1, 120, 2) if i % 20 == 1)


def by_id(report: dict) -> dict[str, dict]:
    return {line["id"]: line for line in report["lines"]}


def plain(report: dict) -> None:
    for line in report["lines"]:
        assert line["verdict"] and not BANNED.search(line["verdict"]) and not BANNED.search(line["title"]), line
        assert line["verdict"][0].isupper() and line["verdict"].endswith("."), line["verdict"]
    assert not BANNED.search(report["verdict"])


def test_the_report_is_complete_true_and_quick(client, data_dir):
    started = time.monotonic()
    answer = client.get("/api/selfcheck")
    seconds = time.monotonic() - started
    assert answer.status_code == 200
    report = answer.json()
    assert set(report) == {"ok", "verdict", "ms", "version", "checked_at", "database", "data", "lines"}
    assert [line["id"] for line in report["lines"]] == LINES
    assert all(set(line) == {"id", "title", "status", "ok", "verdict", "ms"} for line in report["lines"])
    assert [line["status"] for line in report["lines"]] == ["ok"] * len(LINES), [line["verdict"] for line in report["lines"] if line["status"] != "ok"]
    assert report["ok"] is True and report["verdict"] == "Ready: all 10 checks passed."
    assert seconds < 5 and report["ms"] < 5000 and sum(line["ms"] for line in report["lines"][:-1]) <= report["ms"] + 5
    assert report["lines"][-1]["ms"] == report["ms"]
    plain(report)
    # the settings in force are read back from the database, and they are the ones asked for
    database = report["database"]
    assert database["version"] == duckdb.__version__ == "1.5.6"
    assert database["threads"] == settings.THREADS and database["time_zone"] == "UTC"
    assert database["add_ons"] == {"install": False, "load": False, "loaded": 0}
    con = duckdb.connect(config={"memory_limit": settings.MEMORY})
    assert database["memory"] == con.execute("SELECT current_setting('memory_limit')").fetchone()[0]
    assert report["data"] == {"folder": str(data_dir), "writable": True, "free_bytes": report["data"]["free_bytes"]}
    assert abs(report["data"]["free_bytes"] - shutil.disk_usage(data_dir).free) < 1 << 30
    lines = by_id(report)
    assert f"DuckDB {duckdb.__version__}" in lines["database"]["verdict"] and str(data_dir) in lines["folder"]["verdict"]
    # the app ships no data: no line builds anything from files of its own
    assert not any("practice" in line["id"] or "practice" in line["title"].lower() for line in report["lines"])
    assert (FIRST_YES, SECOND_YES) == (30, 6)
    assert lines["pivot"]["verdict"] == f"A pivot table gave the counts worked out by hand: Alpha {FIRST_YES} yes, Beta {SECOND_YES} yes."
    assert lines["chart"]["verdict"].endswith(f"Alpha {FIRST_YES}, Beta {SECOND_YES}.")
    assert lines["export"]["verdict"].endswith(f": {FIRST_YES} rows, 5 columns.")
    # the Python round trip: a filter changed in code keeps the second part's 6 rows, reset gives the first part's 30 back
    assert lines["python"]["verdict"] == (
        f"A filter step changed in Python kept the {SECOND_YES} rows worked out by hand; reset to its form, it gave its {FIRST_YES} rows back.")


def test_nothing_is_left_behind_and_no_eda_is_touched(client, data_dir):
    cid = client.post("/api/cases", json={"name": "Mine"}).json()["case"]["id"]
    add_table(cases.get(cid), "shipments", ["id", "units"], [["S1", "5"], ["S2", "7"]])
    before = client.get(f"/api/cases/{cid}/state").json()
    listed = client.get("/api/cases").json()
    stale = data_dir / selfcheck.FOLDER / "c_deadbeef"  # what a check that was cut off would leave
    stale.mkdir(parents=True)
    (stale / "case.json").write_text("{}")
    assert client.get("/api/selfcheck").json()["ok"] is True
    assert not (data_dir / selfcheck.FOLDER).exists()
    assert sorted(path.name for path in data_dir.iterdir()) == ["cases"] and [path.name for path in (data_dir / "cases").iterdir()] == [cid]
    assert client.get("/api/cases").json() == listed
    assert client.get(f"/api/cases/{cid}/state").json() == before
    assert not list(data_dir.glob(".selfcheck-*"))


def test_the_check_reads_no_file_of_the_installation(client, monkeypatch, tmp_path):
    """The app ships no data: the self-check makes its table in code, so an installation folder with
    nothing in it beside the app passes the same."""
    monkeypatch.setattr("app.config.REPO_ROOT", tmp_path / "empty")
    report = client.get("/api/selfcheck").json()
    assert report["ok"] is True and report["verdict"] == "Ready: all 10 checks passed."
    assert not hasattr(selfcheck, "SAMPLE") and not hasattr(cases, "create_sample")
    assert selfcheck.TINY_COLUMNS == ["item", "part", "flag", "day", "amount"]


def test_a_chart_with_wrong_numbers_fails_its_line(client, monkeypatch):
    real = charts.chart_data

    def off_by_one(case, spec, lane=None, at=None):
        data = real(case, spec, lane, at)
        data["series"][0]["values"][0] += 1
        return data

    monkeypatch.setattr(charts, "chart_data", off_by_one)
    report = client.get("/api/selfcheck").json()
    lines = by_id(report)
    assert report["ok"] is False and lines["chart"]["status"] == "fail"
    assert lines["chart"]["verdict"].startswith("A bar chart of the test table shows other numbers than the ones worked out by hand")
    assert lines["export"]["status"] == "skipped" and lines["python"]["status"] == "skipped"


def test_a_python_step_that_is_not_reset_fails_its_line(client, monkeypatch):
    monkeypatch.setattr(selfcheck.codegen, "reset_step", lambda case, nid, sid: None)
    report = client.get("/api/selfcheck").json()
    line = by_id(report)["python"]
    assert report["ok"] is False and line["status"] == "fail"
    assert line["verdict"] == "Reset to form should give the filter and its 30 rows back; the table has 6."
    plain(report)


def test_a_crash_inside_a_line_is_reported_in_plain_words(client, monkeypatch, caplog):
    def broken(case, nid, spec, at=None, limit=None, lane=None):
        raise duckdb.BinderException('Binder Error: Referenced column "flag" not found in FROM clause!')

    monkeypatch.setattr(selfcheck.rows, "pivot_at", broken)
    report = client.get("/api/selfcheck").json()
    lines = by_id(report)
    assert report["ok"] is False
    assert lines["pivot"]["status"] == "fail"
    assert lines["pivot"]["verdict"] == "It did not work, for a reason that is written to the log of the app."
    assert [lines[name]["status"] for name in ("chart", "export", "python")] == ["skipped"] * 3
    assert "Binder" not in json.dumps(report) and "Binder Error" in caplog.text  # the reason is in the log, not on screen
    plain(report)


def test_a_data_folder_that_cannot_be_written_fails_and_skips_the_rest(client, tmp_path, monkeypatch):
    blocker = tmp_path / "a-file"
    blocker.write_text("not a folder")
    monkeypatch.setattr(settings, "DATA_DIR", blocker / "data")
    report = client.get("/api/selfcheck").json()
    lines = by_id(report)
    assert report["ok"] is False and report["data"]["writable"] is False and report["data"]["free_bytes"] is None
    assert lines["folder"]["status"] == "fail" and "cannot be written to, so no work can be saved" in lines["folder"]["verdict"]
    skipped = [line for line in report["lines"] if line["status"] == "skipped"]
    assert [line["id"] for line in skipped] == LINES[2:-1]
    assert {line["verdict"] for line in skipped} == {"Not run: the data folder cannot be written to."}
    assert lines["database"]["status"] == "ok" and report["verdict"].startswith("Not ready: 1 of 10 checks failed.")
    plain(report)


def test_little_free_space_is_a_remark_not_a_failure(client, monkeypatch):
    usage = shutil.disk_usage(settings.DATA_DIR.parent)
    monkeypatch.setattr(selfcheck.shutil, "disk_usage", lambda path: usage._replace(free=300 << 20))
    report = client.get("/api/selfcheck").json()
    line = by_id(report)["folder"]
    assert report["ok"] is True and line["status"] == "warn" and line["ok"] is True
    assert "only 300 MB are free" in line["verdict"] and report["verdict"] == "Ready, with 1 remark to read."


def test_a_slow_check_says_so(client, monkeypatch):
    monkeypatch.setattr(selfcheck, "LIMIT_S", 0.0)
    report = client.get("/api/selfcheck").json()
    line = by_id(report)["speed"]
    assert report["ok"] is True and line["status"] == "warn" and "it should take less than 0" in line["verdict"]


def test_wrong_database_settings_fail_the_first_line(client, monkeypatch):
    real = selfcheck._database
    monkeypatch.setattr(selfcheck, "_database", lambda: {**real(), "time_zone": "America/Chicago"})
    report = client.get("/api/selfcheck").json()
    assert report["ok"] is False and by_id(report)["database"]["verdict"] == (
        "The database keeps time in America/Chicago instead of UTC, so dates could shift by a day."
    )
    monkeypatch.setattr(selfcheck, "_database", lambda: {**real(), "add_ons": {"install": True, "load": False, "loaded": 0}})
    assert "fetch add-ons from the internet" in by_id(client.get("/api/selfcheck").json())["database"]["verdict"]


def test_two_checks_at_once_both_pass(client, data_dir):
    reports: list[dict] = []
    workers = [threading.Thread(target=lambda: reports.append(selfcheck.run())) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(30)
    assert [report["ok"] for report in reports] == [True, True] and not (data_dir / selfcheck.FOLDER).exists()


def test_the_report_in_a_terminal(data_dir, capsys):
    from tools import selfcheck as tool

    assert tool.main() == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0].startswith("Auger ") and printed[-1] == "Ready: all 10 checks passed." and len(printed) == 12
    assert all(line.startswith("ok ") for line in printed[1:-1])
    failing = {"version": "0", "checked_at": "now", "verdict": "Not ready.", "lines": [
        {"id": "folder", "title": "Data folder", "status": "fail", "verdict": "No.", "ms": 1200},
        {"id": "speed", "title": "Speed", "status": "warn", "verdict": "Slow.", "ms": 7},
        {"id": "undo", "title": "Undo", "status": "skipped", "verdict": "Not run.", "ms": 0},
    ]}  # fmt: skip
    assert selfcheck.as_text(failing).splitlines()[1:] == [
        "FAILED  Data folder: No. (1,200 ms)", "remark  Speed: Slow. (7 ms)", "skipped Undo: Not run. (0 ms)", "Not ready.",
    ]  # fmt: skip
