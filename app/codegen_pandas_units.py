"""Standardize units (the step units, app/ops_units.py) as pandas (SPEC 33): the cell is cut into a
unit before, the number and a unit after (the engine's pattern, units.CELL_PATTERN); the number is
read by the import's rules (codegen_pandas_cast's reader); the unit is tidied and looked up in two
dicts of the family's spellings, and a dict of factors (with offsets for temperatures) converts it."""

from __future__ import annotations

import re

from app import ops_units, scripts, typeparse, units
from app.codegen_pandas import Cell, col, emits, py, q
from app.codegen_pandas_cast import _number_reader
from app.ops_base import StepCtx, _choice
from app.sqlutil import check_new_name, find_column, unique_name

_IN = " " * 4


def _plain(pattern: str) -> str:
    """An RE2 pattern with its \\x{....} escapes written as the characters themselves (Python's re and RE2 both read them)."""
    return re.sub(r"\\x\{([0-9A-Fa-f]{4})\}", lambda found: chr(int(found[1], 16)), pattern)


def _wrapped(name: str, mapping: dict, comment: str) -> list[str]:
    """`name = {...}` over several lines of about 110 characters."""
    items = [f"{py(key)}: {py(value)}" for key, value in mapping.items()]
    lines, line = [f"{name} = {{  # {comment}"], _IN
    for item in items:
        if len(line) + len(item) > 110 and line.strip():
            lines.append(line.rstrip())
            line = _IN
        line += item + ", "
    if line.strip():
        lines.append(line.rstrip())
    lines.append("}")
    return lines


_TIDY = f'''def tidy(unit):
    """A unit as written, tidied: look-alike marks, runs of spaces, spaces around a slash (units.tidy_token)."""
    unit = re.sub({q("[" + chr(9) + chr(10) + chr(12) + chr(13) + " " + chr(0xA0) + chr(0x2007) + chr(0x202F) + "]+")}, " ", unit.translate(str.maketrans({q(units._LOOK_ALIKE_FROM[:10])}, {q(units._LOOK_ALIKE_TO)}, {q(units._LOOK_ALIKE_FROM[10:])})))
    return re.sub(" ?/ ?", "/", unit).replace("° ", "°").strip(" ")'''

_DIGITS = '''def fifteen_digits(x, size):
    """x kept to the 15 digits a spreadsheet keeps of `size`: 212 °F is 100 °C, not 100.00000000000003."""
    if pd.isna(x) or size == 0 or not math.isfinite(size):
        return x
    scale = 10.0 ** (14 - math.floor(math.log10(size)))
    scaled = abs(x) * scale  # rounded a half away from zero, as Auger rounds
    return math.copysign((math.floor(scaled) + (scaled - math.floor(scaled) >= 0.5)) / scale, x)'''


@emits("units")
def _units(p: dict, ctx: StepCtx, cell: Cell) -> str:
    plan = ops_units._plan(p, ctx)  # the engine's refusals
    column = plan.column
    ref = col(column["name"])
    mode = _choice(p, "mode", ops_units.MODES, "convert")
    source = _choice(p, "units_from", ops_units.SOURCES, "cell") if mode == "convert" else "cell"
    cell.need("import re")
    numbers = column["family"] in ("int", "decimal")
    if numbers:
        cell.add(f'number = {ref}.astype("double[pyarrow]")')
        cell.add("written = pd.Series(\"\", index=df.index)  # a number column has no unit in it")
    else:
        if source == "column":
            cell.add(f"text = {ref}  # the whole cell is the number")
            written = None
        else:
            cell.add(f"parts = {ref}.str.extract({q(_plain(units.CELL_PATTERN))})  # a unit before, the number, a unit after")
            cell.add(f'parts = parts.fillna("").where({ref}.notna(), axis=0)  # a part that is not there is empty')
            cell.add("text = parts[1]")
            written = 'parts[0] + " " + parts[2]'
        decimal = _choice(p, "decimal", ops_units.DECIMALS, "auto")
        point = _number_reader({**ops_units._POINT}, "read_point")
        comma = _number_reader({**ops_units._COMMA}, "read_comma")
        if decimal in ("auto", "point"):
            cell.helper(point)
        if decimal in ("auto", "comma"):
            cell.helper(comma)
        if "plain_digits(" in point + comma:  # the readers read digits of any script (app/scripts.py, SPEC 48)
            cell.need("import unicodedata")
            cell.helper(scripts.PLAIN_PY)
        if decimal == "point":
            cell.add('number = text.map(read_point, na_action="ignore").astype("double[pyarrow]")')
        elif decimal == "comma":
            cell.add('number = text.map(read_comma, na_action="ignore").astype("double[pyarrow]")')
        else:
            cell.add('point = text.map(read_point, na_action="ignore").astype("double[pyarrow]")  # 1,234.5')
            cell.add('comma = text.map(read_comma, na_action="ignore").astype("double[pyarrow]")  # 1.234,5')
            cell.add("# a cell that reads both ways, differently, follows the cells of the column that read one way only")
            cell.add("comma_wins = (point.isna() & comma.notna()).sum() > (comma.isna() & point.notna()).sum()")
            cell.add("number = comma.where(comma.notna() & (point.isna() | point.eq(comma).fillna(False) | comma_wins), point)")
        if written is not None:
            cell.add(f"written = {written}")
    cell.helper(_TIDY)
    new = []
    if mode == "split":
        cell.add('unit = written.map(tidy, na_action="ignore").replace("", None).where(number.notna())')
        new = [(plan.value_name, "number", column["name"]), (plan.unit_name, 'unit.astype("string[pyarrow]")', plan.value_name)]
    else:
        target, extra, table = ops_units.target_of(p)
        lookup = table.lookup(target.family, extra)
        scale, shift = ops_units._ratios(lookup, target)
        exact = {key: unit_id for key, unit_id in lookup.exact.items() if unit_id in scale}
        folded = {key: unit_id for key, unit_id in lookup.folded.items() if unit_id in scale}
        if source == "column":
            unit_col = ctx.col(p.get("unit_col"))
            cell.add(f'tokens = {col(unit_col["name"])}.map(tidy, na_action="ignore").fillna("")')
        else:
            cell.add('tokens = written.map(tidy, na_action="ignore").fillna("")')
        for line in _wrapped("spelled", exact, "a spelling, capitals as written: the unit"):
            cell.add(line)
        for line in _wrapped("spelled_lower", folded, "a spelling in small letters: the unit"):
            cell.add(line)
        cell.add("unit = tokens.map(lambda token: spelled.get(token) or spelled_lower.get(token.lower()))")
        for line in _wrapped("factor", scale, f"a value in that unit times its factor is the value in {target.label}"):
            cell.add(line)
        cell.add("y = number * unit.map(factor).astype(\"double[pyarrow]\")")
        cell.need("import math")
        cell.helper(_DIGITS)
        if any(shift.values()):
            for line in _wrapped("offset", shift, "temperatures: added after the factor"):
                cell.add(line)
            cell.add('b = unit.map(offset).astype("double[pyarrow]")')
            cell.add("x, size = y + b, pd.concat([y.abs(), b.abs()], axis=1).max(axis=1)")
        else:
            cell.add("x, size = y, y.abs()")
        cell.add('value = pd.Series([fifteen_digits(a, b) for a, b in zip(x, size)], index=df.index, dtype="double[pyarrow]")')
        new = [(plan.value_name, "value", column["name"])]
        if plan.unit_name is not None:
            new.append((plan.unit_name, f'pd.Series({q(target.label)}, index=df.index, dtype="string[pyarrow]").where(value.notna())', plan.value_name))
    for name, value, after in new:
        cell.place(name, value, after)
    return "df"


del typeparse, check_new_name, find_column, unique_name
