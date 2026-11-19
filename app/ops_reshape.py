"""Options of Summarize and Pivot, and the step that pulls values out of JSON (SPEC 15.5).

    clean_each(p) -> {"each", "each_of", "each_cols"}       the "for every column" settings of a summary, checked
    each_parts(source, p, taken) -> [{"name", ...AggPart}]  one number per column that fits, per calculation
    summary_sql(source, dims, values, subtotals, gaps, cur) -> SELECT
                                                 a summary with a total row after each level of its groups
                                                 and / or with the groups that have no rows
    only_values(dim, family, listed) -> [value...]          the values a pivot is limited to, as typed values
    json_path(path) -> JSONPath;  path_parts(path);  keys_of(texts) -> [{"path", "kind", "rows", "items"?}]
    the step `json_fields`                       values of a JSON cell (or of a list / struct column) as columns

`app/nodes.py` checks the settings and calls these; a `source` is a nodes.Input (name, table, columns,
col()). Nothing here imports nodes, steps or rows.

Subtotals: one aggregate over GROUP BY ROLLUP, so a total is worked out from the rows themselves (an
average of everything, never an average of averages). The group columns turn into text, so that the
cell of the level that is totalled can say Total; the cells to its right stay blank. Order: every group
is followed by its total, the total of everything comes last.

Empty groups: every combination of the values of the group columns gets a row. The values of a
column are the ones it holds; for a date grouped by day, week, month, quarter, year, date and hour,
minute or second also every period between the first and the last one, for a weekday all seven, for
an hour of the day all 24, for ranges every range. A group with no rows has 0 for totals and counts
and blank for everything else.

A path names a value inside a JSON cell: keys joined by dots, a position in a list in square brackets
counted from 1 (`items[1].price`); a key that holds a dot, a bracket or a space at its end is written
in double quotes (`"unit.price"`). A path that starts with `$` is taken as JSONPath as it is.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from typing import Any

import duckdb

from app import dims, measures, sqlutil
from app.config import limit_said, limits
from app.errors import UserError
from app.ops_base import StepCtx, _op, _with_new, _words
from app.sqlutil import ORD, RID, check_new_name, listing, lit, norm, qi, tidy_name, unique_name

EACH = (
    "sum", "avg", "median", "min", "max", "count", "count_distinct", "p90", "stddev", "var", "first", "last", "mode",
    "list", "list_distinct", "product",
)  # fmt: skip  - the calculations that need nothing but a column
EACH_OF = ("numbers", "all", "cols")
EACH_WORDS = {
    "sum": "Sum", "avg": "Mean", "median": "Median", "min": "Min", "max": "Max", "count": "Count",
    "count_distinct": "Count distinct", "p90": "90th percentile", "stddev": "Std dev", "var": "Variance", "first": "First",
    "last": "Last", "mode": "Mode", "product": "Product", "list": "List", "list_distinct": "Distinct list",
}  # fmt: skip
EACH_OF_WORDS = {"numbers": "numeric columns", "all": "all columns", "cols": "selected columns"}
GAPS_MAX = limits.GAPS_ROWS  # most rows a summary with its empty groups may have (AUGER_GAPS_ROWS)
KEYS_ROWS = limits.JSON_SAMPLE_CELLS  # filled cells looked at to list the keys of a JSON column (AUGER_JSON_SAMPLE_CELLS)
KEYS_MAX = limits.JSON_KEYS  # most keys listed (AUGER_JSON_KEYS)
ITEMS_MAX = limits.JSON_LIST_POSITIONS  # most positions of a list that are listed (AUGER_JSON_LIST_POSITIONS)
_NUMBERS = ("int", "decimal")
_UNITS = {"day": "day", "week": "week", "month": "month", "quarter": "quarter", "year": "year", "datehour": "hour", "minute": "minute", "second": "second"}  # fmt: skip


# ---------------------------------------------------------------- for every column


def clean_each(p: dict) -> dict:
    """The "for every column" settings of a summary: which calculations (`each`), over which
    columns (`each_of`: the number columns, all columns, or the ones named in `each_cols`)."""
    each, of, cols = p.get("each"), p.get("each_of", "numbers"), p.get("each_cols")
    if each is not None and not (isinstance(each, list) and all(isinstance(agg, str) for agg in each)):
        raise UserError("The calculations for every column cannot be read.")
    for agg in each or []:
        if agg not in EACH:
            raise UserError(f'"{agg}" cannot be worked out for every column. Use one of: {", ".join(EACH)}.')
    if of not in EACH_OF:
        raise UserError(f'"{of}" is not a choice of columns. Use one of: {", ".join(EACH_OF)}.')
    if cols is not None and not (isinstance(cols, list) and all(isinstance(name, str) and name for name in cols)):
        raise UserError("The columns must be a list of names.")
    cols = list(dict.fromkeys(cols)) if cols else None
    if each and of == "cols" and not cols:
        raise UserError("Pick the columns to calculate for.")
    return {"each": list(dict.fromkeys(each)) if each else None, "each_of": of, "each_cols": cols}


def each_parts(source: Any, p: dict, taken: list[str]) -> list[dict]:
    """The numbers that `each` stands for, named: for every column that fits, one per calculation.
    With `each_of` "numbers" the number columns are taken, with "all" every column - a calculation
    that needs numbers then skips the others - and with "cols" the named ones, which must fit. The
    columns the summary is grouped by are left out."""
    each = p.get("each") or []
    if not each:
        return []
    grouped = {norm(dim["col"] if isinstance(dim, dict) else dim) for dim in p.get("by") or []}
    of = p.get("each_of", "numbers")
    if of == "cols":
        columns = list({column["name"]: column for column in map(source.col, p.get("each_cols") or [])}.values())
    else:
        columns = [c for c in source.columns if norm(c["name"]) not in grouped and (of == "all" or c["family"] in _NUMBERS)]
    taken, parts = list(taken), []
    for column in columns:
        for agg in each:
            if of != "cols" and agg in measures.NUMBERS_ONLY and column["family"] not in _NUMBERS:
                continue
            part = {"agg": agg, "col": column["name"]}
            name = unique_name(measures.part_name(part, measures.naming_of(p)), taken)  # a table saved before keeps its names (SPEC 31)
            taken.append(name)
            parts.append({"name": name, **part})
    return parts


# ---------------------------------------------------------------- a summary with subtotals and empty groups


def _series(dim: Any, i: int, src: str) -> str | None:
    """A SELECT of every value (k{i}) a grouped column can take, with its place in the order (o{i});
    None for a column that has no more values than the ones it holds."""
    dim = {"col": dim} if isinstance(dim, str) else dim
    grain, edges = dim.get("grain"), dim.get("bins")
    if grain in dims.STEPS:
        kind = "TIMESTAMP" if grain in dims.MOMENTS else "DATE"
        ends = f"min(__k{i}) FILTER (WHERE isfinite(__k{i})), max(__k{i}) FILTER (WHERE isfinite(__k{i}))"
        return (
            f"SELECT CAST(__u AS {kind}) AS k{i}, CAST(__u AS {kind}) AS o{i} "
            f"FROM (SELECT unnest(generate_series({ends}, INTERVAL {dims.STEPS[grain]})) AS __u FROM {src})"
        )
    if grain == "hour":
        return f"SELECT __u AS k{i}, __u AS o{i} FROM (SELECT unnest(range(24)) AS __u)"
    if grain == "dow":
        return f"SELECT __u AS k{i}, __u AS o{i} FROM (SELECT unnest([{', '.join(map(lit, dims.DOW))}]) AS __u)"
    if edges:
        labels = dims.bin_labels(edges)
        places = ", ".join(str(n) for n in range(len(labels)))
        return f"SELECT unnest([{', '.join(map(lit, labels))}]) AS k{i}, unnest([{places}]) AS o{i}"
    return None


def _check_size(source: Any, dim_list: list[Any], src: str, cur: duckdb.DuckDBPyConnection) -> None:
    counts = []
    for i, dim in enumerate(dim_list):
        dim = {"col": dim} if isinstance(dim, str) else dim
        grain, edges = dim.get("grain"), dim.get("bins")
        if grain in _UNITS:
            span = f"date_diff('{_UNITS[grain]}', min(__k{i}) FILTER (WHERE isfinite(__k{i})), max(__k{i}) FILTER (WHERE isfinite(__k{i})))"
            counts.append(f"coalesce({span}, 0) + 2")
        elif grain == "hour":
            counts.append("25")
        elif grain == "dow":
            counts.append("8")
        elif edges:
            counts.append(str(len(edges) + 2))
        else:
            counts.append(f"count(DISTINCT __k{i}) + 1")
    found = cur.execute(f"SELECT {', '.join(counts)} FROM {src}").fetchone()
    size = 1
    for count in found:
        size *= max(int(count), 1)
    if size > GAPS_MAX:
        raise UserError(
            f"{source.name} with empty groups: about {size:,} rows; the most is {limit_said('GAPS_ROWS', GAPS_MAX)}.",
            "Longer period, fewer keys, or filter first.",
        )


def summary_sql(
    source: Any, dim_list: list[Any], values: list[tuple[str, str, bool]], subtotals: bool = False, gaps: bool = False,
    cur: duckdb.DuckDBPyConnection | None = None,
) -> str:  # fmt: skip
    """One row per combination of the dimensions, as nodes._summary_sql gives it, with a total row
    after each level (`subtotals`) and / or with the combinations that have no rows (`gaps`).
    A value is (column name, aggregate SQL, True when a group with no rows has 0 and not blank).
    Needs at least one dimension. With `cur` the number of rows with gaps is checked first."""
    count = len(dim_list)
    names, first = [], []
    for i, dim in enumerate(dim_list):
        value, _ = dims.dim_sql(dim, source.columns, source.name)
        first += [f"{value} AS __k{i}", f"{dims.dim_order_sql(dim, source.columns, source.name)} AS __o{i}"]
        names.append(unique_name(dims.dim_name(dim), names))
    src = f"(SELECT *, {', '.join(first)} FROM {source.table})"
    levels = range(count)
    keys = ", ".join(f"__k{i}, __o{i}" for i in levels)
    rolled = ", ".join(f"(__k{i}, __o{i})" for i in levels)
    bits = "".join(f", GROUPING(__k{i}) AS __g{i}" for i in levels) if subtotals else ""
    numbers = "".join(f", {aggregate} AS __a{j}" for j, (_, aggregate, _) in enumerate(values))
    grouping = f"GROUP BY ROLLUP ({rolled}) HAVING count(*) > 0" if subtotals else f"GROUP BY {keys}"
    inner = f"SELECT {keys}{bits}{numbers} FROM {src} {grouping}"
    shown = [f"__a{j}" for j in range(len(values))]
    if gaps:
        if cur is not None:
            _check_size(source, dim_list, src, cur)
        domains = []
        for i, dim in enumerate(dim_list):
            held = f"SELECT DISTINCT __k{i} AS k{i}, __o{i} AS o{i} FROM {src}"
            made = _series(dim, i, src)
            domains.append(f"({held} UNION {made}) d{i}" if made else f"({held}) d{i}")
        grid = f"SELECT {', '.join(f'k{i}, o{i}' for i in levels)} FROM {' CROSS JOIN '.join(domains)}"
        if subtotals:
            grid = (
                f"SELECT {', '.join(f'k{i}, o{i}' for i in levels)}{''.join(f', GROUPING(k{i}) AS g{i}' for i in levels)} "
                f"FROM ({grid}) GROUP BY ROLLUP ({', '.join(f'(k{i}, o{i})' for i in levels)}) HAVING count(*) > 0"
            )
        match = [f"s.__k{i} IS NOT DISTINCT FROM g.k{i}" for i in levels]
        match += [f"s.__g{i} = g.g{i}" for i in levels] if subtotals else []
        picked = [f"g.k{i} AS __k{i}, g.o{i} AS __o{i}" for i in levels]
        picked += [f"g.g{i} AS __g{i}" for i in levels] if subtotals else []
        picked += [f"{f'coalesce(s.__a{j}, 0)' if zero else f's.__a{j}'} AS __a{j}" for j, (_, _, zero) in enumerate(values)]
        inner = f"SELECT {', '.join(picked)} FROM ({grid}) g LEFT JOIN ({inner}) s ON {' AND '.join(match)}"
    outer, parts, order = [], [], []
    for i, name in enumerate(names):
        if subtotals:
            total = f"__g{i} = 1" + (f" AND __g{i - 1} = 0" if i else "")
            outer.append(f"CASE WHEN {total} THEN 'Total' ELSE CAST(__k{i} AS VARCHAR) END AS {qi(name)}")
            order.append(f"__g{i}")
        else:
            outer.append(f"__k{i} AS {qi(name)}")
        parts.append(f"coalesce('v' || CAST(__k{i} AS VARCHAR), 'n')")
        order.append(f"__o{i} NULLS LAST")
    outer += [f"{column} AS {qi(name)}" for column, (name, _, _) in zip(shown, values)]
    rid = f"md5(concat_ws(chr(31), {', '.join(parts)}))"
    if subtotals:
        depth = " + ".join(f"__g{i}" for i in levels)
        total_rid = f"'total:' || md5(concat_ws(chr(31), {', '.join(parts)}, CAST({depth} AS VARCHAR)))"
        rid = f"CASE WHEN __g{count - 1} = 1 THEN {total_rid} ELSE {rid} END"
    return f"SELECT {', '.join(outer)}, {rid} AS {RID}, row_number() OVER (ORDER BY {', '.join(order)}) AS {ORD} FROM ({inner})"


# ---------------------------------------------------------------- a pivot limited to typed values

_KIND = {"int": "a whole number", "decimal": "a number", "date": "a date", "datetime": "a date and time", "bool": "yes or no"}


def only_values(dim: Any, family: str, listed: list[Any]) -> list[Any]:
    """The values a pivot is limited to, read as values of the column that is spread out: numbers,
    dates (YYYY-MM-DD), date-times, yes / no, text. Nothing, or "(blank)", is the blank value."""
    found: list[Any] = []
    for item in listed:
        text = item if isinstance(item, str) else None if item is None else str(item).lower() if isinstance(item, bool) else str(item)
        if text is None or not text.strip() or text.strip() == dims.BLANK_LABEL:
            value = None
        else:
            try:
                raw = text.strip()
                if family == "int":
                    digits = raw.replace(",", "")
                    if digits.lstrip("+-").isdigit():
                        value = int(digits)
                    elif float(digits).is_integer():  # 5.0
                        value = int(float(digits))
                    else:
                        raise ValueError(raw)
                elif family == "decimal":
                    value = float(raw.replace(",", ""))
                elif family == "date":
                    value = date.fromisoformat(raw[:10])
                elif family == "datetime":
                    value = datetime.fromisoformat(raw)
                elif family == "bool":  # yes / no in every language of app/locale_words.py, y / n, 1 / 0, true / false
                    value = sqlutil._parse_bool(raw)
                else:
                    value = text
            except ValueError:
                raise UserError(f'"{text}" is not {_KIND[family]}, which is what {dims.dim_title(dim)} holds.') from None
        if not any(type(v) is type(value) and v == value for v in found):
            found.append(value)
    return found


# ---------------------------------------------------------------- paths into JSON

_TOKEN = re.compile(r'"([^"]*)"|\[(\d+)\]|([^.\[\]"]+)')


def path_parts(path: Any) -> list[str | int]:
    """A path as its keys (text) and positions (whole numbers from 1)."""
    if not isinstance(path, str) or not path.strip():
        raise UserError("Type the name of a value inside the cell, for example address.city.")
    text, at, parts = path.strip(), 0, []
    while at < len(text):
        if text[at] == ".":
            at += 1
            if at >= len(text) or text[at] in ".[":
                raise UserError(f'"{path}" cannot be read: a dot must be followed by a name.')
            continue
        found = _TOKEN.match(text, at)
        if found is None or (found.group(2) is not None and int(found.group(2)) < 1):
            raise UserError(f'"{path}" cannot be read.', "Write a.b, or a[1] for a list.")
        quoted, position, plain = found.groups()
        parts.append(int(position) if position is not None else quoted if quoted is not None else plain.strip())
        at = found.end()
    if not parts:
        raise UserError(f'"{path}" cannot be read.')
    return parts


def json_path(path: Any) -> str:
    """The JSONPath of a path: address.city -> $."address"."city", items[1] -> $."items"[0]."""
    if isinstance(path, str) and path.strip().startswith("$"):
        return path.strip()
    return "$" + "".join(f"[{part - 1}]" if isinstance(part, int) else f'."{part}"' for part in path_parts(path))


def _key(key: str) -> str:
    return key if key == key.strip() and not any(mark in key for mark in '.[]"') else f'"{key}"'


def keys_of(texts: list[str | None]) -> list[dict]:
    """What can be pulled out of JSON cells: every key, nested ones as paths, in the order met.
    An entry is {"path", "kind": "value" | "group" | "list", "rows": cells that have it, "items":
    the longest list, for a list}; a list also lists its positions [1], [2] ... (up to ITEMS_MAX)."""
    found: dict[str, dict] = {}

    def note(path: str, kind: str, seen: set[str], items: int = 0) -> None:
        if path not in found:
            if len(found) >= KEYS_MAX:
                return
            found[path] = {"path": path, "kind": kind, "rows": 0}
        entry = found[path]
        if path not in seen:
            seen.add(path)
            entry["rows"] += 1
        if kind != "value" and entry["kind"] == "value":
            entry["kind"] = kind
        if kind == "list":
            entry["items"] = max(entry.get("items", 0), items)

    def walk(value: Any, path: str, seen: set[str]) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if '"' in key or key == "":
                    continue  # no path can name it
                below = f"{path}.{_key(key)}" if path else _key(key)
                note(below, "group" if isinstance(item, dict) else "list" if isinstance(item, list) else "value", seen, len(item) if isinstance(item, list) else 0)
                walk(item, below, seen)
        elif isinstance(value, list):
            for position, item in enumerate(value[:ITEMS_MAX], start=1):
                below = f"{path}[{position}]"
                note(below, "group" if isinstance(item, dict) else "list" if isinstance(item, list) else "value", seen, len(item) if isinstance(item, list) else 0)
                if isinstance(item, dict):
                    walk(item, below, seen)

    for text in texts:
        if not isinstance(text, str):
            continue
        try:
            value = json.loads(text)
        except ValueError:
            continue
        walk(value, "", set())
    return list(found.values())


# ---------------------------------------------------------------- the step json_fields


def _made_name(path: str, prefix: str, sep: str) -> str:
    if path.strip().startswith("$"):
        return tidy_name(prefix + path.strip().lstrip("$.").replace('"', ""), "value")
    return tidy_name(prefix + sep.join(str(part) for part in path_parts(path)), "value")


def _fields(p: dict, ctx: StepCtx) -> list[tuple[str, str]]:
    """(path, name of its column) for every field of the step, in the order given."""
    fields, prefix, sep = p.get("fields"), p.get("prefix"), p.get("sep", "_")
    if not isinstance(fields, dict) or not fields:
        raise UserError("Pick at least one value to pull out.")
    if prefix is not None and not isinstance(prefix, str):
        raise UserError("The name prefix must be text.")
    if not isinstance(sep, str):
        raise UserError("What joins the names must be text.")
    taken, named = [column["name"] for column in ctx.columns], []
    for path, name in fields.items():
        json_path(path)  # raises when it cannot be read
        if name is not None and not isinstance(name, str):
            raise UserError(f'The name for "{path}" must be text.')
        if name and name.strip():
            name = check_new_name(name)
        else:
            name = unique_name(_made_name(path, prefix or "", sep), taken)
        taken.append(name)
        named.append((path, name))
    return named


@_op("json_fields")
def _json_fields(p: dict, ctx: StepCtx) -> str:
    column = ctx.col(p.get("col"))
    ref = qi(column["name"])
    new = []
    for path, name in _fields(p, ctx):
        where = lit(json_path(path))
        if column["family"] == "text":
            new.append((f"(CASE WHEN json_valid({ref}) THEN json_extract_string({ref}, {where}) END)", name))
        else:
            new.append((f"json_extract_string(to_json({ref}), {where})", name))
    return _with_new(ctx, new, after=column["name"])


@_words("json_fields")
def _say_json_fields(p: dict) -> str:
    return f"Extract JSON {listing(list(p['fields']))} from {p['col']}"
