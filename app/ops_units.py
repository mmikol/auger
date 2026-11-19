"""The step "units": Standardize units (SPEC 15.8).

    {"op": "units", "params": {
        "col":        the column: text ("12 kg", "26.4 lb", "3,5 kg", "12kg") or a number column (with a unit column)
        "mode":       "convert" (default) | "split": the number and the unit as written, side by side, nothing converted
        "units_from": "cell" (default: the unit is written in the cell) | "column" (in `unit_col`)      convert only
        "unit_col":   the text column that holds each row's unit                                        convert, column
        "to":         the target unit: a unit id ("kg"), a spelling ("kilogram"), or a spelling of `map`  convert only
        "decimal":    "auto" (default) | "point" | "comma": how "1,234" is read in a text cell
        "map":        {spelling: unit | rate}: the user's own readings, first; "" stands for a cell with
                      no unit. A unit maps a spelling the table does not know or cannot decide ("ton" ->
                      "short_ton"); a number makes the spelling a rate (USD 1, EUR 1.08 ...), and the rates
                      are a family of their own                                                       convert only
        "name":       the number column's name; empty: `col` itself is replaced
        "unit_name":  convert: a column holding the target unit where a value was converted (none when
                      empty); split: the unit column (`<col>_unit` when empty)
    }}

Every row converts on its own: a unit of the target's family gives the number in the target unit (15
significant digits, as a spreadsheet keeps them); a unit the table does not know, one of another
family, a spelling that names several units, a missing unit or a number that does not read gives a
blank. Those blanks are counted: `lost` gives the engine the test it counts them with (the "lost" of
the step's effect and preview), and `with_blanks` puts the count into the sentence.

Numbers are read by app/typeparse.py (thousands marks, decimal point or comma). With "auto" a number
that reads one way only is read that way; one that reads both ways and differently ("1,234") follows
the column: a comma when more cells of the column read only with a decimal comma than only with a
point, else a point.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from app import typeparse, units
from app.config import limit_said, limits
from app.errors import UserError
from app.ops_base import StepCtx, _choice, _op, _placed, _words
from app.sqlutil import RID, check_new_name, find_column, lit, qi, unique_name

OP = "units"
MODES = ("convert", "split")
SOURCES = ("cell", "column")
DECIMALS = ("auto", "point", "comma")
_NUMBERS = ("int", "decimal")
_POINT = {"to": "decimal", "clean": True}
_COMMA = {"to": "decimal", "clean": True, "decimal_comma": True}
# the step's own columns inside its SQL; "__" names are never the user's (sqlutil.check_new_name)
_PARTS, _NP, _NC, _WRITTEN, _TOKEN, _N, _ID = "__u_parts", "__u_np", "__u_nc", "__u_written", "__u_token", "__u_n", "__u_id"
_Y, _B, _X, _M = "__u_y", "__u_b", "__u_x", "__u_m"  # value * a, + b, the sum, the larger of the two (for rounding)


def _map_literal(pairs: dict[str, Any], kind: str) -> str:
    entries = ", ".join(f"{lit(key)}: {lit(value) if kind == 'VARCHAR' else repr(float(value))}" for key, value in pairs.items())
    return f"(MAP {{{entries}}}::MAP(VARCHAR, {kind}))"


@dataclass
class _Plan:
    column: dict
    mode: str
    layers: str  # the relation with the original columns, the number (_N) and, converting, the converted value (_X)
    value: str  # SQL of the new number over `layers`
    unit: str | None  # SQL of the unit column over `layers`, or None
    value_name: str
    unit_name: str | None
    filled: str  # SQL over `layers`: the input cell holds something


def _number(p: dict, column: dict, src: str) -> tuple[str, str]:
    """(a SELECT of every column of `src` with the number of the cell (_N) and, for text, the unit written
    in it (_WRITTEN; both decimal readings _NP / _NC with "auto"), the SQL of that unit). A number column
    has no unit in it."""
    ref = qi(column["name"])
    if column["family"] in _NUMBERS:
        return f"SELECT *, CAST({ref} AS DOUBLE) AS {_N} FROM {src}", "''"
    decimal = _choice(p, "decimal", DECIMALS, "auto")
    if p.get("mode", "convert") == "convert" and p.get("units_from", "cell") == "column":
        text, written, parts = ref, "''", src  # the whole cell is the number
    else:
        cut = f"regexp_extract({ref}, {lit(units.CELL_PATTERN)}, {list(units.CELL_GROUPS)!r})"
        parts = f"(SELECT *, {cut} AS {_PARTS} FROM {src})"
        text, written = f"{_PARTS}.num", f"{_PARTS}.pre || ' ' || {_PARTS}.post"
    if decimal != "auto":  # one reading
        spec = _POINT if decimal == "point" else _COMMA
        return f"SELECT *, {typeparse.parse_sql(text, spec)} AS {_N}, {written} AS {_WRITTEN} FROM {parts}", _WRITTEN
    read = f"SELECT *, {typeparse.parse_sql(text, _POINT)} AS {_NP}, {typeparse.parse_sql(text, _COMMA)} AS {_NC}, {written} AS {_WRITTEN} FROM {parts}"
    # a cell that reads both ways and differently follows the cells of the column that read one way only
    comma_only = f"sum(CASE WHEN {_NP} IS NULL AND {_NC} IS NOT NULL THEN 1 ELSE 0 END) OVER ()"
    point_only = f"sum(CASE WHEN {_NC} IS NULL AND {_NP} IS NOT NULL THEN 1 ELSE 0 END) OVER ()"
    number = (
        f"CASE WHEN {_NC} IS NULL THEN {_NP} WHEN {_NP} IS NULL OR {_NP} = {_NC} THEN {_NC} "
        f"WHEN {comma_only} > {point_only} THEN {_NC} ELSE {_NP} END"
    )
    return f"SELECT *, {number} AS {_N} FROM ({read})", _WRITTEN


def _ratios(lookup: units.Lookup, target: units.Unit) -> tuple[dict[str, float], dict[str, float]]:
    """{unit id: a}, {unit id: b}: a value in that unit is `value * a + b` in the target unit (exact fractions, rounded once)."""
    scale, shift = {}, {}
    for unit_id, (factor, offset) in lookup.factors.items():
        scale[unit_id] = float(factor / target.factor)
        shift[unit_id] = float((offset - target.offset) / target.factor)
    return scale, shift


def target_of(p: dict) -> tuple[units.Unit, dict[str, units.Unit], units.Table]:
    """(the target unit, the step's map read, the table of units) for a convert step; UserError when wrong."""
    table = units.table()
    extra = units.read_map(p.get("map"), table, limits.UNIT_MAP_MAX, limit_said("UNIT_MAP_MAX"))
    return table.resolve(p.get("to"), extra), extra, table


def _plan(p: dict, ctx: StepCtx) -> _Plan:
    column = ctx.col(p.get("col"))
    if column["family"] not in ("text", *_NUMBERS):
        raise UserError(f'"{column["name"]}" is not text or numbers.', "Pick a text or number column.")
    mode = _choice(p, "mode", MODES, "convert")
    source = _choice(p, "units_from", SOURCES, "cell") if mode == "convert" else "cell"
    unit_col = None
    if source == "column":
        unit_col = ctx.col(p.get("unit_col"))
        if unit_col["family"] != "text":
            raise UserError(f'"{unit_col["name"]}" is not a text column.', "Pick the unit column.")
    numbered, written = _number(p, column, ctx.src)
    taken = [c["name"] for c in ctx.columns]
    value_name = check_new_name(p["name"]) if p.get("name") else column["name"]
    if mode == "split":
        unit_name = check_new_name(p["unit_name"]) if p.get("unit_name") else unique_name(f"{column['name']}_unit", taken + [value_name])
        token = f"nullif({units.token_sql(written)}, '')"
        layers = f"SELECT *, {token} AS {_TOKEN} FROM ({numbered})"
        return _Plan(column, mode, layers, _N, f"CASE WHEN {_N} IS NOT NULL THEN {_TOKEN} END", value_name, unit_name, _filled(column))
    target, extra, table = target_of(p)
    unit_name = check_new_name(p["unit_name"]) if p.get("unit_name") else None
    lookup = table.lookup(target.family, extra)
    scale, shift = _ratios(lookup, target)
    if not scale:
        raise UserError(f"No unit converts to {target.label}.", "Type a rate for each spelling in the unit map.")
    token = units.token_sql(qi(unit_col["name"]) if unit_col else written)
    exact = {key: unit_id for key, unit_id in lookup.exact.items() if unit_id in scale}
    folded = {key: unit_id for key, unit_id in lookup.folded.items() if unit_id in scale}
    found = [f"{_map_literal(exact, 'VARCHAR')}[{_TOKEN}]"] if exact else []
    found += [f"{_map_literal(folded, 'VARCHAR')}[lower({_TOKEN})]"] if folded else []
    unit_id = found[0] if len(found) == 1 else f"coalesce({', '.join(found)})" if found else "CAST(NULL AS VARCHAR)"
    layers = f"SELECT *, coalesce({token}, '') AS {_TOKEN} FROM ({numbered})"
    layers = f"SELECT *, {unit_id} AS {_ID} FROM ({layers})"
    layers = f"SELECT *, {_N} * {_map_literal(scale, 'DOUBLE')}[{_ID}] AS {_Y} FROM ({layers})"
    if any(shift.values()):  # temperatures: value * a + b
        layers = f"SELECT *, {_map_literal(shift, 'DOUBLE')}[{_ID}] AS {_B} FROM ({layers})"
        layers = f"SELECT *, {_Y} + {_B} AS {_X}, greatest(abs({_Y}), abs({_B})) AS {_M} FROM ({layers})"
    else:
        layers = f"SELECT *, {_Y} AS {_X}, abs({_Y}) AS {_M} FROM ({layers})"
    # 15 significant digits of the larger term: 212 °F is 100 °C, not 100.00000000000003, and 491.67 °R is 0 °C
    value = f"CASE WHEN {_M} = 0 OR NOT isfinite({_M}) THEN {_X} ELSE round({_X}, 14 - CAST(floor(log10({_M})) AS INTEGER)) END"
    unit = f"CASE WHEN {_X} IS NOT NULL THEN {lit(target.label)} END" if unit_name else None
    return _Plan(column, mode, layers, value, unit, value_name, unit_name, _filled(column))


def readings(p: dict, ctx: StepCtx) -> tuple[str, str, bool]:
    """For the read behind the form (app/api/units.py): (a SELECT over ctx.src with the number _N and the tidied
    unit _TOKEN, '' for none, of every row; the SQL that is true for a filled input cell; whether _NP and _NC
    are there too, the readings with a decimal point and with a decimal comma). The unit comes from the cell,
    or from `unit_col` when the params say so."""
    column = ctx.col(p.get("col"))
    if column["family"] not in ("text", *_NUMBERS):
        raise UserError(f'"{column["name"]}" is not text or numbers.', "Pick a text or number column.")
    numbered, written = _number({**p, "decimal": "auto"} if column["family"] == "text" else p, column, ctx.src)
    if p.get("units_from") == "column" and p.get("unit_col"):
        unit_col = ctx.col(p.get("unit_col"))
        written = qi(unit_col["name"]) if unit_col["family"] == "text" else f"CAST({qi(unit_col['name'])} AS VARCHAR)"
    return f"SELECT *, coalesce({units.token_sql(written)}, '') AS {_TOKEN} FROM ({numbered})", _filled(column), column["family"] == "text"


def _filled(column: dict) -> str:
    ref = qi(column["name"])
    if column["family"] in _NUMBERS:
        return f"{ref} IS NOT NULL"
    return f"NOT {typeparse.blank_sql(ref, {'to': 'text', 'blanks': list(typeparse.BLANK_WORDS)})}"  # "n/a" is no value lost


@_op(OP)
def _units(p: dict, ctx: StepCtx) -> str:
    plan = _plan(p, ctx)
    new = [(plan.value, plan.value_name, plan.column["name"])]
    if plan.unit is not None and plan.unit_name is not None:
        new.append((plan.unit, plan.unit_name, plan.value_name))
    if plan.unit_name is not None and find_column([{"name": plan.value_name}], plan.unit_name) is not None:
        raise UserError(f'The number and the unit would both be called "{plan.unit_name}".', "Give the unit column another name.")
    return _placed(replace(ctx, src=f"({plan.layers})"), new)


def lost(p: dict, ctx: StepCtx) -> dict[str, str]:
    """{the number column: SQL over ctx.src that is true for a row whose filled cell the step leaves blank}."""
    plan = _plan(p, replace(ctx, kept=None))
    test = f"{plan.filled} AND ({plan.value}) IS NULL"
    return {plan.value_name: f"{RID} IN (SELECT {RID} FROM ({plan.layers}) WHERE {test})"}


def _label(to: Any) -> str:
    """The target as the page shows it ("lb" for "pound"); a rate's spelling as it was typed."""
    try:
        return units.table().resolve(to).label
    except UserError:
        return str(to)


@_words(OP)
def _say_units(p: dict) -> str:
    col = p["col"]
    if p.get("mode", "convert") == "split":
        return f"Standardize units: split {col} into {p.get('name') or col} and {p.get('unit_name') or col + '_unit'}"
    where = f" (unit in {p['unit_col']})" if p.get("units_from", "cell") == "column" else ""
    named = f" as {p['name']}" if p.get("name") else ""
    return f"Standardize units: {col}{where} to {_label(p['to'])}{named}"


def with_blanks(text: str, lost_cells: dict[str, int]) -> str:
    """The sentence with the rows the step left blank: "Standardize units: weight to kg (3 rows blank)"."""
    n = sum(lost_cells.values())
    return f"{text} ({n:,} {'row' if n == 1 else 'rows'} blank)" if n else text
