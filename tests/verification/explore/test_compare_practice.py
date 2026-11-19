"""The practice EDA through a comparison, the hot-spot test and Size it, against truth.json:
before / after 2026-03-09 the late rate goes 6.6% -> 12.4%, the driver is Kestrel Logistics at
Reno NV, and closing that gap is worth 547.9 late shipments in three weeks, $2,282.73 a week at
$12.50 per late shipment.
"""

from __future__ import annotations

import pytest

from app import explore, explore_size
from tests.verification.explore.test_explore_practice import KESTREL, LATE_RATE, PLANTED, RENO, SINCE, STEP, TRUTH, ask, near, segments

SPLIT = {"kind": "split", "col": "ship_date", "at": STEP}


def close(got, want) -> bool:
    return got == pytest.approx(want, rel=1e-9, abs=1e-12)


def test_before_and_after_the_step(practice):
    out = ask(practice, compare=SPLIT)
    told = out["compare"]
    assert (told["a"]["label"], told["b"]["label"]) == ("before Mar 9, 2026", "since Mar 9, 2026")
    assert near(told["a"]["value"], TRUTH["late_rate"]["before"]) and near(told["b"]["value"], TRUTH["late_rate"]["after"])
    assert told["a"]["n"] + told["b"]["n"] == TRUTH["delivered_shipments"] and told["both"] == 0 and told["per"] is None
    assert told["sentence"].startswith("% of delivered shipments that were late went 6.6% → 12.4% (+5.9 points). Reno NV accounts for")
    assert told["noise"]["label"] == "solid"
    assert told["noise"]["text"] == "Solid: 8,723 rows vs 14,770; worse in 643 of 735 day-to-day pairings."
    assert out["here"]["n"] == TRUTH["delivered_shipments"]  # the headline number stays the whole path


def test_the_drivers_are_kestrel_and_reno(practice):
    out = ask(practice, compare=SPLIT)
    kinds = [standout["kind"] for standout in out["standouts"]]
    assert kinds == ["change", "change", "segment", "segment"]
    drivers = segments(out)
    assert {RENO["value"]: RENO, KESTREL["value"]: KESTREL} == {standout["filter"]["value"]: standout["filter"] for standout in drivers}
    kestrel = next(standout for standout in drivers if standout["filter"] == KESTREL)
    assert kestrel["sentence"] == (
        "Kestrel Logistics: 7.8% → 33.6% (+25.8 points), 14% → 23% of rows where status = \"Delivered\". +5.9 points of the +5.9 points overall."
    )
    assert kestrel["noise"]["label"] == "solid" and kestrel["chart"]["type"] == "dumbbell"
    assert kestrel["chart"]["compare"] == SPLIT and kestrel["chart"]["highlight"] == ["Kestrel Logistics"]

    inside = ask(practice, path=[KESTREL], compare=SPLIT)
    assert [standout["filter"] for standout in segments(inside)] == [RENO]
    assert inside["compare"]["sentence"] == (
        "% of delivered shipments that were late went 7.8% → 33.6% (+25.8 points). Reno NV accounts for +22.6 points (88%)."
    )
    assert inside["compare"]["guard"]["label"] == "holds"


@pytest.mark.parametrize("column, table", [("carrier", "late_rate_by_carrier"), ("origin_dc", "late_rate_by_dc"), ("service_level", "late_rate_by_service")])
def test_every_twin_bar_matches_truth_and_every_bridge_adds_up(practice, column, table):
    out = ask(practice, compare=SPLIT, dims=[{"col": column}])
    card, delta = out["dims"][0], out["compare"]["delta"]
    for segment in card["segments"]:
        cmp, before, after = segment["cmp"], TRUTH[table]["before"][segment["key"]], TRUTH[table]["after"][segment["key"]]
        assert (round(cmp["a_value"], 4), round(cmp["b_value"], 4)) == (before["late_rate"], after["late_rate"])
        if column == "carrier":
            shares = TRUTH["carrier_share_of_delivered"]
            assert (round(cmp["a_share"], 4), round(cmp["b_share"], 4)) == (shares["before"][segment["key"]], shares["after"][segment["key"]])
    assert close(card["bridge"]["like_for_like"] + card["bridge"]["mix"], delta) and close(card["bridge"]["delta"], delta)
    assert close(sum(segment["cmp"]["contribution"] for segment in card["segments"]), delta)
    assert card["bridge"]["volume"] is None


def test_the_hot_spot_is_kestrel_out_of_reno(practice):
    out = ask(practice)
    first = out["pairs"][0]
    assert first["dims"] == [{"col": "origin_dc"}, {"col": "carrier"}] and first["noise"]["label"] == "solid"
    assert first["sentence"] == (
        "Reno NV + Kestrel Logistics: 31.5% (Reno NV elsewhere 6.0%, others on Kestrel Logistics 7.6%)."
    )
    assert first["cells"][0]["filter"] == [RENO, KESTREL] and first["cells"][0]["n"] == 2239
    assert first["chart"]["type"] == "heatmap" and first["chart"]["highlight"] == ["Reno NV", "Kestrel Logistics"]
    since = ask(practice, scope=SINCE)["pairs"][0]["cells"][0]
    assert since["n"] == PLANTED["delivered_after"] and near(since["value"], PLANTED["late_rate_after"])


def size(practice, **changes):
    case, nid = practice
    body = {"node": nid, "measure": LATE_RATE, "scope": None, "path": [KESTREL, RENO], "benchmark": "rest", "unit_cost": 12.5,
            "unit_name": "late shipment"}  # fmt: skip
    return explore_size.size(case, {**body, **changes})


@pytest.mark.parametrize(
    "changes",
    [{}, {"path": [KESTREL, RENO, SINCE]}, {"scope": SINCE, "since_jump": False}, {"time": {"col": "ship_date", "grain": "day"}}],
    ids=["the step is found", "the path says since", "the scope says since", "by day"],
)
def test_sizing_reproduces_the_planted_answer(practice, changes):
    out = size(practice, **changes)
    assert out["rows"] == PLANTED["delivered_after"] and out["days"] == 7 * PLANTED["weeks_after"]
    assert near(out["level"], PLANTED["late_rate_after"]) and near(out["target"], PLANTED["rest_late_rate_after"])
    assert round(out["gain"], 1) == PLANTED["excess_late_shipments_after"] == 547.9
    assert out["gain"] == out["raw_gain"] and out["gain_half"] == out["gain"] / 2 and not out["overstated"]
    assert close(out["per_week"], out["gain"] / PLANTED["weeks_after"]) and out["per_year"] is None
    assert round(out["money"]["per_week"], 2) == PLANTED["excess_penalty_per_week_usd"] == 2282.73
    assert close(out["money"]["high"], out["gain"] * PLANTED["penalty_per_late_shipment"]) and close(out["money"]["low"], out["money"]["high"] / 2)
    assert out["money"]["per_year"] is None and out["guard"]["label"] == "holds"
    assert out["since"] == (STEP if not changes or "time" in changes else None)
    assert out["sentence"] == (
        "If Kestrel Logistics → Reno NV matched everything else since Mar 9, 2026 (47.2% → 6.2%): about 548 fewer late "
        "shipments in 21 days, 183 a week ($1,141–$2,283)."
    )
    assert out["math"] == (
        "(47.2% here − 6.2% everything else since Mar 9, 2026) × 1,334 of volume = 547.9 late shipments in 21 days; × 7 ÷ 21 = 182.6 a week; "
        "× $12.50 each = $2,283 a week; half-way: 273.9."
    )
    assert "Only 21 days of data: shown per week, not per year." in out["caveats"]
    assert ("Sized on the run-rate since the step, not on the whole period." in out["caveats"]) == (out["since"] is not None)
    texts = [assumption["text"] for assumption in out["assumptions"]]
    assert texts[:3] == ["Benchmark: everything else since Mar 9, 2026", "Volume stays the same", "Cost of one late shipment"]
    assert [assumption["value"] for assumption in out["assumptions"][:3]] == [out["target"], 1334.0, 12.5]


def test_sizing_the_whole_period_when_asked(practice):
    """Without the step the same gap is spread over all 56 days, with a yearly figure and its caveat."""
    out = size(practice, since_jump=False)
    whole = ask(practice, path=[KESTREL, RENO])
    assert out["rows"] == whole["here"]["n"] == 2239 and out["days"] == 56 and out["since"] is None
    assert close(out["raw_gain"], (whole["here"]["value"] - whole["here"]["rest"]["value"]) * 2239)
    assert close(out["per_year"], out["gain"] * 365 / 56) and close(out["per_week"], out["gain"] / 8)
    assert "Assumes the rest of the year looks like these 56 days." in out["caveats"]
