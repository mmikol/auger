"""What stands out (SPEC 8, design 2.4, 2.11 and 3): data cautions, segments and their
de-duplication, concentration, ordered ranges, the bright spot, and chart specs whose numbers are
the ones Explore shows."""

from __future__ import annotations

import random
from datetime import date, timedelta

import pytest

from app import dims, engine, explore, measures, nodes
from app.filters import compile_filter
from tests.helpers import add_table

LATE = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}}
START = date(2026, 1, 5)


def ask(case, nid, **changes) -> dict:
    request = {"node": nid, "measure": LATE, "scope": None, "path": [], "time": False, "dims": None, "compare": None,
               "extra_measures": []}  # fmt: skip
    return explore.explore(case, {**request, **changes})


def kinds(out: dict) -> list[str]:
    return [standout["kind"] for standout in out["standouts"]]


def of_kind(out: dict, kind: str) -> list[dict]:
    return [standout for standout in out["standouts"] if standout["kind"] == kind]


def yes(flag: bool) -> str:
    return "yes" if flag else "no"


# ---------------------------------------------------------------- cautions


def test_a_few_giant_rows_are_the_first_caution(case):
    rng = random.Random(3)
    body = [[f"c{i % 6}", f"{rng.uniform(10, 20):.2f}"] for i in range(300)] + [["c1", "20000"], ["c2", "21000.5"]]
    nid = add_table(case, "invoices", ["customer", "cost"], body, types={"cost": "decimal"})
    out = ask(case, nid, measure={"kind": "agg", "agg": "sum", "col": "cost"})
    caution = out["standouts"][0]
    assert caution["kind"] == "caution"
    assert caution["sentence"] == (
        f"2 rows hold {41000.5 / out['here']['a']:.0%} of total cost: a typo or a unit mix-up?"
    )
    assert caution["filter"]["col"] == "cost" and caution["filter"]["op"] == ">" and 20 < caution["filter"]["value"] < 20000
    assert ask(case, nid, measure={"kind": "agg", "agg": "sum", "col": "cost"}, path=[caution["filter"]])["rows"]["here"] == 2
    one = ask(case, nid, measure={"kind": "agg", "agg": "avg", "col": "cost"}, scope={"col": "cost", "op": "<", "value": 20500})
    share = 20000 / one["here"]["a"]
    assert one["standouts"][0]["sentence"].startswith(f"1 row holds {share:.0%} of total cost: a typo or a unit mix-up?")
    calm = ask(case, nid, measure={"kind": "agg", "agg": "sum", "col": "cost"}, scope={"col": "cost", "op": "<", "value": 100})
    assert "caution" not in kinds(calm)


def test_rows_that_cannot_be_judged_are_a_caution_but_rows_the_measure_excludes_are_not(case):
    body = [[f"t{i % 4}", None if i % 5 == 0 else yes(i % 7 == 0), str(10 + i % 9), "Open" if i % 3 == 0 else "Done"] for i in range(300)]
    nid = add_table(case, "tickets", ["team", "late", "hours", "status"], body, types={"late": "bool", "hours": "int"})
    out = ask(case, nid)
    assert of_kind(out, "caution")[0]["sentence"] == "60 of 300 rows left out of Late rate: late is blank."
    assert of_kind(out, "caution")[0]["filter"] == {"not": {"col": "late", "op": "not_blank"}}
    assert out["here"]["left_out"]["text"] == "60 rows left out: late is blank"
    done = {"kind": "agg", "agg": "avg", "col": "hours", "where": {"col": "status", "op": "=", "value": "Done"}}
    chosen = ask(case, nid, measure=done)
    assert chosen["here"]["left_out"]["rows"] == 100
    assert chosen["here"]["left_out"]["why"] == 'outside the rows the measure counts (status = "Done")'
    assert "caution" not in kinds(chosen)


def test_a_join_that_repeats_rows_is_a_caution(case):
    orders = add_table(case, "orders", ["id", "lane", "units"], [[f"o{i}", f"L{i % 4}", str(1 + i % 3)] for i in range(200)], types={"units": "int"})
    lanes = add_table(case, "lanes", ["lane", "region"], [["L0", "east"], ["L1", "west"], ["L1", "west"], ["L2", "south"], ["L3", "north"]])
    joined = nodes.add_node(case, "join", [orders, lanes], {"how": "left", "on": [{"left": "lane", "right": "lane"}]})
    out = ask(case, joined, measure={"kind": "agg", "agg": "sum", "col": "units"})
    assert out["rows"]["scope"] == 250
    assert of_kind(out, "caution")[0]["sentence"] == (
        '"orders_lanes" has 50 more rows than "orders": the join repeats some rows, so counts and totals come out too high. '
        'Keep one row per key in "lanes" first.'
    )
    assert "caution" not in kinds(ask(case, orders, measure={"kind": "agg", "agg": "sum", "col": "units"}))


def test_averaging_a_column_of_percentages_is_a_caution(case):
    body = [[f"dc{i % 5}", f"{0.9 + (i % 10) / 100:.2f}", str(100 + i)] for i in range(120)]
    nid = add_table(case, "sites", ["dc", "on_time_pct", "volume"], body, types={"on_time_pct": "decimal", "volume": "int"})
    out = ask(case, nid, measure={"kind": "agg", "agg": "avg", "col": "on_time_pct"})
    assert of_kind(out, "caution")[0]["sentence"].startswith("Averaging on_time_pct weighs every row the same")
    assert "caution" not in kinds(ask(case, nid, measure={"kind": "agg", "agg": "avg", "col": "volume"}))


# ---------------------------------------------------------------- segments and their de-duplication


def shipments(n: int = 3000, seed: int = 5) -> list[list[str]]:
    """Bolt runs late; truck T9 is mostly on Bolt's rows; lane L1 is mostly Bolt too, and its other
    rows are late on their own; Express is quick where neither applies; tier does not matter."""
    rng = random.Random(seed)
    body = []
    for i in range(n):
        carrier = rng.choices(["Acme", "Bolt", "Crux", "Dart"], weights=[35, 20, 25, 20])[0]
        if carrier == "Bolt":
            truck = "T9" if rng.random() < 0.92 else rng.choice(["T1", "T2"])
            lane = "L1" if rng.random() < 0.58 else rng.choice(["L2", "L3", "L4"])
        else:
            truck = "T9" if rng.random() < 0.04 else rng.choice(["T1", "T2", "T3"])
            lane = "L1" if rng.random() < 0.03 else rng.choice(["L2", "L3", "L4"])
        chance = 0.40 if carrier == "Bolt" else 0.60 if lane == "L1" else 0.06
        service = "Express" if rng.random() < 0.25 else "Ground"
        if service == "Express" and carrier != "Bolt" and lane != "L1":
            chance = 0.02
        day = START + timedelta(days=rng.randrange(56))
        body.append([carrier, truck, lane, service, rng.choice(["a", "b", "c"]), yes(rng.random() < chance), day.isoformat()])
    return body


SHIPMENT_HEADER = ["carrier", "truck", "lane", "service", "tier", "late", "day"]


@pytest.fixture
def fleet(case):
    return case, add_table(case, "fleet", SHIPMENT_HEADER, shipments(), types={"late": "bool", "day": "date"})


def test_segments_that_are_the_same_rows_are_told_once(fleet):
    case, nid = fleet
    out = ask(case, nid, time={"col": "day", "grain": "week"})
    cards = {card["label"]: {segment["label"]: segment for segment in card["segments"]} for card in out["dims"]}
    told = of_kind(out, "segment")
    bolt = cards["carrier"]["Bolt"]
    assert told[0]["filter"] == {"col": "carrier", "op": "=", "value": "Bolt"}
    assert told[0]["sentence"].startswith(f"Bolt: {bolt['value']:.1%} vs {bolt['rest_value']:.1%} elsewhere (")
    assert told[0]["noise"]["text"] == f"Solid: {bolt['n']} rows vs {3000 - bolt['n']:,}; worse in 8 of 8 weeks."
    assert told[0]["why"].startswith(f"{bolt['n']} rows vs {3000 - bolt['n']:,}: by luck less than 1 time in a million")
    assert told[0]["chart"]["highlight"] == ["Bolt"] and told[0]["chart"]["type"] == "bar"

    # truck T9 is mostly Bolt's rows and ordinary on the others: not a second finding
    assert cards["truck"]["T9"]["chip"] == "mostly the same rows as Bolt" and cards["truck"]["T9"]["eligible"] is True
    assert all(standout["dim"] != {"col": "truck"} for standout in out["standouts"])

    # lane L1 is mostly Bolt's rows too, but its other rows are late on their own: told for those rows only
    lane = told[1]
    assert lane["filter"] == [{"col": "lane", "op": "=", "value": "L1"}, {"col": "carrier", "op": "not_in", "value": ["Bolt"]}]
    inside = ask(case, nid, path=lane["filter"])
    assert lane["sentence"].startswith(f"L1 (Bolt aside): {inside['here']['value']:.1%} vs ")
    assert lane["noise"]["evidence"]["rows"] == inside["here"]["n"] < 100
    assert lane["noise"]["text"].endswith("not checked over time.")
    assert cards["lane"]["L1"]["chip"] is None


def clinics(contract_first: bool = False) -> tuple[list[str], list[list[str]]]:
    """Visits to six clinics, each with a code and a name that say the same; Harbor (C01) runs late.
    Every clinic has a plan, and Harbor is the only one on "Pilot"."""
    names = {"C01": "Harbor", "C02": "Lakeside", "C03": "Midtown", "C04": "Northgate", "C05": "Orchard", "C06": "Parkview"}
    plans = {"C01": "Pilot", "C02": "Standard", "C03": "Standard", "C04": "Standard", "C05": "Plus", "C06": "Plus"}
    rng = random.Random(11)
    body = []
    for _ in range(2400):
        code = rng.choice(list(names))
        late = yes(rng.random() < (0.38 if code == "C01" else 0.08))
        body.append([plans[code], code, names[code], late] if contract_first else [code, names[code], plans[code], late])
    return (["plan", "clinic_code", "clinic_name", "late"] if contract_first else ["clinic_code", "clinic_name", "plan", "late"]), body


@pytest.mark.parametrize("contract_first", [False, True])
def test_columns_that_split_the_rows_alike_are_told_once_and_by_the_name(case, contract_first):
    header, body = clinics(contract_first)
    nid = add_table(case, "visits", header, body, types={"late": "bool"})
    # on its own the app looks at the name and leaves the code out, although the code stands first in the table
    out = ask(case, nid)
    assert [(item["col"], item["text"]) for item in out["skipped"] if item["why"] == "twin"] == [("clinic_code", "clinic_code says the same as clinic_name.")]
    assert [standout["filter"] for standout in of_kind(out, "segment")] == [{"col": "clinic_name", "op": "=", "value": "Harbor"}]
    # asked for both columns, and the plan only Harbor is on: still one finding, by the name
    out = ask(case, nid, dims=[{"col": name} for name in header[:3]])
    cards = {card["label"]: {segment["label"]: segment for segment in card["segments"]} for card in out["dims"]}
    harbor = cards["clinic_name"]["Harbor"]
    assert (harbor["n"], harbor["value"]) == (cards["clinic_code"]["C01"]["n"], cards["clinic_code"]["C01"]["value"])
    told = of_kind(out, "segment")
    assert [standout["filter"] for standout in told] == [{"col": "clinic_name", "op": "=", "value": "Harbor"}]
    assert told[0]["sentence"].startswith(f"Harbor: {harbor['value']:.1%} vs {harbor['rest_value']:.1%} elsewhere (")
    assert told[0]["chart"]["highlight"] == ["Harbor"] and told[0]["chart"]["x"] == {"col": "clinic_name"}
    assert harbor["chip"] is None
    assert cards["clinic_code"]["C01"]["chip"] == cards["plan"]["Pilot"]["chip"] == "mostly the same rows as Harbor"
    assert not [standout for standout in out["standouts"] if standout["dim"] in ({"col": "clinic_code"}, {"col": "plan"})]


def test_of_two_names_for_the_same_rows_the_thing_itself_is_told_not_what_it_alone_has(case):
    header, body = clinics(contract_first=True)
    keep = [header.index(name) for name in ("plan", "clinic_name", "late")]
    nid = add_table(case, "visits", [header[i] for i in keep], [[row[i] for i in keep] for row in body], types={"late": "bool"})
    out = ask(case, nid)
    assert [standout["filter"] for standout in of_kind(out, "segment")] == [{"col": "clinic_name", "op": "=", "value": "Harbor"}]


def test_a_two_value_column_reports_its_smaller_side_and_the_bright_spot_is_not_a_mirror(fleet):
    case, nid = fleet
    out = ask(case, nid)
    cards = {card["label"]: {segment["label"]: segment for segment in card["segments"]} for card in out["dims"]}
    # the other carriers, lanes and trucks only look good because Bolt sits in their "elsewhere"
    mirrors = {segment["chip"] for card in ("carrier", "lane", "truck") for segment in cards[card].values() if segment["chip"]}
    assert mirrors == {"stands out only next to Bolt", "mostly the same rows as Bolt"}
    bright = of_kind(out, "bright_spot")
    assert len(bright) == 1  # Express: 25% of the rows, the smaller side of its column; quick once Bolt and L1 are set aside
    assert bright[0]["filter"] == [
        {"col": "service", "op": "=", "value": "Express"},
        {"col": "carrier", "op": "not_in", "value": ["Bolt"]},
        {"col": "lane", "op": "not_in", "value": ["L1"]},
    ]
    inside = ask(case, nid, path=bright[0]["filter"])
    assert bright[0]["sentence"].startswith(f"Express (Bolt and L1 aside): {inside['here']['value']:.1%} vs ")
    assert cards["service"]["Express"]["chip"] is None
    assert all(standout["filter"] != {"col": "service", "op": "=", "value": "Ground"} for standout in out["standouts"])
    assert len(out["standouts"]) <= explore.MAX_STANDOUTS
    assert kinds(out) == sorted(kinds(out), key=["caution", "time", "segment", "bands", "concentration", "bright_spot"].index)


def test_the_narrowest_segment_that_keeps_the_excess_is_preferred(case):
    rng = random.Random(8)
    body = []
    for i in range(3000):
        region = rng.choice(["north", "south", "east", "west"])
        city = f"{region}-{rng.randrange(4)}"
        chance = 0.45 if city == "north-2" else 0.06
        body.append([region, city, yes(rng.random() < chance)])
    nid = add_table(case, "stops", ["region", "city", "late"], body, types={"late": "bool"})
    out = ask(case, nid)
    told = of_kind(out, "segment")
    assert told[0]["filter"] == {"col": "city", "op": "=", "value": "north-2"}
    assert [standout["filter"] for standout in told] == [{"col": "city", "op": "=", "value": "north-2"}]
    regions = next(card for card in out["dims"] if card["label"] == "region")
    north = next(segment for segment in regions["segments"] if segment["key"] == "north")
    assert north["chip"] == "the gap comes from north-2" and north["eligible"] is True


def test_three_or_more_segments_on_one_side_become_one_sentence(case):
    rng = random.Random(21)
    body = []
    for i in range(6000):
        store = f"s{rng.randrange(12):02d}"
        body.append([store, yes(rng.random() < (0.30 if store in ("s00", "s01", "s02") else 0.05))])
    nid = add_table(case, "visits", ["store", "late"], body, types={"late": "bool"})
    out = ask(case, nid)
    told = of_kind(out, "segment")
    assert len(told) == 1
    assert told[0]["filter"]["op"] == "in" and sorted(told[0]["filter"]["value"]) == ["s00", "s01", "s02"]
    assert told[0]["sentence"].split(": ")[0].endswith(" and 1 more together")
    assert sorted(told[0]["chart"]["highlight"]) == ["s00", "s01", "s02"]
    assert of_kind(out, "bright_spot") == []  # the nine ordinary stores are the backdrop, not a finding
    inside = ask(case, nid, path=[told[0]["filter"]])
    assert f"together: {inside['here']['value']:.1%} vs {inside['here']['rest']['value']:.1%} elsewhere" in told[0]["sentence"]


def test_when_nothing_stands_out_it_says_so(case):
    body = [["abcd"[i % 4], "xyz"[i % 3], yes(i % 5 == 0)] for i in range(1800)]  # every segment runs exactly 20%
    nid = add_table(case, "even", ["one", "two", "late"], body, types={"late": "bool"})
    out = ask(case, nid)
    assert out["standouts"] == [
        {"kind": "segment", "sentence": "No single cut explains much.", "why": "", "dim": None, "filter": None,
         "noise": None, "guard": None, "chart": None}
    ]  # fmt: skip
    assert all(segment["score"] == 0 and segment["noise"]["label"] == "noise" for card in out["dims"] for segment in card["segments"])
    assert not any(card["star"] for card in out["dims"])
    assert ask(case, nid, dims=[])["standouts"] == []


def test_a_rate_above_80_percent_is_told_by_what_is_missing(case):
    rng = random.Random(9)
    body = []
    for i in range(4000):
        dock = rng.choices(["d1", "d2", "d3", "d4"], weights=[10, 30, 30, 30])[0]
        body.append([dock, yes(rng.random() < (0.85 if dock == "d1" else 0.98))])
    nid = add_table(case, "docks", ["dock", "on_time"], body, types={"on_time": "bool"})
    measure = {"kind": "share", "name": "On time", "where": {"col": "on_time", "op": "=", "value": True}}
    out = ask(case, nid, measure=measure)
    assert out["measure"]["better"] == "higher"
    told = of_kind(out, "segment")[0]
    card = out["dims"][0]
    d1 = next(segment for segment in card["segments"] if segment["key"] == "d1")
    missed, elsewhere, overall = 1 - d1["value"], 1 - d1["rest_value"], 1 - out["here"]["value"]
    assert told["sentence"] == (
        f"d1: {missed:.1%} missed vs {elsewhere:.1%} missed elsewhere ({missed / elsewhere:.1f}×, "
        f"+{(missed - elsewhere) * 100:.1f} points), {d1['share']:.0%} of rows; overall {overall:.1%} missed."
    )
    assert d1["gap"] < 0 and told["noise"]["text"].startswith("Solid: ")


# ---------------------------------------------------------------- sums: shares, concentration; ordered ranges


@pytest.mark.parametrize("column, better", [("detention_cost", "lower"), ("revenue", "higher")])
def test_a_sum_is_told_by_shares_and_by_how_few_values_hold_it(case, column, better):
    rng = random.Random(13)
    body = []
    for i in range(2400):
        customer = f"k{rng.randrange(12):02d}"
        big = customer in ("k00", "k01")
        body.append([customer, rng.choice(["web", "phone"]), f"{rng.uniform(900, 1100) if big else rng.uniform(20, 40):.2f}"])
    nid = add_table(case, "sales", ["customer", "channel", column], body, types={column: "decimal"})
    measure = {"kind": "agg", "agg": "sum", "col": column}
    out = ask(case, nid, measure=measure)
    assert out["measure"]["better"] == better
    card = next(card for card in out["dims"] if card["label"] == "customer")
    segments = {segment["key"]: segment for segment in card["segments"]}
    assert card["star"] is True

    # a total stands out through shares: the two big customers hold far more of it than of the rows
    kind = "segment" if better == "lower" else "bright_spot"  # much cost is a problem, much revenue is not
    told = of_kind(out, kind)
    assert [standout["filter"]["value"] for standout in told] == (["k01", "k00"] if better == "lower" else ["k01"])[: len(told)]
    for standout in told:
        found = segments[standout["filter"]["value"]]
        assert standout["sentence"] == f"{found['label']}: {found['share']:.1%} of rows, {found['top_share']:.0%} of total {column}."
        assert standout["chart"]["reference"] is None and standout["chart"]["highlight"] == [found["label"]]
    assert of_kind(out, "segment" if better == "higher" else "bright_spot") == []  # the ten small ones are the backdrop
    small = segments["k05"]
    assert small["chip"] in (None, "stands out only next to k01", "stands out only next to k00")

    packed = of_kind(out, "concentration")[0]
    share = segments["k00"]["top_share"] + segments["k01"]["top_share"]
    assert packed["sentence"] == f"2 of 12 customer values make up {share:.0%} of total {column}."
    assert packed["filter"]["op"] == "in" and set(packed["filter"]["value"]) == {"k00", "k01"}
    assert set(packed["chart"]["highlight"]) == {"k00", "k01"} and packed["chart"]["sort"] == "value_desc"
    assert ask(case, nid, measure=measure, path=[packed["filter"]])["here"]["value"] == pytest.approx(
        segments["k00"]["a"] + segments["k01"]["a"]
    )


def test_ordered_ranges_that_move_one_way_are_one_sentence(case):
    rng = random.Random(17)
    body = []
    for i in range(5000):
        weight = rng.uniform(0.5, 50)
        body.append([f"{weight:.1f}", rng.choice("pq"), yes(rng.random() < 0.03 + weight / 180)])
    nid = add_table(case, "parcels", ["weight", "kind", "late"], body, types={"weight": "decimal", "late": "bool"})
    out = ask(case, nid)
    card = next(card for card in out["dims"] if card["label"] == "weight range")
    first, last = card["segments"][0], card["segments"][-1]
    told = of_kind(out, "bands")
    assert len(told) == 1
    assert told[0]["sentence"] == (
        f"The higher the weight, the higher the Late rate: {first['value']:.1%} ({first['label']}) to "
        f"{last['value']:.1%} ({last['label']})."
    )
    assert told[0]["dim"] == card["dim"] and told[0]["filter"] is None
    assert told[0]["chart"]["type"] == "column" and told[0]["chart"]["sort"] == "none"
    assert told[0]["noise"]["label"] in ("solid", "likely")
    assert all(standout["dim"] != card["dim"] for standout in of_kind(out, "segment"))  # the ranges are told once


# ---------------------------------------------------------------- chart specs carry Explore's numbers


BLANKS = [
    ({"kind": "agg", "agg": "sum", "col": "cost"}, "total"),
    ({"kind": "agg", "agg": "avg", "col": "cost", "where": {"col": "ok", "op": "=", "value": True}}, "average where"),
    ({"kind": "ratio", "num": {"agg": "sum", "col": "cost"}, "den": {"agg": "sum", "col": "units"}}, "ratio of totals"),
    ({"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}}, "share"),
    ({"kind": "share", "where": {"sql": "cost > units * 10"}}, "share of a free condition"),
]


@pytest.mark.parametrize("measure", [item[0] for item in BLANKS], ids=[item[1] for item in BLANKS])
def test_a_pinned_chart_shows_the_numbers_explore_showed(case, measure):
    """A chart is drawn from measures.measure_sql over the spec's filter. With blanks in the parts,
    that only matches Explore because the spec's filter carries the rows the measure keeps."""
    rng = random.Random(29)
    body = []
    for i in range(1500):
        team = rng.choice(["red", "green", "blue"])
        cost = None if rng.random() < 0.15 else f"{rng.uniform(5, 90) * (2 if team == 'red' else 1):.2f}"
        units = None if rng.random() < 0.10 else str(rng.randint(1, 9))
        late = None if rng.random() < 0.2 else yes(rng.random() < (0.5 if team == "red" else 0.1))
        body.append([team, rng.choice(["n", "s"]), cost, units, late, yes(rng.random() < 0.7)])
    types = {"cost": "decimal", "units": "int", "late": "bool", "ok": "bool"}
    nid = add_table(case, "work", ["team", "zone", "cost", "units", "late", "ok"], body, types=types)
    scope = {"col": "zone", "op": "=", "value": "n"}
    out = ask(case, nid, measure=measure, scope=scope, dims=[{"col": "team"}])
    assert out["here"]["left_out"]["rows"] > 0
    spec = next(standout["chart"] for standout in out["standouts"] if standout["chart"])
    assert spec["node"] == nid and spec["measure"] == measure and spec["x"] == {"col": "team"}
    assert spec["reference"] == ({"kind": "overall"} if out["measure"]["family"] == "rate" else None)

    columns, table = engine.columns(case, nid), engine.ensure(case, nid)
    compiled = measures.measure_sql(spec["measure"], columns, "work")
    x = dims.dim_sql(spec["x"], columns, "work")[0]
    drawn = case.query(f"SELECT {x}, {compiled.value}, {compiled.n} FROM {table} WHERE {compile_filter(spec['filter'], columns, 'work')} GROUP BY 1")[1]
    shown = {segment["key"]: (segment["value"], segment["n"]) for segment in out["dims"][0]["segments"]}
    assert {key: (pytest.approx(value), n) for key, value, n in drawn} == shown
    overall = case.query(f"SELECT {compiled.value} FROM {table} WHERE {compile_filter(spec['filter'], columns, 'work')}")[1][0][0]
    assert overall == pytest.approx(out["here"]["value"])
