"""Combining tables and making tables from nothing: the SQL and the settings of the join with all
its options, the kinds `lookup`, `sequence`, `blank` and `branch`, the step `add_rows`, and the
action that splits a table in two.

`app/nodes.py` registers the kinds and calls in here; the step registers itself in `app/ops_base.py`
when this module is imported (nodes imports it, and steps imports nodes).

Join (kind `join`; the keys of an older recipe still read: no "op" is "=", no "one" is "all")

    clean_join(p, match) -> params      "how": one of joins.HOWS; "on": [{"left", "right", "op"?}] with op one of
                                        joins.PAIR_OPS, kept in the pair only when it is not "="; "cross" needs
                                        no pair; "take"; "one": "all" | "first" | "last"; "prefix": text | None
    join_sql(left, right, p, match, cur) -> SELECT
        right        every row of the second table, in its order; its key columns come along
        left_match   rows of the first table that have a match, each once, no column added
        cross        every combination, refused above joins.CROSS_MAX rows
        one          a left row keeps its first (last) match by the order of the second table; rows of
                     the second table that match nothing stay in "full" and "right"
        op           "=" compares keys as text (joins.key_sql); < <= > >= compare the values themselves;
                     "nearest_before" keeps, per left row, the one right row with the largest value that
                     is not above the left one (an ASOF join), among the rows the "=" pairs allow; in
                     "right" and "full" a right row that is nobody's closest is a row of its own
        prefix       goes before the name of every added column
    say_join(p, names) -> sentence

Kinds of table

    lookup    inputs [table, mapping table]; {"cols": [targets], "key", "value" (mapping columns), "default": text | None,
              "match"}: every target cell found in `key` becomes that row's `value` (the first row in
              the mapping's order when a key repeats); a cell that is not found becomes `default`, or stays
    sequence  no input; {"what": "numbers" | "dates", "from", "to", "step", "unit", "name"}: from, from + step, ...
              up to `to`; dates step by `step` days, weeks, months, quarters or years, counted from `from`
              (31 Jan + 1 month = 28 Feb, + 2 months = 31 Mar). At most SEQUENCE_MAX rows
    blank     no input; {"columns": [names]}: a table of text columns and no rows
    branch    one input; {}: the rows of that table as they are

Step `add_rows` {"rows": [[cell, ...], ...]}: rows typed by hand, added under the table. Cells are text
(or None) in the order of the columns where the step stands; a short row is padded with blanks; a
cell that does not read as its column's type is blank. `add_rows(case, nid, rows)` is the checked
way in: it reads every cell the way a typed cell is read, refuses what does not fit, and joins the
step before it when that is an `add_rows` at the end of the table.

    split_in_two(case, nid, where, at=None) -> [yes id, no id]
        Two `branch` tables of the table (as it leaves the step `at`), named <name>_yes and <name>_no,
        the first with a filter step that keeps the rows where the condition holds, the second with
        one that removes them; one undo step.
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any, Callable

import duckdb

from app.config import limit_said, limits
from app.errors import UserError
from app.joins import CROSS_MAX, HOWS, LEFT_ALONE, MATCHES, ONES, added_names, check_ops, key_sql, on_sql, pair_op
from app.ops_base import StepCtx, _op, _words
from app.sqlutil import ORD, RID, check_new_name, clean_names, listing, lit, norm, parse_cell, qi

SEQUENCE_MAX = limits.SEQUENCE_ROWS  # most rows a list of numbers or dates may have (AUGER_SEQUENCE_ROWS)
SEQUENCE_WHAT = ("numbers", "dates")
SEQUENCE_UNITS = {"day": ("to_days", 1, 1), "week": ("to_days", 7, 7), "month": ("to_months", 1, 28),
                  "quarter": ("to_months", 3, 89), "year": ("to_years", 1, 365)}  # unit -> (function, times, fewest days)  # fmt: skip
ROWS_MAX = limits.TYPED_ROWS  # rows one add_rows step may hold (AUGER_TYPED_ROWS)
_OP_WORDS = {"=": "=", "<": "<", "<=": "<=", ">": ">", ">=": ">=", "nearest_before": "as-of"}


# ---------------------------------------------------------------- join


def clean_join(p: dict, match: str) -> dict:
    """The settings of a join, checked for their shape (see the module docstring)."""
    how, on, take, one, prefix = p.get("how", "left"), p.get("on"), p.get("take"), p.get("one", "all"), p.get("prefix")
    if how not in HOWS:
        raise UserError(f'"{how}" is not a way to join. Use one of: {", ".join(HOWS)}.')
    if match not in MATCHES:
        raise UserError(f'"{match}" is not a way to match keys. Use "exact" or "loose".')
    one = "first" if one is True else "all" if one in (None, False) else one
    if one not in ONES:
        raise UserError(f'"{one}" is not a choice for the matches to keep. Use one of: {", ".join(ONES)}.')
    pairs = on if isinstance(on, list) else []
    readable = all(
        isinstance(pair, dict) and isinstance(pair.get("left"), str) and isinstance(pair.get("right"), str) for pair in pairs
    )
    if how == "cross" and not readable:
        pairs = []
    elif not readable or (not pairs and how != "cross"):
        raise UserError("Pick at least one pair of columns to match the two tables on.")
    check_ops(pairs)
    if take is not None and not (isinstance(take, list) and all(isinstance(name, str) for name in take)):
        raise UserError("The columns to bring in must be a list of names.")
    if prefix is not None and not isinstance(prefix, str):
        raise UserError("The name prefix must be text.")
    if prefix and prefix.lstrip().startswith("__"):
        raise UserError('A column name cannot start with "__".', "Auger keeps those names for itself.")
    cleaned = []
    for pair in pairs:
        op = pair_op(pair)
        cleaned.append({"left": pair["left"], "right": pair["right"], **({"op": op} if op != "=" else {})})
    return {"how": how, "on": cleaned, "match": match, "take": take, "one": one, "prefix": prefix or None}


def join_sql(left: Any, right: Any, p: dict, match: str, cur: duckdb.DuckDBPyConnection) -> str:
    """The SELECT of a join table; `left` / `right` are the inputs as nodes.Input."""
    how, one, prefix = p["how"], p.get("one") or "all", p.get("prefix") or ""
    names = [column["name"] for column in left.columns]
    items = [f"l.{qi(name)} AS {qi(name)}" for name in names]
    pairs = []
    if how == "cross":
        size = cur.execute(f"SELECT (SELECT count(*) FROM {left.table}) * (SELECT count(*) FROM {right.table})").fetchone()[0]
        if size > CROSS_MAX:
            raise UserError(
                f"{left.name} x {right.name} = {size:,} rows; the most is {limit_said('CROSS_JOIN_ROWS', CROSS_MAX)}.",
                "Filter one first.",
            )
    else:
        pairs = [(left.col(pair["left"]), right.col(pair["right"]), pair_op(pair)) for pair in p["on"]]
    condition = on_sql(pairs, match)
    if how in LEFT_ALONE:
        kind = "ANTI" if how == "left_only" else "SEMI"
        return (
            f"SELECT {', '.join(items)}, l.{RID} || '-' AS {RID}, row_number() OVER (ORDER BY l.{ORD}) AS {ORD} "
            f"FROM {left.table} l {kind} JOIN {right.table} r ON {condition}"
        )
    keys = {norm(b["name"]) for _, b, op in pairs if op == "="}  # only these repeat what the left table has
    wanted = right.columns if p.get("take") is None else list({column["name"]: column for column in map(right.col, p["take"])}.values())
    for column, name in added_names(names, wanted, keys, right.name, how, prefix):
        items.append(f"r.{qi(column['name'])} AS {qi(name)}")
    nearest = any(op == "nearest_before" for _, _, op in pairs)
    kind = {"left": "LEFT", "inner": "INNER", "full": "FULL", "right": "RIGHT", "cross": "CROSS"}[how]
    first_table, other, qualify = left.table, right.table, ""
    if nearest:
        # Each left row first finds its one right row (ASOF LEFT, the form that leaves a blank alone),
        # then the two tables meet on that row: a right row that is nobody's closest stays a row of its own.
        first_table = f"(SELECT l.*, r.{RID} AS __m FROM {left.table} l ASOF LEFT JOIN {right.table} r ON {condition})"
        condition = f"l.__m = r.{RID}"
    if one != "all" and not nearest and how != "cross":
        way = " DESC" if one == "last" else ""
        if how in ("left", "inner") and all(op == "=" for _, _, op in pairs):  # one row per key, before the tables meet
            per_key = ", ".join(key_sql(qi(b["name"]), match) for _, b, _ in pairs)
            other = f"(SELECT * FROM {right.table} QUALIFY row_number() OVER (PARTITION BY {per_key} ORDER BY {ORD}{way}) = 1)"
        else:  # a row of the right table that matches nothing is a row of its own
            alone = f"CASE WHEN l.{RID} IS NULL THEN r.{RID} END"
            qualify = f" QUALIFY row_number() OVER (PARTITION BY l.{RID}, {alone} ORDER BY r.{ORD}{way}) = 1"
    first, second = ("r", "l") if how == "right" else ("l", "r")
    on = "" if how == "cross" else f" ON {condition}"
    return (
        f"SELECT {', '.join(items)}, coalesce(l.{RID}, '') || '-' || coalesce(r.{RID}, '') AS {RID}, "
        f"row_number() OVER (ORDER BY {first}.{ORD} NULLS LAST, {second}.{ORD} NULLS LAST) AS {ORD} "
        f"FROM {first_table} l {kind} JOIN {other} r{on}{qualify}"
    )


def say_join(p: dict, names: list[str]) -> str:
    left, right = names
    if p["how"] == "cross":
        return f"Cross join {right}"
    pairs = " and ".join(
        pair["left"] if pair_op(pair) == "=" and pair["left"] == pair["right"] else f"{pair['left']} {_OP_WORDS[pair_op(pair)]} {pair['right']}"
        for pair in p["on"]
    )
    kind = {
        "left": "Left join", "inner": "Inner join", "full": "Full outer join", "left_only": "Left anti join",
        "right": "Right join", "left_match": "Left semi join",
    }[p["how"]]  # fmt: skip
    loose = ", normalized keys" if p.get("match") == "loose" or (p.get("match") is None and p.get("ignore_case")) else ""
    one = {"first": ", first match", "last": ", last match"}.get(p.get("one"), "") if p["how"] not in LEFT_ALONE else ""
    return f"{kind} {right} on {pairs}{loose}{one}"


# ---------------------------------------------------------------- lookup


def clean_lookup(p: dict) -> dict:
    cols, key, value, default, match = p.get("cols"), p.get("key"), p.get("value"), p.get("default"), p.get("match", "exact")
    if not isinstance(cols, list) or not cols or not all(isinstance(name, str) and name for name in cols):
        raise UserError("Pick the columns whose values are replaced.")
    if not isinstance(key, str) or not key:
        raise UserError("Pick the column of the second table that holds the values to find.")
    if not isinstance(value, str) or not value:
        raise UserError("Pick the column of the second table that holds the new values.")
    if default is not None and not isinstance(default, (str, int, float)) or isinstance(default, bool):
        raise UserError("The value for what is not found must be text or a number.")
    if match not in MATCHES:
        raise UserError(f'"{match}" is not a way to match keys. Use "exact" or "loose".')
    default = None if default is None or default == "" else str(default)
    return {"cols": list(dict.fromkeys(cols)), "key": key, "value": value, "default": default, "match": match}


def lookup_sql(table: Any, mapping: Any, p: dict, cur: duckdb.DuckDBPyConnection, common_type: Callable[[list[dict]], str]) -> str:
    """Every column of `table`; the target columns read from the mapping table where they are found."""
    key, value, match = mapping.col(p["key"]), mapping.col(p["value"]), p.get("match") or "exact"
    targets = {column["name"]: column for column in map(table.col, p["cols"])}
    joins, items = [], []
    for column in table.columns:
        ref = f"t.{qi(column['name'])}"
        if column["name"] not in targets:
            items.append(f"{ref} AS {qi(column['name'])}")
            continue
        kind, m = common_type([column, value]), f"m{len(joins)}"
        missing = f"CAST({ref} AS {kind})"
        if p.get("default") is not None:
            missing = lit(p["default"]) if kind == "VARCHAR" else f"CAST({lit(p['default'])} AS {kind})"
            if kind != "VARCHAR" and cur.execute(f"SELECT TRY_CAST({lit(p['default'])} AS {kind}) IS NULL").fetchone()[0]:
                raise UserError(
                    f'"{p["default"]}" does not fit the column "{column["name"]}".', None
                )
        joins.append(f"LEFT JOIN __m {m} ON {key_sql(ref, match)} = {m}.k")
        items.append(f"CASE WHEN {m}.k IS NOT NULL THEN CAST({m}.v AS {kind}) ELSE {missing} END AS {qi(column['name'])}")
    found = key_sql(qi(key["name"]), match)
    return (
        f"WITH __m AS MATERIALIZED (SELECT k, arg_min(v, o) AS v FROM (SELECT {found} AS k, {qi(value['name'])} AS v, {ORD} AS o "
        f"FROM {mapping.table}) WHERE k IS NOT NULL GROUP BY k) "
        f"SELECT {', '.join(items)}, t.{RID} AS {RID}, t.{ORD} AS {ORD} FROM {table.table} t {' '.join(joins)}"
    )


def say_lookup(p: dict, names: list[str]) -> str:
    return f"Map {listing(p['cols'])} from {names[1]}: {p['key']} to {p['value']}"


# ---------------------------------------------------------------- sequence


def clean_sequence(p: dict) -> dict:
    """The shape only; whether the numbers and dates read is said when the table is built."""
    what, unit, name = p.get("what", "numbers"), p.get("unit", "day"), p.get("name")
    if what not in SEQUENCE_WHAT:
        raise UserError(f'"{what}" is not a kind of list. Use "numbers" or "dates".')
    if unit not in SEQUENCE_UNITS:
        raise UserError(f'"{unit}" is not a step for dates. Use one of: {", ".join(SEQUENCE_UNITS)}.')
    ends = []
    for key, word in (("from", "start"), ("to", "end")):
        value = p.get(key)
        if isinstance(value, bool) or not isinstance(value, (str, int, float)) or (isinstance(value, str) and not value.strip()):
            raise UserError(f"Type where the list {word}s.")
        ends.append(value.strip() if isinstance(value, str) else value)
    step = p.get("step", 1)
    if isinstance(step, bool) or not isinstance(step, (str, int, float)):
        raise UserError("The step must be a number.")
    return {"what": what, "from": ends[0], "to": ends[1], "step": step, "unit": unit, "name": check_new_name(name) if name else None}


def _number(value: Any, what: str) -> int | float:
    try:
        number = float(str(value).replace(",", "")) if isinstance(value, str) else float(value)
    except ValueError:
        number = math.nan
    if not math.isfinite(number):
        raise UserError(f"The {what} must be a number.")
    return int(number) if number.is_integer() else number


def _day(value: Any, what: str) -> date:
    try:
        return date.fromisoformat(str(parse_cell(str(value), "date")))
    except (UserError, ValueError):
        raise UserError(f'The {what} must be a date such as 2026-03-15. "{value}" is not one.') from None


def sequence_sql(p: dict) -> str:
    name = qi(p.get("name") or ("date" if p["what"] == "dates" else "number"))
    step = _number(p.get("step", 1), "step")
    if p["what"] == "dates":
        first, last = _day(p["from"], "start"), _day(p["to"], "end")
        if not isinstance(step, int) or step < 1:
            raise UserError("The step must be a whole number, 1 or more.")
        if last < first:
            raise UserError("The end comes before the start.")
        function, times, fewest = SEQUENCE_UNITS[p.get("unit") or "day"]
        most = (last - first).days // (step * fewest) + 2
        if most > SEQUENCE_MAX + 1:
            raise UserError(f"That would be more than {limit_said('SEQUENCE_ROWS', SEQUENCE_MAX)}.", "Larger step, or shorter span.")
        value = f"CAST(DATE {lit(first.isoformat())} + {function}(CAST(i * {step * times} AS INTEGER)) AS DATE)"
        return (
            f"SELECT v AS {name}, CAST(i + 1 AS VARCHAR) AS {RID}, i + 1 AS {ORD} "
            f"FROM (SELECT i, {value} AS v FROM range({most}) t(i)) WHERE v <= DATE {lit(last.isoformat())}"
        )
    first, last = _number(p["from"], "start"), _number(p["to"], "end")
    if step == 0:
        raise UserError("The step cannot be 0.")
    if (last - first) * step < 0:
        raise UserError("With that step the series never reaches its end.", "Swap start and end, or flip the step's sign.")
    count = math.floor((last - first) / step + 1e-9) + 1
    if count > SEQUENCE_MAX:
        raise UserError(f"That would be {count:,} rows; the most is {limit_said('SEQUENCE_ROWS', SEQUENCE_MAX)}.", "Larger step, or shorter span.")
    whole = isinstance(first, int) and isinstance(step, int)
    value = f"{first} + i * {step}" if whole else f"round(CAST({first!r} AS DOUBLE) + i * CAST({step!r} AS DOUBLE), 10)"
    return f"SELECT {value} AS {name}, CAST(i + 1 AS VARCHAR) AS {RID}, i + 1 AS {ORD} FROM range({count}) t(i)"


def say_sequence(p: dict) -> str:
    if p["what"] == "dates":
        every = f"{p['step']} {p['unit']}{'' if str(p['step']) == '1' else 's'}"
        return f"Generate series: dates {p['from']} to {p['to']}, step {every}"
    return f"Generate series: {p['from']} to {p['to']}, step {p['step']}"


# ---------------------------------------------------------------- blank and branch


def clean_blank(p: dict) -> dict:
    columns = p.get("columns")
    if not isinstance(columns, list) or not columns or not all(isinstance(name, str) for name in columns):
        raise UserError("Type at least one column name.")
    names = clean_names(columns)
    if len(names) > 500:
        raise UserError("An empty table can start with 500 columns at most.")
    return {"columns": names}


def blank_table_sql(p: dict) -> str:
    items = ", ".join(f"CAST(NULL AS VARCHAR) AS {qi(name)}" for name in p["columns"])
    return f"SELECT {items}, CAST(NULL AS VARCHAR) AS {RID}, CAST(NULL AS BIGINT) AS {ORD} WHERE FALSE"


def branch_sql(source: Any) -> str:
    items = ", ".join(qi(column["name"]) for column in source.columns)
    return f"SELECT {items}, {RID}, {ORD} FROM {source.table}"


# ---------------------------------------------------------------- the step add_rows


def _cell_text(value: Any) -> str | None:
    if value is None or isinstance(value, str):
        return value or None
    if isinstance(value, bool):
        return "true" if value else "false"
    return repr(value) if isinstance(value, float) else str(value)


def _typed_rows(p: dict) -> list[list]:
    rows = p.get("rows")
    readable = isinstance(rows, list) and all(
        isinstance(row, list) and all(isinstance(value, (str, int, float, bool, type(None))) for value in row) for row in rows
    )
    if not readable:
        raise UserError("The rows to add cannot be read.")
    if len(rows) > ROWS_MAX:
        raise UserError(f"One step can add {limit_said('TYPED_ROWS', ROWS_MAX)} at most.", "Paste a longer list as a table.")
    return rows


@_op("add_rows")
def _add_rows(p: dict, ctx: StepCtx) -> str:
    """The table, then the typed rows under it. A new row's identity is "+n", counted on from the
    highest "+n" the table has at that point, so it stays the same while the rows above stay."""
    rows, width = _typed_rows(p), len(ctx.columns)
    names = ", ".join(qi(column["name"]) for column in ctx.columns)
    keep = f"SELECT {names}, {RID}, {ORD} FROM {ctx.src}"
    if not rows:
        return keep
    if any(len(row) > width for row in rows):
        raise UserError(f"A row to add has more cells than {ctx.table} has columns.")
    values = ", ".join(
        f"({number}, {', '.join(lit(_cell_text(value)) for value in [*row, *[None] * (width - len(row))])})"
        for number, row in enumerate(rows, start=1)
    )
    cells = ", ".join(
        f"CAST(TRY_CAST(v.c{position} AS {column['type']}) AS {column['type']})" for position, column in enumerate(ctx.columns)
    )
    marked = f"max(TRY_CAST(substr({RID}, 2) AS BIGINT)) FILTER (WHERE starts_with({RID}, '+'))"
    return (
        f"{keep} UNION ALL SELECT {cells}, '+' || CAST(m.r + v.i AS VARCHAR), CAST(m.o + v.i AS BIGINT) "
        f"FROM (VALUES {values}) v(i, {', '.join(f'c{position}' for position in range(width))}), "
        f"(SELECT coalesce({marked}, 0) AS r, coalesce(max({ORD}), 0) AS o FROM {ctx.src}) m"
    )


@_words("add_rows")
def _say_add_rows(p: dict) -> str:
    count = len(p["rows"])
    return f"Insert {count:,} row{'' if count == 1 else 's'}"


def add_rows(case: Any, nid: str, rows: Any) -> str:
    """Add typed rows under a table as (part of) an add_rows step at its end; returns the step id.

    Every cell is read the way a cell typed into the grid is read ("1,200" in a number column,
    "3/9/2026" in a date column) and one that does not fit its column is refused, naming the
    column. A row may also be {column: value}. The rows join the step before them when that is
    an add_rows step that is switched on.
    """
    from app import engine, nodes, steps  # they import this module

    if not isinstance(rows, list) or not rows:
        raise UserError("There is no row to add.")
    with case.lock:
        node = nodes.get_node(case.recipe, nid)
        columns = engine.columns(case, nid)
        typed = []
        for row in rows:
            if isinstance(row, dict):
                known = {norm(column["name"]) for column in columns}
                for name in row:
                    if not isinstance(name, str) or norm(name) not in known:
                        raise UserError(f'{node["name"]} has no column "{name}".')
                row = [next((value for name, value in row.items() if norm(name) == norm(column["name"])), None) for column in columns]
            if not isinstance(row, list) or len(row) > len(columns):
                raise UserError(f"A row to add has more cells than {node['name']} has columns.")
            cells = [_cell_text(value) if isinstance(value, (str, int, float, bool, type(None))) else str(value) for value in row]
            typed.append([_cell_text(parse_cell(text, column["family"], column["name"])) for text, column in zip(cells, columns)])
        last = node["steps"][-1] if node["steps"] else None
        if last and last["op"] == "add_rows" and last.get("enabled", True):
            steps.update_step(case, nid, last["id"], params={"rows": [*last["params"]["rows"], *typed]})
            return last["id"]
        return steps.add_step(case, nid, "add_rows", {"rows": typed})


# ---------------------------------------------------------------- split in two


def split_in_two(case: Any, nid: str, where: Any, at: Any = None) -> list[str]:
    """Two tables from one by a condition (see the module docstring); returns [yes id, no id]."""
    from app import engine, nodes  # they import this module
    from app.case import validate_graph

    if not isinstance(where, dict) or not where:
        raise UserError("Pick the condition to split by.")
    if at is not None and not isinstance(at, str):
        raise UserError("An input names a table id and a step.")
    with case.lock:
        node = nodes.get_node(case.recipe, nid)
        spots = nodes._spots(case.recipe, "branch", [nid], [at or None])
        names = []
        for end in ("yes", "no"):
            taken = {"nodes": {**case.recipe["nodes"], **{str(i): {"name": name} for i, name in enumerate(names)}}}
            names.append(nodes.unique_table_name(taken, f"{node['name']}_{end}"))

        def mutate(recipe: dict) -> list[str]:
            made = []
            for name, mode in zip(names, ("keep", "remove")):
                new = case.next_id(recipe, "node")
                sid = case.next_id(recipe, "step")
                step = {"id": sid, "op": "filter", "params": {"where": where, "mode": mode}, "auto": False, "enabled": True}
                table = {"id": new, "name": name, "kind": "branch", "inputs": [nid], "params": {}, "steps": [step], "pos": None, "note": ""}
                recipe["nodes"][new] = {**table, **({"at": list(spots)} if spots else {})}
                validate_graph(recipe)  # before the engine walks the graph
                engine.check_node(case, recipe, new)
                engine.check_step(case, recipe, new, sid)
                made.append(new)
            nodes.relink_queries(recipe)  # a query may have been waiting for a table of one of these names
            return made

        return case.commit(f"Split {node['name']} in two", mutate)
