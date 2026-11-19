"""app.profile on the practice case (tests/fixtures/late_deliveries), with its planted traps.

The files are read with Python's csv module and the columns are typed by hand in SQL, so nothing
here depends on the app's own readers. Counts are compared with truth.json and with a recount.
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pytest
from python_calamine import CalamineWorkbook

from app import profile

CASE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
TRUTH = json.loads((CASE / "truth.json").read_text())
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


def read_csv(name: str) -> tuple[list[str], list[list[str]]]:
    with open(CASE / name, newline="", encoding="utf-8") as handle:
        header, *rows = list(csv.reader(handle))
    return header, rows


def load(con: duckdb.DuckDBPyConnection, table: str, header: list[str], rows: list[list]) -> None:
    """Every cell as text (an empty cell as a blank), plus the hidden row id and order."""
    names = ", ".join(f'"{name}" VARCHAR' for name in header)
    con.execute(f'CREATE TABLE "{table}" ({names}, __rid VARCHAR, __ord BIGINT)')

    def literal(cell) -> str:
        return "NULL" if cell == "" else "'" + str(cell).replace("'", "''") + "'"

    for start in range(0, len(rows), 2000):  # as literals: thousands of rows go in far faster than as parameters
        values = ", ".join(
            f"({', '.join(map(literal, row))}, '{number}', {number})"
            for number, row in enumerate(rows[start : start + 2000], start=start + 1)
        )
        con.execute(f'INSERT INTO "{table}" VALUES {values}')


def day(column: str) -> str:
    """Reno writes m/d/yyyy, everyone else yyyy-mm-dd."""
    return (
        f"CAST(coalesce(try_strptime({column}, '%Y-%m-%d'), try_strptime({column}, '%m/%d/%Y')) AS DATE) AS {column}"
    )


def columns_of(con: duckdb.DuckDBPyConnection, table: str) -> list[dict]:
    described = con.execute(f'DESCRIBE "{table}"').fetchall()
    return [{"name": row[0], "type": row[1]} for row in described if not row[0].startswith("__")]


@pytest.fixture(scope="module")
def con() -> duckdb.DuckDBPyConnection:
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
    load(con, "shipments_raw", *read_csv("shipments.csv"))
    con.execute(
        f"""CREATE TABLE shipments AS SELECT shipment_id, order_id, {day('ship_date')}, {day('promised_date')},
            {day('delivered_date')}, origin_dc, dest_region, carrier, service_level, product_family,
            TRY_CAST(units AS BIGINT) AS units, TRY_CAST(weight AS DOUBLE) AS weight, weight_uom,
            TRY_CAST(replace(replace(freight_cost, '$', ''), ',', '') AS DOUBLE) AS freight_cost, status, __rid, __ord
            FROM shipments_raw ORDER BY __ord"""
    )
    load(con, "lanes_raw", *read_csv("lanes.csv"))
    con.execute(
        """CREATE TABLE lanes AS SELECT origin_dc, dest_region, CAST(std_transit_days AS BIGINT) AS std_transit_days,
           CAST(cost_per_kg_usd AS DOUBLE) AS cost_per_kg_usd, __rid, __ord FROM lanes_raw ORDER BY __ord"""
    )
    load(con, "dc_daily_raw", *read_csv("dc_daily.csv"))
    con.execute(
        """CREATE TABLE dc_daily AS SELECT dc, CAST("date" AS DATE) AS "date",
           CAST(planned_capacity AS BIGINT) AS planned_capacity, capacity_uom,
           CAST(units_shipped AS BIGINT) AS units_shipped, __rid, __ord FROM dc_daily_raw ORDER BY __ord"""
    )
    sheet = CalamineWorkbook.from_path(str(CASE / "carriers.xlsx")).get_sheet_by_name("Carriers").to_python()
    load(con, "carriers_raw", sheet[3], sheet[4:])  # two title rows and a blank row sit above the header
    con.execute(
        """CREATE TABLE carriers AS SELECT "Carrier Code", "Carrier Name", "Contract Type",
           CAST("On-Time Target" AS DOUBLE) AS "On-Time Target",
           CAST("Penalty per Late Shipment" AS DOUBLE) AS "Penalty per Late Shipment", __rid, __ord
           FROM carriers_raw ORDER BY __ord"""
    )
    return con


@pytest.fixture(scope="module")
def shipments(con) -> tuple[list[dict], dict]:
    columns = columns_of(con, "shipments")
    return columns, profile.profile_table(con.cursor(), "shipments", columns)


def named(result: dict) -> dict[str, dict]:
    return {column["name"]: column for column in result["columns"]}


def test_shipments_roles(con, shipments):
    columns, result = shipments
    roles = profile.roles(con.cursor(), "shipments", columns, result)
    assert roles == profile.roles(con.cursor(), "shipments", columns)
    assert roles["shipment_id"] == "id"
    assert [roles[name] for name in ("carrier", "origin_dc", "status")] == ["dimension"] * 3
    for name in ("dest_region", "service_level", "product_family", "weight_uom"):
        assert roles[name] == "dimension", name
    assert [roles[name] for name in ("units", "weight", "freight_cost")] == ["measure"] * 3
    assert [roles[name] for name in ("ship_date", "promised_date", "delivered_date")] == ["time"] * 3
    assert roles["order_id"] == "text"  # two shipments per order: neither a row id nor a short list


def test_shipments_counts_match_the_truth_file(shipments):
    _, result = shipments
    facts = TRUTH["files"]["shipments.csv"]
    found = named(result)
    assert result["rows"] == facts["rows_in_file"] == 24070
    assert found["shipment_id"]["distinct"] == facts["true_shipments"]
    assert found["shipment_id"]["unique"] is False
    assert found["units"]["negatives"] == facts["negative_units_rows"]
    assert found["units"]["max"] == 4000  # the fat-finger row
    assert (found["ship_date"]["min"], found["ship_date"]["max"]) == (TRUTH["period"]["start"], TRUTH["period"]["end"])


def test_shipments_text_columns_match_a_recount_of_the_file(shipments):
    _, result = shipments
    header, rows = read_csv("shipments.csv")
    found = named(result)
    text_columns = ("shipment_id", "order_id", "origin_dc", "dest_region", "carrier", "service_level", "weight_uom")
    for name in (*text_columns, "status"):
        cells = [row[header.index(name)] for row in rows]
        counts = Counter(cell for cell in cells if cell.strip())
        ranked = sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:8]
        column = found[name]
        assert column["blank"] == sum(1 for cell in cells if not cell.strip()), name
        assert column["distinct"] == len(counts), name
        assert column["top"] == [{"value": value, "n": n} for value, n in ranked], name
        assert (column["min_len"], column["max_len"]) == (min(map(len, counts)), max(map(len, counts))), name
    assert found["carrier"]["distinct"] == 9  # four carriers, the courier and four misspellings
    assert {"value": "Kestrel Logistics ", "n": 127} in found["carrier"]["top"]  # the trailing space is kept
    assert {item["value"] for item in found["status"]["top"]} >= {"Delivered", "DELIVERED", "delivered ", "Cancelled"}


def test_shipments_numbers_and_dates_match_a_recount_of_the_file(shipments):
    _, result = shipments
    header, rows = read_csv("shipments.csv")
    found = named(result)

    units = [int(row[header.index("units")]) for row in rows]
    assert (found["units"]["min"], found["units"]["max"]) == (min(units), max(units))
    assert found["units"]["mean"] == pytest.approx(sum(units) / len(units), rel=1e-12)
    assert found["units"]["top"][0] == {"value": 1, "n": units.count(1)}
    assert found["units"]["distinct"] == len(set(units))

    costs = [row[header.index("freight_cost")] for row in rows]
    amounts = [float(cost.replace("$", "").replace(",", "")) for cost in costs if cost != "N/A"]
    assert found["freight_cost"]["blank"] == costs.count("N/A") > 0
    assert (found["freight_cost"]["min"], found["freight_cost"]["max"]) == (min(amounts), max(amounts))
    assert found["freight_cost"]["mean"] == pytest.approx(sum(amounts) / len(amounts), rel=1e-9)

    delivered = [row[header.index("delivered_date")] for row in rows]
    assert found["delivered_date"]["blank"] == delivered.count("") > 0

    for name in ("units", "weight", "freight_cost", "ship_date", "promised_date", "delivered_date"):
        column = found[name]
        assert sum(bar["n"] for bar in column["hist"]) == result["rows"] - column["blank"], name
        assert len(column["hist"]) <= (12 if column["family"] != "date" else 24), name
    assert found["units"]["hist"][-1]["n"] == 1 and found["units"]["hist"][-1]["hi"] > 4000  # 4000 sits alone, far out
    weeks = found["ship_date"]["hist"]
    assert [bar["lo"] for bar in weeks] == [(date(2026, 2, 2) + timedelta(weeks=week)).isoformat() for week in range(8)]
    assert all(date.fromisoformat(bar["lo"]).weekday() == 0 for bar in weeks)


def test_shipments_one_row_is_almost_one_shipment(con, shipments):
    columns, result = shipments
    facts = TRUTH["files"]["shipments.csv"]
    found = profile.grain(con.cursor(), "shipments", columns, result)
    assert found["keys"] == ["shipment_id"]
    assert found["repeats"] == facts["stale_in_transit_copies"] == 18
    assert found["exact_copies"] == facts["exact_duplicate_rows"] == 36
    assert found["sentence"] == "shipment_id almost identifies a row: 18 values repeat, plus 36 exact copies."
    assert found == profile.grain(con.cursor(), "shipments", columns)

    con.execute("CREATE OR REPLACE TABLE shipments_once AS SELECT DISTINCT * EXCLUDE (__rid, __ord) FROM shipments")
    once = profile.grain(con.cursor(), "shipments_once", columns)
    assert once["sentence"] == "shipment_id almost identifies a row: 18 values repeat."
    assert (once["keys"], once["repeats"], once["exact_copies"]) == (["shipment_id"], 18, 0)

    con.execute(
        """CREATE OR REPLACE TABLE shipments_clean AS SELECT * FROM shipments_once
           QUALIFY count(*) OVER (PARTITION BY shipment_id) = 1 OR status <> 'In Transit'"""
    )
    clean = profile.grain(con.cursor(), "shipments_clean", columns)
    assert clean == {"keys": ["shipment_id"], "sentence": "One row = one shipment_id.", "repeats": 0, "exact_copies": 0}
    assert con.execute("SELECT count(*) FROM shipments_clean").fetchone()[0] == facts["true_shipments"]


def test_lanes_one_row_is_almost_one_lane(con):
    columns = columns_of(con, "lanes")
    found = profile.grain(con.cursor(), "lanes", columns)
    assert found["keys"] == ["origin_dc", "dest_region"]
    assert found["sentence"] == "origin_dc + dest_region almost identifies a row: 1 combination repeats."
    assert (found["repeats"], found["exact_copies"]) == (1, 0)  # Memphis TN -> US East is listed twice
    roles = profile.roles(con.cursor(), "lanes", columns)
    assert roles == {
        "origin_dc": "dimension",
        "dest_region": "dimension",
        "std_transit_days": "measure",
        "cost_per_kg_usd": "measure",
    }


def test_dc_daily_one_row_is_one_dc_and_date_once_the_total_row_is_gone(con):
    columns = columns_of(con, "dc_daily")
    with_total = profile.grain(con.cursor(), "dc_daily", columns)
    assert with_total["keys"] == ["dc", "date"]  # the TOTAL row has a blank date, which is one more value

    con.execute("CREATE OR REPLACE TABLE dc_daily_clean AS SELECT * FROM dc_daily WHERE dc <> 'TOTAL'")
    result = profile.profile_table(con.cursor(), "dc_daily_clean", columns)
    found = profile.grain(con.cursor(), "dc_daily_clean", columns, result)
    assert found == {"keys": ["dc", "date"], "sentence": "One row = one dc + date.", "repeats": 0, "exact_copies": 0}
    assert result["rows"] == 224 == 4 * 56
    assert profile.roles(con.cursor(), "dc_daily_clean", columns, result) == {
        "dc": "dimension",
        "date": "time",
        "planned_capacity": "measure",
        "capacity_uom": "dimension",
        "units_shipped": "measure",
    }
    filtered = profile.profile_table(con.cursor(), "dc_daily", columns, "\"dc\" <> 'TOTAL'")
    assert filtered == result


def test_carriers_one_row_is_one_carrier_code(con):
    columns = columns_of(con, "carriers")
    result = profile.profile_table(con.cursor(), "carriers", columns)
    assert result["rows"] == 4
    found = profile.grain(con.cursor(), "carriers", columns, result)
    assert found["sentence"] == "One row = one Carrier Code."
    assert (found["keys"], found["repeats"], found["exact_copies"]) == (["Carrier Code"], 0, 0)
    roles = profile.roles(con.cursor(), "carriers", columns, result)
    assert roles["Carrier Code"] == "id"
    assert (roles["On-Time Target"], roles["Penalty per Late Shipment"]) == ("measure", "measure")
    assert named(result)["Penalty per Late Shipment"]["top"] == [{"value": 12.5, "n": 4}]


def test_ranges_and_value_lists_on_shipments(con):
    cur = con.cursor()
    assert profile.bins(cur, "shipments", "units") == [2, 3, 6, 12]
    assert profile.bins(cur, "shipments", "weight") == [1.2, 2.5, 5.0, 10.0]
    assert profile.bins(cur, "shipments", "freight_cost") == [6.0, 8.0, 10.0, 20.0]
    carriers = profile.column_values(cur, "shipments", "carrier")
    assert (carriers["distinct"], carriers["blank"]) == (9, 0)
    assert carriers["values"][0] == {"value": "Summit Parcel", "n": 8882}
    assert sum(item["n"] for item in carriers["values"]) == 24070
    kestrel = profile.column_values(cur, "shipments", "carrier", search="kestrel")
    assert [item["value"] for item in kestrel["values"]] == [
        "Kestrel Logistics",
        "KESTREL LOGISTICS",
        "Kestrel Logistics ",
        "Kestrel Logisitcs",
    ]
    in_transit = profile.column_values(cur, "shipments", "delivered_date", where_sql="\"status\" = 'In Transit'")
    assert in_transit == {"values": [], "distinct": 0, "blank": 168}


def test_every_sentence_is_plain_english(con):
    sentences = [
        profile.grain(con.cursor(), table, columns_of(con, table))["sentence"]
        for table in ("shipments", "lanes", "dc_daily", "carriers")
    ]
    for sentence in sentences:
        assert sentence.endswith(".") and not any(word in sentence.lower() for word in BANNED), sentence


def test_widths_fit_names_and_usual_values(shipments):
    _, result = shipments
    widths = profile.widths(result)
    assert list(widths) == [column["name"] for column in result["columns"]]
    assert widths["shipment_id"] == len("shipment_id")  # values are 8 characters, the name is longer
    assert widths["carrier"] == 17  # "Kestrel Logistics"; the rare 18-character spelling is not usual
    assert widths["ship_date"] == 10
    assert widths["units"] == len("-4,000")  # room for the sign and the thousands separator
    assert all(4 <= width <= 60 for width in widths.values())
