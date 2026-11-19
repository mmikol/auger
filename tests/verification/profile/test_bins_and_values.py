"""app.profile.bins, column_values and widths: clean ranges, value lists and width hints.

Each test builds its own in-memory DuckDB configured like a case database (SPEC 1.4).
"""

from __future__ import annotations

import math
import random
from collections import Counter
from datetime import date, datetime
from decimal import Decimal

import duckdb
import pytest

from app import dims, profile
from app.errors import UserError


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(
        ":memory:",
        config={
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "ieee_floating_point_ops": False,
            "threads": 2,
        },
    )
    con.execute("SET TimeZone = 'UTC'")
    return con


def quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def literal(value) -> str:
    """A Python value as a SQL literal: thousands of rows go in far faster this way than as parameters."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        return repr(value) if math.isfinite(value) else f"CAST('{value!r}' AS DOUBLE)"
    if isinstance(value, (int, Decimal)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def make(con: duckdb.DuckDBPyConnection, table: str, types: dict[str, str], rows: list[tuple]) -> list[dict]:
    """A table with the given {column: type} plus the hidden __rid / __ord; returns the visible columns."""
    spec = ", ".join(f"{quoted(name)} {kind}" for name, kind in types.items())
    con.execute(f"CREATE OR REPLACE TABLE {quoted(table)} ({spec}, __rid VARCHAR, __ord BIGINT)")
    for start in range(0, len(rows), 1000):
        values = ", ".join(
            f"({', '.join(map(literal, row))}, '{number}', {number})"
            for number, row in enumerate(rows[start : start + 1000], start=start + 1)
        )
        con.execute(f"INSERT INTO {quoted(table)} VALUES {values}")
    described = con.execute(f"DESCRIBE {quoted(table)}").fetchall()
    return [{"name": row[0], "type": row[1]} for row in described if not row[0].startswith("__")]


def edges_of(values: list, kind: str = "BIGINT", n: int = 5) -> list:
    con = connect()
    make(con, "t", {"v": kind}, [(value,) for value in values])
    return profile.bins(con.cursor(), "t", "v", n)


def range_counts(values: list, edges: list) -> list[int]:
    """Rows in "< e0", "e0 to e1", ..., ">= ek"."""
    filled = [value for value in values if value is not None]
    bounds = [-math.inf, *edges, math.inf]
    return [sum(1 for value in filled if low <= value < high) for low, high in zip(bounds, bounds[1:])]


def leading_digits(number) -> tuple[int, ...]:
    return Decimal(repr(number)).normalize().as_tuple().digits


CLEAN = ((1,), (2,), (2, 5), (5,))


# ---------------------------------------------------------------- bins


def test_evenly_spread_numbers_get_the_obvious_edges():
    values = list(range(1, 1001))
    assert edges_of(values) == [200, 400, 600, 800]
    assert edges_of(values, n=2) == [500]
    assert edges_of(values, n=4) == [250, 500, 700]  # 700 is rounder than 750 and still within reach of the cut
    assert edges_of(values, n=10) == [100, 200, 300, 400, 500, 600, 700, 800, 900]
    assert edges_of([value / 1000 for value in values], "DOUBLE") == [0.2, 0.4, 0.6, 0.8]
    assert edges_of([-value for value in values]) == [-800, -600, -400, -200]


@pytest.mark.parametrize("seed", range(12))
def test_edges_are_clean_rising_and_cut_into_similar_shares(seed):
    rng = random.Random(seed)
    kind = ("BIGINT", "DOUBLE")[seed % 2]
    scale = 10 ** (rng.randint(4, 9) if kind == "BIGINT" else rng.randint(-6, 6))
    values = [rng.lognormvariate(0, 1.2) * scale for _ in range(4000)]
    if kind == "BIGINT":
        values = [int(value) for value in values]
    n = rng.choice([3, 4, 5, 8])
    edges = edges_of(values, kind, n)
    assert len(edges) == n - 1
    assert edges == sorted(set(edges))
    assert all(min(values) < edge <= max(values) for edge in edges)
    assert all(isinstance(edge, int if kind == "BIGINT" else float) for edge in edges)
    assert all(len(leading_digits(edge)) <= 2 for edge in edges), edges  # 1-2 digits, then zeros
    assert any(leading_digits(edge) in CLEAN for edge in edges), edges
    shares = [count / len(values) for count in range_counts(values, edges)]
    assert all(0.5 / n - 0.002 <= share <= 1.5 / n + 0.002 for share in shares), shares


def test_edges_are_stable():
    rng = random.Random(3)
    values = [round(rng.lognormvariate(2, 1), 2) for _ in range(3000)]
    edges = edges_of(values, "DOUBLE")
    assert edges == [3.0, 5.0, 10.0, 15.0]
    assert edges_of(values, "DOUBLE") == edges
    shuffled = values[:]
    rng.shuffle(shuffled)
    assert edges_of(shuffled, "DOUBLE") == edges  # row order does not matter
    assert edges_of(values * 3, "DOUBLE") == edges  # nor does the size of the table
    assert edges_of(values + [None] * 100, "DOUBLE") == edges  # nor do blanks
    more = values + [round(rng.lognormvariate(2, 1), 2) for _ in range(150)]
    assert edges_of(more, "DOUBLE") == edges  # a few more rows of the same kind keep the edges where they are


def test_zero_gets_its_own_range_from_one_row_in_twenty():
    positive = list(range(1, 951))
    assert edges_of([0] * 50 + positive)[0] == 1  # exactly 5% zeros: "< 1" holds the zeros and nothing else
    assert range_counts([0] * 50 + positive, edges_of([0] * 50 + positive))[0] == 50
    assert edges_of([0] * 49 + positive + [951])[0] > 1  # under 5%: zero is a value like any other

    decimals = [0.0] * 300 + [0.48 + number / 10 for number in range(700)]
    edges = edges_of(decimals, "DOUBLE")
    assert 0 < edges[0] <= 0.48 and leading_digits(edges[0]) in CLEAN
    assert range_counts(decimals, edges)[0] == 300

    mixed = [0] * 300 + list(range(-200, 0)) + list(range(1, 501))
    edges = edges_of(mixed)
    assert 0 in edges and 1 in edges
    counts = dict(zip(["below"] + edges, range_counts(mixed, edges)))
    assert counts[0] == 300  # "0 to 1"
    assert sum(count for edge, count in counts.items() if edge == "below" or edge < 0) == 200

    assert edges_of([0] * 50 + [5] * 50) == [5]
    assert edges_of([0] * 50 + [-5] * 30 + [-7] * 20) == [-5, 0]


def test_heavily_repeated_values_still_get_ranges():
    assert edges_of([1] * 50 + [2] * 50) == [2]
    assert edges_of([0.1] * 50 + [0.2] * 50, "DOUBLE") == [0.2]
    ratings = [1] * 10 + [2] * 20 + [3] * 40 + [4] * 20 + [5] * 10
    assert edges_of(ratings) == [2, 3, 4]
    assert edges_of([1] * 900 + list(range(2, 102))) == [2]
    assert edges_of([1] * 45 + [2] * 45 + list(range(3, 13))) == [2, 5]
    assert edges_of([7] * 500 + [8] * 300 + [9] * 200) == [8, 9]


@pytest.mark.parametrize("seed", range(20))
def test_no_range_is_ever_empty(seed):
    rng = random.Random(100 + seed)
    pool = [rng.choice([0, 0, 1, 2, 5, 10, 12, 40, -3, 1000, 250000]) for _ in range(rng.randint(2, 6))]
    values = [rng.choice(pool) if rng.random() < 0.8 else rng.randint(-50, 5000) for _ in range(rng.randint(2, 800))]
    if seed % 2:
        values = [value / 4 for value in values]
    n = rng.choice([2, 3, 5, 7, 10])
    edges = edges_of(values, "DOUBLE" if seed % 2 else "BIGINT", n)
    assert edges == sorted(set(edges))
    if len(set(values)) > 1:
        assert edges, values
        assert all(count > 0 for count in range_counts(values, edges)), (edges, range_counts(values, edges))
        assert len(edges) <= n + 1  # n - 1 cuts, plus up to two edges that fence zero off


def test_columns_that_cannot_be_cut_give_no_edges():
    assert edges_of([]) == []
    assert edges_of([None, None]) == []
    assert edges_of([7]) == []
    assert edges_of([7] * 50 + [None]) == []
    assert edges_of([0] * 50) == []
    assert edges_of(["a", "b", "c"], "VARCHAR") == []
    assert edges_of([date(2026, 1, 1), date(2026, 2, 1)], "DATE") == []
    assert edges_of([True, False], "BOOLEAN") == []
    assert edges_of([float("nan"), float("inf"), 2.5], "DOUBLE") == []


def test_the_number_of_ranges_is_kept_between_2_and_50():
    values = list(range(1, 5001))
    assert edges_of(values, n=1) == edges_of(values, n=2) == [2500]
    assert edges_of(values, n=0) == [2500]
    assert len(edges_of(values, n=50)) == 49
    assert edges_of(values, n=5000) == edges_of(values, n=50)


def test_huge_and_tiny_numbers():
    big = 2**62
    edges = edges_of([-big, -5, 5, big, 3 * big // 2])
    assert edges and all(isinstance(edge, int) for edge in edges)
    assert all(count > 0 for count in range_counts([-big, -5, 5, big, 3 * big // 2], edges))
    huge = [10**30 + number * 10**27 for number in range(200)]
    edges = edges_of(huge, "HUGEINT")
    assert len(edges) == 4 and all(count > 0 for count in range_counts(huge, edges))
    tiny = [number * 1e-9 for number in range(1, 301)]
    edges = edges_of(tiny, "DOUBLE")
    assert edges == [5e-08, 1.2e-07, 1.8e-07, 2.5e-07]
    assert all(45 <= count <= 75 for count in range_counts(tiny, edges))  # 60 each, give or take a quarter


def test_exact_decimal_columns_get_edges():
    values = [Decimal(number) / 100 for number in range(1, 1001)]
    assert edges_of(values, "DECIMAL(12,2)") == [2.0, 4.0, 6.0, 8.0]


def test_names_with_quotes_and_an_unknown_column():
    con = connect()
    make(con, 'odd "table"', {'weight (kg) "net"': "DOUBLE"}, [(number / 2,) for number in range(1, 401)])
    assert profile.bins(con.cursor(), 'odd "table"', 'weight (kg) "net"') == [50.0, 80.0, 120.0, 160.0]
    with pytest.raises(UserError) as caught:
        profile.bins(con.cursor(), 'odd "table"', "weight")
    assert caught.value.message == 'The column "weight" no longer exists.'
    with pytest.raises(UserError):
        profile.column_values(con.cursor(), 'odd "table"', "weight")


def test_edges_work_as_the_ranges_of_a_dimension():
    con = connect()
    rng = random.Random(5)
    values = [0] * 200 + [round(rng.lognormvariate(3, 1), 1) for _ in range(1800)] + [None] * 40
    columns = make(con, "t", {"weight": "DOUBLE"}, [(value,) for value in values])
    edges = profile.bins(con.cursor(), "t", "weight")
    described = [{**column, "family": "decimal"} for column in columns]
    expression, _ = dims.dim_sql({"col": "weight", "bins": edges}, described)
    found = dict(con.execute(f"SELECT {expression}, count(*) FROM t GROUP BY 1").fetchall())
    labels = dims.bin_labels(edges)
    assert found.pop(None) == 40
    assert set(found) == set(labels)  # every range holds rows
    assert [found[label] for label in labels] == range_counts(values, edges)
    assert labels[0] == "< 1" and found["< 1"] == 200  # the zeros, on their own


# ---------------------------------------------------------------- column_values


CARRIERS = ["Summit Parcel"] * 6 + ["BlueLine Express"] * 4 + ["Kestrel Logistics", "kestrel logistics ", "KESTREL"]
CARRIERS += [None, "", "   ", "\t"]


def test_value_list_counts_every_value_and_the_blanks():
    con = connect()
    make(con, "t", {"carrier": "VARCHAR"}, [(carrier,) for carrier in CARRIERS])
    found = profile.column_values(con.cursor(), "t", "carrier")
    assert found == {
        "values": [
            {"value": "Summit Parcel", "n": 6},
            {"value": "BlueLine Express", "n": 4},
            {"value": "KESTREL", "n": 1},
            {"value": "Kestrel Logistics", "n": 1},
            {"value": "kestrel logistics ", "n": 1},
        ],
        "distinct": 5,
        "blank": 4,
    }


def test_value_list_search_ignores_case_and_keeps_the_blank_count():
    con = connect()
    make(con, "t", {"carrier": "VARCHAR"}, [(carrier,) for carrier in CARRIERS])
    found = profile.column_values(con.cursor(), "t", "carrier", search="KESTREL")
    assert [item["value"] for item in found["values"]] == ["KESTREL", "Kestrel Logistics", "kestrel logistics "]
    assert (found["distinct"], found["blank"]) == (3, 4)
    nothing = profile.column_values(con.cursor(), "t", "carrier", search="no such carrier")
    assert nothing == {"values": [], "distinct": 0, "blank": 4}
    everything = profile.column_values(con.cursor(), "t", "carrier")
    assert profile.column_values(con.cursor(), "t", "carrier", search="") == everything


def test_value_list_search_takes_text_literally():
    con = connect()
    cells = ["100%", "100 percent", "under_score", "underscore", "O'Brien", 'say "hi"', "a\\b", "50% off"]
    make(con, "t", {"v": "VARCHAR"}, [(cell,) for cell in cells])

    def search(text: str) -> list[str]:
        return [item["value"] for item in profile.column_values(con.cursor(), "t", "v", search=text)["values"]]

    assert search("%") == ["100%", "50% off"]
    assert search("_") == ["under_score"]
    assert search("'") == ["O'Brien"]
    assert search('"HI"') == ['say "hi"']
    assert search("\\") == ["a\\b"]
    assert search("'; DROP TABLE t; --") == []
    assert con.execute("SELECT count(*) FROM t").fetchone()[0] == len(cells)


def test_value_list_limit():
    con = connect()
    cells = [f"value {number % 700:03d}" for number in range(1000)]
    make(con, "t", {"v": "VARCHAR"}, [(cell,) for cell in cells])
    found = profile.column_values(con.cursor(), "t", "v")
    assert (len(found["values"]), found["distinct"]) == (200, 700)
    assert found["values"][0] == {"value": "value 000", "n": 2}
    assert [item["n"] for item in found["values"]] == [2] * 200
    assert [item["value"] for item in found["values"]] == [f"value {number:03d}" for number in range(200)]
    assert len(profile.column_values(con.cursor(), "t", "v", limit=3)["values"]) == 3
    assert len(profile.column_values(con.cursor(), "t", "v", limit=100000)["values"]) == 700
    none = profile.column_values(con.cursor(), "t", "v", limit=0)
    assert none == {"values": [], "distinct": 700, "blank": 0}
    searched = profile.column_values(con.cursor(), "t", "v", search="value 69", limit=4)
    assert (len(searched["values"]), searched["distinct"]) == (4, 10)


def test_value_list_where_sql():
    con = connect()
    rows = [("Reno", "Delivered"), ("Reno", None), ("Reno", "In Transit"), ("Dallas", "Delivered"), ("Dallas", " ")]
    make(con, "t", {"dc": "VARCHAR", "status": "VARCHAR"}, rows)
    found = profile.column_values(con.cursor(), "t", "status", where_sql="\"dc\" = 'Reno'")
    assert found == {
        "values": [{"value": "Delivered", "n": 1}, {"value": "In Transit", "n": 1}],
        "distinct": 2,
        "blank": 1,
    }
    nothing = profile.column_values(con.cursor(), "t", "status", where_sql="\"dc\" = 'Memphis'")
    assert nothing == {"values": [], "distinct": 0, "blank": 0}


@pytest.mark.parametrize("name", ["v", "n", "c0", "c1", "src.c0", "counted.v", "i", "d", "top", "b"])
def test_a_condition_never_sees_the_names_a_query_gives_its_own_columns(name):
    """A condition can only name the table's columns: "v > 2" on a table without a column v is the
    database's error, not a filter on the very value that is being counted."""
    con = connect()
    columns = make(con, "t", {"dc": "VARCHAR", "units": "BIGINT"}, [("Reno", number) for number in range(9)])
    for read in (
        lambda where: profile.column_values(con.cursor(), "t", "units", where_sql=where),
        lambda where: profile.profile_table(con.cursor(), "t", columns, where),
    ):
        with pytest.raises(duckdb.BinderException, match="not found"):
            read(f"{name} > 2")
    make(con, "own", {"v": "BIGINT", "c0": "BIGINT"}, [(number, -number) for number in range(9)])  # real columns of those names
    assert profile.column_values(con.cursor(), "own", "c0", where_sql="v > 2 AND c0 < -5")["distinct"] == 3
    own = [{"name": "v", "type": "BIGINT"}, {"name": "c0", "type": "BIGINT"}]
    assert profile.profile_table(con.cursor(), "own", own, "v > 2 AND c0 < -5")["rows"] == 3


def test_value_list_values_keep_their_type():
    con = connect()
    types = {
        "units": "BIGINT",
        "weight": "DOUBLE",
        "late": "BOOLEAN",
        "day": "DATE",
        "at": "TIMESTAMP",
        "big": "HUGEINT",
        "amount": "DECIMAL(12,2)",
    }
    rows = [
        (12, 2.5, True, date(2026, 3, 9), datetime(2026, 3, 9, 14, 30, 5), 2**70, Decimal("19.90")),
        (12, 2.5, True, date(2026, 3, 9), datetime(2026, 3, 9, 14, 30, 5), 2**70, Decimal("19.90")),
        (-3, 1e-7, False, date(1999, 12, 31), datetime(1999, 12, 31, 23, 59, 59), 5, Decimal("-0.05")),
        (None, float("nan"), None, None, None, None, None),
    ]
    make(con, "t", types, rows)
    expected = {
        "units": [12, -3],
        "weight": [2.5, 1e-7],
        "late": [True, False],
        "day": ["2026-03-09", "1999-12-31"],
        "at": ["2026-03-09 14:30:05", "1999-12-31 23:59:59"],
        "big": [str(2**70), 5],
        "amount": [19.9, -0.05],
    }
    for name, values in expected.items():
        found = profile.column_values(con.cursor(), "t", name)
        listed = [{"value": values[0], "n": 2}, {"value": values[1], "n": 1}]
        assert found == {"values": listed, "distinct": 2, "blank": 1}
        assert all(type(item["value"]) is type(value) for item, value in zip(found["values"], values)), name


def test_value_list_search_on_numbers_and_dates():
    con = connect()
    rows = [(number, date(2026, 1 + number % 4, 1 + number % 28)) for number in range(1, 400)]
    make(con, "t", {"units": "BIGINT", "day": "DATE"}, rows)
    found = profile.column_values(con.cursor(), "t", "units", search="39")
    assert sorted(item["value"] for item in found["values"]) == [39, 139, 239, 339, *range(390, 400)]
    march = profile.column_values(con.cursor(), "t", "day", search="2026-03")
    assert march["distinct"] == len({day for _, day in rows if day.month == 3})
    assert all(item["value"].startswith("2026-03-") for item in march["values"])


def test_value_list_matches_a_recount_on_awkward_text():
    con = connect()
    rng = random.Random(9)
    pool = ["naïve café", "日本語", "🚚 truck", "line one\nline two", "tab\there", " padded ", "x" * 3000]
    pool += ["NULL", "null", ""]
    cells = [rng.choice(pool) for _ in range(500)]
    make(con, 'the "values"', {"it's a column": "VARCHAR"}, [(cell,) for cell in cells])
    found = profile.column_values(con.cursor(), 'the "values"', "it's a column")
    counts = Counter(cell for cell in cells if cell.strip())
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    assert found["values"] == [{"value": value, "n": n} for value, n in ranked]
    assert (found["distinct"], found["blank"]) == (len(counts), cells.count(""))


# ---------------------------------------------------------------- widths


def test_widths_follow_the_usual_value_not_the_longest():
    con = connect()
    types = {
        "note": "VARCHAR",
        "c": "VARCHAR",
        "a very long column name indeed": "VARCHAR",
        "essay": "VARCHAR",
        "units": "BIGINT",
        "balance": "DOUBLE",
        "day": "DATE",
        "delivered_at": "TIMESTAMP",
        "ok": "BOOLEAN",
        "empty": "VARCHAR",
    }
    rows = [
        (
            "x" * (40 if number >= 95 else 12),
            "ab",
            "ab",
            "long words " * 20,
            1234567 if number else -5,
            -1234.5 - number,
            date(2026, 3, 9),
            datetime(2026, 3, 9, 14, 30),
            number % 2 == 0,
            None,
        )
        for number in range(100)
    ]
    columns = make(con, "t", types, rows)
    result = profile.profile_table(con.cursor(), "t", columns)
    widths = profile.widths(result)
    assert widths == {
        "note": 12,  # 95 of 100 values are 12 characters long
        "c": 4,  # never narrower than 4
        "a very long column name indeed": 30,  # the name has to fit
        "essay": 60,  # never wider than 60
        "units": len("-1,234,567"),
        "balance": len("-1,333.50"),
        "day": 10,
        "delivered_at": 19,
        "ok": 5,
        "empty": 5,
    }
    assert list(widths) == list(types)
    filtered = profile.profile_table(con.cursor(), "t", columns, '"units" < 0')
    assert profile.widths(filtered)["units"] == 5 and profile.widths(filtered)["note"] == 12
