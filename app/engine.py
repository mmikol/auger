"""The engine: turns the recipe into tables (SPEC 3.3, 1.3, 1.4).

Every node has a content hash and `x.m_<first 16 hex>` holds its materialized table, so a node
that did not change is never rebuilt and undo/redo is instant. A node whose step fails is built up
to the last step that works. Views in `main`, named after the nodes, show the current tables.

Everything here runs under the case lock on its own cursor.

Public API (`case` is the open Case; `nid` a node id of its saved recipe, NotFound otherwise):

    hashes(case, recipe=None) -> {nid: 40 hex}         content hash of every node, without building
                                                       steps that only show the table (steps.VIEW) and steps that are
                                                       switched off are no part of it; an input that a table reads at
                                                       a step (nodes: "at") counts as it is there, so the table is
                                                       rebuilt for a change up to that step and never for a later one
    statuses(case, budget_s=None) -> {nid: status}     builds what is missing in dependency order; once the
                                                       budget is used up the rest is "pending"; refreshes the
                                                       views and drops old tables
    node_status(case, nid) -> status                   builds this node and what it needs, whatever it takes
    ensure(case, nid) -> "x.m_<hash16>"                the node's table (partial when a step fails); UserError
                                                       when there is none (its settings fail, or it is blocked)
    columns(case, nid) -> [{"name", "type", "family"}] its visible columns; UserError like `ensure`
    ensure_at(case, nid, step_id) -> "x.m_<hash16>"    the table as it was after that step: the same chain cut
                                                       off there, cached by hash like any table (after the
                                                       last step it is the node's own table); NotFound for a
                                                       step that is not there; None means after the last step,
                                                       START ("start") before the first. At a step that fails,
                                                       or that comes after one, it is the table just before
                                                       the failing step
    columns_at(case, nid, step_id) -> [...]            the visible columns of that table
    at_step(case, nid, step_id) -> {"columns", "rows", "stopped_at"}   the same position in one answer;
                                                       "stopped_at" is the id of the failing step the table
                                                       stops before, else None
    effects(case, nid, lane=None) -> {sid: {"rows_before", "rows_after", "sentence"}}   plus "not_applied" for
                                                       edit_cells and delete_rows, "lost": {column: n} for
                                                       set_types (filled cells it turned blank; only columns
                                                       that lost any) and "cells" for the steps that rewrite
                                                       cells (steps.CELL_CHANGING): how many cells read
                                                       differently after the step, counted like "changed" in a
                                                       preview and left out when it cannot be had in time;
                                                       steps that did not run are left out
    preview(case, nid, op, params, lane=None, step_id=None) -> {"ok", "error"?, "rows_before", "rows_after", "columns", "sample",
                                                       "changed", "examples"} plus "lost": {column: n} when op is
                                                       set_types. "changed": the rows the step keeps in which a cell
                                                       reads differently afterwards (matched by row identity; a blank
                                                       that stays blank or a value that only changes type is no
                                                       change). "examples": up to 5 such cells, {"rid", "col",
                                                       "before", "after"}, one per kind of change, the most common
                                                       first, each from another row. With a lane (see Case.db) a
                                                       newer preview, or effects call, stops the older. With
                                                       `step_id` it previews a change to that step where it
                                                       stands: everything is measured against the table just
                                                       before it
    check_node(case, recipe, nid), check_step(case, recipe, nid, sid)   for nodes.py and steps.py: UserError
                                                       when a change to a recipe that is not saved yet cannot work
    follow_renames(case, recipe, nid)                  inside a commit, after a change that renames columns of
                                                       the table nid: moves every reference in its later steps
                                                       and in the tables built from it to the new names

    status = {"status": "ok" | "error" | "blocked" | "pending", "rows": int | None, "columns": [...] | None,
              "hash": str, "error": {"message", "step_id" | None} | None, "skipped_steps": [sid, ...],
              "sentences": {sid: the step in one plain sentence (steps.describe), for every step of the node}}
              and, on a join that has more rows than its left input, "grew": True

A view in `main` is created or moved when its node is built or looked at through one of the calls
above; `statuses` also drops the views of tables that are gone. Until then a view shows the table
it showed before, so callers that read the views (the SQL console) call `statuses(case)` first.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Iterator

import duckdb
import orjson

from app import catalog, functions, nodes, ops_dates, pyrun, steps, values
from app.case import Case
from app.memory import relieve
from app.config import limits
from app.errors import UserError
from app.sqlutil import (
    ORD,
    RID,
    WS,
    blank_sql,
    cell,
    cells,
    columns_of,
    db_error,
    family,
    find_column,
    lit,
    norm,
    qi,
    time_limit,
)

ENGINE_VERSION = 4  # raise when the SQL written for nodes or steps changes meaning: it retires every cached table
TABLE_LIMIT = limits.TABLES_KEPT  # materialized tables kept; beyond that the least recently used are dropped (AUGER_TABLES_KEPT)
BUILD_LIMIT_S = limits.BUILD_SECONDS  # one build may run this long before it is stopped (AUGER_BUILD_SECONDS)
PREVIEW_ROWS = limits.PREVIEW_ROWS  # AUGER_PREVIEW_ROWS
EXAMPLES = limits.PREVIEW_EXAMPLES  # before -> after examples a preview gives, one per kind of change (AUGER_PREVIEW_EXAMPLES)
EXAMPLE_POOL = limits.PREVIEW_POOL  # changed cells per column that a preview draws its examples from (AUGER_PREVIEW_POOL)
START = nodes.START  # in place of a step id: the table before its first step
GONE = -1  # in place of a number of steps: the step a table was made from is not in its input any more


@dataclass
class Built:
    """What is known about the table of one node hash."""

    table: str | None  # "x.m_<hash>", or None when nothing could be built
    rows: int | None = None
    columns: list[dict] | None = None  # visible columns as {"name", "type", "family"}
    error: dict | None = None  # {"message", "step_id"}; with a table, the table stops before that step
    skipped: list[str] = field(default_factory=list)  # steps after the failing one
    blocked: bool = False  # nothing wrong here: an input could not be built


@dataclass
class _State:
    """The engine's memory for one case in this process."""

    built: dict[str, Built] = field(default_factory=dict)  # by node hash
    failed: dict[str, Built] = field(default_factory=dict)  # builds that broke while running; not tried again
    used: dict[str, float] = field(default_factory=dict)  # last use of a table, for eviction
    views: dict[str, tuple[str, str]] = field(default_factory=dict)  # norm(node name) -> (name, table)
    effects: dict[str, dict] = field(default_factory=dict)  # by node hash


@dataclass
class _Plan:
    """The SQL of one node: its base and the steps that bind, in order."""

    base: str | None = None
    steps: list[tuple[dict, str]] = field(default_factory=list)  # (step, its SELECT)
    columns: list[list[dict]] = field(default_factory=list)  # visible columns of the base, then after each step
    problem: UserError | None = None  # why the base, or the first step that does not bind, fails
    problem_step: str | None = None  # the id of that step; None when it is the base
    skipped: list[str] = field(default_factory=list)

    @property
    def error(self) -> dict | None:
        """The problem in the shape of a node status."""
        return {"message": self.problem.sentence(), "step_id": self.problem_step} if self.problem else None

    def chain(self, count: int | None = None) -> str:
        """The WITH clause that defines the base and the first `count` steps (all by default)."""
        parts = [f"{_relation(0)} AS ({self.base})"]
        parts += [f"{_relation(n)} AS ({select})" for n, (_, select) in enumerate(self.steps[:count], start=1)]
        return f"WITH {', '.join(parts)}"

    def sql(self, count: int | None = None) -> str:
        """A SELECT of the table after the first `count` steps (all by default)."""
        count = len(self.steps) if count is None else count
        return f"{self.chain(count)} SELECT * FROM {_relation(count)}"


def _relation(count: int) -> str:
    """The name, inside a node's SQL, of the table after `count` steps. The names start with "__"
    so they can never hide a table of the user's that a formula or query reads."""
    return f"__s{count}" if count else "__b"


def _table(node_hash: str) -> str:
    return f"x.m_{node_hash[:16]}"


def _state(case: Case, cur: duckdb.DuckDBPyConnection) -> _State:
    """The engine's memory for a case. On first use in this process, tidy what an earlier run left:
    views are recreated on demand, and tables without a record are dropped."""
    state = case.memo.get("engine")
    if state is None:
        cur.execute("CREATE TABLE IF NOT EXISTS x.meta (hash VARCHAR PRIMARY KEY, info VARCHAR, built TIMESTAMP)")
        views = "SELECT view_name FROM duckdb_views() WHERE schema_name = 'main' AND NOT internal"
        for (name,) in cur.execute(views).fetchall():
            cur.execute(f"DROP VIEW IF EXISTS main.{qi(name)}")
        orphans = (
            "SELECT table_name FROM duckdb_tables() WHERE schema_name = 'x' AND starts_with(table_name, 'm_') "
            "AND substr(table_name, 3) NOT IN (SELECT left(hash, 16) FROM x.meta)"
        )
        for (name,) in cur.execute(orphans).fetchall():
            cur.execute(f"DROP TABLE IF EXISTS x.{qi(name)}")
        state = case.memo["engine"] = _State()
    return state


def hashes(case: Case, recipe: dict | None = None) -> dict[str, str]:
    """The content hash of every node: sha1 over the engine version, kind, params, enabled steps
    and the hashes of the inputs; for a source also the file's registry entry, and for kinds whose
    result shows the names of their inputs (join, append, sql) those names. See `_hash`."""
    known = _hashes(case, case.recipe if recipe is None else recipe)
    return {key: value for key, value in known.items() if isinstance(key, str)}


def _hashes(case: Case, recipe: dict) -> dict[Any, str]:
    """The hash of every node under its id; `_hash` adds, under (id, count), the hashes of nodes
    cut off after their first `count` steps as they are asked for."""
    saved = recipe is case.recipe  # the saved recipe never changes in place, so its hashes can be kept
    memo = case.memo.get("hashes")
    day = ops_dates.now().strftime("%Y-%m-%d")  # a table that counts to today has the day in its hash
    if saved and memo is not None and memo[0] is recipe and memo[1] is case.files and memo[3] == day:
        return memo[2]
    done: dict[Any, str] = {}
    for nid in recipe["nodes"]:
        _hash(case, recipe, done, nid)
    if saved:
        case.memo["hashes"] = (recipe, case.files, done, day)
    return done


def _spot(recipe: dict, node: dict, index: int) -> int | None:
    """How many steps of its input number `index` a table reads: None for all of them (the table
    as it ends), a count for an input taken as it leaves a step (nodes: "at"), GONE when that
    step is not there any more."""
    spots = node.get("at")
    sid = spots[index] if spots and index < len(spots) else None
    if sid is None:
        return None
    if sid == START:
        return 0
    listed = recipe["nodes"][node["inputs"][index]]["steps"]
    return next((count for count, step in enumerate(listed, start=1) if step["id"] == sid), GONE)


def _hash(case: Case, recipe: dict, done: dict[Any, str], nid: str, count: int | None = None) -> str:
    """The hash of a node, or of the node with only its first `count` steps. Steps that are
    switched off and steps that only show the table (steps.VIEW) are no part of it, so a table
    cut off behind one is the table before it; an input read at a step counts as it is there."""
    key = nid if count is None else (nid, count)
    if key not in done:
        node = values.node_of(recipe, nid)  # with the named values written in: a table is rebuilt when one it uses changes
        listed = node["steps"] if count is None else node["steps"][:count]
        spots = [_spot(recipe, node, index) for index in range(len(node["inputs"]))]
        parts: dict[str, Any] = {
            "v": ENGINE_VERSION,
            "kind": node["kind"],
            "params": node["params"],
            "steps": [[step["op"], step["params"]] for step in listed if step.get("enabled", True) and step["op"] != steps.VIEW],
            "inputs": ["gone" if spot == GONE else _hash(case, recipe, done, source, spot) for source, spot in zip(node["inputs"], spots)],
        }
        called = functions.used(recipe, node["params"], listed)
        if called:  # the saved formulas its SQL calls: a table is rebuilt when one of them changes
            parts["functions"] = called
        if ops_dates.reads_today(listed):  # "days until today" is worked out again on the next day
            parts["day"] = ops_dates.now().strftime("%Y-%m-%d")
        if node["kind"] == "source":
            parts["file"] = case.files.get(node["params"].get("file_id"))
        if node["kind"] in nodes.NAME_SENSITIVE:
            parts["names"] = [recipe["nodes"][source]["name"] for source in node["inputs"]]
        done[key] = hashlib.sha1(orjson.dumps(parts, option=orjson.OPT_SORT_KEYS)).hexdigest()
    return done[key]


def _order(recipe: dict) -> list[str]:
    """Node ids with every node after its inputs."""
    seen: set[str] = set()
    ordered: list[str] = []

    def visit(nid: str) -> None:
        if nid not in seen:
            seen.add(nid)
            for source in recipe["nodes"][nid]["inputs"]:
                visit(source)
            ordered.append(nid)

    for nid in recipe["nodes"]:
        visit(nid)
    return ordered


# ---------------------------------------------------------------- planning and building


def _in_words(exc: duckdb.Error, subject: str, owner: dict, columns: list[dict]) -> UserError:
    """A DuckDB error about a step or a table's own settings, in plain words. When SQL typed by the
    user names a column by a name it had before a rename (the "renamed" note that `follow_renames`
    leaves on the step or table) and the column is there under its new name, the error says so."""
    notes = owner.get("renamed")
    known = {old: new for old, new in notes.items() if find_column(columns, new)} if isinstance(notes, dict) else None
    return db_error(exc, subject, known, typed=owner.get("op") in steps.TYPED or owner.get("kind") == "sql")


def _plan(case: Case, cur: duckdb.DuckDBPyConnection, node: dict, inputs: list[nodes.Input]) -> _Plan:
    """Write the node's SQL and bind it step by step (DESCRIBE costs nothing), stopping at the
    first step that does not work on the table as it is at that point."""
    plan = _Plan()
    try:
        plan.base = nodes.base_sql(node, nodes.NodeCtx(case, cur, inputs))
        columns = columns_of(cur, plan.sql())
    except UserError as exc:
        return _Plan(problem=exc)
    except duckdb.Error as exc:
        given = [column for source in inputs for column in source.columns]
        return _Plan(problem=_in_words(exc, nodes.subject(node), node, given))
    plan.columns.append(columns)
    active = [step for step in node["steps"] if step.get("enabled", True) and step["op"] != steps.VIEW]
    for position, step in enumerate(active):
        try:
            source = _relation(position)
            if step["op"] == pyrun.OP:  # its code runs on the table as it stands here, unless that run is stored: the step reads the answer
                source = pyrun.table_of(case, cur, node, step, plan.sql())
            select = steps.compile_step(step, steps.StepCtx(source, columns, node["name"]))
            columns = columns_of(cur, _Plan(plan.base, [*plan.steps, (step, select)]).sql())
        except UserError as exc:
            plan.problem = exc
        except duckdb.Error as exc:
            plan.problem = _in_words(exc, steps.subject(step), step, columns)
        else:
            plan.steps.append((step, select))
            plan.columns.append(columns)
            continue
        plan.problem_step = step["id"]
        plan.skipped = [later["id"] for later in active[position + 1 :]]
        break
    return plan


def _plain_type(kind: str) -> str | None:
    """The plain type that an awkward one is stored as, or None for a type that is kept as it is:
    time zones are dropped and enums become text, so every value can be fetched and edited."""
    return "TIMESTAMP" if kind == "TIMESTAMP WITH TIME ZONE" else "VARCHAR" if kind.startswith("ENUM") else None


def _plain_columns(cur: duckdb.DuckDBPyConnection, select: str) -> str:
    """The visible columns of a SELECT as a select list that stores awkward types plainly
    (`_plain_type`)."""
    items = []
    for name, kind, *_ in cur.execute(f"DESCRIBE {select}").fetchall():
        if name in (RID, ORD):
            continue
        plain = _plain_type(kind)
        items.append(f"CAST({qi(name)} AS {plain}) AS {qi(name)}" if plain else qi(name))
    return ", ".join(items)


def _run(cur: duckdb.DuckDBPyConnection, table: str, select: str, seconds: float) -> int:
    """Store a SELECT as `table`, rows in display order; returns the row count. Stopped after `seconds`."""
    stored = f"SELECT {_plain_columns(cur, select)}, {RID}, {ORD} FROM ({select}) ORDER BY {ORD}"
    with time_limit(cur, seconds, "BUILD_SECONDS", BUILD_LIMIT_S):
        made = cur.execute(f"CREATE OR REPLACE TABLE {table} AS {stored}").fetchone()[0]
    relieve(cur)  # agent memory: a table kept in memory only cannot make room for the next query (AUGER_UNWRITTEN_MB)
    return made


def _materialize(
    case: Case, cur: duckdb.DuckDBPyConnection, state: _State, node: dict, node_hash: str, inputs: list[nodes.Input]
) -> Built:
    """Build the node's table. When a step breaks while running, the longest run of steps that
    works is found by halving and stored instead.

    The case lock is held all the while, so the time is bounded as a whole: BUILD_LIMIT_S for the
    table, and once it has failed BUILD_LIMIT_S more for everything that is tried after that -
    not BUILD_LIMIT_S for every try (a join that explodes under 30 steps would hold the case for
    six minutes)."""
    plan = _plan(case, cur, node, inputs)
    if plan.base is None:
        return Built(None, error=plan.error)
    table = _table(node_hash)
    rows, failures = 0, {}
    works, limit = -1, len(plan.steps)  # the longest prefix known to run; the longest worth trying
    attempt = limit
    deadline = time.monotonic() + BUILD_LIMIT_S
    while works < limit and time.monotonic() < deadline:
        try:
            rows = _run(cur, table, plan.sql(attempt), deadline - time.monotonic())
            works = attempt
        except duckdb.Error as exc:
            if not failures:
                deadline = time.monotonic() + BUILD_LIMIT_S
            failures[attempt] = exc
            limit = attempt - 1
        attempt = (works + limit + 1) // 2
    if works < 0:  # the first failure found stands for it: the table's own SQL, or the time that ran out
        message = db_error(failures[min(failures)], nodes.subject(node), typed=node.get("kind") == "sql").sentence()
        built = state.failed[node_hash] = Built(None, error={"message": message, "step_id": None})
        return built
    error, skipped = plan.error, plan.skipped
    if works < len(plan.steps):  # a step that binds but breaks on the data
        broken = plan.steps[works][0]
        failed = min(count for count in failures if count > works)  # works + 1, unless the time ran out before it was tried
        message = db_error(failures[failed], steps.subject(broken), typed=broken.get("op") in steps.TYPED).sentence()
        later = [step["id"] for step, _ in plan.steps[works + 1 :]]
        skipped = [*later, *([error["step_id"]] if error else []), *skipped]
        error = {"message": message, "step_id": broken["id"]}
    built = state.built[node_hash] = Built(table, rows, columns_of(cur, table), error, skipped)
    record = orjson.dumps(asdict(built)).decode()
    cur.execute("INSERT OR REPLACE INTO x.meta VALUES (?, ?, CAST(now() AS TIMESTAMP))", [node_hash, record])
    return built


def _recall(cur: duckdb.DuckDBPyConnection, state: _State, node_hash: str) -> Built | None:
    """What is already known for a hash: built in this process, built by an earlier run of the
    app (the record and the table are both still there), or failed while running."""
    built = state.built.get(node_hash)
    if built is None:
        found = cur.execute(
            "SELECT info FROM x.meta WHERE hash = ? AND EXISTS "
            "(SELECT 1 FROM duckdb_tables() WHERE schema_name = 'x' AND table_name = ?)",
            [node_hash, _table(node_hash)[2:]],
        ).fetchone()
        if found:
            built = state.built[node_hash] = Built(**orjson.loads(found[0]))
    return built or state.failed.get(node_hash)


def _sync_view(cur: duckdb.DuckDBPyConnection, state: _State, name: str, built: Built) -> None:
    """Make main.<node name> show the node's current table (or nothing, when it has none)."""
    key = norm(name)
    old = state.views.get(key)
    if built.table is None or (old is not None and old[0] != name):
        if old is not None:
            cur.execute(f"DROP VIEW IF EXISTS main.{qi(old[0])}")
            del state.views[key]
        if built.table is None:
            return
    if state.views.get(key) != (name, built.table):
        visible = ", ".join(qi(column["name"]) for column in built.columns)
        cur.execute(f"CREATE OR REPLACE VIEW main.{qi(name)} AS SELECT {visible} FROM {built.table} ORDER BY {ORD}")
        state.views[key] = (name, built.table)


def _gather(
    case: Case,
    cur: duckdb.DuckDBPyConnection,
    state: _State,
    recipe: dict,
    current: dict[Any, str],
    node: dict,
    deadline: float | None,
    memo: dict[Any, Built | None],
    views: bool,
) -> tuple[list[nodes.Input] | None, Built | None]:
    """The inputs of a node, each built now if needed and as far as its "at" says: (inputs, None).
    (None, why) when one of them has no table, (None, None) when one is not built yet."""
    inputs = []
    for index, source in enumerate(node["inputs"]):
        name, spot = recipe["nodes"][source]["name"], _spot(recipe, node, index)
        if spot == GONE:
            message = f"{node['name']} was made from a step of {name} that is no longer there. Make it again from {name}."
            return None, Built(None, error={"message": message, "step_id": None})
        ready = _resolve(case, cur, state, recipe, current, source, deadline, memo, views, spot)
        if ready is None:
            return None, None
        if ready.table is None:
            message = f"{name} has a problem, so this table cannot be built. Fix {name} first."
            return None, Built(None, error={"message": message, "step_id": None}, blocked=True)
        inputs.append(nodes.Input(source, name, ready.table, ready.columns))
    return inputs, None


def _resolve(
    case: Case,
    cur: duckdb.DuckDBPyConnection,
    state: _State,
    recipe: dict,
    current: dict[Any, str],
    nid: str,
    deadline: float | None,
    memo: dict[Any, Built | None],
    views: bool,
    count: int | None = None,
) -> Built | None:
    """The table of a node, built now if needed and still within the deadline (inputs first).
    None means it is not built yet. `views` is off for recipes that are not saved. With `count`,
    the table of the node with only its first `count` steps (which never moves the node's view)."""
    key = nid if count is None else (nid, count)
    if key in memo:
        return memo[key]
    node, node_hash = values.node_of(recipe, nid), _hash(case, recipe, current, nid, count)
    if count is not None:
        node = {**node, "steps": node["steps"][:count]}
    built = _recall(cur, state, node_hash)
    if built is None:
        inputs, built = _gather(case, cur, state, recipe, current, node, deadline, memo, views)
        if built is None:
            if inputs is None or (deadline is not None and time.monotonic() >= deadline):
                memo[key] = None
                return None
            functions.sync(case, cur, recipe)
            built = _materialize(case, cur, state, node, node_hash, inputs)
    if built.table is not None:
        state.used[node_hash] = time.monotonic()
    if views and count is None:
        _sync_view(cur, state, node["name"], built)
    memo[key] = built
    return built


def _left(
    case: Case, cur: duckdb.DuckDBPyConnection, state: _State, recipe: dict, current: dict[Any, str], node: dict,
    deadline: float | None, memo: dict[Any, Built | None],
) -> Built | None:  # fmt: skip
    """The first input of a join as the join reads it, for `_with_growth`; None when it is not at hand."""
    if node["kind"] != "join" or not node["inputs"]:
        return None
    spot = _spot(recipe, node, 0)
    return None if spot == GONE else _resolve(case, cur, state, recipe, current, node["inputs"][0], deadline, memo, True, spot)


def _sweep(cur: duckdb.DuckDBPyConnection, state: _State, recipe: dict, keep: set[str]) -> None:
    """Drop the views of tables that are gone or renamed, and the least recently used tables
    beyond TABLE_LIMIT that neither the current recipe nor a view uses (the view of a table that
    is still pending shows its previous version)."""
    names = {norm(node["name"]) for node in recipe["nodes"].values()}
    for key in [key for key in state.views if key not in names]:
        cur.execute(f"DROP VIEW IF EXISTS main.{qi(state.views.pop(key)[0])}")
    shown = {table for _, table in state.views.values()}
    known = [row[0] for row in cur.execute("SELECT hash FROM x.meta ORDER BY built").fetchall()]
    spare = [h for h in known if h not in keep and _table(h) not in shown]
    spare.sort(key=lambda h: state.used.get(h, 0.0))
    for node_hash in spare[: max(0, len(known) - TABLE_LIMIT)]:
        cur.execute(f"DROP TABLE IF EXISTS {_table(node_hash)}")
        cur.execute("DELETE FROM x.meta WHERE hash = ?", [node_hash])
        for memory in (state.built, state.used, state.effects):
            memory.pop(node_hash, None)


def _status(node_hash: str, built: Built | None) -> dict:
    if built is None:
        return {"status": "pending", "rows": None, "columns": None, "hash": node_hash, "error": None, "skipped_steps": []}
    status = "blocked" if built.blocked else "error" if built.error else "ok"
    return {
        "status": status,
        "rows": built.rows,
        "columns": built.columns,
        "hash": node_hash,
        "error": built.error,
        "skipped_steps": list(built.skipped),
    }


def _with_growth(status: dict, node: dict, built: Built | None, left: Built | None) -> dict:
    """The status of a node with the sentence of each of its steps, marked "grew" when it is a join
    (not "every combination") with more rows than its left input: some rows found several partners, so totals of the left
    table are counted more than once."""
    status["sentences"] = steps.sentences(node)
    asked = node["params"].get("how") == "cross"  # every combination: more rows is what was asked for
    if node["kind"] == "join" and not asked and built and left and None not in (built.rows, left.rows) and built.rows > left.rows:
        status["grew"] = True
    return status


# ---------------------------------------------------------------- public: tables and status


def statuses(case: Case, budget_s: float | None = None) -> dict[str, dict]:
    """The status of every node (SPEC 3.3), building what is missing in dependency order.

    Once `budget_s` seconds are used up no new build is started; those nodes are "pending" and a
    later call (without a budget) finishes them. Also refreshes the views and evicts old tables.
    """
    with case.db() as cur:
        state, recipe = _state(case, cur), case.recipe
        current = _hashes(case, recipe)
        deadline = None if budget_s is None else time.monotonic() + budget_s
        memo: dict[Any, Built | None] = {}
        for nid in _order(recipe):
            _resolve(case, cur, state, recipe, current, nid, deadline, memo, True)
        found = {}
        for nid, node in recipe["nodes"].items():
            left = _left(case, cur, state, recipe, current, node, deadline, memo) if memo[nid] else None
            found[nid] = _with_growth(_status(current[nid], memo[nid]), node, memo[nid], left)
        keep = {current[nid] for nid in recipe["nodes"]}
        for node in recipe["nodes"].values():  # and the tables that an input is read from at a step
            spots = [(source, _spot(recipe, node, index)) for index, source in enumerate(node["inputs"])]
            keep.update(_hash(case, recipe, current, source, spot) for source, spot in spots if spot not in (None, GONE))
        _sweep(cur, state, recipe, keep)
        return found


def _built(case: Case, cur: duckdb.DuckDBPyConnection, nid: str) -> tuple[str, Built, dict[Any, Built | None]]:
    """(hash, table record, records of the nodes resolved on the way) of a node of the saved recipe."""
    recipe = case.recipe
    nodes.get_node(recipe, nid)
    current, memo = _hashes(case, recipe), {}
    built = _resolve(case, cur, _state(case, cur), recipe, current, nid, None, memo, True)
    return current[nid], built, memo


def node_status(case: Case, nid: str) -> dict:
    """Build one node if needed and return its status object."""
    with case.db() as cur:
        node_hash, built, memo = _built(case, cur, nid)
        node, left = case.recipe["nodes"][nid], None
        if built.table is not None:  # found in the cache, its inputs were not looked at
            left = _left(case, cur, _state(case, cur), case.recipe, _hashes(case, case.recipe), node, None, memo)
        return _with_growth(_status(node_hash, built), node, built, left)


def ensure(case: Case, nid: str) -> str:
    """The node's materialized table ("x.m_<hash>"), built now if needed.

    A node with a failing step still has a table: everything up to the last step that works.
    UserError when there is no table at all (its own settings fail, or an input cannot be built).
    """
    with case.db() as cur:
        built = _built(case, cur, nid)[1]
        if built.table is None:
            raise UserError(built.error["message"])
        return built.table


def columns(case: Case, nid: str) -> list[dict]:
    """The visible columns of the node's table as {"name", "type", "family"} (see `ensure`)."""
    with case.db() as cur:
        built = _built(case, cur, nid)[1]
        if built.table is None:
            raise UserError(built.error["message"])
        return [dict(column) for column in built.columns]


def _cut(case: Case, cur: duckdb.DuckDBPyConnection, nid: str, count: int) -> Built:
    """The table record of a node with only its first `count` steps: the node with its later steps
    left off, which has a hash of its own unless nothing that runs was left off."""
    recipe = case.recipe
    nodes.get_node(recipe, nid)
    current = _hashes(case, recipe)
    if _hash(case, recipe, current, nid, count) == current[nid]:  # after the last step that runs: the node's own table, and its view
        return _built(case, cur, nid)[1]
    return _resolve(case, cur, _state(case, cur), recipe, current, nid, None, {}, False, count)


def _built_at(case: Case, cur: duckdb.DuckDBPyConnection, nid: str, step_id: str | None) -> Built:
    """The table record of a node as it was after one of its steps (START: before the first).
    A table stops before a step that fails, so at such a step, or a later one, it is that table."""
    node = nodes.get_node(case.recipe, nid)
    if step_id is None:
        return _built(case, cur, nid)[1]
    if step_id == START:
        return _cut(case, cur, nid, 0)
    return _cut(case, cur, nid, node["steps"].index(steps.get_step(node, step_id)) + 1)


def ensure_at(case: Case, nid: str, step_id: str | None) -> str:
    """The node's table as it was after the step `step_id` ("x.m_<hash>"), built now if needed.

    It is the same chain of steps cut off after that step, stored and found again by its hash like
    any table, so looking twice costs nothing and after the last step it is the node's own table.
    A step that is switched off changes nothing: the table is the one after the step before it.
    At a step that fails, or one after it, it is the table as it stands just before the failing
    step. Errors as for `ensure`; NotFound when the node has no such step. None means the last
    step, START the table before the first step.
    """
    with case.db() as cur:
        built = _built_at(case, cur, nid, step_id)
        if built.table is None:
            raise UserError(built.error["message"])
        return built.table


def columns_at(case: Case, nid: str, step_id: str | None) -> list[dict]:
    """The visible columns of the node's table as it was after a step (see `ensure_at`)."""
    with case.db() as cur:
        built = _built_at(case, cur, nid, step_id)
        if built.table is None:
            raise UserError(built.error["message"])
        return [dict(column) for column in built.columns]


def planned(case: Case, nid: str) -> tuple[dict, list[nodes.Input] | None, _Plan | None]:
    """For the code view (app/codegen.py, app/pyrun.py): a table of the saved recipe with its named
    values written in, its inputs as it reads them, and its plan - the base SQL, the steps that
    bind with their SQL, and the columns before and after each. Inputs and plan are None when an
    input has no table."""
    with case.db() as cur:
        recipe = case.recipe
        nodes.get_node(recipe, nid)
        node = values.node_of(recipe, nid)
        inputs, _ = _gather(case, cur, _state(case, cur), recipe, _hashes(case, recipe), node, None, {}, True)
        functions.sync(case, cur, recipe)
        return node, inputs, None if inputs is None else _plan(case, cur, node, inputs)


def at_step(case: Case, nid: str, step_id: str | None) -> dict:
    """Where a table stands at a step: {"columns", "rows", "stopped_at"} of the table `ensure_at`
    gives. "stopped_at" is the id of the failing step that the table stops before - the step asked
    for, or one before it - and None when every step up to there runs. UserError as for `ensure`."""
    with case.db() as cur:
        built = _built_at(case, cur, nid, step_id)
        if built.table is None:
            raise UserError(built.error["message"])
        stopped = built.error["step_id"] if built.error else None
        return {"columns": [dict(column) for column in built.columns], "rows": built.rows, "stopped_at": stopped}


# ---------------------------------------------------------------- public: checks before saving


def _trial_plan(case: Case, recipe: dict, nid: str) -> _Plan | None:
    """The plan of a node in a recipe that is not saved yet; None when an input cannot be built."""
    with case.db() as cur:
        node = values.node_of(recipe, nid)
        inputs, _ = _gather(case, cur, _state(case, cur), recipe, _hashes(case, recipe), node, None, {}, False)
        functions.sync(case, cur, recipe)
        return None if inputs is None else _plan(case, cur, node, inputs)


def check_node(case: Case, recipe: dict, nid: str) -> None:
    """UserError when the node's own settings cannot work on its inputs. Called on the changed
    copy of the recipe before a new or changed table is saved."""
    plan = _trial_plan(case, recipe, nid)
    if plan is not None and plan.base is None:
        raise plan.problem


def check_step(case: Case, recipe: dict, nid: str, sid: str) -> None:
    """UserError when this step is the first one that does not work in its node. Called on the
    changed copy of the recipe before a new or changed step is saved."""
    plan = _trial_plan(case, recipe, nid)
    if plan is not None and plan.problem is not None and plan.problem_step == sid:
        raise plan.problem


# ---------------------------------------------------------------- public: renames follow through


def _note(owner: dict, entry: dict, mapping: dict[str, str]) -> None:
    """SQL typed by the user is left alone when columns are renamed. Next to it - on the step, or
    on the table for its own settings - goes a note {"renamed": {name it may still say: name the
    column has now}}, which `_in_words` reads when that SQL stops working. Not part of the hash."""
    texts = [norm(text) for text in catalog.free_sql(entry, owner["params"])]
    known = {norm(old): new for old, new in mapping.items()}
    earlier = owner.get("renamed") if isinstance(owner.get("renamed"), dict) else {}
    notes = {old: known.get(norm(new), new) for old, new in earlier.items()}  # a name noted before has moved again
    notes.update({old: new for old, new in mapping.items() if any(norm(old) in text for text in texts)})
    notes = {old: new for old, new in notes.items() if norm(old) != norm(new)}
    if notes:
        owner["renamed"] = notes
    else:
        owner.pop("renamed", None)


def _renames(step: dict | None, names: list[str]) -> dict[str, str]:
    """What a rename step that is switched on does to columns with these names: {name: new name}.
    {} for no step, any other step, and a rename that does not fit the columns."""
    if step is None or step.get("op") != "rename" or not step.get("enabled", True):
        return {}
    try:
        return steps.renames(step.get("params") or {}, steps.StepCtx("", [{"name": name} for name in names]))
    except UserError:
        return {}


def _follow_steps(
    was: dict, node: dict, plan: _Plan, mapping: dict[str, str]
) -> tuple[list[str], dict[str, str], dict[str, tuple[list[str], dict[str, str]]]] | None:
    """Carry {old name: new name} through the steps of a table. `was` is the table before the
    change with its `plan`, `node` the table after it, whose steps are rewritten in place.

    Walking the steps in order, a step that was there before, unchanged, gets its column names
    moved (it was written for the old names). A rename step that differs between before and after
    - added, removed, switched, or with other settings - changes what the columns are called from
    there on; one that is the same on both sides ends the difference for the columns it renames.
    A column that the old table loses along the way drops out. Returns the old table's column
    names after the last step with the mapping left there, or None when the steps that stayed
    were put in another order (names cannot be followed then). Third in the answer: the same pair
    as it stands right after each step, by step id (START: before the first), for the tables that
    read this one at a step.
    """
    before = {step["id"]: step for step in was["steps"]}
    after = {step["id"]: step for step in node["steps"]}
    if [sid for sid in before if sid in after] != [sid for sid in after if sid in before]:
        return None
    sequence: list[tuple[dict | None, dict | None]] = []  # (the step before, the step after), in the order they run
    removed = [step for step in was["steps"] if step["id"] not in after]
    for step in node["steps"]:
        earlier = before.get(step["id"])
        while removed and earlier is not None and was["steps"].index(removed[0]) < was["steps"].index(earlier):
            sequence.append((removed.pop(0), None))
        sequence.append((earlier, step))
    sequence += [(step, None) for step in removed]

    names = [column["name"] for column in plan.columns[0]]
    ran = {step["id"]: count for count, (step, _) in enumerate(plan.steps, start=1)}  # old steps -> their columns in the plan
    marks = {START: (names, mapping)}
    for old, new in sequence:
        if old is not None and new is not None and mapping and old["params"] == new["params"] and new["op"] in steps.OPS:
            entry = catalog.step(new["op"])
            new["params"] = catalog.moved(entry, new["params"], [mapping])
            _note(new, entry, mapping)
        elif old is not None and new is not None and mapping and old["params"] == new["params"] and new["op"] == steps.VIEW:
            new["params"] = catalog.moved_view(new["params"], mapping)
        did = _renames(old, names) if old is not None and old["id"] in ran else {}
        does = _renames(new, [mapping.get(name, name) for name in names])
        if did or does:
            pairs = [(did.get(name, name), does.get(mapping.get(name, name), mapping.get(name, name))) for name in names]
            names, mapping = [then for then, _ in pairs], {then: now for then, now in pairs if then != now}
        elif old is not None and old["id"] in ran:
            names = [column["name"] for column in plan.columns[ran[old["id"]]]]
            mapping = {then: now for then, now in mapping.items() if then in names}
        marks[(old or new)["id"]] = (names, mapping)
    return names, mapping, marks


def _lined_up(before: list[str], after: list[str]) -> dict[str, str] | None:
    """{name before: name after} for the columns whose name changed, lined up by position; None
    when the two lists cannot be lined up."""
    if len(before) != len(after):
        return None
    return {then: now for then, now in zip(before, after) if then != now}


def follow_renames(case: Case, recipe: dict, start: str) -> None:
    """Renames follow through (SPEC 13). Call on the changed copy of the recipe, inside the commit,
    after a change that renames columns of the table `start`: a rename step added, changed,
    removed, switched on or off, or other names in the `columns` of a table read from a file
    (for the same sheet of the same file: another sheet holds other columns, not renamed ones).

    Every reference moves from the name the column had before the change to the name it has
    after it: in the later steps of the table, and in the settings and the steps of every table
    built from it, for as far as the names travel. Where column names sit is the catalog's
    knowledge - one rule for every step and every kind of table. How names travel is read off the
    tables as they were: the columns after each step, and the columns a table gives when its
    inputs are shown to it under their new names (same data, so also a cross table lines up).

    SQL typed by the user is never rewritten; a note of the renames is left next to it, and its
    error then says what the column is called now. A table that did not work before the change
    (switching a rename step off can break a formula further on, and with it every table built
    from there) is read as it is after the change instead, with its inputs shown under their old
    names: switching the step on again leads back to exactly the recipe there was. A table that
    cannot be read either way (its own SQL no longer fits) is left as it is.
    """
    old = case.recipe
    with case.db() as cur:
        state, current, memo = _state(case, cur), _hashes(case, old), {}
        changed: dict[Any, Built | None] = {}  # tables of the recipe being changed, built as they are asked for

        def steps_of(doc: dict, nid: str, sid: str | None) -> int | None:
            """How many steps of a table are read by a table made from it at the step `sid`."""
            return _spot(doc, {"inputs": [nid], "at": [sid]}, 0)

        def spots(node: dict) -> list[tuple[str, str | None]]:
            """(input, the step it is read at or None) for every input of a table."""
            return list(zip(node["inputs"], node.get("at") or [None] * len(node["inputs"])))

        def table_before(nid: str, sid: str | None = None) -> Built | None:
            count = steps_of(old, nid, sid)
            built = None if count == GONE else _resolve(case, cur, state, old, current, nid, None, memo, False, count)
            return built if built is not None and built.table is not None else None

        def table_now(nid: str, sid: str | None = None) -> Built | None:
            """The table as the changed recipe gives it, when it works as a whole. Only asked for
            the inputs of the table being looked at, which are done by then."""
            count = steps_of(recipe, nid, sid)
            built = None if count == GONE else _resolve(case, cur, state, recipe, _hashes(case, recipe), nid, None, changed, False, count)
            return built if built is not None and built.table is not None and built.error is None else None

        def renamed_as(nid: str, name: str, built: Built, mapping: dict[str, str]) -> nodes.Input | None:
            """A table shown with its columns under other names; None when two would share a name."""
            shown = [{**column, "name": mapping.get(column["name"], column["name"])} for column in built.columns]
            if len({norm(column["name"]) for column in shown}) != len(shown):
                return None
            select = ", ".join(f"{qi(then['name'])} AS {qi(now['name'])}" for then, now in zip(built.columns, shown))
            return nodes.Input(nid, name, f"(SELECT {select}, {RID}, {ORD} FROM {built.table})", shown)

        def readings(was: dict, node: dict) -> Iterator[tuple[list[nodes.Input], list[nodes.Input]]]:
            """The inputs of a table under the names their columns had, next to the same inputs
            under the names they have now. First as the tables were; then - for a table that
            could not be read as it was, because the change is what repairs it or its inputs -
            as its inputs are now, shown under the old names."""
            inputs, read = node["inputs"], spots(was)  # where the table read its inputs before the change
            before = [table_before(source, sid) for source, sid in read]
            if None not in before and not any(key in moved and moved[key][1] is None for key in read):
                given = [nodes.Input(source, old["nodes"][source]["name"], b.table, b.columns) for source, b in zip(inputs, before)]
                yield given, [moved[key][1] if key in moved else table for key, table in zip(read, given)]
            now = [table_now(source, sid) for source, sid in spots(node)]
            if None not in now:
                back = [{new: then for then, new in moved[key][0].items()} if key in moved else {} for key in read]
                given = [renamed_as(source, old["nodes"][source]["name"], b, names) for source, b, names in zip(inputs, now, back)]
                if None not in given:
                    yield given, [nodes.Input(source, recipe["nodes"][source]["name"], b.table, b.columns) for source, b in zip(inputs, now)]

        # (table, the step it is read at or None for its end) -> its renames there, its old table there under the new names
        moved: dict[tuple[str, str | None], tuple[dict[str, str], nodes.Input | None]] = {}
        reached = {start, *nodes.dependents(recipe, start)}
        for nid in (nid for nid in _order(recipe) if nid in reached):
            was, node = old["nodes"].get(nid), recipe["nodes"][nid]
            if was is None or was["kind"] != node["kind"] or was["inputs"] != node["inputs"]:
                continue
            if nid != start and not any(key in moved for key in spots(was)):
                continue  # no renamed column arrives here
            renames = [moved[key][0] if key in moved else {} for key in spots(was)]
            entry = catalog.node(node["kind"])
            if any(renames):
                node["params"] = catalog.moved(entry, node["params"], renames, node["inputs"])
                _note(node, entry, {then: now for mapping in renames for then, now in mapping.items()})
            plan, lined_up = None, False
            for given, shown in readings(was, node):
                if any(renames) and node["kind"] == "append" and node["params"].get("mapping") and not lined_up:
                    node["params"] = {**node["params"], "mapping": nodes.stack_outputs(node["params"]["mapping"], given, renames)}
                    lined_up = True
                plan = _plan(case, cur, values.filled(old, was), given)
                if plan.base is not None:
                    break
            if plan is None or plan.base is None:
                continue
            names = [column["name"] for column in plan.columns[0]]
            if node["kind"] == "source":  # the same place in the same sheet under another name
                same_sheet = all(was["params"].get(key) == node["params"].get(key) for key in ("file_id", "sheet"))
                pairs = zip(was["params"].get("columns") or [], node["params"].get("columns") or []) if same_sheet else ()
                mapping = {then: now for then, now in pairs if isinstance(then, str) and isinstance(now, str) and then != now}
            elif any(renames):
                try:
                    base = nodes.base_sql(values.filled(recipe, node), nodes.NodeCtx(case, cur, shown))
                    mapping = _lined_up(names, [column["name"] for column in columns_of(cur, _Plan(base).sql())])
                except (UserError, duckdb.Error):
                    mapping = None  # its own settings no longer fit (SQL typed by hand): the table says so itself
            else:
                mapping = {}
            followed = None if mapping is None else _follow_steps(was, node, plan, mapping)
            if followed is None:
                continue
            marks = {**followed[2], None: followed[:2]}
            readers = [old["nodes"][other] for other in reached if other in old["nodes"]]
            for sid in {sid for reader in readers for source, sid in spots(reader) if source == nid}:
                names, mapping = marks.get(sid, ([], {}))
                if not mapping:
                    continue
                built = table_before(nid, sid)
                if built is not None and [column["name"] for column in built.columns] == names:
                    moved[(nid, sid)] = (mapping, renamed_as(nid, node["name"], built, mapping))
                else:  # as it was, the table cannot show its columns: what is built from it reads it as it is now
                    moved[(nid, sid)] = (mapping, None)


# ---------------------------------------------------------------- public: effects and preview


def _not_applied(step: dict, source: str) -> str:
    """SQL counting the cell edits (or row deletions) of a step whose row is not in `source`."""
    params = step["params"]
    rids = [edit["rid"] for edit in params["edits"]] if step["op"] == "edit_cells" else params["rids"]
    if not rids:
        return "0"
    values = ", ".join(f"({lit(str(rid))})" for rid in rids)
    return f"(SELECT count(*) FROM (VALUES {values}) v(rid) WHERE v.rid NOT IN (SELECT {RID} FROM {source}))"


def _lost_sql(blanked: dict[str, str], source: str) -> str:
    """SQL for one list: per column of `blanked`, the filled cells of `source` that turn blank."""
    # agent memory: count(CASE ...) and not count(*) FILTER (...): DuckDB gives every FILTER a chunk of all the
    # aggregates' inputs, so memory grew with the square of the columns (1,000 columns: 2.9 GB outside AUGER_MEMORY)
    counts = ", ".join(f"count(CASE WHEN {test} THEN 1 END)" for test in blanked.values())
    return f"(SELECT [{counts}] FROM {source})"


def _cells_sql(cur: duckdb.DuckDBPyConnection, plan: _Plan, n: int, step: dict, table: str) -> str | None:
    """SQL counting the cells that step `n` of a plan changes, inside the plan's chain: one pass
    over the step's SELECT with the old cells next to the new ones, as a preview counts "changed".
    None for a step that rewrites no cells, or whose cells cannot be compared."""
    if step["op"] not in steps.CELL_CHANGING:
        return None
    try:
        compared, kept = steps.compare_step(step, steps.StepCtx(_relation(n - 1), plan.columns[n - 1], table))
        if not kept:
            return "0"
        described = cur.execute(f"DESCRIBE {plan.chain(n - 1)} {compared}").fetchall()
    except (UserError, duckdb.Error):
        return None
    tests = [differs for differs, _ in _compare({name: kind for name, kind, *_ in described}, kept)]
    return f"(SELECT {' + '.join(f'count(CASE WHEN {test} THEN 1 END)' for test in tests)} FROM ({compared}))"  # not FILTER: see _lost_sql


def effects(case: Case, nid: str, lane: str | None = None) -> dict[str, dict]:
    """What each step that ran did: {step id: {"rows_before", "rows_after", "sentence"}}.

    "sentence" is the step in plain words (`steps.describe`, with the count worked into a dedupe
    sentence). Cell edits and row deletions also carry "not_applied": how many of them found no row (the
    row was filtered out or changed upstream). A set_types step carries "lost": {column: n}, the
    filled cells it turned blank because they do not read as the new type - values the user loses;
    only columns that lost any are listed. A step that rewrites cells (steps.CELL_CHANGING) carries
    "cells": how many cells read differently after it, by the rule of a preview's "changed"
    (`_differs`). The cells are counted in a second pass, in what is left of BUILD_LIMIT_S after
    the rows are counted; when that is not enough, "cells" is left out. Steps after a failing step
    are left out. Cached per node hash. With a `lane`, a newer call on it stops the counting
    (`errors.Cancelled`).
    """
    with case.db(lane) as counting:
        started = time.monotonic()
        with case.db() as cur:  # planning, and building what is missing, is never done on a lane
            node_hash, built, memo = _built(case, cur, nid)
            state, recipe = _state(case, cur), case.recipe
            if node_hash in state.effects or built.table is None:
                return state.effects.get(node_hash, {})
            node = values.node_of(recipe, nid)
            inputs, _ = _gather(case, cur, state, recipe, _hashes(case, recipe), node, None, memo, True)
            functions.sync(case, cur, recipe)
            plan = _plan(case, cur, node, inputs)
            failing = built.error["step_id"] if built.error else None
            ran = []
            for step, _ in plan.steps:
                if step["id"] == failing:
                    break
                ran.append(step)
            rewritten = {}  # step id -> SQL counting the cells it changes
            for n, step in enumerate(ran, start=1):
                counted = _cells_sql(cur, plan, n, step, node["name"])
                if counted is not None:
                    rewritten[step["id"]] = counted
        selects, blanked = [f"(SELECT count(*) FROM {_relation(0)})"], []
        for n, step in enumerate(ran, start=1):  # the step reads relation n - 1 and gives relation n
            source = _relation(n - 1)
            blanked.append(steps.blanked(step, steps.StepCtx(source, plan.columns[n - 1], node["name"])))
            selects += [
                f"(SELECT count(*) FROM {_relation(n)})" if step["op"] in steps.ROW_CHANGING else "NULL",
                _not_applied(step, source) if step["op"] in steps.MERGED else "NULL",
                _lost_sql(blanked[-1], source) if blanked[-1] else "NULL",
            ]
        with time_limit(counting, BUILD_LIMIT_S, "BUILD_SECONDS"):
            answer = counting.execute(f"{plan.chain(len(ran))} SELECT {', '.join(selects)}").fetchone()
        result, before = {}, answer[0]
        for n, step in enumerate(ran):
            after, not_applied, lost = answer[1 + 3 * n : 4 + 3 * n]
            after = before if after is None else after  # only steps that can change the count are counted
            effect = result[step["id"]] = {"rows_before": before, "rows_after": after}
            if step["op"] in steps.MERGED:
                effect["not_applied"] = not_applied
            if step["op"] == "set_types" or blanked[n]:  # set_types, and a units step (the rows it left blank)
                effect["lost"] = {name: count for name, count in zip(blanked[n], lost or []) if count}
            effect["sentence"] = steps.describe(step, effect)
            before = after
        if rewritten:
            with time_limit(counting, BUILD_LIMIT_S - (time.monotonic() - started), "BUILD_SECONDS", BUILD_LIMIT_S) as out_of_time:
                try:
                    cells = counting.execute(f"{plan.chain(len(ran))} SELECT {', '.join(rewritten.values())}").fetchone()
                except duckdb.Error:
                    if not out_of_time.is_set():  # stopped by a newer call, or broken: nothing is remembered
                        raise
                else:
                    for sid, count in zip(rewritten, cells):
                        result[sid]["cells"] = count
        state.effects[node_hash] = result
        return result


_NUMBERS, _MOMENTS = {"int", "decimal"}, {"date", "datetime"}  # families whose values DuckDB compares with each other
_BLANK_STARTS = ", ".join(str(code) for code in sorted({0, *map(ord, WS.strip("'"))}))  # ascii() of a text that may be blank


def _maybe_blank(text: str) -> str:
    """A cheap test that every blank text passes (it is empty or starts with white space), so that
    the exact one, which costs a copy of the text, only runs on the few cells that pass it."""
    return f"({text} IS NULL OR ascii({text}) IN ({_BLANK_STARTS}))"


def _differs(was: str, now: str, before: str, after: str) -> str:
    """SQL that is true when a cell reads differently after a step than before it; never NULL.
    `was` and `now` are the cell before and after, `before` and `after` their DuckDB types.

    A blank that stays blank is no change, whichever kind of blank it is. Where the type stays, or
    moves between numbers or between dates, the two values are compared. Text that becomes a
    number, a date or yes/no is unchanged when it already says that very value ("12.50" read as
    12.5); it is changed when it does not ("1,234" read as 1234, "3/15/2026" as a date), when it
    turns blank ("N/A"), and when a number loses the zeros in front of it ("007" read as 7). A
    value that becomes text is unchanged when the text is the way the value is written. Any other
    pair is compared as text. CASE runs each test only on the cells the tests before it left."""
    old, new = family(before), family(after)
    if old == "text" and new == "text":
        maybe = f"{_maybe_blank(was)} AND {_maybe_blank(now)}"
        blank = f"{blank_sql(was, 'text')} AND {blank_sql(now, 'text')}"
        return f"CASE WHEN {now} IS NOT DISTINCT FROM {was} THEN FALSE WHEN {maybe} THEN NOT ({blank}) ELSE TRUE END"
    if "other" not in (old, new) and (before == after or {old, new} <= _NUMBERS or {old, new} <= _MOMENTS):
        return f"({now} IS DISTINCT FROM {was})"
    if old == "text" and new != "other":
        read = "DOUBLE" if new in _NUMBERS else "TIMESTAMP" if new in _MOMENTS else after
        value = f"CAST({now} AS TIMESTAMP)" if new in _MOMENTS else now  # as a moment, so a time of day that is dropped shows
        zeros = f"regexp_matches({was}, '^\\s*[+-]?0[0-9]')" if new in _NUMBERS else "FALSE"
        return (
            f"CASE WHEN {_maybe_blank(was)} AND {blank_sql(was, 'text')} THEN {now} IS NOT NULL "
            f"WHEN {now} IS NULL THEN TRUE "
            f"WHEN TRY_CAST({was} AS {read}) IS DISTINCT FROM {value} THEN TRUE ELSE {zeros} END"
        )
    if new == "text" and old != "other":
        written = f"CAST({was} AS VARCHAR) IS DISTINCT FROM {now}"
        return f"CASE WHEN {was} IS NULL THEN NOT {blank_sql(now, 'text')} ELSE {written} END"
    return f"(CAST({was} AS VARCHAR) IS DISTINCT FROM CAST({now} AS VARCHAR))"


def _compare(types: dict[str, str], kept: dict[str, str]) -> list[tuple[str, str]]:
    """For a step's SELECT with the old cells in hidden columns (`steps.compare_step`), per column
    the step writes anew: (SQL that is true where the cell reads differently, SQL of the cell as it
    is stored afterwards). `types` are the DuckDB types of the columns of that SELECT."""
    found = []
    for name, hidden in kept.items():
        plain = _plain_type(types[name])
        now = f"CAST({qi(name)} AS {plain})" if plain else qi(name)
        found.append((_differs(hidden, now, types[hidden], plain or types[name]), now))
    return found


def _examples(found: list[tuple[str, int, list[dict] | None]]) -> list[dict]:
    """Up to EXAMPLES changed cells as {"rid", "col", "before", "after"}: one per kind of change
    (a column going from one value to another), the most common kind first, each from a row of
    its own - the first row in display order that shows the kind and is not used yet.

    `found` is (column, how many of its cells change, a pool of those cells as {"r", "o", "b",
    "a"}) per column. A pool that does not hold every changed cell of its column is a fair draw
    of them, so a kind counts for its share of the pool times the column's changes."""
    kinds: list[tuple[float, int, int, str, Any, Any, list[dict]]] = []
    for position, (name, count, pool) in enumerate(found):
        grouped: dict[tuple, list[dict]] = {}
        for one in sorted(pool or [], key=lambda one: one["o"]):
            grouped.setdefault((cell(one["b"]), cell(one["a"])), []).append(one)
        for (before, after), rows in grouped.items():
            kinds.append((-len(rows) * count / len(pool), rows[0]["o"], position, name, before, after, rows))
    examples, used = [], set()
    for _, _, _, name, before, after, rows in sorted(kinds, key=lambda kind: kind[:3]):
        row = next((one for one in rows if one["r"] not in used), None)
        if row is not None:
            used.add(row["r"])
            examples.append({"rid": row["r"], "col": name, "before": before, "after": after})
        if len(examples) == EXAMPLES:
            break
    return examples


def _changes(cur: duckdb.DuckDBPyConnection, compared: str, kept: dict[str, str]) -> tuple[int, list[dict]]:
    """(rows in which a cell reads differently after the step, examples of such cells), from one
    pass over the step's SELECT with the old cells next to the new ones (`steps.compare_step`).
    Per column that the step writes anew: its changed cells are counted, and EXAMPLE_POOL of them
    are drawn - the ones whose row identity hashes lowest, which is a fair draw and the same one
    every time."""
    if not kept:
        return 0, []
    types = {name: kind for name, kind, *_ in cur.execute(f"DESCRIBE {compared}").fetchall()}
    pairs, counts = [], []  # per column: is the cell changed (d<n>) and the cell itself (c<n>); then what is asked of them
    for n, ((differs, now), hidden) in enumerate(zip(_compare(types, kept), kept.values())):
        pairs.append(f"{differs} AS d{n}")
        pairs.append(f"{{'r': {RID}, 'o': {ORD}, 'b': {hidden}, 'a': {now}}} AS c{n}")
        counts.append(f"count(CASE WHEN d{n} THEN 1 END), min_by(c{n}, CASE WHEN d{n} THEN h END, {EXAMPLE_POOL})")  # not FILTER: see _lost_sql
    anywhere = " OR ".join(f"d{n}" for n in range(len(kept)))
    answer = cur.execute(
        f"SELECT count(CASE WHEN {anywhere} THEN 1 END), {', '.join(counts)} "
        f"FROM (SELECT {', '.join(pairs)}, hash({RID}) AS h FROM ({compared}))"
    ).fetchone()
    found = [(name, answer[1 + 2 * n], answer[2 + 2 * n]) for n, name in enumerate(kept)]
    return answer[0], _examples(found)


def preview(case: Case, nid: str, op: str, params: dict, lane: str | None = None, step_id: str | None = None) -> dict:
    """What a new step at the end of the node would do, without saving anything:
    {"ok", "error"?, "rows_before", "rows_after", "columns", "sample", "changed", "examples"};
    sample rows are [rid, value, ...] like a page of rows.

    "changed" is the number of rows, among those the step leaves in the table, in which at least
    one cell reads differently afterwards (`_differs` says when: a blank that stays blank, or a
    value that only gets another type, is no change). Rows are followed by their identity and
    columns by their name, so only columns the step writes anew where they stand can count: a
    step that only adds, removes, renames or moves columns, or only removes or sorts rows, changes
    0 rows - what it removes shows in "rows_before" and "rows_after", what it adds in "columns".

    "examples" are up to 5 of the changed cells, {"rid", "col", "before", "after"} with the values
    encoded like the cells of "sample": one per kind of change (a column going from one value to
    another), the most common kind first, no two from the same row. With more than 1,000 changed
    cells in a column the kinds are ranked on a fair draw of 1,000 of them.

    For set_types also "lost": {column: n}, the filled cells that would turn blank (see
    `effects`). A step that does not work gives "ok": false with "error", "changed": None and no
    examples. With a `lane` (the form previews on "preview"), a newer call on it stops this one
    (`errors.Cancelled`).

    With `step_id`, what a change to that step would do where it stands: `op` and `params` are
    its new settings, and everything - "rows_before", "changed", the examples - is measured
    against the table just before that step, not against the table that already holds it.
    NotFound for a step that is not there; UserError when a step before it does not work."""
    with case.db(lane) as cur:
        with case.db() as building:  # the table itself is never built on a lane: a stopped build would look like a failed one
            if step_id is None:
                built = _built(case, building, nid)[1]
            else:
                node = nodes.get_node(case.recipe, nid)
                built = _cut(case, building, nid, node["steps"].index(steps.get_step(node, step_id)))
        if built.table is None:
            raise UserError(built.error["message"])
        if step_id is not None and built.error:
            raise UserError(
                f"An earlier step fails: {built.error['message']}",
                "Fix or remove it first.",
            )
        step = values.filled_step(case.recipe, {"op": op, "params": params})
        functions.sync(case, cur, case.recipe)
        nothing = {"rows_after": None, "columns": None, "sample": [], "changed": None, "examples": []}
        answer = {"ok": False, "rows_before": built.rows, **nothing}
        try:
            name = case.recipe["nodes"][nid]["name"]
            ctx = steps.StepCtx(built.table, built.columns, name)
            if op == pyrun.OP:  # its code runs on a cursor of its own (what it stores is never made on a lane); the step reads the answer
                with case.db() as running:
                    ctx = steps.StepCtx(pyrun.table_of(case, running, case.recipe["nodes"][nid], step, f"SELECT * FROM {built.table}"), built.columns, name)
            select = steps.compile_step(step, ctx)
            shown = columns_of(cur, select)
            blanked = steps.blanked(step, ctx)
            compared, kept = steps.compare_step(step, ctx)
            with time_limit(cur, BUILD_LIMIT_S, "BUILD_SECONDS"):
                after = cur.execute(f"SELECT count(*) FROM ({select})").fetchone()[0]
                first = f"SELECT {RID}, {_plain_columns(cur, select)} FROM ({select}) ORDER BY {ORD} LIMIT {PREVIEW_ROWS}"
                sample = cur.execute(first).fetchall()
                lost = cur.execute(f"SELECT {_lost_sql(blanked, built.table)}").fetchone()[0] if blanked else []
                changed, examples = _changes(cur, compared, kept)
        except UserError as exc:
            return {**answer, "error": exc.sentence()}
        except duckdb.Error as exc:
            return {**answer, "error": db_error(exc, steps.subject(step), typed=step.get("op") in steps.TYPED).sentence()}
        answer.update(ok=True, rows_after=after, columns=shown, sample=cells(sample), changed=changed, examples=examples)
        if op == "set_types" or blanked:  # set_types, and a units step (the rows it would leave blank)
            answer["lost"] = {name: count for name, count in zip(blanked, lost) if count}
        return answer
