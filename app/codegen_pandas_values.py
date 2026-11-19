"""pandas for the steps of app/ops_values.py and app/ops_math.py (SPEC 33): Bin, Date part, Round,
Clip, Substring, Contains, Length, Pad, Row-wise aggregate, Arithmetic, Random number, Case when.
Each emitter writes the body of `def node(df):` into a Cell (app/codegen_pandas.py) and returns
what the cell returns."""

from __future__ import annotations

import re
from typing import Any

from app import dims, ops_math, ops_values
from app.codegen_pandas import Cell, NoPandas, _wrap, as_text, blank, col, dtype, emits, literal, mask, present, py, q
from app.ops_base import StepCtx, _choice, _strings, amount, new_name, number_column, targets, whole
from app.sqlutil import check_new_name, check_regex, parse_cell, unique_name

_IN = " " * 4


def outputs(p: dict, ctx: StepCtx, cell: Cell, pairs: list[tuple[dict, str, str | None]], default: str | None) -> str:
    """ops_base.outputs: (column, pandas value, the type pandas gives) for each picked column; a
    typed name names the one new column, or ends each name; without a name the column itself
    changes (`default` None) or `<col>_<default>` is added after it."""
    typed, taken, new = p.get("name"), [column["name"] for column in ctx.columns], []
    for column, value, natural in pairs:
        if typed:
            name = check_new_name(typed if len(pairs) == 1 else f"{column['name']}_{typed}")
        elif default is None:
            name = column["name"]
        else:
            name = unique_name(f"{column['name']}_{default}", taken)
        taken.append(name)
        new.append((name, cell.typed(value, name, natural), column["name"]))
    cell.place_all(new)
    return "df"


def added(p: dict, ctx: StepCtx, cell: Cell, value: str, default: str, after: str | None, natural: str | None) -> str:
    """One new column (ops_base._with_new): the typed name or `default`, after `after` or at the end."""
    name = new_name(p, ctx, default)
    cell.place(name, cell.typed(value, name, natural), after)
    return "df"


def text_of(column: dict, cell: Cell, blanks: bool = False) -> str:
    """A column as text (CAST AS VARCHAR); `blanks`: blank text read as no value (ops_text._text)."""
    if column["family"] == "text":
        return present(column) if blanks else col(column["name"])
    return as_text(column, cell)


# ---------------------------------------------------------------- Bin


_SHOWN = '''def shown(numbers):
    """Numbers as a bin label writes them: four decimals at most (a half away from zero), no zeros at the end."""
    def one(x):
        scaled = abs(x) * 10_000
        x = math.copysign((math.floor(scaled) + (scaled - math.floor(scaled) >= 0.5)) / 10_000, x)
        text = re.sub(r"\\.?0+$", "", f"{x + 0.0:.4f}", count=1)
        return "0" if text == "-0" else text
    return numbers.map(one, na_action="ignore").astype("string[pyarrow]")'''

_NTILE = """def ntile(place, count, n):
    \"\"\"Row `place` of `count` rows dealt into n bins numbered from 1, the bigger bins first (SQL's ntile).\"\"\"
    if pd.isna(place):
        return None
    size, more = divmod(int(count), n)
    first = int(place) - 1
    if first < more * (size + 1):
        return first // (size + 1) + 1
    return more + (first - more * (size + 1)) // size + 1"""


@emits("bands")
def _bands(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = number_column(ctx, p.get("col"))
    how = _choice(p, "how", ("width", "count", "edges"), "width")
    n = whole(p, "n", "the number of bands", 4, low=2)
    name = column["name"]
    x = col(name)
    default = f"{name}_band"
    if how == "edges":
        edges = ops_values._edges(p.get("edges"))
        cell.need("import numpy as np")
        cell.add(f"edges = [-np.inf, {', '.join(py(edge) for edge in edges)}, np.inf]")
        cell.add(f"labels = {py(dims.bin_labels(edges))}")
        value = f'pd.cut({x}, edges, right=False, labels=labels).astype("string[pyarrow]")'
        return added(p, ctx, cell, value, default, name, "VARCHAR")
    cell.need("import math")
    cell.need("import re")
    cell.need("import numpy as np")
    cell.helper(_SHOWN)
    cell.add(f'x = {x}.astype("double[pyarrow]")')
    if how == "width":
        cell.add(f"low, width = x.min(), (x.max() - x.min()) / {n}")
        cell.add(f"band = np.floor((x - low) / width).clip(upper={n - 1}) if pd.notna(width) and width > 0 else x * 0  # the highest value in the last bin")
        value = 'shown(low + band * width) + " to " + shown(low + (band + 1) * width)'
        return added(p, ctx, cell, value, default, name, "VARCHAR")
    cell.helper(_NTILE)
    cell.add('place = x.rank(method="first")  # equal values: the earlier row first')
    cell.add(f'band = pd.Series([ntile(at, x.count(), {n}) for at in place], index=df.index, dtype="int64[pyarrow]")')
    cell.add('low, high = x.groupby(band).transform("min"), x.groupby(band).transform("max")')
    value = 'band.astype("string[pyarrow]") + ": " + shown(low) + " to " + shown(high)'
    return added(p, ctx, cell, value, default, name, "VARCHAR")


# ---------------------------------------------------------------- Date part


def _date_value(part: str, column: dict, cell: Cell) -> tuple[str, str | None]:
    """(pandas of a date part of a date or date-time column, the DuckDB type it has)."""
    x = col(column["name"])
    dated = column["family"] == "date"
    moment = f'{x}.astype("timestamp[us][pyarrow]")' if dated else x
    simple = {"year": "year", "quarter": "quarter", "month": "month", "day": "day", "day_of_year": "day_of_year"}
    if part in simple:
        return f"{x}.dt.{simple[part]}", "BIGINT"
    if part == "month_name":
        return f"{x}.dt.month_name()", "VARCHAR"
    if part == "weekday":
        return f"{x}.dt.day_name()", "VARCHAR"
    if part == "weekday_number":
        return f"{x}.dt.day_of_week + 1  # Monday is 1", "BIGINT"
    if part == "week":
        return f'{x}.dt.strftime("%V").astype("int64[pyarrow]")  # the week of the year, ISO', "BIGINT"
    if part in ("hour", "minute"):
        return f"{moment}.dt.{part}", "BIGINT"
    if part == "date":
        return (x if dated else f"{x}.dt.date"), "DATE"
    if part == "hour_start":
        return f'{moment}.dt.floor("h")', "TIMESTAMP"
    if part == "unix":
        return f'{moment}.astype("int64[pyarrow]") // 1_000_000  # microseconds since 1970 to seconds', "BIGINT"
    period, edge = {
        "week_start": ("W", "start"), "month_start": ("M", "start"), "quarter_start": ("Q", "start"), "year_start": ("Y", "start"),
        "week_end": ("W", "end"), "month_end": ("M", "end"), "quarter_end": ("Q", "end"), "year_end": ("Y", "end"),
    }[part]  # fmt: skip
    return f'pd.to_datetime({x}).dt.to_period("{period}").dt.{edge}_time.dt.date  # weeks run Monday to Sunday', None


@emits("date_part")
def _date_part(p: dict, ctx: StepCtx, cell: Cell) -> str:
    columns = targets(p, ctx, ops_values._date_column)
    part = _choice(p, "part", tuple(ops_values._PARTS), "month")
    pairs = []
    for column in columns:
        value, natural = _date_value(part, column, cell)
        if "  #" in value:  # the comment goes on a line of its own, once
            value, said = value.split("  #", 1)
            if f"#{said}" not in cell.lines:
                cell.add(f"#{said}")
        pairs.append((column, value, natural))
    return outputs(p, ctx, cell, pairs, part)


# ---------------------------------------------------------------- Round, Clip


_HALF_AWAY = '''def round_half_away(numbers, places=0):
    """Rounded as Auger rounds: a half goes away from zero (2.5 to 3, -2.5 to -3)."""
    scale = 10.0 ** places
    return np.sign(numbers) * np.floor(np.abs(numbers) * scale + 0.5) / scale'''


@emits("round")
def _round(p: dict, ctx: StepCtx, cell: Cell) -> str:
    columns = targets(p, ctx, number_column)
    fn = _choice(p, "fn", tuple(ops_values._ROUND), "round")
    places = amount(p, "places", "the number of places", 0)
    multiple = amount(p, "multiple", "the multiple", optional=True)
    if not isinstance(places, int) or abs(places) > ops_values.PLACES_MAX:
        ops_values._round(p, ctx)  # the engine's refusal
    if multiple is not None and multiple <= 0:
        ops_values._round(p, ctx)
    cell.need("import numpy as np")
    call = {"round": "round_half_away", "floor": "np.floor", "ceil": "np.ceil"}.get(fn)
    if call == "round_half_away":
        cell.helper(_HALF_AWAY)
    pairs = []
    for column in columns:
        x = col(column["name"])
        if fn == "abs":
            pairs.append((column, f"{x}.abs()", column["type"]))
            continue
        if multiple is not None:  # the 9 decimals take out what binary arithmetic leaves: 0.3 / 0.1 is 2.9999999999999996
            value = f"({call}(({x} / {py(multiple)}).round(9)) * {py(multiple)}).round(10) + 0.0"
        elif column["family"] == "int" and places >= 0:
            pairs.append((column, x, column["type"]))
            continue
        elif places >= 0:
            scale = py(float(10**places))
            value = f"{call}(({x} * {scale}).round(9)) / {scale} + 0.0" if places else f"{call}({x}.round(9)) + 0.0"
        else:
            scale = py(float(10 ** -places))
            value = f"{call}(({x} / {scale}).round(9)) * {scale} + 0.0"
        pairs.append((column, value, "DOUBLE"))
    return outputs(p, ctx, cell, pairs, None)


@emits("clip")
def _clip(p: dict, ctx: StepCtx, cell: Cell) -> str:
    columns = targets(p, ctx, number_column)
    low, high = amount(p, "low", "the low limit", optional=True), amount(p, "high", "the high limit", optional=True)
    if low is None and high is None or (low is not None and high is not None and low > high):
        ops_values._clip(p, ctx)
    bounds = ", ".join(f"{key}={py(value)}" for key, value in (("lower", low), ("upper", high)) if value is not None)
    return outputs(p, ctx, cell, [(column, f"{col(column['name'])}.clip({bounds})", None) for column in columns], None)


# ---------------------------------------------------------------- Substring, Contains, Length, Pad


@emits("extract")
def _extract(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ctx.col(p.get("col"))
    part = _choice(p, "part", ops_values._EXTRACTS, "before")
    most = ops_values.LENGTH_MAX
    t = text_of(column, cell)
    if t != col(column["name"]):
        cell.add(f"text = {t}")
        t = "text"
    if part in ("first", "last"):
        n = min(whole(p, "n", "the number of characters"), most)
        value = f"{t}.str[:{n}]" if part == "first" else f"{t}.str[-{n}:]"
    elif part == "from":
        start = min(whole(p, "start", "the position to start at"), most)
        length = amount(p, "length", "the number of characters", optional=True)
        if length is not None and (not isinstance(length, int) or length < 1):
            ops_values._extract(p, ctx)
        value = f"{t}.str[{start - 1}:{'' if length is None else start - 1 + min(length, most)}]  # position 1 is the first character"
    elif part == "pattern":
        typed = check_regex(p.get("pattern"))
        ops_values._extract(p, ctx)  # refuses a bracketed part that is not there
        group = whole(p, "group", "the number of the bracketed part", 0, low=0)
        groups = _groups(typed)
        if groups is None:
            raise NoPandas("This pattern cannot be read by Python's re.")
        if group == 0 and groups == 0:
            value = f"{t}.str.extract({q('(' + typed + ')')}, expand=False)  # the first match"
        elif group == 0:
            value = f"{t}.str.extract({q('(' + typed + ')')}, expand=True)[0]  # the first match"
        else:
            value = f"{t}.str.extract({q(typed)}, expand=True)[{group - 1}]  # bracketed part {group} of the first match"
    elif part == "all":
        typed, sep = check_regex(p.get("pattern")), p.get("sep", ", ")
        if not isinstance(sep, str):
            ops_values._extract(p, ctx)
        cell.need("import re")
        if _groups(typed) == 0:
            value = f'{t}.map(lambda text: {q(sep)}.join(re.findall({q(typed)}, text)), na_action="ignore")'
        else:  # every whole match, whatever the brackets hold
            value = f'{t}.map(lambda text: {q(sep)}.join(found[0] for found in re.finditer({q(typed)}, text)), na_action="ignore")'
    else:
        find = re.escape(ops_values._marker(p, "find", "the text to cut at"))
        if part == "before":
            value = f"{t}.str.extract({q('(?s)^(.*?)' + find)}, expand=False)  # the text before the first marker"
        elif part == "after":
            value = f"{t}.str.extract({q('(?s)^.*?' + find + '(.*)')}, expand=False)  # the text after the first marker"
        else:
            end = re.escape(ops_values._marker(p, "end", "the text the part ends at"))
            value = f"{t}.str.extract({q('(?s)^.*?' + find + '(.*?)' + end)}, expand=False)  # from the first marker to the end marker after it"
    if "  #" in value:
        value, said = value.split("  #", 1)
        cell.add(f"#{said}")
    cell.add(f"part = {value}")
    value = 'part.mask(part == "").astype("string[pyarrow]")  # nothing found is a blank'
    value, said = value.split("  #", 1)
    cell.add(f"#{said}")
    return added(p, ctx, cell, value, f"{column['name']}_part", column["name"], "VARCHAR")


def _groups(pattern: str) -> int | None:
    try:
        return re.compile(pattern).groups
    except re.error:
        return None


@emits("text_flag")
def _text_flag(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ctx.col(p.get("col"))
    how = _choice(p, "how", tuple(ops_values._FLAGS), "contains")
    find = ops_values._marker(p, "find", "the text to look for")
    t = f'{_wrap(text_of(column, cell))}.fillna("")'
    if not p.get("case_sensitive", False):
        t, find = f"{t}.str.lower()", find.lower()
    call = {"contains": f"contains({q(find)}, regex=False)", "starts": f"startswith({q(find)})", "ends": f"endswith({q(find)})"}[how]
    word = ops_values._FLAGS[how][0].split("_")[0]
    return added(p, ctx, cell, f"{t}.str.{call}", f"{column['name']}_{word}", column["name"], "BOOLEAN")


@emits("text_length")
def _text_length(p: dict, ctx: StepCtx, cell: Cell) -> str:
    pairs = [(column, f"{_wrap(text_of(column, cell))}.str.len()", None) for column in targets(p, ctx)]
    return outputs(p, ctx, cell, pairs, "length")


@emits("pad")
def _pad(p: dict, ctx: StepCtx, cell: Cell) -> str:
    columns = targets(p, ctx)
    width = whole(p, "width", "the width")
    filler = p.get("with", "0")
    side = _choice(p, "side", ("left", "right"), "left")
    if width > ops_values.PAD_MAX or not isinstance(filler, str) or filler == "":
        ops_values._pad(p, ctx)
    pairs = []
    for column in columns:
        t = text_of(column, cell)
        if len(filler) == 1:
            padded = f"{_wrap(t)}.str.pad({width}, side={q(side)}, fillchar={q(filler)})"
        else:  # the filler is repeated and cut to the width
            pad = f"({q(filler)} * {width})[: {width} - len(text)]"
            padded = f'{_wrap(t)}.map(lambda text: {pad + " + text" if side == "left" else "text + " + pad} if len(text) < {width} else text, na_action="ignore")'
        pairs.append((column, f"{_wrap(t)}.mask(~{blank(column)}, {padded})", "VARCHAR"))
    cell.add("# a blank cell stays as it is")
    return outputs(p, ctx, cell, pairs, None)


# ---------------------------------------------------------------- Row-wise aggregate


@emits("across")
def _across(p: dict, ctx: StepCtx, cell: Cell) -> str:
    columns = [ctx.col(name) for name in _strings(p.get("cols"), "column")]
    fn = _choice(p, "fn", tuple(ops_values._ACROSS), "sum")
    if (fn in ("sum", "avg") and not all(c["family"] in ("int", "decimal") for c in columns)) or (fn in ("min", "max", "first") and not ops_values._one_kind(columns)):
        ops_values._across(p, ctx)  # the engine's refusal
    if any(column["family"] == "text" for column in columns):
        cell.add(f"cells = pd.concat([{', '.join(present(column) for column in columns)}], axis=1)  # blank text counts as empty")
    else:
        cell.add(f"cells = df[{py([column['name'] for column in columns])}]")
    value = {
        "sum": "cells.sum(axis=1, min_count=1)", "avg": "cells.mean(axis=1)", "min": "cells.min(axis=1)", "max": "cells.max(axis=1)",
        "count": "cells.notna().sum(axis=1)", "first": "cells.bfill(axis=1).iloc[:, 0]",
    }[fn]  # fmt: skip
    return added(p, ctx, cell, value, f"row_{fn}", columns[-1]["name"], None)


# ---------------------------------------------------------------- Arithmetic


_PANDAS_MATH = {
    "plus": "{x} + {y}", "minus": "{x} - {y}", "times": "{x} * {y}", "divide": "{x} / {y}", "remainder": "np.fmod({x}, {y})",
    "power": '{x}.astype("double[pyarrow]") ** {y}', "sqrt": "np.sqrt({x})", "ln": "np.log({x}.where({x} > 0))",
    "log10": "np.log10({x}.where({x} > 0))", "exp": "np.exp({x})", "sign": "np.sign({x})", "negate": "0 - {x}",
}  # fmt: skip  (pandas reads a result that is not a number - 0 / 0, the root of -1 - as no value)


@emits("math")
def _math(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = number_column(ctx, p.get("col"))
    fn = _choice(p, "fn", tuple(ops_math._MATH), "plus")
    units = _choice(p, "units", tuple(ops_math.CONVERSIONS), "km_miles")
    name = column["name"]
    x = col(name)
    cell.need("import numpy as np")
    if fn == "convert":
        unit_from, unit_to, sql = ops_math.CONVERSIONS[units]
        factor = re.search(r"[*/] ([0-9.e+-]+)$", sql)
        if units == "c_f":
            value = f"{x} * 9 / 5 + 32"
        elif units == "f_c":
            value = f"({x} - 32) * 5 / 9"
        else:
            value = f"{x} {factor[0].split()[0]} {factor[1]}"
        cell.add(f"# {unit_from} to {unit_to}")
        return added(p, ctx, cell, value, f"{name}_{ops_math._key(unit_to)}", name, None)
    sql, word, _, takes_y = ops_math._MATH[fn]
    y = ""
    if takes_y and _choice(p, "with", ("number", "column"), "number") == "number":
        y = py(amount(p, "n", "the number"))
    elif takes_y:
        y = col(number_column(ctx, p.get("other"))["name"])
    value = _PANDAS_MATH[fn].format(x=x, y=y)
    if fn in ops_math._FRAGILE:  # infinity is no answer either
        value = f"({value}).replace([np.inf, -np.inf], None)"
    return added(p, ctx, cell, value, f"{name}_{word}", name, None)


# ---------------------------------------------------------------- Random number


_DRAW = '''def draw(rid, salt):
    """A whole number from 0 to 2**52 - 1 that depends only on the row's identity and the salt."""
    return int(hashlib.md5(f"{rid}:{salt}".encode()).hexdigest()[:13], 16)'''


@emits("random")
def _random(p: dict, ctx: StepCtx, cell: Cell) -> str:
    how = _choice(p, "how", ("unit", "whole", "bell"), "unit")
    seed = whole(p, "seed", "the seed", 1, low=0)
    ops_math._random(p, ctx)  # the engine's refusals
    cell.need("import hashlib")
    cell.need("import numpy as np")
    cell.helper(_DRAW)
    cell.add("# the same row gets the same number every time: it comes from the row's identity and the seed")
    if how == "bell":
        cell.add(f'first = pd.Series([(draw(rid, "{seed}:a") + 1) / 2**52 for rid in df.index], index=df.index)')
        cell.add(f'second = pd.Series([draw(rid, "{seed}:b") / 2**52 for rid in df.index], index=df.index)')
        mean, spread = amount(p, "mean", "the average", 0), amount(p, "spread", "the spread", 1)
        value = f"{py(float(mean))} + {py(float(spread))} * np.sqrt(-2 * np.log(first)) * np.cos(2 * np.pi * second)"
        return added(p, ctx, cell, value, "random", None, None)
    cell.add(f'share = pd.Series([draw(rid, "{seed}") / 2**52 for rid in df.index], index=df.index)  # 0 up to 1')
    if how == "unit":
        return added(p, ctx, cell, "share", "random", None, None)
    low, high = whole(p, "low", "the lowest number", 1, low=-(10**15)), whole(p, "high", "the highest number", 100, low=-(10**15))
    return added(p, ctx, cell, f"{low} + np.floor(share * {high - low + 1})", "random", None, None)


# ---------------------------------------------------------------- Case when


def _result_code(result: tuple[str, Any], kind: str, whole_numbers: bool, ctx: StepCtx, cell: Cell) -> str:
    from app.codegen_pandas import _value

    what, held = result
    if what == "value":
        if held is None:
            return "None"
        if kind == "number":
            number = ops_math._numeric(held)
            return py(number if whole_numbers else float(number))
        if kind in ("date", "datetime", "bool"):
            value = parse_cell(held, kind)
            if kind == "bool":
                return "True" if value else "False"
            return literal(str(value), kind, "", cell)
        return q(held)
    if what == "col":
        if kind == "text" and held["family"] != "text":
            return as_text(held, cell)
        return col(held["name"])
    return _value(held, "__case", ctx, cell)


@emits("if_else")
def _if_else(p: dict, ctx: StepCtx, cell: Cell) -> str:
    name = check_new_name(p.get("name"))
    ops_math._if_else(p, ctx)  # the engine's refusals
    found, otherwise = ops_math._cases(p)
    tests = [(where, ops_math._result(then, ctx)) for where, then in found if where]
    results = [then for _, then in tests] + [ops_math._result(otherwise, ctx)]
    kind = ops_math._kind(results)
    typed = [then for _, then in found if then is not None and not isinstance(then, dict)] + ([otherwise] if otherwise is not None and not isinstance(otherwise, dict) else [])
    if kind == "text" and typed and all(isinstance(then, bool) for then in typed) and all(what == "value" for what, _ in results):
        kind = "bool"
    whole_numbers = kind == "number" and all(
        isinstance(ops_math._numeric(held), int) if what == "value" else what == "col" and held["family"] == "int" for what, held in results if held is not None
    )
    sql_type = cell.out_type(name)
    if sql_type is None:
        raise NoPandas("The type of the new column cannot be told.")
    rest = _result_code(results[-1], kind, whole_numbers, ctx, cell)
    if rest == "None" or not rest.startswith("df"):
        rest = f"pd.Series({rest}, index=df.index, dtype={dtype(sql_type)})"
    else:
        rest = _wrap(rest)
    cell.add(f"value = {rest}.case_when([  # the first condition that holds gives the value")
    for where, then in tests:
        cell.add(f"{_IN}({mask(where, ctx.columns, cell)}, {_result_code(then, kind, whole_numbers, ctx, cell)}),")
    cell.add("])")
    cell.place(name, f"value.astype({dtype(sql_type)})", None)
    return "df"

