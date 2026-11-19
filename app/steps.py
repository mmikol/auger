"""Clean-up steps (SPEC 3.5).

Every op compiles to `SELECT <visible columns>, __rid, __ord FROM <ctx.src>` and has one plain
sentence that describes it. At the bottom, the operations that add, change, remove and reorder
steps in a case's recipe; the API and the other modules all go through them.

Public API:

    add_step(case, nid, op, params, at=None, auto=False) -> sid    refused when it does not work where it
                                                 stands; edit_cells / delete_rows added at the end join the
                                                 step before them when it is of the same kind (which
                                                 is then no longer "auto", unless the addition is too)
    update_step(case, nid, sid, params=None, enabled=None);  delete_step(case, nid, sid)
                                                 a table made from the rows at a deleted step (nodes: "at") moves
                                                 to the step before it
    VIEW, VIEW_TYPES, view_params(params)        the step "view": a board that shows the table where it stands
                                                 (chart, histogram, pivot, stats, table) and changes nothing. It is
                                                 not one of OPS, has no SQL and is never part of a table's hash, so
                                                 adding, changing, moving or removing one rebuilds nothing. Its
                                                 sentence is its title. A change of only its height is saved
                                                 without an undo step
    reorder_steps(case, nid, order)              order lists every step id once
    apply_edits(case, nid, edits) -> {"step_id", "applied"}    edits are {"rid", "col", "value"} with the
                                                 text typed into the cell (or None); read per column family
    remove_rows(case, nid, rids) -> sid
    compile_step(step, StepCtx) -> SELECT;  validate(op, params, ctx);  get_step(node, sid) -> step (NotFound)
    compare_step(step, StepCtx) -> (SELECT, {column: hidden column})   the same SELECT, carrying the old cells
                                                 of every column the step writes anew (for the step preview)
    blanked(step, StepCtx) -> {column: SQL}      for a set_types step: true for a filled cell it turns blank
    renames(params, StepCtx) -> {name: new name} what a rename step does to the columns it names

Renames follow through (SPEC 13): adding, changing, removing or switching a rename step moves every
reference to the renamed columns - in the later steps of the table and in every table built from
it - in the same commit (engine.follow_renames).
    describe(step, effect=None) -> str           one plain sentence; never depends on the data unless the
                                                 step's effect is passed in (the count in a dedupe sentence)
    sentences(node) -> {step id: sentence}       `describe` for every step of a table, as the state carries it
    StepCtx(src, columns, table="this table");  OPS, ROW_CHANGING, MERGED, CELL_CHANGING

The steps that work over neighbouring rows or whole groups (running totals, ranks, samples ...) are
in `app/ops_window.py`, the ones that make a value from the row itself (bands, date parts, rounding,
text parts ...) in `app/ops_values.py`, the date steps in `app/ops_dates.py`, arithmetic, random numbers and
if / else in `app/ops_math.py`; all register in `app/ops_base.py` and are part of OPS.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from app import dims, ops_dates, ops_math, ops_text, ops_units, ops_values, ops_window, pyrun, sqlstep, typeparse, values  # the ops modules (and pyrun: the step "python", sqlstep: the step "sql") register their steps on import
from app.case import Case
from app.errors import NotFound, UserError
from app.filters import compile_filter, describe_filter
from app.nodes import START, get_node
from app.ops_base import (
    _COMPILE,
    _DESCRIBE,
    StepCtx,
    _choice,
    _kept,
    _mapped,
    _no_clash,
    _op,
    _placed,
    _select,
    _strings,
    _with_new,
    _words,
    by_kind,
    columns_said,
    is_kinds,
    kinds_said,
    present,
    sort_keys,
    targets,
    whole,
)
from app.sqlutil import (
    FAMILY_SQL,
    ORD,
    RID,
    WS,
    blank_sql,
    check_expression,
    check_new_name,
    check_regex,
    find_column,
    listing,
    lit,
    missing_column,
    norm,
    parse_cell,
    qi,
    say,
    shorten,
)

ROW_CHANGING = ("filter", "delete_rows", "dedupe", "top_rows", "sample", "keep_frequent", "add_rows", "python", "sql")  # the only ops that can change the number of rows
MERGED = ("edit_cells", "delete_rows")  # added at the end of a node, these join the step before them
CELL_CHANGING = ("set_types", "edit_cells", "replace", "map_values", "text", "fill", "update", "round", "clip", "pad", "encode", "units")  # ops that rewrite cells


def _text_columns(ctx: StepCtx, names: Any, verb: str) -> list[dict]:
    """The named columns, or every text column when none are named; other kinds are refused."""
    if names is None:
        found = [c for c in ctx.columns if c["family"] == "text"]
        if not found:
            raise UserError(f"{ctx.table} has no text columns.")
        return found
    found = [ctx.col(name) for name in _strings(names, "column")]
    for column in found:
        if column["family"] != "text":
            raise UserError(
                f'"{column["name"]}" is not a text column.', "Cast it to Text first."
            )
    return found


def _cell_text(value: Any) -> str | None:
    """A JSON scalar as the text a user would type for it."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    return repr(value) if isinstance(value, float) else str(value)


def _typed(value: Any, column: dict) -> str:
    """A JSON value as a SQL literal of the column's type; text is read the way a typed cell is."""
    if value is None or (isinstance(value, str) and value == ""):
        return "NULL"
    if column["family"] == "text":
        return lit(_cell_text(value))
    return f"CAST({lit(parse_cell(_cell_text(value), column['family'], column['name']))} AS {column['type']})"


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _named(names: Any, one: str = "the column", limit: int = 4) -> str:
    """"the column a" or "3 columns (a, b, c)"."""
    names = list(names)
    if len(names) == 1 and names[0].startswith("all ") and names[0].endswith(" columns"):  # a kind of column, in words
        return names[0]
    return f"{one} {names[0]}" if len(names) == 1 else f"{len(names)} columns ({listing(names, limit)})"


# ---------------------------------------------------------------- types

_CAST_GROUPS = (("int", "decimal", "bool"), ("date", "datetime"))  # kinds DuckDB converts between by itself


def _retyped(ref: str, family: str, spec: Any) -> tuple[str, str | None]:
    """(SQL of a column as its new type, SQL that is true for a filled cell the change turns blank).

    Text is read by typeparse, the one place that knows how text becomes a value. A column that has
    a type already is converted by DuckDB when the two kinds are close (numbers and yes/no, dates and
    date-times: 12.0 is the whole number 12 however it prints); any other change reads the column's
    text. The second SQL is None when no cell can be lost (the column stays as it is or becomes text).
    """
    text = ref if family == "text" else f"CAST({ref} AS VARCHAR)"
    value = typeparse.parse_sql(text, spec)  # also checks the spec, whichever way this column goes
    to = spec if isinstance(spec, str) else spec["to"]
    if to == "text":
        return value, None
    if family == to:
        return ref, None
    if any(family in group and to in group for group in _CAST_GROUPS):
        value = f"TRY_CAST({ref} AS {FAMILY_SQL[to]})"
        return value, f"({ref} IS NOT NULL AND {value} IS NULL)"
    return value, f"(NOT {typeparse.fits_sql(text, spec)} AND NOT {typeparse.blank_sql(text, spec)})"


def _type_changes(p: dict, ctx: StepCtx) -> dict[str, tuple[str, str | None]]:
    """What a set_types step does to each column it names that is there: {name: `_retyped` pair}."""
    specs = p.get("columns")
    if not isinstance(specs, dict):
        raise UserError("Pick the columns to change the type of.")
    changes = {}
    for name, spec in specs.items():
        column = find_column(ctx.columns, name)
        if column is None:  # a column that is gone has nothing to convert; the others still apply
            _retyped("NULL", "text", spec)
        else:
            changes[column["name"]] = _retyped(qi(column["name"]), column["family"], spec)
    return changes


@_op("set_types")
def _set_types(p: dict, ctx: StepCtx) -> str:
    return _mapped(ctx, {name: value for name, (value, _) in _type_changes(p, ctx).items()})


_TYPE_SAID = {"text": "text", "int": "integer", "decimal": "decimal", "bool": "boolean", "date": "date", "datetime": "datetime"}


@_words("set_types")
def _say_set_types(p: dict) -> str:
    kinds = [(name, spec if isinstance(spec, str) else spec["to"]) for name, spec in p["columns"].items()]
    kinds = [(name, _TYPE_SAID.get(to, to)) for name, to in kinds]
    if len(kinds) <= 3:
        return "Cast type: " + ", ".join(f"{name} to {label}" for name, label in kinds)
    labels = [label for _, label in kinds]
    tally = ", ".join(f"{labels.count(label)} {label}" for label in dict.fromkeys(labels))
    return f"Cast type: {len(kinds)} columns ({tally})"


def blanked(step: dict, ctx: StepCtx) -> dict[str, str]:
    """For a set_types step: {column: SQL that is true for a filled cell the step turns blank},
    over the relation the step reads. These are values the user loses, so the engine counts them
    (the "lost" of a step's effect). A blank word of the column's spec is not a loss. Columns that
    cannot lose anything are left out; any other step gives {}. A units step (app/ops_units.py) gives
    {its number column: true for a row whose filled cell it leaves blank}."""
    if step.get("op") == ops_units.OP:
        return ops_units.lost(step["params"], ctx)
    if step.get("op") != "set_types":
        return {}
    return {name: lost for name, (_, lost) in _type_changes(step["params"], ctx).items() if lost}


# ---------------------------------------------------------------- columns


def renames(params: dict, ctx: StepCtx) -> dict[str, str]:
    """What a rename step does to the columns it names: {the name as it is: the new name}."""
    mapping = params.get("map")
    if not isinstance(mapping, dict) or not mapping:
        raise UserError("Pick a column to rename.")
    return {ctx.col(old)["name"]: check_new_name(name) for old, name in mapping.items()}


@_op("rename")
def _rename(p: dict, ctx: StepCtx) -> str:
    new = renames(p, ctx)
    items = [(qi(c["name"]), new.get(c["name"], c["name"])) for c in ctx.columns]
    _no_clash([name for _, name in items])
    return _select(ctx, items)


@_words("rename")
def _say_rename(p: dict) -> str:
    pairs = [f"{old} to {new}" for old, new in p["map"].items()]
    return f"Rename {pairs[0]}" if len(pairs) == 1 else f"Rename {len(pairs)} columns ({listing(pairs)})"


@_op("drop_columns")
def _drop_columns(p: dict, ctx: StepCtx) -> str:
    gone = {ctx.col(name)["name"] for name in _strings(p.get("cols"), "column")}
    left = [(qi(c["name"]), c["name"]) for c in ctx.columns if c["name"] not in gone]
    if not left:
        raise UserError("A table needs at least one column.")
    return _select(ctx, left)


@_words("drop_columns")
def _say_drop_columns(p: dict) -> str:
    return f"Drop {_named(p['cols'], 'column')}"


@_op("keep_columns")
def _keep_columns(p: dict, ctx: StepCtx) -> str:
    kept = {ctx.col(name)["name"] for name in _strings(p.get("cols"), "column")}
    return _select(ctx, [(qi(c["name"]), c["name"]) for c in ctx.columns if c["name"] in kept])


@_words("keep_columns")
def _say_keep_columns(p: dict) -> str:
    return f"Select {_named(p['cols'], 'column')}"


@_op("reorder_columns")
def _reorder_columns(p: dict, ctx: StepCtx) -> str:
    first = [ctx.col(name)["name"] for name in _strings(p.get("order"), "column")]
    rest = [c["name"] for c in ctx.columns if c["name"] not in first]
    return _select(ctx, [(qi(name), name) for name in [*first, *rest]])


@_words("reorder_columns")
def _say_reorder_columns(p: dict) -> str:
    return f"Reorder columns: {listing(p['order'])} first"


_SPLITS = ("text", "pattern", "width")
WIDTH_MAX = 1000


def _bracketed(pattern: str) -> int:
    """How many bracketed parts of a pattern keep what they match: "(" outside a [class], not
    escaped, and not "(?:" or "(?flags)" - "(?P<name>" does keep."""
    count, i, in_class = 0, 0, False
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\":
            i += 2
            continue
        if in_class:
            in_class = ch != "]"
        elif ch == "[":
            in_class = True
            i += 2 if pattern[i + 1 : i + 2] == "]" else 3 if pattern[i + 1 : i + 3] == "^]" else 1
            continue
        elif ch == "(" and (pattern[i + 1 : i + 2] != "?" or pattern[i + 1 : i + 4] in ("?P<", "?<")):
            count += pattern[i + 1 : i + 4] not in ("?<=", "?<!")
        i += 1
    return count


@_op("split")
def _split(p: dict, ctx: StepCtx) -> str:
    """Cut at a text, at whatever matches a pattern, or every N characters. The last new column
    takes whatever is left of the cell."""
    column = ctx.col(p.get("col"))
    mode = _choice(p, "mode", _SPLITS, "text")
    ref = qi(column["name"]) if column["family"] == "text" else f"CAST({qi(column['name'])} AS VARCHAR)"
    if mode == "text":
        by = p.get("by")
        if not isinstance(by, str) or by == "":
            raise UserError("Type the text to split at, for example a comma or a space.")
        parts = f"str_split({ref}, {lit(by)})"
        rest = lambda position: f"array_to_string({parts}[{position}:], {lit(by)})"  # noqa: E731
    elif mode == "pattern":
        pattern = check_regex(p.get("pattern"))
        parts = f"regexp_split_to_array({ref}, {lit(pattern)})"
        # what follows the first (position - 1) places the pattern matches, as it is written in the cell
        last = _bracketed(pattern) + 1  # the rest is the bracketed part after the pattern's own
        rest = lambda position: f"regexp_extract({ref}, {lit(f'(?s)^(?:.*?(?:{pattern})){{{position - 1}}}(.*)$')}, {last})"  # noqa: E731
    else:
        width = whole(p, "width", "the number of characters")
        if width > WIDTH_MAX:
            raise UserError(f"The number of characters can be at most {WIDTH_MAX}.")
        parts = f"regexp_extract_all({ref}, '(?s).{{1,{width}}}')"
        rest = lambda position: f"array_to_string({parts}[{position}:], '')"  # noqa: E731
    if isinstance(p.get("into"), list) and all(isinstance(name, str) for name in p["into"]):
        _no_clash(p["into"])  # the same name twice would quietly make one column
    into = [check_new_name(name) for name in _strings(p.get("into"), "name for the new columns")]
    new = []
    for position, name in enumerate(into, start=1):  # the last column takes whatever is left
        piece = f"{parts}[{position}]" if position < len(into) else rest(position)
        new.append((f"nullif({piece}, '')", name))
    return _with_new(ctx, new, after=column["name"])


@_words("split")
def _say_split(p: dict) -> str:
    mode = p.get("mode", "text")
    if mode == "pattern":
        by = f'by regex "{p["pattern"]}"'
    elif mode == "width":
        by = f"at fixed width {p['width']}"
    else:
        by = f'by "{p["by"]}"'
    return f"Split {p['col']} {by} into {listing(p['into'])}"


@_op("merge_columns")
def _merge_columns(p: dict, ctx: StepCtx) -> str:
    columns = [ctx.col(name) for name in _strings(p.get("cols"), "column")]
    sep, name = p.get("sep", " "), check_new_name(p.get("name"))
    if not isinstance(sep, str):
        raise UserError("The separator must be text.")
    pieces = []
    for column in columns:
        ref = qi(column["name"])
        text = ref if column["family"] == "text" else f"CAST({ref} AS VARCHAR)"
        pieces.append(f"CASE WHEN {blank_sql(ref, column['family'])} THEN NULL ELSE {text} END")
    merged = f"nullif(concat_ws({lit(sep)}, {', '.join(pieces)}), '')"
    return _with_new(ctx, [(merged, name)], after=columns[-1]["name"])


@_words("merge_columns")
def _say_merge_columns(p: dict) -> str:
    return f'Concatenate {listing(p["cols"])} as {p["name"]}, separator "{p.get("sep", " ")}"'


_BLANK_EXPR = re.compile(r"[\s(]*null[\s)]*", re.IGNORECASE)  # an expression that only says "no value"
_VALUE = re.compile(r"""'(?:[^']|'')*'|"(?:[^"]|"")*"|(?<![.\w])value\b(?!\s*\()""", re.IGNORECASE)  # the word value, outside quotes


def _blanks(expr: Any) -> bool:
    """True for a typed expression that is nothing but NULL: it blanks the cell. The sentences
    say "blank" for it, since the database's word for it means nothing to the reader."""
    return isinstance(expr, str) and _BLANK_EXPR.fullmatch(expr) is not None


def _for_column(expr: str, name: str) -> str:
    """A formula written once for several columns: the word value stands for the column."""
    return _VALUE.sub(lambda found: qi(name) if found[0].lower() == "value" else found[0], expr)


def _formula_value(typed: Any, name: str, ctx: StepCtx) -> str:
    expr = check_expression(typed)
    if _blanks(typed):  # a blank has no type of its own: the column keeps the one it has, a new one is text
        there = find_column(ctx.columns, name)
        expr = f"CAST(NULL AS {there['type'] if there else 'VARCHAR'})"
    return expr


@_op("formula")
def _formula(p: dict, ctx: StepCtx) -> str:
    """One new column; with `more`, several in one step (each worked out from the row as it was
    before the step). `to: "each"`: the one formula, in which the word value stands for the
    column, for each of `cols` (every column when none is picked) - in place, or with a `suffix`
    as new columns named <column><suffix>."""
    if _choice(p, "to", ("one", "each"), "one") == "each":
        typed, suffix = p.get("expr"), p.get("suffix")
        check_expression(typed)
        if suffix is not None and not isinstance(suffix, str):
            raise UserError("The name ending must be text.")
        columns = ctx.columns if p.get("cols") is None else [ctx.col(name) for name in _strings(p["cols"], "column")]
        new = []
        for column in columns:
            name = check_new_name(column["name"] + suffix) if suffix else column["name"]
            new.append((_formula_value(_for_column(typed, column["name"]), name, ctx), name, column["name"]))
        return _placed(ctx, new)
    name = check_new_name(p.get("name"))
    after = ctx.col(p["after"])["name"] if p.get("after") else None
    new = [(_formula_value(p.get("expr"), name, ctx), name)]
    more = p.get("more") or []
    if not isinstance(more, list) or not all(isinstance(item, dict) for item in more):
        raise UserError("The extra columns cannot be read.")
    for item in more:
        extra = check_new_name(item.get("name"))
        new.append((_formula_value(item.get("expr"), extra, ctx), extra))
    return _with_new(ctx, new, after)


@_words("formula")
def _say_formula(p: dict) -> str:
    if p.get("to") == "each":
        return f"Computed columns: {shorten(p['expr'], 40)} for {listing(p['cols']) if p.get('cols') else 'all columns'}"
    if p.get("more"):
        pairs = [(p["name"], p["expr"]), *((item["name"], item["expr"]) for item in p["more"])]
        return "Computed columns: " + listing([f"{name} = {shorten(expr, 30)}" for name, expr in pairs], 3)
    return f"Computed column: {p['name']} = {'null' if _blanks(p['expr']) else shorten(p['expr'])}"


# ---------------------------------------------------------------- rows


def _edits(p: dict) -> list[dict]:
    edits = p.get("edits")
    readable = isinstance(edits, list) and all(
        isinstance(edit, dict)
        and isinstance(edit.get("col"), str)
        and edit.get("rid") is not None
        and isinstance(edit.get("value"), (str, int, float, bool, type(None)))
        for edit in edits
    )
    if not readable:
        raise UserError("The cell edits cannot be read.")
    return edits


def _rids(p: dict) -> list[str]:
    rids = p.get("rids")
    if not isinstance(rids, list) or not all(isinstance(rid, (str, int)) for rid in rids):
        raise UserError("Pick the rows to delete.")
    return [str(rid) for rid in dict.fromkeys(rids)]


@_op("edit_cells")
def _edit_cells(p: dict, ctx: StepCtx) -> str:
    """Edits join the table by row identity, one small lookup per edited column. An edit whose row
    is gone, or whose value no longer fits the column's type, simply does not apply."""
    by_column: dict[str, dict[str, Any]] = {}
    for edit in _edits(p):
        by_column.setdefault(ctx.col(edit["col"])["name"], {})[str(edit["rid"])] = edit["value"]
    joins, exprs = [], {}
    for number, (name, values) in enumerate(by_column.items()):
        column, ref, e = ctx.col(name), f"s.{qi(name)}", f"e{number}"
        rows = ", ".join(f"({lit(rid)}, {lit(_cell_text(value))})" for rid, value in values.items())
        joins.append(f"LEFT JOIN (VALUES {rows}) {e}(rid, v) ON s.{RID} = {e}.rid")
        if column["family"] == "text":
            fits, typed = "", f"CAST({e}.v AS VARCHAR)"
        else:
            typed = f"TRY_CAST({e}.v AS {column['type']})"
            fits = f"WHEN {typed} IS NULL THEN {ref} "
        exprs[name] = f"CASE WHEN {e}.rid IS NULL THEN {ref} WHEN {e}.v IS NULL THEN NULL {fits}ELSE {typed} END"
    columns = ", ".join(f"{exprs.get(c['name'], 's.' + qi(c['name']))} AS {qi(c['name'])}" for c in ctx.columns)
    kept = _kept(ctx, [(exprs.get(c["name"], qi(c["name"])), c["name"]) for c in ctx.columns], "s.")
    return f"SELECT {columns}, s.{RID}, s.{ORD}{kept} FROM {ctx.src} s {' '.join(joins)}".rstrip()


@_words("edit_cells")
def _say_edit_cells(p: dict) -> str:
    return f"Edit {_count(len({(str(edit['rid']), norm(edit['col'])) for edit in p['edits']}), 'cell')}"


@_op("delete_rows")
def _delete_rows(p: dict, ctx: StepCtx) -> str:
    rids = _rids(p)
    return _mapped(ctx, {}, f"{RID} NOT IN ({', '.join(lit(rid) for rid in rids)})" if rids else None)


@_words("delete_rows")
def _say_delete_rows(p: dict) -> str:
    return f"Delete {_count(len(set(map(str, p['rids']))), 'row')}"


@_op("filter")
def _filter(p: dict, ctx: StepCtx) -> str:
    condition = compile_filter(p.get("where"), ctx.columns, ctx.table)
    if condition is None:
        raise UserError("Add at least one condition to the filter.")
    keep = _choice(p, "mode", ("keep", "remove"), "keep") == "keep"
    return _mapped(ctx, {}, condition if keep else f"NOT ({condition})")


def _band(model: dict) -> str | None:
    """'weight ≥ 10 AND < 20' for the two conditions a selected bar of a histogram stands for - from
    a value up to, not including, the next one, on one column - and None for anything else."""
    parts = model.get("all")
    if not isinstance(parts, list) or len(parts) != 2 or not all(isinstance(part, dict) for part in parts):
        return None
    low, high = parts
    same = all(low.get(key) == high.get(key) for key in ("col", "grain", "bins"))
    if not same or not isinstance(low.get("col"), str) or (low.get("op"), high.get("op")) != (">=", "<"):
        return None
    try:
        return f"{dims.dim_title(low)} ≥ {say(low.get('value'))} AND < {say(high.get('value'))}"
    except UserError:
        return None


def _say_where(model: Any, nested: bool = False) -> str:
    """`describe_filter`, with a band said the short way wherever it stands in the condition."""
    if isinstance(model, dict):
        band = _band(model)
        if band:
            return f"({band})" if nested else band
        for key, word in (("all", " AND "), ("any", " OR ")):
            parts = [part for part in model[key] if part is not None] if isinstance(model.get(key), list) else []
            if parts:
                text = word.join(_say_where(part, True) for part in parts)
                return f"({text})" if nested and len(parts) > 1 else text
    return describe_filter(model, nested)


@_words("filter")
def _say_filter(p: dict) -> str:
    return f"Filter: {'Remove ' if p.get('mode') == 'remove' else ''}{_say_where(p['where'])}"


_KEEPS = ("first", "last", "repeats", "singles")


@_op("dedupe")
def _dedupe(p: dict, ctx: StepCtx) -> str:
    """One row of every set of rows that are the same in `keys` (in every column when none is
    picked): the first or the last, in the table's order or in `order`. Or the other way round:
    only the rows that repeat, or only the rows that do not."""
    keys = ctx.columns if p.get("keys") is None else [ctx.col(name) for name in _strings(p["keys"], "column")]
    keep = _choice(p, "keep", _KEEPS, "first")
    same = ", ".join(qi(column["name"]) for column in keys)
    if keep in ("repeats", "singles"):
        return f"{_mapped(ctx, {})} QUALIFY count(*) OVER (PARTITION BY {same}) {'> 1' if keep == 'repeats' else '= 1'}"
    if p.get("order"):
        walked = f"row_number() OVER (PARTITION BY {same} ORDER BY {', '.join(sort_keys(p['order'], ctx))}, {ORD})"
        last = f"count(*) OVER (PARTITION BY {same})"
        return f"{_mapped(ctx, {})} QUALIFY {walked} = {'1' if keep == 'first' else last}"
    direction = "ASC" if keep == "first" else "DESC"
    return f"{_mapped(ctx, {})} QUALIFY row_number() OVER (PARTITION BY {same} ORDER BY {ORD} {direction}) = 1"


@_words("dedupe")
def _say_dedupe(p: dict) -> str:
    on = f"on {listing(p['keys'])}" if p.get("keys") else "on all columns"
    keep = p.get("keep", "first")
    if keep in ("repeats", "singles"):
        return f"{'Duplicates' if keep == 'repeats' else 'Unique rows'} only, {on}"
    by = f", order by {listing([item['col'] for item in p['order']])}" if p.get("order") else ""
    return f"Deduplicate {on}, keep {keep}{by}"


@_op("sort")
def _sort(p: dict, ctx: StepCtx) -> str:
    keys = sort_keys(p.get("by"), ctx)
    columns = ", ".join(qi(c["name"]) for c in ctx.columns)
    return f"SELECT {columns}, {RID}, row_number() OVER (ORDER BY {', '.join(keys)}, {ORD}) AS {ORD} FROM {ctx.src}"


@_words("sort")
def _say_sort(p: dict) -> str:
    return "Sort by " + ", ".join(f"{b['col']}{' desc' if b.get('dir') == 'desc' else ''}" for b in p["by"])


# ---------------------------------------------------------------- values


@_op("replace")
def _replace(p: dict, ctx: StepCtx) -> str:
    find, to = p.get("find"), p.get("with")
    mode = _choice(p, "mode", ("exact", "contains", "regex", "chars"), "exact")
    exact_case = bool(p.get("case_sensitive"))
    if not isinstance(find, str) or find == "":
        raise UserError("Type the text to look for.")
    if to is not None and not isinstance(to, str):
        raise UserError("The replacement must be text.")
    if mode == "regex":
        check_regex(find)
    if mode == "chars" and len(to or "") not in (0, len(find)):
        raise UserError("Type one new character for each character to find, or none to take them out.")
    exprs = {}
    for column in _text_columns(ctx, p.get("cols"), "searched"):
        ref = qi(column["name"])
        if mode == "chars":  # each character of `find` becomes the one at the same place in `with`
            exprs[column["name"]] = f"translate({ref}, {lit(find)}, {lit(to or '')})"
        elif mode == "exact":
            same = f"{ref} = {lit(find)}" if exact_case else f"lower({ref}) = lower({lit(find)})"
            exprs[column["name"]] = f"CASE WHEN {same} THEN {lit(to)} ELSE {ref} END"
        elif mode == "contains" and exact_case:
            exprs[column["name"]] = f"replace({ref}, {lit(find)}, {lit(to or '')})"
        elif mode == "contains":  # no case-blind replace() exists: a pattern that matches the text literally
            literal = lit((to or "").replace("\\", "\\\\"))
            exprs[column["name"]] = f"regexp_replace({ref}, regexp_escape({lit(find)}), {literal}, 'gi')"
        else:
            exprs[column["name"]] = f"regexp_replace({ref}, {lit(find)}, {lit(to or '')}, '{'g' if exact_case else 'gi'}')"
    return _mapped(ctx, exprs)


@_words("replace")
def _say_replace(p: dict) -> str:
    where = listing(p["cols"]) if p.get("cols") else "all text columns"
    kind = {"exact": "", "contains": "substring ", "regex": "regex ", "chars": "characters "}[p.get("mode", "exact")]
    return f'Replace {kind}"{p["find"]}" with "{p.get("with") or ""}" in {where}'


@_op("map_values")
def _map_values(p: dict, ctx: StepCtx) -> str:
    column, mapping = ctx.col(p.get("col")), p.get("map")
    if not isinstance(mapping, dict) or not mapping:
        raise UserError("Add at least one value to change.")
    ref = qi(column["name"])
    whens = []
    for old, new in mapping.items():
        if not isinstance(old, str):
            raise UserError("The values to change cannot be read.")
        if not old.strip():
            test = blank_sql(ref, column["family"])
        elif column["family"] == "text":
            test = f"{ref} = {lit(old)}"
        elif column["family"] == "other":
            test = f"CAST({ref} AS VARCHAR) = {lit(old)}"
        else:  # the value, however it is written: 100, 100.0 and 1e2 all name the number 100
            test = f"{ref} = TRY_CAST({lit(old)} AS {column['type']})"
        whens.append(f"WHEN {test} THEN {_typed(new, column)}")
    return _mapped(ctx, {column["name"]: f"CASE {' '.join(whens)} ELSE {ref} END"})


@_words("map_values")
def _say_map_values(p: dict) -> str:
    """'Map values of city: "PARIS", "Pariss" -> "Paris"; blank -> "Unknown"'."""
    groups: dict[str, list[str]] = {}
    for old, new in p["map"].items():
        groups.setdefault(say(new), []).append(say(old))
    changes = [f"{', '.join(olds)} -> {new}" for new, olds in groups.items()]
    more = f" and {len(changes) - 3} more" if len(changes) > 3 else ""
    return f"Map values of {p['col']}: {'; '.join(changes[:3])}{more}"


def _in_pattern(chars: str) -> str:
    """Characters as they are written between the [ ] of a pattern."""
    return "".join(f"\\x{{{ord(c):04X}}}" for c in chars)


_JOINERS = "\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}"  # the glue of emoji and of some scripts: stray only at an end
_WIDTHLESS = "".join(c for c in typeparse.WHITE if unicodedata.category(c) == "Cf" and c not in _JOINERS)
_WIDE = "".join(c for c in typeparse.WHITE if unicodedata.category(c) != "Cf")
_SPACES = "\\s" + _in_pattern(_WIDE)  # between [ ]: every space that has a width (\s is space, tab, line and page break)
_NOT_PLAIN = "\\t\\n\\f\\r" + _in_pattern(_WIDE.replace(" ", ""))  # the same without the plain space
_UNTIDY = (  # a text `_clean` would change: white at an end, a widthless space, two spaces in a row, a space that is not plain
    f"^[{_in_pattern(typeparse.WHITE)}]|[{_in_pattern(typeparse.WHITE)}]$|[{_in_pattern(_WIDTHLESS)}]"
    f"|[{_SPACES}][{_SPACES}]|[{_NOT_PLAIN}]"
)


def _clean(c: str) -> str:
    """SQL for a text without its stray spaces: everything `infer` counts as one when it lists a
    column to tidy, so the tidy step added at import leaves nothing of what was flagged.

    White space of any kind is cut off both ends (typeparse.WHITE: also no-break, narrow, figure
    and zero-width spaces, and a joiner left dangling there); zero-width spaces inside the text
    are removed (they have no width, so nothing takes their place); and every run of spaces, tabs,
    line breaks and no-break spaces of any width becomes one plain space.

    Most cells have nothing to tidy, and one look tells (`_UNTIDY` matches exactly the texts that
    the three passes would change), so the passes only run where they are needed: a column of a
    million tidy texts takes a tenth of the time."""
    inside = f"translate(trim({c}, {lit(typeparse.WHITE)}), {lit(_WIDTHLESS)}, '')"
    tidied = f"regexp_replace({inside}, '[{_SPACES}]+', ' ', 'g')"
    return f"CASE WHEN regexp_matches({c}, {lit(_UNTIDY)}) THEN {tidied} ELSE {c} END"


_TEXT_FN: dict[str, Callable[[str], str]] = {
    "trim": lambda c: f"trim({c}, {WS})",
    "clean": _clean,
    "upper": lambda c: f"upper({c})",
    "lower": lambda c: f"lower({c})",
    "title": lambda c: (
        f"array_to_string(list_transform(str_split(lower({c}), ' '), "
        "lambda w: upper(left(w, 1)) || substr(w, 2)), ' ')"
    ),
    "sentence": lambda c: f"upper(left({c}, 1)) || lower(substr({c}, 2))",
    "accents": lambda c: f"strip_accents({c})",
    "blank": lambda c: f"CASE WHEN trim({c}, {lit(typeparse.WHITE)}) = '' THEN NULL ELSE {c} END",  # nothing but spaces: no value
}
_TEXT_WORDS = {
    "trim": "Trim {}",
    "clean": "Collapse whitespace in {}",
    "upper": "Upper case {}",
    "lower": "Lower case {}",
    "title": "Title case {}",
    "sentence": "Sentence case {}",
    "accents": "Strip accents in {}",
    "blank": "Empty to null in {}",
}


@_op("text")
def _text(p: dict, ctx: StepCtx) -> str:
    change = _TEXT_FN[_choice(p, "fn", tuple(_TEXT_FN), "trim")]
    columns = _text_columns(ctx, p.get("cols"), "changed this way")
    return _mapped(ctx, {column["name"]: change(qi(column["name"])) for column in columns})


@_words("text")
def _say_text(p: dict) -> str:
    return _TEXT_WORDS[p.get("fn", "trim")].format(listing(p["cols"]) if p.get("cols") else "all text columns")


_FILL_FROM = {"avg": ("avg({})", "average"), "median": ("median({})", "median")}


def _fill_value(p: dict, ctx: StepCtx, column: dict, mode: str, keys: list[dict], joins: list[str]) -> str:
    """SQL of one column with its blanks filled; a look-up it needs is added to `joins`."""
    ref, blank = qi(column["name"]), blank_sql(qi(column["name"]), column["family"])
    if mode == "value":  # a typed value goes into every blank cell, whatever the groups
        new = _typed(p.get("value"), column)
        if new == "NULL":
            raise UserError("Type the value to put in the blank cells.")
        return f"CASE WHEN {blank} THEN {new} ELSE {ref} END"
    group = f"PARTITION BY {', '.join(present(c) for c in keys)} " if keys else ""  # blank cells are one group
    filled = f"CASE WHEN {blank} THEN NULL ELSE {ref} END"
    if mode in ("down", "up"):  # the nearest cell above (or below) that is not blank, in display order
        pick, frame = ("last_value", "UNBOUNDED PRECEDING AND CURRENT ROW")
        if mode == "up":
            pick, frame = ("first_value", "CURRENT ROW AND UNBOUNDED FOLLOWING")
        new = f"{pick}({filled} IGNORE NULLS) OVER ({group}ORDER BY {ORD} ROWS BETWEEN {frame})"
        return f"CASE WHEN {blank} THEN {new} ELSE {ref} END"
    if mode in _FILL_FROM:
        if column["family"] not in ("int", "decimal"):
            raise UserError(
                f'"{column["name"]}" is not a number: no {_FILL_FROM[mode][1]}.', "Use Mode."
            )
        new = f"{_FILL_FROM[mode][0].format(ref)} OVER ({group.rstrip()})"
        return f"CASE WHEN {blank} THEN {new} ELSE {ref} END"
    # the most common value of the group; of several that are equally common, the smallest
    m = f"__m{len(joins)}"
    groups = "".join(f"{present(c)} AS __g{i}, " for i, c in enumerate(keys))
    counted = f"SELECT {groups}{ref} AS __v, count(*) AS __c FROM {ctx.src} WHERE NOT {blank} GROUP BY ALL"
    ranked = f"PARTITION BY {', '.join(f'__g{i}' for i in range(len(keys)))} " if keys else ""
    best = f"SELECT * FROM ({counted}) QUALIFY row_number() OVER ({ranked}ORDER BY __c DESC, __v) = 1"
    same = " AND ".join(f"{present(c).replace(qi(c['name']), '__s.' + qi(c['name']))} IS NOT DISTINCT FROM {m}.__g{i}" for i, c in enumerate(keys))
    joins.append(f"LEFT JOIN ({best}) {m} ON {same or 'true'}")
    return f"CASE WHEN {blank.replace(ref, '__s.' + ref)} THEN {m}.__v ELSE __s.{ref} END"


@_op("fill")
def _fill(p: dict, ctx: StepCtx) -> str:
    """Each picked column is filled on its own, from its own values."""
    columns = targets(p, ctx)
    mode = _choice(p, "mode", ("value", "down", "up", "avg", "median", "common"), "value")
    keys = [ctx.col(name) for name in _strings(p["by"], "column")] if p.get("by") else []
    joins: list[str] = []
    exprs = {column["name"]: _fill_value(p, ctx, column, mode, keys, joins) for column in columns}
    if not joins:
        return _mapped(ctx, exprs)
    items = [(exprs.get(c["name"], "__s." + qi(c["name"])), c["name"]) for c in ctx.columns]
    kept = _kept(ctx, [(exprs.get(c["name"], qi(c["name"])), c["name"]) for c in ctx.columns], "__s.")
    select = ", ".join(f"{expr} AS {qi(name)}" for expr, name in items)
    return f"SELECT {select}, __s.{RID}, __s.{ORD}{kept} FROM {ctx.src} __s {' '.join(joins)}"


_FILL_WORDS = {
    "down": "forward fill", "up": "backward fill",
    "avg": "mean", "median": "median", "common": "mode",
}  # fmt: skip


@_words("fill")
def _say_fill(p: dict) -> str:
    mode = p.get("mode", "value")
    if mode == "value":
        return f"Fill nulls in {columns_said(p)} with {say(p['value'])}"
    by = f", partition by {listing(p['by'])}" if p.get("by") else ""
    return f"Fill nulls in {columns_said(p)}: {_FILL_WORDS[mode]}{by}"


@_op("update")
def _update(p: dict, ctx: StepCtx) -> str:
    sets = p.get("set")
    if not isinstance(sets, list) or not sets or not all(isinstance(item, dict) for item in sets):
        raise UserError("Pick a column to update and what to set it to.")
    condition = compile_filter(p.get("where"), ctx.columns, ctx.table)
    exprs = {}
    for item in sets:  # every new value is worked out from the row as it was before the update
        column, value = ctx.col(item.get("col")), check_expression(item.get("expr"), "new value")
        ref = qi(column["name"])
        if _blanks(item.get("expr")):  # blanked out, the column keeps its type (a bare NULL would make it a whole number)
            value = f"CAST(NULL AS {column['type']})"
        exprs[column["name"]] = value if condition is None else f"CASE WHEN {condition} THEN {value} ELSE {ref} END"
    return _mapped(ctx, exprs)


@_words("update")
def _say_update(p: dict) -> str:
    """'Update size = size * 2.54, size_unit = 'cm' where size_unit is "in"'; a column that is emptied reads '= null'."""
    sets = [f"{item['col']} = {'null' if _blanks(item['expr']) else shorten(item['expr'], 40)}" for item in p["set"]]
    text = "Update " + listing(sets, 3)
    return f"{text} where {describe_filter(p['where'])}" if p.get("where") else text


# ---------------------------------------------------------------- boards that show the table

VIEW = "view"  # a step that shows the table where it stands and changes nothing: no SQL, never part of a table's hash
VIEW_TYPES = {
    "chart": "Chart", "histogram": "Histogram", "pivot": "Pivot table", "stats": "Stats", "table": "Table",
    "checks": "Checks", "text": "Note",  # the checks the user set on the table (app/user_checks.py); a note typed by the user (spec {"text"})
    "metric": "Metric",  # numbers over the rows as cards (app/metrics.py, agent metric): its spec is checked on the way in
}  # fmt: skip
VIEW_HEIGHT = (60, 4000)  # pixels a board's picture may be dragged to
VIEW_TITLE_MAX = 200


def view_params(params: Any) -> dict:
    """The settings of a view step, checked: {"type", "title", "spec", "height"}. `spec` is the
    board's own business (what a chart draws, the rows and numbers of a pivot ...): it is kept as
    it is and read by the page and by the reads that take a step."""
    if not isinstance(params, dict) or set(params) - {"type", "title", "spec", "height"}:
        raise UserError("A view has a type, a title, a spec and a height.")
    kind, title, spec, height = params.get("type"), params.get("title") or "", params.get("spec") or {}, params.get("height")
    if kind not in VIEW_TYPES:
        raise UserError(f'"{kind}" is not a kind of view. Use one of: {", ".join(VIEW_TYPES)}.')
    if not isinstance(title, str) or len(title) > VIEW_TITLE_MAX:
        raise UserError(f"A title is text of at most {VIEW_TITLE_MAX} characters.")
    if not isinstance(spec, dict):
        raise UserError("The settings of the view cannot be read.")
    low, high = VIEW_HEIGHT
    if height is not None and (type(height) is not int or not low <= height <= high):
        raise UserError(f"The height of a view is a whole number from {low} to {high}.")
    if kind == "metric":  # agent metric: the list of metrics is checked here (app/metrics.py)
        from app import metrics

        spec = metrics.clean_spec(spec)
    return {"type": kind, "title": title.strip(), "spec": spec, "height": height}


@_words(VIEW)
def _say_view(p: dict) -> str:
    return p.get("title") or VIEW_TYPES[p["type"]]


# ---------------------------------------------------------------- the registry's public face

OPS = tuple(_COMPILE)


def compile_step(step: dict, ctx: StepCtx) -> str:
    """The SELECT for one step, reading from ctx.src.

    UserError when the settings do not fit the table at that point. Mistakes inside free SQL (a
    formula) only show when DuckDB describes or runs the result; `subject` names them then.
    """
    op, params = step.get("op"), step.get("params")
    if op not in _COMPILE:
        raise UserError(f'"{op}" is not a step Auger knows.')
    if not isinstance(params, dict):
        raise UserError("The settings of the step cannot be read.")
    values.refuse_missing(params)  # a {name} that is still there names no value of the case (app/values.py)
    kinds = {key: by_kind(value, ctx) for key, value in params.items() if is_kinds(value)}  # "all number columns" in a column picker
    return _COMPILE[op]({**params, **kinds} if kinds else params, ctx)


def compare_step(step: dict, ctx: StepCtx) -> tuple[str, dict[str, str]]:
    """For telling which cells a step changes: (the step's SELECT with hidden columns added,
    {column: hidden column}). A hidden column holds, row by row, the cell of that column as it
    was before the step. Only the columns the step writes anew where they stand are listed (a
    formula over a column that is there, a replace, a fill, a new type ...): a column that is
    added, renamed, moved or just passed on has no earlier cell that could differ, and rows the
    step removes are not in the SELECT at all. Errors as for `compile_step`."""
    comparing = StepCtx(ctx.src, ctx.columns, ctx.table, kept={})
    return compile_step(step, comparing), comparing.kept


def validate(op: str, params: dict, ctx: StepCtx) -> None:
    """Raise UserError when a step with these settings cannot be applied at ctx."""
    compile_step({"op": op, "params": params}, ctx)


def describe(step: dict, effect: dict | None = None) -> str:
    """One plain sentence for the change log and the deck appendix.

    It depends only on the step, never on the data. Pass the step's effect ({"rows_before",
    "rows_after"}, from engine.effects) to have the count worked into a dedupe sentence:
    "Deduplicate on order_id, keep last: 36 rows dropped".
    """
    op, params = step.get("op"), step.get("params") or {}
    if isinstance(params, dict) and any(is_kinds(value) for value in params.values()):
        params = {key: [kinds_said(value)] if is_kinds(value) else value for key, value in params.items()}
    try:
        text = _DESCRIBE[op](params)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError, UserError):
        return f"Step {op}" if op in _COMPILE else "Unreadable step"
    if op == "dedupe" and effect:
        removed = effect["rows_before"] - effect["rows_after"]
        return f"{text}: {_count(removed, 'row')} dropped" if text.startswith("Deduplicate") else text
    if op == ops_units.OP and effect and effect.get("lost"):  # the rows it left blank: "... to kg (3 rows blank)"
        return ops_units.with_blanks(text, effect["lost"])
    return text


def sentences(node: dict) -> dict[str, str]:
    """{step id: its sentence} for every step of a table, switched on or not: the words the toast
    and the change log use, so no screen has to word a step itself."""
    return {step["id"]: describe(step) for step in node["steps"]}


TYPED = ("formula", "update", "filter", "sql")  # steps that may hold SQL the user typed: a database error's hints about SQL fit them


def subject(step: dict) -> str:
    """How a database error about this step starts: it names what the user wrote."""
    op, p = step.get("op"), step.get("params") or {}
    if op == "formula" and not _blanks(p.get("expr")):
        return f'The formula "{shorten(str(p.get("expr")))}"'
    if op == "update" and isinstance(p.get("set"), list) and all(isinstance(item, dict) for item in p["set"]):
        values = ["blank" if _blanks(item.get("expr")) else shorten(str(item.get("expr")), 40) for item in p["set"]]
        return "The update " + listing([f'"{item.get("col")} = {value}"' for item, value in zip(p["set"], values)], 3)
    if op == "filter":
        return f'The filter "{describe_filter(p.get("where"))}"'
    if op == sqlstep.OP:
        return "The SQL"
    return f'The step "{describe(step)}"'


# ---------------------------------------------------------------- operations on the recipe


def get_step(node: dict, sid: Any) -> dict:
    step = next((s for s in node["steps"] if s["id"] == sid), None)
    if step is None:
        raise NotFound("That step no longer exists.")
    return step


def _merge(op: str, old: dict, new: dict) -> dict:
    """The params of one step that does what `old` then `new` did (the latest value per cell wins)."""
    if op == "delete_rows":
        return {"rids": list(dict.fromkeys([*_rids(old), *_rids(new)]))}
    latest: dict[tuple[str, str], dict] = {}
    for edit in [*_edits(old), *_edits(new)]:
        latest[(str(edit["rid"]), norm(edit["col"]))] = edit
    return {"edits": list(latest.values())}


def add_step(case: Case, nid: str, op: str, params: dict, at: int | None = None, auto: bool = False) -> str:
    """Add a step to a table and return its id; `at` is the position (0 = first), default the end.

    A step that does not work on the table as it is at that point is refused with the reason, and
    nothing is saved. Cell edits and row deletions added at the end join the step before them
    when it is of the same kind and switched on; the id of that step is returned then. A step
    flagged `auto` that the user's own edit or deletion joins is no longer `auto`.
    """
    from app import engine  # the engine imports this module

    if op != VIEW and op not in _COMPILE:
        raise UserError(f'"{op}" is not a step Auger knows.')
    if not isinstance(params, dict):
        raise UserError("The settings of the step cannot be read.")
    if op == VIEW:
        params = view_params(params)
    if op == pyrun.OP:  # code typed by the user is held to the code length setting (AUGER_CODE_CHARS)
        pyrun.check_code(params.get("code"), typed=True)
    if op == sqlstep.OP:  # so is SQL (agent sqlmode)
        sqlstep.check_typed(params.get("sql"))
    with case.lock:
        node = get_node(case.recipe, nid)
        count = len(node["steps"])
        if at is not None and (type(at) is not int or not 0 <= at <= count):
            raise UserError("That position is not in the list of steps.")
        if op == "tidy_names":  # saved as the rename it comes to, so the new names follow through like any rename
            place = count if at is None else at
            there = engine.at_step(case, nid, node["steps"][place - 1]["id"] if place else START)["columns"]
            ctx = StepCtx("", there, node["name"])
            kinds = {key: by_kind(value, ctx) for key, value in params.items() if is_kinds(value)}
            op, params = "rename", {"map": ops_text.tidy_map({**params, **kinds}, ctx)}
            if not params["map"]:
                raise UserError("Every column name is written that way already.")

        def mutate(recipe: dict) -> str:
            steps = recipe["nodes"][nid]["steps"]
            last = steps[-1] if steps else None
            if at in (None, count) and op in MERGED and last and last["op"] == op and last.get("enabled", True):
                last["params"], sid = _merge(op, last["params"], params), last["id"]
                last["auto"] = bool(auto and last.get("auto"))  # joined by something the user did, it is the user's step
            else:
                sid = case.next_id(recipe, "step")
                step = {"id": sid, "op": op, "params": params, "auto": bool(auto), "enabled": True}
                steps.insert(count if at is None else at, step)
            if op != VIEW:  # a view changes nothing, so there is nothing that could fail to work
                engine.check_step(case, recipe, nid, sid)
            if op == "rename":
                engine.follow_renames(case, recipe, nid)
            return sid

        return case.commit(f"{node['name']}: {describe({'op': op, 'params': params})}", mutate)


def update_step(case: Case, nid: str, sid: str, params: dict | None = None, enabled: bool | None = None) -> None:
    """Replace a step's settings and/or switch it on or off. New settings must work on the table
    as it is at that point, or the change is refused. A step the user changed is no longer `auto`.
    For a rename step, the names used further on follow (as when one is added or removed)."""
    from app import engine  # the engine imports this module

    if (params is not None and not isinstance(params, dict)) or (enabled is not None and type(enabled) is not bool):
        raise UserError("A step can change its params (an object) and enabled (true or false).")
    with case.lock:
        node = get_node(case.recipe, nid)
        step = get_step(node, sid)
        view = step["op"] == VIEW
        if view and params is not None:
            params = view_params(params)
        if step["op"] == pyrun.OP and params is not None and params.get("code") != step["params"].get("code"):
            pyrun.check_code(params.get("code"), typed=True)  # code typed by the user: AUGER_CODE_CHARS
        if step["op"] == sqlstep.OP and params is not None and params.get("sql") != step["params"].get("sql"):
            sqlstep.check_typed(params.get("sql"))  # SQL typed by the user (agent sqlmode)
        after = {**step, "params": step["params"] if params is None else params}

        def mutate(recipe: dict) -> None:
            target = get_step(recipe["nodes"][nid], sid)
            if params is not None:
                target.update(params=params, auto=False)
            if enabled is not None:
                target["enabled"] = enabled
            if params is not None and not view:
                engine.check_step(case, recipe, nid, sid)
            if target["op"] == "rename":
                engine.follow_renames(case, recipe, nid)

        if view and params is not None and enabled is None and {**params, "height": None} == {**step["params"], "height": None}:
            case.commit("", mutate, undoable=False)  # only dragged taller or shorter: layout, like a table's place
            return
        if params is not None:
            what = "Changed a step"
        else:
            what = "Turned on the step" if enabled else "Turned off the step"
        case.commit(f"{node['name']}: {what} - {describe(after)}", mutate)


def delete_step(case: Case, nid: str, sid: str) -> None:
    from app import engine  # the engine imports this module

    with case.lock:
        node = get_node(case.recipe, nid)
        step = get_step(node, sid)

        def mutate(recipe: dict) -> None:
            listed = recipe["nodes"][nid]["steps"]
            place = listed.index(get_step(recipe["nodes"][nid], sid))
            before = listed[place - 1]["id"] if place else START
            del listed[place]
            for other in recipe["nodes"].values():  # a table made from the rows at this step now starts one step earlier
                if other.get("at"):
                    spots = zip(other["inputs"], other["at"])
                    other["at"] = [before if source == nid and spot == sid else spot for source, spot in spots]
            if step["op"] == "rename":
                engine.follow_renames(case, recipe, nid)

        case.commit(f"{node['name']}: Removed the step - {describe(step)}", mutate)


def reorder_steps(case: Case, nid: str, order: list[str]) -> None:
    """Put the steps of a table in a new order; `order` lists every step id exactly once."""
    with case.lock:
        node = get_node(case.recipe, nid)
        current = [step["id"] for step in node["steps"]]
        if not isinstance(order, list) or sorted(order, key=str) != sorted(current):
            raise UserError("The new order must list every step of the table once.")

        def mutate(recipe: dict) -> None:
            steps = recipe["nodes"][nid]["steps"]
            steps.sort(key=lambda step: order.index(step["id"]))

        case.commit(f"{node['name']}: Reordered the steps", mutate)


def _editable(case: Case, nid: str) -> tuple[dict, dict]:
    """(node, status) of a table whose cells and rows can be changed by hand right now."""
    from app import engine  # the engine imports this module

    node = get_node(case.recipe, nid)
    status = engine.node_status(case, nid)
    if status["status"] != "ok":
        raise UserError(
            f"{node['name']} fails, so it cannot be edited by hand.",
            "Fix or remove the failing step first.",
        )
    return node, status


def apply_edits(case: Case, nid: str, edits: list[dict]) -> dict:
    """Save what the user typed into cells as (part of) an edit_cells step.

    `edits` are {"rid", "col", "value"} with the text from the cell editor, or None to blank the
    cell. Each value is read as its column's family (UserError when it does not fit). Returns
    {"step_id", "applied"}, where applied counts the edits whose row is in the table.
    """
    from app import engine  # the engine imports this module

    if not isinstance(edits, list) or not edits or not all(isinstance(edit, dict) for edit in edits):
        raise UserError("There are no cell edits to save.")
    with case.lock:
        node, status = _editable(case, nid)
        parsed = []
        for edit in edits:
            column, value = find_column(status["columns"], edit.get("col")), edit.get("value")
            if column is None:
                raise missing_column(edit.get("col"), node["name"])
            if not isinstance(edit.get("rid"), (str, int)) or isinstance(value, (dict, list)):
                raise UserError("The cell edits cannot be read.")
            value = parse_cell(_cell_text(value), column["family"], column["name"])
            parsed.append({"rid": str(edit["rid"]), "col": column["name"], "value": value})
        wanted = ", ".join(lit(rid) for rid in {edit["rid"] for edit in parsed})
        _, found = case.query(f"SELECT {RID} FROM {engine.ensure(case, nid)} WHERE {RID} IN ({wanted})")
        present = {row[0] for row in found}
        step_id = add_step(case, nid, "edit_cells", {"edits": parsed})
        return {"step_id": step_id, "applied": sum(edit["rid"] in present for edit in parsed)}


def remove_rows(case: Case, nid: str, rids: list) -> str:
    """Delete rows by identity as (part of) a delete_rows step; returns the step id."""
    if not isinstance(rids, list) or not rids:
        raise UserError("Pick the rows to delete.")
    with case.lock:
        _editable(case, nid)
        return add_step(case, nid, "delete_rows", {"rids": _rids({"rids": rids})})
