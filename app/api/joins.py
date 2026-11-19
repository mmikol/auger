"""Routes for combining tables (SPEC 7, 13, 14): the columns two tables can be joined on, what a
join would do before it is built, the joins worth suggesting on the canvas, and the first rows of
a table that does not exist yet.

    POST C/join/suggest      {"left", "right"}  ->  {"pairs": [...]}             joins.suggest, best first
    POST C/join/preview      {"left", "right", "on", "how"?, "match"?, "take"?}
                             ->  the answer of joins.preview plus "sample" (the first 20 rows of the
                                 join, each [rid, value, ...] like a page of rows) and "sample_columns"
                                 ([{"name", "type", "family"}] of those rows)
    GET  C/join/suggestions  ->  {"edges": [{"from", "to", "on": [{"left", "right"}], "score", "label",
                                 "found", "why"}], "pending": pairs of tables not looked at yet}
    POST C/nodes/preview     {"kind", "inputs", "params"}
                             ->  {"ok": true, "columns", "rows": [[rid, value, ...]], "total"}, or
                                 {"ok": false, "error": {"message", "hint", "code"}, "columns": null,
                                 "rows": [], "total": null}

    POST C/nodes/{nid}/branch    {"where": Filter, "at"?}  ->  state + "ids": [yes, no]   two tables, one undo step
    POST C/nodes/{nid}/add-rows  {"rows": [[cell, ...]] | [{column: cell}]}  ->  state + "step_id"

`left`, `right`, `from`, `to` and `inputs` are node ids of the saved recipe; `left`, `right` and every
item of `inputs` may also be {"table": id, "at": step id | "start"}: the table as it leaves that step
(SPEC 16.4). Join previews also take "one" and "prefix", and pairs with an "op". The previews save nothing.

A table that does not exist yet is written by the real node code (`trial`: nodes.clean_params,
then nodes.base_sql over the built inputs), so its columns, their names and its rows are the ones
the table will have once it is created, and what is wrong with it is said in the words the table
itself would use. The SQL console (app/api/sql.py) reads its answer the same way.

Lanes: every POST here reads X-Lane (the join sheet sends "join", the other sheets "preview"). The
lane is entered first and the engine is called inside it, on its own cursor: a newer request stops
the statements of the older one at once, and a table being built is never stopped. An answer that
takes longer than READ_LIMIT_S is stopped: "That took too long. Narrow it down with a filter first."

The suggested joins (the dashed edges of the canvas): for every pair of built tables that nothing
connects yet, the best key joins.suggest finds, when it scores above EDGE_SCORE; at most EDGES_MAX
edges, best first. An edge goes "from" the table whose rows the key does not identify "to" the one
it looks up, with "on" in that direction; "found" (0-1) is the share of the "from" rows that find a
partner when keys are compared exactly, as a new join compares them, and "label" says it the way
the canvas shows it ("code = Item Code · 97% found"); "why" is the sentence of joins.suggest.
They are looked for in the background of the canvas: one call works for about SUGGEST_BUDGET_S on
pairs it has not seen and the next call goes on from there ("pending" says how many pairs are left,
so the canvas asks again while it is above 0). What was found is remembered per pair of table
hashes, so it is never worked out twice for the same data, and the case is never held longer than
one pair takes. X-Lane is not read: nothing should stop this work, and it stops nothing.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator

import duckdb
from fastapi import APIRouter, Body, Depends, Response

from app import cases, engine, joins, nodes, ops_combine
from app.api import request_lane, state_response
from app.case import Case
from app.config import limits
from app.errors import UserError
from app.sqlutil import HIDDEN, ORD, RID, cells, db_error, family, json_response, norm, qi, time_limit

router = APIRouter(prefix="/api/cases/{case_id}")

SAMPLE_ROWS = 20  # rows shown of a join or a table that does not exist yet
READ_LIMIT_S = limits.READ_SECONDS  # one answer may work this long before it is stopped (AUGER_READ_SECONDS)
SUGGEST_BUDGET_S = limits.JOIN_SUGGEST_SECONDS  # how long one call for the suggested joins keeps starting on pairs of tables
PAIR_LIMIT_S = limits.JOIN_PAIR_SECONDS  # a pair of tables that takes longer than this to compare is not suggested
FIRST_CELLS = limits.JOIN_PREVIEW_CELLS  # a table with more cells is first compared on as many cells of its first rows
EDGE_SCORE = 0.6  # a suggestion must score above this to be drawn on the canvas
EDGES_MAX = limits.JOIN_SUGGESTIONS  # AUGER_JOIN_SUGGESTIONS
REMEMBERED_PAIRS = 600  # pairs of table hashes whose suggestion is kept
DATABASE_FAULTS = (duckdb.InternalException, duckdb.FatalException)  # the database itself broke: not the user's doing


@contextmanager
def reading(cur: duckdb.DuckDBPyConnection, subject: str | None = None, seconds: float | None = None) -> Iterator[None]:
    """The statements of one answer on `cur`. Once the block has run for `seconds` (READ_LIMIT_S
    unless given), whatever runs on the cursor is stopped, and stopped again until the block ends
    (the time may be up between two statements); the answer is then "That took too long." Every
    other database error comes back in plain words about `subject` (what the user wrote, such as
    "The query")."""
    try:
        with time_limit(cur, READ_LIMIT_S if seconds is None else seconds):
            yield
    except DATABASE_FAULTS:
        raise
    except duckdb.InterruptException as exc:
        raise db_error(exc) from None
    except duckdb.Error as exc:
        raise db_error(exc, subject) from None


# ---------------------------------------------------------------- a table that does not exist yet


@dataclass
class Trial:
    """A table that is not saved: the node it would be, the tables it reads, the SQL the real node
    code writes for it and the visible columns it would have."""

    node: dict
    given: list[nodes.Input]
    base: str
    columns: list[dict]


def _input(case: Case, nid: str, so: str = "this table cannot be built", at: str | None = None) -> nodes.Input:
    """A table of the saved recipe as a node reads it, built now if needed (on the engine's cursor).
    With `at`, the table as it leaves that step ("start": before its first step)."""
    name = nodes.get_node(case.recipe, nid)["name"]
    try:
        return nodes.Input(nid, name, engine.ensure_at(case, nid, at), engine.columns_at(case, nid, at))
    except UserError:
        raise UserError(f"{name} has a problem, so {so}. Fix {name} first.") from None


def _one(case: Case, ref: Any, so: str) -> nodes.Input:
    """One table named the way a request names an input: its id, or {"table": id, "at": step id}."""
    ids, spots = nodes._split([ref])
    nodes.get_node(case.recipe, ids[0])  # NotFound for a table that is not there
    return _input(case, ids[0], so, (nodes._spots(case.recipe, "join", ids, spots) or [None])[0])


def _stored(kind: str) -> str:
    """The type a column is stored as: the engine keeps time zones as plain date-times and enums as text."""
    return "TIMESTAMP" if kind == "TIMESTAMP WITH TIME ZONE" else "VARCHAR" if kind.startswith("ENUM") else kind


def _shown(column: dict) -> str:
    """SQL for a column of a trial table in the form it is stored and travels to the screen."""
    value = qi(column["name"])
    if column["type"] in ("TIMESTAMP", "VARCHAR"):  # what `_stored` turns other types into
        value = f"CAST({value} AS {column['type']})"
    if column["family"] in ("date", "datetime"):
        return f"CASE WHEN isfinite({value}) THEN {value} END"
    return f"CAST({value} AS VARCHAR)" if column["family"] == "other" else value


def trial(
    case: Case, cur: duckdb.DuckDBPyConnection, kind: Any, inputs: Any, params: Any, so: str = "this table cannot be built"
) -> Trial:
    """The table that `nodes.add_node(case, kind, inputs, params)` would add, without adding it.

    Call it inside `case.db(...)`, with that block's cursor. UserError, in the words the table
    itself would show, when its settings are wrong, do not fit its inputs, or an input cannot be
    built (`so` ends that sentence: "<input> has a problem, so <so>.")."""
    inputs, spots = nodes._split([] if inputs is None else inputs)
    inputs, params = nodes.clean_params(case, case.recipe, kind, inputs, {} if params is None else params)
    spots = nodes._spots(case.recipe, kind, inputs, spots) or [None] * len(inputs)
    name = nodes.default_name(case.recipe, case.files, kind, inputs, params)
    node = {"id": "", "name": name, "kind": kind, "inputs": inputs, "params": params, "steps": []}
    given = [_input(case, nid, so, at) for nid, at in zip(inputs, spots)]
    try:
        base = nodes.base_sql(node, nodes.NodeCtx(case, cur, given))
        described = cur.execute(f"DESCRIBE SELECT * FROM (\n{base}\n)").fetchall()
    except DATABASE_FAULTS:
        raise
    except duckdb.Error as exc:
        raise db_error(exc, nodes.subject(node)) from None
    columns = [
        {"name": row[0], "type": _stored(row[1]), "family": family(_stored(row[1]))} for row in described if row[0] not in HIDDEN
    ]
    return Trial(node, given, base, columns)


def first_rows(cur: duckdb.DuckDBPyConnection, table: Trial, limit: int = SAMPLE_ROWS) -> list[list]:
    """The first rows of a trial table in display order, each [rid, value, ...] like a page of rows."""
    items = "".join(f", {_shown(column)}" for column in table.columns)
    found = cur.execute(f"SELECT {RID}{items} FROM (\n{table.base}\n) ORDER BY {ORD} LIMIT {int(limit)}").fetchall()
    return cells(found)


def rows_and_total(cur: duckdb.DuckDBPyConnection, table: Trial, limit: int = SAMPLE_ROWS) -> tuple[list[list], int]:
    """(the first `limit` rows of a trial table, how many rows it has in all). A table that turns
    out to have no more rows than `limit` is worked out only once."""
    rows = first_rows(cur, table, limit + 1)
    if len(rows) <= limit:
        return rows, len(rows)
    return rows[:limit], cur.execute(f"SELECT count(*) FROM (\n{table.base}\n)").fetchone()[0]


# ---------------------------------------------------------------- one join, before it is built


def _side(source: nodes.Input, columns: list[dict] | None = None) -> dict:
    return {"name": source.name, "table": source.table, "columns": source.columns if columns is None else columns}


def suggest(case: Case, left: Any, right: Any, lane: str | None = None) -> list[dict]:
    """The key pairs two tables of the case could be joined on, best first (joins.suggest)."""
    with case.db(lane) as cur:
        a, b = (_one(case, ref, "its columns cannot be compared") for ref in (left, right))
        with reading(cur):
            return joins.suggest(cur, a.table, a.columns, b.table, b.columns)


def _start_of(case: Case, cur: duckdb.DuckDBPyConnection, table: Trial) -> Trial:
    """A join whose first rows are the first rows of `table` and that is quicker to work out.

    A join that keeps every row of its left table gives its rows in the left table's order, at
    least one for each left row, and rows of the right table alone come last. Its first
    SAMPLE_ROWS rows are therefore the first rows of the same join over the first SAMPLE_ROWS
    rows of the left table, which the real join code writes just the same. The other joins may
    need any number of left rows to fill a sample, so they are worked out whole."""
    settings = table.node["params"]
    if settings["how"] not in ("left", "full") or any(joins.pair_op(pair) == "nearest_before" for pair in settings["on"]):
        return table
    left, right = table.given
    first = nodes.Input(left.id, left.name, f"(SELECT * FROM {left.table} ORDER BY {ORD} LIMIT {SAMPLE_ROWS})", left.columns)
    return Trial(table.node, [first, right], nodes.base_sql(table.node, nodes.NodeCtx(case, cur, [first, right])), table.columns)


def preview(case: Case, body: dict, lane: str | None = None) -> dict:
    """What the join described by `body` would do (joins.preview), with the first rows of the
    table it would make, written by the code that builds the join."""
    params = {key: body[key] for key in ("how", "on", "match", "take", "ignore_case", "one", "prefix") if key in body}
    with case.db(lane) as cur:
        table = trial(case, cur, "join", [body.get("left"), body.get("right")], params, "the join cannot be worked out")
        settings, (left, right) = table.node["params"], table.given
        with reading(cur):
            found = joins.preview(
                cur, _side(left), _side(right), settings["on"], settings["how"], settings["match"], settings["take"],
                settings["one"], settings["prefix"],
            )
            try:
                sample = first_rows(cur, _start_of(case, cur, table))
            except (duckdb.InterruptException, *DATABASE_FAULTS):
                raise
            except duckdb.Error:  # the counts are still worth showing
                sample = []
                found["warnings"].append({"level": "info", "message": "The first rows of the result could not be shown."})
    return {**found, "sample": sample, "sample_columns": table.columns}


def preview_table(case: Case, body: dict, lane: str | None = None) -> dict:
    """The first rows of the table that POST C/nodes with the same body would add, and how many
    rows it would have. What is wrong with it comes back as {"ok": False, "error": {...}}."""
    with case.db(lane) as cur:
        try:
            table = trial(case, cur, body.get("kind"), body.get("inputs"), body.get("params"))
            with reading(cur, nodes.subject(table.node)):
                rows, total = rows_and_total(cur, table)
        except UserError as exc:
            return {"ok": False, "error": exc.payload()["error"], "columns": None, "rows": [], "total": None}
    return {"ok": True, "columns": table.columns, "rows": rows, "total": total}


# ---------------------------------------------------------------- the joins suggested on the canvas


class _Remembered(OrderedDict):
    """What was found for pairs of table hashes; the pairs looked at longest ago go first."""

    def keep(self, key: tuple[str, str], value: dict | None) -> None:
        self[key] = value
        self.move_to_end(key)
        while len(self) > REMEMBERED_PAIRS:
            self.popitem(last=False)


def _built_from(recipe: dict) -> dict[str, set[str]]:
    """For every table, the tables it is built from, directly or through other tables."""
    found: dict[str, set[str]] = {}

    def of(nid: str) -> set[str]:
        if nid not in found:
            found[nid] = set()
            for source in recipe["nodes"][nid]["inputs"]:
                found[nid] |= {source} | of(source)
        return found[nid]

    for nid in recipe["nodes"]:
        of(nid)
    return found


def _open_pairs(recipe: dict, ready: dict[str, dict], hashes: dict[str, str]) -> list[tuple[str, str]]:
    """The pairs of built tables that nothing connects yet, the quickest to compare first. Two
    tables are connected when one is built from the other or some table is built from both; two
    tables holding the same data (a copy) are not worth a suggestion either."""
    sources = _built_from(recipe)
    ids = [nid for nid in recipe["nodes"] if nid in ready]

    def connected(a: str, b: str) -> bool:
        return a in sources[b] or b in sources[a] or any(a in used and b in used for used in sources.values())

    def cost(pair: tuple[str, str]) -> int:
        return sum((ready[nid]["rows"] or 0) * len(ready[nid]["columns"]) for nid in pair)

    pairs = [
        (a, b) for i, a in enumerate(ids) for b in ids[i + 1 :] if hashes[a] != hashes[b] and not connected(a, b)
    ]
    return sorted(pairs, key=cost)


def _key_text(on: list[dict]) -> str:
    """"code = Item Code", or just the name when both tables call the column the same."""
    return " and ".join(
        pair["left"] if norm(pair["left"]) == norm(pair["right"]) else f"{pair['left']} = {pair['right']}" for pair in on
    )


def _percent(part: int, whole: int) -> int:
    """part / whole as a whole percentage that never rounds some to 0 or almost all to 100."""
    if not whole or not part:
        return 0
    return 100 if part == whole else min(99, max(1, round(100 * part / whole)))


def _first_rows_of(source: nodes.Input, rows: int) -> str:
    """The table itself, or its first rows when it holds more than FIRST_CELLS cells."""
    fit = FIRST_CELLS // max(1, len(source.columns))
    return source.table if rows <= fit else f"(SELECT * FROM {source.table} LIMIT {fit})"


def _keys_of(found: list[dict]) -> list[list[str]]:
    """The left and the right columns that suggestions name."""
    pairs = [pair for item in found for pair in (item["pairs"] if "pairs" in item else [[item["left"], item["right"]]])]
    return [[pair[side] for pair in pairs] for side in (0, 1)]


def _suggested(cur: duckdb.DuckDBPyConnection, left: nodes.Input, right: nodes.Input, rows: tuple[int, int]) -> list[dict]:
    """joins.suggest for the canvas. Comparing every column of a big table with every column of
    another takes long, so a big table is looked at twice: its first rows show which columns
    could be keys at all, then only those columns are compared in full. Every number of the
    answer is counted on whole tables; the first rows only choose what is counted."""
    first = [_first_rows_of(left, rows[0]), _first_rows_of(right, rows[1])]
    found = joins.suggest(cur, first[0], left.columns, first[1], right.columns)
    if first == [left.table, right.table] or not found:
        return found
    names = _keys_of(found)
    columns = [[column for column in source.columns if column["name"] in named] for source, named in zip((left, right), names)]
    return joins.suggest(cur, left.table, columns[0], right.table, columns[1])


def _edge(cur: duckdb.DuckDBPyConnection, left: nodes.Input, right: nodes.Input, rows: tuple[int, int]) -> dict | None:
    """The join worth suggesting between two tables, or None. It starts from the table whose rows
    the key does not identify (the other one is looked up); "found" is the share of that table's
    rows that find a partner when the keys are compared exactly, as a new join compares them."""
    found = _suggested(cur, left, right, rows)
    best = next((item for item in found if item["score"] > EDGE_SCORE and item["unique"]), None)
    if best is None:
        return None
    pairs = best["pairs"] if "pairs" in best else [[best["left"], best["right"]]]
    swapped = best["unique"] == "left" or (best["unique"] == "both" and rows[1] > rows[0])
    start, other = (right, left) if swapped else (left, right)
    on = [{"left": b, "right": a} if swapped else {"left": a, "right": b} for a, b in pairs]
    keys = [[source.col(pair[word]) for pair in on] for source, word in ((start, "left"), (other, "right"))]
    report = joins.preview(cur, _side(start, keys[0]), _side(other, keys[1]), on, "left", "exact", [])
    matched, total = report["left"]["matched_rows"], report["left"]["rows"]
    return {
        "start": start.id,
        "on": on,
        "score": best["score"],
        "label": f"{_key_text(on)} · {_percent(matched, total)}% found",
        "found": round(matched / total, 4) if total else 0.0,
        "why": best["why"],
    }


def _look(case: Case, pair: tuple[str, str], hashes: dict[str, str], ready: dict[str, dict]) -> tuple[bool, dict | None]:
    """(looked, edge) for one pair of tables. Not looked at when a table changed since the call
    began or cannot be read: a later call sees it as it is then."""
    with case.db() as cur:
        now = engine.hashes(case)
        if any(now.get(nid) != hashes[nid] for nid in pair):
            return False, None
        try:
            left, right = (_input(case, nid) for nid in pair)
        except UserError:
            return False, None
        try:
            with reading(cur, seconds=PAIR_LIMIT_S):
                return True, _edge(cur, left, right, (ready[pair[0]]["rows"] or 0, ready[pair[1]]["rows"] or 0))
        except UserError:  # too slow, or the database refused it: this pair is not suggested
            return True, None


def suggestions(case: Case, budget_s: float | None = None) -> dict:
    """The joins to draw as dashed edges: the best key for each pair of tables that nothing
    connects yet, when it scores above EDGE_SCORE; the EDGES_MAX best of them.

    One call works on pairs it has not seen for about `budget_s` seconds (SUGGEST_BUDGET_S unless
    given): the pairs come quickest first, and after the first a pair is only started when one as
    slow as the pair before it would still end in time. "pending" counts the pairs left for the
    next call. Tables that are not built yet are left out."""
    started, budget_s = time.monotonic(), SUGGEST_BUDGET_S if budget_s is None else budget_s
    last = None  # how long the pair before took
    with case.lock:
        recipe, hashes = case.recipe, engine.hashes(case)
        ready = {nid: status for nid, status in engine.statuses(case, 0.0).items() if status["columns"] is not None}
    remembered: _Remembered = case.memo.setdefault("join_suggestions", _Remembered())
    edges, pending = [], 0
    for pair in _open_pairs(recipe, ready, hashes):
        key = tuple(sorted(hashes[nid] for nid in pair))
        if key not in remembered:
            begun = time.monotonic()
            if budget_s <= 0 or (last is not None and begun - started + last > budget_s):
                pending += 1
                continue
            with case.lock:  # a call that waited here while another one looked at the pair finds it done
                if key not in remembered:
                    looked, edge = _look(case, pair, hashes, ready)
                    if looked:
                        remembered.keep(key, None if edge is None else {**edge, "start": hashes[edge["start"]]})
            last = time.monotonic() - begun
            time.sleep(0.001)  # between two pairs, let a request that waits for the case go first
        edge = remembered.get(key)
        if edge is not None:
            start, other = pair if hashes[pair[0]] == edge["start"] else pair[::-1]
            edges.append({"from": start, "to": other, **{name: value for name, value in edge.items() if name != "start"}})
    edges.sort(key=lambda edge: -edge["score"])
    return {"edges": edges[:EDGES_MAX], "pending": pending}


# ---------------------------------------------------------------- routes


@router.post("/join/suggest")
def post_suggest(case_id: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    return json_response({"pairs": suggest(cases.get(case_id), body.get("left"), body.get("right"), lane)})


@router.post("/join/preview")
def post_preview(case_id: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    return json_response(preview(cases.get(case_id), body, lane))


@router.get("/join/suggestions")
def get_suggestions(case_id: str) -> Response:
    return json_response(suggestions(cases.get(case_id)))


@router.post("/nodes/preview")
def post_preview_table(case_id: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    return json_response(preview_table(cases.get(case_id), body, lane))


@router.post("/nodes/{nid}/branch")
def post_branch(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """Split a table in two by a condition: two tables that read it as it leaves the step "at",
    one keeping the rows where "where" holds, one the others; state + "ids": [yes, no]."""
    case = cases.get(case_id)
    return state_response(case, ids=ops_combine.split_in_two(case, nid, body.get("where"), body.get("at")))


@router.post("/nodes/{nid}/add-rows")
def post_add_rows(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """Rows typed by hand, added under a table: "rows" is [[cell, ...]] in the order of its columns,
    or [{column: cell}]; state + "step_id"."""
    case = cases.get(case_id)
    return state_response(case, step_id=ops_combine.add_rows(case, nid, body.get("rows")))
