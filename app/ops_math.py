"""Steps that work a value out for the row itself: arithmetic, random numbers, if / else (SPEC 17.3).

    math      a number column plus, minus, times, divided by ... a typed number or another column;
              square root, logs, powers, sign; or a change of units (km to miles, kg to lb, C to F ...)
    random    a random number per row: 0 to 1, a whole number in a range, or along a bell curve.
              The same row gets the same number every time, for a seed
    if_else   the first condition that holds gives the row its value, for any number of conditions;
              a value is typed, or taken from a column, or worked out by a formula

Each adds a column. Where the arithmetic has no answer (a division by 0, the root or the log of a
negative number, a number too large to hold) the cell is blank, never an error.
"""

from __future__ import annotations

import math
from typing import Any

from app.config import limit_said, limits
from app.errors import UserError
from app.filters import compile_filter, describe_filter
from app.ops_base import StepCtx, _choice, _op, _with_new, _words, amount, new_name, number_column, whole
from app.sqlutil import RID, check_expression, check_new_name, lit, parse_cell, qi, say, shorten

_NUMBERS = ("int", "decimal")
_DATES = ("date", "datetime")


def _as(p: dict) -> str:
    return f" as {p['name']}" if p.get("name") else ""


# ---------------------------------------------------------------- arithmetic

# {fn: (SQL over x and y, the word in the made-up name, the sentence, whether a second number is used)}
_MATH = {
    "plus": ("TRY({x} + {y})", "plus", "Arithmetic: {col} + {y}", True),
    "minus": ("TRY({x} - {y})", "minus", "Arithmetic: {col} - {y}", True),
    "times": ("TRY({x} * {y})", "times", "Arithmetic: {col} * {y}", True),
    "divide": ("{dx} / nullif({y}, 0)", "divided", "Arithmetic: {col} / {y}", True),
    "remainder": ("{x} % nullif({y}, 0)", "remainder", "Arithmetic: {col} mod {y}", True),
    "power": ("pow({dx}, {y})", "power", "Arithmetic: {col} ^ {y}", True),
    "sqrt": ("CASE WHEN {x} >= 0 THEN sqrt({dx}) END", "root", "Square root of {col}", False),
    "ln": ("CASE WHEN {x} > 0 THEN ln({dx}) END", "log", "Natural log of {col}", False),
    "log10": ("CASE WHEN {x} > 0 THEN log10({dx}) END", "log10", "Log base 10 of {col}", False),
    "exp": ("exp({dx})", "exp", "Exp of {col}", False),
    "sign": ("CAST(sign({x}) AS BIGINT)", "sign", "Sign of {col}", False),
    "negate": ("-{x}", "flipped", "Negate {col}", False),
    "convert": ("", "", "", False),
}
BINARY = tuple(fn for fn, parts in _MATH.items() if parts[3])  # the ones that take a second number
MATH_LABELS = dict(
    plus="Add", minus="Subtract", times="Multiply", divide="Divide", remainder="Modulo", power="Power", sqrt="Square root",
    ln="Natural log", log10="Log base 10", exp="Exp", sign="Sign", negate="Negate", convert="Convert units",
)  # fmt: skip
_FRAGILE = ("divide", "power", "exp")  # what can come out as "not a number" or as infinity: those cells are blank

_PAIRS = (
    ("km", "miles", 1.609344), ("m", "feet", 0.3048), ("cm", "inches", 2.54), ("kg", "lb", 0.45359237),
    ("g", "oz", 28.349523125), ("litres", "US gallons", 3.785411784), ("minutes", "hours", 60), ("hours", "days", 24),
    ("seconds", "minutes", 60), ("radians", "degrees", math.pi / 180),
)  # fmt: skip  (a, b, how many a one b is): the exact definitions


def _key(unit: str) -> str:
    return unit.lower().replace(" ", "_").replace("°", "")


def _conversions() -> dict[str, tuple[str, str, str]]:
    """{key: (from, to, SQL over x)}: every pair both ways, then the two that are not a factor."""
    found = {}
    for a, b, per in _PAIRS:
        found[f"{_key(a)}_{_key(b)}"] = (a, b, f"{{x}} / {float(per)!r}")
        found[f"{_key(b)}_{_key(a)}"] = (b, a, f"{{x}} * {float(per)!r}")
    found["c_f"] = ("°C", "°F", "{x} * 9.0 / 5.0 + 32.0")
    found["f_c"] = ("°F", "°C", "({x} - 32.0) * 5.0 / 9.0")
    return found


CONVERSIONS = _conversions()


@_op("math")
def _math(p: dict, ctx: StepCtx) -> str:
    """Whole numbers stay whole under plus, minus and times with a whole number. A remainder has
    the sign of the number that is divided."""
    column = number_column(ctx, p.get("col"))
    fn = _choice(p, "fn", tuple(_MATH), "plus")
    units = _choice(p, "units", tuple(CONVERSIONS), "km_miles")
    ref = qi(column["name"])
    dx = f"CAST({ref} AS DOUBLE)"
    if fn == "convert":
        _, unit_to, sql = CONVERSIONS[units]
        return _with_new(ctx, [(f"({sql.format(x=dx)}) + 0", new_name(p, ctx, f"{column['name']}_{_key(unit_to)}"))], after=column["name"])
    sql, word, _, takes_y = _MATH[fn]
    y = ""
    if takes_y and _choice(p, "with", ("number", "column"), "number") == "number":
        n = amount(p, "n", "the number")
        y = lit(n) if isinstance(n, int) else f"CAST({lit(n)} AS DOUBLE)"
    elif takes_y:
        y = qi(number_column(ctx, p.get("other"))["name"])
    value = sql.format(x=ref, dx=dx, y=y)
    if fn in _FRAGILE:
        value = f"CASE WHEN isfinite({value}) THEN {value} END"
    value = f"({value}) + 0"  # 0 times a negative number is "-0" to the database: adding 0 makes it 0
    return _with_new(ctx, [(value, new_name(p, ctx, f"{column['name']}_{word}"))], after=column["name"])


@_words("math")
def _say_math(p: dict) -> str:
    fn = p.get("fn", "plus")
    if fn == "convert":
        unit_from, unit_to, _ = CONVERSIONS[p.get("units", "km_miles")]
        return f"Convert {p['col']} from {unit_from} to {unit_to}{_as(p)}"
    y = p.get("other") if p.get("with") == "column" else p.get("n")
    return _MATH[fn][2].format(col=p["col"], y=y) + _as(p)


# ---------------------------------------------------------------- random numbers

_SLOTS = 2**52  # how many different numbers there are between 0 and 1


def _draw(seed: int, salt: str = "") -> str:
    """A whole number from 0 to 2^52 - 1 that depends only on the row's identity and the seed."""
    return f"CAST('0x' || substr(md5({RID} || {lit(f':{seed}{salt}')}), 1, 13) AS UBIGINT)"


@_op("random")
def _random(p: dict, ctx: StepCtx) -> str:
    """Made from the row's identity and the seed, so a row keeps its number whatever is sorted,
    filtered or added around it; another seed gives other numbers. 0 to 1: from 0 up to, not
    including, 1. A whole number: every number from low to high equally likely. Bell curve: around
    `mean`, two thirds of the rows within one `spread` of it."""
    how = _choice(p, "how", ("unit", "whole", "bell"), "unit")
    seed = whole(p, "seed", "the seed", 1, low=0)
    if p.get("name") is not None and not isinstance(p["name"], str):
        raise UserError("Give the column a name.")
    if how == "unit":
        value = f"{_draw(seed)} / {float(_SLOTS)!r}"
    elif how == "whole":
        low, high = whole(p, "low", "the lowest number", 1, low=-(10**15)), whole(p, "high", "the highest number", 100, low=-(10**15))
        if high < low:
            raise UserError("The highest number is below the lowest.")
        if high > 10**15:
            raise UserError("The highest number is too large.")
        value = f"{low} + CAST(floor({_draw(seed)} / {float(_SLOTS)!r} * {high - low + 1}) AS BIGINT)"
    else:
        mean, spread = amount(p, "mean", "the average", 0), amount(p, "spread", "the spread", 1)
        if spread < 0:
            raise UserError("The spread cannot be below 0.")
        first, second = f"({_draw(seed, ':a')} + 1) / {float(_SLOTS)!r}", f"{_draw(seed, ':b')} / {float(_SLOTS)!r}"
        value = f"{float(mean)!r} + {float(spread)!r} * sqrt(-2 * ln({first})) * cos(2 * pi() * {second})"
    return _with_new(ctx, [(value, new_name(p, ctx, "random"))])


@_words("random")
def _say_random(p: dict) -> str:
    how = p.get("how", "unit")
    if how == "whole":
        return f"Random integer {p.get('low', 1)} to {p.get('high', 100)}{_as(p)}"
    if how == "bell":
        return f"Random normal, mean {p.get('mean', 0)}, std dev {p.get('spread', 1)}{_as(p)}"
    return f"Random uniform 0 to 1{_as(p)}"


# ---------------------------------------------------------------- if / else

SLOTS = (1, 2, 3)  # the conditions of an older if / else step: where1, then1 ... where3, then3
CASES_MAX = limits.CASE_WHEN_MAX  # AUGER_CASE_WHEN_MAX


def _written(value: Any) -> str | None:
    """A typed value as text; None for nothing typed."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _numeric(text: str) -> int | float | None:
    for read in (int, float):
        try:
            number = read(text.replace(",", ""))
        except ValueError:
            continue
        return number if number == number and abs(number) != float("inf") else None
    return None


def _cases(p: dict) -> tuple[list[tuple[dict, Any]], Any]:
    """([(condition, result)...], the result for all other rows). `cases` is the list; a step
    saved before there was one holds its conditions as where1, then1 ... where3, then3."""
    listed = p.get("cases")
    if listed is not None:
        if not isinstance(listed, list) or not all(isinstance(item, dict) for item in listed):
            raise UserError("The conditions cannot be read.")
        if len(listed) > CASES_MAX:
            raise UserError(f"A Case when step takes at most {limit_said('CASE_WHEN_MAX', CASES_MAX)}.")
        found = [(item.get("where"), item.get("then")) for item in listed if isinstance(item.get("where"), dict) and item.get("where")]
    else:
        found = []
        for slot in SLOTS if p.get("where1") else ():  # without its first condition such a step was never valid
            where, then = p.get(f"where{slot}"), p.get(f"then{slot}")
            if isinstance(where, dict) and where:
                found.append((where, then))
    return found, p.get("otherwise")


def _result(value: Any, ctx: StepCtx) -> tuple[str, Any]:
    """A result as (its kind, what it holds): ("value", text | None), ("col", column) or ("expr", SQL)."""
    if isinstance(value, dict):
        if set(value) == {"col"}:
            return "col", ctx.col(value["col"])
        if set(value) == {"expr"}:
            return "expr", check_expression(value["expr"])
        raise UserError("A result is a value, a column or a formula.")
    if isinstance(value, (list, tuple)):
        raise UserError("A result is a value, a column or a formula.")
    return "value", _written(value)


def _readable(text: str, family: str) -> bool:
    try:
        return parse_cell(text, family) is not None
    except UserError:
        return False


def _kind(results: list[tuple[str, Any]]) -> str:
    """What the new column holds: "number", "date", "datetime", "bool", "text" - or "" to leave it
    to the formulas. The columns picked decide; every typed value has to read as that, else text."""
    typed = [held for kind, held in results if kind == "value" and held is not None]
    families = {held["family"] for kind, held in results if kind == "col"}
    formulas = any(kind == "expr" for kind, _ in results)
    if families <= set(_NUMBERS) and all(_numeric(text) is not None for text in typed):
        return "number" if families or typed else ""
    if families and families <= set(_DATES):
        kind = "datetime" if "datetime" in families else "date"
        if all(_readable(text, kind) for text in typed):
            return kind
    if families == {"bool"} and all(_readable(text, "bool") for text in typed):
        return "bool"
    return "text" if families or typed or not formulas else ""


_SQL_OF = {"date": "DATE", "datetime": "TIMESTAMP", "bool": "BOOLEAN"}


def _result_sql(result: tuple[str, Any], kind: str, whole_numbers: bool) -> str:
    what, held = result
    if what == "value":
        if held is None:
            return "NULL"
        if kind == "number":
            return f"CAST({lit(_numeric(held))} AS {'BIGINT' if whole_numbers else 'DOUBLE'})"
        if kind in _SQL_OF:
            return f"CAST({lit(parse_cell(held, kind))} AS {_SQL_OF[kind]})"
        return lit(held)
    sql = qi(held["name"]) if what == "col" else held
    if kind == "text" and not (what == "col" and held["family"] == "text"):
        return f"CAST({sql} AS VARCHAR)"
    return sql


@_op("if_else")
def _if_else(p: dict, ctx: StepCtx) -> str:
    """The first condition that holds gives the row its value; a row where none holds gets
    `otherwise`, or a blank. The column holds numbers when every result is a number (typed, or a
    number column), dates or yes / no when the columns picked are and the typed values read as
    such, and text otherwise. With formulas only, it holds what the formulas give."""
    name = check_new_name(p.get("name"))
    found, otherwise = _cases(p)
    tests = [(compile_filter(where, ctx.columns, ctx.table), _result(then, ctx)) for where, then in found]
    tests = [(test, then) for test, then in tests if test is not None]
    if not tests:
        raise UserError("Add the first condition.")
    if tests[0][1] == ("value", None):
        raise UserError("Type the value for the first condition.")
    results = [then for _, then in tests] + [_result(otherwise, ctx)]
    kind = _kind(results)
    typed = [then for _, then in found if then is not None and not isinstance(then, dict)] + ([otherwise] if otherwise is not None and not isinstance(otherwise, dict) else [])
    if kind == "text" and typed and all(isinstance(then, bool) for then in typed) and all(what == "value" for what, _ in results):
        kind = "bool"  # true / false given as such (not as text): a yes / no column
    whole_numbers = kind == "number" and all(
        isinstance(_numeric(held), int) if what == "value" else what == "col" and held["family"] == "int"
        for what, held in results
        if held is not None
    )
    whens = " ".join(f"WHEN {test} THEN {_result_sql(then, kind, whole_numbers)}" for test, then in tests)
    return _with_new(ctx, [(f"CASE {whens} ELSE {_result_sql(results[-1], kind, whole_numbers)} END", name)])


def _say_result(value: Any) -> str:
    if isinstance(value, dict) and "col" in value:
        return str(value["col"])
    if isinstance(value, dict) and "expr" in value:
        return shorten(str(value["expr"]), 40)
    return say(value)


@_words("if_else")
def _say_if_else(p: dict) -> str:
    found, otherwise = _cases(p)
    rest = f" else {_say_result(otherwise)}" if isinstance(otherwise, dict) or _written(otherwise) is not None else ""
    if len(found) == 1:
        return f"Case when {describe_filter(found[0][0])} then {_say_result(found[0][1])}{rest} as {p['name']}"
    return f"Case when ({len(found)} conditions){rest} as {p['name']}"
