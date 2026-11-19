"""The practice EDA: the checks find the traps planted in tests/fixtures/late_deliveries.

shipments.csv and dc_daily.csv are read here as text and typed by hand in SQL, the way the app's
import would leave them (no spaces tidied, so the spellings with a trailing space are still
there). Every number a check states is compared with one worked out from the file by Python's
csv module, and with truth.json.
"""

from __future__ import annotations

import csv
import json
import time
from collections import Counter
from pathlib import Path

import pytest

from tests.verification.checks.test_checks_kit import (
    apply_fix,
    condition,
    connect,
    find,
    ids,
    make,
    run,
    scalar,
    shown,
    visible,
    well_formed,
)

SAMPLE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
TRUTH = json.loads((SAMPLE / "truth.json").read_text(encoding="utf-8"))
LB_IN_KG = 0.45359237


def _read(name: str) -> tuple[list[str], list[list[str]]]:
    with open(SAMPLE / name, newline="", encoding="utf-8") as handle:
        header, *rows = csv.reader(handle)
    return header, rows


HEADER, ROWS = _read("shipments.csv")
AT = {name: index for index, name in enumerate(HEADER)}


def _raw(cur, name: str, width: int) -> None:
    """The file as text: c1..cN and the line number in the file as the row id (the header is line 1)."""
    path = str(SAMPLE / f"{name}.csv").replace("'", "''")
    kinds = ", ".join(f"'c{i}': 'VARCHAR'" for i in range(1, width + 1))
    cur.execute(
        f"CREATE TABLE raw_{name} AS SELECT * EXCLUDE (n), CAST(n AS BIGINT) AS __rid FROM ("
        f"SELECT *, row_number() OVER () AS n FROM read_csv('{path}', auto_detect=false, header=false, "
        f"all_varchar=true, delim=',', quote='\"', escape='\"', null_padding=true, columns={{{kinds}}})) WHERE n > 1"
    )


def _day(column: str) -> str:
    return (
        f"CASE WHEN {column} LIKE '%/%' THEN CAST(try_strptime({column}, '%m/%d/%Y') AS DATE) "
        f"ELSE CAST(try_strptime({column}, '%Y-%m-%d') AS DATE) END"
    )


@pytest.fixture(scope="module")
def practice():
    con = connect()
    cur = con.cursor()
    _raw(cur, "shipments", 15)
    cur.execute(
        f"""CREATE TABLE shipments AS SELECT c1 AS shipment_id, c2 AS order_id, {_day('c3')} AS ship_date,
        {_day('c4')} AS promised_date, {_day('c5')} AS delivered_date, c6 AS origin_dc, c7 AS dest_region,
        c8 AS carrier, c9 AS service_level, c10 AS product_family, TRY_CAST(c11 AS BIGINT) AS units,
        TRY_CAST(c12 AS DOUBLE) AS weight, c13 AS weight_uom,
        TRY_CAST(replace(replace(c14, '$', ''), ',', '') AS DOUBLE) AS freight_cost, c15 AS status,
        CAST(__rid AS VARCHAR) AS __rid, __rid AS __ord FROM raw_shipments ORDER BY __rid"""
    )
    _raw(cur, "dc_daily", 5)
    cur.execute(
        """CREATE TABLE dc_daily AS SELECT c1 AS dc, CAST(try_strptime(c2, '%Y-%m-%d') AS DATE) AS date,
        TRY_CAST(c3 AS BIGINT) AS planned_capacity, c4 AS capacity_uom, TRY_CAST(c5 AS BIGINT) AS units_shipped,
        CAST(__rid AS VARCHAR) AS __rid, __rid AS __ord FROM raw_dc_daily ORDER BY __rid"""
    )
    yield cur
    con.close()


@pytest.fixture(scope="module")
def found(practice):
    """The checks on the two tables as loaded: {"shipments": result, "dc_daily": result}."""
    names = {name: f"c{i}" for i, name in enumerate(HEADER, 1)}
    return {
        "shipments": run(practice, "shipments", raw={"table": "raw_shipments", "columns": names}),
        "dc_daily": run(practice, "dc_daily"),
    }


@pytest.fixture
def copy(practice):
    """A copy of one of the tables that a test may change: copy("shipments") -> the copy's name."""

    def make(name: str) -> str:
        practice.execute(f"CREATE OR REPLACE TABLE {name}_copy AS SELECT * FROM {name} ORDER BY __ord")
        return f"{name}_copy"

    return make


def _units(rows) -> int:
    return sum(abs(int(row[AT["units"]])) for row in rows)


def test_the_file_is_the_one_truth_json_describes(practice):
    assert len(ROWS) == TRUTH["files"]["shipments.csv"]["rows_in_file"] == scalar(practice, "SELECT count(*) FROM shipments")
    assert scalar(practice, "SELECT count(*) FROM shipments WHERE units IS NULL OR weight IS NULL OR ship_date IS NULL") == 0


def test_36_exact_copies(practice, found, copy):
    tally = Counter(tuple(row) for row in ROWS)
    extra = [row for row, times in tally.items() for _ in range(times - 1)]
    check = find(found["shipments"], "exact_copies")
    assert check["level"] == "red"
    assert check["rows"] == len(extra) == TRUTH["files"]["shipments.csv"]["exact_duplicate_rows"] == 36
    assert check["impact"]["measure"] == "units"
    assert check["impact"]["share"] == pytest.approx(_units(extra) / _units(ROWS), abs=1e-6)
    assert check["says"].startswith(f"Adds {_units(extra):,} to units (")
    assert shown(practice, "shipments", check) == sum(times for times in tally.values() if times > 1) == 72
    table = copy("shipments")
    assert check["fixes"][0]["step"] == {"op": "dedupe", "params": {"keys": None, "keep": "first"}}
    apply_fix(practice, table, check)
    assert scalar(practice, f"SELECT count(*) FROM {table}") == len(tally)
    assert "exact_copies" not in ids(run(practice, table))


def test_18_shipment_ids_repeat_with_a_stale_copy(practice, found, copy):
    versions = Counter(row[0] for row in {tuple(row) for row in ROWS})
    stale = TRUTH["files"]["shipments.csv"]["stale_in_transit_copies"]
    grain = found["shipments"]["grain"]
    assert grain["keys"] == ["shipment_id"] and grain["repeats"] == 36 + stale == 54
    assert grain["sentence"] == "One row = one shipment_id, but 54 of them repeat"
    check = find(found["shipments"], "repeated_key:shipment_id")
    assert check["level"] == "amber" and check["columns"] == ["shipment_id"]
    assert check["rows"] == stale == sum(1 for times in versions.values() if times > 1) == 18
    assert check["title"] == "18 shipment_id values repeat"
    assert check["says"] == "Rows differ in delivered_date and status"
    assert shown(practice, "shipments", check) == 36  # both versions of each of the 18
    keep_last = check["fixes"][0]
    assert keep_last["step"] == {"op": "dedupe", "params": {"keys": ["shipment_id"], "keep": "last"}}
    table = copy("shipments")
    apply_fix(practice, table, check)
    assert scalar(practice, f"SELECT count(*) FROM {table}") == TRUTH["files"]["shipments.csv"]["true_shipments"] == 24016
    repeated = [name for name, times in versions.items() if times > 1]
    kept = practice.execute(
        f"SELECT DISTINCT trim(lower(status)) FROM {table} WHERE shipment_id IN ({', '.join('?' * len(repeated))})",
        repeated,
    ).fetchall()
    assert kept == [("delivered",)], "the stale In Transit copies are the ones that go"
    after = run(practice, table)
    assert after["grain"] == {"keys": ["shipment_id"], "sentence": "One row = one shipment_id", "repeats": 0}
    assert not ids(after, "repeated_key") and not ids(after, "exact_copies")


def test_carrier_spellings_and_the_typo(practice, found, copy):
    carriers = Counter(row[AT["carrier"]] for row in ROWS)
    same = find(found["shipments"], "spellings:carrier")
    mapping = same["fixes"][-1]["step"]["params"]["map"]
    assert same["fixes"][-1]["step"]["op"] == "map_values" and same["level"] == "amber"
    assert mapping == {
        "Summit parcel": "Summit Parcel",
        "KESTREL LOGISTICS": "Kestrel Logistics",
        "Kestrel Logistics ": "Kestrel Logistics",
    }
    assert same["rows"] == sum(carriers[spelling] for spelling in mapping) == 288 + 214 + 127
    assert shown(practice, "shipments", same) == same["rows"]
    typo = find(found["shipments"], "spellings:carrier:close")
    assert typo["fixes"][0]["step"] == {
        "op": "map_values",
        "params": {"col": "carrier", "map": {"Kestrel Logisitcs": "Kestrel Logistics"}},
    }
    assert typo["rows"] == carriers["Kestrel Logisitcs"] == 77
    assert typo["title"] == 'carrier: "Kestrel Logisitcs" is probably "Kestrel Logistics"' and typo["says"] == "77 rows vs 4,276"
    assert "Kestrel Logisitcs" not in mapping, "a typo is never merged silently with the plain spellings"
    table = copy("shipments")
    apply_fix(practice, table, same, -1)
    apply_fix(practice, table, typo)
    left = dict(practice.execute(f"SELECT carrier, count(*) FROM {table} GROUP BY 1").fetchall())
    assert left == {
        "Summit Parcel": 8882 + 288,
        "BlueLine Express": 6252,
        "Ironwood Freight": 4078,
        "Kestrel Logistics": 3935 + 214 + 127 + 77,
        "Local Courier Co": 217,
    }
    assert not [ident for ident in ids(run(practice, table), "spellings") if "carrier" in ident]


def test_status_spellings(practice, found, copy):
    statuses = Counter(row[AT["status"]] for row in ROWS)
    check = find(found["shipments"], "spellings:status")
    mapping = check["fixes"][-1]["step"]["params"]["map"]
    assert mapping == {"delivered ": "Delivered", "DELIVERED": "Delivered"}
    assert check["rows"] == statuses["delivered "] + statuses["DELIVERED"] == 904
    assert '"Delivered" 22,624' in check["says"]
    table = copy("shipments")
    apply_fix(practice, table, check, -1)
    assert scalar(practice, f"SELECT count(DISTINCT status) FROM {table}") == 3
    assert "spellings:status" not in ids(run(practice, table))


def test_weight_is_in_lb_for_columbus(practice, found, copy):
    lb = [row for row in ROWS if row[AT["weight_uom"]] == "lb"]
    kg = [row for row in ROWS if row[AT["weight_uom"]] == "kg"]
    assert {row[AT["origin_dc"]] for row in lb} == {"Columbus OH"}
    check = find(found["shipments"], "mixed_units:weight_uom")
    assert check["level"] == "red" and check["columns"] == ["weight", "weight_uom"]
    assert check["rows"] == len(lb) == 5272 and shown(practice, "shipments", check) == 5272
    assert check["says"] == "kg 18,798 rows and lb 5,272 rows"
    assert check["explained_by"] == {
        "col": "origin_dc",
        "values": ["Columbus OH"],
        "text": "all origin_dc = Columbus OH",
    }
    lb_as_kg = sum(float(row[AT["weight"]]) for row in lb) * LB_IN_KG
    total = lb_as_kg + sum(float(row[AT["weight"]]) for row in kg)
    assert check["impact"]["measure"] == "weight"
    assert check["impact"]["share"] == pytest.approx(lb_as_kg / total, abs=1e-6)
    fix = check["fixes"][0]
    assert fix["label"] == "Convert lb to kg" and not fix["open_form"]
    assert fix["assumption"] == "Converted weight from lb to kg (x 0.4536) for origin_dc = Columbus OH"
    assert fix["step"] == {
        "op": "update",
        "params": {
            "set": [{"col": "weight", "expr": '"weight" * 0.45359237'}, {"col": "weight_uom", "expr": "'kg'"}],
            "where": {"col": "weight_uom", "op": "in", "value": ["lb"]},
        },
    }
    table = copy("shipments")
    apply_fix(practice, table, check)
    assert scalar(practice, f"SELECT sum(weight) FROM {table}") == pytest.approx(total, rel=1e-9)
    assert scalar(practice, f"SELECT count(DISTINCT weight_uom) FROM {table}") == 1
    assert not ids(run(practice, table), "mixed_units")


def test_the_4000_units_value(practice, found, copy):
    check = find(found["shipments"], "far_out:units")
    assert check["level"] == "amber" and check["rows"] == 1 and check["examples"] == ["4,000"]
    assert check["says"] == "1 row above (4,000), the rest 40 or less"
    assert check["impact"]["share"] == pytest.approx(4000 / _units(ROWS), abs=1e-6)
    wanted = TRUTH["files"]["shipments.csv"]["fat_finger_units_row_shipment_id"]
    rows = practice.execute(
        f"SELECT shipment_id, units FROM shipments WHERE {condition(check['show'], visible(practice, 'shipments'))}"
    ).fetchall()
    assert rows == [(wanted, 4000)]
    table = copy("shipments")
    apply_fix(practice, table, check)
    assert scalar(practice, f"SELECT max(units) FROM {table}") == 40
    assert "far_out:units" not in ids(run(practice, table))


def test_5_negative_units(practice, found, copy):
    negative = [int(row[AT["units"]]) for row in ROWS if int(row[AT["units"]]) < 0]
    check = find(found["shipments"], "negatives:units")
    assert check["rows"] == len(negative) == TRUTH["files"]["shipments.csv"]["negative_units_rows"] == 5
    assert check["says"].startswith(f"{sum(negative)} in all, ") and shown(practice, "shipments", check) == 5
    assert check["impact"]["share"] == pytest.approx(-sum(negative) / _units(ROWS), abs=1e-6)
    table = copy("shipments")
    apply_fix(practice, table, check)
    assert scalar(practice, f"SELECT min(units) FROM {table}") == 1
    assert "negatives:units" not in ids(run(practice, table))


def test_cancelled_rows_are_out_of_scope(practice, found, copy):
    cancelled = [row for row in ROWS if row[AT["status"]] == "Cancelled"]
    check = find(found["shipments"], "out_of_scope:status")
    assert check["level"] == "amber" and check["rows"] == len(cancelled) == 374
    assert check["title"] == 'status = "Cancelled" may be out of scope' and check["says"].startswith("374 rows, ")
    assert check["impact"]["share"] == pytest.approx(_units(cancelled) / _units(ROWS), abs=1e-6)
    assert shown(practice, "shipments", check) == 374
    table = copy("shipments")
    apply_fix(practice, table, check)
    assert scalar(practice, f"SELECT count(*) FROM {table}") == len(ROWS) - 374
    assert "out_of_scope:status" not in ids(run(practice, table))


def test_blank_delivered_date_is_explained_by_status(practice, found):
    blank = [row for row in ROWS if not row[AT["delivered_date"]].strip()]
    assert {row[AT["status"]] for row in blank} == {"Cancelled", "In Transit"}
    check = find(found["shipments"], "blanks:delivered_date")
    assert check["level"] == "amber" and check["rows"] == len(blank) == 542
    assert check["explained_by"]["col"] == "status"
    assert sorted(check["explained_by"]["values"]) == ["Cancelled", "In Transit"]
    assert check["explained_by"]["text"] == "all status = Cancelled or In Transit"
    assert check["impact"]["share"] == pytest.approx(_units(blank) / _units(ROWS), abs=1e-6)
    assert shown(practice, "shipments", check) == 542


def test_n_a_in_freight_cost_is_a_blank_word_not_a_stray_cell(found):
    assert Counter(row[AT["freight_cost"]] for row in ROWS if not row[AT["freight_cost"]].startswith("$")) == {"N/A": 58}
    assert not ids(found["shipments"], "stray_cells")


def test_dc_daily_capacity_is_in_cartons_for_columbus(practice, found, copy):
    _, rows = _read("dc_daily.csv")
    cartons = [row for row in rows if row[3] == "cartons (10 units)"]
    assert {row[0] for row in cartons} == {"Columbus OH"}
    check = find(found["dc_daily"], "mixed_units:capacity_uom")
    assert check["level"] == "red" and check["rows"] == len(cartons) == 56
    assert check["columns"] == ["planned_capacity", "capacity_uom"]
    assert check["explained_by"] == {"col": "dc", "values": ["Columbus OH"], "text": "all dc = Columbus OH"}
    fix = check["fixes"][0]
    assert fix["label"] == "Convert cartons (10 units) to units" and not fix["open_form"]
    assert fix["step"]["params"]["set"] == [
        {"col": "planned_capacity", "expr": '"planned_capacity" * 10'},
        {"col": "capacity_uom", "expr": "'units'"},
    ]
    table = copy("dc_daily")
    apply_fix(practice, table, check)
    total_row = next(row for row in rows if row[0] == "TOTAL")
    plain = sum(int(row[2]) * (10 if row in cartons else 1) for row in rows if row[0] != "TOTAL")
    # the file's own total confirms the conversion: it only adds up once the cartons are units
    assert plain == int(total_row[2]) == scalar(practice, f"SELECT sum(planned_capacity) FROM {table} WHERE dc <> 'TOTAL'")
    assert not ids(run(practice, table), "mixed_units")


def test_dc_daily_total_row(practice, found, copy):
    _, rows = _read("dc_daily.csv")
    line = next(number for number, row in enumerate(rows, 2) if row[0] == "TOTAL")
    check = find(found["dc_daily"], "totals_row:dc")
    assert check["level"] == "red" and check["rows"] == 1 and check["title"] == f"Row {line} is a totals row"
    assert check["more"].startswith("Left in, every total doubles.")
    assert check["impact"] == {"measure": "units_shipped", "share": 0.5, "text": "50% of units_shipped"}
    fix = check["fixes"][0]
    assert fix["step"] == {"op": "delete_rows", "params": {"rids": [str(line)]}} and fix["by_row"]
    assert practice.execute(
        "SELECT dc FROM dc_daily WHERE __rid IN (SELECT unnest(?))", [check["show"]["value"]]
    ).fetchall() == [("TOTAL",)]
    table = copy("dc_daily")
    apply_fix(practice, table, check)
    shipped = sum(int(row[4]) for row in rows if row[0] != "TOTAL")
    assert scalar(practice, f"SELECT sum(units_shipped) FROM {table}") == shipped
    after = run(practice, table)
    assert not ids(after, "totals_row") and not ids(after, "far_out")
    assert after["grain"] == {"keys": ["dc", "date"], "sentence": "One row = one dc + date", "repeats": 0}


def test_lanes_lists_one_lane_twice(practice):
    _, rows = _read("lanes.csv")
    twice = [lane for lane, times in Counter((row[0], row[1]) for row in rows).items() if times > 1]
    assert twice == [("Memphis TN", "US East")]
    kinds = {"origin_dc": "VARCHAR", "dest_region": "VARCHAR", "std_transit_days": "BIGINT", "cost_per_kg_usd": "DOUBLE"}
    make(practice, "lanes", kinds, [(row[0], row[1], int(row[2]), float(row[3])) for row in rows])
    result = run(practice, "lanes")
    assert result["grain"] == {
        "keys": ["origin_dc", "dest_region"],
        "sentence": "One row = one origin_dc + dest_region, but 1 of them repeats",
        "repeats": 1,
    }
    check = find(result, "repeated_key:origin_dc+dest_region")
    assert check["level"] == "amber" and check["rows"] == 1 and check["examples"] == ["Memphis TN + US East"]
    assert check["says"] == "Rows differ in cost_per_kg_usd"
    assert check["more"].endswith("A join on origin_dc + dest_region doubles these rows.")
    assert shown(practice, "lanes", check) == 2
    well_formed(practice, "lanes", result)
    apply_fix(practice, "lanes", check)
    assert scalar(practice, "SELECT count(*) FROM lanes") == len(rows) - 1 == 20
    after = run(practice, "lanes")
    assert after["grain"] == {"keys": ["origin_dc", "dest_region"], "sentence": "One row = one origin_dc + dest_region", "repeats": 0}
    assert not ids(after, "repeated_key")


def test_nothing_else_is_called_red_and_every_check_is_well_formed(practice, found):
    assert ids(found["dc_daily"]) == ["totals_row:dc", "mixed_units:capacity_uom"]
    red = [check["id"] for check in found["shipments"]["checks"] if check["level"] == "red"]
    assert red == ["mixed_units:weight_uom", "exact_copies"]
    for name in ("shipments", "dc_daily"):
        well_formed(practice, name, found[name])


def test_the_practice_case_is_checked_in_a_blink(practice):
    started = time.perf_counter()
    run(practice, "shipments")
    run(practice, "dc_daily")
    assert time.perf_counter() - started < 1.0
