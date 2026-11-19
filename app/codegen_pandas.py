"""pandas for every step (SPEC 33): what the Map view shows when its switch says pandas.

Each step becomes plain pandas 3 over the frame `app/pyframes.py` describes (Arrow-backed columns
of the app's exact types, the row identity as the index, the display order as the order): a
Filter is a boolean mask, Deduplicate is drop_duplicates, Sort is sort_values, text goes through
.str, dates through .dt, windows through groupby / cumsum / rolling / shift / rank. No SQL string
and no duckdb call. Formulas the user typed (Computed column, a Filter's condition, Update ...)
come from the translator of app/codegen_formula.py.

The rule is the engine's table: same rows, order, identities, column names and types. Where
exact equality would need unreadable code, the code stays readable, says so in one short comment
at the line concerned, and SPEC 33 lists the difference.

Public API:

    step_pandas(step, columns, table, recipe=None) -> (code, how)    how is "pandas", or "none"
        with code that raises NotImplementedError naming the reason (never a step that silently
        does nothing). UserError when the settings do not fit the columns, as for the engine.
    mask(model, columns, frame="df") -> (code, helpers)    a filter model (SPEC 2.1) as a mask
"""

from __future__ import annotations

import datetime as _dt
import math
import re
from typing import Any, Callable

import duckdb

from app import steps
from app.errors import UserError
from app.ops_base import StepCtx, _strings, by_kind, is_kinds, new_name, targets
from app.sqlutil import FAMILY_SQL, ORD, RID, check_new_name, find_column, norm, qi, say, unique_name

_IN = " " * 4
WS = " \t\n\r\xa0"  # what counts as white space around a value (sqlutil.WS)
_WS = repr(WS).replace("'", '"')  # as written in the code: " \t\n\r\xa0"


class NoPandas(UserError):
    """A step (or a setting of it) that has no pandas form; the sentence says why."""


# ---------------------------------------------------------------- the formula translator (agent formulas)


def _formula() -> Any:
    try:
        from app import codegen_formula
    except ImportError:  # not there yet: every typed formula is refused, the step says so
        return None
    return codegen_formula


def formula(expr: str, columns: list[dict], recipe: dict | None, frame: str = "df") -> tuple[str, list[str]]:
    module = _formula()
    if module is None:
        raise NoPandas("Typed formulas have no pandas form yet.")
    try:
        code, helpers = module.to_pandas(expr, columns, frame, recipe)
    except UserError as exc:
        raise NoPandas(exc.sentence()) from None
    return code, list(helpers)


def condition(expr: str, columns: list[dict], recipe: dict | None, frame: str = "df") -> tuple[str, list[str]]:
    module = _formula()
    if module is None:
        raise NoPandas("Typed conditions have no pandas form yet.")
    try:
        code, helpers = module.condition(expr, columns, frame, recipe)
    except UserError as exc:
        raise NoPandas(exc.sentence()) from None
    return code, list(helpers)


# ---------------------------------------------------------------- writing Python


def q(text: str) -> str:
    """A Python string literal, in double quotes when the text allows."""
    written = repr(text)
    if written.startswith("'") and '"' not in text:
        written = '"' + written[1:-1].replace("\\'", "'") + '"'
    return written


def py(value: Any) -> str:
    """A Python literal of a JSON-like value (strings in double quotes)."""
    if isinstance(value, str):
        return q(value)
    if isinstance(value, list):
        return "[" + ", ".join(py(item) for item in value) + "]"
    if isinstance(value, tuple):
        return "(" + ", ".join(py(item) for item in value) + ("," if len(value) == 1 else "") + ")"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{py(key)}: {py(item)}" for key, item in value.items()) + "}"
    if isinstance(value, float) and math.isfinite(value) and value.is_integer() and abs(value) < 1e16:
        return f"{value:.1f}"
    return repr(value)


_DTYPES = {  # DuckDB type -> how pandas names the Arrow-backed dtype
    "VARCHAR": "string[pyarrow]", "BIGINT": "int64[pyarrow]", "INTEGER": "int32[pyarrow]", "SMALLINT": "int16[pyarrow]",
    "TINYINT": "int8[pyarrow]", "UBIGINT": "uint64[pyarrow]", "UINTEGER": "uint32[pyarrow]", "DOUBLE": "double[pyarrow]",
    "FLOAT": "float[pyarrow]", "BOOLEAN": "bool[pyarrow]", "DATE": "date32[pyarrow]", "TIMESTAMP": "timestamp[us][pyarrow]",
}  # fmt: skip


def dtype(sql_type: str) -> str:
    """The pandas dtype, as code, of a DuckDB type."""
    if sql_type == "HUGEINT":  # whole numbers past 64 bits travel as decimals of 38 digits (SPEC 21.1)
        return "pd.ArrowDtype(pa.decimal128(38, 0))"
    found = re.fullmatch(r"DECIMAL\((\d+),\s*(\d+)\)", sql_type)
    if found:
        return f"pd.ArrowDtype(pa.decimal128({found[1]}, {found[2]}))"
    if sql_type in _DTYPES:
        return q(_DTYPES[sql_type])
    raise NoPandas(f"Columns of type {sql_type} have no pandas form here.")


def described(select: str, columns: list[dict]) -> list[dict] | None:
    """The columns a step's SELECT over `df` gives, worked out by DuckDB on an empty table of the
    same columns; None when it cannot tell (a saved formula it calls, a type it cannot make)."""
    listed = ", ".join(f"{qi(column['name'])} {column['type']}" for column in columns)
    try:
        with duckdb.connect() as con:
            con.execute("SET TimeZone = 'UTC'")
            con.execute(f"CREATE TABLE df ({listed}{', ' if listed else ''}{RID} VARCHAR, {ORD} BIGINT)")
            rows = con.execute(f"DESCRIBE {select}").fetchall()
    except duckdb.Error:
        return None
    return [{"name": row[0], "type": row[1]} for row in rows if row[0] not in (RID, ORD) and not row[0].startswith("__was")]


class Cell:
    """The body of `def node(df):` as it is written: lines, the imports and helpers it needs, and
    the columns of the frame as they are after each line (so a new column lands where the engine
    puts it)."""

    def __init__(self, columns: list[dict], recipe: dict | None, out: list[dict] | None):
        self.columns = [dict(column) for column in columns]
        self.recipe = recipe
        self.out = {norm(column["name"]): column["type"] for column in out or []}
        self.lines: list[str] = []
        self.imports: list[str] = []
        self.helpers: list[str] = []

    # ---- pieces
    def add(self, *lines: str) -> None:
        self.lines.extend(lines)

    def need(self, line: str) -> None:
        if line not in self.imports:
            self.imports.append(line)

    def helper(self, text: str) -> None:
        if text not in self.helpers:
            self.helpers.append(text)

    def names(self) -> list[str]:
        return [column["name"] for column in self.columns]

    def find(self, name: str) -> dict | None:
        return find_column(self.columns, name)

    def out_type(self, name: str) -> str | None:
        return self.out.get(norm(name))

    # ---- columns
    def place(self, name: str, value: str, after: str | None = None) -> None:
        """A column of this name gets `value`: in the place of a column of that name (ignoring case),
        else right after `after`, else at the end - as the engine's _with_new / _placed do."""
        there = self.find(name)
        if there is not None:
            if there["name"] != name:
                self.add(f"df = df.rename(columns={{{q(there['name'])}: {q(name)}}})")
                there["name"] = name
            self.add(f"df[{q(name)}] = {value}")
            return
        names = self.names()
        spot = next((i + 1 for i, old in enumerate(names) if after and norm(old) == norm(after)), len(names))
        if spot >= len(names):
            self.add(f"df[{q(name)}] = {value}")
        else:
            self.add(f"df.insert(df.columns.get_loc({q(names[spot - 1])}) + 1, {q(name)}, {value})")
        self.columns.insert(spot, {"name": name, "type": self.out_type(name) or "", "family": ""})

    def place_all(self, new: list[tuple[str, str, str | None]], chain: bool = False) -> None:
        """Several (name, value, after); every value is worked out from the frame as it was before
        the step, so values that read a column another one replaces are worked out first. `chain`:
        the new columns stand one after the other after the first one's `after` (_with_new)."""
        if chain and new:
            fresh = [name for name, _, _ in new if self.find(name) is None]
            new = [(name, value, new[0][2] if name not in fresh or fresh.index(name) == 0 else fresh[fresh.index(name) - 1]) for name, value, _ in new]
        replaced = {norm(name) for name, _, _ in new if self.find(name) is not None}
        reads_replaced = any(
            any(f"df[{q(column['name'])}]" in value for column in self.columns if norm(column["name"]) in replaced)
            for _, value, _ in new
        )
        if len(new) > 1 and reads_replaced:
            self.add(f"new = {{{', '.join(f'{q(name)}: {value}' for name, value, _ in new)}}}")
            for name, _, after in new:
                self.place(name, f"new[{q(name)}]", after)
            return
        for name, value, after in new:
            self.place(name, value, after)

    def typed(self, value: str, name: str, natural: str | None) -> str:
        """`value` cast to the engine's type for the column `name` when pandas gives another
        (`natural`: the DuckDB type pandas gives, None when unknown)."""
        wanted = self.out_type(name)
        if wanted is None or wanted == natural:
            return value
        return f"{_wrap(value)}.astype({dtype(wanted)})"

    def code(self, said: str, result: str = "df") -> str:
        from app import codegen_tidy  # the operation first, its helpers after it (agent codetidy, SPEC 46)

        return codegen_tidy.cell("def node(df):", said, self.imports, self.helpers, [*self.lines, f"return {result}"])


def _wrap(value: str) -> str:
    """`value` in brackets when a method call after it would bind to only a part of it."""
    depth, quote = 0, ""
    for char in value:
        if quote:
            quote = "" if char == quote else quote
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif depth == 0 and char in " +-*/%<>=&|~":
            return f"({value})"
    return value


def col(name: str, frame: str = "df") -> str:
    return f"{frame}[{q(name)}]"


# ---------------------------------------------------------------- values the way the engine reads them


def present(column: dict, frame: str = "df") -> str:
    """A column's values with blank text read as no value (ops_base.present)."""
    ref = col(column["name"], frame)
    if column["family"] == "text":
        return f"{ref}.mask({ref}.str.strip({_WS}) == \"\")"
    return ref


def blank(column: dict, frame: str = "df") -> str:
    """True where the cell is blank: no value, or text of only white space."""
    ref = col(column["name"], frame)
    if column["family"] == "text":
        return f"({ref}.isna() | ({ref}.str.strip({_WS}) == \"\"))"
    return f"{ref}.isna()"


def as_text(column: dict, cell: Cell, frame: str = "df") -> str:
    """A column as the text DuckDB writes for it (CAST ... AS VARCHAR)."""
    ref = col(column["name"], frame)
    family = column["family"]
    if family == "text":
        return ref
    if family == "datetime":
        cell.helper(_MOMENT_TEXT)
        return f"moment_text({ref})"
    if family == "bool":
        return f'{ref}.map({{True: "true", False: "false"}}).astype("string[pyarrow]")'
    if family in ("int", "date") or column["type"].startswith("DECIMAL"):
        return f'{ref}.astype("string[pyarrow]")'
    if column["type"] == "DOUBLE":  # the shortest text that reads back as the same number: 2.5, 3.0, 1e-05, 1e+20 (agent codetidy)
        return f'{ref}.map(repr, na_action="ignore").astype("string[pyarrow]")'
    if family == "decimal":
        cell.helper(_DOUBLE_TEXT)
        return f"double_text({ref})"
    raise NoPandas(f'"{column["name"]}" holds values that have no plain text form in pandas.')


_MOMENT_TEXT = '''def moment_text(moments):
    """Date-times written as DuckDB writes them: 2026-03-16 23:10:23, and 23:10:23.5 for half a second."""
    return moments.map(lambda t: t.isoformat(sep=" ").rstrip("0").rstrip(".") if t.microsecond else t.isoformat(sep=" "), na_action="ignore").astype("string[pyarrow]")'''


_DOUBLE_TEXT = '''def double_text(numbers):
    """Numbers written as DuckDB writes a DOUBLE: 2.5, 3.0, 1e-05, 1e+20."""
    return numbers.map(lambda x: repr(float(x)), na_action="ignore").astype("string[pyarrow]")'''


def literal(value: Any, family: str, name: str, cell: Cell) -> str:
    """A filter value as a Python literal of the column's family (filters._literal)."""
    from app import filters

    sql = filters._literal(value, family, name)  # also refuses what the engine refuses
    if family == "text":
        return q("true" if value is True else "false" if value is False else say(value) if isinstance(value, float) else str(value))
    if family in ("int", "decimal"):
        number = float(sql) if any(mark in sql for mark in ".eE") else int(sql)
        return py(number)
    if family == "bool":
        return "True" if sql.upper() == "TRUE" else "False"
    stamp = sql.split("'")[1]
    if family == "date" and sql.startswith("DATE"):
        day = _dt.date.fromisoformat(stamp)
        cell.need("import datetime")
        return f"datetime.date({day.year}, {day.month}, {day.day})"
    return f"pd.Timestamp({q(stamp)})"


# ---------------------------------------------------------------- the filter model as a mask


def mask(model: Any, columns: list[dict], cell: Cell, frame: str = "df") -> str:
    """A filter (SPEC 2.1) as a pandas expression that is True or False for every row, never NA."""
    if not isinstance(model, dict):
        raise UserError("That filter is not in a form Auger understands.")
    for key, joiner, nothing in (("all", " & ", "True"), ("any", " | ", "False")):
        if key in model:
            parts = [mask(part, columns, cell, frame) for part in model[key] or [] if part is not None]
            if not parts:
                return f"pd.Series({nothing}, index={frame}.index)"
            return parts[0] if len(parts) == 1 else joiner.join(_wrap(part) if not part.startswith("(") else part for part in parts)
    if "not" in model:
        return f"~{_wrap(mask(model['not'], columns, cell, frame))}"
    if "sql" in model:
        code, helpers = condition(str(model["sql"]), columns, cell.recipe, frame)
        for text in helpers:
            cell.helper(text)
        return code
    return _cond(model, columns, cell, frame)


def _cond(cond: dict, columns: list[dict], cell: Cell, frame: str) -> str:
    from app import filters

    name, op, value = cond.get("col"), cond.get("op"), cond.get("value")
    column = find_column(columns, name)
    if column is None or op not in filters.OPS:
        filters.compile_filter(cond, columns)  # the engine's own refusal
    if cond.get("grain") or cond.get("bins"):
        raise NoPandas("A filter on date parts or bins has no pandas form yet.")
    family = column["family"]
    ref = col(column["name"], frame)
    if family == "other":
        raise NoPandas(f'A filter on "{column["name"]}" (nested values) has no pandas form.')
    if cond.get("value_col") is not None:
        return _against(cond, column, columns, cell, frame)
    if op in ("is_blank", "not_blank"):
        found = blank(column, frame)
        return found if op == "is_blank" else f"~{found}"
    if op in ("=", "!="):
        if filters._is_blank(value):
            found = blank(column, frame)
            return found if op == "=" else f"~{found}"
        typed = literal(value, family, name, cell)
        return f"{ref}.eq({typed}).fillna(False)" if op == "=" else f"{ref}.ne({typed}).fillna(True)"
    if op in ("in", "not_in"):
        exact = [literal(item, family, name, cell) for item in value if not filters._is_blank(item)]
        tests = [f"{ref}.isin([{', '.join(exact)}])"] if exact else []
        if len(exact) < len(value):
            tests.append(blank(column, frame))
        found = " | ".join(tests) if tests else f"pd.Series(False, index={frame}.index)"
        if op == "in":
            return found
        return f"~({found})" if len(tests) > 1 else f"~{found}"
    ordered = present(column, frame) if family == "text" else ref
    if op == "between":
        bounds = [(sign, literal(bound, family, name, cell)) for sign, bound in zip(("ge", "le"), value) if not filters._is_blank(bound)]
        if not bounds:
            return f"pd.Series(True, index={frame}.index)"
        if len(bounds) == 2:
            return f"{_wrap(ordered)}.between({bounds[0][1]}, {bounds[1][1]}).fillna(False)"
        return f"{_wrap(ordered)}.{bounds[0][0]}({bounds[0][1]}).fillna(False)"
    if op in filters.TEXT_OPS or op == "matches":
        filters.compile_filter(cond, columns)  # refuses an empty text or a bad pattern
        text = as_text(column, cell, frame)
        if op == "matches":
            return f"{_wrap(text)}.str.contains({q(str(value))}, regex=True).fillna(False)"
        call = {"contains": "contains", "not_contains": "contains", "starts_with": "startswith", "ends_with": "endswith"}[op]
        extra = ", regex=False" if call == "contains" else ""
        found = f"{_wrap(text)}.str.lower().str.{call}({q(str(value).lower())}{extra}).fillna(False)"
        return f"~{found}" if op == "not_contains" else found
    if filters._is_blank(value):
        filters.compile_filter(cond, columns)
    method = {">": "gt", ">=": "ge", "<": "lt", "<=": "le"}[op]
    return f"{_wrap(ordered)}.{method}({literal(value, family, name, cell)}).fillna(False)"


def _against(cond: dict, column: dict, columns: list[dict], cell: Cell, frame: str) -> str:
    from app import filters

    other = find_column(columns, cond["value_col"])
    filters.compile_filter(cond, columns)  # the engine's refusals: a missing column, two kinds
    if other["family"] == "other":
        raise NoPandas(f'A filter on "{other["name"]}" (nested values) has no pandas form.')
    op = cond["op"]
    left = present(column, frame) if column["family"] == "text" else col(column["name"], frame)
    right = present(other, frame) if other["family"] == "text" else col(other["name"], frame)
    if op in ("=", "!="):
        same = f"({_wrap(left)}.eq({right}).fillna(False) | ({_wrap(left)}.isna() & {_wrap(right)}.isna()))"
        return same if op == "=" else f"~{same}"
    method = {">": "gt", ">=": "ge", "<": "lt", "<=": "le"}[op]
    return f"{_wrap(left)}.{method}({right}).fillna(False)"


# ---------------------------------------------------------------- sorting the way the engine sorts


_SORT_KEY = '''def sort_key(column):
    """How Auger sorts: text case-insensitive, with text of only spaces among the blanks."""
    if column.dtype == "string[pyarrow]":
        return column.mask(column.str.strip(" \\t\\n\\r\\xa0") == "").str.lower()
    return column'''


def sort_call(by: list[dict], ctx: StepCtx, cell: Cell, frame: str = "df") -> str:
    """`frame.sort_values(...)` for [{"col", "dir"}] as ops_base.sort_keys orders: text ignoring
    case, blanks last, ties in the order the rows have."""
    from app.ops_base import sort_keys

    sort_keys(by, ctx)  # the engine's refusals
    columns = [ctx.col(item.get("col")) for item in by]
    names = [column["name"] for column in columns]
    if len(set(names)) != len(names):
        keep = list(dict.fromkeys(names))  # a column sorted twice: the first time decides
        by = [next(item for item in by if ctx.col(item.get("col"))["name"] == name) for name in keep]
        names = keep
        columns = [ctx.col(name) for name in names]
    rising = [item.get("dir", "asc") != "desc" for item in by]
    key = ""
    if any(column["family"] == "text" for column in columns):
        cell.helper(_SORT_KEY)
        key = ", key=sort_key"
    listed = q(names[0]) if len(names) == 1 else py(names)
    ascending = "" if all(rising) else f", ascending={py(rising[0] if len(rising) == 1 else rising)}"
    return f'{frame}.sort_values({listed}{ascending}{key}, na_position="last", kind="stable")'


# ---------------------------------------------------------------- groups


def group_keys(p: dict, ctx: StepCtx, frame: str = "df") -> list[str]:
    """The `by` columns of a step as groupby keys: blank text is one group with the blanks."""
    if not p.get("by"):
        return []
    return [present(ctx.col(name), frame) for name in _strings(p["by"], "column")]


def grouped(keys: list[str], frame: str = "df") -> str:
    """`frame.groupby(...)` that keeps blank keys as a group of their own, in the order the rows have."""
    plain = all(re.fullmatch(rf'{frame}\["(?:[^"\\]|\\.)*"\]', key) for key in keys)
    if plain:
        listed = ", ".join(key[len(frame) + 1 : -1] for key in keys)
        listed = listed if len(keys) == 1 else f"[{listed}]"
    else:
        listed = keys[0] if len(keys) == 1 else f"[{', '.join(keys)}]"
    return f"{frame}.groupby({listed}, dropna=False, sort=False)"


# ---------------------------------------------------------------- the steps of app/steps.py

Emit = Callable[[dict, StepCtx, Cell], "str | None"]
_EMIT: dict[str, Emit] = {}


def emits(*ops: str) -> Callable[[Emit], Emit]:
    def register(fn: Emit) -> Emit:
        for op in ops:
            _EMIT[op] = fn
        return fn

    return register


@emits("rename")
def _rename(p: dict, ctx: StepCtx, cell: Cell) -> str:
    return f"df.rename(columns={py(steps.renames(p, ctx))})"


@emits("drop_columns")
def _drop_columns(p: dict, ctx: StepCtx, cell: Cell) -> str:
    gone = list(dict.fromkeys(ctx.col(name)["name"] for name in _strings(p.get("cols"), "column")))
    return f"df.drop(columns={py(gone)})"


@emits("keep_columns")
def _keep_columns(p: dict, ctx: StepCtx, cell: Cell) -> str:
    kept = {ctx.col(name)["name"] for name in _strings(p.get("cols"), "column")}
    return f"df[{py([c['name'] for c in ctx.columns if c['name'] in kept])}]"


@emits("reorder_columns")
def _reorder_columns(p: dict, ctx: StepCtx, cell: Cell) -> str:
    first = list(dict.fromkeys(ctx.col(name)["name"] for name in _strings(p.get("order"), "column")))
    cell.add(f"first = {py(first)}")
    return "df[first + [name for name in df.columns if name not in first]]"


@emits("delete_rows")
def _delete_rows(p: dict, ctx: StepCtx, cell: Cell) -> str:
    rids = steps._rids(p)
    if not rids:
        return "df"
    return f'df.drop(index={py(rids)}, errors="ignore")  # rows are named by their identity, the index'


@emits("filter")
def _filter(p: dict, ctx: StepCtx, cell: Cell) -> str:
    found = mask(p.get("where"), ctx.columns, cell)
    if p.get("mode", "keep") == "remove":
        return f"df[~{_wrap(found)}]" if not found.startswith("~") else f"df[{found[1:]}]"
    return f"df[{found}]"


@emits("dedupe")
def _dedupe(p: dict, ctx: StepCtx, cell: Cell) -> str:
    keys = ctx.columns if p.get("keys") is None else [ctx.col(name) for name in _strings(p["keys"], "column")]
    keep = p.get("keep", "first")
    subset = "" if p.get("keys") is None else f"subset={py([column['name'] for column in keys])}, "
    if keep in ("repeats", "singles"):
        return f"df[{'' if keep == 'repeats' else '~'}df.duplicated({subset}keep=False)]"
    if p.get("order"):
        cell.add(f"walked = {sort_call(p['order'], ctx, cell)}")
        cell.add(f"kept = walked.drop_duplicates({subset}keep={q(keep)}).index")
        return "df[df.index.isin(kept)]"
    return f"df.drop_duplicates({subset}keep={q(keep)})"


@emits("sort")
def _sort(p: dict, ctx: StepCtx, cell: Cell) -> str:
    return sort_call(p.get("by"), ctx, cell)


@emits("set_types")
def _set_types(p: dict, ctx: StepCtx, cell: Cell) -> str | None:
    from app import codegen_pandas_cast

    return codegen_pandas_cast.set_types(p, ctx, cell)


@emits("split")
def _split(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ctx.col(p.get("col"))
    mode = p.get("mode", "text")
    into = [check_new_name(name) for name in _strings(p.get("into"), "name for the new columns")]
    text = as_text(column, cell)
    n = len(into)
    if mode == "text":
        cell.add(f"parts = {_wrap(text)}.str.split({q(p['by'])}, n={n - 1}, regex=False, expand=True)")
    elif mode == "pattern":
        cell.add(f"parts = {_wrap(text)}.str.split({q(p['pattern'])}, n={n - 1}, regex=True, expand=True)")
    else:
        width = int(p["width"])
        cell.add(f"pieces = {_wrap(text)}.str.findall(r\"(?s).{{1,{width}}}\")")
        cell.add(f'parts = pd.DataFrame({{i: pieces.str[i] for i in range({n - 1})}} | {{{n - 1}: pieces.str[{n - 1}:].str.join("")}}, index=df.index)')
    cell.add(f"parts = parts.reindex(columns=range({n})).replace(\"\", None)")
    new = [(name, f'parts[{i}].astype("string[pyarrow]")', column["name"]) for i, name in enumerate(into)]
    cell.place_all(new, chain=True)
    return "df"


@emits("merge_columns")
def _merge_columns(p: dict, ctx: StepCtx, cell: Cell) -> str:
    columns = [ctx.col(name) for name in _strings(p.get("cols"), "column")]
    sep, name = p.get("sep", " "), check_new_name(p.get("name"))
    pieces = [f"{_wrap(as_text(column, cell))}.mask({blank(column)})" if column["family"] == "text" else as_text(column, cell) for column in columns]
    cell.add(f"pieces = pd.concat([{', '.join(pieces)}], axis=1)")
    cell.add(f"joined = pieces.apply(lambda row: {q(sep)}.join(row.dropna()), axis=1)")
    cell.place(name, 'joined.replace("", None).astype("string[pyarrow]")', columns[-1]["name"])
    return "df"


@emits("formula")
def _formula_step(p: dict, ctx: StepCtx, cell: Cell) -> str:
    new = []
    if p.get("to", "one") == "each":
        suffix = p.get("suffix")
        columns = ctx.columns if p.get("cols") is None else [ctx.col(name) for name in _strings(p["cols"], "column")]
        for column in columns:
            name = check_new_name(column["name"] + suffix) if suffix else column["name"]
            new.append((name, _value(steps._for_column(p.get("expr"), column["name"]), name, ctx, cell), column["name"]))
        cell.place_all(new)
        return "df"
    name = check_new_name(p.get("name"))
    after = ctx.col(p["after"])["name"] if p.get("after") else None
    new.append((name, _value(p.get("expr"), name, ctx, cell), after))
    for item in p.get("more") or []:
        extra = check_new_name(item.get("name"))
        new.append((extra, _value(item.get("expr"), extra, ctx, cell), after))
    cell.place_all(new, chain=True)  # the engine puts them one after the other, after `after` or at the end
    return "df"


def _value(typed: Any, name: str, ctx: StepCtx, cell: Cell) -> str:
    """A typed formula as pandas; a bare NULL keeps the column's type (a new one is text)."""
    if steps._blanks(typed):
        there = find_column(ctx.columns, name)
        return f"pd.Series(None, index=df.index, dtype={dtype(there['type'] if there else 'VARCHAR')})"
    code, helpers = formula(str(typed), ctx.columns, cell.recipe)
    for text in helpers:
        cell.helper(text)
    return code


@emits("edit_cells")
def _edit_cells(p: dict, ctx: StepCtx, cell: Cell) -> str:
    by_column: dict[str, dict[str, Any]] = {}
    for edit in steps._edits(p):
        by_column.setdefault(ctx.col(edit["col"])["name"], {})[str(edit["rid"])] = edit["value"]
    cell.add("rows = df.index")
    for name, edits in by_column.items():
        column = ctx.col(name)
        typed = {rid: _cell_value(value, column) for rid, value in edits.items()}
        typed = {rid: value for rid, value in typed.items() if value is not _SKIP}
        if not typed:
            continue
        cell.add(f"edits = pd.Series({py_values(typed)}, dtype={dtype(column['type'])})")
        cell.add(f"edits = edits[edits.index.isin(rows)]  # a row that is gone keeps nothing")
        cell.add(f"df.loc[edits.index, {q(name)}] = edits")
    return "df"


_SKIP = object()


def _cell_value(value: Any, column: dict) -> Any:
    """A typed cell as a Python value of the column's type; _SKIP when it no longer fits."""
    text = steps._cell_text(value)
    if text is None:
        return None
    if column["family"] == "text":
        return text
    try:
        with duckdb.connect() as con:
            found = con.execute(f"SELECT TRY_CAST(? AS {column['type']})", [text]).fetchone()[0]
    except duckdb.Error:
        return _SKIP
    return _SKIP if found is None else found


def py_values(values: dict) -> str:
    """{key: value} with dates, times and decimals written as Python."""
    import decimal

    parts = []
    for key, value in values.items():
        if isinstance(value, _dt.datetime):
            written = f"pd.Timestamp({q(value.isoformat(sep=' '))})"
        elif isinstance(value, _dt.date):
            written = f"pd.Timestamp({q(value.isoformat())}).date()"
        elif isinstance(value, decimal.Decimal):
            written = f"decimal.Decimal({q(str(value))})"
        else:
            written = py(value)
        parts.append(f"{py(key)}: {written}")
    return "{" + ", ".join(parts) + "}"


@emits("replace")
def _replace(p: dict, ctx: StepCtx, cell: Cell) -> str:
    find, to = p["find"], p.get("with")
    mode = p.get("mode", "exact")
    exact_case = bool(p.get("case_sensitive"))
    columns = steps._text_columns(ctx, p.get("cols"), "searched")
    if mode == "chars":
        call = f".str.translate(str.maketrans({q(find)}, {q(to or '')}))" if to else f".str.translate(str.maketrans(\"\", \"\", {q(find)}))"
        change = lambda ref: f"{ref}{call}"  # noqa: E731
    elif mode == "exact":
        if exact_case:
            change = lambda ref: f"{ref}.mask({ref}.eq({q(find)}).fillna(False), {py(to)})"  # noqa: E731
        else:
            change = lambda ref: f"{ref}.mask({ref}.str.lower().eq({q(find.lower())}).fillna(False), {py(to)})"  # noqa: E731
    elif mode == "contains" and exact_case:
        change = lambda ref: f"{ref}.str.replace({q(find)}, {q(to or '')}, regex=False)"  # noqa: E731
    elif mode == "contains":
        cell.need("import re")
        change = lambda ref: f"{ref}.str.replace(re.escape({q(find)}), {q((to or '').replace(chr(92), chr(92) * 2))}, flags=re.IGNORECASE, regex=True)"  # noqa: E731
    else:
        flags = "" if exact_case else ", flags=re.IGNORECASE"
        if not exact_case:
            cell.need("import re")
        change = lambda ref: f"{ref}.str.replace({q(find)}, {q(_backrefs(to or ''))}{flags}, regex=True)"  # noqa: E731
    _each(cell, [column["name"] for column in columns], change)
    return "df"


def _backrefs(text: str) -> str:
    r"""A DuckDB replacement (\1 for a bracketed part, \0 for the match) as Python's re writes it."""
    return re.sub(r"\\(\d)", lambda found: r"\g<" + found[1] + ">", text)


def _each(cell: Cell, names: list[str], change: Callable[[str], str]) -> None:
    """The same change for each named column, in place."""
    if len(names) == 1:
        cell.add(f"df[{q(names[0])}] = {change(col(names[0]))}")
        return
    cell.add(f"for name in {py(names)}:")
    cell.add(f"{_IN}df[name] = {change('df[name]')}")


@emits("map_values")
def _map_values(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column, mapping = ctx.col(p.get("col")), p.get("map")
    ref = col(column["name"])
    family = column["family"]
    if family == "other":
        raise NoPandas(f'Map values on "{column["name"]}" (nested values) has no pandas form.')
    changes, blank_to = {}, _SKIP
    for old, new in mapping.items():
        value = _cell_value(new, column) if new is not None and new != "" else None
        if value is _SKIP:  # the engine refuses a value that does not fit
            steps.compile_step({"op": "map_values", "params": p}, ctx)
        if not old.strip():
            if blank_to is _SKIP:
                blank_to = value
            continue
        key = old if family == "text" else _cell_value(old, column)
        if key is _SKIP or key is None or key in changes:
            continue  # a value of another kind matches no cell; the first of two that are the same wins
        changes[key] = value
    if changes:
        cell.add(f"changes = {py_values(changes)}")
        cell.add(f"df[{q(column['name'])}] = {ref}.map(changes).where({ref}.isin(changes.keys()), {ref}).astype({dtype(column['type'])})")
    if blank_to is not _SKIP:
        cell.add(f"df.loc[{blank(column)}, {q(column['name'])}] = {py(blank_to) if not isinstance(blank_to, (_dt.date, float)) else py_values({0: blank_to})[4:-1]}")
    return "df"


_TEXT_CALLS = {
    "trim": lambda ref: f".str.strip({_WS})",
    "upper": lambda ref: ".str.upper()",
    "lower": lambda ref: ".str.lower()",
    "accents": None,
}


@emits("text")
def _text_step(p: dict, ctx: StepCtx, cell: Cell) -> str:
    fn = p.get("fn", "trim")
    columns = steps._text_columns(ctx, p.get("cols"), "changed this way")
    names = [column["name"] for column in columns]
    if fn == "trim":
        change = lambda ref: f"{ref}.str.strip({_WS})"  # noqa: E731
    elif fn in ("upper", "lower"):
        change = lambda ref: f"{ref}.str.{fn}()"  # noqa: E731
    elif fn == "title":  # every word that a space starts: its first letter up, the rest down
        change = lambda ref: f'{ref}.str.lower().str.split(" ").map(lambda words: " ".join(w[:1].upper() + w[1:] for w in words), na_action="ignore").astype("string[pyarrow]")'  # noqa: E731
    elif fn == "sentence":
        change = lambda ref: f"({ref}.str[:1].str.upper() + {ref}.str[1:].str.lower())"  # noqa: E731
    elif fn == "blank":
        cell.add(f"white = {q(steps.typeparse.WHITE)}")
        change = lambda ref: f'{ref}.mask({ref}.str.strip(white) == "")'  # noqa: E731
    elif fn == "accents":
        cell.need("import unicodedata")
        change = lambda ref: f'{ref}.map(lambda text: "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)), na_action="ignore").astype("string[pyarrow]")'  # noqa: E731
    else:  # clean: white space cut off both ends, zero-width spaces out, every run of spaces one space
        cell.add(f"white = {q(steps.typeparse.WHITE)}")
        cell.add(f"widthless = {q(steps._WIDTHLESS)}")
        cell.add(f"spaces = {q('[' + chr(92) + 's' + ''.join(c for c in steps._WIDE if c not in ' ' + chr(9) + chr(10) + chr(13)) + ']+')}")
        change = lambda ref: f'{ref}.str.strip(white).str.translate(str.maketrans("", "", widthless)).str.replace(spaces, " ", regex=True)'  # noqa: E731
    _each(cell, names, change)
    return "df"


@emits("fill")
def _fill(p: dict, ctx: StepCtx, cell: Cell) -> str:
    columns = targets(p, ctx)
    mode = p.get("mode", "value")
    keys = group_keys(p, ctx)
    for column in columns:
        name = column["name"]
        ref, gone = col(name), blank(column)
        if mode == "value":
            value = _cell_value(p.get("value"), column)
            if value is None or value is _SKIP:
                steps.compile_step({"op": "fill", "params": p}, ctx)  # the engine's refusal
                raise NoPandas("This value does not fit the column.")
            written = py_values({0: value})[4:-1]
            if column["family"] == "text":
                cell.add(f"df[{q(name)}] = {ref}.mask({gone}, {written})")
            else:
                cell.add(f"df[{q(name)}] = {ref}.fillna({written})")
            continue
        filled = present(column)
        if mode in ("down", "up"):
            how = "ffill" if mode == "down" else "bfill"
            source = f"{_wrap(filled)}.{how}()" if not keys else f"{_wrap(filled)}.groupby({_keys(keys)}, dropna=False).{how}()"
        elif mode in ("avg", "median"):
            if column["family"] not in ("int", "decimal"):
                steps.compile_step({"op": "fill", "params": p}, ctx)
            fn = "mean" if mode == "avg" else "median"
            source = f"{ref}.{fn}()" if not keys else f"{ref}.groupby({_keys(keys)}, dropna=False).transform({q(fn)})"
            source = cell.typed(source, name, None) if keys else source
        else:  # the most common value; of equally common ones the smallest
            cell.helper(_MODE)
            source = f"most_common({filled})" if not keys else f"{_wrap(filled)}.groupby({_keys(keys)}, dropna=False).transform(most_common)"
        if column["family"] == "text":
            cell.add(f"df[{q(name)}] = {ref}.mask({gone}, {source})")
        elif (cell.out_type(name) or column["type"]) != column["type"]:  # a mean or median makes whole numbers decimal
            cell.add(f"df[{q(name)}] = {ref}.astype({dtype(cell.out_type(name))}).fillna({source})")
        else:
            cell.add(f"df[{q(name)}] = {ref}.fillna({source})")
    return "df"


_MODE ='''def most_common(values):
    """The value found most often; of equally common ones the smallest."""
    counts = values.value_counts()
    return counts[counts == counts.max()].index.min() if len(counts) else None'''


def _keys(keys: list[str]) -> str:
    return keys[0] if len(keys) == 1 else f"[{', '.join(keys)}]"


@emits("update")
def _update(p: dict, ctx: StepCtx, cell: Cell) -> str:
    where = p.get("where")
    if where is not None:
        cell.add(f"rows = {mask(where, ctx.columns, cell)}")
    values = []
    for item in p["set"]:
        column = ctx.col(item.get("col"))
        values.append((column, _value(item.get("expr"), column["name"], ctx, cell)))
    names = [column["name"] for column, _ in values]
    reads = any(f"df[{q(name)}]" in value for _, value in values for name in names) and len(values) > 1
    if reads:  # every new value is worked out from the row as it was before the update
        listed = ", ".join(f"{q(column['name'])}: {value}" for column, value in values)
        cell.add(f"new = {{{listed}}}")
        values = [(column, f"new[{q(column['name'])}]") for column, _ in values]
    for column, value in values:
        name = column["name"]
        typed = f"{_wrap(value)}.astype({dtype(column['type'])})" if not value.startswith("pd.Series(None") else value
        if where is None:
            cell.add(f"df[{q(name)}] = {typed}")
        else:
            cell.add(f"df[{q(name)}] = {_wrap(typed)}.where(rows, {col(name)})")
    return "df"


# ---------------------------------------------------------------- the step as a whole


def _load() -> None:
    """The emitters of the other modules register on import."""
    from app import codegen_pandas_dates, codegen_pandas_more, codegen_pandas_rows, codegen_pandas_text, codegen_pandas_units, codegen_pandas_values  # noqa: F401


def step_pandas(step: dict, columns: list[dict], table: str, recipe: dict | None = None) -> tuple[str, str]:
    """(the pandas code of one step, "pandas" | "none"); UserError when the step does not fit."""
    from app import codegen

    op, params = step.get("op"), step.get("params") or {}
    ctx = StepCtx("df", columns, table)
    select = steps.compile_step(step, ctx)  # refuses settings that do not fit, as the engine does
    kinds = {key: by_kind(value, ctx) for key, value in params.items() if is_kinds(value)}
    said = "# " + " ".join(codegen.origin(step).split())
    _load()
    emit = _EMIT.get(op)
    try:
        if emit is None:
            raise NoPandas("It has no pandas form yet.")
        cell = Cell(columns, recipe, described(select, columns))
        result = emit({**params, **kinds}, ctx, cell)
        return cell.code(said, result or "df"), "pandas"
    except NoPandas as exc:
        label = steps.describe(step).split(":")[0] if op not in steps.OPS else _label(op)
        why = f"{label} has no pandas form here: {exc.sentence()}"
        return f"def node(df):\n{_IN}{said}\n{_IN}raise NotImplementedError({q(why)})\n", "none"


def _label(op: str) -> str:
    from app import catalog

    return catalog.step(op)["label"]
