"""Reading a table (SPEC 4, 5, 6, 13, 14): a page of rows, the values of a column, the footer
numbers, the profile, the checks, and finding a typed value anywhere in the case.

Public API. `case` is the open Case and `nid` a node id of its saved recipe (NotFound otherwise).
`filter` is a Filter of SPEC 2.1 (it may name the hidden "__rid", as the "show" filters of the
checks do), `q` the grid's text search, `at` a step id of the node ("the table as it was after
that step", engine.ensure_at) and `lane` the lane of the request (see Case.db).

    page(case, nid, offset=0, limit=200, sort=None, filter=None, q=None, at=None, lane=None)
        -> {"columns": [{"name", "type", "family"}], "rows": [[rid, value, ...]], "offset": int,
            "total": rows in the table, "matched": rows passing filter and q,
            "edited": {rid: [columns typed by hand]},          # only rows of this page
            "search": the Filter that q stands for, or None}
    values(case, nid, col, filter=None, q=None, limit=200, at=None, lane=None)
        -> {"values": [{"value", "n"}], "distinct", "blank"}   # profile.column_values; q searches the values
    aggregates(case, nid, col, filter=None, q=None, at=None, lane=None)
        -> {"rows", "filled", "distinct"} + {"sum", "avg", "min", "max"} for numbers, {"min", "max"} for dates
    similar(case, nid, col, value, rid=None, at=None, lane=None) -> {"rows": int}
    table_profile(case, nid, filter=None, q=None, at=None, lane=None)
        -> {"rows", "total", "columns": [Column of profile.profile_table], "grain", "widths"}
    table_checks(case, nid, lane=None)
        -> {"grain", "receipt", "read_this": [text], "checks": [Check of app.checks], "dismissed": [ids]}
    set_dismissed(case, nid, check_id, dismissed) -> {"dismissed": [ids]}
    checks_summary(case, budget_s=0.4) -> {"nodes": {nid: {"red": int, "amber": int, "note": int}}}
    search(case, q, limit=8, lane=None, budget_s=0.15)
        -> {"hits": [{"node", "table", "col", "value", "rows"}]}
    search_filter(q, columns) -> Filter | None
    pivot_at(case, nid, spec, at=None, limit=200, lane=None)   what a pivot board shows; nothing is saved
        -> {"columns", "rows": [[rid, value, ...]], "count": rows there are (the total row apart), "cut": more than
            `limit`, "total_row": the last row holds the totals (its rid is "total"), "fields": per column
            {"name", "role": "row", "dim": Dim} or {"name", "role": "value", "value": the number's name,
            "across": the value of the across column it is for} ("total": true instead, for a total column),
            "across": {"dim", "keys", "labels"} | None, "table": {"kind", "params"}}
        `spec` is {"rows": [Dim], "across": Dim | None, "values": [{"agg", "col", "name"?}] (default: a count),
        "show", "total_row", "total_col"}: with "across" a pivot table (nodes: the kind "pivot"), without it one
        row per group ("group"; a total row is worked out from the rows themselves, "show" and "total_col" need
        "across"). "table" is the table that `nodes.add_node(case, kind, [{"table": nid, "at": at}], params)`
        makes of it - "Continue with this table".
    stats_at(case, nid, columns=None, at=None, lane=None)      the numbers of the kind "describe", per column
        -> {"columns", "rows": [[column name, column name, type, filled, blank, different values, lowest, ...]]}
    pivot_table(spec) -> (kind, params)

The rules, in one place:

- Lanes. Every function that takes a lane enters it first (`with case.db(lane)`) and does all of
  its work inside: looking up the table - the engine builds on a cursor of its own, so a build is
  never stopped - and then its own statements on the lane's cursor, which a newer call on the lane
  stops at once. The older call ends with errors.Cancelled, which is left alone.
- Order. Without a sort, rows come in display order (`__ord`). A sort is [{"col", "dir": "asc" |
  "desc"}, ...] and follows the sort step: text ignores case, blanks come last whatever the
  direction, ties keep display order. Numbers and dates that are not finite count as blank here,
  as they do in the profile and on screen.
- Search. `q` (trimmed; nothing typed = no search) finds the rows where a visible column contains
  the text, ignoring case. Numbers and dates are searched in their plain form (24070, 12.5,
  2026-03-09, 2026-03-09 14:30:00), so thousands separators typed into the search are ignored for
  number columns and letters never find a number or a date; a yes/no column is found by "yes" and
  "no". The search is exactly the Filter `search_filter(q, columns)` returns, which a page carries
  as "search": recorded in a filter step next to the page's own filter ({"all": [filter, search]}),
  it keeps the very rows that "matched" counts.
- Values travel in the JSON shape of SPEC 1.5 (sqlutil.cell). Text travels as it is stored, also
  when it is only white space. A number or date that is not finite travels as blank, a 4-byte
  decimal as the database writes it (0.1), and a column of a type without a family as the text the
  filter model compares it by.
- A condition only ever stands where it can see nothing but the table, so a typed condition that
  names no column of the table is refused, whatever names the queries give their own columns.
- Speed. Tables are stored in display order, which is checked once per table: the plain page is then
  read by row position and costs the same at row 1,900,000 as at the top. Every other page sorts
  row positions only and fetches just its own rows. "matched" is counted once per table and
  condition and remembered; when at most 5,000 rows pass, so are their positions, and paging or
  sorting through the result of a search, its footer, its value lists and its profile read those
  rows by position instead of searching again (no row at all when nothing passed). The profile is
  remembered per table and condition, the checks per table. All of it lives in `case.memo` under
  the table's hash and the condition's own text, so it can never outlive the data it was counted
  on, nor answer for another search or filter.
- One answer to "what is one row": every "grain" here is `profile.grain`'s. The checks' own key and
  count ride along as "checks_keys" and "checks_repeats".
- The checks of a table read from a file see the file's original text, except where the user has
  spoken since: a cell typed by hand has no original text any more, and neither has a column that
  a step blanks by rule. A cell the user emptied is therefore never reported as unreadable.
- A filter or sort the database cannot run is a UserError in plain words.
"""

from __future__ import annotations

import re
import time
from array import array
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator

import duckdb

from app import checks, dims, engine, filters, ingest, nodes, profile, steps
from app.case import Case
from app.config import limits
from app.errors import UserError
from app.scripts import plain
from app.sqlutil import (
    MAX_SAFE_INT,
    ORD,
    RID,
    WS,
    blank_sql,
    cell,
    cells,
    columns_of,
    db_error,
    find_column,
    lit,
    missing_column,
    norm,
    qi,
    time_limit,
)

PAGE_ROWS = limits.PAGE_ROWS  # rows in a page when the request does not say (AUGER_PAGE_ROWS)
PAGE_MAX = limits.PAGE_MAX  # most rows one page returns (SPEC 14; AUGER_PAGE_MAX)
POSITIONS_MAX = 5000  # the rows passing a condition are remembered one by one when they are at most this many
QUERY_LIMIT_S = limits.READ_SECONDS  # one read may run this long before it is stopped (AUGER_READ_SECONDS)
SUMMARY_BUDGET_S = 0.4  # the canvas badges: how long one call keeps checking tables it has not seen yet
SEARCH_BUDGET_S = 0.15  # the command palette: how long one call keeps reading value lists
SEARCH_HITS = limits.SEARCH_HITS  # AUGER_SEARCH_HITS
SEARCH_HITS_MAX = limits.SEARCH_HITS_MAX  # AUGER_SEARCH_HITS_MAX
LABEL_MAX = limits.SEARCH_VALUES_MAX  # a column with more different values is not searched from the palette (AUGER_SEARCH_VALUES_MAX)
LABEL_SAMPLE = limits.SEARCH_SAMPLE_ROWS  # rows looked at first to tell such columns apart without reading them whole
CHECK_ID_MAX = 400  # characters; longer than any id the checks write
LEVELS = ("red", "amber", "note")
RID_COLUMN = {"name": RID, "type": "VARCHAR", "family": "text"}  # lets a filter name the hidden row id
YES_NO = (("yes", True), ("no", False))  # what a yes/no value is called on screen, and so in a search

_DIGITS = "0123456789"
_HOLDS = {  # the characters the plain text of a value that shows on screen can hold, lower-cased, by family
    "int": _DIGITS + "-",
    "decimal": _DIGITS + "-+.e",  # 1.5e-07
    "date": _DIGITS + "- ()bc",  # 0044-03-15 (BC)
    "datetime": _DIGITS + "- ()bc:.",
}
_WIDE_DECIMAL = re.compile(r"DECIMAL\((\d+),")
_WS_CODES = ", ".join(str(ord(char)) for char in WS[1:-1])  # WS is a quoted SQL literal; these are its characters
_SAYS_BLANK = re.compile(r"[\s(]*null[\s)]*", re.IGNORECASE)  # an expression that is nothing but "no value"
_FAULTS = (duckdb.InternalException, duckdb.FatalException)  # the database itself broke: not the user's doing


class _Lru(OrderedDict):
    """A small memory: the entries used longest ago go once it is full."""

    def __init__(self, size: int) -> None:
        super().__init__()
        self.size = size

    def find(self, key: Any) -> Any:
        if key not in self:
            return None
        self.move_to_end(key)
        return self[key]

    def keep(self, key: Any, value: Any) -> Any:
        self[key] = value
        self.move_to_end(key)
        while len(self) > self.size:
            self.popitem(last=False)
        return value


@dataclass
class _Memo:
    """What this module remembers about a case in this process, all of it by table hash."""

    facts: _Lru = field(default_factory=lambda: _Lru(128))  # table -> (rows, stored in display order)
    counts: _Lru = field(default_factory=lambda: _Lru(256))  # (table, condition) -> (rows that pass, their positions)
    profiles: _Lru = field(default_factory=lambda: _Lru(24))  # (table, condition or None) -> profile
    grains: _Lru = field(default_factory=lambda: _Lru(64))  # table -> what one row is
    checks: _Lru = field(default_factory=lambda: _Lru(32))  # table -> {"grain", "checks"}
    slow: _Lru = field(default_factory=lambda: _Lru(64))  # tables whose checks do not fit the badge budget
    marks: _Lru = field(default_factory=lambda: _Lru(16))  # table -> {column: ids of rows typed by hand}
    labels: _Lru = field(default_factory=lambda: _Lru(32))  # table -> the value lists the palette searches


def _memo(case: Case) -> _Memo:
    return case.memo.setdefault("rows", _Memo())


@dataclass
class _View:
    """The rows a request looks at: a table of the node, its visible columns and a condition."""

    node: dict
    table: str  # "x.m_<hash>"
    columns: list[dict]
    where: str | None = None  # compiled filter and search, or None for every row
    search: dict | None = None  # the Filter the text search stands for
    asked: str | None = None  # what the user wrote that a database error would be about

    @property
    def rows_sql(self) -> str:
        return f"{self.table} WHERE {self.where}" if self.where else self.table

    def col(self, name: Any) -> dict:
        column = find_column(self.columns, name)
        if column is None:
            raise missing_column(name, self.node["name"]) if isinstance(name, str) and name else UserError("Pick a column.")
        return column


# ---------------------------------------------------------------- the rows a request looks at


def search_filter(q: Any, columns: list[dict]) -> dict | None:
    """The Filter that the text search `q` stands for: a visible column contains the text.

    None when nothing is typed. Thousands separators are dropped for number columns ("4,000" finds
    4000), a yes/no column is found by what it is called on screen ("yes", "no" or a part of
    either), and a column whose values, as they show on screen, can never hold the text (a number
    column for "abc") is left out: it saves the time, and a number that is not finite - shown as
    blank - is not found under the name the database has for it.
    """
    text = q.strip() if isinstance(q, str) else ""
    if not text:
        return None
    low, tests = text.lower(), []
    for column in columns:
        name, fam = column["name"], column["family"]
        if fam == "bool":
            tests += [{"col": name, "op": "=", "value": flag} for word, flag in YES_NO if low in word]
            continue
        typed = plain(text) if fam in _HOLDS else text  # a number or a date typed with digits of any script (SPEC 48)
        wanted = typed.replace(",", "") if fam in ("int", "decimal") else typed
        if wanted and (fam not in _HOLDS or all(char in _HOLDS[fam] for char in wanted.lower())):
            tests.append({"col": name, "op": "contains", "value": wanted})
    return {"any": tests}


def _view(case: Case, nid: str, at: Any = None, model: Any = None, q: Any = None) -> _View:
    """The table of a node (as it was after the step `at`), with the filter and search compiled.
    Called under the case lock, so that the table and its columns belong to one recipe."""
    node, at = nodes.get_node(case.recipe, nid), at or None
    table, columns = engine.ensure_at(case, nid, at), engine.columns_at(case, nid, at)
    search = search_filter(q, columns)
    conditions = [
        filters.compile_filter(model, [*columns, RID_COLUMN], node["name"]),
        filters.compile_filter(search, columns, node["name"]),
    ]
    conditions = [f"({condition})" for condition in conditions if condition]
    asked = "The filter" if model is not None else "The search" if conditions else None
    return _View(node, table, columns, " AND ".join(conditions) or None, search, asked)


@contextmanager
def _open(
    case: Case, nid: str, lane: str | None, at: Any = None, model: Any = None, q: Any = None
) -> Iterator[tuple[duckdb.DuckDBPyConnection, _View]]:
    """(cursor, view) for one read of a node's table.

    The lane is entered first, so the older call still running on it stops now and not after this
    one has waited for the lock behind it; the table is looked up inside (the engine builds on a
    cursor of its own). The statements of the block run on the lane's cursor, are stopped after
    QUERY_LIMIT_S, and a database error becomes plain words about what the user asked for.
    """
    with case.db(lane) as cur:
        view = _view(case, nid, at, model, q)
        try:
            with time_limit(cur, QUERY_LIMIT_S):
                yield cur, view
        except _FAULTS:
            raise
        except duckdb.Error as exc:
            raise db_error(exc, view.asked) from None


def _whole(value: Any, what: str, default: int) -> int:
    """A count from a request (offset, limit): a whole number, never below zero and never larger
    than a number can travel (no table has that many rows)."""
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise UserError(f"The {what} must be a whole number.")
    return max(0, min(value, MAX_SAFE_INT))


def _shown(column: dict) -> str:
    """The column as it travels to the screen: what is not a value there (a date or number that is
    not finite) is blank, and a type the screen has no form for travels as text."""
    ref, kind = qi(column["name"]), column["type"].upper()
    if column["family"] in ("date", "datetime") or kind == "DOUBLE":
        return f"CASE WHEN isfinite({ref}) THEN {ref} END"
    if kind == "FLOAT":  # as the database writes it: 0.1, not 0.10000000149011612
        return f"CASE WHEN isfinite({ref}) THEN CAST(CAST({ref} AS VARCHAR) AS DOUBLE) END"
    if column["family"] == "other":
        return f"CAST({ref} AS VARCHAR)"
    return ref


def _filled(column: dict) -> str:
    """The column as it is shown, with every blank turned into NULL, so that aggregates and sorts
    leave blanks out. Blank text is empty or starts with white space, so only those few values pay
    for the full test (six times faster on a column of two million different ids)."""
    ref = qi(column["name"])
    if column["family"] == "text":
        starts_filled = f"unicode({ref}) NOT IN (-1, {_WS_CODES})"
        return f"CASE WHEN {starts_filled} THEN {ref} WHEN {blank_sql(ref, 'text')} THEN NULL ELSE {ref} END"
    return _shown(column)


# ---------------------------------------------------------------- a page of rows


def _sort_keys(sort: Any, view: _View) -> list[str]:
    """ORDER BY keys for a sort [{"col", "dir"}]: the sort step's rule (text ignores case, blanks last)."""
    if sort is None:
        return []
    if not isinstance(sort, list) or not all(isinstance(item, dict) for item in sort):
        raise UserError("The sort order is not in a form Auger understands.")
    keys = []
    for item in sort:
        column, direction = view.col(item.get("col")), str(item.get("dir") or "asc").lower()
        if direction not in ("asc", "desc"):
            raise UserError(f'A column is sorted "asc" or "desc", not "{item.get("dir")}".')
        key = f"lower({_filled(column)})" if column["family"] == "text" else _filled(column)
        keys.append(f"{key} {direction.upper()} NULLS LAST")
    return keys


def _facts(case: Case, cur: duckdb.DuckDBPyConnection, view: _View) -> tuple[int, bool]:
    """(rows in the table, whether row positions can address it in display order), remembered.

    Row positions are trusted only after a look at the whole table: they run from 0 without a gap
    and `__ord` never falls along them. A table with a column of its own called "rowid" has no
    row positions to read by.
    """
    memo = _memo(case).facts
    known = memo.find(view.table)
    if known is None:
        if find_column(view.columns, "rowid"):
            known = (cur.execute(f"SELECT count(*) FROM {view.table}").fetchone()[0], False)
        else:
            rows, first, last, falls = cur.execute(
                f"SELECT count(*), min(rowid), max(rowid), count_if(o < before) FROM "
                f"(SELECT rowid, {ORD} AS o, lag({ORD}) OVER () AS before FROM {view.table})"
            ).fetchone()
            known = (rows, rows == 0 or (first == 0 and last == rows - 1 and not falls))
        memo.keep(view.table, known)
    return known


def _matched(
    case: Case, cur: duckdb.DuckDBPyConnection, view: _View, total: int, in_order: bool
) -> tuple[int, array | None]:
    """(rows of the table that pass the view's condition, where they are), found once and remembered.

    When at most POSITIONS_MAX rows pass - a search for one name, the rows behind a check - their
    row positions are kept, in display order: every later page and every re-sort of them then
    fetches rows by position instead of trying the condition on the whole table again. One read
    that stops at POSITIONS_MAX + 1 rows tells both; only a condition that more rows pass is
    counted in a second read. Positions need a table stored in display order (`_facts`).
    """
    if view.where is None:
        return total, None
    memo, key = _memo(case).counts, (view.table, view.where)
    found = memo.find(key)
    if found is None:
        few = cur.execute(f"SELECT rowid FROM {view.rows_sql} LIMIT {POSITIONS_MAX + 1}").fetchall() if in_order else None
        if few is not None and len(few) <= POSITIONS_MAX:
            found = (len(few), array("q", sorted(row[0] for row in few)))
        else:
            found = (cur.execute(f"SELECT count(*) FROM {view.rows_sql}").fetchone()[0], None)
        memo.keep(key, found)
    return found


def _at_positions(positions: array) -> str:
    """The condition that picks the rows at these row positions: no row when there are none."""
    return f"rowid IN (SELECT unnest([{', '.join(map(str, positions))}]))" if positions else "FALSE"


def _passing(case: Case, view: _View) -> str | None:
    """The view's condition in the form that is quickest to run: by row position when the rows
    that pass are remembered (a page of them was shown), as it was compiled otherwise. The footer,
    the value list and the profile of the rows a search found then cost no second search."""
    found = _memo(case).counts.find((view.table, view.where)) if view.where is not None else None
    return view.where if found is None or found[1] is None else _at_positions(found[1])


def _page_sql(view: _View, keys: list[str], in_order: bool, offset: int, limit: int, positions: array | None) -> str:
    """The statement for one page. `positions` are the row positions of the rows that pass the
    view's condition, when they are remembered (`_matched`)."""
    shown = ", ".join([RID, *(_shown(column) for column in view.columns)])
    if in_order and not keys and view.where is None:
        return f"SELECT {shown} FROM {view.table} WHERE rowid >= {offset} AND rowid < {offset + limit} ORDER BY rowid"
    if find_column(view.columns, "rowid"):  # no row positions: sort the rows themselves
        order = ", ".join([*keys, ORD, RID])
        return f"SELECT {shown} FROM {view.rows_sql} ORDER BY {order} LIMIT {limit} OFFSET {offset}"
    if positions is not None and not keys:  # in display order already: the page is a slice
        return f"SELECT {shown} FROM {view.table} WHERE {_at_positions(positions[offset : offset + limit])} ORDER BY rowid"
    passing = view.rows_sql if positions is None else f"{view.table} WHERE {_at_positions(positions)}"
    order = ", ".join([*keys, *([] if in_order else [ORD]), "rowid"])  # in a table stored in order, positions are the order
    return (
        # the positions keep their own name: next to a new one, a typed condition could use that name
        f"WITH __page AS MATERIALIZED (SELECT rowid FROM {passing} ORDER BY {order} LIMIT {limit} OFFSET {offset}) "
        f"SELECT {shown} FROM {view.table} WHERE rowid IN (SELECT rowid FROM __page) ORDER BY {order}"
    )


def _applied_steps(case: Case, node: dict, at: str | None) -> list[dict]:
    """The steps behind the table shown: up to the step `at`, switched on, and not at or past a
    step that fails (the table stops before it)."""
    listed = node["steps"]
    if at == engine.START:
        return []
    if at:
        listed = listed[: listed.index(steps.get_step(node, at)) + 1]
    status = engine.node_status(case, node["id"])
    left_out = {*status["skipped_steps"], (status["error"] or {}).get("step_id")}
    return [step for step in listed if step.get("enabled", True) and step["id"] not in left_out]


def _names(listed: Any, new: bool = False) -> set[str]:
    """The names in a step's settings in the form names are compared by; `new` ones are tidied the
    way a step tidies a name it gives."""
    found = set()
    for name in listed if isinstance(listed, list) else [listed]:
        if isinstance(name, str):
            found.add(norm(" ".join(name.split()) if new else name))
    return found


def _blanked_by_rule(op: str, p: dict) -> set[str]:
    """The columns whose cells a step empties by rule: an update that sets nothing but "no value",
    a value mapped to blank."""
    if op == "update":
        sets = [item for item in p.get("set") or [] if isinstance(item, dict)]
        return _names([item.get("col") for item in sets if _SAYS_BLANK.fullmatch(str(item.get("expr")))])
    mapping = p.get("map") if op == "map_values" else None
    if isinstance(mapping, dict) and any(new is None or new == "" for new in mapping.values()):
        return _names(p.get("col"))
    return set()


def _fate(names: Iterable[str], later: list[dict], blanked: bool = False) -> dict[str, str]:
    """Where columns end up after `later` steps: {name before: name after}. A column that a step
    removes, or writes over with a calculated one, is left out: it is not that column any more.
    With `blanked`, so is a column that a step empties by rule: a blank in it is the user's doing."""
    now = {name: name for name in names}
    for step in later:
        op, p = step["op"], step.get("params") or {}
        if op == "rename" and isinstance(p.get("map"), dict):
            new = {norm(old): " ".join(str(name).split()) for old, name in p["map"].items()}
            now = {first: new.get(norm(name), name) for first, name in now.items()}
            continue
        if op == "drop_columns":
            gone = _names(p.get("cols"))
        elif op == "keep_columns":
            gone = {norm(name) for name in now.values()} - _names(p.get("cols"))
        elif op in ("formula", "merge_columns"):
            gone = _names(p.get("name"), new=True)
        elif op == "split":
            gone = _names(p.get("into"), new=True)
        else:
            gone = _blanked_by_rule(op, p) if blanked else set()
        if gone:
            now = {first: name for first, name in now.items() if norm(name) not in gone}
    return now


def _marks(case: Case, view: _View, at: str | None) -> dict[str, set[str]]:
    """{visible column: the ids of the rows whose cell in it was typed by hand}, remembered."""
    memo = _memo(case).marks
    found = memo.find(view.table)
    if found is None:
        found = {}
        if any(step["op"] == "edit_cells" for step in view.node["steps"]):
            applied = _applied_steps(case, view.node, at)
            for position, step in enumerate(applied):
                if step["op"] != "edit_cells":
                    continue
                edits = [edit for edit in step["params"].get("edits") or [] if isinstance(edit, dict)]
                fate = _fate({edit.get("col") for edit in edits if isinstance(edit.get("col"), str)}, applied[position + 1 :])
                for edit in edits:
                    column = find_column(view.columns, fate.get(edit.get("col")))
                    if column is not None:
                        found.setdefault(column["name"], set()).add(str(edit.get("rid")))
        memo.keep(view.table, found)
    return found


def page(
    case: Case,
    nid: str,
    offset: Any = None,
    limit: Any = None,
    sort: Any = None,
    filter: Any = None,  # noqa: A002 - the name the API uses
    q: Any = None,
    at: str | None = None,
    lane: str | None = None,
) -> dict:
    """One page of a table (SPEC 4, 13, 14); see the module docstring for the rules.

    `limit` is at most 1,000 (0 asks for the counts alone). "total" counts the table as it is
    shown (after the step `at`), "matched" its rows passing `filter` and `q`. "edited" names, for
    the rows of this page, the columns whose cell was typed by hand in an edit step that ran.
    "search" is the Filter that `q` stands for (None without a search).
    """
    offset, limit = _whole(offset, "offset", 0), min(_whole(limit, "limit", PAGE_ROWS), PAGE_MAX)
    with _open(case, nid, lane, at, filter, q) as (cur, view):
        keys = _sort_keys(sort, view)
        marks = _marks(case, view, at)
        total, in_order = _facts(case, cur, view)
        matched, positions = _matched(case, cur, view, total, in_order)
        found = []
        if limit and offset < matched:
            found = cells(cur.execute(_page_sql(view, keys, in_order, offset, limit, positions)).fetchall())
    edited = {}
    if marks:
        for row in found:
            names = [column["name"] for column in view.columns if row[0] in marks.get(column["name"], ())]
            if names:
                edited[row[0]] = names
    return {
        "columns": view.columns,
        "rows": found,
        "offset": offset,
        "total": total,
        "matched": matched,
        "edited": edited,
        "search": view.search,
    }


# ---------------------------------------------------------------- boards: a pivot and the stats at a step


def pivot_table(spec: Any) -> tuple[str, dict]:
    """(kind, params) of the table that the spec of a pivot board stands for: a "pivot" when a
    column is spread across, otherwise a "group". Shapes are checked by `nodes.clean_params`."""
    if not isinstance(spec, dict) or not isinstance(spec.get("values") or [], list):
        raise UserError("The settings of the pivot cannot be read.")
    rows, values = spec.get("rows") or [], spec.get("values") or [{"agg": "count"}]
    if spec.get("across") in (None, ""):
        return "group", {"by": rows, "aggs": values, **{key: spec[key] for key in ("subtotals", "gaps") if spec.get(key) is not None}}
    extras = {key: spec[key] for key in ("show", "total_row", "total_col", "only") if spec.get(key) is not None}
    return "pivot", {"rows": rows, "columns": spec["across"], "value": values[0], "more": values[1:], **extras}


def pivot_at(case: Case, nid: str, spec: Any, at: str | None = None, limit: Any = None, lane: str | None = None) -> dict:
    """What a pivot board shows of the table as it leaves the step `at` (see the module docstring).
    Nothing is saved and no table is made: the SELECT of the kind is run as it is."""
    limit = min(_whole(limit, "limit", limits.PIVOT_ROWS), limits.PIVOT_ROWS_MAX)  # AUGER_PIVOT_ROWS(_MAX)
    kind, params = pivot_table(spec)
    with _open(case, nid, lane, at) as (cur, view):
        _, params = nodes.clean_params(case, case.recipe, kind, [nid], params)
        ctx = nodes.NodeCtx(case, cur, [nodes.Input(nid, view.node["name"], view.table, view.columns)])
        made = {"kind": kind, "params": params, "name": view.node["name"]}
        across = None
        if kind == "pivot":
            layout = nodes.pivot_layout(made, ctx)
            sql, by = layout.sql, params["rows"]
            held = [{**part, "across": cell(part["across"])} if "across" in part else part for part in layout.cells]
            keys = [part["across"] for part in layout.cells if "across" in part and part["value"] == layout.cells[0]["value"]]
            labels = [dims.dim_label(params["columns"], key) for key in keys]
            across = {"dim": params["columns"], "keys": [cell(key) for key in keys], "labels": labels}
        else:
            sql, by = nodes.base_sql(made, ctx), params["by"]
            held = [{"name": part["name"], "value": part["name"]} for part in params["aggs"]]
        shown = columns_of(cur, f"({sql})")
        names = ", ".join(qi(column["name"]) for column in shown)
        found = cur.execute(
            f"SELECT {RID}, {names}, count(*) OVER () FROM ({sql}) "
            f"QUALIFY row_number() OVER (ORDER BY {ORD}) <= {limit} OR {RID} = 'total' ORDER BY {ORD}"
        ).fetchall()
        total_row = kind == "pivot" and bool(found) and found[-1][0] == "total"
        count = (found[0][-1] if found else 0) - total_row
        rows = cells(row[:-1] for row in found)
        if kind == "group" and by and spec.get("total_row") is True:
            totals = cur.execute(f"SELECT * FROM ({nodes.base_sql({**made, 'params': {**params, 'by': []}}, ctx)})").fetchone()
            rows.append(["total", "Total", *[None] * (len(by) - 1), *cells([totals[: len(held)]])[0]])
            total_row = True
    fields = [{"name": column["name"], "role": "row", "dim": dim} for column, dim in zip(shown, by)]
    fields += [{"role": "value", **part} for part in held]
    return {
        "columns": shown, "rows": rows, "count": count, "cut": count > limit, "total_row": total_row, "fields": fields,
        "across": across, "table": {"kind": kind, "params": params},
    }  # fmt: skip


def stats_at(case: Case, nid: str, columns: Any = None, at: str | None = None, lane: str | None = None) -> dict:
    """The numbers of the kind "describe" for the table as it leaves the step `at`: one row per
    column (all of them, or the ones named), each starting with the column's name as its id."""
    from app import ops_tables

    with _open(case, nid, lane, at) as (cur, view):
        _, params = nodes.clean_params(case, case.recipe, "describe", [nid], {"columns": columns})
        ctx = nodes.NodeCtx(case, cur, [nodes.Input(nid, view.node["name"], view.table, view.columns)])
        # agent memory (B16): a part of AUGER_PROFILE_COLUMNS columns at a time, one after the other, so that a wide
        # table is described within AUGER_MEMORY (one statement of 1,000 columns was refused)
        parts = ops_tables.describe_parts(ctx.inputs[0], params["columns"])
        shown = columns_of(cur, f"({parts[0]})")
        names = ", ".join(qi(column["name"]) for column in shown)
        found = [row for part in parts for row in cur.execute(f"SELECT {RID}, {names} FROM ({part}) ORDER BY {ORD}").fetchall()]
        return {"columns": shown, "rows": cells(found)}


# ---------------------------------------------------------------- one column: values, footer, similar rows


def values(
    case: Case,
    nid: str,
    col: Any,
    filter: Any = None,  # noqa: A002
    q: Any = None,
    limit: Any = None,
    at: str | None = None,
    lane: str | None = None,
) -> dict:
    """The value list of a column (profile.column_values) among the rows passing `filter`:
    {"values": [{"value", "n"}], "distinct", "blank"}, most frequent first. Here `q` searches the
    values of this column (ignoring case), not the rows."""
    limit, text = _whole(limit, "limit", PAGE_ROWS), q.strip() if isinstance(q, str) else ""
    with _open(case, nid, lane, at, filter) as (cur, view):
        return profile.column_values(cur, view.table, view.col(col)["name"], _passing(case, view), text or None, limit)


def _sum_sql(column: dict) -> str:
    """The total of a number column. Types too wide to add up exactly are added as decimals."""
    kind = column["type"].upper()
    wide = _WIDE_DECIMAL.match(kind)
    if kind in ("HUGEINT", "UHUGEINT") or (wide and int(wide[1]) > 18):
        return "sum(CAST(__v AS DOUBLE))"
    return "sum(__v)"


def aggregates(
    case: Case,
    nid: str,
    col: Any,
    filter: Any = None,  # noqa: A002
    q: Any = None,
    at: str | None = None,
    lane: str | None = None,
) -> dict:
    """The footer line for one column over the rows passing `filter` and `q` (the rows the grid
    shows): {"rows", "filled", "distinct"}, plus {"sum", "avg", "min", "max"} for a number column
    and {"min", "max"} for a date column. Blanks are left out of all of them; a column without
    values has no sum."""
    with _open(case, nid, lane, at, filter, q) as (cur, view):
        column = view.col(col)
        numbers = column["family"] in ("int", "decimal")
        parts = ["count(*)", "count(__v)", "count(DISTINCT __v)"]
        if numbers:
            parts += [_sum_sql(column), "avg(__v)", "min(__v)", "max(__v)"]
        elif column["family"] in ("date", "datetime"):
            parts += ["min(__v)", "max(__v)"]
        passing = _passing(case, view)
        # the condition stands in a query of its own: next to the name given to the value here, a
        # typed condition that names no column of the table could use that name
        source = f"(SELECT * FROM {view.table} WHERE {passing})" if passing else view.table
        found = cur.execute(f"SELECT {', '.join(parts)} FROM (SELECT {_filled(column)} AS __v FROM {source})").fetchone()
    result = {"rows": found[0], "filled": found[1], "distinct": found[2]}
    names = ("sum", "avg", "min", "max") if numbers else ("min", "max")
    return {**result, **{name: cell(value) for name, value in zip(names, found[3:])}}


def similar(
    case: Case, nid: str, col: Any, value: Any, rid: Any = None, at: str | None = None, lane: str | None = None
) -> dict:
    """{"rows": n}: the rows holding exactly `value` in the column `col` (the "Change them too"
    offer after a hand edit). `value` is read as the column's kind of value; nothing means blank.
    With `rid`, that row itself is not counted."""
    with _open(case, nid, lane, at) as (cur, view):
        name = view.col(col)["name"]
        same = filters.compile_filter({"col": name, "op": "=", "value": value}, view.columns, view.node["name"])
        if rid is not None and str(rid) != "":
            same += f" AND {RID} <> {lit(str(rid))}"
        return {"rows": cur.execute(f"SELECT count(*) FROM {view.table} WHERE {same}").fetchone()[0]}


# ---------------------------------------------------------------- profile


def _whole_profile(case: Case, cur: duckdb.DuckDBPyConnection, view: _View) -> dict:
    """The profile of the whole table, remembered by its hash."""
    memo, key = _memo(case).profiles, (view.table, None)
    found = memo.find(key)
    if found is None:
        found = memo.keep(key, profile.profile_table(cur, view.table, view.columns))
    return found


def _grain(case: Case, cur: duckdb.DuckDBPyConnection, view: _View, whole: dict) -> dict:
    """What one row of the table is (profile.grain), remembered by the table's hash."""
    memo = _memo(case).grains
    found = memo.find(view.table)
    if found is None:
        found = memo.keep(view.table, profile.grain(cur, view.table, view.columns, whole))
    return found


def table_profile(
    case: Case,
    nid: str,
    filter: Any = None,  # noqa: A002
    q: Any = None,
    at: str | None = None,
    lane: str | None = None,
) -> dict:
    """The profile of SPEC 5 for the rows passing `filter` and `q`, plus what belongs to the table
    as a whole whatever is filtered: each column's role, "grain" (what one row is), "widths"
    (characters per column for the grid) and "total" (rows in the table; "rows" counts the rows
    profiled). Remembered per table and condition, so coming back to a table costs nothing."""
    with _open(case, nid, lane, at, filter, q) as (cur, view):
        whole = shown = _whole_profile(case, cur, view)
        grain = _grain(case, cur, view, whole)
        if view.where is not None:
            memo, key = _memo(case).profiles, (view.table, view.where)
            shown = memo.find(key)
            if shown is None:
                shown = memo.keep(key, profile.profile_table(cur, view.table, view.columns, _passing(case, view)))
    roles = {column["name"]: column["role"] for column in whole["columns"]}
    return {
        "rows": shown["rows"],
        "total": whole["rows"],
        "columns": [{**column, "role": roles[column["name"]]} for column in shown["columns"]],
        "grain": grain,
        "widths": profile.widths(whole),
    }


# ---------------------------------------------------------------- checks


def _raw_source(case: Case, cur: duckdb.DuckDBPyConnection, view: _View) -> dict | None:
    """For a table read from a file: {"table": its original text, "columns": {column: "cN"}}, for
    each column that still is the file's column (followed through renames). It lets the checks
    see the cells that became blank when the column was given a type.

    The original text only speaks for cells the user has not touched: a column that a step
    empties by rule is left out, and a cell typed by hand reads as blank in the text handed over.
    """
    node = view.node
    if node["kind"] != "source":
        return None
    p = node["params"]
    try:
        table = ingest.ensure_raw(case, p["file_id"], p["sheet"], p.get("encoding"))
    except UserError:
        return None  # the file's text is not at hand: the checks run without it
    width = len(cur.execute(f"DESCRIBE {table}").fetchall()) - 1
    first = {name: f"c{position}" for position, name in enumerate(p["columns"], 1) if name is not None and position <= width}
    fate, typed = _fate(first, _applied_steps(case, node, None), blanked=True), _marks(case, view, None)
    found, hidden = {}, []
    for name, raw_column in first.items():
        column = find_column(view.columns, fate.get(name))
        if column is None:
            continue
        found[column["name"]] = raw_column
        rows = sorted(int(rid) for rid in typed.get(column["name"], ()) if rid.isascii() and rid.isdigit())
        if rows:
            listed = ", ".join(map(str, rows))
            hidden.append(f"CASE WHEN {RID} IN ({listed}) THEN NULL ELSE {qi(raw_column)} END AS {qi(raw_column)}")
    if not found:
        return None
    return {"table": f"(SELECT * REPLACE ({', '.join(hidden)}) FROM {table})" if hidden else table, "columns": found}


def _checked(case: Case, cur: duckdb.DuckDBPyConnection, view: _View) -> dict:
    """{"grain", "checks"} for a table, remembered by its hash. The roles come from the table's
    profile and the grain sentence is the profile's, so there is one answer to "what is one row"."""
    memo = _memo(case).checks
    found = memo.find(view.table)
    if found is None:
        whole = _whole_profile(case, cur, view)
        roles = {column["name"]: column["role"] for column in whole["columns"]}
        result = checks.run_checks(cur, view.table, view.columns, roles=roles, raw=_raw_source(case, cur, view))
        own = result["grain"]
        grain = {**_grain(case, cur, view, whole), "checks_keys": own["keys"], "checks_repeats": own["repeats"]}
        found = memo.keep(view.table, {"grain": grain, "checks": result["checks"]})
    return found


def _sheet(case: Case, node: dict) -> dict:
    """What the reader noted about the sheet a file table comes from ({} for any other table)."""
    if node["kind"] != "source":
        return {}
    entry = case.files.get(node["params"].get("file_id")) or {}
    sheets = [sheet for sheet in entry.get("sheets") or [] if isinstance(sheet, dict)]
    return next((sheet for sheet in sheets if sheet.get("index") == node["params"].get("sheet")), {})


def _dismissed(case: Case) -> dict[str, list[str]]:
    """{node id: [check ids left as they are]} from the ui document."""
    stored = case.get_doc("ui").get("dismissed")
    if not isinstance(stored, dict):
        return {}
    return {
        nid: [check_id for check_id in ids if isinstance(check_id, str)]
        for nid, ids in stored.items()
        if isinstance(ids, list)
    }


def known_checks(case: Case, nid: str) -> list[dict]:
    """The checks of a table that are open (not dismissed), when they have been worked out for the
    table as it is now; [] when they have not. Never runs them: for callers that must stay fast."""
    with case.lock:
        found = _memo(case).checks.find(_view(case, nid).table)
        left_alone = set(_dismissed(case).get(nid, []))
    return [check for check in (found or {}).get("checks", []) if check["id"] not in left_alone]


def table_checks(case: Case, nid: str, lane: str | None = None) -> dict:
    """The Issues of a table (SPEC 6): {"grain", "receipt", "read_this", "checks", "dismissed"}.

    The checks run on the table as it is now, with the roles of its profile and, for a table read
    from a file, the file's original text. "receipt" (what the reader did to the file) and
    "read_this" (the title and footnote lines found in it) come from the files registry: None and
    [] for other tables or when the reader left none. "dismissed" lists the check ids the user
    chose to leave as they are; the checks themselves are all returned.
    """
    with _open(case, nid, lane) as (cur, view):
        found = _checked(case, cur, view)
        sheet, dismissed = _sheet(case, view.node), _dismissed(case).get(nid, [])
    lines = [*(sheet.get("titles") or []), *(sheet.get("footnotes") or [])]
    return {
        "grain": found["grain"],
        "receipt": sheet.get("receipt"),
        "read_this": [str(line) for line in lines],
        "checks": found["checks"],
        "dismissed": dismissed,
    }


def set_dismissed(case: Case, nid: str, check_id: Any, dismissed: bool) -> dict:
    """Leave a check as it is (`dismissed`) or bring it back: {"dismissed": [ids of the table]}.
    Kept in the ui document under "dismissed": {node id: [ids]}; the recipe does not change."""
    if not isinstance(check_id, str) or not check_id.strip() or len(check_id) > CHECK_ID_MAX:
        raise UserError("That is not one of this table's issues.")
    with case.lock:
        nodes.get_node(case.recipe, nid)
        every = _dismissed(case)
        ids = [known for known in every.get(nid, []) if known != check_id]
        if dismissed:
            ids.append(check_id)
        every[nid] = ids
        case.put_doc("ui", {**case.get_doc("ui"), "dismissed": {key: value for key, value in every.items() if value}})
    return {"dismissed": ids}


def _built_tables(case: Case) -> dict[str, dict]:
    """{node id: status} of the tables whose data is there now; nothing is built to find out."""
    found = engine.statuses(case, 0)
    return {nid: status for nid, status in found.items() if status["status"] in ("ok", "error") and status["rows"] is not None}


def checks_summary(case: Case, budget_s: float = SUMMARY_BUDGET_S) -> dict:
    """{"nodes": {nid: {"red", "amber", "note"}}}: the checks of each table that the user has not
    left as they are, for the badges on the canvas.

    Tables whose checks are remembered cost nothing. The others are checked, smallest first, until
    `budget_s` seconds are used up; a table that is not reached by then, or not built yet, is left
    out and found by a later call. A table that does not fit the budget even when it has all of it
    (or cannot be checked at all) is not tried again: it gets its badge once its Issues have been
    opened, which runs its checks without a time limit of this kind.
    """
    deadline = time.monotonic() + budget_s
    with case.lock:
        built, dismissed = _built_tables(case), _dismissed(case)
    found, shared = {}, False  # shared: this call has spent time on a table already
    for nid, status in sorted(built.items(), key=lambda item: item[1]["rows"]):
        with case.db() as cur:  # one table per turn at the lock, so a page of rows is never kept waiting for all of them
            if engine.hashes(case).get(nid) != status["hash"]:
                continue  # changed meanwhile: looking at it now would build it
            view, memo = _view(case, nid), _memo(case)
            result, left = memo.checks.find(view.table), deadline - time.monotonic()
            if result is None and left > 0 and view.table not in memo.slow:
                try:
                    with time_limit(cur, left, None):  # a budget: what is not checked now is checked on a later call
                        result = _checked(case, cur, view)
                except _FAULTS:
                    raise
                except duckdb.InterruptException:
                    if not shared:  # it had the whole budget to itself
                        memo.slow.keep(view.table, True)
                except duckdb.Error:
                    memo.slow.keep(view.table, True)
                shared = True
        if result is not None:
            left_alone = set(dismissed.get(nid, []))
            levels = [check["level"] for check in result["checks"] if check["id"] not in left_alone]
            found[nid] = {level: levels.count(level) for level in LEVELS}
    return {"nodes": found}


# ---------------------------------------------------------------- find a value (command palette)


def _quietly(cur: duckdb.DuckDBPyConnection, sql: str) -> list[tuple] | None:
    """The rows of a query, or None when the database cannot run it. A query that was stopped (a
    newer request, the time limit) still raises: nothing is known about it."""
    try:
        return cur.execute(sql).fetchall()
    except (duckdb.InterruptException, *_FAULTS):
        raise
    except duckdb.Error:
        return None


def _label_values(cur: duckdb.DuckDBPyConnection, view: _View, column: dict) -> list[tuple[str, Any, int]] | None:
    """[(text to search in, value, rows)] for every filled value of a label column; nothing when it
    cannot be read, None when it has more different values than a label column does (LABEL_MAX)."""
    found = _quietly(
        cur,
        f"SELECT v, count(*) FROM (SELECT {_filled(column)} AS v FROM {view.table}) WHERE v IS NOT NULL "
        f"GROUP BY v LIMIT {LABEL_MAX + 1}",
    )
    if found is None:
        return []
    if len(found) > LABEL_MAX:
        return None
    if column["family"] == "bool":
        said = {flag: word for word, flag in YES_NO}
        return [(said[value], value, rows) for value, rows in found]
    return [(value.casefold(), value, rows) for value, rows in found]


def _labels(case: Case, cur: duckdb.DuckDBPyConnection, view: _View, deadline: float) -> list[tuple[str, list]]:
    """[(column, its values)] for the label-like columns of a table - text and yes/no columns with
    at most LABEL_MAX different values - as far as they have been read. Reading goes on, one column
    at a time, until the deadline; what is read is remembered by the table's hash, so every call
    gets further and a table is read once."""
    memo = _memo(case).labels
    entry = memo.find(view.table)
    if entry is not None and not entry["todo"]:
        return entry["done"]
    if entry is None and time.monotonic() < deadline:
        likely, many = [column for column in view.columns if column["family"] in ("text", "bool")], []
        if likely:  # a column with many different values among the first rows is not a label
            counts = ", ".join(f"count(DISTINCT {qi(column['name'])})" for column in likely)
            names = ", ".join(qi(column["name"]) for column in likely)
            seen = _quietly(cur, f"SELECT {counts} FROM (SELECT {names} FROM {view.table} LIMIT {LABEL_SAMPLE})")
            many = [column["name"] for column, different in zip(likely, seen[0]) if different > LABEL_MAX] if seen else []
            likely = [column for column, different in zip(likely, seen[0]) if different <= LABEL_MAX] if seen else []
        entry = memo.keep(view.table, {"todo": likely, "done": [], "many": many})
    if entry is None:
        return []
    while entry["todo"] and time.monotonic() < deadline:
        found = _label_values(cur, view, entry["todo"][0])
        column = entry["todo"].pop(0)  # only once it is read: a stopped read is done again
        if found:
            entry["done"].append((column["name"], found))
        elif found is None:
            entry.setdefault("many", []).append(column["name"])  # too many values to search: said with the hits
    return entry["done"]


def _starred(case: Case) -> set[str]:
    """The node ids the ui document marks as starred ("starred": an id or a list of ids)."""
    starred = case.get_doc("ui").get("starred")
    return {nid for nid in (starred if isinstance(starred, list) else [starred]) if isinstance(nid, str)}


def search(
    case: Case, q: Any, limit: Any = None, lane: str | None = None, budget_s: float = SEARCH_BUDGET_S
) -> dict:
    """Find a typed value in the data (SPEC 14): {"hits": [{"node", "table", "col", "value", "rows"}],
    "not_searched": columns left out for having more than LABEL_MAX different values, "note": the
    short line the page shows for them ("Not searched: 3 columns over 3,000 values
    (AUGER_SEARCH_VALUES_MAX)") or None}.

    Looks through the label-like columns (text and yes/no with at most a few thousand different
    values) of every table whose data is built, for values that contain `q`, ignoring case; a
    yes/no column is found by "yes" and "no". Hits of the starred table come first, then the
    values on most rows, larger tables first among equals. Value lists are read at most
    `budget_s` seconds per call, largest and starred tables first, and remembered: a call returns
    what has been found so far.
    """
    needle = q.strip().casefold() if isinstance(q, str) else ""
    limit = min(max(_whole(limit, "limit", SEARCH_HITS), 1), SEARCH_HITS_MAX)
    if not needle:
        return {"hits": [], "not_searched": 0, "note": None}
    deadline, hits, many = time.monotonic() + budget_s, [], 0
    with case.db(lane) as cur:
        built, starred = _built_tables(case), _starred(case)
        order = sorted(built, key=lambda nid: (nid not in starred, -built[nid]["rows"]))
        with time_limit(cur, QUERY_LIMIT_S):
            for place, nid in enumerate(order):
                view = _view(case, nid)  # built already: nothing is built here
                for position, (name, listed) in enumerate(_labels(case, cur, view, deadline)):
                    for text, value, rows in listed:
                        if needle in text:
                            hit = {"node": nid, "table": view.node["name"], "col": name, "value": value, "rows": rows}
                            rank = (nid not in starred, -rows, -built[nid]["rows"], place, position, text)
                            hits.append((rank, hit))
                many += len((_memo(case).labels.find(view.table) or {}).get("many") or [])
    hits.sort(key=lambda found: found[0])
    note = f"Not searched: {many:,} column{'' if many == 1 else 's'} over {LABEL_MAX:,} values (AUGER_SEARCH_VALUES_MAX)" if many else None
    return {"hits": [hit for _, hit in hits[:limit]], "not_searched": many, "note": note}
