"""Date coverage and order: placeholder and future dates, gaps, an unfinished last period, two
dates in the wrong order, mixed time zones (SPEC 6)."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import checks
from tests.verification.checks.test_checks_kit import (
    apply_fix,
    cur,  # noqa: F401 - fixture
    find,
    ids,
    make,
    run,
    scalar,
    shown,
    well_formed,
)

TODAY = date(2026, 11, 16)
LOADS = {"load_id": "VARCHAR", "site": "VARCHAR", "day": "DATE", "units": "BIGINT"}


@pytest.fixture(autouse=True)
def today(monkeypatch):
    monkeypatch.setattr(checks, "_today", lambda: TODAY)


def _days(first: date, last: date, per_day: int = 5, skip: tuple[date, date] | None = None) -> list[tuple]:
    """`per_day` loads on every day from first to last, except from skip[0] to skip[1]."""
    rows, day = [], first
    while day <= last:
        if not (skip and skip[0] <= day <= skip[1]):
            rows += [(f"L{len(rows) + i:05d}", ("Reno", "Dallas")[i % 2], day, 4 + i) for i in range(per_day)]
        day += timedelta(days=1)
    return rows


# ---------------------------------------------------------------- odd dates


def test_placeholder_dates_and_dates_after_today(cur):
    rows = _days(date(2026, 2, 2), date(2026, 3, 29))
    odd = [date(1900, 1, 1)] * 3 + [date(9999, 12, 31), date(2031, 5, 5), date(2027, 1, 2)]
    make(cur, "loads", LOADS, rows + [(f"X{i}", "Reno", day, 1) for i, day in enumerate(odd)])
    result = run(cur, "loads")
    check = find(result, "odd_dates:day")
    assert check["level"] == "amber" and check["rows"] == 6 and check["columns"] == ["day"]
    assert check["title"] == "day: 6 odd dates"
    assert check["says"] == "4 rows dated 1900-01-01 and 9999-12-31 and 2 rows after today (latest May 5 2031)"
    assert check["impact"]["share"] == pytest.approx(6 / scalar(cur, "SELECT sum(units) FROM loads"), abs=1e-6)
    assert shown(cur, "loads", check) == 6
    fix = check["fixes"][0]
    assert fix["label"] == "Blank out these 6 dates" and fix["step"]["op"] == "update"
    assert fix["step"]["params"]["set"] == [{"col": "day", "expr": "NULL"}]
    assert fix["step"]["params"]["where"] == check["show"]
    assert not ids(result, "date_gaps") and not ids(result, "partial_period"), "odd dates do not stretch the period"
    well_formed(cur, "loads", result)
    apply_fix(cur, "loads", check)
    assert cur.execute("SELECT min(day), max(day), count(*) - count(day) FROM loads").fetchone() == (
        date(2026, 2, 2),
        date(2026, 3, 29),
        6,
    )
    assert not ids(run(cur, "loads"), "odd_dates")


def test_odd_times_in_a_date_and_time_column(cur):
    rows = [(f"L{i:03d}", f"2026-03-{1 + i % 28:02d} 08:{i % 60:02d}:00") for i in range(120)]
    rows += [("X1", "1970-01-01 00:00:00"), ("X2", "2030-01-01 12:00:00")]
    make(cur, "scans", {"scan": "VARCHAR", "at": "TIMESTAMP"}, rows)
    check = find(run(cur, "scans"), "odd_dates:at")
    assert check["rows"] == 2 and shown(cur, "scans", check) == 2
    assert "1 row dated 1970-01-01 and 1 row after today (latest Jan 1 2030)" in check["says"]
    apply_fix(cur, "scans", check)
    assert not ids(run(cur, "scans"), "odd_dates")


def test_odd_dates_are_shown_with_filter_values_between_1900_and_2100_only(cur):
    odd = [date(1899, 12, 30), date(1900, 1, 1), date(26, 3, 15), date(9999, 12, 31), date(2027, 1, 2)]
    make(cur, "loads", LOADS, _days(date(2026, 2, 2), date(2026, 3, 29)) + [(f"X{i}", "Reno", day, 1) for i, day in enumerate(odd)])
    check = find(run(cur, "loads"), "odd_dates:day")
    assert check["rows"] == 5
    assert check["show"] == {
        "any": [{"col": "day", "op": "<", "value": "1901-01-01"}, {"col": "day", "op": ">=", "value": "2026-11-17"}]
    }
    assert shown(cur, "loads", check) == 5
    apply_fix(cur, "loads", check)
    assert not ids(run(cur, "loads"), "odd_dates")


def test_when_9999_is_the_convention_only_the_real_future_dates_are_odd(cur):
    rows = [(f"L{i:03d}", "Reno", date(9999, 12, 31) if i % 3 else date(2026, 3, 1 + i % 28), 2) for i in range(90)]
    make(cur, "contracts", LOADS, rows + [("X1", "Reno", date(2031, 5, 5), 1), ("X2", "Reno", date(2040, 1, 1), 1)])
    check = find(run(cur, "contracts"), "odd_dates:day")
    assert check["rows"] == 2 and "2 rows after today (latest Jan 1 2040)" in check["says"]
    assert check["show"] == {
        "all": [{"col": "day", "op": ">=", "value": "2026-11-17"}, {"col": "day", "op": "<=", "value": "2100-12-31"}]
    }
    assert shown(cur, "contracts", check) == 2
    make(cur, "contracts", LOADS, rows + [("X1", "Reno", date(2031, 5, 5), 1), ("X2", "Reno", date(2150, 1, 1), 1)])
    check = find(run(cur, "contracts"), "odd_dates:day")
    assert set(check["show"]) == {"sql"}, "a day after 2100 that is not 9999-12-31 can only be told apart in SQL"
    assert shown(cur, "contracts", check) == 2
    apply_fix(cur, "contracts", check)
    assert not ids(run(cur, "contracts"), "odd_dates")


def test_dates_up_to_today_are_fine_and_a_column_of_placeholders_is_how_the_column_is(cur):
    make(cur, "loads", LOADS, _days(TODAY - timedelta(days=40), TODAY))
    assert not ids(run(cur, "loads"), "odd_dates")
    rows = [(f"L{i:03d}", "Reno", date(9999, 12, 31) if i % 3 else date(2026, 3, 1 + i % 28), 2) for i in range(90)]
    make(cur, "contracts", LOADS, rows)
    assert not ids(run(cur, "contracts"), "odd_dates"), "open-ended on most rows is a convention, not a slip"


# ---------------------------------------------------------------- gaps


def test_a_run_of_days_without_rows_in_a_daily_column(cur):
    make(cur, "loads", LOADS, _days(date(2026, 2, 2), date(2026, 3, 29), skip=(date(2026, 3, 10), date(2026, 3, 14))))
    result = run(cur, "loads")
    check = find(result, "date_gaps:day")
    assert check["level"] == "amber" and check["columns"] == ["day"] and check["fixes"] == []
    assert check["title"] == "day: no rows for 5 days"
    assert check["says"] == "Mar 10 to Mar 14 2026"
    assert check["more"] == "A trend dips there, and totals for that time are short."
    assert check["examples"] == ["2026-03-10 to 2026-03-14"]
    assert shown(cur, "loads", check) == 10, "the rows of the day before and the day after the gap"
    well_formed(cur, "loads", result)


def test_several_gaps_name_the_longest(cur):
    rows = _days(date(2026, 1, 1), date(2026, 3, 31), skip=(date(2026, 1, 20), date(2026, 1, 22)))
    rows = [row for row in rows if not date(2026, 2, 26) <= row[2] <= date(2026, 3, 4)]
    make(cur, "loads", LOADS, rows)
    check = find(run(cur, "loads"), "date_gaps:day")
    assert check["title"] == "day: no rows for 7 days"
    assert check["says"] == "2 gaps of 3 or more days; the longest Feb 26 to Mar 4 2026"
    assert check["examples"] == ["2026-01-20 to 2026-01-22", "2026-02-26 to 2026-03-04"]


def test_weekends_off_and_weekly_data_are_not_gaps(cur):
    weekdays = [row for row in _days(date(2026, 2, 2), date(2026, 3, 27)) if row[2].weekday() < 5]
    make(cur, "loads", LOADS, weekdays)
    assert not ids(run(cur, "loads"), "date_gaps")
    mondays = [row for row in _days(date(2026, 1, 5), date(2026, 6, 29)) if row[2].weekday() == 0]
    make(cur, "loads", LOADS, mondays)
    assert not ids(run(cur, "loads"), "date_gaps"), "a column with rows once a week is not daily"


# ---------------------------------------------------------------- an unfinished last period


def test_a_last_month_that_stops_early(cur):
    rows = _days(date(2025, 5, 1), date(2025, 9, 12), per_day=10)  # a Friday: the last week is nearly whole
    make(cur, "loads", LOADS, rows)
    result = run(cur, "loads")
    check = find(result, "partial_period:day")
    september = [row for row in rows if row[2] >= date(2025, 9, 1)]
    assert check["level"] == "amber" and check["rows"] == len(september) == 120 and check["columns"] == ["day"]
    assert check["title"] == "day: Sep 2025 stops on the 12th"
    assert check["says"] == "Sep 2025: 120 rows vs a usual 310"
    assert check["more"] == "day stops on Sep 12 2025. A trend reads the unfinished period as a drop."
    assert check["impact"]["share"] == pytest.approx(sum(r[3] for r in september) / sum(r[3] for r in rows), abs=1e-6)
    assert check["show"] == {"col": "day", "op": ">=", "value": "2025-09-01"} and shown(cur, "loads", check) == 120
    fix = check["fixes"][0]
    assert fix["label"] == "Leave out Sep 2025" and len(check["fixes"]) == 1
    assert fix["step"] == {"op": "filter", "params": {"where": check["show"], "mode": "remove"}}
    assert fix["assumption"] == "Left out Sep 2025 (120 rows) because day stops on Sep 12 2025"
    well_formed(cur, "loads", result)
    apply_fix(cur, "loads", check)
    assert scalar(cur, "SELECT max(day) FROM loads") == date(2025, 8, 31)
    assert not ids(run(cur, "loads"), "partial_period")


def test_a_month_and_a_week_that_both_stop_early_are_one_check(cur):
    make(cur, "loads", LOADS, _days(date(2024, 8, 1), date(2024, 11, 12), per_day=10))  # a Tuesday
    check = find(run(cur, "loads"), "partial_period:day")
    assert check["title"] == "day: Nov 2024 stops on the 12th"
    assert check["says"] == "Nov 2024: 120 rows vs a usual 310; the week of Nov 11 2024: 20 rows vs a usual 70"
    assert check["more"] == "day stops on Nov 12 2024. A trend reads the unfinished period as a drop."
    assert [fix["label"] for fix in check["fixes"]] == [
        "Leave out Nov 2024",
        "Leave out the week of Nov 11 2024",
    ]
    assert check["fixes"][1]["step"]["params"]["where"] == {"col": "day", "op": ">=", "value": "2024-11-11"}


def test_a_last_week_that_stops_early_within_a_full_looking_month(cur):
    make(cur, "loads", LOADS, _days(date(2026, 2, 2), date(2026, 3, 24)))  # a Tuesday
    check = find(run(cur, "loads"), "partial_period:day")
    assert check["title"] == "day: the week of Mar 23 2026 stops on Tuesday" and check["rows"] == 10
    assert check["show"] == {"col": "day", "op": ">=", "value": "2026-03-23"}
    apply_fix(cur, "loads", check)
    assert not ids(run(cur, "loads"), "partial_period")


def test_complete_periods_and_too_few_periods_say_nothing(cur):
    make(cur, "loads", LOADS, _days(date(2025, 5, 1), date(2025, 8, 31)))
    assert not ids(run(cur, "loads"), "partial_period"), "the last month and the last week run to their last day"
    make(cur, "loads", LOADS, _days(date(2025, 5, 1), date(2025, 8, 22)))
    assert not ids(run(cur, "loads"), "partial_period"), "22 of 31 days is most of a month, and the week ends on a Friday"
    make(cur, "loads", LOADS, _days(date(2026, 3, 2), date(2026, 3, 11)))
    assert not ids(run(cur, "loads"), "partial_period"), "two weeks are not enough to know a usual week"


# ---------------------------------------------------------------- two dates in the wrong order

TRIPS = {"trip": "VARCHAR", "site": "VARCHAR", "shipped": "DATE", "delivered": "DATE", "units": "BIGINT"}


def _trips(wrong: int, site: str = "Reno") -> list[tuple]:
    rows = [(f"T{i:03d}", ("Reno", "Dallas")[i % 2], date(2026, 3, 1 + i % 20), date(2026, 3, 2 + i % 20 + i % 3), 5) for i in range(300)]
    return rows + [(f"W{i}", site, date(2026, 3, 10), date(2026, 3, 4 + i % 3), 5) for i in range(wrong)]


def test_delivered_before_shipped(cur):
    make(cur, "trips", TRIPS, _trips(7, site="Laredo"))
    result = run(cur, "trips")
    check = find(result, "date_order:shipped+delivered")
    assert check["level"] == "amber" and check["rows"] == 7 and check["columns"] == ["shipped", "delivered"]
    assert check["title"] == "delivered is before shipped on 7 rows"
    assert check["says"] == "Same day or later on the other 300 rows"
    assert check["explained_by"] == {"col": "site", "values": ["Laredo"], "text": "all site = Laredo"}
    assert check["impact"] == {"measure": "units", "share": round(35 / 1535, 6), "text": "2.3% of units"}
    assert check["show"] == {"sql": '"delivered" < "shipped"'} and shown(cur, "trips", check) == 7
    assert [fix["label"] for fix in check["fixes"]] == ["Remove these 7 rows", "Blank out delivered"]
    assert check["fixes"][0]["step"] == {"op": "filter", "params": {"where": check["show"], "mode": "remove"}}
    assert check["fixes"][0]["assumption"] == "Removed 7 rows where delivered is before shipped (2.3% of units)"
    assert check["fixes"][1]["step"] == {
        "op": "update",
        "params": {"set": [{"col": "delivered", "expr": "NULL"}], "where": check["show"]},
    }
    well_formed(cur, "trips", result)
    apply_fix(cur, "trips", check, 1)
    assert scalar(cur, "SELECT count(*) FROM trips WHERE delivered IS NULL") == 7
    assert not ids(run(cur, "trips"), "date_order")


def test_the_usual_order_is_found_whichever_column_comes_first(cur):
    rows = [(row[0], row[1], row[3], row[2], row[4]) for row in _trips(4)]  # the columns swapped
    make(cur, "trips", {"trip": "VARCHAR", "site": "VARCHAR", "delivered": "DATE", "shipped": "DATE", "units": "BIGINT"}, rows)
    check = find(run(cur, "trips"), "date_order:shipped+delivered")
    assert check["title"] == "delivered is before shipped on 4 rows" and check["explained_by"] is None
    apply_fix(cur, "trips", check)
    assert scalar(cur, "SELECT count(*) FROM trips") == 300
    assert not ids(run(cur, "trips"), "date_order")


def test_dates_with_no_usual_order_or_too_few_rows_say_nothing(cur):
    rows = [(f"T{i:03d}", "Reno", date(2026, 3, 1 + i % 20), date(2026, 3, 1 + (i * 7) % 20), 5) for i in range(300)]
    make(cur, "trips", TRIPS, rows)
    assert not ids(run(cur, "trips"), "date_order")
    make(cur, "trips", TRIPS, _trips(1)[285:])
    assert not ids(run(cur, "trips"), "date_order")
    make(cur, "trips", TRIPS, _trips(0))
    assert not ids(run(cur, "trips"), "date_order"), "always in order: nothing to report"


def test_a_date_is_compared_with_a_date_and_time_by_the_day(cur):
    rows = [(f"T{i:03d}", date(2026, 3, 1 + i % 20), f"2026-03-{1 + i % 20:02d} 09:30:00") for i in range(100)]
    rows += [("W1", date(2026, 3, 10), "2026-03-09 23:00:00"), ("W2", date(2026, 3, 10), "2026-03-08 01:00:00")]
    make(cur, "trips", {"trip": "VARCHAR", "shipped": "DATE", "scanned": "TIMESTAMP"}, rows)
    check = find(run(cur, "trips"), "date_order:shipped+scanned")
    assert check["rows"] == 2 and shown(cur, "trips", check) == 2
    assert check["show"] == {"sql": 'CAST("scanned" AS DATE) < CAST("shipped" AS DATE)'}


# ---------------------------------------------------------------- time zones


def test_times_stamped_with_different_zones(cur):
    stamps = ["2026-03-01 10:00 PST"] * 40 + ["2026-03-01 13:00 EST"] * 25 + ["2026-03-01 09:15"] * 10
    stamps += ["2026-03-02T08:00:00+05:30"] * 2
    make(cur, "scans", {"scan": "VARCHAR", "ship_time": "VARCHAR"}, [(f"S{i:03d}", stamp) for i, stamp in enumerate(stamps)])
    result = run(cur, "scans")
    check = find(result, "time_zones:ship_time")
    assert check["level"] == "amber" and check["rows"] == 37 and check["fixes"] == []
    assert check["says"] == "PST 40, EST 25, none 10 and +0530 2"
    assert check["examples"] == ["PST", "EST", "none", "+0530"]
    assert shown(cur, "scans", check) == 37
    well_formed(cur, "scans", result)


def test_one_zone_bare_times_or_other_text_are_not_mixed_zones(cur):
    for stamps in (["2026-03-01 10:00 PST", "2026-03-02 11:30 PST"], ["2026-03-01 10:00", "2026-03-02 11:30"], ["Reno", "Dallas"]):
        make(cur, "scans", {"scan": "VARCHAR", "ship_time": "VARCHAR"}, [(f"S{i:03d}", stamps[i % 2]) for i in range(40)])
        assert not ids(run(cur, "scans"), "time_zones")


def test_zones_of_a_typed_time_column_are_read_from_the_original_text(cur):
    stamps = ["2026-03-01 10:00:00 PST"] * 30 + ["2026-03-01 13:00:00 EST"] * 12
    make(cur, "landing", {"c1": "VARCHAR", "c2": "VARCHAR"}, [(f"S{i:03d}", stamp) for i, stamp in enumerate(stamps)])
    cur.execute("CREATE TABLE raw_scans AS SELECT c1, c2, __ord AS __rid FROM landing")
    cur.execute(
        "CREATE TABLE scans AS SELECT c1 AS scan, CAST(left(c2, 19) AS TIMESTAMP) AS ship_time, "
        "CAST(__rid AS VARCHAR) AS __rid, __rid AS __ord FROM raw_scans"
    )
    assert not ids(run(cur, "scans"), "time_zones")
    check = find(run(cur, "scans", raw={"table": "raw_scans", "columns": {"scan": "c1", "ship_time": "c2"}}), "time_zones:ship_time")
    assert check["rows"] == 12 and check["says"] == "PST 30 and EST 12"
    assert check["show"]["value"] == [str(i) for i in range(31, 43)]
