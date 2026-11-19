"""Dimensions (SPEC 2.2): a column, optionally bucketed by a date grain or numeric ranges.

`dim_sql` gives the SQL of the segment value (what a group-by or a filter on the dimension uses),
`dim_order_sql` the SQL that sorts segments naturally, and the rest name and label things.
A blank value is its own segment everywhere: the SQL yields NULL for it and the label is "(blank)".
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.errors import UserError
from app.sqlutil import WS, cell, find_column, lit, missing_column, qi

GRAINS = ("day", "week", "month", "quarter", "year", "dow", "hour", "datehour", "minute", "second")
MOMENTS = {"datehour": "hour", "minute": "minute", "second": "second"}  # grains that keep the date: a date-time cut off there
STEPS = {  # how far one bucket of a grain is from the next (a grain that has an order of its own is not here)
    "day": "1 DAY", "week": "7 DAY", "month": "1 MONTH", "quarter": "3 MONTH", "year": "1 YEAR",
    "datehour": "1 HOUR", "minute": "1 MINUTE", "second": "1 SECOND",
}  # fmt: skip
DOW = ("1 Mon", "2 Tue", "3 Wed", "4 Thu", "5 Fri", "6 Sat", "7 Sun")
BLANK_LABEL = "(blank)"
_GRAIN_TITLE = {
    "day": "day of {}",
    "week": "week of {}",
    "month": "month of {}",
    "quarter": "quarter of {}",
    "year": "year of {}",
    "dow": "weekday of {}",
    "hour": "hour of {}",
    "datehour": "date and hour of {}",
    "minute": "minute of {}",
    "second": "second of {}",
}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _parts(dim: Any) -> tuple[str, str | None, list[float] | None]:
    """(column name, grain, bin edges) of a Dim; a bare column name is accepted as shorthand."""
    if isinstance(dim, str):
        dim = {"col": dim}
    if not isinstance(dim, dict) or not isinstance(dim.get("col"), str):
        raise UserError("Pick a column to group by.")
    name, grain, bins = dim["col"], dim.get("grain") or None, dim.get("bins")
    if grain is not None and grain not in GRAINS:
        raise UserError(f'"{grain}" is not a way to group dates. Use one of: {", ".join(GRAINS)}.')
    if bins is None:
        return name, grain, None
    if grain is not None:
        raise UserError(f'"{name}" can be grouped by date or by ranges, not both.')
    numbers = isinstance(bins, list) and all(isinstance(e, (int, float)) and not isinstance(e, bool) for e in bins)
    if not numbers or not bins:
        raise UserError(f'The ranges for "{name}" need at least one number to split at.')
    return name, None, sorted({float(edge) for edge in bins})


def _edge(edge: float) -> str:
    return str(int(edge)) if edge.is_integer() else repr(edge)


def bin_labels(edges: list[float]) -> list[str]:
    """The ordered labels of numeric ranges: "< e0", "e0 to e1", ..., ">= ek"."""
    edges = sorted({float(edge) for edge in edges})
    between = [f"{_edge(low)} to {_edge(high)}" for low, high in zip(edges, edges[1:])]
    return [f"< {_edge(edges[0])}", *between, f">= {_edge(edges[-1])}"]


def _ranges_sql(column: str, edges: list[float], results: list[str]) -> str:
    """CASE that maps a number to the result of its range (results has one more entry than edges)."""
    whens = " ".join(f"WHEN {column} < {lit(edge)} THEN {result}" for edge, result in zip(edges, results))
    return f"(CASE WHEN {column} IS NULL THEN NULL {whens} ELSE {results[-1]} END)"


def _compile(dim: Any, columns: list[dict], table: str | None) -> tuple[str, str, str]:
    """(value SQL, family, order SQL) of a dimension over a relation with these columns."""
    name, grain, edges = _parts(dim)
    column = find_column(columns, name)
    if column is None:
        raise missing_column(name, table)
    ref, fam = qi(column["name"]), column["family"]
    if grain:
        if fam not in ("date", "datetime"):
            raise UserError(
                f'"{name}" is not a date: no {grain}.', "Cast it to Date first."
            )
        if grain == "hour":
            expr, fam = f"hour({ref})", "int"
        elif grain == "dow":
            expr, fam = f"(isodow({ref}) || ' ' || left(dayname({ref}), 3))", "text"
        elif grain in MOMENTS:
            expr, fam = f"date_trunc('{MOMENTS[grain]}', CAST({ref} AS TIMESTAMP))", "datetime"
        elif grain == "day":
            expr, fam = f"CAST({ref} AS DATE)", "date"
        else:
            expr, fam = f"CAST(date_trunc('{grain}', {ref}) AS DATE)", "date"
        return expr, fam, expr
    if edges:
        if fam not in ("int", "decimal"):
            raise UserError(
                f'"{name}" is not a number: no ranges.', "Cast it to a number first."
            )
        labels = [lit(label) for label in bin_labels(edges)]
        positions = [str(i) for i in range(len(edges) + 1)]
        return _ranges_sql(ref, edges, labels), "text", _ranges_sql(ref, edges, positions)
    if fam == "text":
        ref = f"(CASE WHEN trim({ref}, {WS}) = '' THEN NULL ELSE {ref} END)"
    return ref, fam, ref


def dim_sql(dim: Any, columns: list[dict], table: str | None = None) -> tuple[str, str]:
    """(SQL expression, family) of the dimension's value.

    week/month/quarter/year give the first day of the period as a date, dow gives "1 Mon".."7 Sun",
    hour gives 0-23 (the hour of the day, whatever the date), datehour/minute/second give the date-time
    cut off at the hour, the minute or the second, bins give the range label as text. Blank values
    come out as NULL.
    """
    expr, fam, _ = _compile(dim, columns, table)
    return expr, fam


def dim_order_sql(dim: Any, columns: list[dict], table: str | None = None) -> str:
    """SQL that sorts the dimension's segments naturally (ranges by position, not by label)."""
    return _compile(dim, columns, table)[2]


def dim_name(dim: Any) -> str:
    """The column name a table gets for this dimension: region, order_date_week, weight_range."""
    name, grain, edges = _parts(dim)
    return f"{name}_{grain}" if grain else f"{name}_range" if edges else name


def dim_title(dim: Any) -> str:
    """The dimension in a sentence: region, week of order_date, weight range."""
    name, grain, edges = _parts(dim)
    return _GRAIN_TITLE[grain].format(name) if grain else f"{name} range" if edges else name


def dim_label(dim: Any, value: Any) -> str:
    """The label of one segment value, as fetched or as JSON: "(blank)", "Mar 2026", "Q1 2026"."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return BLANK_LABEL
    grain = _parts(dim)[1]
    if grain in ("day", "week", "month", "quarter", "year"):
        try:
            day = value if isinstance(value, date) else date.fromisoformat(str(value)[:10])
        except ValueError:
            return str(value)
        month = _MONTHS[day.month - 1]
        if grain == "month":
            return f"{month} {day.year}"
        if grain == "quarter":
            return f"Q{(day.month - 1) // 3 + 1} {day.year}"
        return str(day.year) if grain == "year" else f"{month} {day.day}, {day.year}"
    if grain in MOMENTS:
        try:
            moment = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        except ValueError:
            return str(value)
        clock = moment.strftime("%H:%M:%S" if grain == "second" else "%H:%M")
        return f"{_MONTHS[moment.month - 1]} {moment.day}, {moment.year} {clock}"
    if grain == "hour" and isinstance(value, int):
        return f"{value:02d}:00"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(cell(value)) if isinstance(value, (date, datetime)) else str(value)
