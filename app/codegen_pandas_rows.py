"""pandas for Insert rows (ops_combine.add_rows) and Extract JSON (ops_reshape.json_fields), SPEC 33."""

from __future__ import annotations

import re

from app import ops_combine, ops_reshape
from app.codegen_pandas import _SKIP, Cell, NoPandas, _cell_value, col, emits, py, py_values
from app.ops_base import StepCtx

_IN = " " * 4


@emits("add_rows")
def _add_rows(p: dict, ctx: StepCtx, cell: Cell) -> str:
    rows = ops_combine._typed_rows(p)
    if not rows:
        return "df"
    ops_combine._add_rows(p, ctx)  # refuses a row longer than the table
    cell.add("rows = pd.DataFrame([")
    for row in rows_code(rows, ctx, cell):
        cell.add(f"{_IN}{row},")
    cell.add("], columns=df.columns)")
    cell.add('numbers = pd.to_numeric(df.index[df.index.str.startswith("+")].str[1:], errors="coerce")')
    cell.add("last = 0 if pd.isna(numbers.max()) else int(numbers.max())")
    cell.add('rows.index = [f"+{last + n}" for n in range(1, len(rows) + 1)]  # a new row is named +n, after the highest such name')
    return "pd.concat([df, rows.astype(df.dtypes)])"


def rows_code(rows: list[list], ctx: StepCtx, cell: Cell) -> list[str]:
    """Each typed row as a Python list of values of the columns' types."""
    import decimal

    width = len(ctx.columns)
    lines = []
    for row in rows:
        values = []
        for value, column in zip([*row, *[None] * (width - len(row))], ctx.columns):
            typed = _cell_value(ops_combine._cell_text(value), column)
            typed = None if typed is _SKIP else typed  # a cell that does not fit its column is blank
            if isinstance(typed, decimal.Decimal):
                cell.need("import decimal")
            values.append(py_values({0: typed})[4:-1])
        lines.append("[" + ", ".join(values) + "]")
    return lines


_JSON_FIELD = '''def json_field(text, keys):
    """The value at `keys` (names, and positions from 0) inside the JSON text, as text; None when it is not there."""
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return None  # not JSON
    for key in keys:
        if isinstance(key, int) and isinstance(value, list) and key < len(value) or isinstance(key, str) and isinstance(value, dict) and key in value:
            value = value[key]
        else:
            return None
    if value is None or isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)'''

_STEP = re.compile(r'\.(?:"((?:[^"\\]|\\.)*)"|([^.\[\]"]+))|\[(\d+)\]')


def _keys(path: str) -> list[str | int]:
    """A field's path as the keys json_field walks: names, and positions counted from 0."""
    if not path.strip().startswith("$"):
        return [part - 1 if isinstance(part, int) else part for part in ops_reshape.path_parts(path)]
    text, keys, at = path.strip()[1:], [], 0
    while at < len(text):
        found = _STEP.match(text, at)
        if found is None:
            raise NoPandas(f'The JSON field "{path}" has no pandas form: only names and [positions] are read.')
        quoted, plain, position = found.groups()
        keys.append(int(position) if position is not None else quoted if quoted is not None else plain)
        at = found.end()
    return keys


@emits("json_fields")
def _json_fields(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ctx.col(p.get("col"))
    fields = ops_reshape._fields(p, ctx)
    if column["family"] != "text":
        raise NoPandas(f'"{column["name"]}" holds no JSON text.')
    cell.need("import json")
    cell.helper(_JSON_FIELD)
    new = []
    for path, name in fields:
        keys = _keys(path)
        new.append((name, f'{col(column["name"])}.map(lambda text: json_field(text, {py(keys)}), na_action="ignore").astype("string[pyarrow]")', column["name"]))
    cell.place_all(new, chain=True)
    return "df"

