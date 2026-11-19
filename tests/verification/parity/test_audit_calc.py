"""Audit of Calculate (gap list W1-W4, D1-D6, C1-C4) through the HTTP API.

Windows: a table with a blank number, a negative one, two rows on one day, two equal numbers, a
group of one row, a blank group and a blank date, in an order that is not the order of the dates.
Every expected column comes from the plain Python loops below (`Window`), or is written out.
Dates: a leap day, month and year ends, the first day of a year, the Monday of ISO week 1 that
lies in the year before, the two nights the clocks change in New York. Expected values come from
`datetime`, `calendar` and `zoneinfo`. Math: zero, negatives, blanks, a half, whole numbers.
"""

from __future__ import annotations

import calendar
import math
import statistics
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app import ops_dates
from tests.verification.parity.test_audit_kit import api, close, plain  # noqa: F401 - fixture

# ====================================================================== windows

W_HEADER = ["id", "g", "d", "x"]
W_ROWS = [
    ["1", "a", "2026-01-01", "10"],
    ["2", "a", "2026-01-02", None],
    ["3", "a", "2026-01-03", "-4"],
    ["4", "a", "2026-01-03", "6"],
    ["5", "a", "2026-01-10", "2"],
    ["6", "b", "2026-01-31", "5"],
    ["7", "b", "2026-02-28", "5"],
    ["8", "b", "2026-03-31", "0"],
    ["9", None, "2026-01-05", "7"],
    ["10", "c", None, "3"],
    ["11", "a", "2026-01-08", "1"],
]
BY_DAY = [{"col": "d", "dir": "asc"}]


class Row:
    def __init__(self, place: int, cells: list) -> None:
        self.place, self.id, self.g = place, cells[0], cells[1]
        self.d = None if cells[2] is None else date.fromisoformat(cells[2])
        self.x = None if cells[3] is None else float(cells[3])


TABLE = [Row(place, cells) for place, cells in enumerate(W_ROWS)]


def groups(by_group: bool, by_day: bool) -> list[list[Row]]:
    """The rows of each group in the order the step walks them: by day (blank days last, rows of
    one day as they stand in the table), or as they stand."""
    found: dict = {}
    for row in TABLE:
        found.setdefault(row.g if by_group else "", []).append(row)
    if by_day:
        return [sorted(rows, key=lambda r: (r.d is None, r.d or date.min, r.place)) for rows in found.values()]
    return list(found.values())


def in_table_order(values: dict) -> list:
    return [values[row.id] for row in TABLE]


def summed(fn: str, numbers: list[float]):
    if fn == "count":
        return len(numbers)
    if not numbers:
        return None
    if fn == "spread":
        return statistics.stdev(numbers) if len(numbers) > 1 else None
    return {"avg": statistics.mean, "sum": sum, "min": min, "max": max, "median": statistics.median, "product": math.prod}[fn](numbers)


def no_minus_zero(found: list) -> bool:
    assert not [value for value in found if isinstance(value, float) and value == 0 and math.copysign(1, value) < 0], found
    return True


def same(found: list, expected: list) -> bool:
    assert len(found) == len(expected), (found, expected)
    assert all(close(a, b) for a, b in zip(found, expected)), (found, expected)
    return True


@pytest.fixture
def sales(api):
    return api.table("sales", W_HEADER, W_ROWS, {"d": "date", "x": "decimal"})


def made(api, nid, op, params, *cols):
    before = api.names(nid)
    api.step(nid, op, params)
    names = api.names(nid)
    picked = list(cols) or [name for name in names if name not in before]
    found = [api.col(nid, name) for name in picked]
    api.post("/undo")
    return found[0] if len(found) == 1 else found


# --- W1: moving -----------------------------------------------------------------------------------------


def moving(fn: str, n: int, by_group: bool, by_day: bool, centre: bool, partial: bool) -> list:
    before, after = (n // 2, (n - 1) // 2) if centre else (n - 1, 0)
    out = {}
    for rows in groups(by_group, by_day):
        for i, row in enumerate(rows):
            whole = i - before >= 0 and i + after < len(rows)
            window = rows[max(0, i - before) : i + after + 1]
            out[row.id] = summed(fn, [r.x for r in window if r.x is not None]) if whole or partial else None
    return in_table_order(out)


@pytest.mark.parametrize("fn", ["avg", "sum", "min", "max", "count", "median", "spread"])
@pytest.mark.parametrize("n, centre, partial", [(3, False, False), (3, False, True), (2, False, False), (3, True, False), (3, True, True), (4, True, True), (1, False, False), (40, False, True)])
def test_moving_over_rows(api, sales, fn, n, centre, partial):
    params = {"col": "x", "fn": fn, "n": n, "centre": centre, "partial": partial}
    assert same(made(api, sales, "moving", {**params, "by": ["g"], "order": BY_DAY}), moving(fn, n, True, True, centre, partial))
    assert same(made(api, sales, "moving", params), moving(fn, n, False, False, centre, partial))


def test_moving_values_worked_out_by_hand(api, sales):
    # group a by day: 10, blank, -4, 6, 1 (the 8th), 2 (the 10th)
    assert made(api, sales, "moving", {"col": "x", "n": 3, "by": ["g"], "order": BY_DAY}) == [None, None, 3, 1, 3, None, None, 10 / 3, None, None, 1]
    assert made(api, sales, "moving", {"col": "x", "fn": "sum", "n": 3, "by": ["g"], "order": BY_DAY, "centre": True}) == [None, 6, 2, 3, None, None, 10, None, None, None, 9]
    assert made(api, sales, "moving", {"col": "x", "n": 2})[:3] == [None, 10, -4]  # an older recipe: fn, span, centre, partial not there


def over_time(fn: str, span: timedelta, by_group: bool, centre: bool, partial: bool) -> list:
    out = {}
    for rows in groups(by_group, True):
        first = min((r.d for r in rows if r.d), default=None)
        for row in rows:
            if row.d is None:
                out[row.id] = None
                continue
            if centre:
                window = [r for r in rows if r.d and abs(r.d - row.d) <= span / 2]
            else:
                window = [r for r in rows if r.d and row.d - span < r.d <= row.d]
            whole = first <= row.d - span + timedelta(days=1)  # the group's days reach back over the whole span (7 days: 7 day slots)
            out[row.id] = summed(fn, [r.x for r in window if r.x is not None]) if whole or partial else None
    return in_table_order(out)


@pytest.mark.parametrize("fn", ["sum", "avg", "count", "max", "median"])
@pytest.mark.parametrize("n, unit, span", [(7, "days", timedelta(days=7)), (1, "days", timedelta(days=1)), (2, "weeks", timedelta(days=14)), (48, "hours", timedelta(hours=48))])
def test_moving_over_a_span_of_time(api, sales, fn, n, unit, span):
    params = {"col": "x", "fn": fn, "span": "time", "n": n, "unit": unit, "order": BY_DAY}
    assert same(made(api, sales, "moving", {**params, "by": ["g"], "partial": True}), over_time(fn, span, True, False, True))
    assert same(made(api, sales, "moving", {**params, "partial": True}), over_time(fn, span, False, False, True))
    assert same(made(api, sales, "moving", {**params, "by": ["g"]}), over_time(fn, span, True, False, False))


def test_moving_over_time_by_hand_centred_and_over_months(api, sales):
    span = {"col": "x", "fn": "sum", "span": "time", "order": BY_DAY, "partial": True}
    # 7 days: the 8th takes the 2nd to the 8th (blank, -4, 6, 1) and leaves the 1st out; two rows of one day both count
    assert made(api, sales, "moving", {**span, "n": 7, "by": ["g"]}) == [10, 10, 12, 12, 3, 5, 5, 0, 7, None, 3]
    # one month back from 28 Feb takes 31 Jan; one month back from 31 Mar is 28 Feb, which is left out
    assert made(api, sales, "moving", {**span, "n": 1, "unit": "months", "by": ["g"]}) == [10, 10, 12, 12, 15, 5, 10, 0, 7, None, 13]
    assert same(made(api, sales, "moving", {**span, "n": 7, "centre": True}), over_time("sum", timedelta(days=7), False, True, True))
    assert made(api, sales, "moving", {**span, "n": 7, "centre": True}) == [12, 19, 19, 19, 3, 5, 5, 0, 10, None, 10]


def test_moving_over_minutes_of_a_date_and_time(api):
    nid = api.table("ticks", ["t", "v"], [["2026-03-08 10:00:00", "1"], ["2026-03-08 10:30:00", "2"], ["2026-03-08 11:00:00", "4"], ["2026-03-08 11:01:00", "8"], [None, "16"]], {"t": "datetime", "v": "int"})
    params = {"col": "v", "fn": "sum", "span": "time", "order": [{"col": "t", "dir": "asc"}], "partial": True}
    assert made(api, nid, "moving", {**params, "n": 60, "unit": "minutes"}) == [1, 3, 6, 14, None]
    assert made(api, nid, "moving", {**params, "n": 1, "unit": "hours"}) == [1, 3, 6, 14, None]
    assert made(api, nid, "moving", {**params, "n": 31, "unit": "minutes"}) == [1, 3, 6, 12, None]


@pytest.mark.parametrize(
    "params",
    [
        {"n": 0}, {"n": 2.5}, {"n": -3}, {}, {"fn": "mode", "n": 2}, {"n": 7, "span": "time"}, {"n": 7, "span": "time", "order": [{"col": "x", "dir": "asc"}]},
        {"n": 7, "span": "time", "order": [{"col": "d", "dir": "asc"}, {"col": "x", "dir": "asc"}]}, {"n": 2, "span": "time", "unit": "years", "order": BY_DAY}, {"n": 2, "span": "space"},
        {"n": 2, "by": ["nope"]}, {"n": 2, "order": [{"col": "nope", "dir": "asc"}]},
    ],
)  # fmt: skip
def test_a_moving_number_that_cannot_be_read_is_refused_in_words(api, sales, params):
    api.refused_step(sales, "moving", {"col": "x", **params})
    api.refused_step(sales, "moving", {"col": "g", "n": 2})


# --- W2: first, last, nth of the group ---------------------------------------------------------------------


@pytest.mark.parametrize("by_group, by_day", [(True, True), (False, False), (False, True), (True, False)])
def test_first_last_and_nth_of_the_group(api, sales, by_group, by_day):
    walk = ({"by": ["g"]} if by_group else {}) | ({"order": BY_DAY} if by_day else {})
    for fn, pick in (("first", lambda rows: rows[0]), ("last", lambda rows: rows[-1]), ("nth", lambda rows: rows[1] if len(rows) > 1 else None), ("nth9", lambda rows: rows[8] if len(rows) > 8 else None)):
        expected = {}
        for rows in groups(by_group, by_day):
            picked = pick(rows)
            expected.update({row.id: picked.x if picked else None for row in rows})
        params = {"col": "x", "fn": fn.rstrip("9"), **walk} | ({"n": 9 if fn == "nth9" else 2} if fn.startswith("nth") else {})
        assert same(made(api, sales, "shift", params), in_table_order(expected)), params


def test_first_of_a_text_and_the_older_previous_and_next(api, sales):
    assert made(api, sales, "shift", {"col": "id", "fn": "last", "by": ["g"], "order": BY_DAY}) == ["5", "5", "5", "5", "5", "8", "8", "8", "9", "10", "5"]
    assert made(api, sales, "shift", {"col": "x", "by": ["g"], "order": BY_DAY}) == [None, 10, None, -4, 1, None, 5, 5, None, None, 6]  # no fn: previous
    assert made(api, sales, "shift", {"col": "x", "fn": "next", "n": 2, "by": ["g"], "order": BY_DAY}) == [-4, 6, 1, 2, None, 0, None, None, None, None, None]
    for params in ({"fn": "nth", "n": 0}, {"fn": "nth", "n": -1}, {"fn": "nth", "n": 1.5}, {"fn": "middle"}):
        api.refused_step(sales, "shift", {"col": "x", **params})


# --- W3: rank as a percent, cumulative, equal groups ---------------------------------------------------------


def ranked(how: str, by_group: bool, largest_first: bool, n: int = 4) -> list:
    out = {row.id: None for row in TABLE}
    for rows in groups(by_group, False):
        have = sorted((r for r in rows if r.x is not None), key=lambda r: (-r.x if largest_first else r.x, r.place))
        size = len(have)
        for place, row in enumerate(have):
            ahead = sum(1 for other in have if (other.x > row.x if largest_first else other.x < row.x))
            at_or_before = sum(1 for other in have if (other.x >= row.x if largest_first else other.x <= row.x))
            if how == "percent":
                out[row.id] = 100 * ahead / (size - 1) if size > 1 else 0
            elif how == "cumulative":
                out[row.id] = 100 * at_or_before / size
            else:  # the rows dealt out in order: the first groups take one more when it does not divide
                small, extra = divmod(size, n)
                edge, group = 0, 0
                while place >= edge:
                    group += 1
                    edge += small + (1 if group <= extra else 0)
                out[row.id] = group
    return in_table_order(out)


@pytest.mark.parametrize("by_group", [False, True])
@pytest.mark.parametrize("direction", ["desc", "asc"])
def test_rank_as_a_percent_cumulative_and_in_equal_groups(api, sales, by_group, direction):
    base = {"col": "x", "dir": direction} | ({"by": ["g"]} if by_group else {})
    first = direction == "desc"
    assert same(made(api, sales, "rank", {**base, "ties": "percent"}), ranked("percent", by_group, first))
    assert same(made(api, sales, "rank", {**base, "ties": "cumulative"}), ranked("cumulative", by_group, first))
    for n in (1, 2, 3, 4, 20):
        assert made(api, sales, "rank", {**base, "ties": "groups", "n": n}) == ranked("groups", by_group, first, n), n
    assert made(api, sales, "rank", {**base, "ties": "groups"}) == ranked("groups", by_group, first, 4)


def test_ranks_by_hand_and_the_older_ways(api, sales):
    # largest first: 10, 7, 6, 5, 5, 3, 2, 1, 0, -4; the blank has no rank
    assert made(api, sales, "rank", {"col": "x", "ties": "percent"})[:4] == [0, None, 100, pytest.approx(200 / 9)]
    assert made(api, sales, "rank", {"col": "x", "ties": "cumulative"}) == [10, None, 100, 30, 70, 50, 50, 90, 20, 60, 80]
    assert made(api, sales, "rank", {"col": "x", "ties": "groups"}) == [1, None, 4, 1, 3, 2, 2, 4, 1, 2, 3]
    assert made(api, sales, "rank", {"col": "x"}) == [1, None, 10, 3, 7, 4, 4, 9, 2, 6, 8]
    assert made(api, sales, "rank", {"col": "x", "ties": "dense"}) == [1, None, 9, 3, 6, 4, 4, 8, 2, 5, 7]
    assert made(api, sales, "rank", {"col": "x", "ties": "row"}) == [1, None, 10, 3, 7, 4, 5, 9, 2, 6, 8]
    for params in ({"ties": "groups", "n": 0}, {"ties": "groups", "n": 1.5}, {"ties": "halves"}, {"dir": "up"}):
        api.refused_step(sales, "rank", {"col": "x", **params})


# --- W4: running; and the number about the whole group -----------------------------------------------------------


@pytest.mark.parametrize("fn", ["median", "product", "distinct", "sum", "avg", "count", "min", "max"])
@pytest.mark.parametrize("by_group, by_day", [(True, True), (False, False)])
def test_running(api, sales, fn, by_group, by_day):
    expected = {}
    for rows in groups(by_group, by_day):
        so_far: list[float] = []
        for row in rows:
            so_far += [] if row.x is None else [row.x]
            expected[row.id] = len(set(so_far)) if fn == "distinct" else summed(fn, so_far)
    params = {"col": "x", "fn": fn} | ({"by": ["g"]} if by_group else {}) | ({"order": BY_DAY} if by_day else {})
    found = made(api, sales, "running", params)
    assert same(found, in_table_order(expected)) and no_minus_zero(found)  # -12000 times 0 is 0


def test_running_by_hand(api, sales):
    assert made(api, sales, "running", {"col": "x", "fn": "product", "by": ["g"], "order": BY_DAY}) == [10, 10, -40, -240, -480, 5, 25, 0, 7, 3, -240]
    assert made(api, sales, "running", {"col": "x", "fn": "median", "by": ["g"], "order": BY_DAY}) == [10, 10, 3, 6, 2, 5, 5, 5, 7, 3, 3.5]
    assert made(api, sales, "running", {"col": "x", "fn": "distinct", "by": ["g"], "order": BY_DAY}) == [1, 1, 2, 3, 5, 1, 1, 2, 1, 1, 4]
    assert made(api, sales, "running", {"col": "x"}) == [10, 10, 6, 12, 14, 19, 24, 24, 31, 34, 35]  # no fn: total
    api.refused_step(sales, "running", {"col": "x", "fn": "mode"})
    api.refused_step(sales, "running", {"col": "g", "fn": "median"})


@pytest.mark.parametrize("fn", ["sum", "avg", "count", "min", "max", "median"])
@pytest.mark.parametrize("by_group", [True, False])
def test_the_number_about_the_whole_group_on_every_row(api, sales, fn, by_group):
    expected = {}
    for rows in groups(by_group, False):
        value = summed(fn, [r.x for r in rows if r.x is not None])
        expected.update({row.id: value for row in rows})
    assert same(made(api, sales, "share", {"col": "x", "fn": fn} | ({"by": ["g"]} if by_group else {})), in_table_order(expected))


def test_percent_of_total_as_before(api, sales):
    found = made(api, sales, "share", {"col": "x", "by": ["g"]})
    assert same(found, [100 * 10 / 15, None, 100 * -4 / 15, 40, 100 * 2 / 15, 50, 50, 0, 100, 100, 100 / 15])
    assert same(made(api, sales, "share", {"col": "x", "fn": "diff", "by": ["g"]}), [7, None, -7, 3, -1, 5 / 3, 5 / 3, -10 / 3, 0, 0, -2])


WINDOW_STEPS = [
    ("moving", {"col": "x", "fn": "median", "n": 3, "partial": True}), ("moving", {"col": "x", "fn": "sum", "span": "time", "n": 7, "order": BY_DAY}),
    ("shift", {"col": "x", "fn": "nth", "n": 2, "by": ["g"]}), ("rank", {"col": "x", "ties": "percent"}), ("rank", {"col": "x", "ties": "groups", "n": 3, "by": ["g"]}),
    ("running", {"col": "x", "fn": "product"}), ("share", {"col": "x", "fn": "median", "by": ["g"]}),
]  # fmt: skip


@pytest.mark.parametrize("op, params", WINDOW_STEPS)
def test_the_window_steps_on_no_rows_and_on_one_row(api, op, params):
    nid = api.table("none", W_HEADER, [])
    api.step(nid, "set_types", {"columns": {"d": "date", "x": "decimal"}})
    api.step(nid, op, params)
    assert api.rows(nid) == []
    one = api.table("one", W_HEADER, [["1", "a", "2026-01-01", "5"]], {"d": "date", "x": "decimal"})
    api.step(one, op, params)
    assert len(api.rows(one)) == 1


# ====================================================================== dates

D_HEADER = ["id", "d", "ts", "n", "k", "e"]
D_ROWS = [
    ["1", "2024-02-29", "2024-02-29 23:59:59", "1", "1", "2026-03-01"],
    ["2", "2026-01-31", "2026-01-31 00:00:00", "-1", "-1", "2026-01-31"],
    ["3", "2026-12-31", "2026-12-31 12:30:00", "13", "13", "2027-01-01"],
    ["4", "2027-01-01", "2027-01-01 00:00:01", "0", "0", "2026-12-31"],
    ["5", None, None, None, None, None],
    ["6", "2026-03-08", "2026-03-08 02:30:00", "1.5", "2", "2026-03-09"],
    ["7", "2026-11-01", "2026-11-01 01:30:00", "400", "400", "2025-11-01"],
    ["8", "2025-12-29", "2025-12-29 06:00:00", "-12", "-12", None],
]
DAYS = [None if row[1] is None else date.fromisoformat(row[1]) for row in D_ROWS]
MOMENTS = [None if row[2] is None else datetime.fromisoformat(row[2]) for row in D_ROWS]
ENDS = [None if row[5] is None else date.fromisoformat(row[5]) for row in D_ROWS]
N = [None if row[3] is None else float(row[3]) for row in D_ROWS]
K = [None if row[4] is None else int(row[4]) for row in D_ROWS]


@pytest.fixture
def dates(api):
    return api.table("dates", D_HEADER, D_ROWS, {"d": "date", "ts": "datetime", "n": "decimal", "k": "int", "e": "date"})


def each(values, how):
    return [None if value is None else how(value) for value in values]


def iso(value):
    if value is None:
        return None
    return value.strftime("%Y-%m-%d %H:%M:%S") if isinstance(value, datetime) else value.isoformat()


def as_day(value):
    return value.date() if isinstance(value, datetime) else value


def quarter_start(d: date) -> date:
    return date(d.year, 3 * ((d.month - 1) // 3) + 1, 1)


def month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def quarter_end(d: date) -> date:
    return month_end(date(d.year, quarter_start(d).month + 2, 1))


PARTS = {
    "year": lambda v: v.year,
    "quarter": lambda v: (v.month - 1) // 3 + 1,
    "month": lambda v: v.month,
    "month_name": lambda v: calendar.month_name[v.month],
    "week": lambda v: v.isocalendar()[1],
    "weekday": lambda v: calendar.day_name[v.weekday()],
    "weekday_number": lambda v: v.isoweekday(),
    "day": lambda v: v.day,
    "day_of_year": lambda v: v.timetuple().tm_yday,
    "hour": lambda v: v.hour if isinstance(v, datetime) else 0,
    "minute": lambda v: v.minute if isinstance(v, datetime) else 0,
    "date": lambda v: iso(as_day(v)),
    "hour_start": lambda v: iso(v.replace(minute=0, second=0) if isinstance(v, datetime) else datetime(v.year, v.month, v.day)),
    "week_start": lambda v: iso(as_day(v) - timedelta(days=v.weekday())),
    "month_start": lambda v: iso(as_day(v).replace(day=1)),
    "quarter_start": lambda v: iso(quarter_start(as_day(v))),
    "year_start": lambda v: iso(date(v.year, 1, 1)),
    "week_end": lambda v: iso(as_day(v) + timedelta(days=6 - v.weekday())),
    "month_end": lambda v: iso(month_end(as_day(v))),
    "quarter_end": lambda v: iso(quarter_end(as_day(v))),
    "year_end": lambda v: iso(date(v.year, 12, 31)),
    "unix": lambda v: calendar.timegm(v.timetuple()),
}


# --- D1: parts of a date ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("part", sorted(PARTS))
def test_a_part_of_a_date_and_of_a_date_and_time(api, dates, part):
    of_day, of_moment = made(api, dates, "date_part", {"cols": ["d", "ts"], "part": part})
    assert of_day == each(DAYS, PARTS[part]) and of_moment == each(MOMENTS, PARTS[part])


def test_parts_by_hand_and_an_older_recipe(api, dates):
    # 31 Dec 2026 and 1 Jan 2027 are in ISO week 53; Monday 29 Dec 2025 opens week 1 of 2026
    assert made(api, dates, "date_part", {"cols": ["d"], "part": "week"}) == [9, 5, 53, 53, None, 10, 44, 1]
    assert made(api, dates, "date_part", {"cols": ["d"], "part": "week_end"})[7] == "2026-01-04"
    assert made(api, dates, "date_part", {"cols": ["d"], "part": "quarter_end"})[:4] == ["2024-03-31", "2026-03-31", "2026-12-31", "2027-03-31"]
    assert made(api, dates, "date_part", {"cols": ["d"], "part": "day_of_year"})[:3] == [60, 31, 365]
    assert made(api, dates, "date_part", {"col": "d", "part": "month", "name": "m"}) == [2, 1, 12, 1, None, 3, 11, 12]
    api.refused_step(dates, "date_part", {"cols": ["d"], "part": "second"})
    api.refused_step(dates, "date_part", {"cols": ["n"], "part": "hour"})


# --- D2: a date moved ----------------------------------------------------------------------------------------------


def add_months(value, months: int):
    total = value.year * 12 + value.month - 1 + months
    year, month = divmod(total, 12)
    return value.replace(year=year, month=month + 1, day=min(value.day, calendar.monthrange(year, month + 1)[1]))


@pytest.mark.parametrize("n", [1, -1, 12, -13, 0])
def test_months_and_years_stop_at_the_end_of_a_shorter_month(api, dates, n):
    assert made(api, dates, "date_add", {"col": "d", "n": n, "unit": "months"}) == each(DAYS, lambda v: iso(add_months(v, n)))
    assert made(api, dates, "date_add", {"col": "ts", "n": n, "unit": "months"}) == each(MOMENTS, lambda v: iso(add_months(v, n)))
    assert made(api, dates, "date_add", {"col": "d", "n": n, "unit": "years"}) == each(DAYS, lambda v: iso(add_months(v, 12 * n)))


def test_a_date_moved_by_hand(api, dates):
    assert made(api, dates, "date_add", {"col": "d", "n": 1, "unit": "months"})[:3] == ["2024-03-29", "2026-02-28", "2027-01-31"]
    assert made(api, dates, "date_add", {"col": "d", "n": 1, "unit": "years"})[0] == "2025-02-28"
    assert made(api, dates, "date_add", {"col": "d", "n": -4, "unit": "years"})[0] == "2020-02-29"
    assert made(api, dates, "date_add", {"col": "d", "n": 1})[:4] == ["2024-03-01", "2026-02-01", "2027-01-01", "2027-01-02"]  # no unit: days


@pytest.mark.parametrize(
    "n, unit, step",
    [(1, "days", timedelta(days=1)), (-366, "days", timedelta(days=-366)), (-1, "weeks", timedelta(weeks=-1)), (36, "hours", timedelta(hours=36)), (1.5, "days", timedelta(hours=36)),
     (90, "minutes", timedelta(minutes=90)), (-1, "seconds", timedelta(seconds=-1)), (0.5, "hours", timedelta(minutes=30)), (2.5, "weeks", timedelta(days=17, hours=12))],
)  # fmt: skip
def test_days_and_smaller_units(api, dates, n, unit, step):
    stays_a_date = isinstance(n, int) and unit in ("days", "weeks")
    of_day = each(DAYS, lambda v: iso(v + step) if stays_a_date else iso(datetime(v.year, v.month, v.day) + step))
    assert made(api, dates, "date_add", {"col": "d", "n": n, "unit": unit}) == of_day
    assert made(api, dates, "date_add", {"col": "ts", "n": n, "unit": unit}) == each(MOMENTS, lambda v: iso(v + step))


def test_a_number_column_is_added_row_by_row(api, dates):
    expected = [None if d is None or k is None else iso(add_months(d, k)) for d, k in zip(DAYS, K)]
    assert made(api, dates, "date_add", {"col": "d", "amount": "column", "other": "k", "unit": "months"}) == expected
    assert expected[6] == "2060-03-01" and expected[7] == "2024-12-29"
    expected = [None if d is None or k is None else iso(d + timedelta(days=k)) for d, k in zip(DAYS, K)]
    assert made(api, dates, "date_add", {"col": "d", "amount": "column", "other": "k"}) == expected  # whole days: still a date
    expected = [None if t is None or n is None else iso(t + timedelta(hours=n)) for t, n in zip(MOMENTS, N)]
    assert made(api, dates, "date_add", {"col": "ts", "amount": "column", "other": "n", "unit": "hours"}) == expected
    expected = [None if d is None or n is None else iso(datetime(d.year, d.month, d.day) + timedelta(days=n)) for d, n in zip(DAYS, N)]
    assert made(api, dates, "date_add", {"col": "d", "amount": "column", "other": "n", "unit": "days"}) == expected  # decimals: a date & time


@pytest.mark.parametrize(
    "params", [{}, {"n": "x"}, {"n": 1, "unit": "centuries"}, {"n": 1.5, "unit": "months"}, {"n": 0.5, "unit": "years"}, {"amount": "column", "other": "d"}, {"amount": "column"}, {"amount": "column", "other": "zz"}, {"n": True}]
)  # fmt: skip
def test_a_move_that_cannot_be_read_is_refused_in_words(api, dates, params):
    api.refused_step(dates, "date_add", {"col": "d", **params})
    api.refused_step(dates, "date_add", {"col": "n", "n": 1})


@pytest.mark.parametrize("n, unit", [(99999999, "years"), (300000, "years"), (-1e12, "days"), (99999999, "weeks"), (3e9, "hours"), (1e18, "seconds")])
def test_a_typed_move_no_date_can_take_is_refused_in_words(api, dates, n, unit):
    # more than 2**63 microseconds (about 292,000 years): no date and time can be moved that far
    assert "CAST" not in api.refused_step(dates, "date_add", {"col": "ts", "n": n, "unit": unit})


def test_a_long_move_lands_where_python_puts_it(api, dates):
    # 99,999,999 hours is about 11,400 years: inside the calendar (a DECIMAL product overflowed here before)
    api.step(dates, "date_add", {"col": "ts", "n": 99999999, "unit": "hours", "name": "far"})
    api.step(dates, "date_add", {"col": "ts", "n": -1e12, "unit": "seconds", "name": "back"})
    # both land outside Python's years 1 to 9999: the day is counted from 1970 by hand
    def moved(seconds):
        found = []
        for m in MOMENTS:
            if m is None:
                found.append(None)
                continue
            days, rest = divmod(int(m.replace(tzinfo=timezone.utc).timestamp()) + seconds, 86400)
            year, month, day = civil_from_days(days)
            shown = f"{1 - year}-{month:02d}-{day:02d} (BC)" if year <= 0 else f"{year}-{month:02d}-{day:02d}"
            found.append(f"{shown} {rest // 3600:02d}:{rest % 3600 // 60:02d}:{rest % 60:02d}")
        return found
    assert api.col(dates, "far") == moved(99999999 * 3600)
    assert api.col(dates, "back") == moved(-(10**12))
    assert moved(-(10**12))[1] == "29664-05-06 (BC) 22:13:20" and moved(99999999 * 3600)[1] == "13434-01-11 15:00:00"


def civil_from_days(z: int) -> tuple[int, int, int]:
    """(year, month, day) of the proleptic Gregorian calendar for days since 1970-01-01; year 0 is 1 BC."""
    z += 719468
    era = z // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    month = mp + 3 if mp < 10 else mp - 9
    return yoe + era * 400 + (month <= 2), month, doy - (153 * mp + 2) // 5 + 1


def test_a_date_moved_out_of_the_calendar_fails_in_words(api, dates):
    # a number column: only the row with 13 moves a billion days, past the end of the calendar
    api.step(dates, "formula", {"name": "far", "expr": "CASE WHEN k = 13 THEN 1000000000 ELSE 0 END"})
    state = api.post(f"/nodes/{dates}/steps", {"op": "date_add", "params": {"col": "d", "amount": "column", "other": "far", "unit": "days"}})
    status = state["nodes"][dates]
    assert status["status"] != "ok" and "CAST" not in plain(status["error"]["message"])


# --- D3: between two dates ---------------------------------------------------------------------------------------------


def whole_months(a: date, b: date) -> int:
    if b < a:
        return -whole_months(b, a)
    months = (b.year - a.year) * 12 + b.month - a.month
    return months if b.day >= a.day else months - 1  # a month counts once its day of the month is reached


def between(unit: str, a, b):
    if a is None or b is None:
        return None
    if unit in ("hours", "minutes", "seconds"):
        to_moment = lambda v: v if isinstance(v, datetime) else datetime(v.year, v.month, v.day)  # noqa: E731
        return (to_moment(b) - to_moment(a)).total_seconds() / {"hours": 3600, "minutes": 60, "seconds": 1}[unit]
    a, b = as_day(a), as_day(b)
    if unit == "days":
        return (b - a).days
    if unit == "weeks":
        return (b - a).days / 7
    months = whole_months(a, b)
    return months if unit == "months" else int(months / 12)  # whole years, towards zero


@pytest.mark.parametrize("unit", ["days", "weeks", "months", "years", "hours", "minutes", "seconds"])
def test_between_two_columns(api, dates, unit):
    assert same(made(api, dates, "date_diff", {"col": "d", "to": "e", "unit": unit}), [between(unit, a, b) for a, b in zip(DAYS, ENDS)])
    assert same(made(api, dates, "date_diff", {"col": "ts", "to": "e", "unit": unit}), [between(unit, a, b) for a, b in zip(MOMENTS, ENDS)])
    assert same(made(api, dates, "date_diff", {"col": "e", "to": "ts", "unit": unit}), [between(unit, a, b) for a, b in zip(ENDS, MOMENTS)])


@pytest.mark.parametrize("typed", ["2028-02-29", "2028-02-28", "2026-03-01", "2020-02-29", "2026-01-31"])
def test_whole_months_and_years_to_a_typed_date(api, dates, typed):
    to = date.fromisoformat(typed)
    for unit in ("months", "years", "days"):
        assert made(api, dates, "date_diff", {"col": "d", "against": "date", "date": typed, "unit": unit}) == [between(unit, d, to) for d in DAYS], unit


def test_differences_by_hand(api, dates):
    # 29 Feb 2024: four whole years on 29 Feb 2028, three the day before; 31 Jan to 28 Feb two years on is 24 whole months
    assert made(api, dates, "date_diff", {"col": "d", "against": "date", "date": "2028-02-29", "unit": "years"})[0] == 4
    assert made(api, dates, "date_diff", {"col": "d", "against": "date", "date": "2028-02-28", "unit": "years"})[0] == 3
    assert made(api, dates, "date_diff", {"col": "d", "against": "date", "date": "2028-02-28", "unit": "months"})[:2] == [47, 24]
    assert made(api, dates, "date_diff", {"col": "d", "to": "e"}) == [731, 0, 1, -1, None, 1, -365, None]
    assert made(api, dates, "date_diff", {"col": "ts", "to": "e", "unit": "seconds"})[:4] == [63072001, 0, 41400, -86401]
    for params in ({"against": "date", "date": "31/12/2026"}, {"against": "date", "date": "nope"}, {"against": "date"}, {"to": "n"}, {"to": "e", "unit": "decades"}, {"against": "tomorrow"}):
        api.refused_step(dates, "date_diff", {"col": "d", **params})


def test_today_is_the_day_of_the_machine_and_moves_on_with_it(api, dates, monkeypatch):
    monkeypatch.setattr(ops_dates, "now", lambda: datetime(2026, 12, 31, 23, 59, 0))
    api.step(dates, "date_diff", {"col": "d", "against": "today", "name": "age"})
    api.step(dates, "date_diff", {"col": "ts", "against": "today", "unit": "hours", "name": "hours"})
    api.step(dates, "filter", {"where": {"col": "age", "op": ">=", "value": 0}})
    assert api.col(dates, "age") == [1036, 334, 0, 298, 60, 367]
    assert api.col(dates, "hours")[2] == pytest.approx(11 + 29 / 60)
    seen = api.status(dates)["hash"] if "hash" in api.status(dates) else None
    # the next day, with nothing changed in the recipe: the table is worked out again
    monkeypatch.setattr(ops_dates, "now", lambda: datetime(2027, 1, 1, 0, 0, 30))
    assert api.col(dates, "age") == [1037, 335, 1, 0, 299, 61, 368]
    assert api.status(dates)["rows"] == 7 and (seen is None or api.status(dates)["hash"] != seen)
    # a table that reads it follows
    later = api.node("group", [dates], {"by": [], "aggs": [{"agg": "max", "col": "age", "name": "oldest"}]})
    assert api.rows(later) == [(1037,)]
    monkeypatch.setattr(ops_dates, "now", lambda: datetime(2027, 1, 2, 9, 0, 0))
    assert api.rows(later) == [(1038,)]


# --- D4: a date as text ---------------------------------------------------------------------------------------------------


def unpadded(value, pattern: str) -> str:
    return value.strftime(pattern).replace(" 0", " ").lstrip("0")


FORMATS = {
    "iso": lambda v: v.strftime("%Y-%m-%d"),
    "dmy": lambda v: f"{v.day} {v.strftime('%b %Y')}",
    "mdy": lambda v: f"{v.strftime('%b')} {v.day}, {v.year}",
    "long": lambda v: f"{v.day} {v.strftime('%B %Y')}",
    "us": lambda v: v.strftime("%m/%d/%Y"),
    "eu": lambda v: v.strftime("%d/%m/%Y"),
    "month": lambda v: v.strftime("%b %Y"),
    "month_long": lambda v: v.strftime("%B %Y"),
    "year_month": lambda v: v.strftime("%Y-%m"),
    "quarter": lambda v: f"{v.year} Q{(v.month - 1) // 3 + 1}",
    "week": lambda v: f"{v.isocalendar()[0]}-W{v.isocalendar()[1]:02d}",
    "weekday": lambda v: calendar.day_name[v.weekday()],
    "time": lambda v: v.strftime("%H:%M") if isinstance(v, datetime) else "00:00",
    "date_time": lambda v: v.strftime("%Y-%m-%d %H:%M") if isinstance(v, datetime) else v.strftime("%Y-%m-%d 00:00"),
}


@pytest.mark.parametrize("fmt", sorted(FORMATS))
def test_a_date_as_text(api, dates, fmt):
    assert made(api, dates, "date_text", {"col": "ts", "format": fmt}) == each(MOMENTS, FORMATS[fmt])
    assert made(api, dates, "date_text", {"col": "d", "format": fmt}) == each(DAYS, FORMATS[fmt])


def test_text_by_hand_a_typed_pattern_and_what_is_refused(api, dates):
    # the week belongs to the ISO year: 1 Jan 2027 is in 2026-W53, 29 Dec 2025 in 2026-W01
    assert made(api, dates, "date_text", {"col": "d", "format": "week"}) == ["2024-W09", "2026-W05", "2026-W53", "2026-W53", None, "2026-W10", "2026-W44", "2026-W01"]
    assert made(api, dates, "date_text", {"col": "d"})[0] == "2024-02-29"
    assert made(api, dates, "date_text", {"col": "d", "format": "custom", "pattern": "%d/%m/%Y"}) == each(DAYS, lambda v: v.strftime("%d/%m/%Y"))
    assert made(api, dates, "date_text", {"col": "ts", "format": "custom", "pattern": "%A, %B %Y at %I:%M %p"})[0] == "Thursday, February 2024 at 11:59 PM"
    assert made(api, dates, "date_text", {"col": "d", "format": "custom", "pattern": "it's 100%% '%Y'"})[0] == "it's 100% '2024'"
    for params in ({"format": "custom", "pattern": ""}, {"format": "custom"}, {"format": "custom", "pattern": "100%"}, {"format": "custom", "pattern": "%Q"}, {"format": "nope"}):
        api.refused_step(dates, "date_text", {"col": "d", **params})
    api.refused_step(dates, "date_text", {"col": "n"})


# --- D5: time zones ---------------------------------------------------------------------------------------------------------


def moved(value: datetime, zone_from: str, zone_to: str) -> str:
    return iso(value.replace(tzinfo=ZoneInfo(zone_from)).astimezone(ZoneInfo(zone_to)).replace(tzinfo=None))


@pytest.mark.parametrize(
    "zone_from, zone_to",
    [("UTC", "America/New_York"), ("UTC", "Asia/Kolkata"), ("Europe/London", "Australia/Sydney"), ("UTC", "UTC"), ("Asia/Tokyo", "America/Los_Angeles"), ("UTC", "Europe/Paris"), ("Australia/Adelaide", "UTC"), ("America/Sao_Paulo", "Pacific/Auckland")],
)  # fmt: skip
def test_a_clock_time_moved_to_another_zone(api, dates, zone_from, zone_to):
    assert made(api, dates, "time_zone", {"col": "ts", "from": zone_from, "to": zone_to}) == each(MOMENTS, lambda v: moved(v, zone_from, zone_to))


def test_the_nights_the_clocks_change(api):
    rows = [["2026-03-08 06:59:59"], ["2026-03-08 07:00:00"], ["2026-11-01 05:59:59"], ["2026-11-01 06:00:00"], ["2026-03-29 00:59:59"], ["2026-03-29 01:00:00"], [None]]
    nid = api.table("utc", ["t"], rows, {"t": "datetime"})
    assert made(api, nid, "time_zone", {"col": "t"})[:4] == ["2026-03-08 01:59:59", "2026-03-08 03:00:00", "2026-11-01 01:59:59", "2026-11-01 01:00:00"]  # defaults: UTC to New York
    assert made(api, nid, "time_zone", {"col": "t", "to": "Europe/Paris"})[4:] == ["2026-03-29 01:59:59", "2026-03-29 03:00:00", None]
    # from New York: 02:30 on 8 March was never on the clock (read as 03:30 summer time); 01:30 on 1 November was on it twice
    local = api.table("ny", ["t"], [["2026-03-08 01:59:59"], ["2026-03-08 02:30:00"], ["2026-03-08 03:00:00"], ["2026-11-01 00:59:59"], ["2026-11-01 01:30:00"], ["2026-11-01 02:00:00"]], {"t": "datetime"})
    found = made(api, local, "time_zone", {"col": "t", "from": "America/New_York", "to": "UTC", "name": "utc"})
    assert found[:4] == ["2026-03-08 06:59:59", "2026-03-08 07:30:00", "2026-03-08 07:00:00", "2026-11-01 04:59:59"] and found[5] == "2026-11-01 07:00:00"
    assert found[4] == "2026-11-01 06:30:00"  # the second of the two: winter time
    for params in ({"from": "Mars/Phobos"}, {"to": "EST"}):
        api.refused_step(nid, "time_zone", {"col": "t", **params})
    day = api.table("day", ["d"], [["2026-03-08"]], {"d": "date"})
    api.refused_step(day, "time_zone", {"col": "d"})


# --- D6: seconds since 1970 ---------------------------------------------------------------------------------------------------


def test_counts_since_1970_are_read_as_utc_clock_times(api):
    seconds = [0, 1700000000, -1, None, 4102444800, 951782400, 99999999999999]
    rows = [[None if s is None else str(s), None if s is None else str(s * 1000 + (123 if s == 951782400 else 0))] for s in seconds]
    nid = api.table("stamps", ["sec", "ms"], rows)
    expected = [None if s is None or s > 4102444800 else datetime.fromtimestamp(s, timezone.utc).replace(tzinfo=None) for s in seconds]
    api.step(nid, "set_types", {"columns": {"sec": {"to": "datetime", "unix": "s"}, "ms": {"to": "datetime", "unix": "ms"}}})
    assert api.col(nid, "sec") == [iso(v) for v in expected]
    assert [value and value[:19] for value in api.col(nid, "ms")] == [iso(v) for v in expected]
    assert expected[1] == datetime(2023, 11, 14, 22, 13, 20) and expected[2] == datetime(1969, 12, 31, 23, 59, 59) and expected[5] == datetime(2000, 2, 29)
    # and back: seconds since 1970 as a part of the date
    api.step(nid, "date_part", {"cols": ["sec"], "part": "unix", "name": "again"})
    assert api.col(nid, "again") == [s if v is not None else None for s, v in zip(seconds, expected)]
    api.post("/undo")
    api.post("/undo")
    api.step(nid, "set_types", {"columns": {"sec": {"to": "date", "unix": "s"}, "ms": {"to": "date", "unix": "ms"}}})
    assert api.col(nid, "sec") == api.col(nid, "ms") == [v and v.date().isoformat() for v in expected]
    api.refused_step(nid, "set_types", {"columns": {"sec": {"to": "datetime", "unix": "m"}}})


DATE_STEPS = [
    ("date_part", {"cols": ["d", "ts"], "part": "week_end"}), ("date_add", {"col": "d", "n": 1, "unit": "months"}), ("date_add", {"col": "ts", "amount": "column", "other": "n", "unit": "hours"}),
    ("date_diff", {"col": "d", "to": "e", "unit": "years"}), ("date_diff", {"col": "ts", "against": "today", "unit": "minutes"}), ("date_text", {"col": "ts", "format": "week"}),
    ("time_zone", {"col": "ts", "from": "Europe/Paris", "to": "Asia/Tokyo"}),
]  # fmt: skip


@pytest.mark.parametrize("op, params", DATE_STEPS)
def test_the_date_steps_on_no_rows(api, op, params):
    nid = api.table("none", D_HEADER, [])
    api.step(nid, "set_types", {"columns": {"d": "date", "ts": "datetime", "n": "decimal", "k": "int", "e": "date"}})
    api.step(nid, op, params)
    assert api.rows(nid) == [] and len(api.names(nid)) > len(D_HEADER)


# ====================================================================== math, random, if / else

M_HEADER = ["id", "x", "k", "y", "s", "d", "flag"]
M_ROWS = [
    ["1", "10", "3", "4", "a", "2026-01-31", "yes"],
    ["2", "-7", "2", "0", "B", "2026-02-01", "no"],
    ["3", "0", "0", "-2", "", "2025-12-31", None],
    ["4", None, "5", None, None, None, "yes"],
    ["5", "2.5", "-2", "0.5", "a", "2026-01-31", "no"],
    ["6", "-0.5", "-3", "2", "A", "2026-03-01", "yes"],
]
X = [None if row[1] is None else float(row[1]) for row in M_ROWS]
KK = [int(row[2]) for row in M_ROWS]
Y = [None if row[3] is None else float(row[3]) for row in M_ROWS]


@pytest.fixture
def sums(api):
    return api.table("sums", M_HEADER, M_ROWS, {"x": "decimal", "k": "int", "y": "decimal", "d": "date", "flag": "bool"})


def tried(how, *values):
    """The answer, or a blank where a number is missing or the maths has none."""
    if any(value is None for value in values):
        return None
    try:
        answer = how(*values)
    except (ZeroDivisionError, ValueError, OverflowError):
        return None
    return None if isinstance(answer, complex) or (isinstance(answer, float) and not math.isfinite(answer)) else answer


TWO = {
    "plus": lambda a, b: a + b,
    "minus": lambda a, b: a - b,
    "times": lambda a, b: a * b,
    "divide": lambda a, b: a / b,
    "remainder": lambda a, b: math.fmod(a, b),  # the sign of the number that is divided
    "power": lambda a, b: float(a) ** b,
}
ONE = {
    "sqrt": math.sqrt,
    "ln": math.log,
    "log10": math.log10,
    "exp": math.exp,
    "sign": lambda a: (a > 0) - (a < 0),
    "negate": lambda a: -a,
}


@pytest.mark.parametrize("fn", sorted(TWO))
@pytest.mark.parametrize("n", [3, 0, -2, 0.5, 1000])
def test_arithmetic_with_a_typed_number(api, sums, fn, n):
    found = made(api, sums, "math", {"col": "x", "fn": fn, "n": n})
    assert same(found, [tried(TWO[fn], x, n) for x in X]) and no_minus_zero(found)
    found = made(api, sums, "math", {"col": "k", "fn": fn, "n": n})
    assert same(found, [tried(TWO[fn], k, n) for k in KK]) and no_minus_zero(found)


@pytest.mark.parametrize("fn", sorted(TWO))
def test_arithmetic_with_a_column(api, sums, fn):
    found = made(api, sums, "math", {"col": "x", "fn": fn, "with": "column", "other": "y"})
    assert same(found, [tried(TWO[fn], x, y) for x, y in zip(X, Y)]) and no_minus_zero(found)
    assert same(made(api, sums, "math", {"col": "k", "fn": fn, "with": "column", "other": "k"}), [tried(TWO[fn], k, k) for k in KK])
    assert same(made(api, sums, "math", {"col": "k", "fn": fn, "with": "column", "other": "x"}), [tried(TWO[fn], k, x) for k, x in zip(KK, X)])


@pytest.mark.parametrize("fn", sorted(ONE))
def test_one_number_functions_leave_a_blank_where_there_is_no_answer(api, sums, fn):
    found = made(api, sums, "math", {"col": "x", "fn": fn})
    assert same(found, [tried(ONE[fn], x) for x in X]) and no_minus_zero(found)
    assert same(made(api, sums, "math", {"col": "k", "fn": fn}), [tried(ONE[fn], k) for k in KK])


def test_math_by_hand_whole_numbers_stay_whole_and_too_large_is_blank(api, sums):
    assert made(api, sums, "math", {"col": "x", "fn": "divide", "with": "column", "other": "y"}) == [2.5, None, 0, None, 5, -0.25]
    assert made(api, sums, "math", {"col": "x", "fn": "remainder", "n": 3}) == [1, -1, 0, None, 2.5, -0.5]
    assert made(api, sums, "math", {"col": "x", "fn": "power", "with": "column", "other": "y"}) == [10000, 1, None, None, pytest.approx(2.5**0.5), 0.25]
    assert made(api, sums, "math", {"col": "x", "fn": "sqrt"}) == [pytest.approx(10**0.5), None, 0, None, pytest.approx(2.5**0.5), None]
    assert made(api, sums, "math", {"col": "x", "fn": "ln"})[1:4] == [None, None, None]
    plus = made(api, sums, "math", {"col": "k", "n": 2})  # no fn: plus
    assert plus == [5, 4, 2, 7, 0, -1] and all(isinstance(value, int) for value in plus)
    assert made(api, sums, "math", {"col": "k", "fn": "times", "n": 9e18}) == [None, None, 0, None, None, None]
    assert made(api, sums, "math", {"col": "k", "fn": "power", "n": 5000}) == [None, None, 0, None, None, None]


CONVERSIONS = {
    "km_miles": lambda v: v / 1.609344, "miles_km": lambda v: v * 1.609344, "m_feet": lambda v: v / 0.3048, "feet_m": lambda v: v * 0.3048,
    "cm_inches": lambda v: v / 2.54, "inches_cm": lambda v: v * 2.54, "kg_lb": lambda v: v / 0.45359237, "lb_kg": lambda v: v * 0.45359237,
    "g_oz": lambda v: v / 28.349523125, "oz_g": lambda v: v * 28.349523125, "litres_us_gallons": lambda v: v / 3.785411784, "us_gallons_litres": lambda v: v * 3.785411784,
    "minutes_hours": lambda v: v / 60, "hours_minutes": lambda v: v * 60, "hours_days": lambda v: v / 24, "days_hours": lambda v: v * 24,
    "seconds_minutes": lambda v: v / 60, "minutes_seconds": lambda v: v * 60, "radians_degrees": math.degrees, "degrees_radians": math.radians,
    "c_f": lambda v: v * 9 / 5 + 32, "f_c": lambda v: (v - 32) * 5 / 9,
}  # fmt: skip  (the legal definitions: an inch is 2.54 cm, a pound 0.45359237 kg, an ounce a sixteenth of it, a US gallon 231 cubic inches)


def test_every_conversion_the_catalog_offers(api, sums, client):
    steps = {entry["op"]: entry for entry in client.get("/api/catalog").json()["steps"]}
    offered = [option["value"] for field in steps["math"]["fields"] if field["name"] == "units" for option in field["options"]]
    assert sorted(offered) == sorted(CONVERSIONS)
    for units in offered:
        found = made(api, sums, "math", {"col": "x", "fn": "convert", "units": units})
        assert same(found, [tried(CONVERSIONS[units], x) for x in X]) and no_minus_zero(found), units
    assert made(api, sums, "math", {"col": "x", "fn": "convert", "units": "c_f"}) == [50, pytest.approx(19.4), 32, None, 36.5, pytest.approx(31.1)]
    assert made(api, sums, "math", {"col": "x", "fn": "convert"})[0] == pytest.approx(6.2137119)  # no units: km to miles


@pytest.mark.parametrize(
    "params",
    [{"fn": "plus"}, {"fn": "plus", "n": True}, {"fn": "plus", "n": "three"}, {"fn": "plus", "with": "column", "other": "s"}, {"fn": "plus", "with": "column"}, {"fn": "cube"}, {"fn": "convert", "units": "x_y"}, {"fn": "plus", "with": "other", "n": 1}],
)  # fmt: skip
def test_maths_that_cannot_be_read_is_refused_in_words(api, sums, params):
    api.refused_step(sums, "math", {"col": "x", **params})
    api.refused_step(sums, "math", {"col": "s", "fn": "plus", "n": 1})


# --- C3: random numbers ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def many(api):
    return api.table("many", ["id", "half"], [[str(i), str(i % 2)] for i in range(1000)], {"half": "int"})  # one page of rows


def test_random_numbers_stay_with_their_rows(api, many):
    api.step(many, "random", {"name": "u"})
    api.step(many, "random", {"seed": 2, "name": "u2"})
    api.step(many, "random", {"name": "again"})
    first = dict(zip(api.col(many, "id"), api.col(many, "u")))
    assert api.col(many, "again") == api.col(many, "u") and api.col(many, "u2") != api.col(many, "u")
    assert all(0 <= value < 1 for value in first.values()) and len(set(first.values())) == 1000
    assert statistics.mean(first.values()) == pytest.approx(0.5, abs=0.035) and min(first.values()) < 0.01 and max(first.values()) > 0.99
    api.step(many, "sort", {"by": [{"col": "u", "dir": "desc"}]})
    api.step(many, "filter", {"where": {"col": "half", "op": "=", "value": 1}})
    kept = dict(zip(api.col(many, "id"), api.col(many, "u")))
    assert len(kept) == 500 and all(first[key] == value for key, value in kept.items())
    assert api.col(many, "u") == sorted(kept.values(), reverse=True)
    # a filter put in front of it leaves every row its number
    api.post(f"/nodes/{many}/steps", {"op": "filter", "params": {"where": {"col": "id", "op": "!=", "value": "7"}}, "at": 1})
    assert dict(zip(api.col(many, "id"), api.col(many, "u"))) == {key: value for key, value in kept.items() if key != "7"}


def test_random_whole_numbers_and_the_bell_curve(api, many):
    dice = made(api, many, "random", {"how": "whole", "low": 1, "high": 6})
    assert set(dice) == {1, 2, 3, 4, 5, 6} and all(isinstance(value, int) for value in dice)
    assert all(125 < dice.count(face) < 210 for face in range(1, 7))  # 167 each, give or take
    assert set(made(api, many, "random", {"how": "whole", "low": -3, "high": -3})) == {-3}
    assert set(made(api, many, "random", {"how": "whole", "low": -1, "high": 1})) == {-1, 0, 1}
    hundred = made(api, many, "random", {"how": "whole"})  # 1 to 100
    assert min(hundred) == 1 and max(hundred) == 100
    bell = made(api, many, "random", {"how": "bell"})
    assert statistics.mean(bell) == pytest.approx(0, abs=0.12) and statistics.stdev(bell) == pytest.approx(1, abs=0.1)
    assert 0.63 < sum(1 for value in bell if abs(value) <= 1) / 1000 < 0.73  # two thirds within one spread
    tall = made(api, many, "random", {"how": "bell", "mean": 170, "spread": 10, "seed": 9})
    assert statistics.mean(tall) == pytest.approx(170, abs=1.2) and statistics.stdev(tall) == pytest.approx(10, abs=1)
    assert set(made(api, many, "random", {"how": "bell", "mean": 5, "spread": 0})) == {5}


@pytest.mark.parametrize(
    "params", [{"how": "whole", "low": 5, "high": 1}, {"how": "whole", "low": 1.5, "high": 3}, {"how": "bell", "spread": -1}, {"how": "dice"}, {"seed": 1.5}, {"seed": -1}, {"how": "whole", "low": 0, "high": 10**18}, {"how": "bell", "mean": "x"}]
)  # fmt: skip
def test_a_random_number_that_cannot_be_read_is_refused_in_words(api, sums, params):
    api.refused_step(sums, "random", params)


# --- C1: if / else ---------------------------------------------------------------------------------------------------------------


def cond(col, op, value):
    return {"col": col, "op": op, "value": value}


def test_the_first_condition_that_holds_gives_the_value(api, sums):
    cases = [{"where": cond("x", ">", 5), "then": "big"}, {"where": cond("x", ">", 0), "then": "small"}]
    assert made(api, sums, "if_else", {"name": "r", "cases": cases, "otherwise": "none"}) == ["big", "none", "none", "none", "small", "none"]
    assert made(api, sums, "if_else", {"name": "r", "cases": cases}) == ["big", None, None, None, "small", None]
    # numbers stay numbers; one text among them makes the column text
    numbers = [{"where": cond("x", ">", 5), "then": 1}, {"where": cond("x", "<", 0), "then": -1}]
    assert made(api, sums, "if_else", {"name": "r", "cases": numbers}) == [1, -1, None, None, None, -1]
    assert made(api, sums, "if_else", {"name": "r", "cases": numbers, "otherwise": 0.5}) == [1, -1, 0.5, 0.5, 0.5, -1]
    assert made(api, sums, "if_else", {"name": "r", "cases": [numbers[0], {"where": cond("x", "<", 0), "then": "neg"}], "otherwise": 0}) == ["1", "neg", "0", "0", "0", "neg"]


def test_a_result_may_be_a_column_or_a_formula(api, sums):
    cases = [{"where": cond("x", ">", 5), "then": {"col": "y"}}, {"where": cond("s", "=", "a"), "then": {"expr": "x * 100"}}]
    assert made(api, sums, "if_else", {"name": "r", "cases": cases, "otherwise": {"col": "k"}}) == [4, 2, 0, 5, 250, -3]
    assert made(api, sums, "if_else", {"name": "r", "cases": [{"where": cond("x", ">", 5), "then": {"col": "d"}}], "otherwise": "2000-01-01"}) == ["2026-01-31"] + ["2000-01-01"] * 5
    assert made(api, sums, "if_else", {"name": "r", "cases": [{"where": cond("x", ">", 5), "then": {"col": "d"}}], "otherwise": "never"}) == ["2026-01-31"] + ["never"] * 5
    assert made(api, sums, "if_else", {"name": "r", "cases": [{"where": cond("x", "<", 5), "then": {"col": "flag"}}], "otherwise": "yes"}) == [True, False, None, True, False, True]
    groups_ = [{"where": {"col": "x", "op": "is_blank"}, "then": "blank"}, {"where": {"any": [cond("s", "=", "a"), cond("k", "<", 0)]}, "then": {"col": "s"}}]
    assert made(api, sums, "if_else", {"name": "r", "cases": groups_}) == ["a", None, None, "blank", "a", "A"]
    typed = [{"where": {"sql": "x > y"}, "then": {"expr": "x - y"}}]
    assert made(api, sums, "if_else", {"name": "r", "cases": typed, "otherwise": {"expr": "y - x"}}) == [6, 7, 2, None, 2, 2.5]


def test_many_conditions_an_older_recipe_and_a_name_that_is_taken(api, sums):
    ladder = [{"where": cond("k", "=", value), "then": f"is {value}"} for value in range(-3, 47)]  # 50 conditions
    assert made(api, sums, "if_else", {"name": "r", "cases": ladder}) == ["is 3", "is 2", "is 0", "is 5", "is -2", "is -3"]
    old = {"name": "r", "where1": cond("x", ">", 5), "then1": "big", "where2": cond("x", ">", 0), "then2": "small", "otherwise": "none"}
    assert made(api, sums, "if_else", old, "r") == ["big", "none", "none", "none", "small", "none"]
    api.step(sums, "if_else", {"name": "x", "cases": [{"where": cond("x", ">", 5), "then": 1}]})
    assert api.names(sums) == M_HEADER and api.col(sums, "x") == [1, None, None, None, None, None]


@pytest.mark.parametrize(
    "params",
    [
        {"name": "r", "cases": []}, {"name": "r"}, {"name": "r", "cases": [{"where": cond("zz", ">", 5), "then": 1}]}, {"name": "r", "cases": [{"where": cond("x", ">", 5), "then": {"col": "zz"}}]},
        {"name": "r", "cases": [{"where": cond("x", ">", 5), "then": {"expr": "x +"}}]}, {"name": "r", "cases": [{"where": cond("x", ">", 5), "then": {"expr": "(select 1 from sums)"}}]},
        {"cases": [{"where": cond("x", ">", 5), "then": 1}]}, {"name": "r", "cases": [{"then": 1}]}, {"name": "r", "cases": [{"where": cond("x", ">", 5)}]}, {"name": "r", "cases": [{"where": cond("x", ">", 5), "then": 1}] * 51},
        {"name": "r", "cases": [{"where": cond("x", ">", "five"), "then": 1}]}, {"name": "r", "cases": "x > 5"}, {"name": "r", "cases": [{"where": cond("x", ">", 5), "then": {"expr": "sum(x)"}}]},
        {"name": "r", "cases": [{"where": cond("x", ">", 5), "then": 1}], "otherwise": {"col": "zz"}},
    ],
)  # fmt: skip
def test_conditions_that_cannot_be_read_are_refused_in_words(api, sums, params):
    api.refused_step(sums, "if_else", params)


MATH_STEPS = [
    ("math", {"col": "x", "fn": "divide", "with": "column", "other": "y"}), ("math", {"col": "x", "fn": "convert", "units": "f_c"}), ("random", {"how": "bell"}), ("random", {"how": "whole"}),
    ("if_else", {"name": "r", "cases": [{"where": cond("x", ">", 5), "then": {"col": "y"}}], "otherwise": {"expr": "x * 2"}}),
]  # fmt: skip


@pytest.mark.parametrize("op, params", MATH_STEPS)
def test_the_math_steps_on_no_rows(api, op, params):
    nid = api.table("none", M_HEADER, [])
    api.step(nid, "set_types", {"columns": {"x": "decimal", "k": "int", "y": "decimal", "d": "date", "flag": "bool"}})
    api.step(nid, op, params)
    assert api.rows(nid) == [] and len(api.names(nid)) == len(M_HEADER) + 1


# ====================================================================== in the middle of a path


def test_a_calculated_step_in_the_middle_is_edited_switched_off_and_undone(api, sales):
    rank = api.step(sales, "rank", {"col": "x", "ties": "groups", "n": 2, "name": "half"})
    api.step(sales, "filter", {"where": {"col": "half", "op": "=", "value": 1}})
    assert api.col(sales, "id") == ["1", "4", "6", "7", "9"]  # 10, 7, 6, 5, 5 | 3, 2, 1, 0, -4
    # a step put before the rank changes what it ranks: the largest five of what is left
    mid = api.post(f"/nodes/{sales}/steps", {"op": "math", "params": {"col": "x", "fn": "negate", "name": "x"}, "at": 1})["step_id"]
    assert [step["op"] for step in api.case.recipe["nodes"][sales]["steps"]] == ["set_types", "math", "rank", "filter"]
    assert api.col(sales, "id") == ["3", "5", "8", "10", "11"]
    assert api.col(sales, "x", at=mid)[:3] == [-10, None, 4] and "half" not in api.names(sales, at=mid)
    api.ok(api.client.patch(f"{api.base}/nodes/{sales}/steps/{rank}", json={"params": {"col": "x", "ties": "groups", "n": 5, "name": "half"}}))
    assert api.col(sales, "id") == ["3", "8"]  # the two largest of -x: 4 and 0
    api.ok(api.client.patch(f"{api.base}/nodes/{sales}/steps/{mid}", json={"enabled": False}))
    assert api.col(sales, "id") == ["1", "9"] and api.status(sales)["status"] == "ok"
    api.ok(api.client.patch(f"{api.base}/nodes/{sales}/steps/{rank}", json={"enabled": False}))
    status = api.status(sales)
    assert status["status"] != "ok" and "half" in plain(status["error"]["message"])
    api.post("/undo")
    api.post("/undo")
    assert api.col(sales, "id") == ["3", "8"]
    api.ok(api.client.delete(f"{api.base}/nodes/{sales}/steps/{mid}"))
    assert api.col(sales, "id") == ["1", "9"]
    api.post("/undo")
    api.post("/undo")
    assert api.col(sales, "id") == ["3", "5", "8", "10", "11"]
