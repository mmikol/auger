"""Python nodes: the step "python" and the kind of table "python" (SPEC 21).

The code of a node defines `node`: `def node(df): ... return df` for a step, one argument per
input for a table. It never runs in the server: every run is a process of its own (`app/pyworker.py`,
the same interpreter), which gets the input tables as Arrow files in a temporary folder and
writes its answer there. It is stopped after `settings.PY_SECONDS` seconds of wall-clock time and
when it holds more than `settings.PY_MB` megabytes (the worker watches itself, and on Linux the
server weighs it too).

A run is stored as the table `x.py_<key>` and found again by its key: the code, and what it was
run on (the SQL of the table up to the step, whose inputs are named by their content hashes). So
the same code on the same rows never runs twice, undo and redo cost nothing, and a change further
up the path runs it again. What it printed is kept with it (`x.pymeta`). A run that failed is
remembered for as long as the app runs, and is not tried again until the code or its input changes.

Public API:

    OP, KIND                                   "python", both
    check_code(code) -> code                   UserError for code that does not parse or defines no `node`
    table_of(case, cur, node, step, source_sql) -> "x.py_<key>"
                                               for the engine: the table that holds what the step's code makes of
                                               the rows `source_sql` selects, run now when it is not stored
                                               (UserError code "python_error" with "line" and "printed" when the
                                               code fails). The engine compiles the step with that table as the
                                               relation it reads: the SQL of a python step is `SELECT *` of it
    kind_sql(node, NodeCtx) -> SELECT          the base SQL of a python table, run the same way
    clean_kind(recipe, inputs, params)         the checked settings of a python table
    title(code) -> str                         the first comment of the code, for the step's sentence
    dry_run(case, nid, code, at=None, step_id=None, limit=ROWS) -> dict
                                               runs code on a table as it stands at a step, saving nothing:
                                               {"ok", "columns", "rows", "total", "printed", "error", "line", "seconds"}
    outcomes(case, nid) -> {step id | "base": {"printed", "error", "line"}}   how the python nodes of a table went
    run(code, inputs, folder, files=None) -> Outcome    one run of the worker over the Arrow files `inputs` in `folder`
    answer(cur, folder)                        with ... as select: the answer of that run, as a SELECT
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path
from typing import Any, Iterator

import duckdb
import orjson

from app.case import Case
from app.config import limit_said, limits, settings
from app.errors import UserError
from app.memory import batch_rows, relieve
from app.ops_base import StepCtx, _op, _words
from app.sqlutil import HIDDEN, ORD, RID, cells, check_new_name, columns_of, norm, qi, shorten

OP = KIND = "python"
VERSION = 1  # raise when the way code is run or its answer is stored changes: it retires every stored run
CODE_MAX = limits.CODE_CHARS  # characters of code typed into one node (AUGER_CODE_CHARS); generated code is never refused
TABLES_KEPT = limits.PY_RUNS_KEPT  # stored runs kept; beyond that the least recently used are dropped (AUGER_PY_RUNS_KEPT)
FAILURES_KEPT = limits.PY_FAILURES_KEPT  # AUGER_PY_FAILURES_KEPT
ROWS = limits.CODE_RUN_ROWS  # rows a dry run hands back (AUGER_CODE_RUN_ROWS)
ROWS_MAX = limits.CODE_RUN_ROWS_MAX  # AUGER_CODE_RUN_ROWS_MAX
WORKER = Path(__file__).with_name("pyworker.py")
_POLL_S = 0.02  # how often the server looks whether the worker has ended
_WEIGH_S = 0.2  # how often it weighs the worker
_STORED = re.compile(r"x\.py_([0-9a-f]{16})")
_answers = count(1)  # names for the answers being read, one each


@dataclass
class Outcome:
    """How one run of the worker went."""

    ok: bool
    error: str | None = None
    line: int | None = None
    printed: list[str] = field(default_factory=list)
    seconds: float = 0.0
    rows: int | None = None


# ---------------------------------------------------------------- the code


def check_code(code: Any, typed: bool = False) -> str:
    """The code of a node, read without running it: it must parse and define a function `node`.
    `typed`: the code comes from the user (saved or tried out now, and not the app's own generated
    code), so it is held to CODE_MAX; code already in the recipe is not, so a lower setting never
    breaks an EDA."""
    if not isinstance(code, str) or not code.strip():
        raise UserError("Write the code.", "Start it with: def node(df):")
    if typed and len(code) > CODE_MAX:
        raise UserError(f"The code has {len(code):,} characters; code typed into one node may have {limit_said('CODE_CHARS', CODE_MAX)}.")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise python_error(f"SyntaxError: {exc.msg}", exc.lineno, []) from None
    except (ValueError, RecursionError):
        raise UserError("The code cannot be read as Python.") from None
    if not any(isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == "node" for item in tree.body):
        raise UserError("The code needs to start with: def node(df):")
    return code


def python_error(message: str, line: int | None, printed: list[str]) -> UserError:
    """What a failed run is told to the user as: one line, with the line of their code."""
    where = f"Line {line}: " if line else ""
    return UserError(f"The Python code did not run. {where}{message}", code="python_error", line=line, printed=printed, detail=message)


def title(code: Any) -> str:
    """The first comment of the code (what it says it does), or "" when it has none."""
    for line in str(code or "").splitlines():
        text = line.strip()
        if text.startswith("#") and text.lstrip("# ").strip():
            return shorten(text.lstrip("# ").strip(), 80)
    return ""


@_op(OP)
def _python(p: dict, ctx: StepCtx) -> str:
    """The SQL of a python step is the table its code made: the engine runs the code on the
    relation the step reads (`table_of`) and hands that table over as `ctx.src`. Compiled
    anywhere else, the step only has its code checked and passes the table on as it is."""
    check_code(p.get("code"))
    return f"SELECT * FROM {ctx.src}"


@_words(OP)
def _say_python(p: dict) -> str:
    said = title(p.get("code"))
    return f"Python: {said}" if said else "Python"


# ---------------------------------------------------------------- one run of the worker


def _weight_mb(pid: int) -> float | None:
    """The memory a process holds, in megabytes, where the computer says (Linux, so the container);
    None elsewhere, where the worker's own watch is the one that counts (`pyworker.watch_memory`)."""
    try:
        with open(f"/proc/{pid}/statm", encoding="ascii") as file:
            return int(file.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6
    except (OSError, ValueError, IndexError):
        return None


def _end(process: subprocess.Popen) -> None:
    """Stop the worker and whatever it started."""
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (OSError, AttributeError):
        process.kill()
    process.wait()


def run(code: str, inputs: list[str], folder: Path, files: dict[str, str] | None = None, sample_rows: int | None = None) -> Outcome:
    """Run `code` in a process of its own over the Arrow files `inputs` (names in `folder`).
    The answer, when there is one, is `folder / "out.arrow"` (read it with `answer`). `sample_rows`:
    `read_cells` keeps that many rows of a file (the check of a script's reading code)."""
    seconds, megabytes = settings.PY_SECONDS, settings.PY_MB
    job = {
        "code": code, "inputs": inputs, "threads": min(2, settings.THREADS), "memory_mb": megabytes, "files": files or {},
        "printed_lines": limits.PY_PRINTED_LINES, "printed_width": limits.PY_PRINTED_WIDTH, "sample_rows": sample_rows,
        "columns_max": getattr(limits, "FILE_COLUMNS", None),
    }  # fmt: skip
    (folder / "job.json").write_bytes(orjson.dumps(job))
    env = {key: value for key, value in os.environ.items() if key in ("PATH", "LANG", "LC_ALL", "SYSTEMROOT", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS")}
    env.update(HOME=str(folder), TMPDIR=str(folder), PYTHONDONTWRITEBYTECODE="1", MPLBACKEND="Agg")
    started = time.monotonic()
    process = subprocess.Popen(  # noqa: S603 - our own interpreter and our own worker
        [sys.executable, "-I", str(WORKER), str(folder)],
        cwd=folder, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True,
    )  # fmt: skip
    stopped, weighed = None, started
    try:
        while process.poll() is None:
            now = time.monotonic()
            if now - started > seconds:
                stopped = f"It ran longer than {seconds:,} second{'' if seconds == 1 else 's'} (AUGER_PY_SECONDS) and was stopped."
            elif now - weighed >= _WEIGH_S:
                weighed, weight = now, _weight_mb(process.pid)
                if weight is not None and weight > megabytes:
                    stopped = f"It used more than {megabytes:,} MB of memory (AUGER_PY_MB) and was stopped."
            if stopped:
                break
            time.sleep(_POLL_S)
    finally:
        if process.poll() is None:
            _end(process)
    took = round(time.monotonic() - started, 3)
    if stopped:
        return Outcome(False, stopped, seconds=took)
    try:
        said = orjson.loads((folder / "result.json").read_bytes())
    except (OSError, orjson.JSONDecodeError):
        return Outcome(False, "It ended without an answer; it may have run out of memory.", seconds=took)
    return Outcome(bool(said.get("ok")), said.get("error"), said.get("line"), list(said.get("printed") or []), took, said.get("rows"))


# ---------------------------------------------------------------- stored runs


@dataclass
class _Memory:
    """What is known of the stored runs of one case in this process."""

    stored: dict[str, dict] = field(default_factory=dict)  # key -> {"printed", "rows", "seconds"}
    used: dict[str, float] = field(default_factory=dict)
    failed: dict[str, tuple[str, int | None, list[str]]] = field(default_factory=dict)


def _name(key: str) -> str:
    return f"x.py_{key[:16]}"


def _memory(case: Case, cur: duckdb.DuckDBPyConnection) -> _Memory:
    """The stored runs of a case; on first use in this process, what an earlier run of the app
    left is read back and tables without a record are dropped."""
    memory = case.memo.get("python")
    if memory is None:
        cur.execute("CREATE SCHEMA IF NOT EXISTS x")
        cur.execute("CREATE TABLE IF NOT EXISTS x.pymeta (key VARCHAR PRIMARY KEY, info VARCHAR)")
        memory = _Memory()
        there = {name for (name,) in cur.execute("SELECT table_name FROM duckdb_tables() WHERE schema_name = 'x' AND starts_with(table_name, 'py_')").fetchall()}
        for key, info in cur.execute("SELECT key, info FROM x.pymeta").fetchall():
            if _name(key)[2:] in there:
                memory.stored[key] = orjson.loads(info)
            else:
                cur.execute("DELETE FROM x.pymeta WHERE key = ?", [key])
        known = {_name(key)[2:] for key in memory.stored}
        for name in there - known:
            cur.execute(f"DROP TABLE IF EXISTS x.{qi(name)}")
        case.memo["python"] = memory
    return memory


def _key(*parts: Any) -> str:
    return hashlib.sha1(orjson.dumps([VERSION, *parts], option=orjson.OPT_SORT_KEYS, default=str)).hexdigest()


def _outgoing(cur: duckdb.DuckDBPyConnection, source: str, path: Path) -> None:
    """Write a table for the worker as an Arrow stream file, a batch at a time: its visible
    columns in their own types, then the row identity, rows in display order."""
    import pyarrow as pa  # only a case that runs Python loads it

    names = [name for name, *_ in cur.execute(f"DESCRIBE {source}").fetchall() if name not in HIDDEN]
    listed = ", ".join(qi(name) for name in names)
    batch = batch_rows(len(names) + 1)  # agent memory: a batch holds at most AUGER_BATCH_CELLS cells, however wide the table
    reader = cur.sql(f"SELECT {listed}, CAST({RID} AS VARCHAR) AS {RID} FROM ({source}) ORDER BY {ORD}").to_arrow_reader(batch)
    with pa.OSFile(str(path), "wb") as sink, pa.ipc.new_stream(sink, reader.schema) as writer:
        for batch in reader:
            writer.write_batch(batch)


@contextmanager
def answer(cur: duckdb.DuckDBPyConnection, folder: Path) -> Iterator[str]:
    """The worker's answer in `folder` as a SELECT, for the length of the block: its columns in
    the types the app stores (a 38-digit whole decimal is the way a HUGEINT travels), then
    `__rid` and `__ord`, rows in order. It can be read once. UserError for column names a table
    cannot have."""
    import pyarrow as pa  # only a case that runs Python loads it

    with pa.OSFile(str(folder / "out.arrow"), "rb") as source:
        reader = pa.ipc.open_stream(source)
        items, names = [], []
        for item in reader.schema:
            if item.name in HIDDEN:
                continue
            names.append(check_new_name(item.name))
            if any(norm(item.name) == norm(other) for other in names[:-1]):
                raise UserError(f'The table the code returned has two columns called "{item.name}".', "Give one of them another name.")
            items.append(f"CAST({qi(item.name)} AS HUGEINT) AS {qi(item.name)}" if item.type == pa.decimal128(38, 0) else qi(item.name))
        if not items:
            raise UserError("The table the code returned has no columns.")
        view = f"__py_answer_{next(_answers)}"
        cur.register(view, reader)
        try:
            yield f"SELECT {', '.join(items)}, CAST({RID} AS VARCHAR) AS {RID}, CAST({ORD} AS BIGINT) AS {ORD} FROM {view} ORDER BY {ORD}"
        finally:
            cur.unregister(view)


def _sweep(cur: duckdb.DuckDBPyConnection, memory: _Memory, keep: str) -> None:
    """Drop the least recently used stored runs beyond TABLES_KEPT."""
    spare = sorted((key for key in memory.stored if key != keep), key=lambda key: memory.used.get(key, 0.0))
    for key in spare[: max(0, len(memory.stored) - TABLES_KEPT)]:
        cur.execute(f"DROP TABLE IF EXISTS {_name(key)}")
        cur.execute("DELETE FROM x.pymeta WHERE key = ?", [key])
        memory.stored.pop(key, None)
        memory.used.pop(key, None)


def _realize(case: Case, cur: duckdb.DuckDBPyConnection, key: str, sources: list[str], code: str, again: bool = False) -> str:
    """The table that holds the answer of `code` run over `sources` (SELECTs, or tables), found by
    `key` or made now. A run that failed before is not tried again unless `again`."""
    memory = _memory(case, cur)
    if key in memory.stored:
        memory.used[key] = time.monotonic()
        return _name(key)
    if key in memory.failed and not again:
        raise python_error(*memory.failed[key])
    with tempfile.TemporaryDirectory(prefix="auger-py-") as scratch:
        folder = Path(scratch)
        inputs = []
        for number, source in enumerate(sources):
            inputs.append(f"in{number}.arrow")
            _outgoing(cur, source, folder / inputs[-1])
        outcome = run(code, inputs, folder, _files(case))
        if not outcome.ok:
            memory.failed[key] = (outcome.error or "It did not run.", outcome.line, outcome.printed)
            while len(memory.failed) > FAILURES_KEPT:
                memory.failed.pop(next(iter(memory.failed)))
            raise python_error(*memory.failed[key])
        try:
            with answer(cur, folder) as select:
                cur.execute(f"CREATE OR REPLACE TABLE {_name(key)} AS {select}")
            relieve(cur)  # agent memory: written into db.duckdb once in-memory tables pass AUGER_UNWRITTEN_MB
        except UserError as exc:
            memory.failed[key] = (exc.sentence(), None, outcome.printed)
            raise python_error(*memory.failed[key]) from None
    memory.failed.pop(key, None)
    info = memory.stored[key] = {"printed": outcome.printed, "rows": outcome.rows, "seconds": outcome.seconds}
    memory.used[key] = time.monotonic()
    cur.execute("INSERT OR REPLACE INTO x.pymeta VALUES (?, ?)", [key, orjson.dumps(info).decode()])
    _sweep(cur, memory, key)
    return _name(key)


def _files(case: Case) -> dict[str, str]:
    """Where the files of a case are, by their names, for `read_cells` in the worker."""
    found: dict[str, str] = {}
    for file_id, entry in case.files.items():
        kept = sorted(path for path in (case.dir / "files").glob(f"{file_id}_*") if path.is_file())
        if kept and isinstance(entry, dict) and isinstance(entry.get("name"), str):
            found.setdefault(entry["name"], str(kept[0]))
    return found


def _salt(case: Case, node: dict) -> list:
    """What the result of a table's SQL depends on besides its text: the file a source reads, and
    the saved formulas the SQL may call."""
    file = case.files.get(node["params"].get("file_id")) if node.get("kind") == "source" else None
    return [file, case.memo.get("macros") or None]


def table_of(case: Case, cur: duckdb.DuckDBPyConnection, node: dict, step: dict, source_sql: str) -> str:
    """The table that holds the answer of a python step. The code runs now, on the rows
    `source_sql` selects, unless that very run is stored."""
    code = check_code((step.get("params") or {}).get("code"))
    return _realize(case, cur, _key("step", code, source_sql, _salt(case, node)), [source_sql], code)


def clean_kind(recipe: dict, inputs: Any, params: dict) -> tuple[list[str], dict]:
    if not isinstance(inputs, list) or not all(isinstance(nid, str) and nid in recipe["nodes"] for nid in inputs):
        raise UserError("Pick tables that exist in this EDA.")
    return list(inputs), {"code": check_code(params.get("code"), typed=True)}


def kind_sql(node: dict, ctx: Any) -> str:
    """The base SQL of a python table: its code run over its inputs, each as it is read."""
    code = check_code(node["params"].get("code"))
    sources = [f"SELECT * FROM {source.table}" for source in ctx.inputs]
    table = _realize(ctx.case, ctx.cur, _key("table", code, sources, _salt(ctx.case, node)), sources, code)
    return f"SELECT * FROM {table}"


# ---------------------------------------------------------------- trying code out, and how runs went


def dry_run(case: Case, nid: str, code: Any, at: str | None = None, step_id: str | None = None, limit: int = ROWS) -> dict:
    """Run code as a step would run, on the table as it leaves the step `at` (None: as it is now,
    "start": before its first step) or, with `step_id`, as it stands just before that step. Nothing
    is saved. {"ok": True, "columns", "rows": [[rid, cell...]...], "total", "printed", "seconds"}
    or {"ok": False, "error", "line", "printed"}."""
    from app import engine, nodes, steps  # they import this module

    code = check_code(code)
    if len(code) > CODE_MAX and not _generated(case, nid, code):
        check_code(code, typed=True)
    with case.lock:
        raw = nodes.get_node(case.recipe, nid)
        listed = raw["steps"]
        if step_id is not None:
            before = listed[: listed.index(steps.get_step(raw, step_id))]
        elif at in (None, nodes.START):
            before = listed if at is None else []
        else:
            before = listed[: listed.index(steps.get_step(raw, at)) + 1]
        node, _, plan = engine.planned(case, nid)
        if plan is None or plan.base is None:
            raise UserError(plan.problem.sentence() if plan is not None else f"{raw['name']} is built from a table that has a problem. Fix that table first.")
        ran = {step["id"] for step, _ in plan.steps}
        source = plan.sql(sum(step["id"] in ran for step in before))  # the SQL the engine itself would run the code on: one stored run for both
        with case.db() as cur:
            try:
                table = _realize(case, cur, _key("step", code, source, _salt(case, node)), [source], code, again=True)
            except UserError as exc:
                if exc.code != "python_error":
                    raise
                return {"ok": False, "error": exc.message, "line": exc.extra.get("line"), "printed": exc.extra.get("printed") or []}
            info = _memory(case, cur).stored[_key_of(case, cur, table)]
            shown = columns_of(cur, table)
            select = ", ".join(qi(column["name"]) for column in shown)
            # agent memory: the stored run is in display order (`answer`), so its first rows are the first row
            # positions; read by position, the rows are not sorted again (a sort of thousands of columns holds
            # hundreds of MB however few the rows are), and put in order here
            if any(norm(column["name"]) == "rowid" for column in shown):  # a column of that name hides the row positions
                rows = cur.execute(f"SELECT {RID}, {select} FROM {table} ORDER BY {ORD} LIMIT {int(limit)}").fetchall()
            else:
                placed = cur.execute(f"SELECT rowid, {RID}, {select} FROM {table} WHERE rowid < {int(limit)}").fetchall()
                rows = [row[1:] for row in sorted(placed, key=lambda row: row[0])]
            total = cur.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        return {"ok": True, "columns": shown, "rows": cells(rows), "total": total, "printed": info["printed"], "seconds": info["seconds"]}


def _generated(case: Case, nid: str, code: str) -> bool:
    """Whether code is the app's own: the generated code of the table or of one of its steps."""
    from app import codegen  # it imports this module

    listing = codegen.node_code(case, nid)
    return any(code.strip() == entry["code"].strip() for entry in (listing["base"], *listing["steps"]) if entry["how"] != "python")


def _key_of(case: Case, cur: duckdb.DuckDBPyConnection, table: str) -> str | None:
    """The key of a stored run, from the name of its table."""
    short = _STORED.search(table or "")
    return next((key for key in _memory(case, cur).stored if short and key.startswith(short[1])), None)


def outcomes(case: Case, nid: str) -> dict[str, dict]:
    """How the python nodes of a table went the last time they ran: {step id: {"printed", "error",
    "line"}}, and under "base" the same for the code of a python table. Steps that did not run
    (they come after a step that fails, or are switched off) are left out."""
    from app import engine  # the engine imports this module

    with case.lock:
        node, _, plan = engine.planned(case, nid)
        found: dict[str, dict] = {}
        if plan is None:
            return found
        with case.db() as cur:
            memory = _memory(case, cur)

            def went(table: str) -> dict:
                info = memory.stored.get(_key_of(case, cur, table) or "", {})
                return {"printed": info.get("printed") or [], "error": None, "line": None}

            if node["kind"] == KIND and plan.base is not None:
                found["base"] = went(plan.base)
            for step, select in plan.steps:
                if step["op"] == OP:
                    found[step["id"]] = went(select)
        problem = plan.problem
        if problem is not None and problem.code == "python_error":
            found[plan.problem_step or "base"] = {"printed": problem.extra.get("printed") or [], "error": problem.message, "line": problem.extra.get("line")}
        return found
