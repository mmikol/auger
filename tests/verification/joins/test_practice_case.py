"""app.joins on the practice case (tests/fixtures/late_deliveries): the planted join traps of
truth.json are found, and every number agrees with a count made with Python's csv module.

Traps used here: lanes writes "Reno, NV" where shipments writes "Reno NV"; the Memphis TN ->
US East lane is listed twice; "Local Courier Co" is not in the carrier master; carrier labels
vary in case, trailing space and one typo ("Kestrel Logisitcs").
"""

from __future__ import annotations

import csv
import json
from collections import Counter
from pathlib import Path

import duckdb
import pytest
from python_calamine import CalamineWorkbook

from app import joins
from app.filters import compile_filter
from app.sqlutil import family, lit, qi

CASE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
LANE_KEY = [{"left": "origin_dc", "right": "origin_dc"}, {"left": "dest_region", "right": "dest_region"}]
CARRIER_KEY = [{"left": "carrier", "right": "Carrier Name"}]

def four(by_how: dict) -> dict:
    """The row counts of the four ways of joining these tests are about (the others: tests/verification/parity)."""
    return {how: by_how[how] for how in ("left", "inner", "full", "left_only")}



def read_csv(name):
    with open(CASE / name, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


SHIPMENTS, LANES = read_csv("shipments.csv"), read_csv("lanes.csv")


def side(cur, name):
    described = cur.execute(f"DESCRIBE {qi(name)}").fetchall()
    return {"name": name, "table": qi(name), "columns": [{"name": r[0], "type": r[1]} for r in described if not r[0].startswith("__")]}


@pytest.fixture(scope="module")
def practice():
    """The four practice tables, typed the way the app types them at import (numbers as numbers)."""
    con = duckdb.connect(
        ":memory:",
        config={
            "threads": 2,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "ieee_floating_point_ops": False,
        },
    )
    con.execute("SET GLOBAL TimeZone = 'UTC'")
    cur = con.cursor()
    hidden = "CAST(row_number() OVER () AS VARCHAR) AS __rid, row_number() OVER () AS __ord"

    def raw(name, columns):
        kinds = ", ".join(f"{lit(column)}: 'VARCHAR'" for column in columns)
        path = lit(str(CASE / name))
        return f"read_csv({path}, auto_detect=false, header=true, delim=',', quote='\"', escape='\"', columns={{{kinds}}})"

    cur.execute(
        f"""CREATE TABLE shipments AS SELECT * REPLACE (TRY_CAST(units AS BIGINT) AS units, TRY_CAST(weight AS DOUBLE) AS weight),
            {hidden} FROM {raw('shipments.csv', SHIPMENTS[0])}"""
    )
    cur.execute(
        f"""CREATE TABLE lanes AS SELECT * REPLACE (CAST(std_transit_days AS BIGINT) AS std_transit_days,
            CAST(cost_per_kg_usd AS DOUBLE) AS cost_per_kg_usd), {hidden} FROM {raw('lanes.csv', LANES[0])}"""
    )
    sheet = CalamineWorkbook.from_path(str(CASE / "carriers.xlsx")).get_sheet_by_name("Carriers").to_python()
    head = next(i for i, row in enumerate(sheet) if "Carrier Name" in row)  # two title rows and a blank row come first
    cur.execute(
        'CREATE TABLE carriers ("Carrier Code" VARCHAR, "Carrier Name" VARCHAR, "Contract Type" VARCHAR, '
        '"On-Time Target" DOUBLE, "Penalty per Late Shipment" DOUBLE, __rid VARCHAR, __ord BIGINT)'
    )
    cur.executemany("INSERT INTO carriers VALUES (?, ?, ?, ?, ?, ?, ?)", [[*row, str(i), i] for i, row in enumerate(sheet[head + 1 :], 1)])
    try:
        yield cur, {name: side(cur, name) for name in ("shipments", "lanes", "carriers")}
    finally:
        con.close()


def shown(cur, table, model):
    columns = [{**column, "family": family(column["type"])} for column in table["columns"]]
    return cur.execute(f"SELECT count(*) FROM {table['table']} WHERE {compile_filter(model, columns, table['name'])}").fetchone()[0]


def test_the_traps_are_the_ones_truth_json_lists():
    truth = json.loads((CASE / "truth.json").read_text(encoding="utf-8"))
    assert truth["files"]["shipments.csv"]["rows_in_file"] == len(SHIPMENTS) == 24070
    traps = " ".join(truth["traps"])
    for planted in ("'Reno, NV' vs 'Reno NV'", "Memphis TN -> US East lane is listed twice", "'Local Courier Co' is not in the carrier master",
                    "carrier label variants (case, trailing space, the typo 'Kestrel Logisitcs')"):
        assert planted in traps


def test_shipments_x_lanes_reports_the_reno_near_miss_and_the_lane_listed_twice(practice):
    cur, tables = practice
    p = joins.preview(cur, tables["shipments"], tables["lanes"], LANE_KEY)

    # the same numbers, counted from the files with the csv module
    lanes = Counter((row["origin_dc"], row["dest_region"]) for row in LANES)
    keys = Counter((row["origin_dc"], row["dest_region"]) for row in SHIPMENTS)
    matched = sum(n for key, n in keys.items() if key in lanes)
    reno = sum(n for key, n in keys.items() if key[0] == "Reno NV")
    memphis_east = keys[("Memphis TN", "US East")]
    assert (len(SHIPMENTS), reno, memphis_east, lanes[("Memphis TN", "US East")]) == (24070, 7287, 2192, 2)

    assert p["left"]["rows"] == len(SHIPMENTS) and p["right"]["rows"] == len(LANES) == 21
    assert (p["left"]["matched_rows"], p["left"]["unmatched_rows"]) == (matched, reno)
    assert p["left"]["key_blank"] == 0 and p["left"]["key_distinct"] == len(keys) == 20
    assert p["right"]["key_distinct"] == len(lanes) == 20 and p["right"]["key_unique"] is False
    assert p["relationship"] == "many-to-many"

    # trap 1: "Reno NV" in shipments, "Reno, NV" in lanes
    assert p["left"]["unmatched_keys"] == 5
    assert [(u["key"], u["rows"], u["closest"]) for u in p["left"]["unmatched"]] == [
        (["Reno NV", region], keys[("Reno NV", region)], ["Reno, NV", region])
        for region in sorted({k[1] for k in keys}, key=lambda region: -keys[("Reno NV", region)])
    ]
    first = p["left"]["unmatched"][0]
    assert first["closeness"] == "loose" and first["offer"] == 'Treat "Reno NV" and "Reno, NV" as the same'
    assert first["fixes"][0] == {
        "side": "left", "label": 'Change "Reno NV" to "Reno, NV" in shipments',
        "steps": [{"op": "map_values", "params": {"col": "origin_dc", "map": {"Reno NV": "Reno, NV"}}}]}
    assert first["fixes"][1]["steps"] == [{"op": "map_values", "params": {"col": "origin_dc", "map": {"Reno, NV": "Reno NV"}}}]
    assert shown(cur, tables["shipments"], first["show"]) == first["rows"]
    assert p["match_gain"] == reno
    assert {"level": "info", "message": (
        '7,287 more shipments rows match ignoring capitals, spaces and punctuation ("Reno NV" and "Reno, NV").'
    )} in p["warnings"]
    assert [u["key"][0] for u in p["right"]["unmatched"]] == ["Reno, NV"] * 5  # the five lanes nothing uses

    # trap 2: the lane listed twice multiplies the Memphis TN -> US East shipments
    assert p["result_rows"] == len(SHIPMENTS) + memphis_east == 26262
    assert four(p["result_rows_by_how"]) == {
        "left": len(SHIPMENTS) + memphis_east, "inner": matched + memphis_east,
        "full": len(SHIPMENTS) + memphis_east + 5, "left_only": reno}
    assert p["right"]["repeats"] == [{
        "key": ["Memphis TN", "US East"], "rows": 2, "matched": True,
        "show": {"all": [{"col": "origin_dc", "op": "=", "value": "Memphis TN"}, {"col": "dest_region", "op": "=", "value": "US East"}]}}]
    assert p["warnings"][0] == {"level": "warn", "message": (
        "lanes has 2 rows for Memphis TN + US East: 2,192 more rows than shipments. Totals double-count.")}

    # the totals guard: units are counted twice for those shipments
    units = sum(int(row["units"]) for row in SHIPMENTS)
    doubled = sum(int(row["units"]) for row in SHIPMENTS if (row["origin_dc"], row["dest_region"]) == ("Memphis TN", "US East"))
    totals = {(t["side"], t["column"]): (t["before"], t["after"]) for t in p["totals"]}
    assert totals[("left", "units")] == (units, units + doubled) == (202708, 220999)
    weight = sum(float(row["weight"]) for row in SHIPMENTS)
    assert totals[("left", "weight")][0] == pytest.approx(weight) and totals[("left", "weight")][1] > weight
    assert p["warnings"][1]["level"] == "warn" and p["warnings"][1]["message"].startswith("shipments totals change: ")
    assert "units 202,708 → 220,999 (9% more)" in p["warnings"][1]["message"]

    # and the way out
    fix = p["fix"]
    assert fix["label"] == "Add up lanes per origin_dc + dest_region"
    assert fix["group"]["by"] == [{"col": "origin_dc"}, {"col": "dest_region"}]
    assert fix["instead"]["step"] == {"op": "dedupe", "params": {"keys": ["origin_dc", "dest_region"], "keep": "first"}}


def test_shipments_x_lanes_with_loose_matching_and_the_lane_fixed(practice):
    cur, tables = practice
    loose = joins.preview(cur, tables["shipments"], tables["lanes"], LANE_KEY, "left", "loose")
    assert loose["left"]["unmatched_rows"] == 0 and loose["left"]["unmatched"] == [] and loose["match_gain"] == 0
    assert loose["result_rows"] == 26262  # Reno matches now; the lane listed twice still multiplies
    cur.execute("CREATE OR REPLACE TABLE lanes_once AS SELECT * FROM lanes QUALIFY row_number() OVER (PARTITION BY origin_dc, dest_region ORDER BY __ord) = 1")
    once = joins.preview(cur, tables["shipments"], side(cur, "lanes_once"), LANE_KEY, "left", "loose")
    assert once["relationship"] == "many-to-one" and once["result_rows"] == 24070 and once["fix"] is None
    assert [t for t in once["totals"] if t["side"] == "left"] == []
    assert [w for w in once["warnings"] if w["level"] == "warn"] == []


def test_shipments_x_carriers_reports_the_courier_and_the_spelling_variants(practice):
    cur, tables = practice
    p = joins.preview(cur, tables["shipments"], tables["carriers"], CARRIER_KEY)
    labels = Counter(row["carrier"] for row in SHIPMENTS)
    master = {"Kestrel Logistics", "Summit Parcel", "BlueLine Express", "Ironwood Freight"}
    strays = {label: n for label, n in labels.items() if label not in master}
    assert strays == {"Summit parcel": 288, "Local Courier Co": 217, "KESTREL LOGISTICS": 214, "Kestrel Logistics ": 127, "Kestrel Logisitcs": 77}

    assert p["relationship"] == "many-to-one" and p["result_rows"] == 24070 and p["fix"] is None
    assert p["left"]["unmatched_rows"] == sum(strays.values()) == 923 and p["left"]["unmatched_keys"] == 5
    assert [(u["key"][0], u["rows"], u["closest"], u.get("closeness")) for u in p["left"]["unmatched"]] == [
        ("Summit parcel", 288, ["Summit Parcel"], "loose"),
        ("Local Courier Co", 217, None, None),  # not in the carrier master, and nothing in it comes close
        ("KESTREL LOGISTICS", 214, ["Kestrel Logistics"], "loose"),
        ("Kestrel Logistics ", 127, ["Kestrel Logistics"], "loose"),
        ("Kestrel Logisitcs", 77, ["Kestrel Logistics"], "spelling"),
    ]
    for entry in p["left"]["unmatched"]:
        assert shown(cur, tables["shipments"], entry["show"]) == entry["rows"]
    typo = p["left"]["unmatched"][4]
    assert typo["fixes"][0]["steps"] == [{"op": "map_values", "params": {"col": "carrier", "map": {"Kestrel Logisitcs": "Kestrel Logistics"}}}]
    assert p["match_gain"] == 288 + 214 + 127  # capitals and the trailing space; not the typo, not the courier
    assert p["right"]["unmatched"] == [] and p["right"]["key_unique"] is True
    assert p["warnings"][0] == {"level": "warn", "message": "923 shipments rows unmatched in carriers (3.8%): carriers columns stay blank."}
    assert [t for t in p["totals"] if t["side"] == "left"] == []  # nothing of shipments is counted twice

    loose = joins.preview(cur, tables["shipments"], tables["carriers"], CARRIER_KEY, "left", "loose")
    assert [(u["key"][0], u["rows"], u["closest"]) for u in loose["left"]["unmatched"]] == [
        ("Local Courier Co", 217, None), ("Kestrel Logisitcs", 77, ["Kestrel Logistics"])]
    kestrel = next(r for r in loose["left"]["repeats"] if r["key"] == ["Kestrel Logistics"])
    assert kestrel["rows"] == labels["Kestrel Logistics"] + 214 + 127
    assert shown(cur, tables["shipments"], kestrel["show"]) == kestrel["rows"]
    assert joins.preview(cur, tables["shipments"], tables["carriers"], CARRIER_KEY, "left_only", "loose")["result_rows"] == 217 + 77


def test_the_keys_of_the_practice_case_are_suggested(practice):
    cur, tables = practice

    def suggested(left, right):
        return joins.suggest(cur, tables[left]["table"], tables[left]["columns"], tables[right]["table"], tables[right]["columns"])

    lanes = suggested("shipments", "lanes")
    assert lanes[0]["pairs"] == [["origin_dc", "origin_dc"], ["dest_region", "dest_region"]]
    assert lanes[0]["score"] == 1.0 and lanes[0]["unique"] == "right"
    assert lanes[0]["why"] == (
        "origin_dc and dest_region together identify a row on the right: 20 pairs in 21 rows.")
    carriers = suggested("shipments", "carriers")
    assert (carriers[0]["left"], carriers[0]["right"]) == ("carrier", "Carrier Name")
    assert carriers[0]["score"] > 0.6  # enough for a suggested join on the canvas
    assert carriers[0]["why"] == "All 4 Carrier Name values are in carrier. Carrier Name: one row per value."
    assert suggested("carriers", "lanes") == [] and suggested("lanes", "carriers") == []
    back = suggested("carriers", "shipments")
    assert (back[0]["left"], back[0]["right"], back[0]["unique"]) == ("Carrier Name", "carrier", "left")
