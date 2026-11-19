"""measures: aggregate SQL for value, n, num and den; kinds, names and formats (SPEC 2.3)."""

from datetime import date

import duckdb
import pytest

from app.errors import UserError
from app.measures import AGGS, measure_name, measure_sql, part_name, part_sql
from app.sqlutil import columns_of

LATE = {"col": "late", "op": "=", "value": True}


@pytest.fixture(scope="module")
def cur():
    con = duckdb.connect(":memory:", config={"threads": 1, "ieee_floating_point_ops": False})
    cursor = con.cursor()
    cursor.execute(
        """CREATE TABLE t AS SELECT * FROM (VALUES
            ('Kestrel', 'a', 5, 10.0, TRUE, DATE '2026-03-09'),
            ('Kestrel', 'b', 1, 20.0, FALSE, DATE '2026-03-15'),
            ('Summit', NULL, NULL, NULL, NULL, NULL),
            ('Summit', '  ', 4, 30.0, TRUE, DATE '2026-04-01'),
            ('Summit', 'a', 10, 40.0, FALSE, DATE '2025-12-31')
        ) v(carrier, code, units, cost, late, ship_date)"""
    )
    yield cursor
    con.close()


@pytest.fixture(scope="module")
def columns(cur):
    return columns_of(cur, "t")


def run(cur, columns, measure, by: str | None = None) -> list[tuple]:
    m = measure_sql(measure, columns, "shipments")
    group = f"{by}, " if by else ""
    tail = f" GROUP BY {by} ORDER BY {by}" if by else ""
    return cur.execute(f"SELECT {group}{m.value}, {m.n}, {m.num}, {m.den} FROM t{tail}").fetchall()


@pytest.mark.parametrize(
    "measure, kind, name, expected",
    [
        ({"kind": "agg", "agg": "sum", "col": "units"}, "additive", "Total units", (20, 5, None, None)),
        ({"agg": "count"}, "additive", "Rows", (5, 5, None, None)),
        ({"agg": "count", "col": "units"}, "additive", "Count of units", (4, 5, None, None)),
        ({"agg": "count", "col": "code"}, "additive", "Count of code", (3, 5, None, None)),  # blank text is not counted
        ({"agg": "count_distinct", "col": "code"}, "level", "Different code values", (2, 5, None, None)),
        ({"agg": "count_distinct", "col": "carrier"}, "level", "Different carrier values", (2, 5, None, None)),
        ({"agg": "avg", "col": "cost"}, "level", "Average cost", (25.0, 5, None, None)),
        ({"agg": "median", "col": "units"}, "level", "Median units", (4.5, 5, None, None)),
        ({"agg": "min", "col": "ship_date"}, "level", "Lowest ship_date", (date(2025, 12, 31), 5, None, None)),
        ({"agg": "max", "col": "units"}, "level", "Highest units", (10, 5, None, None)),
        ({"agg": "p90", "col": "cost"}, "level", "90th percentile cost", (37.0, 5, None, None)),
        ({"agg": "sum", "col": "units", "where": LATE}, "additive", "Total units where late = yes", (9, 5, None, None)),
        ({"agg": "count", "where": {"col": "units", "op": ">", "value": 100}}, "additive", "Rows where units > 100", (0, 5, None, None)),
        (
            {"kind": "ratio", "num": {"agg": "sum", "col": "cost"}, "den": {"agg": "sum", "col": "units"}},
            "rate",
            "Total cost / Total units",
            (5.0, 5, 100.0, 20),
        ),
        ({"kind": "share", "where": LATE}, "rate", "Late rate", (0.4, 5, 2, 5)),
        (
            {"kind": "share", "where": {"col": "carrier", "op": "=", "value": "Summit"}},
            "rate",
            'Share where carrier = "Summit"',
            (0.6, 5, 3, 5),
        ),
    ],
)
def test_every_measure(cur, columns, measure, kind, name, expected):
    m = measure_sql(measure, columns)
    # a chart series without a name of its own keeps the old words (SPEC 31); the formal names: test_naming.py
    assert (m.kind, m.name) == (kind, name) == (m.kind, measure_name(measure, 1))
    assert run(cur, columns, measure) == [expected]


def test_every_agg_is_covered_above():
    old = {"sum", "avg", "median", "min", "max", "count", "count_distinct", "p90"}
    newer = {"stddev", "var", "first", "last", "mode", "list", "list_distinct", "pct", "product", "wavg", "at_max", "at_min", "corr", "slope"}
    assert set(AGGS) == old | newer  # the newer ones: tests/verification/parity/test_reshape_aggs.py


def test_breakdowns_select_value_n_num_den_per_segment(cur, columns):
    share = {"kind": "share", "where": LATE}
    assert run(cur, columns, share, "carrier") == [("Kestrel", 0.5, 2, 1, 2), ("Summit", 1 / 3, 3, 1, 3)]
    total = {"agg": "sum", "col": "units"}
    parts = run(cur, columns, total, "carrier")
    assert sum(row[1] for row in parts) == run(cur, columns, total)[0][0]  # additive: segments add up to the total


def test_dividing_by_nothing_gives_blank_and_a_sum_over_nothing_is_zero(cur, columns):
    nothing = {"col": "units", "op": ">", "value": 100}
    ratio = {"kind": "ratio", "num": {"agg": "sum", "col": "cost"}, "den": {"agg": "count", "where": nothing}}
    assert run(cur, columns, ratio) == [(None, 5, 100.0, 0)]
    assert run(cur, columns, {"agg": "sum", "col": "units", "where": nothing}) == [(0, 5, None, None)]
    assert run(cur, columns, {"agg": "avg", "col": "units", "where": nothing}) == [(None, 5, None, None)]


def test_name_and_format_can_be_given(columns):
    m = measure_sql({"agg": "sum", "col": "cost", "name": "Freight spend", "format": "currency"}, columns)
    assert (m.name, m.format) == ("Freight spend", "currency")
    assert measure_sql({"kind": "share", "where": LATE}, columns).format == "percent"
    assert measure_sql({"agg": "avg", "col": "cost"}, columns).format == "auto"
    assert part_name({"agg": "count"}) == "count" and part_name({"agg": "count"}, 1) == "Rows"


def test_extra_condition_joins_the_parts_own_filter(cur, columns):
    part = {"agg": "sum", "col": "units", "where": LATE}
    sql = part_sql(part, columns, extra_where="carrier = 'Summit'")
    assert cur.execute(f"SELECT {sql} FROM t").fetchone() == (4,)


@pytest.mark.parametrize(
    "measure, words",
    [
        ({"agg": "sum", "col": "carrier"}, '"carrier" is not a number.'),
        ({"agg": "avg", "col": "ship_date"}, '"ship_date" is not a number.'),
        ({"agg": "median", "col": "late"}, '"late" is not a number.'),
        ({"agg": "p90", "col": "code"}, '"code" is not a number.'),
        ({"agg": "sum"}, "Pick a column"),
        ({"agg": "total", "col": "units"}, "Pick what to calculate"),
        ({"agg": "avg", "col": "gone"}, 'The column "gone" no longer exists in shipments.'),
        ({"kind": "share"}, "needs a condition"),
        ({"kind": "ratio", "num": {"agg": "sum", "col": "cost"}}, "Pick what to calculate"),
        ({"kind": "mystery"}, "not a kind of measure"),
        ({"agg": "count", "format": "fancy"}, "not a number format"),
        ({"agg": "count", "where": {"col": "nope", "op": "is_blank"}}, 'The column "nope" no longer exists'),
        ("units", "Pick something to measure"),
    ],
)
def test_measures_that_cannot_work_say_why(columns, measure, words):
    with pytest.raises(UserError) as caught:
        measure_sql(measure, columns, "shipments")
    assert words in caught.value.message
