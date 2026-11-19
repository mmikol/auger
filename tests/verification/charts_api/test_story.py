"""Headlines and facts (`charts.chart_story`), the words numbers are put in, and the practice
case: a pinned "late rate by carrier" has Kestrel Logistics on top (truth.json)."""

from __future__ import annotations

import csv
import json
import random
import subprocess
from pathlib import Path
from typing import Iterator

import pytest

from app import charts, dims, explore
from app.case import Case
from tests.helpers import add_step, add_table
from tests.verification.charts_api.test_kit import (
    CHANNEL,
    COST,
    LATE,
    REGION,
    ROWS,
    SPLIT,
    SPLIT_DAY,
    TOTAL_COST,
    book,  # noqa: F401 - fixture
    grouped,
    late_rate,
    total_cost,
)

REPO = Path(__file__).resolve().parents[3]
NODE = REPO / ".venv" / "lib" / "python3.12" / "site-packages" / "playwright" / "driver" / "node"
RENDER = REPO / "app" / "static" / "js" / "charts" / "render.js"
SAMPLE = REPO / "tests" / "fixtures" / "late_deliveries"
TRUTH = json.loads((SAMPLE / "truth.json").read_text())
Book = tuple[Case, str, list[dict]]


def story(book: Book, **spec: object) -> tuple[dict, str, dict]:  # noqa: F811
    case, nid, _ = book
    spec = {"node": nid, **spec}
    data = charts.chart_data(case, spec)
    facts, headline = charts.chart_story(spec, data)
    assert all(set(fact) == {"key", "text", "value"} for fact in facts)
    return {fact["key"]: fact["text"] for fact in facts}, headline, data


# ---------------------------------------------------------------- numbers in words


@pytest.mark.parametrize(
    "value, fmt, text",
    [
        (0.4723, "percent", "47%"), (0.0712, "percent", "7.1%"), (0.0995, "percent", "10%"), (0.09949, "percent", "9.9%"),
        (1.0, "percent", "100%"), (0.0, "percent", "0%"), (-0.031, "percent", "-3.1%"), (0.125, "percent", "13%"),
        (756, "number", "756"), (9999, "number", "9,999"), (24123.4, "number", "24.1k"), (1234567, "number", "1.2M"),
        (12.345, "number", "12.3"), (0.125, "number", "0.13"), (150.6, "number", "151"), (-0.001, "number", "0"), (0.575, "percent", "58%"), (0.285, "number", "0.29"), (-0.002, "currency", "0"),
        (184300, "currency", "184k"), (12.5, "currency", "12.5"), (-1250000, "currency", "-1.3M"), (0, "currency", "0"),
        (None, "number", ""), (float("nan"), "percent", ""), (True, "number", ""),
    ],
)  # fmt: skip
def test_say(value: object, fmt: str, text: str) -> None:
    assert charts.say(value, fmt) == text


@pytest.mark.parametrize(
    "value, fmt, text",
    [
        (0.411, "percent", "+41.1 points"), (-0.07, "percent", "-7 points"), (0.01, "percent", "+1 point"), (0.0, "percent", "0 points"),
        (756, "number", "+756"), (-41200, "currency", "-41.2k"), (0.0004, "percent", "0 points"), (None, "percent", ""),
        (-0.004, "number", "0"), (0.575, "percent", "+57.5 points"), (0.285, "number", "+0.29"),
    ],
)  # fmt: skip
def test_say_change(value: object, fmt: str, text: str) -> None:
    assert charts.say_change(value, fmt) == text


@pytest.mark.skipif(not NODE.exists(), reason="the node binary bundled with Playwright is not installed")
def test_headline_numbers_read_exactly_as_the_chart_labels_them() -> None:
    """One formatter in two languages: `say` / `say_change` against render.js `formatters`."""
    rng = random.Random(5)
    values = [0.0, 0.0995, 0.09949999, 0.125, 0.005, 0.995, 1.0, 99.95, 100.0, 9999.5, 10000.0, 99950.0, 999999.0, 1e6, 2.5e9, 7.25e12]
    values += [rng.uniform(-1.5, 1.5) for _ in range(150)] + [rng.uniform(-50000, 50000) for _ in range(150)]
    values += [round(rng.uniform(0, 1), 3) for _ in range(100)] + [float(rng.randint(-10**7, 10**9)) for _ in range(100)]
    values += [rng.lognormvariate(8, 6) for _ in range(100)]
    script = (
        f"import {{ formatters }} from {json.dumps(RENDER.as_uri())};"
        "const values = JSON.parse(process.argv[1]); const out = {};"
        "for (const format of ['percent', 'currency', 'number']) { const f = formatters(format);"
        " out[format] = values.map((v) => [f.fmt(v), f.fmtDelta(v)]); }"
        "console.log(JSON.stringify(out));"
    )
    ran = subprocess.run([str(NODE), "--input-type=module", "-e", script, json.dumps(values)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stderr
    drawn = json.loads(ran.stdout)
    for fmt, texts in drawn.items():
        for value, (plain, signed) in zip(values, texts):
            minus_nothing = plain.lstrip("-$").rstrip("%") == "0"  # the browser writes "-0%" for a tiny negative
            assert charts.say(value, fmt) == (plain.replace("-", "") if minus_nothing else plain), (value, fmt)
            nothing = not any(digit in signed for digit in "123456789")  # ... and "+0 points" for a tiny rise
            assert charts.say_change(value, fmt) == (signed.lstrip("+-") if nothing else signed), (value, fmt)


def test_date_range() -> None:
    from datetime import date

    assert charts.date_range(date(2026, 2, 2), date(2026, 3, 29)) == "Feb 2 - Mar 29 2026"
    assert charts.date_range(date(2025, 12, 28), date(2026, 3, 29)) == "Dec 28 2025 - Mar 29 2026"
    assert charts.date_range(date(2026, 3, 9), date(2026, 3, 9)) == "Mar 9 2026"


def test_fingerprint_ignores_float_noise_and_sees_a_real_change() -> None:
    data = {"rows": [{"key": "a", "value": 0.1 + 0.2, "n": 3}], "overall": {"value": 1234567.891}, "source": "t, 3 rows"}
    noisy = {"rows": [{"key": "a", "value": 0.3, "n": 3}], "overall": {"value": 1234567.891 * (1 + 1e-13)}, "source": "t, 4 rows"}
    assert charts.fingerprint(data) == charts.fingerprint(noisy)
    for change in ({"rows": [{"key": "a", "value": 0.3001, "n": 3}]}, {"rows": [{"key": "b", "value": 0.3, "n": 3}]},
                   {"rows": [{"key": "a", "value": 0.3, "n": 4}]}, {"overall": {"value": 1234568.9}}):  # fmt: skip
        assert charts.fingerprint({**data, **change}) != charts.fingerprint(data)


# ---------------------------------------------------------------- headlines, type by type


def test_bar_of_a_rate_names_the_top_segment_against_the_rest(book: Book) -> None:  # noqa: F811
    rows = book[2]
    facts, headline, _ = story(book, type="bar", measure=LATE, x={"col": REGION})
    north = [row for row in rows if row[REGION] == "north"]
    rest = [row for row in rows if row[REGION] != "north"]
    value, other = late_rate(north), late_rate(rest)
    assert facts == {"top": "north", "value": charts.say(value, "percent"), "rest": charts.say(other, "percent"),
                     "gap": charts.say_change(value - other, "percent")}  # fmt: skip
    points = charts.say_change(value - other, "percent", signed=False)
    assert headline == f"north has a late rate of {charts.say(value, 'percent')}, {points} above the rest"


def test_a_thin_segment_is_never_the_one_on_top(book: Book) -> None:  # noqa: F811
    rows = book[2]
    measure = {"kind": "agg", "agg": "avg", "col": "units", "name": "Average units"}
    facts, headline, data = story(book, type="bar", measure=measure, x={"col": REGION})
    solid = {found["label"]: found["value"] for found in data["rows"] if found["n"] >= charts.THIN}
    assert "tiny" not in solid and len(solid) == len(data["rows"]) - 1
    top = max(solid, key=solid.get)
    assert facts["top"] == top and headline.startswith(f"{top} has an average units of ")
    assert headline.endswith(" the overall figure") and "rest" in facts
    marked, headline, _ = story(book, type="bar", measure=measure, x={"col": REGION}, highlight=["tiny"])
    assert marked["segment"] == "tiny" and marked["top"] == top and headline.startswith("tiny has an average units of ")
    assert len([row for row in rows if row[REGION] == "tiny"]) < charts.THIN


def test_bar_of_a_total_tells_the_share(book: Book) -> None:  # noqa: F811
    rows = book[2]
    facts, headline, _ = story(book, type="bar", measure=TOTAL_COST, x={"col": CHANNEL})
    by_channel = {key: total_cost(found) for key, found in grouped(rows, lambda row: row[CHANNEL]).items()}
    top = max(by_channel, key=by_channel.get)
    share = charts.say(by_channel[top] / total_cost(rows), "percent")
    assert facts == {"top": top, "value": charts.say(by_channel[top], "number"), "share": share}
    assert headline == (f"{top} accounts for {share} of total {COST} "
                        f"({charts.say(by_channel[top], 'number')} of {charts.say(total_cost(rows), 'number')})")  # fmt: skip


def test_line_tells_the_verdict_of_explore(book: Book) -> None:  # noqa: F811
    case, nid, _ = book
    weekly = {"type": "line", "measure": LATE, "x": {"col": "day", "grain": "week"}, "series": {"col": REGION}, "highlight": ["north"]}
    facts, headline, data = story(book, **weekly)
    asked = {"node": nid, "measure": LATE, "path": [{"col": REGION, "op": "=", "value": "north"}], "time": {"col": "day", "grain": "week"}, "dims": [{"col": CHANNEL}]}
    told = explore.explore(case, asked)["trend"]["verdict"]
    assert told["kind"] == "jump"  # the step planted for north
    assert data["verdict"] == {"kind": "jump", "at": told["at"], "before": told["before"], "after": told["after"],
                               "sentence": told["sentence"], "series": "north"}  # fmt: skip
    before, after = charts.say(told["before"], "percent"), charts.say(told["after"], "percent")
    when = dims.dim_label({"col": "day", "grain": "week"}, told["at"])
    assert headline == f"Late rate for north stepped up around {when}: {before} → {after}"
    assert facts == {"segment": "north", "at": when, "before": before, "after": after, "change": charts.say_change(told["after"] - told["before"], "percent")}
    assert told["after"] - told["before"] > 0.15 and "Feb" in when


def test_line_without_a_verdict_tells_only_its_range(book: Book) -> None:  # noqa: F811
    facts, headline, data = story(book, type="line", measure=LATE, x={"col": "day", "grain": "month"}, series={"col": REGION}, highlight=["north"])
    north = next(line for line in data["series"] if line["key"] == "north")
    low, high = charts.say(min(north["values"]), "percent"), charts.say(max(north["values"]), "percent")
    assert data["verdict"]["kind"] == "none" and data["verdict"]["series"] == "north"  # four months are too few to judge
    assert facts == {"segment": "north", "low": low, "high": high}
    assert headline == f"Late rate for north runs between {low} and {high} by month of day"
    median = {"kind": "agg", "agg": "median", "col": COST}  # nothing Explore can judge: no verdict at all
    facts, headline, data = story(book, type="line", measure=median, x={"col": "day", "grain": "week"})
    assert "verdict" not in data and set(facts) == {"low", "high"}
    assert headline == f"Median {COST} runs between {facts['low']} and {facts['high']} by week of day"
    by_channel = story(book, type="line", measure=ROWS, x={"col": CHANNEL})  # not a timeline
    assert "verdict" not in by_channel[2] and by_channel[1].startswith("Rows runs between ")


def test_stacked_total_tells_the_largest_part(book: Book) -> None:  # noqa: F811
    rows = book[2]
    facts, headline, _ = story(book, type="stacked", measure=ROWS, x={"col": "day", "grain": "month"}, series={"col": CHANNEL})
    by_channel = grouped(rows, lambda row: row[CHANNEL])
    top = max(by_channel, key=lambda key: len(by_channel[key]))
    assert facts["top"] == top and facts["value"] == f"{len(by_channel[top]):,}"
    assert headline == f"{top} accounts for {charts.say(len(by_channel[top]) / len(rows), 'percent')} of rows ({len(by_channel[top]):,} of 3,000)"


def test_heatmap_tells_the_hottest_solid_cell(book: Book) -> None:  # noqa: F811
    rows = book[2]
    facts, headline, _ = story(book, type="heatmap", measure=LATE, x={"col": CHANNEL}, series={"col": REGION})
    pairs = {key: found for key, found in grouped(rows, lambda row: (row[REGION], row[CHANNEL])).items() if len(found) >= charts.THIN}
    region, channel = max(pairs, key=lambda key: late_rate(pairs[key]))
    value = late_rate(pairs[region, channel])
    assert facts["top"] == f"{channel} on {region}" and facts["value"] == charts.say(value, "percent")
    gap = charts.say_change(value - late_rate(rows), "percent", signed=False)
    assert headline == f"{channel} on {region} has a late rate of {charts.say(value, 'percent')}, {gap} above the overall figure"


def test_waterfall_bridge_and_dumbbell_tell_the_change(book: Book) -> None:  # noqa: F811
    rows = [row for row in book[2] if row["late"] is not None]
    judged = {"col": "late", "op": "not_blank"}
    before, after = late_rate([row for row in rows if row["day"] < SPLIT_DAY]), late_rate([row for row in rows if row["day"] >= SPLIT_DAY])
    a, b, moved = charts.say(before, "percent"), charts.say(after, "percent"), charts.say_change(after - before, "percent", signed=False)

    facts, headline, data = story(book, type="waterfall", measure=LATE, x={"col": REGION}, compare=SPLIT, filter=judged)
    step = next(found for found in data["steps"] if found["key"] == "north")["delta"]
    assert facts == {"top": "north", "start": a, "end": b, "change": f"+{moved}", "step": charts.say_change(step, "percent")}
    assert headline == f"Late rate rose by {moved}, from {a} to {b}; north added {charts.say_change(step, 'percent', signed=False)}"

    facts, headline, data = story(book, type="bridge", measure=LATE, x={"col": REGION}, compare=SPLIT, filter=judged)
    rate, mix = charts.say_change(data["rate"], "percent"), charts.say_change(data["mix"], "percent")
    assert facts == {"start": a, "end": b, "change": f"+{moved}", "rate": rate, "mix": mix}
    assert headline == (f"Of the {moved.replace(' points', '-point')} rise in late rate, {rate} is the same segments performing differently "
                        f"and {mix} is a shift in where volume goes")  # fmt: skip

    facts, headline, data = story(book, type="dumbbell", measure=LATE, x={"col": REGION}, compare=SPLIT, filter=judged)
    north = next(found for found in data["rows"] if found["key"] == "north")
    assert facts["top"] == "north" and (facts["before"], facts["after"]) == (charts.say(north["a"], "percent"), charts.say(north["b"], "percent"))
    assert headline == f"Late rate for north rose from {facts['before']} to {facts['after']}"


def test_hist_number_and_the_charts_without_a_story(book: Book) -> None:  # noqa: F811
    facts, headline, data = story(book, type="hist", x={"col": "units"})
    assert facts == {"median": charts.say(data["median"], "number"), "mean": charts.say(data["mean"], "number")}
    assert headline == f"Half of the rows have units under {facts['median']}; the average is {facts['mean']}"

    facts, headline, data = story(book, type="number", measure=LATE, measures=[ROWS], compare=SPLIT)
    rate = data["items"][0]
    assert facts == {"value": charts.say(rate["value"], "percent"), "value2": charts.say(data["items"][1]["value"], "number"),
                     "change": charts.say_change(rate["delta"]["value"], "percent")}  # fmt: skip
    before = charts.say(rate["value"] - rate["delta"]["value"], "percent")
    assert headline == (f"Late rate is {facts['value']} since Feb 19, 2026, up {charts.say_change(rate['delta']['value'], 'percent', signed=False)} "
                        f"from {before} before Feb 19, 2026")  # fmt: skip

    assert story(book, type="scatter", x={"col": "units"}, y={"col": COST}, title="Cost against units")[:2] == ({}, "Cost against units")
    assert story(book, type="table", columns=["id"], subtitle="The first rows")[:2] == ({}, "The first rows")
    nothing = {"col": "units", "op": ">", "value": 1000}
    assert story(book, type="bar", measure=LATE, x={"col": REGION}, filter=nothing, title="Nothing here")[:2] == ({}, "Nothing here")
    assert story(book, type="bar", measure=LATE, x={"col": REGION}, filter=nothing)[:2] == ({}, "Late rate")


# ---------------------------------------------------------------- the practice case


DELIVERED = {"col": "status", "op": "=", "value": "Delivered"}
LATE_RATE = {"kind": "ratio", "name": "Late rate", "num": {"agg": "count", "where": {"all": [DELIVERED, {"sql": "delivered_date > promised_date"}]}},
             "den": {"agg": "count", "where": DELIVERED}}  # fmt: skip
DATES = {"to": "date", "formats": ["%Y-%m-%d", "%m/%d/%Y"]}


@pytest.fixture(scope="module")
def practice(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Case, str]]:
    """The practice shipments with the traps of truth.json cleaned by recipe steps."""
    case = Case.create(tmp_path_factory.mktemp("practice") / "cases" / "c_practice", "Late deliveries")
    with open(SAMPLE / "shipments.csv", newline="") as handle:
        header, *rows = list(csv.reader(handle))
    numbers = {"units": {"to": "int"}, "weight": {"to": "decimal"}, "freight_cost": {"to": "decimal", "clean": True}}
    nid = add_table(case, "shipments", header, rows, types={**{name: DATES for name in ("ship_date", "promised_date", "delivered_date")}, **numbers})
    add_step(case, nid, "dedupe", keys=None, keep="first")
    add_step(case, nid, "dedupe", keys=["shipment_id"], keep="last")
    add_step(case, nid, "text", cols=["carrier", "status"], fn="trim")
    typos = {"Summit parcel": "Summit Parcel", "KESTREL LOGISTICS": "Kestrel Logistics", "Kestrel Logisitcs": "Kestrel Logistics"}
    add_step(case, nid, "map_values", col="carrier", map=typos)
    add_step(case, nid, "map_values", col="status", map={"DELIVERED": "Delivered", "delivered": "Delivered"})
    yield case, nid
    case.close()


def test_practice_late_rate_by_carrier_pins_with_kestrel_on_top(practice: tuple[Case, str]) -> None:
    case, nid = practice
    spec = {"type": "bar", "node": nid, "measure": LATE_RATE, "x": {"col": "carrier"}, "filter": DELIVERED, "reference": {"kind": "overall"}}
    out = charts.pin(case, {"chart": spec, "explore": {"node": nid, "measure": LATE_RATE, "scope": DELIVERED}, "slide": "sl2"})
    chart = out["chart"]
    facts = {fact["key"]: fact for fact in chart["facts"]}
    assert facts["top"]["value"] == "Kestrel Logistics" and facts["gap"]["value"] > 0.1
    assert chart["headline"] == "Kestrel Logistics has a late rate of 20%, 14.2 points above the rest"
    assert chart["source"] == f"shipments, {TRUTH['delivered_shipments']:,} rows, Feb 2 - Mar 29 2026"
    assert out["deck"]["slides"][1]["title"] == chart["headline"] and out["deck"]["title"] == "Late deliveries"
    data = charts.chart_data(case, spec)
    assert data["rows"][0]["label"] == "Kestrel Logistics" and data["format"] == "percent"
    assert round(data["overall"]["value"], 4) == TRUTH["late_rate"]["overall"] and data["overall"]["n"] == TRUTH["delivered_shipments"]
    for period, at in (("before", "<"), ("after", ">=")):
        part = charts.chart_data(case, {**spec, "filter": {"all": [DELIVERED, {"col": "ship_date", "op": at, "value": TRUTH["period"]["change_date"]}]}})
        told = {row["label"]: (row["n"], round(row["value"], 4)) for row in part["rows"]}
        assert told == {key: (found["n"], found["late_rate"]) for key, found in TRUTH["late_rate_by_carrier"][period].items()}
    assert charts.status(case)["charts"][chart["id"]]["status"] == "ok"


def test_practice_planted_pairing_and_step(practice: tuple[Case, str]) -> None:
    case, nid = practice
    planted = TRUTH["planted_segment"]
    since = {"all": [DELIVERED, {"col": "ship_date", "op": ">=", "value": planted["from"]}]}
    base = {"node": nid, "measure": LATE_RATE, "filter": since}
    heat = {**base, "type": "heatmap", "x": {"col": "origin_dc"}, "series": {"col": "carrier"}}
    data = charts.chart_data(case, heat)
    hot = max(data["cells"], key=lambda found: found[2] if found[3] >= charts.THIN else 0)
    assert hot[:2] == [planted["origin_dc"], planted["carrier"]] and hot[3] == planted["delivered_after"]
    assert round(hot[2], 4) == planted["late_rate_after"]
    facts, headline = charts.chart_story(heat, data)
    assert headline == "Reno NV on Kestrel Logistics has a late rate of 47%, 34.8 points above the overall figure"

    split = {"kind": "split", "col": "ship_date", "at": planted["from"]}
    moved = charts.chart_data(case, {**base, "filter": DELIVERED, "type": "dumbbell", "x": {"col": "carrier"}, "compare": split})
    kestrel = moved["rows"][0]
    assert kestrel["label"] == "Kestrel Logistics" and (kestrel["n_a"], kestrel["n_b"]) == (2137, 2043)
    assert (round(kestrel["a"], 4), round(kestrel["b"], 4)) == (0.0781, 0.3358)
    bridge = charts.chart_data(case, {**base, "filter": DELIVERED, "type": "bridge", "x": {"col": "carrier"}, "compare": split})
    assert (round(bridge["start"]["value"], 4), round(bridge["end"]["value"], 4)) == (TRUTH["late_rate"]["before"], TRUTH["late_rate"]["after"])
    assert abs(bridge["mix"] + bridge["rate"] - (bridge["end"]["value"] - bridge["start"]["value"])) < 1e-12
    assert bridge["by_segment"][0]["label"] == "Kestrel Logistics"
