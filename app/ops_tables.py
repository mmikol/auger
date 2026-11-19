"""The SQL of the newer kinds of table (SPEC 15.3): describe, relate, count_values, transpose,
explode, and a pivot with totals or percentages. `app/nodes.py` checks the settings and calls these; a `source`
is a nodes.Input (name, table, columns, col()).

    describe_sql(source, columns) -> SELECT      one row per column: type, filled, blank, different values, lowest,
                                                 highest, average, quarter points, most common value
    relate_sql(source, columns) -> SELECT        one row per pair of number columns: strength (-1 to 1) and rows
    count_sql(source, columns) -> SELECT         one row per value (or combination): rows, % of rows, running %
    transpose_sql(source, names, cur, common_type) -> SELECT    rows become columns (up to TRANSPOSE_MAX rows)
    explode_sql(source, col, by, how, position) -> SELECT    one row per item of a cell that holds a list (text cut
                                                 at a separator, or a JSON list), numbered on request
    pivot_sql(source, dim_list, cells, totals, show, total_row, total_col, names) -> SELECT

Every one is a single pass with one aggregate; none glues aggregates together with UNION ALL
(ARCHITECTURE 9). The strength of a pair is the straight-line (Pearson) one over the rows where
both cells are filled; a column that never changes has none, which shows as a blank.
"""

from __future__ import annotations

from typing import Any, Callable

import duckdb

from app import dims
from app.config import limit_said, limits
from app.errors import UserError
from app.sqlutil import FAMILY_LABEL, ORD, RID, WS, blank_sql, lit, qi, tidy_name, unique_name

TRANSPOSE_MAX = limits.TRANSPOSE_ROWS  # most rows a table can have to be turned on its side (AUGER_TRANSPOSE_ROWS)
RELATE_MAX = limits.CORRELATE_COLUMNS  # most number columns compared pair by pair (AUGER_CORRELATE_COLUMNS)
DESCRIBE_COLUMNS = (
    "column", "type", "filled", "blank", "different values", "lowest", "highest", "average",
    "lower quarter", "median", "upper quarter", "most common",
)  # fmt: skip
RELATE_COLUMNS = ("column a", "column b", "strength", "rows")
COUNT_COLUMNS = ("rows", "% of rows", "running %")
EXPLODE_HOW = ("text", "json")  # what a cell to split into rows holds: text with a separator, or a JSON list
_NUMBERS = ("int", "decimal")


def _present(column: dict) -> str:
    ref = qi(column["name"])
    return f"(CASE WHEN {blank_sql(ref, 'text')} THEN NULL ELSE {ref} END)" if column["family"] == "text" else ref


def _picked(source: Any, names: list[str] | None) -> list[dict]:
    """The named columns of the table (once each, in the order given), or all of them."""
    if names is None:
        return list(source.columns)
    return list({column["name"]: column for column in map(source.col, names)}.values())


def _unnested(lists: list[tuple[str, list[str]]]) -> str:
    """Select items that lay parallel lists out as rows: (output name, [SQL of each row's value])."""
    return ", ".join(f"unnest([{', '.join(values)}]) AS {name}" for name, values in lists)


def describe_parts(source: Any, names: list[str] | None) -> list[str]:
    """The describe of the columns as SELECTs of AUGER_PROFILE_COLUMNS columns each, rows numbered on from
    part to part (agent memory, B16: one SELECT of every column held 1 GB at 300 columns and DuckDB refused
    1,000 for its expression depth; a part at a time, 3,000 columns take a few seconds)."""
    columns = _picked(source, names)
    size = max(1, int(limits.PROFILE_COLUMNS))
    return [_describe_part(source, columns[at : at + size], at) for at in range(0, len(columns), size)] or [_describe_part(source, [], 0)]


def describe_sql(source: Any, names: list[str] | None) -> str:
    """One SELECT of `describe_parts`: the part itself, or the parts one after another."""
    parts = describe_parts(source, names)
    return parts[0] if len(parts) == 1 else " UNION ALL ".join(f"SELECT * FROM ({part})" for part in parts)


def _describe_part(source: Any, columns: list[dict], first: int) -> str:
    aggregates, rows = ["count(*) AS __n"], {name: [] for name in DESCRIBE_COLUMNS}
    for i, column in enumerate(columns):
        value, number = _present(column), column["family"] in _NUMBERS
        aggregates += [
            f"count({value}) AS __f{i}",
            f"count(DISTINCT {value}) AS __d{i}",
            f"CAST(min({value}) AS VARCHAR) AS __lo{i}",
            f"CAST(max({value}) AS VARCHAR) AS __hi{i}",
            f"CAST({f'avg({value})' if number else 'NULL'} AS DOUBLE) AS __av{i}",
            f"{f'quantile_cont(CAST({value} AS DOUBLE), [0.25, 0.5, 0.75])' if number else 'CAST(NULL AS DOUBLE[])'} AS __q{i}",
            f"(SELECT CAST(__v AS VARCHAR) FROM (SELECT {value} AS __v, count(*) AS __c FROM {source.table} GROUP BY 1) "
            f"WHERE __v IS NOT NULL ORDER BY __c DESC, __v LIMIT 1) AS __mc{i}",
        ]
        cells = [
            lit(column["name"]), lit(FAMILY_LABEL.get(column["family"], column["type"])), f"__f{i}", f"__n - __f{i}", f"__d{i}",
            f"__lo{i}", f"__hi{i}", f"__av{i}", f"__q{i}[1]", f"__q{i}[2]", f"__q{i}[3]", f"__mc{i}",
        ]  # fmt: skip
        for name, cell in zip(DESCRIBE_COLUMNS, cells):
            rows[name].append(cell)
    lists = [(qi(name), cells) for name, cells in rows.items()]
    lists += [(RID, rows["column"]), (ORD, [f"CAST({i} AS BIGINT)" for i in range(first + 1, first + len(columns) + 1)])]
    return f"SELECT {_unnested(lists)} FROM (SELECT {', '.join(aggregates)} FROM {source.table})"


def relate_sql(source: Any, names: list[str] | None) -> str:
    columns = [column for column in _picked(source, names) if names is not None or column["family"] in _NUMBERS]
    for column in columns:
        if column["family"] not in _NUMBERS:
            raise UserError(f'"{column["name"]}" is not a number.', "Cast it to a number first.")
    if len(columns) < 2:
        raise UserError(f"{source.name} needs at least two number columns for this.")
    if len(columns) > RELATE_MAX:
        raise UserError(f"{len(columns)} number columns; the most is {limit_said('CORRELATE_COLUMNS', RELATE_MAX)}.", "Pick the columns.")
    aggregates, rows = [], {name: [] for name in RELATE_COLUMNS}
    pairs = [(a, b) for i, a in enumerate(columns) for b in columns[i + 1 :]]
    for i, (a, b) in enumerate(pairs):
        x, y = f"CAST({qi(a['name'])} AS DOUBLE)", f"CAST({qi(b['name'])} AS DOUBLE)"
        # agent memory: count(CASE ...), not count(*) FILTER (...): each FILTER held a chunk of every input of the
        # query, 7 GB outside AUGER_MEMORY for 30 columns (435 pairs); the same counts in 0.2 s and 60 MB
        aggregates += [f"corr({x}, {y}) AS __r{i}", f"count(CASE WHEN {x} IS NOT NULL AND {y} IS NOT NULL THEN 1 END) AS __n{i}"]
        strength = f"CASE WHEN __r{i} IS NULL OR isnan(__r{i}) THEN NULL ELSE greatest(-1, least(1, __r{i})) END"
        for name, cell in zip(RELATE_COLUMNS, (lit(a["name"]), lit(b["name"]), strength, f"__n{i}")):
            rows[name].append(cell)
    lists = [(qi(name), cells) for name, cells in rows.items()]
    lists += [(RID, [lit(f"{a['name']}\x1f{b['name']}") for a, b in pairs]), ("__p", [str(i) for i in range(len(pairs))])]
    return (
        f"SELECT * EXCLUDE (__p), row_number() OVER (ORDER BY abs({qi('strength')}) DESC NULLS LAST, __p) AS {ORD} "
        f"FROM (SELECT {_unnested(lists)} FROM (SELECT {', '.join(aggregates)} FROM {source.table}))"
    )


def count_sql(source: Any, names: list[str]) -> str:
    """How many rows hold each value of the columns (each combination, for several): the most
    common first, equal counts in order of value. Blank cells are one value. Percentages are 0 to 100."""
    columns = _picked(source, names)
    made: list[str] = []
    for name in COUNT_COLUMNS:
        made.append(unique_name(name, [column["name"] for column in columns] + made))
    keys = [f"__k{i}" for i in range(len(columns))]
    inner = ", ".join(f"{_present(column)} AS {key}" for column, key in zip(columns, keys))
    outer = ", ".join(f"{key} AS {qi(column['name'])}" for column, key in zip(columns, keys))
    order = ", ".join(["__n DESC", *(f"{key} NULLS LAST" for key in keys)])
    rid = ", ".join(f"coalesce('v' || CAST({key} AS VARCHAR), 'n')" for key in keys)
    so_far = f"sum(__n) OVER (ORDER BY {order} ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)"
    return (
        f"SELECT {outer}, __n AS {qi(made[0])}, 100.0 * __n / sum(__n) OVER () AS {qi(made[1])}, "
        f"100.0 * {so_far} / sum(__n) OVER () AS {qi(made[2])}, "
        f"md5(concat_ws(chr(31), {rid})) AS {RID}, row_number() OVER (ORDER BY {order}) AS {ORD} "
        f"FROM (SELECT {inner}, count(*) AS __n FROM {source.table} GROUP BY ALL)"
    )


def transpose_sql(source: Any, names: str | None, cur: duckdb.DuckDBPyConnection, common_type: Callable[[list[dict]], str]) -> str:
    """One row per column of the table, one column per row of it. The new columns are called after
    the values of the `names` column (which is then left out), or Row 1, Row 2 ... All cells share
    one type: their own when the columns agree, otherwise text."""
    header = source.col(names) if names else None
    body = [column for column in source.columns if header is None or column["name"] != header["name"]]
    if not body:
        raise UserError(f"{source.name} has no other column to turn into rows.")
    label = f"{qi(header['name'])}" if header else "NULL"
    found = cur.execute(f"SELECT {label} FROM {source.table} ORDER BY {ORD} LIMIT {TRANSPOSE_MAX + 1}").fetchall()
    if len(found) > TRANSPOSE_MAX:
        raise UserError(
            f"{source.name} has more than {limit_said('TRANSPOSE_ROWS', TRANSPOSE_MAX)}, too many to turn into columns.",
            "Filter or summarize it first.",
        )
    taken = [unique_name("column", [dims.dim_label(names, value) for (value,) in found] if header else [])]
    for position, (value,) in enumerate(found, start=1):
        taken.append(unique_name(tidy_name(dims.dim_label(names, value), "column") if header else f"Row {position}", taken))
    target = common_type(body)
    fields = ", ".join(f"({lit(column['name'])}, {i})" for i, column in enumerate(body))
    values = ", ".join(f"CAST({qi(column['name'])} AS {target})" for column in body)
    # agent memory: max(CASE ...), not max(...) FILTER (...): one FILTER per row of the table held 1.6 GB outside
    # AUGER_MEMORY for 200 rows (every FILTER gets a chunk of all the aggregates' inputs)
    cells = "".join(f", max(CASE WHEN u.__n = {n} THEN u.__v END) AS {qi(name)}" for n, name in enumerate(taken[1:], start=1))
    return (
        f"SELECT f.__f AS {qi(taken[0])}{cells}, f.__f AS {RID}, CAST(f.__i + 1 AS BIGINT) AS {ORD} "
        f"FROM (VALUES {fields}) f(__f, __i) LEFT JOIN ("
        f"SELECT unnest(range({len(body)})) AS __i, unnest([{values}]) AS __v, __n "
        f"FROM (SELECT *, row_number() OVER (ORDER BY {ORD}) AS __n FROM {source.table})"
        f") u ON u.__i = f.__i GROUP BY f.__f, f.__i"
    )


def explode_sql(source: Any, name: str, by: str, how: str = "text", position: bool = False) -> str:
    """One row per item of a cell that holds a list, the rest of the row repeated.

    how "text": the cell is cut at `by`; every item is trimmed and empty items are dropped.
    how "json": the cell is a JSON list (or the column a list column); every item is kept, as text -
    a list or a group inside it as its JSON. A cell that is no list keeps its one row as it is.
    A cell with no item keeps its one row, blank. With `position` a column <name>_item numbers the
    items of each cell from 1 (blank for a row that holds no item)."""
    column = source.col(name)
    ref = qi(column["name"])
    text = ref if column["family"] == "text" else f"CAST({ref} AS VARCHAR)"
    if how == "json":
        cell = ref if column["family"] == "text" else f"to_json({ref})"
        valid = f"json_valid({ref}) AND " if column["family"] == "text" else ""
        items = f"(CASE WHEN {valid}json_type({cell}) = 'ARRAY' THEN json_extract_string({cell}, '$[*]') END)"
        alone = f"CASE WHEN {items} IS NULL THEN CAST({cell} AS VARCHAR) END"
    else:
        items = f"list_filter(list_transform(str_split({text}, {lit(by)}), lambda x: trim(x, {WS})), lambda x: x <> '')"
        alone = "CAST(NULL AS VARCHAR)"
    kept = f"CASE WHEN coalesce(len({items}), 0) = 0 THEN [{alone}] ELSE {items} END"
    numbered = unique_name(f"{column['name']}_item", [c["name"] for c in source.columns]) if position else None
    inner = ", ".join("unnest(__items) AS __v" if c is column else qi(c["name"]) for c in source.columns)
    outer = ", ".join(
        f"__v AS {ref}" + (f", CASE WHEN __n > 0 THEN __i END AS {qi(numbered)}" if numbered else "") if c is column else qi(c["name"])
        for c in source.columns
    )
    return (
        f"SELECT {outer}, __r || ':' || __i AS {RID}, row_number() OVER (ORDER BY __o, __i) AS {ORD} "
        f"FROM (SELECT {inner}, unnest(range(1, len(__items) + 1)) AS __i, __n, {RID} AS __r, {ORD} AS __o "
        f"FROM (SELECT *, {kept} AS __items, coalesce(len({items}), 0) AS __n FROM {source.table}))"
    )


# ---------------------------------------------------------------- pivot with totals and percentages


def _percent(cell: str, of: str) -> str:
    return f"100 * CAST({cell} AS DOUBLE) / nullif(CAST({of} AS DOUBLE), 0)"


def pivot_sql(
    source: Any, dim_list: list[dict], across: str, parts: list[tuple[list[tuple[str, str]], str, str]],
    show: str, total_row: bool, total_col: bool,
) -> str:  # fmt: skip
    """A pivot that needs more than one aggregate per group can give: a total row, or cells as a %.

    `across` is the SQL of the value that is spread over columns; a part is ([(column name,
    aggregate of one across-value)...], the name of its total column, the aggregate over every
    across-value). The total row and the total column are worked out from the rows themselves
    (an average of everything, not an average of averages). A % is of the row's total ("row"),
    of the column's total ("col") or of the grand total ("all"); 0 to 100.

    One aggregate over GROUPING SETS gives the groups and the total row together.
    """
    first, keys, order, names, grouped = [f"{across} AS __c"], [], [], [], []
    for i, dim in enumerate(dim_list):
        value, _ = dims.dim_sql(dim, source.columns, source.name)
        first += [f"{value} AS __k{i}", f"{dims.dim_order_sql(dim, source.columns, source.name)} AS __o{i}"]
        names.append(unique_name(dims.dim_name(dim), names))
        grouped += [f"__k{i}", f"__o{i}"]
        keys.append(f"coalesce('v' || CAST(__k{i} AS VARCHAR), 'n')")
        order.append(f"__o{i} NULLS LAST")
    inner, middle, outer = list(grouped), [], []
    for i, name in enumerate(names):
        label = f"CASE WHEN __g = 1 THEN 'Total' ELSE CAST(__k{i} AS VARCHAR) END" if total_row and i == 0 else f"__k{i}"
        outer.append(f"{label} AS {qi(name)}")
    for m, (cells, total_name, total) in enumerate(parts):
        inner.append(f"{total} AS __t{m}")
        middle.append(f"max(CASE WHEN __g = 1 THEN __t{m} END) OVER () AS __ct{m}")
        for j, (name, aggregate) in enumerate(cells):
            inner.append(f"{aggregate} AS __a{m}_{j}")
            middle.append(f"max(CASE WHEN __g = 1 THEN __a{m}_{j} END) OVER () AS __c{m}_{j}")
            of = {"row": f"__t{m}", "col": f"__c{m}_{j}", "all": f"__ct{m}"}.get(show)
            outer.append(f"{_percent(f'__a{m}_{j}', of) if of else f'__a{m}_{j}'} AS {qi(name)}")
        if total_col:
            of = {"row": f"__t{m}", "col": f"__ct{m}", "all": f"__ct{m}"}.get(show)
            outer.append(f"{_percent(f'__t{m}', of) if of else f'__t{m}'} AS {qi(total_name)}")
    if dim_list:
        sets = f" GROUP BY GROUPING SETS (({', '.join(grouped)}), ()) HAVING count(*) > 0"
        inner.append("GROUPING(__k0) AS __g")
        rid = f"CASE WHEN __g = 1 THEN 'total' ELSE md5(concat_ws(chr(31), {', '.join(keys)})) END"
        rank = f"row_number() OVER (ORDER BY __g, {', '.join(order)})"
        kept = "" if total_row else " WHERE __g = 0"
    else:
        sets, rid, rank, kept = "", "md5('')", "CAST(1 AS BIGINT)", ""
        inner.append("1 AS __g")
    return (
        f"SELECT {', '.join(outer)}, {rid} AS {RID}, {rank} AS {ORD} FROM ("
        f"SELECT *, {', '.join(middle)} FROM ("
        f"SELECT {', '.join(inner)} FROM (SELECT *, {', '.join(first)} FROM {source.table}){sets})){kept}"
    )


def pivot_names(taken: list[str], labels: list[str], measures: list[str], total_col: bool) -> list[tuple[list[str], str]]:
    """The column names of a pivot: per measure, (one name per across-value, the name of its total).
    With one measure a column is called after the across-value; with several, "<value> - <measure>".
    Names are made usable and unique (ignoring case), also against the row columns in `taken`."""
    taken, named = list(taken), []
    for measure in measures:
        cells = []
        for label in labels:
            cells.append(unique_name(tidy_name(label if len(measures) == 1 else f"{label} - {measure}", "column"), taken))
            taken.append(cells[-1])
        named.append((cells, "Total" if len(measures) == 1 else f"Total - {measure}"))
    if total_col:  # after every across-value has its name, so "Total" as a value keeps its own
        for i, (cells, total) in enumerate(named):
            named[i] = (cells, unique_name(total, taken))
            taken.append(named[i][1])
    return named

