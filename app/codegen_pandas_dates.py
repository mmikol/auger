"""pandas for the steps of app/ops_dates.py (SPEC 33): Date difference, Date add, Format date,
Convert time zone. Dates go through .dt; a date column is read as midnight where a moment is
needed (pd.to_datetime), as the engine does."""

from __future__ import annotations

from app import ops_dates
from app.codegen_pandas import Cell, col, emits, py, q
from app.codegen_pandas_values import _HALF_AWAY, added
from app.ops_base import StepCtx, _choice, amount, number_column
from app.sqlutil import parse_cell

_PER = {"hours": 3600, "minutes": 60, "seconds": 1}


def _moments(column: dict, cell: Cell, name: str, timed: bool) -> str:
    """`name` = the column as pandas moments: whole days (time of day left out) unless `timed`."""
    x = col(column["name"])
    if column["family"] == "datetime" and not timed:
        cell.add(f"{name} = pd.to_datetime({x}).dt.normalize()  # the day only")
    else:
        cell.add(f"{name} = pd.to_datetime({x})")
    return name


@emits("date_diff")
def _date_diff(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ops_dates._date_column(ctx, p.get("col"))
    unit = _choice(p, "unit", ops_dates._UNITS, "days")
    timed = unit in ops_dates._CLOCK
    against = _choice(p, "against", ("column", "date", "today"), "column")
    start = _moments(column, cell, "start", timed)
    if against == "column":
        end = _moments(ops_dates._date_column(ctx, p.get("to")), cell, "end", timed)
    elif against == "date":
        ops_dates._typed_date(p)  # refuses a date that does not read
        cell.add(f"end = pd.Series(pd.Timestamp({q(str(parse_cell(p['date'], 'date')))}), index=df.index)")
        end = "end"
    else:
        cell.add('end = pd.Series(pd.Timestamp.now().floor("s"), index=df.index)' if timed else "end = pd.Series(pd.Timestamp.today().normalize(), index=df.index)")
        end = "end"
    if timed:
        value, natural = f"(end - start).dt.total_seconds() / {_PER[unit]}", None
    elif unit in ("months", "years"):  # whole months: one counts once its day of the month is reached
        cell.add("ahead = (end.dt.year - start.dt.year) * 12 + end.dt.month - start.dt.month - (end.dt.day < start.dt.day)")
        cell.add("back = (start.dt.year - end.dt.year) * 12 + start.dt.month - end.dt.month - (start.dt.day < end.dt.day)")
        if unit == "years":
            value, natural = "(ahead // 12).where(end >= start, -(back // 12))", None
        else:
            value, natural = "ahead.where(end >= start, -back)", None
    else:
        value, natural = "(end - start).dt.days" + (" / 7" if unit == "weeks" else ""), None
    return added(p, ctx, cell, value, f"{unit}_from_{column['name']}", column["name"], natural)


@emits("date_add")
def _date_add(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ops_dates._date_column(ctx, p.get("col"))
    unit = _choice(p, "unit", ops_dates.ADD_UNITS, "days")
    ops_dates._date_add(p, ctx)  # the engine's refusals
    x = col(column["name"])
    dated = column["family"] == "date"
    if _choice(p, "amount", ("number", "column"), "number") == "number":
        n = amount(p, "n", "the number to add")
        count, is_whole = py(n), isinstance(n, int)
    else:
        other = number_column(ctx, p.get("other"))
        count, is_whole = col(other["name"]), other["family"] == "int"
    calendar = unit in ops_dates._CALENDAR
    if calendar and count.startswith("df["):  # a number per row: whole months, the day kept inside the month
        cell.need("import numpy as np")
        cell.helper(_HALF_AWAY)
        cell.add(f"counts = round_half_away({count})")
        per = " * 12" if unit == "years" else ""
        moved = f"[day + pd.DateOffset(months=int(n){per}) if pd.notna(day) and pd.notna(n) else None for day, n in zip({x if dated else f'pd.to_datetime({x})'}, counts)]"
        value = f"pd.Series({moved}, index=df.index)"
    elif calendar:
        moved = f"pd.DateOffset({unit}={count})"
        value = f"{x} + {moved}" if dated else f"pd.to_datetime({x}) + {moved}  # the day is kept inside the month"
    elif is_whole and unit in ("days", "weeks"):
        days = f"{count} * 7" if unit == "weeks" else count
        value = f'(pd.to_datetime({x}) + pd.to_timedelta({days}, unit="D"))' + (".dt.date" if dated else "")
    else:
        cell.need("import numpy as np")
        cell.helper(_HALF_AWAY)
        micro = ops_dates._STEPS[unit]
        value = f'pd.to_datetime({x}) + pd.to_timedelta(round_half_away({count} * {micro:_}), unit="us")'
    if "  #" in value:
        value, said = value.split("  #", 1)
        cell.add(f"#{said}")
    return added(p, ctx, cell, value, f"{column['name']}_plus", column["name"], None)


@emits("date_text")
def _date_text(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ops_dates._date_column(ctx, p.get("col"))
    how = _choice(p, "format", tuple(ops_dates.FORMATS), "iso")
    ops_dates._date_text(p, ctx)  # refuses an empty or long pattern
    x = col(column["name"])
    if how == "quarter":
        value = f'{x}.dt.year.astype("string[pyarrow]") + " Q" + {x}.dt.quarter.astype("string[pyarrow]")'
    else:
        pattern = p["pattern"] if how == "custom" else ops_dates.FORMATS[how][0]
        value = f"pd.to_datetime({x}).dt.strftime({q(pattern)})"
    return added(p, ctx, cell, value, f"{column['name']}_text", column["name"], None)


@emits("time_zone")
def _time_zone(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ctx.col(p.get("col"))
    ops_dates._time_zone(p, ctx)  # refuses a column that is not a date & time, a zone not listed
    was, to = p.get("from", "UTC"), p.get("to", "America/New_York")
    cell.add("# a time the clocks skipped reads as the hour after it; one they passed twice as the second (winter time)")
    local = f'pd.to_datetime({col(column["name"])}).dt.tz_localize({q(was)}, ambiguous=False, nonexistent=pd.Timedelta("1h"))'
    value = f"{local}.dt.tz_convert({q(to)}).dt.tz_localize(None)"
    made = f"{column['name']}_{ops_dates.ZONES[to].split(' (')[0].lower().replace(' ', '_')}"
    return added(p, ctx, cell, value, made, column["name"], None)
