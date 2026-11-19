"""The date options added for parity (ops-gap D1-D6): more parts and the starts / ends of periods,
a date moved by an amount, more units between two dates and "today", a date written as text, a
time moved between time zones, and counts since 1970 read as dates. Expected values come from
Python's own calendar (datetime, calendar, zoneinfo), never from the database."""

from __future__ import annotations

import calendar
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app import catalog, ops_dates, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, column, names, status
from tests.verification.ops.test_ops_kit import new_column, same

HEADER = ["id", "day", "at", "due", "n", "x"]
ROWS = [
    ["a", "2026-03-15", "2026-03-15 14:30:45", "2026-04-15", "3", "1.5"],  # a Sunday
    ["b", "2024-02-29", "2024-02-29 23:59:59", "2025-02-28", "-1", "-0.25"],  # leap day
    ["c", "2026-01-01", "2026-01-01 00:00:00", "2025-12-31", "0", "0"],  # a Thursday, first of everything
    ["d", "2026-12-31", "2026-12-31 12:00:00", "2027-12-31", "12", "36"],
    ["e", None, None, "2026-06-30", "5", None],
    ["f", "2026-08-31", "2026-08-31 06:05:00", None, None, "2.75"],
    ["g", "2025-12-29", "2025-12-29 01:00:00", "2026-01-05", "400", "0.5"],  # ISO week 1 of 2026, a Monday
    ["h", "2026-03-08", "2026-03-08 02:30:00", "2026-03-08", "1", "24"],  # the hour US clocks skip
    ["i", "2026-11-01", "2026-11-01 01:30:00", "2026-10-31", "-30", "-48"],  # the hour US clocks repeat
    ["j", "2026-05-31", "2026-05-31 18:00:00", "2026-06-30", "1", "0.001"],
]
TYPES = {"day": "date", "at": "datetime", "due": "date", "n": "int", "x": "decimal"}
DAY = [None if row[1] is None else date.fromisoformat(row[1]) for row in ROWS]
AT = [None if row[2] is None else datetime.fromisoformat(row[2]) for row in ROWS]
DUE = [None if row[3] is None else date.fromisoformat(row[3]) for row in ROWS]
N = [None if row[4] is None else int(row[4]) for row in ROWS]
X = [None if row[5] is None else float(row[5]) for row in ROWS]


@pytest.fixture
def cal(case) -> str:
    return add_table(case, "cal", HEADER, ROWS, types=TYPES)


def each(values: list, work) -> list:
    return [None if value is None else work(value) for value in values]


def midnight(day: date) -> datetime:
    return datetime.combine(day, time())


def month_end(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def quarter_end(day: date) -> date:
    last = ((day.month - 1) // 3) * 3 + 3
    return date(day.year, last, calendar.monthrange(day.year, last)[1])


# ---------------------------------------------------------------- D1: parts, starts and ends

PART_OF_A_DAY = {
    "weekday_number": lambda d: d.isoweekday(),
    "day_of_year": lambda d: d.timetuple().tm_yday,
    "date": lambda d: d,
    "year_start": lambda d: date(d.year, 1, 1),
    "week_end": lambda d: d + timedelta(days=7 - d.isoweekday()),
    "month_end": month_end,
    "quarter_end": quarter_end,
    "year_end": lambda d: date(d.year, 12, 31),
    "unix": lambda d: calendar.timegm(d.timetuple()),
}
PART_OF_A_MOMENT = {
    "hour": lambda t: t.hour,
    "minute": lambda t: t.minute,
    "hour_start": lambda t: t.replace(minute=0, second=0, microsecond=0),
    "date": lambda t: t.date(),
    "day_of_year": lambda t: t.timetuple().tm_yday,
    "month_end": lambda t: month_end(t.date()),
    "week_end": lambda t: t.date() + timedelta(days=7 - t.isoweekday()),
    "unix": lambda t: calendar.timegm(t.timetuple()),
}


@pytest.mark.parametrize("part", sorted(PART_OF_A_DAY))
def test_new_parts_of_a_date(case, cal, part):
    assert new_column(case, cal, "date_part", col="day", part=part) == each(DAY, PART_OF_A_DAY[part])


@pytest.mark.parametrize("part", sorted(PART_OF_A_MOMENT))
def test_new_parts_of_a_date_and_time(case, cal, part):
    assert new_column(case, cal, "date_part", col="at", part=part) == each(AT, PART_OF_A_MOMENT[part])


def test_the_time_parts_of_a_plain_date_are_midnight(case, cal):
    assert new_column(case, cal, "date_part", col="day", part="hour") == each(DAY, lambda d: 0)
    assert new_column(case, cal, "date_part", col="day", part="minute") == each(DAY, lambda d: 0)
    assert new_column(case, cal, "date_part", col="day", part="hour_start") == each(DAY, midnight)


def test_the_parts_have_the_expected_kinds_and_every_one_is_in_the_catalog(case, cal):
    for part in ("hour", "day_of_year", "unix", "hour_start", "month_end", "date"):
        add_step(case, cal, "date_part", col="at", part=part, name=part)
    kinds = {c["name"]: c["family"] for c in status(case, cal)["columns"]}
    assert [kinds[p] for p in ("hour", "day_of_year", "unix", "hour_start", "month_end", "date")] == ["int", "int", "int", "datetime", "date", "date"]
    offered = {option["value"]: option["label"] for f in catalog.step("date_part")["fields"] if f["name"] == "part" for option in f["options"]}
    assert set(PART_OF_A_DAY) | set(PART_OF_A_MOMENT) <= set(offered)
    assert offered["month_end"] == "End of month" and offered["unix"] == "Unix timestamp" and offered["day_of_year"] == "Day of year"
    assert steps.describe({"op": "date_part", "params": {"col": "day", "part": "quarter_end"}}) == "End of quarter of day"
    for old in ("year", "quarter", "month", "month_name", "week", "weekday", "day", "week_start", "month_start", "quarter_start"):
        assert old in offered  # what a saved recipe may hold


# ---------------------------------------------------------------- D2: a date moved by an amount


def months_on(moment, months: int):
    """The same day of the month `months` later; the last day of a shorter month."""
    index = moment.year * 12 + moment.month - 1 + months
    year, month = divmod(index, 12)
    day = min(moment.day, calendar.monthrange(year, month + 1)[1])
    return moment.replace(year=year, month=month + 1, day=day)


@pytest.mark.parametrize("n", [1, 7, -1, -45, 0, 366])
@pytest.mark.parametrize("unit", ["days", "weeks"])
def test_whole_days_and_weeks_added_to_a_date_give_a_date(case, cal, n, unit):
    got = new_column(case, cal, "date_add", col="day", n=n, unit=unit)
    assert got == each(DAY, lambda d: d + timedelta(**{unit: n}))
    assert all(type(value) is date for value in got if value is not None)


@pytest.mark.parametrize("n", [1, -1, 12, -13, 6])
@pytest.mark.parametrize("unit, per", [("months", 1), ("years", 12)])
def test_months_and_years_keep_the_day_of_the_month_where_they_can(case, cal, n, unit, per):
    assert new_column(case, cal, "date_add", col="day", n=n, unit=unit) == each(DAY, lambda d: months_on(d, n * per))
    assert new_column(case, cal, "date_add", col="at", n=n, unit=unit) == each(AT, lambda t: months_on(t, n * per))


@pytest.mark.parametrize("n, unit", [(90, "seconds"), (-30, "minutes"), (36, "hours"), (1.5, "hours"), (0.5, "days"), (-2.25, "weeks"), (2, "days")])
def test_smaller_units_and_decimals_give_a_date_and_time(case, cal, n, unit):
    assert new_column(case, cal, "date_add", col="at", n=n, unit=unit) == each(AT, lambda t: t + timedelta(**{unit: n}))
    if unit not in ("days", "weeks") or n != int(n):
        got = new_column(case, cal, "date_add", col="day", n=n, unit=unit)
        assert got == each(DAY, lambda d: midnight(d) + timedelta(**{unit: n}))
        assert all(type(value) is datetime for value in got if value is not None)


@pytest.mark.parametrize("unit", ["days", "weeks", "hours", "months", "years"])
def test_the_amount_can_come_from_a_column(case, cal, unit):
    def moved(start, amount):
        if start is None or amount is None:
            return None
        if unit in ("months", "years"):
            return months_on(start, amount * (12 if unit == "years" else 1))
        return start + timedelta(**{unit: amount})

    small = [None if n is None else max(min(n, 40), -40) for n in N]  # 400 years on would leave the calendar
    add_step(case, cal, "math", col="n", fn="plus", n=0, name="k")
    add_step(case, cal, "clip", col="k", low=-40, high=40)
    got = new_column(case, cal, "date_add", col="day", amount="column", other="k", unit=unit)
    want = [moved(midnight(d) if unit == "hours" and d else d, k) for d, k in zip(DAY, small)]
    assert got == want


def test_a_decimal_column_of_days_is_exact_and_of_months_is_rounded(case, cal):
    got = new_column(case, cal, "date_add", col="day", amount="column", other="x", unit="days")
    assert got == [None if d is None or x is None else midnight(d) + timedelta(days=x) for d, x in zip(DAY, X)]
    months = new_column(case, cal, "date_add", col="day", amount="column", other="x", unit="months")
    rounded = {1.5: 2, -0.25: 0, 0.0: 0, 36.0: 36, 2.75: 3, 0.5: 1, 24.0: 24, -48.0: -48, 0.001: 0}  # halves away from zero
    assert months == [None if d is None or x is None else months_on(d, rounded[x]) for d, x in zip(DAY, X)]


def test_add_to_date_names_sentences_and_refusals(case, cal):
    add_step(case, cal, "date_add", col="day", n=7)
    add_step(case, cal, "date_add", col="day", n=1, unit="months", name="next month")
    assert names(case, cal)[1:4] == ["day", "next month", "day_plus"]
    said = steps.describe
    assert said({"op": "date_add", "params": {"col": "day", "n": 7}}) == "Date add: day + 7 days"
    assert said({"op": "date_add", "params": {"col": "day", "n": -2, "unit": "weeks", "name": "before"}}) == "Date add: day - 2 weeks as before"
    assert said({"op": "date_add", "params": {"col": "day", "amount": "column", "other": "n", "unit": "hours"}}) == "Date add: day + n hours"
    for params, message in [
        ({"col": "day"}, "Type the number to add."),
        ({"col": "day", "n": 1.5, "unit": "months"}, "The number of months must be a whole number."),
        ({"col": "day", "n": 2.5, "unit": "years"}, "The number of years must be a whole number."),
        ({"col": "n", "n": 1}, '"n" is not a date.'),
        ({"col": "day", "amount": "column", "other": "id"}, '"id" is not a number.'),
        ({"col": "day", "amount": "column"}, "Pick a column."),
    ]:
        with pytest.raises(UserError) as refused:
            add_step(case, cal, "date_add", **params)
        assert refused.value.message == message, params
    with pytest.raises(UserError):
        add_step(case, cal, "date_add", col="day", n=1, unit="decades")


# ---------------------------------------------------------------- D3: more units between dates, and today


def whole_months(a: date, b: date) -> int:
    if b < a:
        return -whole_months(b, a)
    return (b.year - a.year) * 12 + b.month - a.month - (1 if b.day < a.day else 0)


def whole_years(a: date, b: date) -> int:
    if b < a:
        return -whole_years(b, a)
    return whole_months(a, b) // 12


def test_whole_years_between_two_dates(case, cal):
    got = new_column(case, cal, "date_diff", col="day", to="due", unit="years")
    assert got == [None if a is None or b is None else whole_years(a, b) for a, b in zip(DAY, DUE)]
    assert got[1] == 0 and got[3] == 1  # 29 Feb 2024 to 28 Feb 2025 is not yet a year; 31 Dec to 31 Dec is one
    fixed = new_column(case, cal, "date_diff", col="day", against="date", date="2030-06-15", unit="years")
    assert fixed == each(DAY, lambda d: whole_years(d, date(2030, 6, 15)))
    back = new_column(case, cal, "date_diff", col="day", against="date", date="2020-03-15", unit="years")
    assert back == each(DAY, lambda d: whole_years(d, date(2020, 3, 15))) and back[0] == -6


@pytest.mark.parametrize("unit, size", [("hours", 3600), ("minutes", 60), ("seconds", 1)])
def test_hours_minutes_and_seconds_keep_the_time_of_day(case, cal, unit, size):
    got = new_column(case, cal, "date_diff", col="at", to="due", unit=unit)
    want = [None if a is None or b is None else (midnight(b) - a).total_seconds() / size for a, b in zip(AT, DUE)]
    same([None if value is None else float(value) for value in got], want)
    fixed = new_column(case, cal, "date_diff", col="at", against="date", date="2026-03-16", unit=unit)
    same([None if v is None else float(v) for v in fixed], each(AT, lambda t: (datetime(2026, 3, 16) - t).total_seconds() / size))
    assert float(fixed[0]) == pytest.approx((9 * 3600 + 29 * 60 + 15) / size)  # 14:30:45 to midnight


def test_against_today(case, cal):
    before = date.today()
    days = new_column(case, cal, "date_diff", col="day", against="today")
    months = new_column(case, cal, "date_diff", col="day", against="today", unit="months")
    years = new_column(case, cal, "date_diff", col="day", against="today", unit="years")
    hours = new_column(case, cal, "date_diff", col="at", against="today", unit="hours")
    now, today = datetime.now(), date.today()
    if today != before:
        pytest.skip("midnight passed while the test ran")
    assert days == each(DAY, lambda d: (today - d).days)
    assert months == each(DAY, lambda d: whole_months(d, today))
    assert years == each(DAY, lambda d: whole_years(d, today))
    for got, moment in zip(hours, AT):
        if moment is not None:
            assert float(got) == pytest.approx((now - moment).total_seconds() / 3600, abs=0.1)
    assert steps.describe({"op": "date_diff", "params": {"col": "day", "against": "today", "unit": "years"}}) == "Date difference day to today in years"
    add_step(case, cal, "date_diff", col="day", against="today", to="nonsense", date="nonsense")  # the other two are not looked at


def test_the_older_units_still_work_the_same(case, cal):
    days = new_column(case, cal, "date_diff", col="day", to="due")
    assert days == [None if a is None or b is None else (b - a).days for a, b in zip(DAY, DUE)]
    weeks = new_column(case, cal, "date_diff", col="at", to="due", unit="weeks")  # the time of day is left out
    same([None if v is None else float(v) for v in weeks], [None if a is None or b is None else (b - a).days / 7 for a, b in zip(DAY, DUE)])
    months = new_column(case, cal, "date_diff", col="day", to="due", unit="months")
    assert months == [None if a is None or b is None else whole_months(a, b) for a, b in zip(DAY, DUE)]
    assert names(case, cal)[2:5] == ["months_from_day", "days_from_day", "at"]


# ---------------------------------------------------------------- D4: a date as text

WRITTEN = {
    "iso": lambda t: t.strftime("%Y-%m-%d"),
    "dmy": lambda t: f"{t.day} {t.strftime('%b %Y')}",
    "mdy": lambda t: f"{t.strftime('%b')} {t.day}, {t.year}",
    "long": lambda t: f"{t.day} {t.strftime('%B %Y')}",
    "us": lambda t: t.strftime("%m/%d/%Y"),
    "eu": lambda t: t.strftime("%d/%m/%Y"),
    "month": lambda t: t.strftime("%b %Y"),
    "month_long": lambda t: t.strftime("%B %Y"),
    "year_month": lambda t: t.strftime("%Y-%m"),
    "quarter": lambda t: f"{t.year} Q{(t.month - 1) // 3 + 1}",
    "week": lambda t: "{}-W{:02d}".format(*t.isocalendar()[:2]),
    "weekday": lambda t: calendar.day_name[t.weekday()],
    "time": lambda t: t.strftime("%H:%M"),
    "date_time": lambda t: t.strftime("%Y-%m-%d %H:%M"),
}


@pytest.mark.parametrize("how", sorted(WRITTEN))
def test_a_date_written_as_text(case, cal, how):
    assert new_column(case, cal, "date_text", col="at", format=how) == each(AT, WRITTEN[how])
    assert new_column(case, cal, "date_text", col="day", format=how) == each(DAY, lambda d: WRITTEN[how](midnight(d)))


def test_the_examples_in_the_list_are_what_15_march_2026_gives(case):
    nid = add_table(case, "one", ["at"], [["2026-03-15 14:30:00"]], types={"at": "datetime"})
    offered = {option["value"]: option["label"] for f in catalog.step("date_text")["fields"] if f["name"] == "format" for option in f["options"]}
    assert set(offered) == set(WRITTEN) | {"custom"} and offered["custom"] == "Typed pattern"
    for how in WRITTEN:
        assert new_column(case, nid, "date_text", col="at", format=how) == [offered[how]], how


def test_a_typed_pattern_names_and_refusals(case, cal):
    got = new_column(case, cal, "date_text", col="at", format="custom", pattern="%d.%m.%y at %Hh")
    assert got == each(AT, lambda t: t.strftime("%d.%m.%y at %Hh"))
    assert new_column(case, cal, "date_text", col="day") == each(DAY, lambda d: d.isoformat())  # the first of the list when none is picked
    assert names(case, cal)[1:3] == ["day", "day_text"]
    kinds = {c["name"]: c["family"] for c in status(case, cal)["columns"]}
    assert kinds["day_text"] == kinds["at_text"] == "text"
    said = steps.describe
    assert said({"op": "date_text", "params": {"col": "day", "format": "month"}}) == "Format date day as Mar 2026"
    assert said({"op": "date_text", "params": {"col": "day", "format": "custom", "pattern": "%Y/%m", "name": "ym"}}) == "Format date day as %Y/%m as ym"
    for params, message in [
        ({"col": "day", "format": "custom"}, "Type the pattern, for example %d/%m/%Y."),
        ({"col": "day", "format": "custom", "pattern": "  "}, "Type the pattern, for example %d/%m/%Y."),
        ({"col": "day", "format": "custom", "pattern": "%Y" * 60}, "The pattern can be at most 100 characters."),
        ({"col": "id"}, '"id" is not a date.'),
    ]:
        with pytest.raises(UserError) as refused:
            add_step(case, cal, "date_text", **params)
        assert refused.value.message == message
    with pytest.raises(UserError):
        add_step(case, cal, "date_text", col="day", format="roman")


# ---------------------------------------------------------------- D5: time zones


def moved(moment: datetime, was: str, to: str) -> datetime:
    return moment.replace(tzinfo=ZoneInfo(was)).astimezone(ZoneInfo(to)).replace(tzinfo=None)


@pytest.mark.parametrize(
    "was, to",
    [("UTC", "America/New_York"), ("UTC", "America/Chicago"), ("UTC", "Asia/Kolkata"), ("Europe/London", "Asia/Tokyo"),
     ("Australia/Sydney", "UTC"), ("Asia/Tokyo", "America/Los_Angeles"), ("Europe/Berlin", "UTC"), ("UTC", "UTC")],
)  # fmt: skip
def test_a_time_moved_between_zones_follows_summer_time(case, cal, was, to):
    assert new_column(case, cal, "time_zone", col="at", **{"from": was, "to": to}) == each(AT, lambda t: moved(t, was, to))


def test_times_the_clocks_skip_or_repeat(case, cal):
    got = new_column(case, cal, "time_zone", col="at", **{"from": "America/Chicago", "to": "UTC"})
    assert got[8] == datetime(2026, 11, 1, 7, 30)  # 01:30 came twice on the night the clocks went back: read as the second, winter time
    assert got[7] == datetime(2026, 3, 8, 8, 30)  # 02:30 does not exist that night: read as 03:30 summer time
    others = [i for i in range(len(AT)) if i not in (7, 8)]
    assert [got[i] for i in others] == [None if AT[i] is None else moved(AT[i], "America/Chicago", "UTC") for i in others]


def test_every_zone_of_the_list_is_one_the_database_and_python_agree_on(case):
    nid = add_table(case, "noon", ["at"], [["2026-01-15 12:00:00"], ["2026-07-15 12:00:00"]], types={"at": "datetime"})
    noon = [datetime(2026, 1, 15, 12), datetime(2026, 7, 15, 12)]
    assert list(ops_dates.ZONES)[0] == "UTC" and len(set(ops_dates.ZONES.values())) == len(ops_dates.ZONES)
    for zone in ops_dates.ZONES:
        add_step(case, nid, "time_zone", col="at", to=zone, name="there")
        assert column(case, nid, "there") == [moved(t, "UTC", zone) for t in noon], zone
    fields = {f["name"]: f for f in catalog.step("time_zone")["fields"]}
    assert [option["value"] for option in fields["from"]["options"]] == list(ops_dates.ZONES) == [option["value"] for option in fields["to"]["options"]]
    assert fields["col"]["families"] == ["datetime"]


def test_time_zone_names_sentences_and_refusals(case, cal):
    add_step(case, cal, "time_zone", col="at", to="America/New_York")
    add_step(case, cal, "time_zone", col="at", **{"from": "Europe/Paris", "to": "Asia/Hong_Kong"})
    assert names(case, cal)[2:5] == ["at", "at_hong_kong", "at_new_york"]
    assert column(case, cal, "at_new_york") == each(AT, lambda t: moved(t, "UTC", "America/New_York"))  # from UTC when not said
    said = steps.describe({"op": "time_zone", "params": {"col": "at", "from": "UTC", "to": "America/Chicago", "name": "local"}})
    assert said == "Convert time zone of at: UTC to America/Chicago as local"
    for params, message in [
        ({"col": "day", "to": "UTC"}, '"day" is not a date & time.'),
        ({"col": "id", "to": "UTC"}, '"id" is not a date & time.'),
    ]:
        with pytest.raises(UserError) as refused:
            add_step(case, cal, "time_zone", **params)
        assert refused.value.message == message
    for bad in ({"from": "Mars/Olympus"}, {"to": "EST5"}, {"to": "'; DROP TABLE x; --"}):
        with pytest.raises(UserError):
            add_step(case, cal, "time_zone", col="at", **bad)


# ---------------------------------------------------------------- D6: counts since 1970

STAMPS = [1773585045, 0, -86400, 1709251199, 4102444799, 951782400]  # 2026-03-15 14:30:45 UTC, 1970, the day before, ...


def utc(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, timezone.utc).replace(tzinfo=None)


@pytest.mark.parametrize("unit, per", [("s", 1), ("ms", 1000)])
@pytest.mark.parametrize("stored", ["text", "int", "decimal"])
def test_a_count_since_1970_is_read_as_a_date(case, unit, per, stored):
    cells = [[str(stamp * per)] for stamp in STAMPS] + [[None], ["soon"]]
    nid = add_table(case, "log", ["t"], cells + ([] if stored != "text" else [["2026-03-15 14:30:45"]]))
    if stored != "text":  # a column that is a number already, as a file usually arrives
        add_step(case, nid, "filter", where={"col": "t", "op": "!=", "value": "soon"})
        add_step(case, nid, "set_types", columns={"t": stored})
        add_step(case, nid, "set_types", columns={"t": {"to": "datetime", "unix": unit}})
        assert column(case, nid, "t") == [utc(stamp) for stamp in STAMPS] + [None]
        return
    add_step(case, nid, "set_types", columns={"t": {"to": "datetime", "unix": unit}})
    assert column(case, nid, "t") == [utc(stamp) for stamp in STAMPS] + [None, None, datetime(2026, 3, 15, 14, 30, 45)]


def test_counts_since_1970_as_days_with_fractions_and_out_of_range(case):
    cells = [["1773585045.5"], [" 1773585045 "], ["1e9"], ["99999999999999"], ["-2208988801"], ["-2208988800"], ["4133980799"], ["4133980800"], ["12:30"]]
    nid = add_table(case, "log", ["t", "d"], [[cell[0], cell[0]] for cell in cells])
    add_step(case, nid, "set_types", columns={"t": {"to": "datetime", "unix": "s"}, "d": {"to": "date", "unix": "s"}})
    half = datetime(2026, 3, 15, 14, 30, 45, 500000)
    assert column(case, nid, "t") == [half, half.replace(microsecond=0), None, None, None, datetime(1900, 1, 1), datetime(2100, 12, 31, 23, 59, 59), None, None]
    assert column(case, nid, "d") == [date(2026, 3, 15), date(2026, 3, 15), None, None, None, date(1900, 1, 1), date(2100, 12, 31), None, None]
    milli = add_table(case, "ms", ["t"], [["1773585045500"], ["1773585045"]])
    add_step(case, milli, "set_types", columns={"t": {"to": "datetime", "unix": "ms"}})
    assert column(case, milli, "t") == [half, utc(1773585.045)]  # the same digits read as milliseconds are a day in 1970


def test_the_cells_a_count_cannot_read_are_counted_as_lost_and_a_wrong_unit_is_refused(case):
    from app import engine

    nid = add_table(case, "log", ["t"], [["1773585045"], ["soon"], [None], ["later"]])
    sid = add_step(case, nid, "set_types", columns={"t": {"to": "date", "unix": "s"}})
    assert engine.effects(case, nid)[sid]["lost"] == {"t": 2}
    with pytest.raises(UserError) as refused:
        add_step(case, nid, "set_types", columns={"t": {"to": "datetime", "unix": "minutes"}})
    assert "seconds or in milliseconds" in refused.value.message


def test_a_date_goes_back_to_its_count_with_the_part_seconds_since_1970(case):
    nid = add_table(case, "log", ["t"], [[str(stamp)] for stamp in STAMPS])
    add_step(case, nid, "set_types", columns={"t": {"to": "datetime", "unix": "s"}})
    assert new_column(case, nid, "date_part", col="t", part="unix") == STAMPS
