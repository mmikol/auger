"""app.profile.roles and app.profile.grain: what a column is for, and what one row is.

Each test builds its own in-memory DuckDB configured like a case database (SPEC 1.4).
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import product

import duckdb
import pytest

from app import profile

BANNED = (
    "null",
    "tuple",
    "cardinality",
    "predicate",
    "p-value",
    "significant",
    "standard deviation",
    "outlier",
    "regex",
)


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


def role_of(name: str, kind: str, values: list) -> str:
    con = connect()
    columns = make(con, "t", {name: kind}, [(value,) for value in values])
    return profile.roles(con.cursor(), "t", columns)[name]


def grain_of(types: dict[str, str], rows: list[tuple]) -> dict:
    con = connect()
    columns = make(con, "t", types, rows)
    return profile.grain(con.cursor(), "t", columns)


def spread(different: int, rows: int) -> list[int]:
    """`rows` whole numbers with `different` different values."""
    return [number % different for number in range(rows)]


# ---------------------------------------------------------------- roles


def test_dates_are_time_and_yes_no_is_a_dimension():
    assert role_of("ship_date", "DATE", [date(2026, 1, 1 + number % 9) for number in range(40)]) == "time"
    assert role_of("id_date", "DATE", [date(2026, 1, 1) + timedelta(days=number) for number in range(40)]) == "time"
    assert role_of("at", "TIMESTAMP", [datetime(2026, 1, 1, number % 24) for number in range(40)]) == "time"
    assert role_of("late", "BOOLEAN", [number % 3 == 0 for number in range(40)]) == "dimension"


def test_every_value_different_makes_an_id_only_in_tables_of_more_than_20_rows():
    assert role_of("customer", "VARCHAR", [f"Customer {number}" for number in range(21)]) == "id"
    assert role_of("customer", "VARCHAR", [f"Customer {number}" for number in range(20)]) == "text"
    assert role_of("customer", "VARCHAR", [f"Customer {number}" for number in range(40)] + [None, " "]) == "id"
    assert role_of("row", "BIGINT", list(range(100, 160))) == "id"
    assert role_of("row", "BIGINT", list(range(100, 115))) == "dimension"


@pytest.mark.parametrize(
    "name",
    [
        "shipment_id",
        "ShipmentID",
        "Order Key",
        "promo code",
        "SKU",
        "zip",
        "postal_code",
        "Phone",
        "tracking",
        "Tracking Number",
        "PO No.",
        "invoice_num",
        "Order #",
        "id_customer",
    ],
)
def test_a_name_that_looks_like_an_identifier_makes_an_id_when_most_values_differ(name):
    mostly_different = [f"A{number % 60}" for number in range(100)]
    assert role_of(name, "VARCHAR", mostly_different) == "id"
    assert role_of(name, "BIGINT", spread(60, 100)) == "id"
    assert role_of(name, "VARCHAR", [f"A{number % 40}" for number in range(100)]) == "dimension"


@pytest.mark.parametrize("name", ["video", "paid", "valid", "keyboard", "noise", "numeric", "skull", "zipper", "codec"])
def test_identifier_words_only_count_as_whole_words(name):
    assert role_of(name, "VARCHAR", [f"A{number % 60}" for number in range(100)]) == "text"
    assert role_of(name, "BIGINT", spread(60, 100)) == "measure"


def test_whole_numbers_with_more_than_20_different_values_are_measures():
    assert role_of("distance", "BIGINT", spread(21, 100)) == "measure"
    assert role_of("distance", "BIGINT", spread(20, 100)) == "dimension"
    assert role_of("rating", "BIGINT", spread(5, 100)) == "dimension"
    assert role_of("rating", "INTEGER", spread(5, 100)) == "dimension"


@pytest.mark.parametrize(
    "name",
    [
        "qty",
        "Quantity",
        "units",
        "order_amount",
        "freight_cost",
        "unit_price",
        "Weight (kg)",
        "volume",
        "std_transit_days",
        "hours",
        "Total",
        "line_count",
        "revenue",
        "net_sales",
        "planned_capacity",
        "late_rate",
        "pct_late",
        "No. of Pallets",
        "costs",
        "totalUnits",
    ],
)
def test_a_name_that_looks_like_a_quantity_makes_a_measure_even_with_few_values(name):
    assert role_of(name, "BIGINT", spread(4, 100)) == "measure"
    assert role_of(name, "BIGINT", list(range(100))) == "measure"  # every value different, still an amount


def test_decimals_are_measures_never_ids():
    assert role_of("weight", "DOUBLE", [number / 8 for number in range(100)]) == "measure"
    assert role_of("discount", "DOUBLE", [0.05, 0.1, 0.15] * 30) == "measure"
    assert role_of("amount", "DECIMAL(12,2)", [number / 4 for number in range(100)]) == "measure"


def test_a_number_named_like_an_identifier_is_never_a_measure():
    assert role_of("zip", "BIGINT", spread(500, 5000)) == "text"
    assert role_of("store_no", "BIGINT", spread(80, 5000)) == "dimension"
    assert role_of("customer_id", "BIGINT", spread(5, 5000)) == "dimension"
    assert role_of("customer_key", "BIGINT", spread(3000, 5000)) == "id"
    assert role_of("postal_code", "DOUBLE", [float(number % 300) for number in range(5000)]) == "text"
    assert role_of("Order #", "BIGINT", spread(150, 5000)) == "dimension"
    assert role_of("num_items", "BIGINT", spread(30, 3000)) == "measure"  # a count: the id word is not the last one


def test_text_is_a_dimension_with_at_most_200_values_covering_the_table():
    assert role_of("carrier", "VARCHAR", [f"Carrier {number % 9}" for number in range(100)]) == "dimension"
    assert role_of("lane", "VARCHAR", [f"L{number % 200}" for number in range(1000)]) == "dimension"
    assert role_of("lane", "VARCHAR", [f"L{number % 201}" for number in range(1000)]) == "text"
    assert role_of("city", "VARCHAR", [f"C{number % 50}" for number in range(100)]) == "text"  # half the rows differ
    assert role_of("city", "VARCHAR", [f"C{number % 49}" for number in range(100)]) == "dimension"
    assert role_of("comment", "VARCHAR", [f"free text {number % 700}" for number in range(1000)]) == "text"


def test_roles_come_from_the_given_profile_or_a_fresh_one():
    con = connect()
    rows = [(f"SH{number:04d}", f"Carrier {number % 4}", number % 30, number / 7) for number in range(60)]
    types = {"shipment_id": "VARCHAR", "carrier": "VARCHAR", "units": "BIGINT", "weight": "DOUBLE"}
    columns = make(con, "t", types, rows)
    expected = {"shipment_id": "id", "carrier": "dimension", "units": "measure", "weight": "measure"}
    result = profile.profile_table(con.cursor(), "t", columns)
    assert profile.roles(con.cursor(), "t", columns, result) == expected
    assert profile.roles(con.cursor(), "t", columns) == expected
    assert {column["name"]: column["role"] for column in result["columns"]} == expected
    other = profile.profile_table(con.cursor(), "t", columns[:2])
    assert profile.roles(con.cursor(), "t", columns, other) == expected  # a profile of other columns is not used


# ---------------------------------------------------------------- what one row is


SHIPMENT = {"shipment_id": "VARCHAR", "carrier": "VARCHAR", "status": "VARCHAR", "units": "BIGINT", "cost": "DOUBLE"}


def shipment_rows(count: int) -> list[tuple]:
    return [
        (f"SH{number:05d}", f"Carrier {number % 4}", "Delivered", 1 + number % 7, round(5 + number * 0.37, 2))
        for number in range(count)
    ]


def test_one_column_identifies_a_row():
    found = grain_of(SHIPMENT, shipment_rows(300))
    assert found == {"keys": ["shipment_id"], "sentence": "One row = one shipment_id.", "repeats": 0, "exact_copies": 0}


def test_two_columns_identify_a_row_and_come_back_in_table_order():
    days = [date(2026, 2, 2) + timedelta(days=number) for number in range(56)]
    sites = ["Reno NV", "Dallas TX", "Memphis TN"]
    rows = [(dc, day, 1000 + 7 * index) for index, (dc, day) in enumerate(product(sites, days))]
    found = grain_of({"dc": "VARCHAR", "date": "DATE", "units_shipped": "BIGINT"}, rows)
    assert found == {"keys": ["dc", "date"], "sentence": "One row = one dc + date.", "repeats": 0, "exact_copies": 0}


def test_three_columns_identify_a_row():
    combos = product(["Reno", "Dallas", "Memphis", "Columbus"], ["East", "West", "Central"], ["Ground", "Express"])
    rows = [(origin, region, service, 2.5 + index) for index, (origin, region, service) in enumerate(combos)]
    found = grain_of({"origin": "VARCHAR", "region": "VARCHAR", "service": "VARCHAR", "cost_per_kg": "DOUBLE"}, rows)
    assert found["keys"] == ["origin", "region", "service"]
    assert found["sentence"] == "One row = one origin + region + service."


def test_a_column_that_almost_identifies_a_row_says_how_many_values_repeat():
    rows = shipment_rows(400)
    stale = [(row[0], row[1], "In Transit", row[3], row[4]) for row in rows[:18]]
    found = grain_of(SHIPMENT, rows + stale)
    assert found == {
        "keys": ["shipment_id"],
        "sentence": "shipment_id almost identifies a row: 18 values repeat.",
        "repeats": 18,
        "exact_copies": 0,
    }
    one = grain_of(SHIPMENT, rows + stale[:1])
    assert one["sentence"] == "shipment_id almost identifies a row: 1 value repeats."


def test_exact_copies_are_set_aside_and_counted():
    rows = shipment_rows(400)
    stale = [(row[0], row[1], "In Transit", row[3], row[4]) for row in rows[:18]]
    found = grain_of(SHIPMENT, rows + stale + rows[100:136])
    assert found == {
        "keys": ["shipment_id"],
        "sentence": (
            "shipment_id almost identifies a row: 18 values repeat, plus 36 exact copies."
        ),
        "repeats": 18,
        "exact_copies": 36,
    }
    only_copies = grain_of(SHIPMENT, rows + rows[100:136])
    assert only_copies == {
        "keys": ["shipment_id"],
        "sentence": "shipment_id almost identifies a row: 36 exact copies.",
        "repeats": 0,
        "exact_copies": 36,
    }
    one_copy = grain_of(SHIPMENT, rows + rows[:1])
    assert one_copy["sentence"] == "shipment_id almost identifies a row: 1 exact copy."
    tripled = grain_of(SHIPMENT, rows + rows[:5] + rows[:5])
    assert (tripled["exact_copies"], tripled["repeats"]) == (10, 0)  # every row beyond the first of its kind


def test_nothing_identifies_a_row():
    rows = [(f"Carrier {number % 3}", round(1.5 + number * 0.25, 2)) for number in range(100)]
    found = grain_of({"carrier": "VARCHAR", "cost": "DOUBLE"}, rows + rows[:36])
    assert found == {
        "keys": None,
        "sentence": "Nothing identifies a row; 36 exact copies.",
        "repeats": 0,
        "exact_copies": 36,
    }
    found = grain_of({"carrier": "VARCHAR", "cost": "DOUBLE"}, rows)
    assert (found["keys"], found["repeats"], found["exact_copies"]) == (None, 0, 0)
    assert found["sentence"] == "Nothing identifies a row."


def test_tables_without_rows_or_columns():
    empty = grain_of(SHIPMENT, [])
    assert empty == {"keys": None, "sentence": "The table has no rows.", "repeats": 0, "exact_copies": 0}
    con = connect()
    make(con, "t", SHIPMENT, shipment_rows(5))
    found = profile.grain(con.cursor(), "t", [])
    assert found == {"keys": None, "sentence": "The table has no columns.", "repeats": 0, "exact_copies": 0}


def test_a_one_row_table():
    found = grain_of(SHIPMENT, shipment_rows(1))
    assert (found["keys"], found["repeats"], found["exact_copies"]) == (["shipment_id"], 0, 0)
    assert found["sentence"] == "One row = one shipment_id."


def test_a_decimal_is_never_part_of_a_key():
    rows = [(f"Carrier {number % 3}", number + 0.5, number % 2 == 0) for number in range(60)]
    found = grain_of({"carrier": "VARCHAR", "amount": "DOUBLE", "late": "BOOLEAN"}, rows)
    assert found["keys"] is None
    exact = grain_of({"carrier": "VARCHAR", "amount": "DECIMAL(12,2)", "late": "BOOLEAN"}, rows)
    assert exact["keys"] is None


def test_a_whole_number_measure_completes_a_key_only_when_nothing_else_does():
    stores = ["Reno", "Dallas", "Memphis"]
    rows = [(store, date(2026, 3, 1) + timedelta(days=number), 10 + number) for store in stores for number in range(30)]
    types = {"store": "VARCHAR", "day": "DATE", "units": "BIGINT"}
    assert grain_of(types, rows)["keys"] == ["store", "day"]
    without_day = [(store, date(2026, 3, 1), units) for store, _, units in rows]
    found = grain_of(types, without_day)
    assert found["keys"] == ["store", "units"]
    assert found["sentence"] == "One row = one store + units."


def test_measures_alone_never_make_a_key():
    rows = [("West", 100 + number, 7000 - 3 * number) for number in range(90)]
    types = {"region": "VARCHAR", "units": "BIGINT", "total_cost": "BIGINT"}
    found = grain_of(types, rows)  # units differs on every row, but an amount is not what a row is
    assert found["keys"] is None
    assert found["sentence"] == "Nothing identifies a row."
    copied = grain_of(types, rows + rows[:30])
    assert copied["sentence"] == "Nothing identifies a row; 30 exact copies."


def test_a_blank_counts_as_one_more_value():
    rows = shipment_rows(50)
    one_blank = [(None, *rows[0][1:]), *rows[1:]]
    assert grain_of(SHIPMENT, one_blank)["sentence"] == "One row = one shipment_id."
    two_blank = [(None, *rows[0][1:]), ("  ", *rows[1][1:]), *rows[2:]]
    found = grain_of(SHIPMENT, two_blank)
    assert found["sentence"] == "shipment_id almost identifies a row: 1 value repeats."


def test_an_id_is_preferred_over_other_columns_that_also_differ_on_every_row():
    rows = [(f"Customer {number}", f"C{number:03d}", number * 3) for number in range(12)]
    found = grain_of({"name": "VARCHAR", "customer_id": "VARCHAR", "score": "BIGINT"}, rows)
    assert found["sentence"] == "One row = one customer_id."


def test_a_near_key_is_reported_before_a_second_column_is_added_to_it():
    rows = shipment_rows(400)
    stale = [(row[0], row[1], "In Transit", row[3], row[4]) for row in rows[:5]]
    found = grain_of(SHIPMENT, rows + stale)  # shipment_id + status would differ on every row, and mean nothing
    assert found["keys"] == ["shipment_id"] and found["repeats"] == 5


def test_a_pair_that_almost_identifies_a_row():
    lanes = [(origin, region, 2 + index % 4) for index, (origin, region) in enumerate(product("ABCDE", "VWXYZ"))]
    found = grain_of({"origin": "VARCHAR", "region": "VARCHAR", "transit_days": "BIGINT"}, lanes + [("C", "X", 9)])
    assert found == {
        "keys": ["origin", "region"],
        "sentence": "origin + region almost identifies a row: 1 combination repeats.",
        "repeats": 1,
        "exact_copies": 0,
    }


def test_hidden_columns_never_identify_a_row():
    con = connect()
    rows = [("A", 1.5), ("A", 2.5), ("A", 1.5), ("B", 2.5), ("B", 3.5), ("B", 4.5)]
    columns = make(con, "t", {"carrier": "VARCHAR", "cost": "DOUBLE"}, rows)
    listed = [*columns, {"name": "__rid", "type": "VARCHAR"}, {"name": "__ord", "type": "BIGINT"}]
    found = profile.grain(con.cursor(), "t", listed)
    assert (found["keys"], found["exact_copies"]) == (None, 1)  # __rid differs on every row and is not offered


def test_the_key_is_found_among_many_columns():
    types = {f"attribute {number}": "VARCHAR" for number in range(8)}
    types |= {"site": "VARCHAR", "week": "DATE", "note": "VARCHAR"}
    rows = [
        (
            *(f"v{(site + week) % (2 + number)}" for number in range(8)),
            f"Site {site}",
            date(2026, 1, 5) + timedelta(weeks=week),
            "ok",
        )
        for site in range(12)
        for week in range(20)
    ]
    found = grain_of(types, rows)
    assert found["sentence"] == "One row = one site + week."


def test_a_single_column_key_is_found_however_many_columns_look_likelier():
    types = {f"ref_id_{number}": "VARCHAR" for number in range(7)} | {"day": "DATE"}
    rows = [
        (*(f"R{(index * (number + 3)) % 11}" for number in range(7)), date(2026, 1, 1) + timedelta(days=index))
        for index in range(15)
    ]
    assert grain_of(types, rows)["sentence"] == "One row = one day."
    repeated = grain_of(types, rows + [(*rows[0][:7], rows[1][7]), *rows[:2]])
    assert repeated["sentence"] == (
        "day almost identifies a row: 1 value repeats, plus 2 exact copies."
    )


def test_of_several_keys_the_one_that_fits_the_table_most_tightly_is_named():
    rows = [
        (f"ORD-{order:03d}", f"Product {(order * 7 + line * 11) % 30}", line)
        for order in range(40)
        for line in range(1, 4)
    ]
    found = grain_of({"order_id": "VARCHAR", "product": "VARCHAR", "line_no": "BIGINT"}, rows)
    assert found["sentence"] == "One row = one order_id + line_no."  # order_id + product also differs on every row


def test_a_key_outside_the_six_columns_with_the_most_values_is_still_found():
    types = {f"attribute {number}": "VARCHAR" for number in range(6)}
    types |= {"site": "VARCHAR", "week": "BIGINT", "cost": "DOUBLE"}
    rows = []
    for site in range(6):
        for week in range(8):
            group = (site * 8 + week) // 4  # the attributes only tell twelve groups of four rows apart
            rows.append((*(f"a{(group * (number + 1)) % 12}" for number in range(6)), f"Site {site}", week, 1.5 * week))
    found = grain_of(types, rows)
    assert found["sentence"] == "One row = one site + week."
    assert (found["keys"], found["repeats"], found["exact_copies"]) == (["site", "week"], 0, 0)
    without_week = grain_of(types, [(*row[:7], 0, row[8]) for row in rows])
    assert without_week["keys"] is None
    assert without_week["sentence"] == (
        "Nothing identifies a row."
    )


def test_column_names_that_match_the_names_used_inside_the_queries():
    types = {"h": "VARCHAR", "i": "BIGINT", "n": "VARCHAR", "k0": "DOUBLE", "k1": "VARCHAR", "v": "VARCHAR"}
    grid = [(f"h{a}", b, "x", a + b / 8, "y", "z") for a in range(5) for b in range(7)]
    found = grain_of(types, grid)
    assert found["sentence"] == "One row = one h + i."
    doubled = grain_of(types, grid + [("h1", 3, "other", 9.5, "y", "z")] + grid[:2])
    assert doubled == {
        "keys": ["h", "i"],
        "sentence": (
            "h + i almost identifies a row: 1 combination repeats, plus 2 exact copies."
        ),
        "repeats": 1,
        "exact_copies": 2,
    }


def test_many_columns_with_many_values_fit_a_small_memory_budget():
    con = duckdb.connect(
        ":memory:",
        config={
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "ieee_floating_point_ops": False,
            "threads": 2,
            "memory_limit": "100MB",
        },
    )
    sizes = [900, 700, 500, 400, 300, 250]
    cells = ", ".join(
        f"'value ' || CAST(hash(i + {k}) % {size} AS VARCHAR) AS \"dim {k}\"" for k, size in enumerate(sizes)
    )
    cost = "CAST(hash(i + 9) % 1000 AS DOUBLE) / 8 AS cost"
    con.execute(f"CREATE TABLE t AS SELECT {cells}, {cost} FROM range(200000) r(i)")
    columns = [{"name": row[0], "type": row[1]} for row in con.execute("DESCRIBE t").fetchall()]
    found = profile.grain(con.cursor(), "t", columns)  # twenty trios of text columns, each nearly a key
    assert found["keys"] == ["dim 0", "dim 1", "dim 2"] and found["exact_copies"] == 0
    recount = con.execute(
        'SELECT count(*) FROM (SELECT 1 FROM t GROUP BY "dim 0", "dim 1", "dim 2" HAVING count(*) > 1)'
    ).fetchone()[0]
    assert found["repeats"] == recount > 0
    assert found["sentence"] == (
        f"dim 0 + dim 1 + dim 2 almost identifies a row: {recount:,} combinations repeat."
    )


def test_names_with_spaces_and_signs_read_as_they_are():
    rows = [(f"PO-{order}", line, "x") for order in range(40) for line in range(1, 4)]
    found = grain_of({"Order No.": "VARCHAR", "Line #": "BIGINT", 'the "note"': "VARCHAR"}, rows)
    assert found["keys"] == ["Order No.", "Line #"]
    assert found["sentence"] == "One row = one Order No. + Line #."


def test_a_profile_of_other_columns_is_not_trusted():
    con = connect()
    columns = make(con, "t", SHIPMENT, shipment_rows(80))
    stale = profile.profile_table(con.cursor(), "t", columns[1:])
    assert profile.grain(con.cursor(), "t", columns, stale)["sentence"] == "One row = one shipment_id."
    fresh = profile.profile_table(con.cursor(), "t", columns)
    assert profile.grain(con.cursor(), "t", columns, fresh) == profile.grain(con.cursor(), "t", columns)


def test_a_search_the_database_cannot_run_gives_a_plain_answer(monkeypatch):
    con = connect()
    columns = make(con, "t", SHIPMENT, shipment_rows(40) + shipment_rows(2))

    def failing(*_):
        raise duckdb.InvalidInputException("no such thing")

    monkeypatch.setattr(profile, "_exact_copies", failing)
    found = profile.grain(con.cursor(), "t", columns)
    assert found == {"keys": None, "sentence": "Could not work out what one row is.", "repeats": 0, "exact_copies": 0}

    def cancelled(*_):
        raise duckdb.InterruptException("Interrupted!")

    monkeypatch.setattr(profile, "_exact_copies", cancelled)
    with pytest.raises(duckdb.InterruptException):  # a cancelled query stays a cancelled query
        profile.grain(con.cursor(), "t", columns)


def test_sentences_use_plain_words():
    rows = shipment_rows(200)
    stale = [(row[0], "x", *row[2:]) for row in rows[:4]]
    costs = [(f"Carrier {number % 3}", number + 0.5) for number in range(30)]
    sentences = [
        grain_of(SHIPMENT, rows)["sentence"],
        grain_of(SHIPMENT, rows + stale)["sentence"],
        grain_of(SHIPMENT, rows + stale + rows[:3])["sentence"],
        grain_of(SHIPMENT, rows + rows[:3])["sentence"],
        grain_of({"carrier": "VARCHAR", "cost": "DOUBLE"}, costs + costs[:2])["sentence"],
        grain_of({"carrier": "VARCHAR", "cost": "DOUBLE"}, costs)["sentence"],
        grain_of(SHIPMENT, [])["sentence"],
    ]
    assert len(set(sentences)) == len(sentences)
    starts = [sentence.split(" ")[0] for sentence in sentences]
    assert starts == ["One", *["shipment_id"] * 3, "Nothing", "Nothing", "The"]
    for sentence in sentences:
        assert sentence.endswith(".") and "  " not in sentence, sentence
        assert not any(word in sentence.lower() for word in BANNED), sentence
