"""Table nodes (SPEC 3.4).

For every kind: check its settings (`clean_params`), build its base SQL (`base_sql`), name it
(`default_name`) and say what it is (`describe`). At the bottom, the operations that add, change,
delete and duplicate tables in a case's recipe; the API and the other modules all go through them.

Base SQL selects the visible columns plus the hidden __rid and __ord of SPEC 1.3.

Public API:

    add_node(case, kind, inputs=None, params=None, name=None) -> nid    refused when it cannot be built
                                                 an input is a table id, or {"table": id, "at": step id} for
                                                 that table as it leaves one of its steps (START: before the
                                                 first): the node then carries "at", a list as long as its
                                                 inputs with that step id or None, and is rebuilt when a step
                                                 up to there changes - never for a later one
    update_node(case, nid, changes) -> None      any of name, params, inputs, pos, note (pos and note
                                                 alone are saved without an undo step)
    delete_node(case, nid, cascade=False) -> [nid, ...] removed; without cascade a table that others are
                                                 built from is a UserError(status=409, code="has_dependents",
                                                 dependents=[nid, ...])
    duplicate_node(case, nid) -> nid             a copy named <name>_copy, with its steps
    get_node(recipe, nid) -> node (NotFound);  dependents(recipe, nid) -> [nid, ...]
    describe(node, recipe, files) -> str         one plain sentence
    clean_params(case, recipe, kind, inputs, params) -> (inputs, params);  default_name(...);
    unique_table_name(recipe, base, exclude=None);  relink_queries(recipe)
    base_sql(node, NodeCtx) -> SELECT;  join_condition(pairs, match, left="l", right="r") -> ON clause;
    join_match(params) -> "exact" | "loose";  common_type(columns) -> DuckDB type;  Input, NodeCtx;
    pivot_layout(node, NodeCtx) -> PivotLayout   a pivot's SELECT with what each of its columns holds
    stack_outputs(mapping, inputs, renames) -> mapping;  KINDS, JOIN_HOW, PIVOT_MAX, PIVOT_COLUMNS_MAX,
    PIVOT_SHOW, NUMBERS

A pivot shows its "value" and any "more" numbers ({"name", ...AggPart}) for every value of its
"columns" dimension; "show" turns totals and counts into a % of the row, the column or everything
(0 to 100), and "total_row" / "total_col" add totals worked out from the rows themselves. With a
total row the first row column is text, so that it can say Total. The kinds describe, relate,
count_values, transpose and explode are written in `app/ops_tables.py`.

Summarize and Pivot options of SPEC 15.5 (`app/ops_reshape.py`): a group table may carry "each" (+ "each_of",
"each_cols": one number per column that fits), "subtotals" (a total row after each level of its groups) and
"gaps" (the groups that have no rows); a pivot "only" (the values that get a column, in that order); an
explode "how" ("json": the cell is a JSON list) and "position" (a column that numbers the items). Params
saved before these existed read as before.

A number of a group table is an AggPart (SPEC 2.3) or {"kind": "share", "where": Filter}: the % of the
group's rows that meet the condition, a rate from 0 to 1 (measures.measure_sql), saved with
"format": "percent". A stack may carry "mapping": {output column: {input table id: column}}, which
sends those columns to the output column named, whatever they are called; the others line up by
name or by position as before.

A join compares its keys as text through `joins.key_sql`, the rule the join preview counts with, so
a join and its preview cannot disagree; a blank key never matches anything.
The join with all its options (right, has a match, every combination, one match per row, pairs
that compare sizes, closest earlier, a name prefix) and the kinds lookup, sequence, blank and
branch are written in `app/ops_combine.py`; a stack takes "columns" ("all" | "shared" | "first")
and "label" (False: no source_table column).

A `sql` node reads the tables its query names through WITH names that stand for exactly those
tables (found by name, ignoring case, and stored as its inputs); it never reads the views in main.
A table named with a schema in front (main.orders) is refused.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any, Callable

import duckdb

from app import dims, measures, ops_combine, ops_reshape, ops_tables, pyrun, terms
from app.case import NAME_MAX, Case, check_table_name, validate_graph
from app.config import limit_said, limits
from app.errors import NotFound, UserError
from app.joins import HOWS, key_sql
from app.sqlutil import (
    ORD,
    RID,
    check_new_name,
    check_select,
    clean_names,
    find_column,
    listing,
    lit,
    missing_column,
    norm,
    prefixed_tables,
    qi,
    say,
    table_names,
    tidy_name,
    unique_name,
)

START = "start"  # in place of a step id: a table before its first step
KINDS = (
    "source", "join", "append", "group", "pivot", "unpivot", "describe", "relate", "count_values", "transpose", "explode", "sql",
    "lookup", "sequence", "blank", "branch", "python",
)  # fmt: skip
JOIN_HOW = HOWS  # left, inner, full, left_only, right, left_match, cross (app/joins.py)
STACK_COLUMNS = ("all", "shared", "first")  # the columns a stack keeps: every one, those every table has, those of the first table
NAME_SENSITIVE = ("join", "append", "sql")  # kinds whose result depends on what their inputs are called
PIVOT_MAX = limits.PIVOT_VALUES  # most values a pivot turns into columns (AUGER_PIVOT_VALUES)
PIVOT_COLUMNS_MAX = limits.PIVOT_COLUMNS  # most columns those values make with several numbers each (AUGER_PIVOT_COLUMNS)
PIVOT_SHOW = ("value", "row", "col", "all")  # the number itself, or a % of its row, its column or everything
NUMBERS = {  # what a summary can work out, in the words of the menu; "share" only in a group table
    "sum": "a total",
    "avg": "an average",
    "median": "a median",
    "min": "the lowest value",
    "max": "the highest value",
    "count": "a count",
    "count_distinct": "a count of different values",
    "p90": "the value 9 in 10 rows stay under",
    "share": "a % of rows where a condition holds",
}


@dataclass
class Input:
    """A table a node reads: the node's name, its materialized table and that table's visible columns."""

    id: str
    name: str
    table: str
    columns: list[dict]

    def col(self, name: str) -> dict:
        column = find_column(self.columns, name)
        if column is None:
            raise missing_column(name, self.name)
        return column


@dataclass
class NodeCtx:
    """What a node may look at while its base SQL is written."""

    case: Case
    cur: duckdb.DuckDBPyConnection
    inputs: list[Input]


# ---------------------------------------------------------------- settings


def _split(inputs: Any) -> tuple[Any, list]:
    """Inputs as a request names them - a table id, or {"table": id, "at": step id} - as (the ids,
    the step each is read at or None)."""
    if not isinstance(inputs, list):
        return inputs, []
    cut = [item for item in inputs if isinstance(item, dict)]
    if not all(set(item) <= {"table", "at"} and (item.get("at") is None or isinstance(item["at"], str)) for item in cut):
        raise UserError("An input names a table id and a step.")
    ids = [item.get("table") if isinstance(item, dict) else item for item in inputs]
    return ids, [item.get("at") or None if isinstance(item, dict) else None for item in inputs]


def _spots(recipe: dict, kind: str, inputs: list[str], spots: list) -> list | None:
    """The steps the inputs of a table are read at, checked; None when every input is read whole."""
    if not any(spots):
        return None
    if kind == "sql" or len(spots) != len(inputs):
        raise UserError("SQL reads whole tables.", "Name the tables in the SQL itself.")
    for source, sid in zip(inputs, spots):
        node = recipe["nodes"][source]
        if sid not in (None, START) and all(step["id"] != sid for step in node["steps"]):
            raise UserError(f"That step is no longer in {node['name']}.")
    return spots


def _inputs(recipe: dict, inputs: Any, low: int, high: int | None, message: str) -> list[str]:
    if not isinstance(inputs, list) or not all(isinstance(i, str) and i in recipe["nodes"] for i in inputs):
        raise UserError("Pick tables that exist in this EDA.")
    if len(inputs) < low or (high is not None and len(inputs) > high):
        raise UserError(message)
    return list(inputs)


def _row(value: Any, what: str, optional: bool = False) -> int | None:
    if value is None and optional:
        return None
    if type(value) is not int or value < 1:
        raise UserError(f"The {what} must be a row number, 1 or higher.")
    return value


def _dim(dim: Any) -> dict:
    dims.dim_name(dim)  # raises when the shape is wrong
    dim = {"col": dim} if isinstance(dim, str) else dim
    return {key: dim[key] for key in ("col", "grain", "bins") if dim.get(key) is not None}


def _part(part: Any, share: bool = False) -> dict:
    """A number of a summary, checked: an AggPart, or with `share` (a group table) also the % of
    rows where a condition holds."""
    kind = part.get("kind", "agg") if isinstance(part, dict) else None
    if kind == "share" and share:
        if not isinstance(part.get("where"), dict) or not part["where"]:
            raise UserError("Pick the condition: the % of rows where what?")
        return {"kind": "share", "where": part["where"], "format": "percent"}
    if kind != "agg" or part.get("agg") not in measures.AGGS:
        words = [text for key, text in NUMBERS.items() if share or key != "share"]
        raise UserError(f"Pick what to calculate: {', '.join(words[:-1])} or {words[-1]}.")
    return measures.clean_part(part)  # agg, col, where, and what the agg needs besides (p, weight, by, with, sep)


def _header_cells(case: Case, file_id: str, sheet: int, header_row: int | None, encoding: str | None = None) -> list[str]:
    """The cells of the header row of a raw sheet (empty names when there is no header)."""
    from app import ingest  # imported here so that ingest can import this module to add tables

    raw = ingest.ensure_raw(case, file_id, sheet, encoding)
    names, rows = case.query(f"SELECT * EXCLUDE ({RID}) FROM {raw} WHERE {RID} = ?", [header_row or 0])
    return ["" if value is None else value for value in rows[0]] if rows else [""] * len(names)


def _clean_source(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    if inputs:
        raise UserError("A table read from a file is not built from other tables.")
    entry = case.files.get(p.get("file_id")) if isinstance(p.get("file_id"), str) else None
    if entry is None:
        raise UserError("That file is not part of this EDA.", "Add the file again.")
    sheet, sheets = p.get("sheet", 0), entry.get("sheets") or []
    if type(sheet) is not int or sheet < 0 or (sheets and sheet not in [s.get("index") for s in sheets]):
        raise UserError(f'"{entry.get("name")}" has no sheet number {sheet}.')
    header_row = _row(p["header_row"], "header row", optional=True) if "header_row" in p else 1
    first_row = _row(p.get("first_row") or (header_row or 0) + 1, "first row")
    last_row = _row(p.get("last_row"), "last row", optional=True)
    if last_row is not None and last_row < first_row:
        raise UserError("The last row comes before the first row.")
    encoding = _source_encoding(entry, p.get("encoding"))  # agent readers: a text file's encoding picked by the user (G01)
    columns = p["columns"] if p.get("columns") is not None else _header_cells(case, entry["id"], sheet, header_row, encoding)
    if not isinstance(columns, list) or not all(c is None or isinstance(c, str) for c in columns):
        raise UserError("The column names must be a list of names.")
    columns = clean_names(columns)
    if all(c is None for c in columns):
        raise UserError("Keep at least one column.")
    params = {"file_id": entry["id"], "sheet": sheet, "header_row": header_row, "first_row": first_row}
    return [], {**params, "last_row": last_row, "columns": columns, **({"encoding": encoding} if encoding else {})}


def _source_encoding(entry: dict, encoding: Any) -> str | None:
    """The encoding a source table reads its text file in, when the user picked one in the import settings (a label of
    app/code_pages.py options()); None = the one the reader found."""
    if encoding is None:
        return None
    from app import code_pages, ingest  # imported here: ingest imports this module

    if not isinstance(encoding, str) or code_pages.codec(encoding) is None:
        raise UserError(f"{encoding} is not an encoding this app reads.", f"Pick one of: {listing(code_pages.options())}.")
    if not ingest._is_text(entry):
        raise UserError(f'"{entry.get("name")}" is not a text file, so it has no encoding to pick.')
    return encoding


def join_match(params: dict) -> str:
    """How a join compares its keys: "exact" or "loose". A recipe saved before `match` existed
    carries ignore_case instead, which reads as "loose"."""
    match = params.get("match")
    if match is None:
        return "loose" if params.get("ignore_case") else "exact"
    return match


def _clean_join(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    inputs = _inputs(recipe, inputs, 2, 2, "A join needs exactly two tables: a left one and a right one.")
    return inputs, ops_combine.clean_join(p, join_match(p))


def _clean_lookup(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    inputs = _inputs(recipe, inputs, 2, 2, "Pick two tables: the one to change and the one that holds the new values.")
    return inputs, ops_combine.clean_lookup(p)


def _no_inputs(inputs: list, what: str) -> list[str]:
    if inputs:
        raise UserError(f"{what} is not built from other tables.")
    return []


def _mapping(recipe: dict, inputs: list[str], mapping: Any) -> dict:
    """The "mapping" of a stack, checked: {output column: {input table id: column of that table}}."""
    if not isinstance(mapping, dict) or not all(isinstance(sources, dict) for sources in mapping.values()):
        raise UserError("The columns lined up by hand cannot be read.")
    cleaned: dict[str, dict[str, str]] = {}
    used: set[tuple[str, str]] = set()
    for output, sources in mapping.items():
        name = check_new_name(output)
        if norm(name) in map(norm, cleaned):
            raise UserError(f'The stacked table would have two columns called "{name}".', "Give one of them another name.")
        for nid, column in sources.items():
            if nid not in inputs:
                raise UserError(
                    f'Column "{name}" maps a table that is not in the Union.',
                    None,
                )
            table = recipe["nodes"][nid]["name"]
            if not isinstance(column, str) or not column:
                raise UserError(f'Pick the column of {table} that goes into "{name}".')
            if (nid, norm(column)) in used:
                raise UserError(f'Column "{column}" of {table} maps to two columns.', "Map it to one.")
            used.add((nid, norm(column)))
        if sources:
            cleaned[name] = dict(sources)
    return cleaned


def _clean_append(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    inputs = _inputs(recipe, inputs, 2, None, "Pick at least two tables to stack.")
    by = p.get("by", "name")
    if by not in ("name", "position"):
        raise UserError('Columns are matched by "name" or by "position".')
    mapping = _mapping(recipe, inputs, p["mapping"]) if p.get("mapping") else None
    columns, label = p.get("columns", "all"), p.get("label", True)
    if columns not in STACK_COLUMNS:
        raise UserError(f'"{columns}" is not a choice for the columns to keep. Use one of: {", ".join(STACK_COLUMNS)}.')
    if type(label) is not bool:
        raise UserError("The column that names the table each row came from is switched on or off.")
    return inputs, {"by": by, "mapping": mapping or None, "columns": columns, "label": label}


def _clean_group(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    inputs = _inputs(recipe, inputs, 1, 1, "Pick the one table to summarize.")
    by, aggs = p.get("by") or [], p.get("aggs") or []
    each = ops_reshape.clean_each(p)  # one calculation for every column that fits, next to the numbers listed
    if not isinstance(by, list) or not isinstance(aggs, list) or not (aggs or each["each"]):
        raise UserError("Add at least one thing to calculate, such as a total or a count.")
    subtotals, gaps = p.get("subtotals", False), p.get("gaps", False)
    if type(subtotals) is not bool or type(gaps) is not bool:
        raise UserError("Subtotals and empty groups are switched on or off.")
    by = [_dim(dim) for dim in by]
    naming = measures.naming_of(p)  # 1 only on a table saved before SPEC 31: its new columns keep the old words
    names: list[str] = []
    for label in (dims.dim_name(dim) for dim in by):
        if norm(label) in map(norm, names):
            raise UserError(f'"{label}" is in the list of groups twice.')
        names.append(label)
    parts = []
    for agg in aggs:
        part = _part(agg, share=True)
        given = agg.get("name")
        name = check_new_name(given) if given else unique_name(measures.measure_name(part, naming), names)
        if norm(name) in map(norm, names):
            raise UserError(f'Two columns of the summary would be called "{name}".', "Give one of them another name.")
        names.append(name)
        parts.append({"name": name, **part})
    kept = {"naming": 1} if naming == 1 else {}
    return inputs, {"by": by, "aggs": parts, **each, "subtotals": subtotals, "gaps": gaps, **kept}


def _clean_pivot(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    inputs = _inputs(recipe, inputs, 1, 1, "Pick the one table to pivot.")
    rows, extra = p.get("rows") or [], p.get("more") or []
    if not isinstance(rows, list) or p.get("columns") is None:
        raise UserError("Pick the column whose values become the new columns.")
    if not isinstance(extra, list):
        raise UserError("The extra numbers of the pivot cannot be read.")
    value = _part(p.get("value"))
    naming = measures.naming_of(p)  # 1 only on a table saved before SPEC 31
    names, more = [measures.part_name(value, naming)], []
    for agg in extra:
        part = _part(agg)
        name = check_new_name(agg["name"]) if agg.get("name") else unique_name(measures.part_name(part, naming), names)
        if norm(name) in map(norm, names):
            raise UserError(f'Two numbers of the pivot would be called "{name}".', "Give one of them another name.")
        names.append(name)
        more.append({"name": name, **part})
    show, totals = p.get("show", "value"), [p.get("total_row", False), p.get("total_col", False)]
    if show not in PIVOT_SHOW:
        raise UserError(f'"{show}" is not a way to show a pivot. Use one of: {", ".join(PIVOT_SHOW)}.')
    if show != "value" and any(part["agg"] not in ("sum", "count") for part in (value, *more)):
        raise UserError("Only sums and counts can be shown as a %.")
    if not all(type(total) is bool for total in totals):
        raise UserError("A total row and a total column are switched on or off.")
    only = p.get("only")  # the values that get a column, in this order; nothing = every value the table holds
    if only is not None and not (isinstance(only, list) and all(v is None or isinstance(v, (str, int, float)) for v in only)):
        raise UserError("The values to show must be a list of values.")
    if only and len(only) > PIVOT_MAX:
        raise UserError(f"A pivot can show {limit_said('PIVOT_VALUES', PIVOT_MAX)} as columns; that list has {len(only)}.")
    params = {"rows": [_dim(dim) for dim in rows], "columns": _dim(p["columns"]), "value": value, "more": more}
    kept = {"naming": 1} if naming == 1 else {}
    return inputs, {**params, "only": list(only) if only else None, "show": show, "total_row": totals[0], "total_col": totals[1], **kept}


def _clean_unpivot(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    inputs = _inputs(recipe, inputs, 1, 1, "Pick the one table to reshape.")
    columns = p.get("columns")
    if not isinstance(columns, list) or not columns or not all(isinstance(name, str) for name in columns):
        raise UserError("Pick the columns to stack into rows.")
    names_to = check_new_name(p.get("names_to") or "name")
    values_to = check_new_name(p.get("values_to") or "value")
    if norm(names_to) == norm(values_to):
        raise UserError("The two new columns need different names.")
    return inputs, {"columns": list(dict.fromkeys(columns)), "names_to": names_to, "values_to": values_to}


def _some_columns(p: dict) -> list[str] | None:
    """The "columns" a table is limited to; None (all of them) when none is named."""
    columns = p.get("columns")
    if columns is not None and not (isinstance(columns, list) and all(isinstance(name, str) for name in columns)):
        raise UserError("The columns must be a list of names.")
    return list(dict.fromkeys(columns)) or None if columns else None


def _clean_describe(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    return _inputs(recipe, inputs, 1, 1, "Pick the one table to describe."), {"columns": _some_columns(p)}


def _clean_relate(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    return _inputs(recipe, inputs, 1, 1, "Pick the one table to look for relationships in."), {"columns": _some_columns(p)}


def _clean_count(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    inputs = _inputs(recipe, inputs, 1, 1, "Pick the one table to count in.")
    columns = _some_columns(p)
    if columns is None:
        raise UserError("Pick the column whose values are counted.")
    return inputs, {"columns": columns}


def _clean_transpose(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    inputs = _inputs(recipe, inputs, 1, 1, "Pick the one table to transpose.")
    names = p.get("names")
    if names is not None and not isinstance(names, str):
        raise UserError("Pick one column to take the new column names from.")
    return inputs, {"names": names or None}


def _clean_explode(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    inputs = _inputs(recipe, inputs, 1, 1, "Pick the one table to reshape.")
    column, by = p.get("col"), p.get("by", ",")
    if not isinstance(column, str) or not column:
        raise UserError("Pick the column that holds the lists.")
    if not isinstance(by, str) or by == "":
        raise UserError("Type what separates the items, for example a comma.")
    how, position = p.get("how", "text"), p.get("position", False)
    if how not in ops_tables.EXPLODE_HOW:
        raise UserError(f'"{how}" is not a kind of list. Use one of: {", ".join(ops_tables.EXPLODE_HOW)}.')
    if type(position) is not bool:
        raise UserError("Numbering the items is switched on or off.")
    return inputs, {"col": column, "by": by, "how": how, "position": position}


def _query_inputs(recipe: dict, query: str) -> list[str]:
    """The tables of this case that a query names (ignoring case), in recipe order."""
    named = {norm(name) for name in table_names(query)}
    return [nid for nid, node in recipe["nodes"].items() if norm(node["name"]) in named]


def _clean_sql(case: Case, recipe: dict, inputs: list, p: dict) -> tuple[list[str], dict]:
    query = check_select(p.get("sql"))
    return _query_inputs(recipe, query), {"sql": query}


_CLEAN: dict[str, Callable[[Case, dict, list, dict], tuple[list[str], dict]]] = {
    "source": _clean_source,
    "join": _clean_join,
    "append": _clean_append,
    "group": _clean_group,
    "pivot": _clean_pivot,
    "unpivot": _clean_unpivot,
    "describe": _clean_describe,
    "relate": _clean_relate,
    "count_values": _clean_count,
    "transpose": _clean_transpose,
    "explode": _clean_explode,
    "sql": _clean_sql,
    "lookup": _clean_lookup,
    "sequence": lambda case, recipe, inputs, p: (_no_inputs(inputs, "Generate series"), ops_combine.clean_sequence(p)),
    "blank": lambda case, recipe, inputs, p: (_no_inputs(inputs, "An empty table"), ops_combine.clean_blank(p)),
    "branch": lambda case, recipe, inputs, p: (_inputs(recipe, inputs, 1, 1, "Pick the one table to go on from."), {}),
    "python": lambda case, recipe, inputs, p: pyrun.clean_kind(recipe, inputs, p),  # code over any number of tables (app/pyrun.py)
}


def clean_params(case: Case, recipe: dict, kind: Any, inputs: Any, params: Any) -> tuple[list[str], dict]:
    """Checked and tidied (inputs, params) for a node of this kind; UserError says what is wrong.

    Only the shape is checked here. Whether the columns exist is known when the node is built.
    For a sql node the inputs are read from the query, whatever was passed.
    """
    if kind not in KINDS:
        raise UserError(f'"{kind}" is not a kind of table. Use one of: {", ".join(KINDS)}.')
    if not isinstance(params, dict):
        raise UserError("The settings of the table cannot be read.")
    return _CLEAN[kind](case, recipe, inputs, params)


# ---------------------------------------------------------------- names and words


def unique_table_name(recipe: dict, base: str, exclude: str | None = None) -> str:
    """`base` as a table name nothing else in the recipe uses (ignoring case): base, base_2, ..."""
    taken = [node["name"] for nid, node in recipe["nodes"].items() if nid != exclude]
    base = tidy_name(base, "table")[:NAME_MAX].strip()
    if norm(base) not in map(norm, taken):
        return base
    return unique_name(base[: NAME_MAX - 4].strip(), taken)


def default_name(recipe: dict, files: dict, kind: str, inputs: list[str], params: dict) -> str:
    """The name a new table gets when the user gives none (SPEC 3.4), already unique."""
    names = [recipe["nodes"][nid]["name"] for nid in inputs]
    if kind == "sql":
        taken = {norm(node["name"]) for node in recipe["nodes"].values()}
        return next(f"sql_{n}" for n in range(1, len(taken) + 2) if f"sql_{n}" not in taken)
    if kind in ("sequence", "blank"):
        return unique_table_name(recipe, "table" if kind == "blank" else params["what"])
    if kind == "python":
        return unique_table_name(recipe, f"{names[0]}_python" if names else "python")
    if kind == "source":
        entry = files.get(params["file_id"], {})
        base = PurePosixPath(entry.get("name") or "table").stem
        sheets = entry.get("sheets") or []
        if len(sheets) > 1:
            base += "_" + next((str(s.get("name")) for s in sheets if s.get("index") == params["sheet"]), "sheet")
    elif kind == "join":
        base = f"{names[0]}_{names[1]}"
    elif kind == "append":
        base = f"{names[0]}_all"
    elif kind == "group":
        base = f"{names[0]}_by_{dims.dim_name(params['by'][0])}" if params["by"] else f"{names[0]}_total"
    elif kind == "explode":
        base = f"{names[0]}_by_{params['col']}"
    else:
        base = f"{names[0]}_{_NAME_ENDS[kind]}"
    return unique_table_name(recipe, base)


_NAME_ENDS = {
    "pivot": "pivot", "unpivot": "long", "describe": "described", "relate": "relationships", "count_values": "counts",
    "transpose": "transposed", "lookup": "replaced", "branch": "branch",
}  # fmt: skip


def _say_source(p: dict, names: list[str], files: dict) -> str:
    entry = files.get(p["file_id"], {})
    sheets = entry.get("sheets") or []
    sheet = next((s.get("name") for s in sheets if s.get("index") == p["sheet"]), None) if len(sheets) > 1 else None
    text = f'File {entry.get("name", "(removed from this EDA)")}'
    text += f', sheet "{sheet}"' if sheet else ""
    header, first, last = p["header_row"], p["first_row"], p["last_row"]
    rows = f"data rows {first} to {last}" if last else f"data from row {first}"
    if header is None:
        return f"{text} (no header row, {rows})"
    if header != 1 or first != header + 1 or last:
        return f"{text} (header row {header}, {rows})"
    return text


def _say_join(p: dict, names: list[str], files: dict) -> str:
    return ops_combine.say_join(p, names)


def _say_append(p: dict, names: list[str], files: dict) -> str:
    kept = {"shared": ", intersection of columns", "first": f", columns of {names[0]}"}
    return (
        f"Union {listing(names, 6)}"
        + (", by position" if p["by"] == "position" else "")
        + (f", column mapping {listing(p['mapping'], 3)}" if p.get("mapping") else "")
        + kept.get(p.get("columns"), "")
    )


def _say_group(p: dict, names: list[str], files: dict) -> str:
    listed = [terms.agg_said(agg) for agg in p["aggs"]]
    if p.get("each"):
        listed.append(f"{listing([ops_reshape.EACH_WORDS[agg] for agg in p['each']], 6)} of {ops_reshape.EACH_OF_WORDS[p.get('each_of', 'numbers')]}")
    what = listing(listed, 6)
    by = ", ".join(dims.dim_title(dim) for dim in p["by"])
    more = (", subtotals" if p.get("subtotals") and by else "") + (", empty groups" if p.get("gaps") and by else "")
    return f"Group by {by}: {what}{more}" if by else f"Aggregate {names[0]}: {what}"


_SHOWN_AS = {"row": ", % of row", "col": ", % of column", "all": ", % of total"}


def _say_pivot(p: dict, names: list[str], files: dict) -> str:
    rows = ", ".join(dims.dim_title(dim) for dim in p["rows"])
    shown = listing([terms.agg_said(p["value"]), *(terms.agg_said(part) for part in p.get("more") or [])])
    totals = ", totals" if p.get("total_row") or p.get("total_col") else ""
    only = f" ({listing([say(item) for item in p['only']])})" if p.get("only") else ""
    return (
        f"Pivot {shown}: {f'rows {rows}, ' if rows else ''}columns {dims.dim_title(p['columns'])}{only}"
        f"{_SHOWN_AS.get(p.get('show'), '')}{totals}"
    )


def _of(p: dict) -> str:
    return f" ({listing(p['columns'])})" if p.get("columns") else ""


_SAY: dict[str, Callable[[dict, list[str], dict], str]] = {
    "source": _say_source,
    "join": _say_join,
    "append": _say_append,
    "group": _say_group,
    "pivot": _say_pivot,
    "unpivot": lambda p, names, files: (
        f"Unpivot {listing(p['columns'], 6)} to {p['names_to']}, {p['values_to']}"
    ),
    "describe": lambda p, names, files: f"Describe {names[0]}{_of(p)}",
    "relate": lambda p, names, files: f"Correlation matrix of {names[0]}{_of(p)}",
    "count_values": lambda p, names, files: f"Value counts of {listing(p['columns'])}",
    "transpose": lambda p, names, files: (
        f"Transpose {names[0]}" + (f", header column {p['names']}" if p.get("names") else "")
    ),
    "explode": lambda p, names, files: (
        f"Explode {p['col']} "
        + ("as JSON array" if p.get("how") == "json" else f'by "{p["by"]}"')
        + (", with position" if p.get("position") else "")
    ),
    "sql": lambda p, names, files: f"SQL over {listing(names, 6)}" if names else "SQL",
    "lookup": lambda p, names, files: ops_combine.say_lookup(p, names),
    "sequence": lambda p, names, files: ops_combine.say_sequence(p),
    "blank": lambda p, names, files: f"Empty table: {listing(p['columns'], 6)}",
    "branch": lambda p, names, files: f"Branch of {names[0]}",
    "python": lambda p, names, files: (f"Python: {pyrun.title(p['code'])}" if pyrun.title(p["code"]) else "Python code") + (f" over {listing(names, 6)}" if names else ""),
}


def describe(node: dict, recipe: dict, files: dict) -> str:
    """One plain sentence saying where the table comes from (shown in the UI and the deck appendix)."""
    names = [recipe["nodes"][nid]["name"] if nid in recipe["nodes"] else "a deleted table" for nid in node["inputs"]]
    try:
        said = _SAY[node["kind"]](node["params"], names, files)
    except (KeyError, TypeError, ValueError, UserError):
        return f"A {node.get('kind')} table"
    return said + _branch_at(node, recipe) if node["kind"] == "branch" else said


def _branch_at(node: dict, recipe: dict) -> str:
    """Where a branch reads its table (agent page, SPEC 47): " at start", " at step 3", nothing for the whole table."""
    spot = (node.get("at") or [None])[0]
    source = recipe["nodes"].get(node["inputs"][0]) if node.get("inputs") else None
    if spot is None or source is None:
        return ""
    if spot == START:
        return " at start"
    index = next((i for i, step in enumerate(source.get("steps") or []) if step["id"] == spot), None)
    return "" if index is None else f" at step {index + 1}"


def subject(node: dict) -> str:
    """How a database error about the node's own settings starts."""
    return "The SQL" if node["kind"] == "sql" else f'The table "{node["name"]}"'


# ---------------------------------------------------------------- base SQL


def _source_sql(node: dict, ctx: NodeCtx) -> str:
    from app import ingest  # imported here so that ingest can import this module to add tables

    p = node["params"]
    raw = ingest.ensure_raw(ctx.case, p["file_id"], p["sheet"], p.get("encoding"))
    width = len(ctx.cur.execute(f"DESCRIBE {raw}").fetchall()) - 1
    items = []
    for position, name in enumerate(p["columns"], start=1):
        if name is not None:  # a column the file no longer has stays in the table, blank
            cell = f"t.c{position}" if position <= width else "CAST(NULL AS VARCHAR)"
            items.append(f"{cell} AS {qi(name)}")
    rows = [f"t.{RID} >= {int(p['first_row'])}"]
    if p["last_row"] is not None:
        rows.append(f"t.{RID} <= {int(p['last_row'])}")
    if p["header_row"] is not None:
        rows.append(f"t.{RID} <> {int(p['header_row'])}")
    return (
        f"SELECT {', '.join(items)}, CAST(t.{RID} AS VARCHAR) AS {RID}, t.{RID} AS {ORD} "
        f"FROM {raw} t WHERE {' AND '.join(rows)}"
    )


def join_condition(pairs: list[tuple[dict, dict]], match: str, left: str = "l", right: str = "r") -> str:
    """The ON clause for (left column, right column) pairs.

    Both sides go through `joins.key_sql`, so keys are compared as text whatever their types (the
    whole number 123 matches the text "123", never "00123") and a blank key matches nothing, not
    even another blank. "loose" also ignores capitals, spaces and punctuation.
    """
    tests = []
    for a, b in pairs:
        mine, theirs = f"{left}.{qi(a['name'])}", f"{right}.{qi(b['name'])}"
        tests.append(f"{key_sql(mine, match)} = {key_sql(theirs, match)}")
    return " AND ".join(tests)


def _join_sql(node: dict, ctx: NodeCtx) -> str:
    left, right = ctx.inputs
    return ops_combine.join_sql(left, right, node["params"], join_match(node["params"]), ctx.cur)


def common_type(columns: list[dict]) -> str:
    """The type several columns can share when stacked: their own type when they agree, a wider
    number or a date-time when they are close, otherwise text."""
    types, kinds = {c["type"] for c in columns}, {c["family"] for c in columns}
    if len(types) == 1:
        return types.pop()
    if kinds == {"int"}:
        return "HUGEINT" if types & {"HUGEINT", "UBIGINT", "UHUGEINT"} else "BIGINT"
    if kinds <= {"int", "decimal"}:
        return "DOUBLE"
    return "TIMESTAMP" if kinds <= {"date", "datetime"} else "VARCHAR"


def stack_outputs(mapping: dict, inputs: list[Input], renames: list[dict[str, str]]) -> dict:
    """The "mapping" of a stack with its output columns moved after columns of the inputs were
    renamed (`renames[i]` is {old name: new name} for input i). An output column that is called
    after a column of an input - the first input that has one of that name gives the stacked
    column its name - follows that column to its new name; any other name is the stack's own."""
    moved = {}
    for output, sources in mapping.items():
        named = next((i for i, source in enumerate(inputs) if find_column(source.columns, output)), None)
        known = {norm(old): new for old, new in renames[named].items()} if named is not None else {}
        moved[known.get(norm(output), output)] = sources
    return moved


def _append_sql(node: dict, ctx: NodeCtx) -> str:
    by_position = node["params"]["by"] == "position"
    sent: list[dict[str, str]] = [{} for _ in ctx.inputs]  # per input: its columns that are lined up by hand -> output column
    for output, sources in (node["params"].get("mapping") or {}).items():
        for index, source in enumerate(ctx.inputs):
            if source.id in sources:
                sent[index][source.col(sources[source.id])["name"]] = output
    slots: list[tuple[str, list[dict | None]]] = []  # output column -> the column each input gives it
    for index, source in enumerate(ctx.inputs):
        for position, column in enumerate(source.columns):
            target = sent[index].get(column["name"])
            if by_position and target is None:
                slot = position if position < len(slots) else None
            else:
                wanted = norm(target or column["name"])
                slot = next((i for i, (name, _) in enumerate(slots) if norm(name) == wanted), None)
            if slot is None:
                slots.append((target or unique_name(column["name"], [name for name, _ in slots]), [None] * len(ctx.inputs)))
                slot = len(slots) - 1
            there = slots[slot][1][index]
            if there is not None:
                raise UserError(
                    f'{source.name} maps "{there["name"]}" and "{column["name"]}" to one column, '
                    f'"{slots[slot][0]}".',
                    None,
                )
            slots[slot][1][index] = column
    keep = node["params"].get("columns") or "all"
    if keep != "all":  # only the columns every table has, or only those of the first table
        slots = [slot for slot in slots if (slot[1][0] is not None if keep == "first" else None not in slot[1])]
        if not slots:
            raise UserError("No column in common.", "Keep all columns, or map them by hand.")
    label = unique_name("source_table", [name for name, _ in slots])
    named = f"{{}} AS {qi(label)}, " if node["params"].get("label", True) else ""
    selects = []
    for index, source in enumerate(ctx.inputs):
        items = []
        for name, members in slots:
            target = common_type([member for member in members if member is not None])
            value = "NULL" if members[index] is None else qi(members[index]["name"])
            items.append(f"CAST({value} AS {target}) AS {qi(name)}")
        selects.append(
            f"SELECT {', '.join(items)}, {named.format(lit(source.name))}'{index}:' || {RID} AS {RID}, "
            f"{index} AS __i, {ORD} AS __o FROM {source.table}"
        )
    return (
        f"SELECT * EXCLUDE (__i, __o), row_number() OVER (ORDER BY __i, __o) AS {ORD} "
        f"FROM ({' UNION ALL '.join(selects)})"
    )


def _summary_sql(source: Input, dim_list: list[dict], values: list[tuple[str, str]]) -> str:
    """One row per combination of the dimensions; columns are the dimensions, then the
    (name, aggregate SQL) values. The row identity is a hash of the dimension values."""
    inner, outer, keys, order, names = [], [], [], [], []
    for i, dim in enumerate(dim_list):
        value, _ = dims.dim_sql(dim, source.columns, source.name)
        rank = dims.dim_order_sql(dim, source.columns, source.name)
        names.append(unique_name(dims.dim_name(dim), names))
        inner += [f"{value} AS __k{i}", f"{rank} AS __o{i}"]
        outer.append(f"__k{i} AS {qi(names[-1])}")
        keys.append(f"coalesce('v' || CAST(__k{i} AS VARCHAR), 'n')")
        order.append(f"__o{i} NULLS LAST")
    for i, (name, aggregate) in enumerate(values):
        inner.append(f"{aggregate} AS __a{i}")
        outer.append(f"__a{i} AS {qi(name)}")
    rid = f"md5(concat_ws(chr(31), {', '.join(keys)}))" if keys else "md5('')"
    rank = f"row_number() OVER (ORDER BY {', '.join(order)})" if order else "CAST(1 AS BIGINT)"
    grouping = f" GROUP BY {', '.join(str(n) for n in range(1, 2 * len(dim_list) + 1))}" if dim_list else ""
    return (
        f"SELECT {', '.join(outer)}, {rid} AS {RID}, {rank} AS {ORD} "
        f"FROM (SELECT {', '.join(inner)} FROM {source.table}{grouping})"
    )


def _group_sql(node: dict, ctx: NodeCtx) -> str:
    source, p = ctx.inputs[0], node["params"]
    values = []
    taken = [dims.dim_name(dim) for dim in p["by"]] + [agg["name"] for agg in p["aggs"]]
    for agg in [*p["aggs"], *ops_reshape.each_parts(source, p, taken)]:  # then one number per column that `each` covers
        if agg.get("kind") == "share":
            values.append((agg["name"], measures.measure_sql(agg, source.columns, source.name).value, False))
        else:
            zero = agg["agg"] in measures.EMPTY_IS_ZERO  # what a group with no rows shows: 0, or blank
            values.append((agg["name"], measures.part_sql(agg, source.columns, source.name), zero))
    if not values:
        raise UserError(f"{source.name} has no column to calculate that for.", "Pick the columns, or add a number.")
    subtotals, gaps = bool(p.get("subtotals")), bool(p.get("gaps"))
    if p["by"] and (subtotals or gaps):
        return ops_reshape.summary_sql(source, p["by"], values, subtotals, gaps, ctx.cur)
    return _summary_sql(source, p["by"], [(name, aggregate) for name, aggregate, _ in values])


@dataclass
class PivotLayout:
    """A pivot laid out: its SELECT, the names of its row columns, and what each column after
    them holds: {"name", "value": the number's name, "across": the value it is for} or, for a
    total column, {"name", "value", "total": True}."""

    sql: str
    rows: list[str]
    cells: list[dict]


def pivot_layout(node: dict, ctx: NodeCtx) -> PivotLayout:
    source, p = ctx.inputs[0], node["params"]
    value, family = dims.dim_sql(p["columns"], source.columns, source.name)
    rank = dims.dim_order_sql(p["columns"], source.columns, source.name)
    if p.get("only"):  # exactly these values, in this order, whether the table holds them or not
        found = [(item,) for item in ops_reshape.only_values(p["columns"], family, p["only"])]
    else:
        found = ctx.cur.execute(
            f"SELECT v FROM (SELECT {value} AS v, min({rank}) AS o FROM {source.table} GROUP BY 1) "
            f"ORDER BY o NULLS LAST, v LIMIT {PIVOT_MAX + 1}"
        ).fetchall()
    if len(found) > PIVOT_MAX:
        raise UserError(
            f'"{p["columns"]["col"]}" has more than {limit_said("PIVOT_VALUES", PIVOT_MAX, "different values")}, too many columns.',
            "Filter first, or pick another column.",
        )
    if not found and not p["rows"]:
        raise UserError(f"{source.name} has no rows, so there is nothing to pivot.")
    parts = [(measures.part_name(p["value"], measures.naming_of(p)), p["value"]), *((part["name"], part) for part in p.get("more") or [])]
    if len(found) * len(parts) > PIVOT_COLUMNS_MAX:
        raise UserError(
            f"That would be {len(found) * len(parts)} columns; a pivot can have {limit_said('PIVOT_COLUMNS', PIVOT_COLUMNS_MAX)}.",
            "Fewer values, or filter first.",
        )
    show, total_row, total_col = p.get("show", "value"), bool(p.get("total_row")), bool(p.get("total_col"))
    taken: list[str] = []
    for dim in p["rows"]:
        taken.append(unique_name(dims.dim_name(dim), taken))
    labels = [dims.dim_label(p["columns"], item) for (item,) in found]
    named = ops_tables.pivot_names(taken, labels, [name for name, _ in parts], total_col)
    plain = show == "value" and not total_row  # one plain aggregate per group does it
    across = value if plain else "__c"
    values, wide, held = [], [], []
    for (cells, total_name), (number, part) in zip(named, parts):
        only = [f"({across} IS NOT DISTINCT FROM {lit(item)})" for (item,) in found]
        one = [(name, measures.part_sql(part, source.columns, source.name, where)) for name, where in zip(cells, only)]
        shown = f"({' OR '.join(only)})" if p.get("only") else None  # totals are of the columns that are shown
        total = measures.part_sql(part, source.columns, source.name, shown)
        values += one + ([(total_name, total)] if total_col else [])
        wide.append((one, total_name, total))
        held += [{"name": name, "value": number, "across": item} for name, (item,) in zip(cells, found)]
        held += [{"name": total_name, "value": number, "total": True}] if total_col else []
    if plain:
        return PivotLayout(_summary_sql(source, p["rows"], values), taken, held)
    return PivotLayout(ops_tables.pivot_sql(source, p["rows"], value, wide, show, total_row, total_col), taken, held)


def _unpivot_sql(node: dict, ctx: NodeCtx) -> str:
    source, p = ctx.inputs[0], node["params"]
    stacked = [source.col(name) for name in p["columns"]]
    chosen = {norm(column["name"]) for column in stacked}
    kept = [column["name"] for column in source.columns if norm(column["name"]) not in chosen]
    for new in (p["names_to"], p["values_to"]):
        if norm(new) in map(norm, kept):
            raise UserError(f'{source.name} already has a column called "{new}".', "Pick another name for the new one.")
    target = common_type(stacked)
    labels = ", ".join(lit(column["name"]) for column in stacked)
    values = ", ".join(f"CAST({qi(column['name'])} AS {target})" for column in stacked)
    positions = ", ".join(str(i) for i in range(len(stacked)))
    keep = "".join(f"{qi(name)}, " for name in kept)
    return (
        f"SELECT {keep}__n AS {qi(p['names_to'])}, __v AS {qi(p['values_to'])}, __r || ':' || __n AS {RID}, "
        f"row_number() OVER (ORDER BY __o, __i) AS {ORD} "
        f"FROM (SELECT {keep}unnest([{labels}]) AS __n, unnest([{values}]) AS __v, unnest([{positions}]) AS __i, "
        f"{RID} AS __r, {ORD} AS __o FROM {source.table})"
    )


def _sql_sql(node: dict, ctx: NodeCtx) -> str:
    """The query, reading its tables through WITH names that stand for exactly the inputs it was
    hashed with. It never reads the views in main: those follow the saved recipe, and a query is
    also planned for recipes that are not saved yet. Stored tables are in display order already."""
    query = check_select(node["params"].get("sql"))
    prefixed = prefixed_tables(query)
    if prefixed:
        raise UserError(
            f"The SQL names a table as {prefixed[0]}.",
            "Use the table's name, quoted if it has spaces or dots.",
        )
    known = {norm(source.name) for source in ctx.inputs}
    for name in sorted(table_names(query)):
        if norm(name) not in known:
            raise UserError(f'The SQL does not work: there is no table called "{name}".')
    if re.search(rf"(?i)\b{ORD}\b", query):  # agent sqlmode (code-contract 3): a query that names __ord gets its tables with __rid / __ord and keeps the identities it hands on
        return _sql_with_identity(query, ctx)
    tables = [
        f"{qi(source.name)} AS (SELECT {', '.join(qi(c['name']) for c in source.columns)} FROM {source.table})"
        for source in ctx.inputs
    ]
    reads = f"WITH {', '.join(tables)} " if tables else ""
    described = ctx.cur.execute(f"DESCRIBE {reads}SELECT * FROM (\n{query}\n) AS q").fetchall()
    aliases = ", ".join(qi(name) for name in clean_names([row[0] for row in described]))
    return (
        f"{reads}SELECT * EXCLUDE (__n), CAST(__n AS VARCHAR) AS {RID}, __n AS {ORD} "
        f"FROM (SELECT *, row_number() OVER () AS __n FROM (\n{query}\n) AS q({aliases}))"
    )


def _sql_with_identity(query: str, ctx: NodeCtx) -> str:
    """A query that names __ord (the SQL of a table written by Auger, app/codegen_sql.py, ends in ORDER BY __ord): its
    tables hold their columns plus __rid and __ord; a row keeps the identity the query hands on in
    __rid when that is filled and different on every row, else the rows are numbered (app/sqlstep.py)."""
    from app import sqlstep

    tables = [
        f"{qi(source.name)} AS (SELECT {''.join(qi(c['name']) + ', ' for c in source.columns)}{RID}, {ORD} FROM {source.table})"
        for source in ctx.inputs
    ]
    reads = f"WITH {', '.join(tables)} " if tables else ""
    names = [row[0] for row in ctx.cur.execute(f"DESCRIBE {reads}SELECT * FROM (\n{query}\n) AS q").fetchall()]
    hidden = {name: names.index(name) for name in (RID, ORD) if name in names}
    cleaned = iter(clean_names([name for place, name in enumerate(names) if place not in hidden.values()]))
    aliases = ", ".join(qi(name if place in hidden.values() else next(cleaned)) for place, name in enumerate(names))
    return sqlstep.keep_identity(f"SELECT * FROM (\n{query}\n) AS q({aliases})", reads)


_BASE: dict[str, Callable[[dict, NodeCtx], str]] = {
    "source": _source_sql,
    "join": _join_sql,
    "append": _append_sql,
    "group": _group_sql,
    "pivot": lambda node, ctx: pivot_layout(node, ctx).sql,
    "unpivot": _unpivot_sql,
    "describe": lambda node, ctx: ops_tables.describe_sql(ctx.inputs[0], node["params"]["columns"]),
    "relate": lambda node, ctx: ops_tables.relate_sql(ctx.inputs[0], node["params"]["columns"]),
    "count_values": lambda node, ctx: ops_tables.count_sql(ctx.inputs[0], node["params"]["columns"]),
    "transpose": lambda node, ctx: ops_tables.transpose_sql(ctx.inputs[0], node["params"]["names"], ctx.cur, common_type),
    "explode": lambda node, ctx: ops_tables.explode_sql(
        ctx.inputs[0], node["params"]["col"], node["params"]["by"], node["params"].get("how", "text"), bool(node["params"].get("position"))
    ),
    "sql": _sql_sql,
    "lookup": lambda node, ctx: ops_combine.lookup_sql(ctx.inputs[0], ctx.inputs[1], node["params"], ctx.cur, common_type),
    "sequence": lambda node, ctx: ops_combine.sequence_sql(node["params"]),
    "blank": lambda node, ctx: ops_combine.blank_table_sql(node["params"]),
    "branch": lambda node, ctx: ops_combine.branch_sql(ctx.inputs[0]),
    "python": pyrun.kind_sql,
}


def base_sql(node: dict, ctx: NodeCtx) -> str:
    """The SELECT that produces the node's table before its steps. UserError when its settings
    do not fit its inputs (a missing column); DuckDB errors are left for the engine to translate."""
    return _BASE[node["kind"]](node, ctx)


# ---------------------------------------------------------------- operations on the recipe


def get_node(recipe: dict, nid: Any) -> dict:
    node = recipe["nodes"].get(nid) if isinstance(nid, str) else None
    if node is None:
        raise NotFound("That table no longer exists.")
    return node


def dependents(recipe: dict, nid: str) -> list[str]:
    """Every table built from this one, directly or through other tables, in recipe order."""
    found = {nid}
    grew = True
    while grew:
        grew = False
        for other, node in recipe["nodes"].items():
            if other not in found and found.intersection(node["inputs"]):
                found.add(other)
                grew = True
    return [other for other in recipe["nodes"] if other in found and other != nid]


def relink_queries(recipe: dict) -> None:
    """Point every SQL table at the tables its query names now. Called whenever tables are added,
    renamed or removed, so the engine rebuilds a query when what it reads changes."""
    for node in recipe["nodes"].values():
        if node["kind"] == "sql":
            try:
                node["inputs"] = _query_inputs(recipe, node["params"]["sql"])
            except UserError:
                pass  # an unreadable query keeps its inputs; the table itself shows the error


def add_node(
    case: Case, kind: str, inputs: list[str] | None = None, params: dict | None = None, name: str | None = None
) -> str:
    """Add a table to the case and return its id.

    The name is made unique (name, name_2, ...). A table that cannot be built as asked - a key
    column that does not exist, a query that does not run - is refused and nothing is saved.
    """
    from app import engine  # the engine imports this module

    with case.lock:
        inputs, spots = _split(inputs or [])
        inputs, params = clean_params(case, case.recipe, kind, inputs, {} if params is None else params)
        spots = _spots(case.recipe, kind, inputs, spots)
        base = check_table_name(name) if name else default_name(case.recipe, case.files, kind, inputs, params)
        name = unique_table_name(case.recipe, base)

        def mutate(recipe: dict) -> str:
            nid = case.next_id(recipe, "node")
            node = {"id": nid, "name": name, "kind": kind, "inputs": inputs, "params": params}
            recipe["nodes"][nid] = {**node, "steps": [], "pos": None, "note": "", **({"at": spots} if spots else {})}
            relink_queries(recipe)
            validate_graph(recipe)  # before the engine walks the graph
            engine.check_node(case, recipe, nid)
            return nid

        return case.commit(f"Added table {name}", mutate)


def _check_pos(pos: Any) -> dict | None:
    if pos is None:
        return None
    numbers = isinstance(pos, dict) and all(type(pos.get(axis)) in (int, float) for axis in ("x", "y"))
    if not numbers:
        raise UserError("A position needs an x and a y.")
    return {"x": pos["x"], "y": pos["y"]}


def update_node(case: Case, nid: str, changes: dict) -> None:
    """Apply any of name, params, inputs, pos, note to a table.

    `params` and `inputs` replace the old ones whole (inputs as for `add_node`; new params alone
    keep the step an input is read at). A change of only pos and note is saved
    without an undo step; undo and redo keep the latest layout and notes. When the columns of a
    table read from a file get other names, everything that uses them follows (SPEC 13).
    """
    from app import engine  # the engine imports this module

    if not isinstance(changes, dict) or set(changes) - {"name", "params", "inputs", "pos", "note"}:
        raise UserError("A table can change its name, params, inputs, pos and note.")
    with case.lock:
        node = get_node(case.recipe, nid)
        old_name = node["name"]
        new_name = check_table_name(changes["name"]) if "name" in changes else old_name
        rebuilt = "params" in changes or "inputs" in changes
        if rebuilt:
            given, spots = _split(changes["inputs"]) if "inputs" in changes else (node["inputs"], node.get("at") or [])
            asked = changes.get("params", node["params"])
            if isinstance(asked, dict) and "naming" in node["params"] and "naming" not in asked:  # a table saved before SPEC 31 keeps its names when edited
                asked = {**asked, "naming": node["params"]["naming"]}
            inputs, params = clean_params(case, case.recipe, node["kind"], given, asked)
            spots = _spots(case.recipe, node["kind"], inputs, spots)
        pos = _check_pos(changes.get("pos"))
        note = changes.get("note", "")
        if not isinstance(note, str) or len(note) > 5000:
            raise UserError("A note is text of at most 5,000 characters.")

        def mutate(recipe: dict) -> None:
            target = recipe["nodes"][nid]
            target["name"] = new_name
            if rebuilt:
                target["inputs"], target["params"] = inputs, params
                target.pop("at", None)
                if spots:
                    target["at"] = spots
            if "pos" in changes:
                target["pos"] = pos
            if "note" in changes:
                target["note"] = note
            if rebuilt or new_name != old_name:
                relink_queries(recipe)
            if rebuilt:
                validate_graph(recipe)  # before the engine walks the graph
                engine.check_node(case, recipe, nid)
                if node["kind"] == "source" and params["columns"] != node["params"].get("columns"):
                    engine.follow_renames(case, recipe, nid)  # other names for its columns: what uses them follows

        if new_name != old_name:
            case.commit(f"Renamed table {old_name} to {new_name}", mutate)
        elif rebuilt:
            case.commit(f"Changed table {old_name}", mutate)
        else:
            case.commit("", mutate, undoable=False)


def delete_node(case: Case, nid: str, cascade: bool = False) -> list[str]:
    """Delete a table and, with `cascade`, every table built from it; returns the ids removed.
    Without `cascade` a table that others are built from is refused with a 409 naming them."""
    with case.lock:
        node = get_node(case.recipe, nid)
        downstream = dependents(case.recipe, nid)
        if downstream and not cascade:
            names = [case.recipe["nodes"][other]["name"] for other in downstream]
            raise UserError(
                f'"{node["name"]}" is used to build {listing(names)}.',
                "Delete those tables too, or change them first.",
                code="has_dependents",
                status=409,
                dependents=downstream,
            )

        def mutate(recipe: dict) -> None:
            for doomed in (nid, *downstream):
                del recipe["nodes"][doomed]
            relink_queries(recipe)

        count = len(downstream)
        more = f" and {count} table{'s' if count != 1 else ''} built from it" if count else ""
        case.commit(f"Deleted table {node['name']}{more}", mutate)
        return [nid, *downstream]


def duplicate_node(case: Case, nid: str) -> str:
    """Copy a table with its steps under a new name; returns the new id."""
    with case.lock:
        node = get_node(case.recipe, nid)
        name = unique_table_name(case.recipe, f"{node['name']}_copy")

        def mutate(recipe: dict) -> str:
            new_id = case.next_id(recipe, "node")
            clone = copy.deepcopy(recipe["nodes"][nid])
            for step in clone["steps"]:
                step["id"] = case.next_id(recipe, "step")
            pos = clone.get("pos")
            clone.update(id=new_id, name=name, pos={"x": pos["x"] + 40, "y": pos["y"] + 40} if pos else None)
            recipe["nodes"][new_id] = clone
            relink_queries(recipe)  # a query may have been waiting for a table of this name
            return new_id

        return case.commit(f"Duplicated table {node['name']} as {name}", mutate)
