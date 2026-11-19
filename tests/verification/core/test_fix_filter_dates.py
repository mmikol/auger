"""Fix 6: a filter compares with every date a table can hold (year 1 to 9999), so "Show rows" works
for a bar that ends on 2101-01-01 or holds a stray 9999-12-31. Text that is not a date is refused."""

from __future__ import annotations

from datetime import date, datetime

import duckdb
import pytest

from app import steps
from app.errors import UserError
from app.filters import compile_filter, describe_filter
from app.sqlutil import columns_of, parse_cell, read_moment
from tests.helpers import add_step, add_table, column

DAYS = [
    date(1, 1, 1), date(26, 3, 15), date(999, 12, 31), date(1899, 12, 31), date(1900, 1, 1), date(2026, 3, 15),
    date(2100, 12, 31), date(2101, 1, 1), date(2400, 2, 29), date(9999, 12, 31), None,
]  # fmt: skip
MOMENTS = [None if day is None else datetime(day.year, day.month, day.day, 23, 59, 59) for day in DAYS]


@pytest.fixture(scope="module")
def cur():
    con = duckdb.connect(":memory:", config={"threads": 1})
    cursor = con.cursor()
    cursor.execute("CREATE TABLE t (id INTEGER, day DATE, moment TIMESTAMP)")
    cursor.executemany("INSERT INTO t VALUES (?, ?, ?)", [(n, day, moment) for n, (day, moment) in enumerate(zip(DAYS, MOMENTS))])
    yield cursor
    con.close()


@pytest.fixture(scope="module")
def columns(cur):
    return columns_of(cur, "t")


def ids(cur, columns, model) -> list[int]:
    where = compile_filter(model, columns, "t")
    return [row[0] for row in cur.execute(f"SELECT id FROM t WHERE {where} ORDER BY id").fetchall()]


def expected(test) -> list[int]:
    """The same question asked of the Python values."""
    return [n for n, day in enumerate(DAYS) if day is not None and test(day)]


@pytest.mark.parametrize("day", [day for day in DAYS if day is not None])
def test_every_date_a_table_can_hold_can_be_filtered_on(cur, columns, day):
    text = day.isoformat()  # what the grid, a bar and a value list send: zero-padded to four digits
    assert ids(cur, columns, {"col": "day", "op": "=", "value": text}) == expected(lambda d: d == day)
    assert ids(cur, columns, {"col": "day", "op": "<=", "value": text}) == expected(lambda d: d <= day)
    assert ids(cur, columns, {"col": "day", "op": ">", "value": text}) == expected(lambda d: d > day)
    assert ids(cur, columns, {"col": "day", "op": "in", "value": [text, None]}) == sorted([*expected(lambda d: d == day), 10])
    stamp = f"{text} 23:59:59"
    assert ids(cur, columns, {"col": "moment", "op": "=", "value": stamp}) == expected(lambda d: d == day)
    assert ids(cur, columns, {"col": "moment", "op": "<", "value": stamp}) == expected(lambda d: d < day)
    assert ids(cur, columns, {"col": "moment", "op": ">=", "value": text}) == expected(lambda d: d >= day)  # midnight of that day


def test_a_bar_that_ends_past_2100_and_a_stray_last_day_of_time(cur, columns):
    bar = {"col": "day", "op": "between", "value": ["2026-01-01", "2101-01-01"]}
    assert ids(cur, columns, bar) == expected(lambda d: date(2026, 1, 1) <= d <= date(2101, 1, 1)) == [5, 6, 7]
    assert ids(cur, columns, {"col": "day", "op": "=", "value": "9999-12-31"}) == [9]
    assert ids(cur, columns, {"col": "day", "grain": "year", "op": "=", "value": "9999-01-01"}) == [9]
    assert ids(cur, columns, {"col": "day", "grain": "month", "op": "between", "value": ["2100-12-01", "2101-01-01"]}) == [6, 7]
    assert ids(cur, columns, {"col": "moment", "op": "between", "value": ["0001-01-01", "1900-01-01 23:59:59"]}) == [0, 1, 2, 3, 4]
    assert ids(cur, columns, {"not": {"col": "day", "op": "<", "value": "2101-01-01"}}) == [7, 8, 9, 10]
    assert describe_filter(bar) == "day Between 2026-01-01 AND 2101-01-01"


@pytest.mark.parametrize("typed, day", [
    ("1/1/2101", date(2101, 1, 1)), ("12/31/9999", date(9999, 12, 31)), ("3/15/26", date(2026, 3, 15)),
    ("15-Mar-0026", date(26, 3, 15)), ("31-Dec-1899", date(1899, 12, 31)), ("2400-2-29", date(2400, 2, 29)),
    ("2101-01-01T00:00", date(2101, 1, 1)), (" 9999-12-31 ", date(9999, 12, 31)),
])  # fmt: skip
def test_typed_forms_are_read_in_every_year(cur, columns, typed, day):
    assert ids(cur, columns, {"col": "day", "op": "=", "value": typed}) == expected(lambda d: d == day)


@pytest.mark.parametrize("value", [
    "tomorrow", "2026-02-30", "2101-13-01", "0000-01-01", "10000-01-01", "99999-12-31", "2026-03-15 25:00", "31/12/2026",
    "9999-12-32", "2101", "2101-01", "-0001-01-01", "0001-01-01 (BC)", "20260315", 20260315, True, 2101.5, ["2101-01-01"], {"a": 1},
])  # fmt: skip
def test_text_that_is_not_a_date_is_still_refused(columns, value):
    for name, needs in (("day", "a date such as 2026-03-15"), ("moment", "a date and time such as 2026-03-15 14:30")):
        with pytest.raises(UserError) as refused:
            compile_filter({"col": name, "op": ">=", "value": value}, columns, "t")
        assert refused.value.message.startswith(f'The filter on "{name}" needs {needs}, but got ')


def test_read_moment_against_python_and_the_typed_cell_rule():
    assert read_moment("9999-12-31") == "9999-12-31 00:00:00" and read_moment("0001-01-01 5:07") == "0001-01-01 05:07:00"
    assert read_moment("2101-01-01 23:59:59.999") == "2101-01-01 23:59:59"
    for year in (1, 26, 999, 1000, 1899, 1900, 2100, 2101, 5000, 9999):
        for month, day in ((1, 1), (2, 28), (12, 31)):
            want = datetime(year, month, day, 13, 5, 9)
            assert read_moment(f"{year:04d}-{month:02d}-{day:02d} 13:05:09") == want.isoformat(sep=" ")
            assert read_moment(f"{month}/{day}/{year:04d} 13:05:09") == want.isoformat(sep=" ")
    for text in ("", "x", "2026-02-30", "0000-01-01", "10000-01-01"):
        with pytest.raises(ValueError):
            read_moment(text)
    # a cell typed by hand keeps its guard: a year outside 1900-2100 is a typing mistake there
    assert parse_cell("2100-12-31", "date") == "2100-12-31"
    for typed in ("2101-01-01", "9999-12-31", "1899-12-31"):
        with pytest.raises(UserError):
            parse_cell(typed, "date")


def test_a_filter_step_on_far_dates_keeps_the_right_rows(case):
    rows = [["a", "2026-03-15"], ["b", "9999-12-31"], ["c", "2101-01-01"], ["d", None], ["e", "0026-03-15"]]
    nid = add_table(case, "orders", ["id", "due"], rows)
    add_step(case, nid, "formula", name="due", expr="CAST(due AS DATE)")  # dates as a query or formula leaves them
    assert column(case, nid, "due") == [date(2026, 3, 15), date(9999, 12, 31), date(2101, 1, 1), None, date(26, 3, 15)]
    sid = add_step(case, nid, "filter", where={"col": "due", "op": "between", "value": ["2101-01-01", "9999-12-31"]})
    assert column(case, nid, "id") == ["b", "c"]
    steps.update_step(case, nid, sid, {"where": {"col": "due", "op": "in", "value": ["9999-12-31", "0026-03-15"]}, "mode": "remove"})
    assert column(case, nid, "id") == ["a", "c", "d"]
    assert steps.describe(case.recipe["nodes"][nid]["steps"][-1]) == "Filter: Remove due In (9999-12-31, 0026-03-15)"
