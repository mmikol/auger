"""dims: the SQL of a dimension's value, its natural order, names and labels (SPEC 2.2)."""

from datetime import date, datetime

import duckdb
import pytest

from app import dims
from app.errors import UserError
from app.sqlutil import columns_of, family


@pytest.fixture(scope="module")
def cur():
    con = duckdb.connect(":memory:", config={"threads": 1})
    cursor = con.cursor()
    cursor.execute(
        """CREATE TABLE t AS SELECT * FROM (VALUES
            ('Kestrel', 5, 1.5, TRUE, DATE '2026-03-09', TIMESTAMP '2026-03-09 10:30:00'),
            ('Summit', 0, 20.0, FALSE, DATE '2026-03-15', TIMESTAMP '2026-03-15 23:00:00'),
            (NULL, NULL, NULL, NULL, NULL, NULL),
            ('  ', -3, 7.25, TRUE, DATE '2026-04-01', TIMESTAMP '2026-04-01 00:00:00'),
            ('Kestrel', 12, 100.0, FALSE, DATE '2025-12-31', TIMESTAMP '2025-12-31 08:00:00')
        ) v(carrier, units, cost, late, ship_date, ts)"""
    )
    yield cursor
    con.close()


@pytest.fixture(scope="module")
def columns(cur):
    return columns_of(cur, "t")


def segments(cur, columns, dim) -> list[tuple]:
    """(value, rows) per segment in the dimension's natural order."""
    value, _ = dims.dim_sql(dim, columns)
    order = dims.dim_order_sql(dim, columns)
    return cur.execute(f"SELECT {value} AS v, count(*) FROM t GROUP BY ALL ORDER BY min({order}) NULLS LAST").fetchall()


@pytest.mark.parametrize(
    "dim, fam, expected",
    [
        ({"col": "carrier"}, "text", [("Kestrel", 2), ("Summit", 1), (None, 2)]),  # NULL and "  " are one blank segment
        ("carrier", "text", [("Kestrel", 2), ("Summit", 1), (None, 2)]),
        ({"col": "units"}, "int", [(-3, 1), (0, 1), (5, 1), (12, 1), (None, 1)]),
        ({"col": "late"}, "bool", [(False, 2), (True, 2), (None, 1)]),
        (
            {"col": "ts", "grain": "day"},
            "date",
            [(date(2025, 12, 31), 1), (date(2026, 3, 9), 1), (date(2026, 3, 15), 1), (date(2026, 4, 1), 1), (None, 1)],
        ),
        (
            {"col": "ship_date", "grain": "week"},  # the Monday that starts the week
            "date",
            [(date(2025, 12, 29), 1), (date(2026, 3, 9), 2), (date(2026, 3, 30), 1), (None, 1)],
        ),
        (
            {"col": "ship_date", "grain": "month"},
            "date",
            [(date(2025, 12, 1), 1), (date(2026, 3, 1), 2), (date(2026, 4, 1), 1), (None, 1)],
        ),
        (
            {"col": "ts", "grain": "quarter"},
            "date",
            [(date(2025, 10, 1), 1), (date(2026, 1, 1), 2), (date(2026, 4, 1), 1), (None, 1)],
        ),
        ({"col": "ship_date", "grain": "year"}, "date", [(date(2025, 1, 1), 1), (date(2026, 1, 1), 3), (None, 1)]),
        ({"col": "ts", "grain": "dow"}, "text", [("1 Mon", 1), ("3 Wed", 2), ("7 Sun", 1), (None, 1)]),
        ({"col": "ts", "grain": "hour"}, "int", [(0, 1), (8, 1), (10, 1), (23, 1), (None, 1)]),
        (
            {"col": "cost", "bins": [10, 2.5, 50]},  # edges are sorted; ranges come in order, not alphabetically
            "text",
            [("< 2.5", 1), ("2.5 to 10", 1), ("10 to 50", 1), (">= 50", 1), (None, 1)],
        ),
        ({"col": "units", "bins": [0]}, "text", [("< 0", 1), (">= 0", 3), (None, 1)]),
    ],
)
def test_dimension_values_and_their_order(cur, columns, dim, fam, expected):
    value, declared = dims.dim_sql(dim, columns)
    assert declared == fam == family(cur.execute(f"DESCRIBE SELECT {value} FROM t").fetchone()[1])
    assert segments(cur, columns, dim) == expected


def test_a_range_edge_belongs_to_the_range_above_it(cur, columns):
    value, _ = dims.dim_sql({"col": "units", "bins": [0, 5, 12]}, columns)
    rows = cur.execute(f"SELECT units, {value} FROM t WHERE units IS NOT NULL ORDER BY units").fetchall()
    assert rows == [(-3, "< 0"), (0, "0 to 5"), (5, "5 to 12"), (12, ">= 12")]
    assert dims.bin_labels([12, 0, 5, 5]) == ["< 0", "0 to 5", "5 to 12", ">= 12"]
    assert dims.bin_labels([0.5]) == ["< 0.5", ">= 0.5"]


@pytest.mark.parametrize(
    "dim, name, title",
    [
        ({"col": "carrier"}, "carrier", "carrier"),
        ("carrier", "carrier", "carrier"),
        ({"col": "ship_date", "grain": "week"}, "ship_date_week", "week of ship_date"),
        ({"col": "ship_date", "grain": "dow"}, "ship_date_dow", "weekday of ship_date"),
        ({"col": "ship_date", "grain": None}, "ship_date", "ship_date"),
        ({"col": "weight", "bins": [1, 2]}, "weight_range", "weight range"),
    ],
)
def test_names_and_titles(dim, name, title):
    assert dims.dim_name(dim) == name and dims.dim_title(dim) == title


@pytest.mark.parametrize(
    "dim, value, label",
    [
        ({"col": "carrier"}, None, "(blank)"),
        ({"col": "carrier"}, "  ", "(blank)"),
        ({"col": "carrier"}, "Kestrel", "Kestrel"),
        ({"col": "late"}, True, "Yes"),
        ({"col": "units"}, 5.0, "5"),
        ({"col": "units"}, 12, "12"),
        ({"col": "d"}, date(2026, 3, 9), "2026-03-09"),
        ({"col": "d"}, datetime(2026, 3, 9, 10, 30), "2026-03-09 10:30:00"),
        ({"col": "d", "grain": "day"}, date(2026, 3, 9), "Mar 9, 2026"),
        ({"col": "d", "grain": "week"}, "2026-03-09", "Mar 9, 2026"),  # values as JSON work too
        ({"col": "d", "grain": "month"}, date(2026, 3, 1), "Mar 2026"),
        ({"col": "d", "grain": "quarter"}, "2026-04-01", "Q2 2026"),
        ({"col": "d", "grain": "year"}, date(2026, 1, 1), "2026"),
        ({"col": "d", "grain": "dow"}, "1 Mon", "1 Mon"),
        ({"col": "d", "grain": "hour"}, 7, "07:00"),
        ({"col": "w", "bins": [5]}, ">= 5", ">= 5"),
        ({"col": "d", "grain": "month"}, None, "(blank)"),
    ],
)
def test_segment_labels(dim, value, label):
    assert dims.dim_label(dim, value) == label


@pytest.mark.parametrize(
    "dim, words",
    [
        ({"col": "nope"}, 'The column "nope" no longer exists in shipments.'),
        ({"col": "carrier", "grain": "week"}, '"carrier" is not a date'),
        ({"col": "units", "grain": "fortnight"}, "not a way to group dates"),
        ({"col": "carrier", "bins": [1]}, '"carrier" is not a number'),
        ({"col": "units", "bins": []}, "at least one number"),
        ({"col": "units", "bins": ["a"]}, "at least one number"),
        ({"col": "ship_date", "grain": "week", "bins": [1]}, "not both"),
        ({}, "Pick a column"),
        (None, "Pick a column"),
    ],
)
def test_dimensions_that_cannot_work_say_why(columns, dim, words):
    with pytest.raises(UserError) as caught:
        dims.dim_sql(dim, columns, "shipments")
    assert words in caught.value.message
