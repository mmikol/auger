"""app.profile.profile_table (SPEC 5): every number it reports, recounted in plain Python.

Each test builds its own in-memory DuckDB configured like a case database (SPEC 1.4); nothing
here uses the shared fixtures.
"""

from __future__ import annotations

import json
import math
import random
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal

import duckdb
import pytest

from app import filters, profile

WHITE_SPACE = " \t\n\r "
MAX_SAFE_INT = 2**53 - 1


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
    con.execute(f"CREATE TABLE {quoted(table)} ({spec}, __rid VARCHAR, __ord BIGINT)")
    for start in range(0, len(rows), 1000):
        values = ", ".join(
            f"({', '.join(map(literal, row))}, '{number}', {number})"
            for number, row in enumerate(rows[start : start + 1000], start=start + 1)
        )
        con.execute(f"INSERT INTO {quoted(table)} VALUES {values}")
    described = con.execute(f"DESCRIBE {quoted(table)}").fetchall()
    return [{"name": row[0], "type": row[1]} for row in described if not row[0].startswith("__")]


def by_name(result: dict) -> dict[str, dict]:
    return {column["name"]: column for column in result["columns"]}


def is_blank(value) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip(WHITE_SPACE) == ""
    return isinstance(value, float) and not math.isfinite(value)


def as_json(value):
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) > MAX_SAFE_INT:
        return str(value)
    return value


def expected_top(values: list, keep: int = 8) -> list[dict]:
    counts = Counter(value for value in values if not is_blank(value))
    ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return [{"value": as_json(value), "n": n} for value, n in ranked[:keep]]


def quantile(values: list, share: float) -> float:
    """Linear interpolation between the two nearest ranks."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * share
    below, above = math.floor(position), math.ceil(position)
    return float(ordered[below]) + float(ordered[above] - ordered[below]) * (position - below)


def check_bars(column: dict, values: list, most: int) -> None:
    """The bars are joined end to end, hold every non-blank value once, and each count is right."""
    filled = [as_json(value) for value in values if not is_blank(value)]
    bars = column["hist"]
    assert 1 <= len(bars) <= most
    assert all(a["hi"] == b["lo"] for a, b in zip(bars, bars[1:]))
    assert all(bar["lo"] < bar["hi"] for bar in bars)
    for bar in bars:
        assert bar["n"] == sum(1 for value in filled if bar["lo"] <= value < bar["hi"]), bar
    assert sum(bar["n"] for bar in bars) == len(filled)


def lead_digits(number) -> tuple[int, ...]:
    """The digits of a number without its zeros and decimal point: 2500 -> (2, 5), 0.02 -> (2,)."""
    return Decimal(repr(number)).normalize().as_tuple().digits


def check_clean(bars: list[dict]) -> None:
    """Regular bars are 1, 2, 2.5 or 5 times a power of ten wide and start on multiples of that width."""
    inner = bars[1:-1] if len(bars) > 2 else bars
    widths = {Decimal(repr(bar["hi"])) - Decimal(repr(bar["lo"])) for bar in inner}
    assert len(widths) == 1, widths
    width = widths.pop()
    assert width.normalize().as_tuple().digits in ((1,), (2,), (2, 5), (5,)), width
    for bar in inner:
        assert Decimal(repr(bar["lo"])) % width == 0, bar
    for edge in (bars[0]["lo"], bars[-1]["hi"]):  # a wider end bar still ends on a round number
        assert len(lead_digits(edge)) <= 2 or Decimal(repr(edge)) % width == 0, edge


# ---------------------------------------------------------------- a messy table, recounted


CARRIERS = ["Summit Parcel", "BlueLine Express", "Kestrel Logistics", "kestrel logistics ", "Ironwood", None, "", "  "]


def messy_rows(count: int = 3000) -> tuple[dict[str, str], list[tuple]]:
    rng = random.Random(20261116)
    types = {
        "carrier": "VARCHAR",
        "units": "BIGINT",
        "weight": "DOUBLE",
        "is_late": "BOOLEAN",
        "ship_date": "DATE",
        "delivered_at": "TIMESTAMP",
        "note": "VARCHAR",
        "cost": "DECIMAL(12,2)",
    }
    rows = []
    for number in range(count):
        day = date(2026, 1, 5) + timedelta(days=rng.randrange(75))
        rows.append(
            (
                rng.choices(CARRIERS, weights=[30, 25, 20, 3, 12, 4, 3, 3])[0],
                rng.choice([None, 0, 0, -3, *range(1, 40)]),
                None if rng.random() < 0.05 else round(math.exp(rng.gauss(1.5, 1.1)), 2),
                rng.choice([True, False, False, None]),
                None if rng.random() < 0.1 else day,
                datetime(2026, 1, 5) + timedelta(seconds=rng.randrange(75 * 86400)),
                f"note {number}" if number % 3 else "see above",
                None if rng.random() < 0.02 else Decimal(rng.randrange(-500, 90000)) / 100,
            )
        )
    return types, rows


@pytest.fixture(scope="module")
def messy():
    con = connect()
    types, rows = messy_rows()
    columns = make(con, "messy", types, rows)
    result = profile.profile_table(con.cursor(), "messy", columns)
    values = {name: [row[index] for row in rows] for index, name in enumerate(types)}
    return con, columns, result, values


def test_shape_follows_the_spec(messy):
    _, columns, result, values = messy
    assert result["rows"] == 3000
    assert [column["name"] for column in result["columns"]] == [column["name"] for column in columns]
    shared = {"name", "type", "family", "role", "blank", "distinct", "unique", "top", "hist", "width"}
    numbers = {"min", "max", "mean", "median", "p25", "p75", "zeros", "negatives"}
    extra = {
        "text": {"min_len", "max_len"},
        "int": numbers,
        "decimal": numbers,
        "bool": set(),
        "date": {"min", "max", "span_days"},
        "datetime": {"min", "max", "span_days"},
    }
    families = {column["name"]: column["family"] for column in result["columns"]}
    assert families == {
        "carrier": "text",
        "units": "int",
        "weight": "decimal",
        "is_late": "bool",
        "ship_date": "date",
        "delivered_at": "datetime",
        "note": "text",
        "cost": "decimal",
    }
    for column in result["columns"]:
        assert set(column) == shared | extra[column["family"]], column["name"]
        assert column["role"] in ("time", "id", "measure", "dimension", "text")
    assert json.loads(json.dumps(result)) == result  # plain JSON all the way down


@pytest.mark.parametrize("name", ["carrier", "units", "weight", "is_late", "ship_date", "delivered_at", "note", "cost"])
def test_counts_and_top_values_match_a_recount(messy, name):
    _, _, result, values = messy
    column, column_values = by_name(result)[name], values[name]
    filled = [value for value in column_values if not is_blank(value)]
    assert column["blank"] == len(column_values) - len(filled)
    assert column["distinct"] == len(set(filled))
    assert column["unique"] == (len(set(filled)) == len(filled))
    assert column["top"] == expected_top(column_values)


@pytest.mark.parametrize("name", ["units", "weight", "cost"])
def test_number_summaries_match_a_recount(messy, name):
    _, _, result, values = messy
    column = by_name(result)[name]
    filled = [value for value in values[name] if value is not None]
    assert column["min"] == as_json(min(filled))
    assert column["max"] == as_json(max(filled))
    assert column["mean"] == pytest.approx(float(sum(filled)) / len(filled), rel=1e-12)
    assert column["median"] == pytest.approx(quantile(filled, 0.5), rel=1e-12)
    assert column["p25"] == pytest.approx(quantile(filled, 0.25), rel=1e-12)
    assert column["p75"] == pytest.approx(quantile(filled, 0.75), rel=1e-12)
    assert column["zeros"] == sum(1 for value in filled if value == 0)
    assert column["negatives"] == sum(1 for value in filled if value < 0)
    check_bars(column, values[name], most=12)
    check_clean(column["hist"])


def test_date_summaries_match_a_recount(messy):
    _, _, result, values = messy
    days = [value for value in values["ship_date"] if value is not None]
    column = by_name(result)["ship_date"]
    assert (column["min"], column["max"]) == (min(days).isoformat(), max(days).isoformat())
    assert column["span_days"] == (max(days) - min(days)).days
    check_bars(column, values["ship_date"], most=24)

    stamps = values["delivered_at"]
    column = by_name(result)["delivered_at"]
    assert column["min"] == min(stamps).isoformat(sep=" ")
    assert column["max"] == max(stamps).isoformat(sep=" ")
    assert column["span_days"] == (max(stamps).date() - min(stamps).date()).days
    check_bars(column, stamps, most=24)


def test_text_lengths_and_no_bars_for_text_and_yes_no(messy):
    _, _, result, values = messy
    for name in ("carrier", "note"):
        lengths = [len(value) for value in values[name] if not is_blank(value)]
        column = by_name(result)[name]
        assert (column["min_len"], column["max_len"]) == (min(lengths), max(lengths))
        assert column["hist"] == []
    assert by_name(result)["is_late"]["hist"] == []
    assert by_name(result)["is_late"]["top"] == expected_top(values["is_late"])


def test_a_filter_gives_the_profile_of_the_rows_that_pass(messy):
    con, columns, _, _ = messy
    where = "\"carrier\" = 'Summit Parcel' AND \"units\" > 5"
    con.execute(f"CREATE TABLE messy_part AS SELECT * FROM messy WHERE {where}")
    filtered = profile.profile_table(con.cursor(), "messy", columns, where)
    assert 0 < filtered["rows"] < 3000
    assert filtered == profile.profile_table(con.cursor(), "messy_part", columns)
    assert by_name(filtered)["carrier"]["top"] == [{"value": "Summit Parcel", "n": filtered["rows"]}]


def test_a_filter_that_passes_nothing_gives_an_empty_profile(messy):
    con, columns, _, _ = messy
    nothing = profile.profile_table(con.cursor(), "messy", columns, "\"units\" > 1000000")
    assert nothing["rows"] == 0
    for column in nothing["columns"]:
        assert (column["blank"], column["distinct"], column["unique"]) == (0, 0, False)
        assert (column["top"], column["hist"]) == ([], [])


def test_bars_and_top_values_work_as_filter_values(messy):
    """SPEC 2.1: a bar is `>= lo` and `< hi`, a value is `=`; both select exactly the rows counted."""
    con, columns, result, _ = messy
    described = [{**column, "family": by_name(result)[column["name"]]["family"]} for column in columns]

    def rows_passing(model) -> int:
        return con.execute(f"SELECT count(*) FROM messy WHERE {filters.compile_filter(model, described)}").fetchone()[0]

    for column in result["columns"]:
        name = column["name"]
        for item in column["top"]:
            assert rows_passing({"col": name, "op": "=", "value": item["value"]}) == item["n"], (name, item)
        for bar in column["hist"]:
            low, high = {"col": name, "op": ">=", "value": bar["lo"]}, {"col": name, "op": "<", "value": bar["hi"]}
            assert rows_passing({"all": [low, high]}) == bar["n"], (name, bar)
        assert rows_passing({"col": name, "op": "is_blank"}) == column["blank"], name
        listed = profile.column_values(con.cursor(), "messy", name, limit=25)
        for item in listed["values"]:
            assert rows_passing({"col": name, "op": "in", "value": [item["value"]]}) == item["n"], (name, item)


# ---------------------------------------------------------------- blanks


def test_blank_is_null_empty_or_white_space_only():
    con = connect()
    cells = [None, "", " ", "\t", " \n ", " ", " x ", "x", "x", "0", "-"]
    columns = make(con, "t", {"v": "VARCHAR"}, [(cell,) for cell in cells])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    assert column["blank"] == 6
    assert column["distinct"] == 4
    assert column["top"] == [
        {"value": "x", "n": 2},
        {"value": " x ", "n": 1},
        {"value": "-", "n": 1},
        {"value": "0", "n": 1},
    ]
    assert (column["min_len"], column["max_len"]) == (1, 3)


def test_numbers_that_are_not_finite_count_as_blank():
    con = connect()
    columns = make(con, "t", {"v": "DOUBLE", "f": "FLOAT"}, [(1.5, 1.5), (float("nan"), None), (float("inf"), 2.5)])
    con.execute("UPDATE t SET f = CAST('-inf' AS FLOAT) WHERE f IS NULL")
    result = by_name(profile.profile_table(con.cursor(), "t", columns))
    assert (result["v"]["blank"], result["v"]["distinct"], result["v"]["max"], result["v"]["mean"]) == (2, 1, 1.5, 1.5)
    assert (result["f"]["blank"], result["f"]["min"], result["f"]["max"]) == (1, 1.5, 2.5)
    assert result["v"]["top"] == [{"value": 1.5, "n": 1}]


ALL_BLANK = {
    "t": "VARCHAR",
    "spaces": "VARCHAR",
    "i": "BIGINT",
    "d": "DOUBLE",
    "b": "BOOLEAN",
    "day": "DATE",
    "stamp": "TIMESTAMP",
}


def test_all_blank_columns():
    con = connect()
    columns = make(con, "t", ALL_BLANK, [(None, "  ", None, None, None, None, None)] * 30)
    result = profile.profile_table(con.cursor(), "t", columns)
    assert result["rows"] == 30
    for column in result["columns"]:
        assert (column["blank"], column["distinct"], column["unique"]) == (30, 0, False), column["name"]
        assert (column["top"], column["hist"]) == ([], [])
        for key in ("min", "max", "mean", "median", "p25", "p75", "span_days", "min_len", "max_len"):
            assert column.get(key) is None
        if column["family"] in ("int", "decimal"):
            assert (column["zeros"], column["negatives"]) == (0, 0)
    assert json.loads(json.dumps(result)) == result


def test_constant_columns():
    con = connect()
    row = ("USD", 7, 0.3, True, date(2026, 3, 9), datetime(2026, 3, 9, 14, 30))
    types = {"t": "VARCHAR", "i": "BIGINT", "d": "DOUBLE", "b": "BOOLEAN", "day": "DATE", "stamp": "TIMESTAMP"}
    columns = make(con, "t", types, [row] * 40)
    result = by_name(profile.profile_table(con.cursor(), "t", columns))
    for name, value in zip(types, row):
        column = result[name]
        assert (column["blank"], column["distinct"], column["unique"]) == (0, 1, False)
        assert column["top"] == [{"value": as_json(value), "n": 40}]
    assert result["i"]["hist"] == [{"lo": 7, "hi": 8, "n": 40}]
    assert result["d"]["hist"] == [{"lo": 0.3, "hi": 0.35, "n": 40}]
    assert result["day"]["hist"] == [{"lo": "2026-03-09", "hi": "2026-03-10", "n": 40}]
    assert result["stamp"]["hist"] == [{"lo": "2026-03-09", "hi": "2026-03-10", "n": 40}]
    assert (result["i"]["min"], result["i"]["max"], result["i"]["mean"], result["i"]["median"]) == (7, 7, 7.0, 7.0)
    assert (result["day"]["min"], result["day"]["max"], result["day"]["span_days"]) == ("2026-03-09", "2026-03-09", 0)
    assert (result["stamp"]["min"], result["stamp"]["max"]) == ("2026-03-09 14:30:00", "2026-03-09 14:30:00")


# ---------------------------------------------------------------- tiny tables


def test_one_row_table():
    con = connect()
    types = {"t": "VARCHAR", "i": "BIGINT", "d": "DOUBLE", "b": "BOOLEAN", "day": "DATE", "stamp": "TIMESTAMP"}
    columns = make(con, "t", types, [("x", -4, 2.5, False, date(2026, 3, 1), datetime(2026, 3, 1, 10, 11, 12))])
    result = profile.profile_table(con.cursor(), "t", columns)
    assert result["rows"] == 1
    found = by_name(result)
    assert all(column["distinct"] == 1 and column["unique"] and column["blank"] == 0 for column in result["columns"])
    assert found["i"]["hist"] == [{"lo": -4, "hi": -3, "n": 1}]
    assert (found["i"]["min"], found["i"]["median"], found["i"]["negatives"]) == (-4, -4.0, 1)
    assert found["d"]["top"] == [{"value": 2.5, "n": 1}]
    assert found["b"]["top"] == [{"value": False, "n": 1}]
    assert found["stamp"]["top"] == [{"value": "2026-03-01 10:11:12", "n": 1}]


def test_empty_table():
    con = connect()
    columns = make(con, "t", ALL_BLANK, [])
    result = profile.profile_table(con.cursor(), "t", columns)
    assert result["rows"] == 0
    assert [column["name"] for column in result["columns"]] == list(ALL_BLANK)
    for column in result["columns"]:
        assert (column["blank"], column["distinct"], column["unique"]) == (0, 0, False)
        assert (column["top"], column["hist"]) == ([], [])
    assert json.loads(json.dumps(result)) == result


def test_no_columns_still_counts_the_rows():
    con = connect()
    make(con, "t", {"v": "BIGINT"}, [(1,), (2,), (3,)])
    assert profile.profile_table(con.cursor(), "t", []) == {"rows": 3, "columns": []}


def test_hidden_columns_are_ignored_even_when_listed():
    con = connect()
    columns = make(con, "t", {"v": "BIGINT"}, [(1,), (2,)])
    listed = [*columns, {"name": "__rid", "type": "VARCHAR"}, {"name": "__ord", "type": "BIGINT"}]
    result = profile.profile_table(con.cursor(), "t", listed)
    assert [column["name"] for column in result["columns"]] == ["v"]


# ---------------------------------------------------------------- numbers


def test_huge_integers_keep_every_digit():
    con = connect()
    big, huge = 2**63 - 1, 2**127 - 1
    types = {"big": "BIGINT", "huge": "HUGEINT", "unsigned": "UBIGINT"}
    rows = [(big, huge, 2**64 - 1), (-big, -huge, 0), (5, 5, 7), (9007199254740993, 9007199254740993, 9007199254740993)]
    columns = make(con, "t", types, rows)
    result = profile.profile_table(con.cursor(), "t", columns)
    found = by_name(result)
    assert (found["big"]["min"], found["big"]["max"]) == (str(-big), str(big))
    assert (found["huge"]["min"], found["huge"]["max"]) == (str(-huge), str(huge))
    assert (found["unsigned"]["min"], found["unsigned"]["max"]) == (0, str(2**64 - 1))
    assert found["big"]["mean"] == pytest.approx((5 + 9007199254740993) / 4)
    assert found["huge"]["mean"] == pytest.approx((5 + 9007199254740993) / 4)
    assert {"value": "9007199254740993", "n": 1} in found["big"]["top"]  # past 2^53 a number travels as text
    assert {"value": 5, "n": 1} in found["huge"]["top"]
    assert (found["big"]["negatives"], found["unsigned"]["zeros"]) == (1, 1)
    for name in types:
        bars = found[name]["hist"]
        assert sum(bar["n"] for bar in bars) == 4
        edges = [int(bar["lo"]) for bar in bars] + [int(bars[-1]["hi"])]
        assert edges == sorted(set(edges))
        values = [row[list(types).index(name)] for row in rows]
        assert [bar["n"] for bar in bars] == [
            sum(1 for value in values if low <= value < high) for low, high in zip(edges, edges[1:])
        ]
    assert json.loads(json.dumps(result)) == result


def test_negative_and_zero_heavy_numbers():
    con = connect()
    values = [0] * 700 + [-250, -40, -3, -3, -1] + list(range(1, 96)) + [None] * 10
    columns = make(con, "t", {"v": "BIGINT"}, [(value,) for value in values])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    assert (column["blank"], column["zeros"], column["negatives"]) == (10, 700, 5)
    assert (column["min"], column["max"], column["median"]) == (-250, 95, 0.0)
    assert column["top"][0] == {"value": 0, "n": 700}
    check_bars(column, values, most=12)
    assert any(bar["lo"] == 0 for bar in column["hist"])  # zero starts a bar, so negatives never share one with it
    assert column["hist"][0]["lo"] <= -250


def test_skewed_numbers_keep_the_far_values_in_one_wide_bar():
    con = connect()
    rng = random.Random(7)
    values = [round(rng.uniform(5, 59.9), 2) for _ in range(5000)] + [48000.0, 125000.5]
    columns = make(con, "t", {"freight": "DOUBLE"}, [(value,) for value in values])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    check_bars(column, values, most=12)
    check_clean(column["hist"])
    last = column["hist"][-1]
    assert last["n"] == 2 and last["hi"] > 125000.5
    assert all(bar["hi"] - bar["lo"] <= 10 for bar in column["hist"][:-1])  # the usual range keeps its detail
    assert column["max"] == 125000.5


def test_small_decimals_get_clean_edges_too():
    con = connect()
    rng = random.Random(11)
    values = [round(rng.uniform(0.004, 0.094), 4) for _ in range(800)]
    columns = make(con, "t", {"rate": "DOUBLE"}, [(value,) for value in values])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    check_bars(column, values, most=12)
    check_clean(column["hist"])
    assert column["hist"][0]["lo"] == 0.0 and column["hist"][-1]["hi"] == 0.1


def test_exact_decimal_columns():
    con = connect()
    values = [Decimal("0.10"), Decimal("0.20"), Decimal("0.30"), Decimal("0.30"), Decimal("-1.25"), None]
    columns = make(con, "t", {"amount": "DECIMAL(18,2)"}, [(value,) for value in values])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    assert (column["family"], column["blank"], column["distinct"]) == ("decimal", 1, 4)
    assert (column["min"], column["max"], column["negatives"]) == (-1.25, 0.3, 1)
    assert column["mean"] == pytest.approx(-0.07)
    assert column["top"][0] == {"value": 0.3, "n": 2}
    check_bars(column, values, most=12)


def test_exact_decimals_that_start_on_an_edge_keep_their_bars():
    con = connect()
    values = [Decimal("0.1"), Decimal("0.3"), Decimal("0.3"), Decimal("0.7")]  # 0.1 as a float sits just above 0.1
    columns = make(con, "t", {"share": "DECIMAL(19,17)", "big": "DECIMAL(38,0)"}, [(value, None) for value in values])
    con.execute("UPDATE t SET big = CAST(share * 10 AS DECIMAL(38,0)) * 9999999999999999999999999999999999999")
    found = by_name(profile.profile_table(con.cursor(), "t", columns))
    check_bars(found["share"], values, most=12)
    assert found["share"]["hist"][0]["lo"] == 0.1 and found["share"]["hist"][-1]["hi"] > 0.7
    assert [bar["n"] for bar in found["share"]["hist"] if bar["n"]] == [1, 2, 1]
    assert sum(bar["n"] for bar in found["big"]["hist"]) == 4 and len(found["big"]["hist"]) > 1


def test_exact_decimals_as_wide_as_they_get():
    con = connect()
    columns = make(con, "t", {"amount": "DECIMAL(38,0)", "label": "VARCHAR"}, [(None, "x")] * 5)
    for number, text in enumerate(["9" * 38, "-" + "9" * 38, "1", "0"], start=1):
        con.execute(f"UPDATE t SET amount = CAST('{text}' AS DECIMAL(38,0)) WHERE __ord = {number}")
    result = profile.profile_table(con.cursor(), "t", columns)
    found = by_name(result)
    assert (found["amount"]["blank"], found["amount"]["distinct"], found["amount"]["zeros"]) == (1, 4, 1)
    assert (found["amount"]["min"], found["amount"]["max"]) == (-1e38, 1e38)
    bars = found["amount"]["hist"]
    assert sum(bar["n"] for bar in bars) == 4 and bars[0]["n"] == 1 and bars[-1]["n"] == 1
    assert found["label"]["top"] == [{"value": "x", "n": 5}]


def test_a_column_whose_bars_cannot_be_counted_goes_without_them(monkeypatch):
    con = connect()
    rows = [(number, number * 1.5, f"L{number % 4}") for number in range(60)]
    columns = make(con, "t", {"units": "BIGINT", "boom": "DOUBLE", "lane": "VARCHAR"}, rows)
    expected = profile.profile_table(con.cursor(), "t", columns)
    counting = profile._values_sql

    def failing(index, column, edges, value_rows):
        sql = counting(index, column, edges, value_rows)
        return sql.replace("sum(", "no_such_function(") if column["name"] == "boom" else sql

    monkeypatch.setattr(profile, "_values_sql", failing)
    for where in (None, '"units" >= 0'):
        result = profile.profile_table(con.cursor(), "t", columns, where)
        assert by_name(result)["boom"]["hist"] == []
        assert by_name(result)["boom"] == {**by_name(expected)["boom"], "hist": []}
        assert by_name(result)["units"] == by_name(expected)["units"]
        assert by_name(result)["lane"] == by_name(expected)["lane"]
    with pytest.raises(duckdb.Error):  # a filter that cannot run is still the caller's error
        profile.profile_table(con.cursor(), "t", columns, '"no such column" > 1')


# ---------------------------------------------------------------- dates


def bucket_days(bars: list[dict]) -> list[int]:
    return [(date.fromisoformat(bar["hi"]) - date.fromisoformat(bar["lo"])).days for bar in bars]


def test_dates_within_three_weeks_get_one_bar_a_day():
    con = connect()
    days = [date(2026, 3, 2) + timedelta(days=number % 17) for number in range(200)]
    columns = make(con, "t", {"day": "DATE"}, [(day,) for day in days])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    check_bars(column, days, most=24)
    assert bucket_days(column["hist"]) == [1] * 17
    assert column["hist"][0]["lo"] == "2026-03-02" and column["hist"][-1]["hi"] == "2026-03-19"


def test_dates_over_some_months_get_weeks_that_start_on_monday():
    con = connect()
    days = [date(2026, 2, 4) + timedelta(days=number % 100) for number in range(1000)]
    columns = make(con, "t", {"day": "DATE"}, [(day,) for day in days])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    check_bars(column, days, most=24)
    assert set(bucket_days(column["hist"])) == {7}
    assert all(date.fromisoformat(bar["lo"]).weekday() == 0 for bar in column["hist"])
    assert column["hist"][0]["lo"] == "2026-02-02"


def test_dates_over_a_year_or_two_get_months():
    con = connect()
    days = [date(2025, 1, 15) + timedelta(days=number % 600) for number in range(3000)]
    columns = make(con, "t", {"day": "DATE"}, [(day,) for day in days])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    check_bars(column, days, most=24)
    starts = [date.fromisoformat(bar["lo"]) for bar in column["hist"]]
    assert all(start.day == 1 for start in starts)
    assert set(bucket_days(column["hist"])) <= {28, 29, 30, 31}
    assert column["hist"][0]["lo"] == "2025-01-01"


def test_dates_over_many_years_get_years_and_never_more_than_24_bars():
    con = connect()
    days = [date(1995, 6, 1) + timedelta(days=37 * number) for number in range(300)]
    columns = make(con, "t", {"day": "DATE"}, [(day,) for day in days])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    check_bars(column, days, most=24)
    starts = [date.fromisoformat(bar["lo"]) for bar in column["hist"]]
    assert all((start.month, start.day) == (1, 1) for start in starts)
    assert column["span_days"] == (max(days) - min(days)).days


def test_a_stray_far_date_does_not_flatten_the_picture():
    con = connect()
    days = [date(2026, 2, 2) + timedelta(days=number % 56) for number in range(2000)] + [date(1900, 1, 1)]
    columns = make(con, "t", {"day": "DATE"}, [(day,) for day in days])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    check_bars(column, days, most=24)
    assert column["hist"][0] == {"lo": "1900-01-01", "hi": "2026-02-02", "n": 1}
    assert set(bucket_days(column["hist"][1:])) == {7}
    assert column["min"] == "1900-01-01"


def test_date_and_time_columns_bucket_by_day():
    con = connect()
    stamps = [datetime(2026, 3, 1) + timedelta(hours=7 * number) for number in range(60)]
    columns = make(con, "t", {"at": "TIMESTAMP"}, [(stamp,) for stamp in stamps])
    column = profile.profile_table(con.cursor(), "t", columns)["columns"][0]
    assert (column["min"], column["max"]) == ("2026-03-01 00:00:00", "2026-03-18 05:00:00")
    assert column["span_days"] == 17
    check_bars(column, stamps, most=24)
    assert bucket_days(column["hist"]) == [1] * 18
    assert column["top"][0] == {"value": "2026-03-01 00:00:00", "n": 1}


# ---------------------------------------------------------------- text and names


NASTY_TEXT = [
    "O'Brien & Sons",
    'the "big" one',
    "naïve café",
    "日本語のテキスト",
    "🚚 truck",
    "line one\nline two",
    "semi;colon -- not a comment",
    "100%",
    "NULL",
    "x" * 5000,
]


def test_text_with_quotes_unicode_and_long_values():
    con = connect()
    cells = NASTY_TEXT * 2 + ["O'Brien & Sons"]
    columns = make(con, "t", {"v": "VARCHAR"}, [(cell,) for cell in cells])
    result = profile.profile_table(con.cursor(), "t", columns)
    column = result["columns"][0]
    assert (column["blank"], column["distinct"]) == (0, len(NASTY_TEXT))
    assert column["top"] == expected_top(cells)
    assert column["top"][0] == {"value": "O'Brien & Sons", "n": 3}
    assert (column["min_len"], column["max_len"]) == (4, 5000)
    assert json.loads(json.dumps(result)) == result


NASTY_NAMES = {
    "order id": "VARCHAR",
    "select": "BIGINT",
    'say "hi"': "DOUBLE",
    "it's": "VARCHAR",
    "größe (cm)": "BIGINT",
    "a.b": "DATE",
    "from": "BOOLEAN",
    "数量": "BIGINT",
    "c0": "VARCHAR",
    "v": "VARCHAR",
    "n; DROP TABLE t; --": "BIGINT",
}


def test_column_and_table_names_with_spaces_quotes_keywords_and_unicode():
    con = connect()
    rows = [
        (f"A{number}", number, number / 4, "x'y", number % 3, date(2026, 1, 1 + number % 9), number % 2 == 0, 5)
        + ("k", "v", 1)
        for number in range(12)
    ]
    table = 'my "odd" table; select'
    columns = make(con, table, NASTY_NAMES, rows)
    result = profile.profile_table(con.cursor(), table, columns)
    assert result["rows"] == 12
    assert [column["name"] for column in result["columns"]] == list(NASTY_NAMES)
    found = by_name(result)
    assert found["order id"]["distinct"] == 12 and found["order id"]["unique"]
    assert (found["select"]["min"], found["select"]["max"], found["select"]["mean"]) == (0, 11, 5.5)
    assert found['say "hi"']["max"] == 2.75
    assert found["it's"]["top"] == [{"value": "x'y", "n": 12}]
    assert found["größe (cm)"]["distinct"] == 3
    assert found["a.b"]["span_days"] == 8
    assert found["from"]["top"] == [{"value": False, "n": 6}, {"value": True, "n": 6}]
    assert found["数量"]["top"] == [{"value": 5, "n": 12}]
    filtered = profile.profile_table(con.cursor(), table, columns, '"select" >= 6 AND "it\'s" = \'x\'\'y\'')
    assert filtered["rows"] == 6
    assert con.execute(f"SELECT count(*) FROM {quoted(table)}").fetchone()[0] == 12


def test_tables_in_another_schema_and_quoted_references():
    con = connect()
    con.execute("CREATE SCHEMA x")
    con.execute(
        "CREATE TABLE x.m_3f2a9c0011223344 AS "
        "SELECT i AS v, CAST(i AS VARCHAR) AS __rid, i AS __ord FROM range(10) r(i)"
    )
    con.execute('CREATE TABLE "Late Deliveries" AS SELECT * FROM x.m_3f2a9c0011223344')
    columns = [{"name": "v", "type": "BIGINT"}]
    for reference in ("x.m_3f2a9c0011223344", '"x"."m_3f2a9c0011223344"', "Late Deliveries", '"Late Deliveries"'):
        result = profile.profile_table(con.cursor(), reference, columns)
        assert (result["rows"], result["columns"][0]["max"]) == (10, 9), reference


def test_a_very_wide_table_is_profiled_column_by_column_all_the_same():
    con = connect()
    kinds = [("BIGINT", "i * {k} % 97"), ("VARCHAR", "'v' || CAST(i * {k} % 13 AS VARCHAR)")]
    kinds += [("DOUBLE", "i * {k} / 8.0"), ("DATE", "DATE '2026-01-01' + CAST(i * {k} % 200 AS INTEGER)")]
    cells = ", ".join(f"{kinds[k % 4][1].format(k=k + 1)} AS \"column {k}\"" for k in range(130))
    con.execute(f"CREATE TABLE wide AS SELECT {cells}, CAST(i AS VARCHAR) AS __rid, i AS __ord FROM range(400) r(i)")
    columns = [{"name": f"column {k}", "type": kinds[k % 4][0]} for k in range(130)]
    result = profile.profile_table(con.cursor(), "wide", columns)
    assert result["rows"] == 400
    assert [column["name"] for column in result["columns"]] == [f"column {k}" for k in range(130)]
    for k in (0, 1, 2, 3, 48, 49, 50, 51, 99, 100, 101, 127, 128, 129):  # on both sides of every seam
        name = f'"column {k}"'
        column = result["columns"][k]
        distinct, lowest, highest = con.execute(
            f"SELECT count(DISTINCT {name}), min({name}), max({name}) FROM wide"
        ).fetchone()
        assert column["distinct"] == distinct, k
        if column["family"] == "text":
            assert column["top"][0]["value"] == con.execute(
                f"SELECT {name} FROM wide GROUP BY 1 ORDER BY count(*) DESC, 1 LIMIT 1"
            ).fetchone()[0]
        else:
            assert (column["min"], column["max"]) == (as_json(lowest), as_json(highest)), k
            assert sum(bar["n"] for bar in column["hist"]) == 400, k
    where = '"column 4" < 40 AND "column 125" <> \'v3\''
    con.execute(f"CREATE TABLE wide_part AS SELECT * FROM wide WHERE {where}")
    filtered = profile.profile_table(con.cursor(), "wide", columns, where)
    assert 0 < filtered["rows"] < 400
    assert filtered == profile.profile_table(con.cursor(), "wide_part", columns)


def test_top_values_are_the_eight_most_frequent_with_ties_in_value_order():
    con = connect()
    cells = ["b"] * 5 + ["a"] * 5 + ["c"] * 9 + [f"t{number:02d}" for number in range(20)]
    numbers = [10] * 3 + [9] * 3 + [100] * 3 + list(range(30))
    columns = make(con, "t", {"v": "VARCHAR", "n": "BIGINT"}, list(zip(cells, numbers)))
    found = by_name(profile.profile_table(con.cursor(), "t", columns))
    assert [item["value"] for item in found["v"]["top"]] == ["c", "a", "b", "t00", "t01", "t02", "t03", "t04"]
    assert [item["n"] for item in found["v"]["top"]] == [9, 5, 5, 1, 1, 1, 1, 1]
    assert found["n"]["top"][:3] == [{"value": 9, "n": 4}, {"value": 10, "n": 4}, {"value": 100, "n": 3}]
    assert len(found["n"]["top"]) == 8


def test_other_kinds_of_columns_are_listed_as_text_without_bars():
    con = connect()
    con.execute(
        "CREATE TABLE t AS SELECT [i, i + 1] AS pair, TIME '10:00:00' + to_minutes(i) AS at, "
        "CAST(i AS VARCHAR) AS __rid, i AS __ord FROM range(5) r(i)"
    )
    columns = [{"name": row[0], "type": row[1]} for row in con.execute("DESCRIBE t").fetchall()[:2]]
    result = profile.profile_table(con.cursor(), "t", columns)
    for column in result["columns"]:
        assert (column["family"], column["role"], column["distinct"], column["hist"]) == ("other", "text", 5, [])
        assert all(isinstance(item["value"], str) for item in column["top"])
    assert json.loads(json.dumps(result)) == result
