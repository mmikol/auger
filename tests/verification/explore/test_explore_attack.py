"""Regressions from attacking Explore: each test is a wrong number, a crash or a raw-looking text
that was found with nasty data and fixed."""

from __future__ import annotations

import math
import random
import re
from datetime import date, timedelta

import pytest

from app import dims, engine, explore, measures, nodes
from app.explore_words import fmt_gap, fmt_number, fmt_percent, fmt_share, fmt_value
from app.filters import compile_filter
from tests.helpers import add_table

START = date(2026, 1, 5)  # a Monday
EXPONENT = re.compile(r"\de[+-]?\d|-0(\.0+)?(?![\d.])")  # 4e-05, or a zero with a minus sign


def ask(case, nid, measure, **changes) -> dict:
    request = {"node": nid, "measure": measure, "scope": None, "path": [], "time": False, "dims": None, "compare": None,
               "extra_measures": []}  # fmt: skip
    return explore.explore(case, {**request, **changes})


def texts(value, key: str = ""):
    """Every sentence, label and reason of a response."""
    if isinstance(value, dict):
        for name, inner in value.items():
            if name not in ("filter", "measure", "dim", "x", "keep") or key == "":
                yield from texts(inner, name)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from texts(inner, key)
    elif isinstance(value, str) and key in ("sentence", "why", "text", "words", "label", "title", "subtitle", "chip"):
        yield value


# ---------------------------------------------------------------- the path's share of the problem


def orders(case) -> tuple[str, list[dict]]:
    rng = random.Random(11)
    rows = [
        {
            "region": rng.choice(["north", "south"]),
            "tier": rng.choice(["gold", "silver", "bronze"]),
            "revenue": round(rng.uniform(5, 60), 2),
            "late": rng.random() < 0.3,
        }
        for _ in range(600)
    ]
    cells = [[row["region"], row["tier"], row["revenue"], "yes" if row["late"] else "no"] for row in rows]
    return add_table(case, "orders", ["region", "tier", "revenue", "late"], cells, types={"revenue": "decimal", "late": "bool"}), rows


def test_a_path_whose_rows_add_nothing_on_top_has_no_share_of_the_problem(case):
    """Gold revenue per order, drilled to silver orders: every row on the path adds 0 on top and
    1 below, which looks like a % of rows. The shares are still shares of the gold revenue."""
    nid, rows = orders(case)
    gold = {"col": "tier", "op": "=", "value": "gold"}
    measure = {"kind": "ratio", "num": {"agg": "sum", "col": "revenue", "where": gold}, "den": {"agg": "count"}}
    path = [{"col": "region", "op": "=", "value": "north"}, {"col": "tier", "op": "=", "value": "silver"}]
    out = ask(case, nid, measure, path=path)
    total = math.fsum(row["revenue"] for row in rows if row["tier"] == "gold")
    north = math.fsum(row["revenue"] for row in rows if row["tier"] == "gold" and row["region"] == "north")
    first, second = out["path"]["steps"]
    assert first["share_of_problem"] == pytest.approx(north / total, rel=1e-9)
    assert first["share_of_volume"] == pytest.approx(sum(row["region"] == "north" for row in rows) / len(rows), rel=1e-9)
    assert second["share_of_problem"] == 0
    assert out["measure"]["better"] == "higher" and out["here"]["value"] == 0 and out["here"]["a"] == 0
    assert out["path"]["sentence"].startswith("0% of total revenue where tier =")


def test_a_hit_rate_counts_its_misses_at_every_step_even_when_the_path_ends_empty(case):
    nid, rows = orders(case)
    on_time = {"kind": "share", "name": "On time", "where": {"col": "late", "op": "=", "value": False}}
    path = [{"col": "region", "op": "=", "value": "north"}, {"col": "region", "op": "=", "value": "south"}]
    out = ask(case, nid, on_time, path=path)
    assert out["measure"]["better"] == "higher" and out["rows"]["here"] == 0
    late = sum(row["late"] for row in rows)
    late_north = sum(row["late"] for row in rows if row["region"] == "north")
    first, second = out["path"]["steps"]
    assert first["share_of_problem"] == pytest.approx(late_north / late, rel=1e-9)
    assert second["share_of_problem"] == 0 and second["share_of_volume"] == 0


# ---------------------------------------------------------------- exact zeros


def test_a_group_with_nothing_on_top_is_exactly_zero(case):
    """Damaged units per unit shipped is summed around the overall rate; a carrier, a week or
    "everything else" without any damage must come out as 0, not as -5e-18."""
    rng = random.Random(5)
    cells = []
    for i in range(400):
        carrier = rng.choice(["Ace", "Bolt", "Crane"])
        week = i % 10
        damaged = rng.choice([0, 0, 1, 2, 3]) if carrier == "Ace" and week >= 3 else 0
        cells.append([carrier, rng.choice(["p", "q"]), rng.randint(3, 9), damaged, (START + timedelta(days=7 * week + i % 7)).isoformat()])
    nid = add_table(case, "damage", ["carrier", "lane", "units", "damaged", "day"], cells,
                    types={"units": "int", "damaged": "int", "day": "date"})  # fmt: skip
    measure = {"kind": "ratio", "name": "Damage rate", "format": "percent",
               "num": {"agg": "sum", "col": "damaged"}, "den": {"agg": "sum", "col": "units"}}  # fmt: skip
    out = ask(case, nid, measure, time={"col": "day", "grain": "week"}, dims=[{"col": "carrier"}, {"col": "lane"}])
    carriers = {segment["key"]: segment for segment in out["dims"][0]["segments"]}
    assert out["dims"][0]["label"] == "carrier" and carriers["Ace"]["value"] > 0.05
    assert carriers["Bolt"]["value"] == 0 and carriers["Crane"]["value"] == 0 and carriers["Ace"]["rest_value"] == 0
    assert [point["value"] for point in out["trend"]["points"][:3]] == [0, 0, 0]
    assert all(point["value"] > 0 for point in out["trend"]["points"][3:])
    for value in ([carriers[key]["value"] for key in carriers] + [point["value"] for point in out["trend"]["points"]]):
        assert value == 0 or abs(value) > 1e-6
    drilled = ask(case, nid, measure, path=[{"col": "carrier", "op": "=", "value": "Ace"}], dims=[{"col": "lane"}])
    assert drilled["here"]["rest"]["value"] == 0 and drilled["here"]["rest"]["a"] == 0
    for text in [*texts(out), *texts(drilled)]:
        assert not EXPONENT.search(text), text
    sentences = " ".join(standout["sentence"] for standout in out["standouts"])
    assert "Ace: " in sentences and "vs 0% elsewhere" in sentences


# ---------------------------------------------------------------- numbers in words


@pytest.mark.parametrize(
    "value, percent, points, number, money",
    [
        (-5.2e-18, "0%", "+0.0 points", "0", "$0.00"),
        (-0.0, "0%", "+0.0 points", "0", "$0"),
        (5e-7, "0.00005%", "+0.00005 points", "0.0000005", "$0.00"),
        (-1e-5, "-0.001%", "-0.001 points", "-0.00001", "$0.00"),
        (0.000949, "0.095%", "+0.095 points", "0.000949", "$0.00"),
        (0.9996, "99.96%", "+100.0 points", "1", "$1.00"),
        (0.99996, "99.996%", "+100.0 points", "1", "$1.00"),
        (1.0004, "100.04%", "+100.0 points", "1", "$1.00"),
        (0.999999999999, "100%", "+100.0 points", "1", "$1.00"),
        (-0.004, "-0.4%", "-0.4 points", "-0.004", "$0.00"),
    ],
)
def test_tiny_and_nearly_whole_numbers_read_as_plain_decimals(value, percent, points, number, money):
    assert (fmt_percent(value), fmt_gap(value, "percent"), fmt_number(value), fmt_value(value, "currency")) == (percent, points, number, money)


def test_no_number_is_ever_written_with_an_exponent_or_as_minus_zero():
    rng = random.Random(1)
    values = [sign * rng.uniform(1, 10) * 10.0**power for power in range(-20, 13) for sign in (1, -1) for _ in range(8)]
    for value in [*values, 0.0, -0.0, 1e-300, -1e-300]:
        shown = [fmt_percent(value), fmt_number(value), fmt_share(value), *(fmt_value(value, fmt) for fmt in ("percent", "number", "currency")),
                 *(fmt_gap(value, fmt) for fmt in ("percent", "number", "currency"))]  # fmt: skip
        for text in shown:
            assert not EXPONENT.search(text), (value, text)
            assert any(char.isdigit() for char in text), (value, text)
        assert fmt_gap(value, "number")[0] in "+-" and fmt_gap(value, "currency")[:2] in ("+$", "-$")


# ---------------------------------------------------------------- requests that used to crash


def post(client, case, body):
    return client.post(f"/api/cases/{case.id}/explore", json=body)


def test_whole_numbers_beyond_64_bits_are_compared_like_any_number(client, case):
    nid, rows = orders(case)
    late = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}}
    huge = 10**30
    below = post(client, case, {"node": nid, "measure": late, "scope": {"col": "revenue", "op": "<", "value": huge},
                                "path": [{"col": "revenue", "op": ">", "value": -huge}],
                                "compare": {"kind": "split", "col": "revenue", "at": -huge}})  # fmt: skip
    assert below.status_code == 400  # every row is on one side of a split that far out
    assert below.json()["error"]["message"].startswith("There are no rows revenue < -1e+30 that")
    below = post(client, case, {"node": nid, "measure": late, "scope": {"col": "revenue", "op": "<", "value": huge},
                                "path": [{"col": "revenue", "op": ">", "value": -huge}]})  # fmt: skip
    assert below.status_code == 200
    out = below.json()
    assert out["rows"] == {"scope": len(rows), "here": len(rows)} and out["path"]["steps"][0]["filter"]["value"] == -1e30
    above = post(client, case, {"node": nid, "measure": {"kind": "share", "where": {"col": "revenue", "op": ">", "value": huge}}})
    assert above.status_code == 200 and above.json()["here"]["a"] == 0
    bands = post(client, case, {"node": nid, "measure": late, "dims": [{"col": "revenue", "bins": [huge, 2 * huge]}]})
    assert bands.status_code == 200 and [segment["n"] for segment in bands.json()["dims"][0]["segments"]] == [len(rows)]
    beyond = post(client, case, {"node": nid, "measure": late, "scope": {"col": "revenue", "op": "<", "value": 10**400}})
    assert beyond.status_code == 400 and beyond.json()["error"]["message"] == "A number in that request is too large to work with."


@pytest.mark.parametrize(
    "change, message",
    [
        ({"measure": {"kind": "agg", "agg": ["sum"], "col": "revenue"}}, "Pick what to calculate: one of sum, avg"),
        ({"measure": {"kind": "ratio", "num": {"agg": {"sum": 1}, "col": "revenue"}, "den": {"agg": "count"}}}, "Pick what to calculate: one of sum, avg"),
        ({"extra_measures": "revenue"}, "The extra measures of the trend must be a list."),
    ],
)
def test_a_request_of_the_wrong_shape_is_refused_in_plain_words(client, case, change, message):
    nid, _ = orders(case)
    late = {"kind": "share", "where": {"col": "late", "op": "=", "value": True}}
    answer = post(client, case, {"node": nid, "measure": late, **change})
    assert answer.status_code == 400 and answer.json()["error"]["message"].startswith(message)


@pytest.mark.parametrize(
    "step, here",
    [
        ({"col": "day", "grain": "year", "op": "=", "value": "9999-01-01"}, 0),
        ({"col": "day", "op": ">", "value": "9999-12-31"}, 0),
        ({"col": "day", "op": "<", "value": "0001-01-01"}, 0),
        ({"col": "day", "op": "<=", "value": "9999-12-31"}, 90),
        ({"col": "day", "op": "between", "value": ["2026-03-01", "2026-01-01"]}, 0),
    ],
)
def test_a_drill_to_the_edge_of_the_calendar_is_answered(client, case, step, here):
    cells = [[(START + timedelta(days=i)).isoformat(), "yes" if i % 3 else "no"] for i in range(90)]
    nid = add_table(case, "days", ["day", "late"], cells, types={"day": "date", "late": "bool"})
    late = {"kind": "share", "where": {"col": "late", "op": "=", "value": True}}
    answer = post(client, case, {"node": nid, "measure": late, "path": [step], "time": {"col": "day", "grain": None}})
    assert answer.status_code == 200
    out = answer.json()
    assert out["rows"] == {"scope": 90, "here": here} and len(out["trend"]["points"]) == (13 if here else 0)


# ---------------------------------------------------------------- the trend inside the dates the path picks


def steady(case) -> str:
    """Ten whole weeks, six rows a day, the same amount every day: nothing changes over time."""
    cells = [[(START + timedelta(days=day)).isoformat(), ["a", "b", "c"][i % 3], 10 + i] for day in range(70) for i in range(6)]
    return add_table(case, "steady", ["day", "kind", "amount"], cells, types={"day": "date", "amount": "decimal"})


@pytest.mark.parametrize("measure", [{"kind": "agg", "agg": "count"}, {"kind": "agg", "agg": "sum", "col": "amount"}], ids=["rows", "total"])
def test_a_drill_by_date_is_not_read_as_a_step_up_from_nothing(case, measure):
    nid = steady(case)
    week = {"col": "day", "grain": "week"}
    whole = ask(case, nid, measure, time=week)
    assert len(whole["trend"]["points"]) == 10 and whole["trend"]["verdict"]["kind"] == "none"
    since = (START + timedelta(days=35)).isoformat()
    out = ask(case, nid, measure, time=week, path=[{"col": "day", "op": ">=", "value": since}])
    points = out["trend"]["points"]
    assert [point["t"] for point in points] == [(START + timedelta(days=7 * i)).isoformat() for i in range(5, 10)]
    assert len({point["value"] for point in points}) == 1 and not any(point["partial"] for point in points)
    assert out["trend"]["verdict"]["kind"] == "none" and out["suggest"]["split_at"] is None
    assert "time" not in [standout["kind"] for standout in out["standouts"]]
    mixed = ask(case, nid, measure, time=week, path=[{"all": [{"col": "day", "op": ">=", "value": since}, {"col": "kind", "op": "=", "value": "a"}]}])
    assert len(mixed["trend"]["points"]) == 5 and mixed["trend"]["verdict"]["kind"] == "none"
    other = ask(case, nid, measure, time=week, path=[{"col": "kind", "op": "=", "value": "a"}])
    assert len(other["trend"]["points"]) == 10  # a path that picks no dates keeps every week of the scope


def test_weeks_that_the_picked_dates_cut_are_drawn_unfinished_but_are_no_caution(case):
    nid = steady(case)
    count = {"kind": "agg", "agg": "count"}
    first, last = START + timedelta(days=16), START + timedelta(days=43)  # a Wednesday to a Tuesday
    between = {"col": "day", "op": "between", "value": [first.isoformat(), last.isoformat()]}
    out = ask(case, nid, count, time={"col": "day", "grain": "week"}, path=[between])
    points = out["trend"]["points"]
    assert [point["t"] for point in points] == [(START + timedelta(days=7 * i)).isoformat() for i in range(2, 7)]
    assert [point["partial"] for point in points] == [True, False, False, False, True]
    assert [point["value"] for point in points] == [30, 42, 42, 42, 12]
    assert "caution" not in [standout["kind"] for standout in out["standouts"]]
    weeks = [(START + timedelta(days=7 * i)).isoformat() for i in (1, 4)]
    picked = ask(case, nid, count, time={"col": "day", "grain": "week"}, path=[{"col": "day", "grain": "week", "op": "in", "value": weeks}])
    assert [(point["value"], point["partial"]) for point in picked["trend"]["points"]] == [(42, False), (0, True), (0, True), (42, False)]
    nothing = ask(case, nid, count, time={"col": "day", "grain": "week"}, path=[{"col": "day", "op": "<", "value": "2020-01-01"}])
    assert nothing["trend"]["points"] == [] and nothing["trend"]["verdict"]["kind"] == "none" and nothing["rows"]["here"] == 0
    weekdays = ask(case, nid, count, time={"col": "day", "grain": "week"}, path=[{"col": "day", "grain": "dow", "op": "=", "value": "1 Mon"}])
    assert [(point["value"], point["partial"]) for point in weekdays["trend"]["points"]] == [(6, False)] * 10  # a weekday = no date window


# ---------------------------------------------------------------- a pinned chart draws what its sentence says


def test_the_chart_of_a_standout_judged_without_other_segments_leaves_them_out_too(practice):
    """ "Express (Kestrel Logistics and Reno NV aside): 3.9% vs 7.3% elsewhere": the chart that
    is pinned with that sentence must draw 3.9% and 7.3%, not Express against Ground over all rows."""
    case, nid = practice
    delivered = {"col": "status", "op": "=", "value": "Delivered"}
    measure = {"kind": "ratio", "name": "Late rate", "num": {"agg": "count", "where": {"all": [delivered, {"sql": "delivered_date > promised_date"}]}},
               "den": {"agg": "count", "where": delivered}}  # fmt: skip
    out = ask(case, nid, measure, time={"col": "ship_date", "grain": "week"})
    columns, table = engine.columns(case, nid), engine.ensure(case, nid)
    compiled = measures.measure_sql(measure, columns, "shipments")
    told = [standout for standout in out["standouts"] if standout["kind"] in ("segment", "bright_spot")]
    assert [standout["kind"] for standout in out["standouts"]] == ["time", "hot_spot", "bright_spot"]
    assert [standout["kind"] for standout in told] == ["bright_spot"]
    for standout in told:
        spec = standout["chart"]
        x = dims.dim_sql(spec["x"], columns, "shipments")[0]
        where = compile_filter(spec["filter"], columns, "shipments")
        (bar,) = spec["highlight"]
        inside = case.query(f"SELECT {compiled.value} FROM {table} WHERE {where} AND {x} = ?", [bar])[1][0][0]
        others = case.query(f"SELECT {compiled.value} FROM {table} WHERE {where} AND {x} <> ?", [bar])[1][0][0]
        assert f": {fmt_percent(inside)} vs {fmt_percent(others)} elsewhere" in standout["sentence"], standout["sentence"]
        assert f"{fmt_percent(inside)} vs {fmt_percent(others)} elsewhere" in spec["title"]
    bright = told[-1]
    assert bright["sentence"].startswith("Express (Kestrel Logistics and Reno NV aside): ")
    assert bright["chart"]["subtitle"] == "Late rate by service_level, without Kestrel Logistics, Reno NV"
    assert bright["chart"]["filter"] == {"all": [delivered, {"col": "carrier", "op": "not_in", "value": ["Kestrel Logistics"]},
                                                 {"col": "origin_dc", "op": "not_in", "value": ["Reno NV"]}]}  # fmt: skip
    drilled = ask(case, nid, measure, path=bright["filter"])  # the drill of the standout lands on the same number
    assert f": {fmt_percent(drilled['here']['value'])} vs " in bright["sentence"]


def test_a_total_across_ordered_ranges_is_told_and_charted_as_its_average(case):
    """ "The higher the weight, the higher the Total cost: 5.81 to 45.51" quoted averages per row
    under the name of the total, next to a chart of totals. It is the average that is told now."""
    rng = random.Random(23)
    cells = []
    for _ in range(4000):
        weight = rng.uniform(0.5, 50)
        cells.append([f"{weight:.1f}", rng.choice("pq"), f"{weight * 2 + rng.uniform(0, 20):.2f}", "yes" if rng.random() < 0.5 else "no"])
    nid = add_table(case, "parcels", ["weight", "kind", "cost", "rush"], cells, types={"weight": "decimal", "cost": "decimal", "rush": "bool"})
    total = {"kind": "agg", "agg": "sum", "col": "cost", "format": "currency"}
    out = ask(case, nid, total)
    card = next(card for card in out["dims"] if card["label"] == "weight range")
    first, last = card["segments"][0], card["segments"][-1]
    (told,) = [standout for standout in out["standouts"] if standout["kind"] == "bands"]
    assert told["sentence"] == (
        f"The higher the weight, the higher the Average cost: {fmt_value(first['per_row']['value'], 'currency')} ({first['label']}) to "
        f"{fmt_value(last['per_row']['value'], 'currency')} ({last['label']})."
    )
    spec = told["chart"]
    assert spec["measure"] == {"kind": "agg", "agg": "avg", "col": "cost", "format": "currency"}
    assert spec["title"] == "Average cost rises with weight" and spec["subtitle"] == "Average cost by weight range"
    assert spec["type"] == "column" and spec["reference"] == {"kind": "overall"}
    columns, table = engine.columns(case, nid), engine.ensure(case, nid)
    compiled = measures.measure_sql(spec["measure"], columns, "parcels")
    x = dims.dim_sql(spec["x"], columns, "parcels")[0]
    drawn = dict(case.query(f"SELECT {x}, {compiled.value} FROM {table} WHERE {compile_filter(spec['filter'], columns, 'parcels')} GROUP BY 1")[1])
    assert drawn == {segment["key"]: pytest.approx(segment["per_row"]["value"]) for segment in card["segments"]}
    assert sorted(drawn.values()) == [drawn[segment["key"]] for segment in card["segments"]]  # it does rise, range by range
    for other in ({"kind": "agg", "agg": "count"}, {"kind": "agg", "agg": "sum", "col": "cost", "where": {"col": "rush", "op": "=", "value": True}}):
        assert "bands" not in [standout["kind"] for standout in ask(case, nid, other)["standouts"]]
    rate = ask(case, nid, {"kind": "agg", "agg": "avg", "col": "cost"})
    (same,) = [standout for standout in rate["standouts"] if standout["kind"] == "bands"]
    assert same["sentence"].startswith("The higher the weight, the higher the Average cost: ") and same["chart"]["measure"]["agg"] == "avg"


# ---------------------------------------------------------------- columns of unusual types


def test_columns_of_unusual_types_break_down_and_drill_like_any_other(client, case):
    """A query table can hold lists, durations, raw bytes and whole numbers beyond 64 bits. Their
    segments are told by their text, and the drill of every segment lands on its rows."""
    query = """select [i % 3, 1] as pair, interval (i % 4) day as wait, cast(i % 5 as varchar)::blob as raw,
                      cast(i as hugeint) * 100000000000000000000 as huge, cast(i % 6 as hugeint) * 100000000000000000000 as few,
                      (i * 7919) % 11 < 5 as hit
               from range(1, 601) r(i)"""
    nid = nodes.add_node(case, "sql", [], {"sql": query}, name="odd")
    count = {"kind": "agg", "agg": "count"}
    hit = {"kind": "share", "where": {"col": "hit", "op": "=", "value": True}}
    for column, values in (("pair", 3), ("wait", 4), ("raw", 5), ("huge", 5), ("few", 6)):
        answer = post(client, case, {"node": nid, "measure": hit, "dims": [{"col": column}], "time": False})
        assert answer.status_code == 200, column
        (card,) = answer.json()["dims"]
        assert card["values"] == values and sum(segment["n"] for segment in card["segments"]) == 600, column
        for segment in card["segments"]:
            drilled = post(client, case, {"node": nid, "measure": count, "path": [segment["filter"]], "dims": [], "time": False})
            assert drilled.status_code == 200 and drilled.json()["rows"]["here"] == segment["n"], (column, segment["label"])
    labels = [segment["label"] for segment in post(client, case, {"node": nid, "measure": hit, "dims": [{"col": "pair"}], "time": False}).json()["dims"][0]["segments"]]
    assert sorted(labels) == ["[0, 1]", "[1, 1]", "[2, 1]"]
    total = post(client, case, {"node": nid, "measure": {"kind": "agg", "agg": "sum", "col": "huge"}, "time": False})
    assert total.status_code == 200 and total.json()["here"]["value"] == pytest.approx(600 * 601 / 2 * 1e20)


def test_a_count_of_rows_does_not_call_its_bars_luck(case):
    """Rows is the first measure Explore opens with. Every row counts 1, so no segment has a gap to
    judge: its label says so instead of "gaps this size appear by luck; likely range +0 to +0"."""
    cells = [[["a", "b", "c"][i % 3], "yes"] for i in range(300)]
    nid = add_table(case, "plain", ["kind", "ok"], cells, types={"ok": "bool"})
    for measure in ({"kind": "agg", "agg": "count"}, {"kind": "share", "where": {"col": "ok", "op": "=", "value": True}}):
        out = ask(case, nid, measure, dims=[{"col": "kind"}])
        for segment in out["dims"][0]["segments"]:
            noise = segment["noise"]
            assert noise["label"] == "noise" and noise["evidence"]["why"] == [noise["text"]]
            assert noise["text"] == "No gap to judge: the measure is the same on every row here, so segments differ only in size."
        assert [standout["sentence"] for standout in out["standouts"]] == ["No single cut explains much."]


# ---------------------------------------------------------------- nested conditions in a "% of rows where"


def three_valued(model, row):
    """True / False / None (cannot be judged) for a condition on a row of the little table below."""
    if "all" in model:
        parts = [three_valued(part, row) for part in model["all"]]
        return False if False in parts else None if None in parts else True
    if "any" in model:
        parts = [three_valued(part, row) for part in model["any"]]
        return True if True in parts else None if None in parts else False
    if "not" in model:
        inner = three_valued(model["not"], row)
        return None if inner is None else not inner
    cell = row[model["col"]]
    if model["op"] == "is_blank":
        return cell is None
    if cell is None:
        return None
    return (cell == model["value"]) == (model["op"] == "=")


X_IS_A, X_NOT_B = {"col": "x", "op": "=", "value": "a"}, {"col": "x", "op": "!=", "value": "b"}
Y_YES, Z_BLANK = {"col": "y", "op": "=", "value": True}, {"col": "z", "op": "is_blank"}
NESTED = [
    {"all": [X_IS_A, Y_YES]},
    {"any": [X_IS_A, Y_YES]},
    {"not": {"all": [X_IS_A, Y_YES]}},
    {"all": [{"any": [X_IS_A, Y_YES]}, X_NOT_B]},
    {"any": [{"all": [X_NOT_B, {"not": Y_YES}]}, Z_BLANK]},
    {"all": [{"any": [{"not": {"all": [X_IS_A, Z_BLANK]}}, Y_YES]}, {"any": [X_NOT_B, {"not": Z_BLANK}]}]},
    {"all": [{"all": [{"all": [X_IS_A]}]}]},
]


@pytest.mark.parametrize("where", NESTED, ids=[str(i) for i in range(len(NESTED))])
def test_a_joined_condition_is_judged_where_a_blank_cannot_change_its_outcome(case, where):
    values = [(x, y, z) for x in ("a", "b", "c", None) for y in (True, False, None) for z in ("k", None)]
    rows = [{"x": x, "y": y, "z": z} for x, y, z in values] * 3
    cells = [[row["x"], None if row["y"] is None else "yes" if row["y"] else "no", row["z"]] for row in rows]
    nid = add_table(case, "little", ["x", "y", "z"], cells, types={"y": "bool"})
    out = ask(case, nid, {"kind": "share", "where": where}, dims=[])
    told = [three_valued(where, row) for row in rows]
    assert out["here"]["n"] == sum(outcome is not None for outcome in told)
    assert out["here"]["a"] == sum(outcome is True for outcome in told)
    assert out["here"]["left_out"]["rows"] == told.count(None)
    kept = ask(case, nid, {"kind": "agg", "agg": "count"}, scope=out["measure"]["keep"], dims=[])  # keep says the same rows
    assert kept["rows"]["scope"] == out["here"]["n"]


def test_a_deeply_nested_condition_stays_small_and_quick(client, case):
    """The rows a nested condition can be judged on used to double with every level of nesting:
    megabytes of SQL at 14 levels, no answer at 25. Now it grows with the condition itself."""
    nid, rows = orders(case)
    where = {"col": "late", "op": "=", "value": True}
    for _ in range(25):
        where = {"all": [where, {"col": "tier", "op": "!=", "value": "none"}]}
    answer = post(client, case, {"node": nid, "measure": {"kind": "share", "where": where}, "dims": [], "time": False})
    assert answer.status_code == 200
    out = answer.json()
    assert out["here"]["a"] == sum(row["late"] for row in rows) and out["here"]["n"] == len(rows)
    assert len(str(out["measure"]["keep"])) < 20_000 and out["ms"] < 2000
    for _ in range(10):
        where = {"all": [where]}
    refused = post(client, case, {"node": nid, "measure": {"kind": "share", "where": where}})
    assert refused.status_code == 400 and refused.json()["error"]["message"] == "That request is nested too deeply to read."


# ---------------------------------------------------------------- the timeline picked by default


def test_the_timeline_picked_is_not_one_the_measure_is_worked_out_from(practice):
    """ "Delivered after it was promised" by delivery date climbs by itself, and by promised date
    the step is blurred. Left to pick, Explore takes the date the measure does not use: ship date."""
    case, nid = practice
    delivered = {"col": "status", "op": "=", "value": "Delivered"}
    late = {"kind": "ratio", "name": "Late rate", "num": {"agg": "count", "where": {"all": [delivered, {"sql": "delivered_date > promised_date"}]}},
            "den": {"agg": "count", "where": delivered}}  # fmt: skip
    out = ask(case, nid, late, time=None, dims=[])
    assert out["suggest"]["time_cols"] == ["ship_date", "promised_date", "delivered_date"]
    assert (out["trend"]["col"], out["trend"]["grain"]) == ("ship_date", "day")
    verdict = out["trend"]["verdict"]
    assert (verdict["kind"], verdict["at"], verdict["label"]) == ("jump", "2026-03-09", "solid")
    assert out["suggest"]["split_at"] == "2026-03-09"
    rows = ask(case, nid, {"kind": "agg", "agg": "count"}, time=None, dims=[])  # no date in the measure: most different values first
    assert rows["suggest"]["time_cols"] == ["promised_date", "delivered_date", "ship_date"] and rows["trend"]["col"] == "promised_date"
    asked = ask(case, nid, late, time={"col": "delivered_date", "grain": None}, dims=[])  # still there when asked for
    assert asked["trend"]["col"] == "delivered_date"


def test_the_columns_a_free_condition_names_are_not_offered_as_dimensions(case):
    rng = random.Random(8)
    cells = [[rng.choice("pqr"), f"{rng.uniform(5, 500):.2f}", rng.randint(1, 30), f"{rng.uniform(1, 90):.1f}"] for _ in range(600)]
    nid = add_table(case, "lines", ["kind", "cost", "units", "weight"], cells, types={"cost": "decimal", "units": "int", "weight": "decimal"})
    out = ask(case, nid, {"kind": "share", "where": {"sql": 'cost > "units" * 10'}})
    assert sorted(card["label"] for card in out["dims"]) == ["kind", "weight range"]
    assert sorted((item["col"], item["why"]) for item in out["skipped"]) == [("cost", "measure"), ("units", "measure")]
