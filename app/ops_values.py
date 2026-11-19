"""Steps that make a value from the row itself (SPEC 15.2).

    bands        a number cut into bands with readable labels
    date_part    year, quarter, month, week, weekday, day, hour ..., the start or end of the week, month, quarter, year
    round        round, floor, ceiling, to places or a multiple  clip         cap at a low and / or a high limit
    extract      the text before, after or between markers       text_flag    true / false: contains, starts, ends
    text_length  the number of characters                        pad          text padded to a width
    across       total, average, lowest, highest, count of filled, or first filled value of several columns

Each adds a column; round, clip and pad change the column itself when no new name is given.
date_part, round, clip, text_length and pad take several columns (`cols`; a recipe saved earlier
holds one `col`): each column gets its own result, named <col>_<name> when a name is typed.
Rounding works on the number as it is written (2.675 to two places is 2.68), halves away from zero.
Weeks start on Monday. The other date steps (date_diff, date_add, date_text, time_zone) are in
`app/ops_dates.py`; if_else, math and random in `app/ops_math.py`.
"""

from __future__ import annotations

import re
from typing import Any

from app import dims
from app.config import limit_said, limits
from app.errors import UserError
from app.ops_base import (
    StepCtx,
    _choice,
    _op,
    _strings,
    _with_new,
    _words,
    amount,
    columns_said,
    new_name,
    number_column,
    outputs,
    present,
    targets,
    whole,
)
from app.sqlutil import ORD, blank_sql, check_regex, listing, lit, qi

_NUMBERS = ("int", "decimal")
_DATES = ("date", "datetime")


def _over(ctx: StepCtx, extras: str) -> StepCtx:
    """The same table with helper columns (named __something) worked out next to every row."""
    return StepCtx(f"(SELECT *, {extras} FROM {ctx.src})", ctx.columns, ctx.table, ctx.kept)


def _text(column: dict) -> str:
    ref = qi(column["name"])
    return ref if column["family"] == "text" else f"CAST({ref} AS VARCHAR)"


def _shown(expr: str) -> str:
    """SQL of a number as it is written in a label: at most four decimals, no trailing zeros."""
    return f"regexp_replace(CAST(TRY_CAST(round({expr}, 4) AS DECIMAL(38, 4)) AS VARCHAR), '\\.?0+$', '')"


def _as(p: dict) -> str:
    return f" as {p['name']}" if p.get("name") else ""


# ---------------------------------------------------------------- bands


def _edges(value: Any) -> list[float]:
    if not isinstance(value, list) or not value:
        raise UserError("Type the numbers to cut at, for example 10, 50, 100.")
    return sorted({float(amount({"edge": edge}, "edge", "each number to cut at")) for edge in value})


@_op("bands")
def _bands(p: dict, ctx: StepCtx) -> str:
    """Equal width: the range from the lowest to the highest value in N equal parts, the highest
    value in the last. Equal count: the rows in order of value, dealt into N bands of the same size
    (equal values can land in neighbouring bands, the earlier row in the lower one); each label
    carries the band's number and the values it holds. Typed edges: under the first, between, from the last."""
    column = number_column(ctx, p.get("col"))
    how = _choice(p, "how", ("width", "count", "edges"), "width")
    n = whole(p, "n", "the number of bands", 4, low=2)
    name = new_name(p, ctx, f"{column['name']}_band")
    ref, x = qi(column["name"]), f"CAST({qi(column['name'])} AS DOUBLE)"
    if how == "edges":
        label = dims.dim_sql({"col": column["name"], "bins": _edges(p.get("edges"))}, ctx.columns, ctx.table)[0]
        return _with_new(ctx, [(label, name)], after=column["name"])
    if how == "width":
        ctx = _over(ctx, f"min({x}) OVER () AS __lo, (max({x}) OVER () - min({x}) OVER ()) / {n} AS __w")
        at = f"CASE WHEN __w = 0 THEN 0 ELSE least(floor(({x} - __lo) / __w), {n - 1}) END"
        low, high = f"__lo + ({at}) * __w", f"__lo + ({at} + 1) * __w"
        label = f"CASE WHEN {ref} IS NULL THEN NULL ELSE {_shown(low)} || ' to ' || {_shown(high)} END"
        return _with_new(ctx, [(label, name)], after=column["name"])
    dealt = f"CASE WHEN {ref} IS NOT NULL THEN ntile({n}) OVER (PARTITION BY {ref} IS NULL ORDER BY {ref}, {ORD}) END AS __t"
    ctx = _over(ctx, dealt)
    span = f"{_shown(f'min({x}) OVER (PARTITION BY __t)')} || ' to ' || {_shown(f'max({x}) OVER (PARTITION BY __t)')}"
    label = f"CASE WHEN __t IS NULL THEN NULL ELSE __t || ': ' || {span} END"
    return _with_new(ctx, [(label, name)], after=column["name"])


@_words("bands")
def _say_bands(p: dict) -> str:
    how = p.get("how", "width")
    if how == "edges":
        return f"Bin {p['col']} at {listing([str(edge) for edge in p['edges']], 6)}"
    return f"Bin {p['col']} into {p.get('n', 4)} {'quantile' if how == 'count' else 'equal-width'} bins"


# ---------------------------------------------------------------- dates

_PARTS = {
    "year": ("year({})", "Year"),
    "quarter": ("quarter({})", "Quarter"),
    "month": ("month({})", "Month"),
    "month_name": ("monthname({})", "Month name"),
    "week": ("weekofyear({})", "Week"),
    "weekday": ("dayname({})", "Weekday"),
    "weekday_number": ("isodow({})", "Day of week"),
    "day": ("day({})", "Day"),
    "day_of_year": ("dayofyear({})", "Day of year"),
    "hour": ("hour(CAST({} AS TIMESTAMP))", "Hour"),
    "minute": ("minute(CAST({} AS TIMESTAMP))", "Minute"),
    "date": ("CAST({} AS DATE)", "Date"),
    "hour_start": ("date_trunc('hour', CAST({} AS TIMESTAMP))", "Start of hour"),
    "week_start": ("CAST(date_trunc('week', {}) AS DATE)", "Start of week"),
    "month_start": ("CAST(date_trunc('month', {}) AS DATE)", "Start of month"),
    "quarter_start": ("CAST(date_trunc('quarter', {}) AS DATE)", "Start of quarter"),
    "year_start": ("CAST(date_trunc('year', {}) AS DATE)", "Start of year"),
    "week_end": ("CAST(date_trunc('week', {}) + INTERVAL 6 DAY AS DATE)", "End of week"),
    "month_end": ("last_day({})", "End of month"),
    "quarter_end": ("CAST(date_trunc('quarter', {}) + INTERVAL 3 MONTH - INTERVAL 1 DAY AS DATE)", "End of quarter"),
    "year_end": ("CAST(date_trunc('year', {}) + INTERVAL 1 YEAR - INTERVAL 1 DAY AS DATE)", "End of year"),
    "unix": ("CAST(floor(epoch(CAST({} AS TIMESTAMP))) AS BIGINT)", "Unix timestamp"),
}  # Monday is weekday number 1; the ends are the last day of the week (Sunday), month, quarter, year


def _date_column(ctx: StepCtx, name: Any) -> dict:
    column = ctx.col(name)
    if column["family"] not in _DATES:
        raise UserError(f'"{column["name"]}" is not a date.', "Cast it to Date first.")
    return column


@_op("date_part")
def _date_part(p: dict, ctx: StepCtx) -> str:
    columns = targets(p, ctx, _date_column)
    part = _choice(p, "part", tuple(_PARTS), "month")
    return outputs(p, ctx, [(column, _PARTS[part][0].format(qi(column["name"]))) for column in columns], part)


@_words("date_part")
def _say_date_part(p: dict) -> str:
    return f"{_PARTS[p.get('part', 'month')][1]} of {columns_said(p)}{_as(p)}"


# ---------------------------------------------------------------- numbers

_ROUND = {"round": ("round", "Round {}"), "floor": ("floor", "Floor {}"), "ceil": ("ceil", "Ceiling {}"), "abs": ("abs", "")}
PLACES_MAX = limits.PLACES_MAX  # AUGER_PLACES_MAX


@_op("round")
def _round(p: dict, ctx: StepCtx) -> str:
    columns = targets(p, ctx, number_column)
    call = _ROUND[_choice(p, "fn", tuple(_ROUND), "round")][0]
    places = amount(p, "places", "the number of places", 0)
    multiple = amount(p, "multiple", "the multiple", optional=True)
    if not isinstance(places, int) or abs(places) > PLACES_MAX:
        raise UserError(f"The number of places must be a whole number from -{PLACES_MAX} to {PLACES_MAX} (AUGER_PLACES_MAX).")
    if multiple is not None and multiple <= 0:
        raise UserError("The multiple must be more than 0.")
    pairs = []
    for column in columns:
        ref, x = qi(column["name"]), f"CAST({qi(column['name'])} AS DOUBLE)"
        stays_whole = column["family"] == "int" and (isinstance(multiple, int) if multiple is not None else True)
        if call == "abs":
            value = f"abs({ref})"
        elif multiple is not None:  # the 9 decimals take out what binary arithmetic leaves behind: 0.3 / 0.1 is 2.9999999999999996
            value = f"round({call}(round({x} / {lit(multiple)}, 9)) * {lit(multiple)}, 10) + 0"
        elif column["family"] == "int" and places >= 0:
            value = ref
        else:
            scale = lit(float(10 ** abs(places)))
            there, back = (f"{x} * {scale}", f"/ {scale}") if places >= 0 else (f"{x} / {scale}", f"* {scale}")
            value = f"({call}(round({there}, 9)) {back}) + 0"  # + 0: -0.4 rounds to 0, not to "-0"
        if stays_whole and value != ref and call != "abs":
            value = f"CAST({value} AS {column['type']})"
        pairs.append((column, value))
    return outputs(p, ctx, pairs, None)


@_words("round")
def _say_round(p: dict) -> str:
    fn = p.get("fn", "round")
    if fn == "abs":
        return f"Absolute value of {columns_said(p)}{_as(p)}"
    places = p.get("places", 0)
    if p.get("multiple") is not None:
        to = f"multiple of {p['multiple']}"
    else:
        to = f"{places} decimal{'' if places == 1 else 's'}"
    return f"{_ROUND[fn][1].format(columns_said(p))} to {to}{_as(p)}"


@_op("clip")
def _clip(p: dict, ctx: StepCtx) -> str:
    columns = targets(p, ctx, number_column)
    low, high = amount(p, "low", "the low limit", optional=True), amount(p, "high", "the high limit", optional=True)
    if low is None and high is None:
        raise UserError("Type a low limit, a high limit or both.")
    if low is not None and high is not None and low > high:
        raise UserError("The low limit is above the high limit.")
    pairs = []
    for column in columns:
        ref = qi(column["name"])
        whens = [f"WHEN {ref} < {lit(low)} THEN {lit(low)}"] if low is not None else []
        whens += [f"WHEN {ref} > {lit(high)} THEN {lit(high)}"] if high is not None else []
        pairs.append((column, f"CASE {' '.join(whens)} ELSE {ref} END"))
    return outputs(p, ctx, pairs, None)


@_words("clip")
def _say_clip(p: dict) -> str:
    low, high = p.get("low"), p.get("high")
    if low is not None and high is not None:
        limits = f"to {low} .. {high}"
    else:
        limits = f"lower {low}" if high is None else f"upper {high}"
    return f"Clip {columns_said(p)} {limits}{_as(p)}"


# ---------------------------------------------------------------- text


def _marker(p: dict, key: str, what: str) -> str:
    value = p.get(key)
    if not isinstance(value, str) or value == "":
        raise UserError(f"Type {what}.")
    return value


_EXTRACTS = ("before", "after", "between", "first", "last", "from", "pattern", "all")
LENGTH_MAX = limits.TEXT_LENGTH_MAX  # AUGER_TEXT_LENGTH_MAX


@_op("extract")
def _extract(p: dict, ctx: StepCtx) -> str:
    """Around a marker: cut at the first place it stands; a cell without the marker gives a blank.
    By position: the first or last N characters, or `length` characters from position `start`
    (1 = the first; to the end when no length is given). By pattern: the first match (or the part
    of it in brackets number `group`), or every match, joined with `sep`. Nothing found: a blank."""
    column = ctx.col(p.get("col"))
    part = _choice(p, "part", _EXTRACTS, "before")
    t = _text(column)
    if part in ("first", "last"):
        n = whole(p, "n", "the number of characters")
        value = f"{'left' if part == 'first' else 'right'}({t}, {min(n, LENGTH_MAX)})"
    elif part == "from":
        start = whole(p, "start", "the position to start at")
        length = amount(p, "length", "the number of characters", optional=True)
        if length is not None and (not isinstance(length, int) or length < 1):
            raise UserError("The number of characters must be a whole number, 1 or more.")
        value = f"substr({t}, {min(start, LENGTH_MAX)}{'' if length is None else f', {min(length, LENGTH_MAX)}'})"
    elif part == "pattern":
        typed = check_regex(p.get("pattern"))
        group = whole(p, "group", "the number of the bracketed part", 0, low=0)
        try:
            parts = re.compile(typed).groups  # the bracketed parts; the database reads the pattern the same way here
        except re.error:
            parts = None
        if parts is not None and group > parts:
            raise UserError(
                f"The pattern has {parts} group{'' if parts == 1 else 's'}: no group {group}.",
                "0 is the whole match.",
            )
        value = f"regexp_extract({t}, {lit(typed)}, {group})"
    elif part == "all":
        pattern, sep = lit(check_regex(p.get("pattern"))), p.get("sep", ", ")
        if not isinstance(sep, str):
            raise UserError("The separator must be text.")
        value = f"array_to_string(regexp_extract_all({t}, {pattern}), {lit(sep)})"
    else:
        find = lit(_marker(p, "find", "the text to cut at"))
        after = f"array_to_string(str_split({t}, {find})[2:], {find})"
        if part == "before":
            value = f"CASE WHEN contains({t}, {find}) THEN split_part({t}, {find}, 1) END"
        elif part == "after":
            value = f"CASE WHEN contains({t}, {find}) THEN {after} END"
        else:
            end = lit(_marker(p, "end", "the text the part ends at"))
            value = f"CASE WHEN contains({t}, {find}) AND contains({after}, {end}) THEN split_part({after}, {end}, 1) END"
    return _with_new(ctx, [(f"nullif({value}, '')", new_name(p, ctx, f"{column['name']}_part"))], after=column["name"])


@_words("extract")
def _say_extract(p: dict) -> str:
    part = p.get("part", "before")
    if part in ("first", "last"):
        return f"{'Left' if part == 'first' else 'Right'} {p['n']} of {p['col']}{_as(p)}"
    if part == "from":
        length = f", length {p['length']}" if p.get("length") else ""
        return f"Substring of {p['col']} from {p['start']}{length}{_as(p)}"
    if part in ("pattern", "all"):
        return f'{"All regex matches" if part == "all" else "Regex"} "{p["pattern"]}" in {p["col"]}{_as(p)}'
    where = f'between "{p["find"]}" and "{p["end"]}"' if part == "between" else f'{part} "{p["find"]}"'
    return f"Substring of {p['col']} {where}{_as(p)}"


_FLAGS = {"contains": ("contains", "contains"), "starts": ("starts_with", "starts with"), "ends": ("suffix", "ends with")}


@_op("text_flag")
def _text_flag(p: dict, ctx: StepCtx) -> str:
    """True or false for every row; a blank cell is false."""
    column = ctx.col(p.get("col"))
    call = _FLAGS[_choice(p, "how", tuple(_FLAGS), "contains")][0]
    find, t = lit(_marker(p, "find", "the text to look for")), f"coalesce({_text(column)}, '')"
    if not p.get("case_sensitive", False):
        find, t = f"lower({find})", f"lower({t})"
    return _with_new(ctx, [(f"{call}({t}, {find})", new_name(p, ctx, f"{column['name']}_{call.split('_')[0]}"))], after=column["name"])


@_words("text_flag")
def _say_text_flag(p: dict) -> str:
    return f'Contains: {p["col"]} {_FLAGS[p.get("how", "contains")][1]} "{p["find"]}"{_as(p)}'


@_op("text_length")
def _text_length(p: dict, ctx: StepCtx) -> str:
    return outputs(p, ctx, [(column, f"length({_text(column)})") for column in targets(p, ctx)], "length")


@_words("text_length")
def _say_text_length(p: dict) -> str:
    return f"Length of {columns_said(p)}{_as(p)}"


PAD_MAX = limits.PAD_MAX  # AUGER_PAD_MAX


@_op("pad")
def _pad(p: dict, ctx: StepCtx) -> str:
    """Shorter texts are filled up to the width; longer ones and blank cells stay as they are."""
    columns = targets(p, ctx)
    width = whole(p, "width", "the width")
    filler = p.get("with", "0")
    call = "lpad" if _choice(p, "side", ("left", "right"), "left") == "left" else "rpad"
    if width > PAD_MAX:
        raise UserError(f"The width can be at most {limit_said('PAD_MAX', PAD_MAX)}.")
    if not isinstance(filler, str) or filler == "":
        raise UserError("Type the character to pad with.")
    pairs = []
    for column in columns:
        t = _text(column)
        short = f"NOT {blank_sql(qi(column['name']), column['family'])} AND length({t}) < {width}"
        pairs.append((column, f"CASE WHEN {short} THEN {call}({t}, {width}, {lit(filler)}) ELSE {t} END"))
    return outputs(p, ctx, pairs, None)


@_words("pad")
def _say_pad(p: dict) -> str:
    return f"Pad {columns_said(p)} to width {p['width']}{_as(p)}"


# ---------------------------------------------------------------- across columns

_ACROSS = {
    "sum": ("list_sum", "Sum"), "avg": ("list_avg", "Mean"), "min": ("list_min", "Min"),
    "max": ("list_max", "Max"), "count": ("", "Count non-null"), "first": ("", "Coalesce"),
}  # fmt: skip


def _one_kind(columns: list[dict]) -> bool:
    kinds = {column["family"] for column in columns}
    return kinds <= set(_NUMBERS) or kinds <= set(_DATES) or len(kinds) == 1


@_op("across")
def _across(p: dict, ctx: StepCtx) -> str:
    """Blank cells are skipped; a row with nothing filled gives a blank (a count gives 0)."""
    columns = [ctx.col(name) for name in _strings(p.get("cols"), "column")]
    fn = _choice(p, "fn", tuple(_ACROSS), "sum")
    names = listing([column["name"] for column in columns])
    if fn in ("sum", "avg") and not all(column["family"] in _NUMBERS for column in columns):
        raise UserError(f"{names} are not all numbers.", "Change their type to a number first.")
    if fn in ("min", "max", "first") and not _one_kind(columns):
        raise UserError(f"{names} are different types.", "Pick columns of one type.")
    cells = [present(column) for column in columns]
    if fn == "count":
        value = " + ".join(f"CAST({cell} IS NOT NULL AS INTEGER)" for cell in cells)
    elif fn == "first":
        value = f"coalesce({', '.join(cells)})"
    else:
        value = f"{_ACROSS[fn][0]}([{', '.join(cells)}])"
    return _with_new(ctx, [(value, new_name(p, ctx, f"row_{fn}"))], after=columns[-1]["name"])


@_words("across")
def _say_across(p: dict) -> str:
    return f"{_ACROSS[p.get('fn', 'sum')][1]} across {listing(p['cols'])}{_as(p)}"
