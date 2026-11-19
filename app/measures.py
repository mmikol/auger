"""Measures (SPEC 2.3) compiled to aggregate SQL.

A breakdown selects `value`, `n`, `num` and `den` for every measure. Sums and counts are additive
(segments add up to the total); ratios and shares are rates (recombined from numerator and
denominator, never averaged); everything else is a level, compared with the overall level.

    part_sql(part, columns, table=None, extra_where=None) -> aggregate SQL of an AggPart
    clean_part(part) -> the AggPart with its shape checked and only its own keys (PART_KEYS)
    part_name(part, naming), measure_name(measure, naming), part_family(part, columns), percent_of(part)
    naming_of(params) -> 1 | 2     NAMING (2): sum_units, mean_late, count; 1: the old words, kept by old tables
    measure_sql(measure, columns, table=None) -> MeasureSql      what a chart or a breakdown selects
    AGGS, NUMBERS_ONLY (need a number column), OTHER_COLUMN (agg -> the key of its second column),
    EMPTY_IS_ZERO (0, not blank, for a group without rows)

The aggs added by SPEC 15.5: stddev, var (of a sample), first, last (filled cell, in table order), mode
(of ties the lowest), list, list_distinct (text, "sep"), pct ("p": 0-100), product, wavg ("weight"),
at_max, at_min ("by": the cell in the row with the highest / lowest value there), corr, slope ("with").
A measure that is no number (a list, the first value of a text column) is refused by measure_sql.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.errors import UserError
from app.filters import compile_filter, describe_filter
from app.sqlutil import ORD, blank_sql, find_column, lit, missing_column, qi

AGGS = (
    "sum", "avg", "median", "min", "max", "count", "count_distinct", "p90",
    "stddev", "var", "first", "last", "mode", "list", "list_distinct", "pct", "product", "wavg",
    "at_max", "at_min", "corr", "slope",
)  # fmt: skip
FORMATS = ("number", "percent", "currency", "auto")
SEP = ", "  # between the items of a list of values
PART_KEYS = ("agg", "col", "where", "p", "weight", "by", "with", "sep")  # what an AggPart may carry
OTHER_COLUMN = {"wavg": "weight", "at_max": "by", "at_min": "by", "corr": "with", "slope": "with"}  # agg -> the key of its second column
TEXT_RESULT = ("list", "list_distinct")  # always text
SAME_AS_COLUMN = ("min", "max", "first", "last", "mode", "at_max", "at_min")  # a number only for a number column
EMPTY_IS_ZERO = ("sum", "count", "count_distinct")  # what these give for a group with no rows; the others give blank

_NUMBERS_ONLY = {
    "sum": "added up",
    "avg": "averaged",
    "median": "given a median",
    "p90": "given a 90th percentile",
    "stddev": "given a spread",
    "var": "given a variance",
    "pct": "given a percentile",
    "product": "multiplied",
    "wavg": "averaged",
    "corr": "compared",
    "slope": "given a slope",
}
NUMBERS_ONLY = tuple(_NUMBERS_ONLY)  # the calculations that need a number column
_NUMBER_OTHER = ("wavg", "corr", "slope")  # their second column must hold numbers too

# The names new aggregation columns get (SPEC 31). NAMING 2: formal and predictable, the function's name and the
# column's in SQL / pandas style (sum_units, mean_late, count_distinct_region, p25_price, count). NAMING 1: the
# words of before ("Total units", "Average late", "Rows"), kept by group / pivot tables saved before the change, which
# carry `"naming": 1` in their params (app/naming.py pins it when such a recipe is loaded), so later steps that name
# those columns keep working.
NAMING = 2
NAMINGS = (1, 2)
_NAME_FORMAL = {
    "sum": "sum_{}",
    "avg": "mean_{}",
    "median": "median_{}",
    "min": "min_{}",
    "max": "max_{}",
    "count": "count_{}",
    "count_distinct": "count_distinct_{}",
    "p90": "p90_{}",
    "stddev": "stddev_{}",
    "var": "var_{}",
    "first": "first_{}",
    "last": "last_{}",
    "mode": "mode_{}",
    "list": "list_{}",
    "list_distinct": "list_distinct_{}",
    "product": "product_{}",
    "wavg": "weighted_mean_{}_by_{other}",
    "at_max": "arg_max_{}_by_{other}",
    "at_min": "arg_min_{}_by_{other}",
    "corr": "corr_{}_{other}",
    "slope": "slope_{}_{other}",
}
_NAME = {  # NAMING 1
    "sum": "Total {}",
    "avg": "Average {}",
    "median": "Median {}",
    "min": "Lowest {}",
    "max": "Highest {}",
    "count": "Count of {}",
    "count_distinct": "Different {} values",
    "p90": "90th percentile {}",
    "stddev": "Spread of {}",
    "var": "Variance of {}",
    "first": "First {}",
    "last": "Last {}",
    "mode": "Most common {}",
    "list": "List of {}",
    "list_distinct": "Different {} listed",
    "product": "Product of {}",
    "wavg": "Average {} weighted by {other}",
    "at_max": "{} at highest {other}",
    "at_min": "{} at lowest {other}",
    "corr": "{} with {other}",
    "slope": "Slope of {} per {other}",
}
_NEEDS_OTHER = {
    "wavg": "Pick the column of weights.",
    "at_max": "Pick the column to find the highest value of.",
    "at_min": "Pick the column to find the lowest value of.",
    "corr": "Pick the second column.",
    "slope": "Pick the second column.",
}


@dataclass(frozen=True)
class MeasureSql:
    """Aggregate SQL for one measure; every field can be pasted into a SELECT with GROUP BY."""

    value: str  # the measure itself
    n: str  # rows in the segment
    num: str  # numerator of a rate, otherwise NULL
    den: str  # denominator of a rate, otherwise NULL
    kind: str  # "additive" | "rate" | "level"
    name: str
    format: str  # "number" | "percent" | "currency" | "auto"


def _check_part(part: Any) -> dict:
    if not isinstance(part, dict) or part.get("agg") not in AGGS:
        raise UserError(f"Pick what to calculate: one of {', '.join(AGGS)}.")
    return part


def percent_of(part: dict) -> float:
    """The `p` of a percentile (0 to 100), as typed into a form or as a number."""
    value = part.get("p")
    if isinstance(value, str) and value.strip():
        try:
            value = float(value.replace(",", "").rstrip("%"))
        except ValueError:
            value = None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        raise UserError("Type which percentile, a number from 0 to 100.")
    return int(value) if float(value).is_integer() else float(value)


def clean_part(part: Any) -> dict:
    """An AggPart with its shape checked and nothing but its own keys: agg, col, where, and what
    the agg needs besides - `p` (pct), `weight` (wavg), `by` (at_max, at_min), `with` (corr,
    slope), `sep` (list, list_distinct; left out when it is ", ")."""
    agg = _check_part(part)["agg"]
    if agg != "count" and not isinstance(part.get("col"), str):
        raise UserError("Pick a column to calculate with.")
    cleaned = {key: part[key] for key in ("agg", "col", "where") if part.get(key) is not None}
    if agg == "pct":
        cleaned["p"] = percent_of(part)
    other = OTHER_COLUMN.get(agg)
    if other:
        if not isinstance(part.get(other), str) or not part[other]:
            raise UserError(_NEEDS_OTHER[agg])
        cleaned[other] = part[other]
    if agg in TEXT_RESULT and part.get("sep") not in (None, SEP):
        if not isinstance(part["sep"], str) or part["sep"] == "":
            raise UserError("Type what goes between the values, for example a comma.")
        cleaned["sep"] = part["sep"]
    return cleaned


def _present(column: dict) -> str:
    """SQL of a column's value, with blank text read as no value."""
    ref = qi(column["name"])
    return f"(CASE WHEN {blank_sql(ref, 'text')} THEN NULL ELSE {ref} END)" if column["family"] == "text" else ref


def _real(value: str) -> str:
    """A number that is no number (the slope of one point) as a blank."""
    return f"(CASE WHEN isnan({value}) THEN NULL ELSE {value} END)"


def _call(part: dict, column: dict, other: dict | None, conditions: list[str]) -> str:
    """The aggregate of one AggPart over its column, over the rows where `conditions` hold.

    The conditions go inside the aggregate (agent memory, 2026-11-19): agg(CASE WHEN <conditions> THEN x END), which
    gives what agg(x) FILTER (WHERE <conditions>) gave for every aggregate here (checked on random rows with blanks
    and with groups where nothing passes), but DuckDB gives every FILTER a chunk of all the aggregates' inputs, so a
    Pivot of 240 columns held 2.3 GB outside AUGER_MEMORY that way (25 MB now). Only list_distinct keeps its FILTER:
    list() would keep the NULL a CASE makes."""
    agg, ref = part["agg"], qi(column["name"])

    def when(expr: str, *more: str) -> str:
        tests = [*conditions, *more]
        return f"CASE WHEN {' AND '.join(tests)} THEN {expr} END" if tests else expr

    def only(*more: str) -> str:
        tests = [*conditions, *more]
        return f" FILTER (WHERE {' AND '.join(tests)})" if tests else ""

    value, number = _present(column), f"CAST({ref} AS DOUBLE)"
    if agg in ("count", "count_distinct"):
        filled = [f"(NOT {blank_sql(ref, 'text')})"] if column["family"] == "text" else []
        return f"count({'DISTINCT ' if agg == 'count_distinct' else ''}{when(ref, *filled)})"
    if agg in ("sum", "avg", "median", "min", "max"):
        return f"{agg}({when(ref)})"
    if agg in ("p90", "pct"):
        return f"quantile_cont({when(ref)}, {0.9 if agg == 'p90' else percent_of(part) / 100})"
    if agg in ("stddev", "var"):
        return f"{'stddev_samp' if agg == 'stddev' else 'var_samp'}({when(ref)})"
    if agg == "product":
        return f"product({when(ref)})"
    if agg in ("first", "last"):  # the first or last filled cell, in the order of the table
        return f"{'arg_min' if agg == 'first' else 'arg_max'}({value}, {when(ORD)})"
    if agg == "mode":  # of equally common values, the lowest
        counted = f"map_entries(histogram({when(value)}))"
        return f"list_sort(list_transform({counted}, lambda e: {{'c': -e.value, 'k': e.key}}))[1].k"
    if agg == "list":
        return f"string_agg({when(f'CAST({value} AS VARCHAR)')}, {lit(part.get('sep') or SEP)} ORDER BY {ORD})"
    if agg == "list_distinct":
        values = f"list_sort(list(DISTINCT {value}){only()})"
        return f"array_to_string(list_transform({values}, lambda v: CAST(v AS VARCHAR)), {lit(part.get('sep') or SEP)})"
    second = qi(other["name"])
    if agg == "wavg":
        both = (f"{ref} IS NOT NULL", f"{second} IS NOT NULL")
        weight = f"CAST({second} AS DOUBLE)"
        return f"(sum({when(f'{number} * {weight}', *both)}) / nullif(sum({when(weight, *both)}), 0))"
    if agg in ("at_max", "at_min"):  # the cell of the row that holds the highest (lowest) value; of several, the first
        rank = _present(other)
        key = f"{{'b': {rank}, 'o': {'-' if agg == 'at_max' else ''}{ORD}}}"
        return f"{'arg_max_null' if agg == 'at_max' else 'arg_min_null'}({value}, {when(key, f'{rank} IS NOT NULL')})"
    pair = f"({when(number)}, {when(f'CAST({second} AS DOUBLE)')})"
    return _real(f"{'corr' if agg == 'corr' else 'regr_slope'}{pair}")


def part_sql(part: Any, columns: list[dict], table: str | None = None, extra_where: str | None = None) -> str:
    """Aggregate SQL for an AggPart. `extra_where` is one more SQL condition for its FILTER clause.

    A count over a text column counts the cells that are not blank; a sum over nothing is 0.
    first, last, list, at_max and at_min read the hidden __ord of the relation (the order of its rows).
    """
    agg, name = _check_part(part)["agg"], part.get("col")
    conditions = [c for c in (compile_filter(part.get("where"), columns, table), extra_where) if c]
    if agg == "count" and not name:  # the conditions inside, not FILTER (...): see _call
        return f"count(CASE WHEN {' AND '.join(conditions)} THEN 1 END)" if conditions else "count(*)"
    column = find_column(columns, name)
    if column is None:
        raise UserError("Pick a column to calculate with.") if not name else missing_column(name, table)
    if agg in _NUMBERS_ONLY and column["family"] not in ("int", "decimal"):
        raise UserError(f'"{name}" is not a number.', "Cast it to a number first.")
    other = None
    if agg in OTHER_COLUMN:
        second = part.get(OTHER_COLUMN[agg])
        other = find_column(columns, second)
        if other is None:
            raise UserError(_NEEDS_OTHER[agg]) if not isinstance(second, str) or not second else missing_column(second, table)
        if agg in _NUMBER_OTHER and other["family"] not in ("int", "decimal"):
            raise UserError(f'"{second}" is not a number.', "Cast it to a number first.")
    call = _call(part, column, other, conditions)
    return f"coalesce({call}, 0)" if agg == "sum" else call


def part_family(part: Any, columns: list[dict]) -> str | None:
    """The family of what an AggPart gives: "text" for a list, the column's own for a lowest,
    highest, first, last or most common value, otherwise a number ("decimal"; "int" for counts)."""
    agg = _check_part(part)["agg"]
    if agg in TEXT_RESULT:
        return "text"
    if agg in ("count", "count_distinct"):
        return "int"
    column = find_column(columns, part.get("col"))
    return column["family"] if agg in SAME_AS_COLUMN and column is not None else "decimal"


def _ordinal(p: float) -> str:
    if isinstance(p, int):
        end = "th" if 10 <= p % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(p % 10, "th")
        return f"{p}{end}"
    return f"{p}th"


def naming_of(params: Any) -> int:
    """The naming a table's params ask for: 1 when they carry `"naming": 1` (saved before SPEC 31), else NAMING."""
    value = params.get("naming") if isinstance(params, dict) else None
    if value is None:
        return NAMING
    if type(value) is not int or value not in NAMINGS:
        raise UserError(f"The naming of new columns is one of {', '.join(map(str, NAMINGS))}.")
    return value


def _p_word(p: float) -> str:
    """The percentile in a formal name: 25 -> "25", 2.5 -> "2_5" (a name without a dot)."""
    return str(p).replace(".", "_")


def part_name(part: Any, naming: int = NAMING) -> str:
    """The default name of an AggPart: "sum_units", "mean_price", "count" (NAMING 1: "Total units",
    "Average price", "Rows"). With a condition, " where <the condition>" follows."""
    agg, name = _check_part(part)["agg"], part.get("col")
    other = part.get(OTHER_COLUMN.get(agg, ""))
    if naming == 1:
        if agg == "count" and not name:
            text = "Rows"
        elif agg == "pct":
            text = f"{_ordinal(percent_of(part))} percentile {name}"
        else:
            text = _NAME[agg].format(name, other=other)
    elif agg == "count" and not name:
        text = "count"
    elif agg == "pct":
        text = f"p{_p_word(percent_of(part))}_{name}"
    else:
        text = _NAME_FORMAL[agg].format(name, other=other)
    return f"{text} where {describe_filter(part['where'])}" if part.get("where") else text


def measure_name(measure: Any, naming: int = NAMING) -> str:
    """The default name of a measure: "sum_units", "share_late", "sum_cost / sum_units" (NAMING 1: "Total
    units", "Late rate", "Total cost / Total units")."""
    kind = measure.get("kind", "agg") if isinstance(measure, dict) else None
    if kind == "ratio":
        return f"{part_name(measure.get('num'), naming)} / {part_name(measure.get('den'), naming)}"
    if kind == "share":
        where = measure.get("where") or {}
        if where.get("op") == "=" and where.get("value") is True and isinstance(where.get("col"), str):
            return f"{where['col'][:1].upper()}{where['col'][1:]} rate" if naming == 1 else f"share_{where['col']}"
        return f"{'Share' if naming == 1 else 'share'} where {describe_filter(measure.get('where'))}"
    return part_name(measure, naming)


def _ratio(num: str, den: str) -> str:
    """num / den as a decimal; a zero denominator gives blank."""
    return f"(CAST({num} AS DOUBLE) / nullif(CAST({den} AS DOUBLE), 0))"


def measure_sql(measure: Any, columns: list[dict], table: str | None = None) -> MeasureSql:
    """SQL parts for a Measure over a relation with these columns."""
    if not isinstance(measure, dict):
        raise UserError("Pick something to measure.")
    kind = measure.get("kind", "agg")
    num = den = "NULL"
    if kind == "agg":
        value = part_sql(measure, columns, table)
        level = "additive" if measure["agg"] in ("sum", "count") else "level"
        if part_family(measure, columns) not in ("int", "decimal"):  # min and max of a date are let through, as before
            if measure["agg"] not in ("min", "max"):
                raise UserError(f"{part_name(measure)} is not a number.", "Pick a number column, or count the rows instead.")
    elif kind == "ratio":
        num, den = part_sql(measure.get("num"), columns, table), part_sql(measure.get("den"), columns, table)
        value, level = _ratio(num, den), "rate"
    elif kind == "share":
        condition = compile_filter(measure.get("where"), columns, table)
        if condition is None:
            raise UserError("A share needs a condition: the share of rows where what?")
        num, den = f"count(*) FILTER (WHERE {condition})", "count(*)"
        value, level = _ratio(num, den), "rate"
    else:
        raise UserError(f'"{kind}" is not a kind of measure. Use agg, ratio or share.')
    shown = measure.get("format") or ("percent" if kind == "share" else "auto")
    if shown not in FORMATS:
        raise UserError(f'"{shown}" is not a number format. Use one of: {", ".join(FORMATS)}.')
    # a chart series is no column: one without a name of its own keeps the words it always had (the page names its
    # series itself, "Sum units"; the sentences of charts.py read these)
    return MeasureSql(value, "count(*)", num, den, level, measure.get("name") or measure_name(measure, 1), shown)
