"""Steps that work on dates and times (SPEC 15.2; date_part is in `app/ops_values.py`).

    date_diff    seconds, minutes, hours, days, weeks, whole months or whole years between two dates,
                 the other one a column, a typed date or today
    date_add     a number of minutes ... years added to a date (a negative number goes back)
    date_text    a date written as text, in one of the listed ways or a typed pattern
    time_zone    a date & time moved from one time zone to another

Each adds a column. Weeks start on Monday. Whole months between two dates count a month once its
day of the month is reached; whole years are twelve whole months. A month added to the 31st lands
on the last day of a shorter month. "Today" is the day (and for hours, minutes and seconds the
moment) the table is worked out, on the clock of the machine that runs Auger; the table is
worked out again when the day changes (`engine._hash`), and stays as it is within the day.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.errors import UserError
from app.ops_base import StepCtx, _choice, _op, _with_new, _words, amount, new_name, number_column
from app.sqlutil import lit, parse_cell, qi

_DATES = ("date", "datetime")


def now() -> datetime:
    """The clock of the machine: the one place "today" is read, by the step below and by the
    engine (a table that counts to today gets the day into its hash, so it is worked out again
    on the next day)."""
    return datetime.now()


def reads_today(steps: list[dict]) -> bool:
    """True when one of the steps (switched on) counts to today."""
    return any(step["op"] == "date_diff" and step.get("enabled", True) and (step.get("params") or {}).get("against") == "today" for step in steps)


def _as(p: dict) -> str:
    return f" as {p['name']}" if p.get("name") else ""


def _date_column(ctx: StepCtx, name: Any) -> dict:
    column = ctx.col(name)
    if column["family"] not in _DATES:
        raise UserError(f'"{column["name"]}" is not a date.', "Cast it to Date first.")
    return column


def _moment(column: dict) -> str:
    return f"CAST({qi(column['name'])} AS TIMESTAMP)"


# ---------------------------------------------------------------- between two dates

_CLOCK = {"hours": 3_600_000_000, "minutes": 60_000_000, "seconds": 1_000_000}  # microseconds in each
_UNITS = ("days", "weeks", "months", "years", *_CLOCK)


def _whole_months(a: str, b: str) -> str:
    return f"((year({b}) - year({a})) * 12 + month({b}) - month({a}) - CASE WHEN day({b}) < day({a}) THEN 1 ELSE 0 END)"


def _typed_date(p: dict) -> str:
    fixed = p.get("date")
    if not isinstance(fixed, str) or not fixed.strip():
        raise UserError("Type the date to count to.")
    try:
        return f"CAST({lit(parse_cell(fixed, 'date'))} AS DATE)"
    except UserError:
        raise UserError(f'"{fixed}" is not a date.', "Type it like 2026-03-15.") from None


@_op("date_diff")
def _date_diff(p: dict, ctx: StepCtx) -> str:
    """From the column to the other date: positive when the other date is later. Days, weeks,
    months and years leave the time of day out (weeks are days / 7, months and years whole ones);
    hours, minutes and seconds keep it, a date standing for its midnight."""
    column = _date_column(ctx, p.get("col"))
    unit = _choice(p, "unit", _UNITS, "days")
    timed = unit in _CLOCK
    against = _choice(p, "against", ("column", "date", "today"), "column")
    if against == "column":
        other = qi(_date_column(ctx, p.get("to"))["name"])
    elif against == "date":
        other = _typed_date(p)
    else:  # the database keeps its own clock on UTC, so the day comes from the machine's
        moment = now()
        other = f"TIMESTAMP {lit(moment.strftime('%Y-%m-%d %H:%M:%S'))}" if timed else f"DATE {lit(moment.strftime('%Y-%m-%d'))}"
    kind = "TIMESTAMP" if timed else "DATE"
    a, b = f"CAST({qi(column['name'])} AS {kind})", f"CAST({other} AS {kind})"
    if timed:
        value = f"(epoch_us({b}) - epoch_us({a})) / {float(_CLOCK[unit])!r}"
    elif unit in ("months", "years"):
        per = " // 12" if unit == "years" else ""
        value = f"CASE WHEN {b} >= {a} THEN {_whole_months(a, b)}{per} ELSE -({_whole_months(b, a)}{per}) END"
    else:
        value = f"({b} - {a})" + (" / 7.0" if unit == "weeks" else "")
    return _with_new(ctx, [(value, new_name(p, ctx, f"{unit}_from_{column['name']}"))], after=column["name"])


@_words("date_diff")
def _say_date_diff(p: dict) -> str:
    to = {"date": p.get("date"), "today": "today"}.get(p.get("against")) or p["to"]
    return f"Date difference {p['col']} to {to} in {p.get('unit', 'days')}{_as(p)}"


# ---------------------------------------------------------------- a date moved

_STEPS = {"seconds": 1_000_000, "minutes": 60_000_000, "hours": 3_600_000_000, "days": 86_400_000_000, "weeks": 604_800_000_000}
_CALENDAR = {"months": "to_months", "years": "to_years"}
ADD_UNITS = (*_STEPS, *_CALENDAR)
_REACH = {**_STEPS, "months": 2_629_746_000_000, "years": 31_556_952_000_000}  # microseconds; an average month / year, for the bound only


@_op("date_add")
def _date_add(p: dict, ctx: StepCtx) -> str:
    """The date moved on by an amount (back by a negative one): a typed number or a number column.
    A date stays a date when whole days, weeks, months or years are added; anything smaller, or a
    number with decimals, makes it a date & time. Months and years take whole numbers (a column's
    decimals are rounded) and keep the day of the month where the month has it."""
    column = _date_column(ctx, p.get("col"))
    unit = _choice(p, "unit", ADD_UNITS, "days")
    if _choice(p, "amount", ("number", "column"), "number") == "number":
        n = amount(p, "n", "the number to add")
        if unit in _CALENDAR and not isinstance(n, int):
            raise UserError(f"The number of {unit} must be a whole number.")
        if abs(n) * _REACH[unit] > 2**63 - 1:  # further than any date & time reaches (2**63 microseconds)
            raise UserError("The number to add is too large.")
        count, is_whole = lit(n), isinstance(n, int)
    else:
        other = number_column(ctx, p.get("other"))
        count, is_whole = qi(other["name"]), other["family"] == "int"
    ref = qi(column["name"])
    if unit in _CALENDAR:
        moved = f"{ref} + {_CALENDAR[unit]}(CAST(round({count}) AS INTEGER))"
        keeps_date = True
    elif is_whole and unit in ("days", "weeks"):
        moved = f"{ref} + to_days(CAST({count} AS INTEGER){' * 7' if unit == 'weeks' else ''})"
        keeps_date = True
    else:
        # in DOUBLE: a DECIMAL product overflows past about 3,000 years of hours
        moved = f"{_moment(column)} + to_microseconds(CAST(round({count} * CAST({float(_STEPS[unit])!r} AS DOUBLE)) AS BIGINT))"
        keeps_date = False
    value = f"CAST({moved} AS DATE)" if keeps_date and column["family"] == "date" else moved
    return _with_new(ctx, [(value, new_name(p, ctx, f"{column['name']}_plus"))], after=column["name"])


@_words("date_add")
def _say_date_add(p: dict) -> str:
    unit = p.get("unit", "days")
    if p.get("amount") == "column":
        return f"Date add: {p['col']} + {p['other']} {unit}{_as(p)}"
    n = p["n"]
    back = isinstance(n, (int, float)) and not isinstance(n, bool) and n < 0
    return f"Date add: {p['col']} {'-' if back else '+'} {-n if back else n} {unit}{_as(p)}"


# ---------------------------------------------------------------- a date as text

FORMATS = {  # {key: (strftime pattern, how 15 March 2026, 14:30 reads in it)}
    "iso": ("%Y-%m-%d", "2026-03-15"),
    "dmy": ("%-d %b %Y", "15 Mar 2026"),
    "mdy": ("%b %-d, %Y", "Mar 15, 2026"),
    "long": ("%-d %B %Y", "15 March 2026"),
    "us": ("%m/%d/%Y", "03/15/2026"),
    "eu": ("%d/%m/%Y", "15/03/2026"),
    "month": ("%b %Y", "Mar 2026"),
    "month_long": ("%B %Y", "March 2026"),
    "year_month": ("%Y-%m", "2026-03"),
    "quarter": ("", "2026 Q1"),
    "week": ("%G-W%V", "2026-W11"),
    "weekday": ("%A", "Sunday"),
    "time": ("%H:%M", "14:30"),
    "date_time": ("%Y-%m-%d %H:%M", "2026-03-15 14:30"),
    "custom": ("", "Typed pattern"),
}
PATTERN_MAX = 100


@_op("date_text")
def _date_text(p: dict, ctx: StepCtx) -> str:
    """The date written out as text. A typed pattern uses the % codes of the date formats
    (%Y year, %m month, %d day, %H hour, %M minute, %b Mar, %A Sunday ...)."""
    column = _date_column(ctx, p.get("col"))
    how = _choice(p, "format", tuple(FORMATS), "iso")
    ref = qi(column["name"])
    if how == "quarter":
        value = f"year({ref}) || ' Q' || quarter({ref})"
    else:
        pattern = FORMATS[how][0]
        if how == "custom":
            pattern = p.get("pattern")
            if not isinstance(pattern, str) or not pattern.strip():
                raise UserError("Type the pattern, for example %d/%m/%Y.")
            if len(pattern) > PATTERN_MAX:
                raise UserError(f"The pattern can be at most {PATTERN_MAX} characters.")
        value = f"strftime({ref}, {lit(pattern)})"
    return _with_new(ctx, [(value, new_name(p, ctx, f"{column['name']}_text"))], after=column["name"])


@_words("date_text")
def _say_date_text(p: dict) -> str:
    how = p.get("format", "iso")
    like = p.get("pattern") if how == "custom" else FORMATS[how][1]
    return f"Format date {p['col']} as {like}{_as(p)}"


# ---------------------------------------------------------------- time zones

ZONES = {  # {the zone's name in the time zone database: its label}; UTC first, then west to east
    "UTC": "UTC",
    "Pacific/Honolulu": "Honolulu",
    "America/Anchorage": "Anchorage",
    "America/Los_Angeles": "Los Angeles (US Pacific)",
    "America/Phoenix": "Phoenix",
    "America/Denver": "Denver (US Mountain)",
    "America/Chicago": "Chicago (US Central)",
    "America/Mexico_City": "Mexico City",
    "America/New_York": "New York (US Eastern)",
    "America/Toronto": "Toronto",
    "America/Bogota": "Bogota",
    "America/Halifax": "Halifax",
    "America/Sao_Paulo": "Sao Paulo",
    "America/Argentina/Buenos_Aires": "Buenos Aires",
    "Atlantic/Reykjavik": "Reykjavik",
    "Europe/Lisbon": "Lisbon",
    "Europe/Dublin": "Dublin",
    "Europe/London": "London",
    "Europe/Amsterdam": "Amsterdam",
    "Europe/Paris": "Paris",
    "Europe/Madrid": "Madrid",
    "Europe/Berlin": "Berlin",
    "Europe/Zurich": "Zurich",
    "Europe/Rome": "Rome",
    "Europe/Stockholm": "Stockholm",
    "Europe/Warsaw": "Warsaw",
    "Africa/Lagos": "Lagos",
    "Africa/Johannesburg": "Johannesburg",
    "Africa/Cairo": "Cairo",
    "Europe/Athens": "Athens",
    "Europe/Helsinki": "Helsinki",
    "Europe/Kyiv": "Kyiv",
    "Europe/Istanbul": "Istanbul",
    "Asia/Jerusalem": "Jerusalem",
    "Africa/Nairobi": "Nairobi",
    "Asia/Riyadh": "Riyadh",
    "Europe/Moscow": "Moscow",
    "Asia/Dubai": "Dubai",
    "Asia/Karachi": "Karachi",
    "Asia/Kolkata": "India",
    "Asia/Dhaka": "Dhaka",
    "Asia/Bangkok": "Bangkok",
    "Asia/Jakarta": "Jakarta",
    "Asia/Ho_Chi_Minh": "Ho Chi Minh City",
    "Asia/Singapore": "Singapore",
    "Asia/Hong_Kong": "Hong Kong",
    "Asia/Shanghai": "China",
    "Asia/Manila": "Manila",
    "Australia/Perth": "Perth",
    "Asia/Seoul": "Seoul",
    "Asia/Tokyo": "Tokyo",
    "Australia/Adelaide": "Adelaide",
    "Australia/Brisbane": "Brisbane",
    "Australia/Sydney": "Sydney",
    "Pacific/Auckland": "Auckland",
}


@_op("time_zone")
def _time_zone(p: dict, ctx: StepCtx) -> str:
    """The clock time of one zone as the clock time of another, summer time included. A time
    that the clocks skipped in spring is read as the hour after it; one that came twice in
    autumn as the second of the two (winter time)."""
    column = ctx.col(p.get("col"))
    if column["family"] != "datetime":
        raise UserError(f'"{column["name"]}" is not a date & time.', "Cast it to Date & time first.")
    was, to = _choice(p, "from", tuple(ZONES), "UTC"), _choice(p, "to", tuple(ZONES), "America/New_York")
    value = f"CAST(timezone({lit(to)}, timezone({lit(was)}, {qi(column['name'])})) AS TIMESTAMP)"
    made = f"{column['name']}_{ZONES[to].split(' (')[0].lower().replace(' ', '_')}"
    return _with_new(ctx, [(value, new_name(p, ctx, made))], after=column["name"])


@_words("time_zone")
def _say_time_zone(p: dict) -> str:
    was, to = (p.get(key, default) for key, default in (("from", "UTC"), ("to", "America/New_York")))
    return f"Convert time zone of {p['col']}: {was} to {to}{_as(p)}"
