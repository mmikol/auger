"""GET C/nodes/{nid}/profile (SPEC 5, 14) on the practice case, as a drop of its files leaves it.

Every number is compared with one worked out from the files by Python's csv module, and with
truth.json where it speaks. The second half is about memory: a profile is remembered per table
and condition, and follows the data when the recipe changes.
"""

from __future__ import annotations

import statistics
from collections import Counter
from datetime import date, datetime

import pytest

from app import engine, nodes, rows
from tests.helpers import add_step, add_table
from tests.verification.rows_api.test_rows_kit import TRUTH, ask, get, keep, post, read_csv, refused, sample, use

HEADER, LINES = read_csv("shipments.csv")
AT = {name: position for position, name in enumerate(HEADER)}
DATES = ("ship_date", "promised_date", "delivered_date")
TIDIED = ("carrier", "status")  # the import removes extra spaces in these two


def _day(text: str) -> date | None:
    if not text:
        return None
    return datetime.strptime(text, "%m/%d/%Y" if "/" in text else "%Y-%m-%d").date()


def _cost(text: str) -> float | None:
    return None if text == "N/A" else float(text.replace("$", "").replace(",", ""))


def column(name: str, lines: list[list[str]] = LINES) -> list:
    """The values of a column as the import types them."""
    cells = [line[AT[name]] for line in lines]
    if name in DATES:
        return [_day(cell) for cell in cells]
    if name == "units":
        return [int(cell) for cell in cells]
    if name == "weight":
        return [float(cell) for cell in cells]
    if name == "freight_cost":
        return [_cost(cell) for cell in cells]
    return [" ".join(cell.split()) if name in TIDIED else cell for cell in cells]


def shown(value):
    return value.isoformat() if isinstance(value, date) else value


def top(values: list, limit: int = 8) -> list[dict]:
    counts = Counter(value for value in values if value not in (None, ""))
    ranked = sorted(counts, key=lambda value: (-counts[value], value))
    return [{"value": shown(value), "n": counts[value]} for value in ranked[:limit]]


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    return keep(tmp_path_factory, sample)


@pytest.fixture
def practice(kept, monkeypatch, client):
    use(kept, monkeypatch)
    return client, kept


def profile_of(practice, table: str, **query) -> dict:
    client, kept = practice
    return get(client, kept.case_id, f"nodes/{kept[table]}/profile", **query)


def by_name(profile: dict) -> dict:
    return {column["name"]: column for column in profile["columns"]}


def test_the_shape_is_the_one_of_the_spec(practice):
    found = profile_of(practice, "shipments")
    assert set(found) == {"rows", "total", "columns", "grain", "widths"}
    assert found["rows"] == found["total"] == len(LINES) == TRUTH["files"]["shipments.csv"]["rows_in_file"]
    assert [item["name"] for item in found["columns"]] == HEADER
    families = {name: "date" for name in DATES} | {"units": "int", "weight": "decimal", "freight_cost": "decimal"}
    for item in found["columns"]:
        family = families.get(item["name"], "text")
        assert item["family"] == family and {"name", "type", "family", "role", "blank", "distinct", "unique", "top", "hist"} <= set(item)
        extra = {
            "text": {"min_len", "max_len"},
            "date": {"min", "max", "span_days"},
            "int": {"min", "max", "mean", "median", "p25", "p75", "zeros", "negatives"},
        }
        assert extra["int" if family == "decimal" else family] <= set(item), item["name"]
        assert len(item["top"]) <= 8 and len(item["hist"]) <= (24 if family == "date" else 12)
        assert item["hist"] == [] if family == "text" else item["hist"]


def test_every_column_counts_what_the_file_holds(practice):
    found = by_name(profile_of(practice, "shipments"))
    for name in HEADER:
        values, item = column(name), found[name]
        filled = [value for value in values if value not in (None, "")]
        assert item["blank"] == len(values) - len(filled), name
        assert item["distinct"] == len(set(filled)) and item["unique"] == (len(set(filled)) == len(filled)), name
        assert item["top"] == top(values), name
        if item["family"] == "text":
            assert (item["min_len"], item["max_len"]) == (min(map(len, filled)), max(map(len, filled))), name
        else:
            assert (item["min"], item["max"]) == (shown(min(filled)), shown(max(filled))), name
            for bar in item["hist"]:
                assert bar["n"] == sum(1 for value in filled if bar["lo"] <= shown(value) < bar["hi"]), (name, bar)
            assert sum(bar["n"] for bar in item["hist"]) == len(filled), name
        if item["family"] == "date":
            assert item["span_days"] == (max(filled) - min(filled)).days
        if item["family"] in ("int", "decimal"):
            quartiles = statistics.quantiles(filled, n=4, method="inclusive")
            assert [item["p25"], item["median"], item["p75"]] == pytest.approx(quartiles), name
            assert item["mean"] == pytest.approx(statistics.fmean(filled)), name
            assert (item["zeros"], item["negatives"]) == (filled.count(0), sum(1 for value in filled if value < 0)), name


def test_the_planted_traps_show_in_the_profile(practice):
    truth = TRUTH["files"]["shipments.csv"]
    found = profile_of(practice, "shipments")
    columns = by_name(found)
    assert columns["shipment_id"]["distinct"] == truth["true_shipments"] and not columns["shipment_id"]["unique"]
    assert (columns["units"]["negatives"], columns["units"]["max"]) == (truth["negative_units_rows"], 4000)
    assert columns["ship_date"]["blank"] == 0  # the m/d/yyyy dates of Reno and the yyyy-mm-dd dates of the rest: all read
    assert (columns["ship_date"]["min"], columns["ship_date"]["max"]) == (TRUTH["period"]["start"], TRUTH["period"]["end"])
    assert columns["freight_cost"]["family"] == "decimal" and columns["freight_cost"]["blank"] == sum(line[AT["freight_cost"]] == "N/A" for line in LINES)
    spellings = {item["value"] for item in columns["carrier"]["top"]}
    assert {"Kestrel Logistics", "KESTREL LOGISTICS", "Kestrel Logisitcs", "Summit parcel", "Local Courier Co"} <= spellings
    assert {item["value"] for item in columns["status"]["top"]} >= {"Delivered", "DELIVERED", "delivered", "Cancelled"}
    assert {item["value"]: item["n"] for item in columns["weight_uom"]["top"]} == dict(Counter(column("weight_uom")))
    grain = found["grain"]
    assert grain["keys"] == ["shipment_id"]
    assert (grain["repeats"], grain["exact_copies"]) == (truth["stale_in_transit_copies"], truth["exact_duplicate_rows"])
    assert grain["sentence"] == "shipment_id almost identifies a row: 18 values repeat, plus 36 exact copies."
    whole = Counter(tuple(line) for line in LINES)
    assert sum(count - 1 for count in whole.values()) == grain["exact_copies"]
    ids = Counter(line[AT["shipment_id"]] for line in whole)
    assert sum(1 for count in ids.values() if count > 1) == grain["repeats"]


def test_roles_grain_and_widths_of_every_table(practice):
    found = profile_of(practice, "shipments")
    roles = {item["name"]: item["role"] for item in found["columns"]}
    assert roles == {
        "shipment_id": "id", "order_id": "text", "ship_date": "time", "promised_date": "time", "delivered_date": "time",
        "origin_dc": "dimension", "dest_region": "dimension", "carrier": "dimension", "service_level": "dimension",
        "product_family": "dimension", "units": "measure", "weight": "measure", "weight_uom": "dimension",
        "freight_cost": "measure", "status": "dimension",
    }  # fmt: skip
    assert set(found["widths"]) == set(HEADER)
    assert all(max(4, len(name)) <= width <= 60 for name, width in found["widths"].items())
    assert found["widths"]["carrier"] == max(map(len, column("carrier")))
    lanes, daily, carriers = (profile_of(practice, name) for name in ("lanes", "dc_daily", "carriers"))
    assert lanes["grain"]["sentence"] == "origin_dc + dest_region almost identifies a row: 1 combination repeats."
    assert daily["grain"] == {"keys": ["dc", "date"], "sentence": "One row = one dc + date.", "repeats": 0, "exact_copies": 0}
    assert carriers["grain"]["sentence"] == "One row = one Carrier Code." and carriers["rows"] == 4
    assert daily["rows"] == len(read_csv("dc_daily.csv")[1]) - 1  # the TOTAL row was removed by the import


def test_a_filtered_profile_describes_the_rows_that_pass(practice):
    model = {"col": "origin_dc", "op": "=", "value": "Reno NV"}
    reno = [line for line in LINES if line[AT["origin_dc"]] == "Reno NV"]
    whole, found = profile_of(practice, "shipments"), profile_of(practice, "shipments", filter=model)
    assert (found["rows"], found["total"]) == (len(reno), len(LINES))
    columns = by_name(found)
    assert columns["carrier"]["top"] == top(column("carrier", reno))
    assert columns["units"]["mean"] == pytest.approx(statistics.fmean(column("units", reno)))
    assert columns["origin_dc"]["distinct"] == 1 and columns["delivered_date"]["blank"] == column("delivered_date", reno).count(None)
    assert found["grain"] == whole["grain"] and found["widths"] == whole["widths"]  # what the table is does not move with a filter
    assert [item["role"] for item in found["columns"]] == [item["role"] for item in whole["columns"]]
    assert columns["origin_dc"]["role"] == "dimension"  # judged on the whole table: one value among the Reno rows


def test_the_search_and_the_post_form_narrow_a_profile_too(practice):
    client, kept = practice
    kestrel = [line for line in LINES if "kestrel" in line[AT["carrier"]].lower()]
    found = profile_of(practice, "shipments", q="KESTREL")
    assert found["rows"] == len(kestrel) and by_name(found)["carrier"]["top"] == top(column("carrier", kestrel))
    model = {"col": "__rid", "op": "in", "value": [str(number) for number in range(2, 5002)]}  # the "Show rows" of a check
    body = post(client, kept.case_id, f"nodes/{kept['shipments']}/profile", {"filter": model, "q": "kestrel"})
    first = [line for line in LINES[:5000] if "kestrel" in line[AT["carrier"]].lower()]
    assert body["rows"] == len(first) and by_name(body)["units"]["max"] == max(column("units", first))
    nothing = profile_of(practice, "shipments", q="no such text anywhere")
    assert nothing["rows"] == 0 and by_name(nothing)["units"]["mean"] is None and by_name(nothing)["carrier"]["top"] == []


def test_the_footer_and_the_value_list_agree_with_the_file(practice):
    client, kept = practice
    at = f"nodes/{kept['shipments']}"
    units, costs = column("units"), [cost for cost in column("freight_cost") if cost is not None]
    footer = get(client, kept.case_id, f"{at}/aggregates", col="units")
    assert footer == {
        "rows": len(LINES), "filled": len(units), "distinct": len(set(units)), "sum": sum(units) == 202708 and 202708,
        "avg": pytest.approx(statistics.fmean(units)), "min": min(units), "max": max(units),
    }  # fmt: skip
    money = get(client, kept.case_id, f"{at}/aggregates", col="freight_cost")
    assert (money["rows"], money["filled"]) == (len(LINES), len(costs)) and money["sum"] == pytest.approx(sum(costs))
    assert (money["avg"], money["min"], money["max"]) == (pytest.approx(statistics.fmean(costs)), min(costs), max(costs))
    columbus = [line for line in LINES if line[AT["origin_dc"]] == "Columbus OH"]
    model = {"col": "origin_dc", "op": "=", "value": "Columbus OH"}
    weight = get(client, kept.case_id, f"{at}/aggregates", col="weight", filter=model, q="lb")
    assert weight["rows"] == len(columbus) and weight["sum"] == pytest.approx(sum(column("weight", columbus)))
    days = get(client, kept.case_id, f"{at}/aggregates", col="delivered_date")
    delivered = [day for day in column("delivered_date") if day]
    assert (days["filled"], days["min"], days["max"]) == (len(delivered), min(delivered).isoformat(), max(delivered).isoformat())
    listed = get(client, kept.case_id, f"{at}/values", col="carrier")
    assert listed == {"values": top(column("carrier"), 200), "distinct": len(set(column("carrier"))), "blank": 0}
    reno = sum(1 for line in LINES if line[AT["origin_dc"]] == "Reno NV")
    assert get(client, kept.case_id, f"{at}/similar", col="origin_dc", value="Reno NV") == {"rows": reno}
    orphans = get(client, kept.case_id, f"{at}/similar", col="carrier", value="Local Courier Co")  # the carrier that is in no master
    assert orphans == {"rows": sum(1 for value in column("carrier") if value == "Local Courier Co")} and orphans["rows"] > 0


def test_what_cannot_be_profiled_is_said_in_plain_words(practice):
    client, kept = practice
    path = f"nodes/{kept['shipments']}/profile"
    assert 'The column "karrier" no longer exists in shipments.' in refused(
        ask(client, kept.case_id, path, filter={"col": "karrier", "op": "=", "value": "x"})
    )
    assert 'needs a number, but got "many"' in refused(ask(client, kept.case_id, path, filter={"col": "units", "op": ">", "value": "many"}))
    assert "The filter in the address cannot be read." in refused(ask(client, kept.case_id, path, filter="[1,"))
    broken = refused(ask(client, kept.case_id, path, filter={"sql": "unitz > 3"}))
    assert broken.startswith('The filter does not work: there is no column called "unitz".')
    assert "table no longer exists" in refused(ask(client, kept.case_id, "nodes/n99/profile"), 404)


# ---------------------------------------------------------------- memory


@pytest.fixture
def own(case):
    """A small practice-like case that a test may change: (case, node id)."""
    cells = [[line[AT[name]] for name in ("shipment_id", "origin_dc", "units")] for line in LINES[:600]]
    return case, add_table(case, "some shipments", ["shipment_id", "origin_dc", "units"], cells, {"units": "int"})


def test_coming_back_to_a_table_costs_nothing(own):
    case, nid = own
    first = rows.table_profile(case, nid)
    remembered = case.memo["rows"].profiles
    assert list(remembered) == [(engine.ensure(case, nid), None)]
    remembered[next(iter(remembered))]["rows"] = -7  # an answer only the memory can give
    assert rows.table_profile(case, nid)["rows"] == -7
    remembered[next(iter(remembered))]["rows"] = 600
    assert rows.table_profile(case, nid) == first


def test_each_condition_is_remembered_on_its_own(own):
    case, nid = own
    reno, memphis = ({"col": "origin_dc", "op": "=", "value": name} for name in ("Reno NV", "Memphis TN"))
    counts = Counter(line[AT["origin_dc"]] for line in LINES[:600])
    assert rows.table_profile(case, nid, reno)["rows"] == counts["Reno NV"]
    assert rows.table_profile(case, nid, memphis)["rows"] == counts["Memphis TN"]
    assert rows.table_profile(case, nid, reno, "sh5001")["rows"] < counts["Reno NV"]
    remembered = case.memo["rows"].profiles
    assert len(remembered) == 4  # the whole table (roles, widths), two filters, one filter with a search
    for key in remembered:
        remembered[key] = {**remembered[key], "rows": -1}
    assert rows.table_profile(case, nid, reno)["rows"] == rows.table_profile(case, nid, memphis)["rows"] == -1
    assert rows.table_profile(case, nid, {"col": "origin_dc", "op": "in", "value": ["Reno NV"]})["rows"] == counts["Reno NV"]


def test_the_memory_stays_small(own):
    case, nid = own
    for units in range(40):
        rows.table_profile(case, nid, {"col": "units", "op": ">", "value": units})
    remembered = case.memo["rows"].profiles
    assert len(remembered) == 24 and (engine.ensure(case, nid), None) in remembered  # the whole table is used every time


def test_the_profile_follows_the_data_when_a_step_is_added_and_taken_back(own):
    case, nid = own
    before = rows.table_profile(case, nid)
    add_step(case, nid, "filter", where={"col": "origin_dc", "op": "=", "value": "Reno NV"}, mode="remove")
    after = rows.table_profile(case, nid)
    kept = [line for line in LINES[:600] if line[AT["origin_dc"]] != "Reno NV"]
    assert after["rows"] == after["total"] == len(kept) < before["rows"]
    assert by_name(after)["origin_dc"]["distinct"] == by_name(before)["origin_dc"]["distinct"] - 1
    assert by_name(after)["units"]["mean"] == pytest.approx(statistics.fmean(int(line[AT["units"]]) for line in kept))
    add_step(case, nid, "rename", map={"units": "pieces"})
    assert [item["name"] for item in rows.table_profile(case, nid)["columns"]] == ["shipment_id", "origin_dc", "pieces"]
    assert "pieces" in rows.table_profile(case, nid)["widths"]
    case.undo()
    case.undo()
    assert rows.table_profile(case, nid) == before
    assert len(case.memo["rows"].profiles) == 3  # one per table seen; going back built nothing new


def test_a_table_built_from_others_is_profiled_like_any_table():
    made = sample()
    case = made["case"]
    params = {"how": "left", "on": [{"left": "carrier", "right": "Carrier Name"}], "match": "exact", "take": None}
    joined = nodes.add_node(case, "join", [made["shipments"], made["carriers"]], params)
    found = rows.table_profile(case, joined)
    assert found["rows"] == len(LINES)
    known = {"Summit Parcel", "BlueLine Express", "Ironwood Freight", "Kestrel Logistics"}
    orphans = sum(1 for value in column("carrier") if value not in known)
    assert by_name(found)["Carrier Code"]["blank"] == orphans > 0  # Local Courier Co and the misspelled carriers find no partner
