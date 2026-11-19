"""The practice EDA (tests/fixtures/late_deliveries) through Explore, against truth.json.

The fixture cleans the traps with recipe steps first (exact copies, stale "In Transit" copies,
label variants, mixed date formats). Then, with the measure "% of delivered shipments that were
late", the standouts must lead to Kestrel Logistics and Reno NV, the trend must find the step on
2026-03-09, and the path Kestrel + Reno + since the step must give the planted answer.
"""

from __future__ import annotations

import json

import pytest

from app import explore
from tests.verification.explore.conftest import SAMPLE

TRUTH = json.loads((SAMPLE / "truth.json").read_text())
PLANTED = TRUTH["planted_segment"]
STEP = TRUTH["period"]["change_date"]

DELIVERED = {"col": "status", "op": "=", "value": "Delivered"}
LATE = {"sql": "delivered_date > promised_date"}
LATE_RATE = {
    "kind": "ratio",
    "name": "% of delivered shipments that were late",
    "num": {"agg": "count", "where": {"all": [DELIVERED, LATE]}},
    "den": {"agg": "count", "where": DELIVERED},
}
KESTREL = {"col": "carrier", "op": "=", "value": PLANTED["carrier"]}
RENO = {"col": "origin_dc", "op": "=", "value": PLANTED["origin_dc"]}
SINCE = {"col": "ship_date", "op": ">=", "value": STEP}
BEFORE = {"col": "ship_date", "op": "<", "value": STEP}


def ask(practice, **changes):
    case, nid = practice
    request = {"node": nid, "measure": LATE_RATE, "scope": None, "path": [], "dims": None, "compare": None,
               "time": {"col": "ship_date", "grain": "week"}, "extra_measures": []}  # fmt: skip
    return explore.explore(case, {**request, **changes})


def segments(out: dict) -> list[dict]:
    return [standout for standout in out["standouts"] if standout["kind"] == "segment"]


def hot_spots(out: dict) -> list[dict]:
    return [standout for standout in out["standouts"] if standout["kind"] == "hot_spot"]


def near(got: float, want: float) -> bool:
    return round(got, 4) == pytest.approx(want, abs=1e-9)


def test_the_cleaned_table_is_the_true_one(practice):
    out = ask(practice)
    assert out["rows"] == {"scope": TRUTH["files"]["shipments.csv"]["true_shipments"], "here": 24016}
    assert out["here"]["n"] == out["here"]["b"] == TRUTH["delivered_shipments"]
    assert near(out["here"]["value"], TRUTH["late_rate"]["overall"])
    assert out["here"]["left_out"]["rows"] == 24016 - TRUTH["delivered_shipments"]
    assert out["here"]["left_out"]["why"] == 'outside the rows the measure counts (status = "Delivered")'
    assert out["measure"] == {
        "name": "% of delivered shipments that were late",
        "format": "percent",
        "family": "rate",
        "better": "lower",
        "words": 'rows where status = "Delivered" AND delivered_date > promised_date divided by rows where status = "Delivered"',
        "keep": DELIVERED,
    }


def test_the_standouts_lead_to_kestrel_at_reno(practice):
    """Kestrel stands out, and so does Reno - but nearly all of what sets either apart sits where
    they meet, so the combination is told once, in place of both (design 2.10)."""
    top = ask(practice)
    found = hot_spots(top)
    assert len(found) == 1 and segments(top) == []
    assert found[0]["filter"] == [KESTREL, RENO] and found[0]["noise"]["label"] == "solid"
    assert found[0]["sentence"] == (
        "Kestrel Logistics + Reno NV: 31.5% (Kestrel Logistics elsewhere 7.6%, others on Reno NV 6.0%). 95% of what sets Kestrel Logistics apart."
    )
    assert found[0]["chart"]["type"] == "heatmap"
    assert (found[0]["chart"]["x"], found[0]["chart"]["series"]) == ({"col": "origin_dc"}, {"col": "carrier"})
    assert top["dims"][0]["label"] == "carrier" and top["dims"][0]["star"] is True
    assert [card["star"] for card in top["dims"][1:]] == [False] * (len(top["dims"]) - 1)
    kestrel = next(segment for segment in top["dims"][0]["segments"] if segment["key"] == "Kestrel Logistics")
    assert f"{kestrel['value']:.1%} vs {kestrel['rest_value']:.1%}" == "20.4% vs 6.2%" and kestrel["noise"]["label"] == "solid"

    inside_kestrel = ask(practice, path=[KESTREL])
    assert segments(inside_kestrel)[0]["filter"] == RENO
    assert inside_kestrel["dims"][0]["label"] == "origin_dc"

    inside_reno = ask(practice, path=[RENO])
    assert segments(inside_reno)[0]["filter"] == KESTREL


@pytest.mark.parametrize("grain", ["week", "day", None])
def test_the_trend_finds_the_step(practice, grain):
    out = ask(practice, time={"col": "ship_date", "grain": grain})
    trend = out["trend"]
    assert trend["grain"] == (grain or "day")  # 56 days: the finest grain with at most 60 points
    verdict = trend["verdict"]
    assert verdict["kind"] == "jump" and verdict["at"] == STEP
    assert verdict["label"] == ("likely" if grain == "week" else "solid")
    assert verdict["before"] < 0.075 and verdict["after"] > 0.12
    assert out["suggest"]["split_at"] == STEP
    told = next(standout for standout in out["standouts"] if standout["kind"] == "time")
    assert told["filter"] == SINCE
    assert told["sentence"].startswith("% of delivered shipments that were late stepped up around Mar 9, 2026: 6.")
    assert told["chart"]["type"] == "line" and told["chart"]["x"] == {"col": "ship_date", "grain": trend["grain"]}
    unfinished = [point["t"] for point in trend["points"] if point["partial"]]
    cautions = [standout["sentence"] for standout in out["standouts"] if standout["kind"] == "caution"]
    if trend["grain"] == "week":
        assert unfinished == [] and cautions == []
        assert [point["t"] for point in trend["points"]] == [
            "2026-02-02", "2026-02-09", "2026-02-16", "2026-02-23", "2026-03-02", "2026-03-09", "2026-03-16", "2026-03-23",
        ]  # fmt: skip
    else:  # shipments of the last two days were still on the road when the file was exported
        assert unfinished == ["2026-03-28", "2026-03-29"]
        assert cautions == ["2 unfinished days (Mar 28, 2026, Mar 29, 2026) left out of the trend's verdict."]


@pytest.mark.parametrize("path", [[KESTREL], [RENO], [KESTREL, RENO]])
def test_the_step_shows_at_every_level_of_the_drill(practice, path):
    verdict = ask(practice, path=path, time={"col": "ship_date", "grain": None})["trend"]["verdict"]
    assert (verdict["kind"], verdict["at"], verdict["label"]) == ("jump", STEP, "solid")


def test_the_path_reproduces_the_planted_answer(practice):
    """Follow the standouts: the combination told first, then "since the step" inside it."""
    timeline = {"col": "ship_date", "grain": None}
    top = ask(practice, time=timeline)
    kestrel, reno = hot_spots(top)[0]["filter"]
    assert segments(ask(practice, path=[kestrel], time=timeline))[0]["filter"] == reno
    inside = ask(practice, path=[kestrel, reno], time=timeline)
    since = next(standout for standout in inside["standouts"] if standout["kind"] == "time")
    assert (kestrel, reno, since["filter"]) == (KESTREL, RENO, SINCE)

    out = ask(practice, path=[kestrel, reno, since["filter"]], time=timeline)
    here = out["here"]
    assert here["n"] == here["b"] == PLANTED["delivered_after"] == 1334
    assert near(here["value"], PLANTED["late_rate_after"])
    assert f"{here['value']:.1%}" == "47.2%"
    assert here["noise"]["text"] == "Solid: 1,334 rows vs 22,159; worse in 19 of 19 days."
    by_week = ask(practice, path=[kestrel, reno, since["filter"]])
    assert by_week["here"]["noise"]["text"] == "Solid: 1,334 rows vs 22,159; worse in 3 of 3 weeks."

    steps = out["path"]["steps"]
    assert [step["label"] for step in steps] == ["Kestrel Logistics", "Reno NV", "since Mar 9, 2026"]
    assert [step["filter"] for step in steps] == [KESTREL, RENO, SINCE]
    assert steps[-1]["share_of_volume"] == pytest.approx(1334 / TRUTH["delivered_shipments"])
    assert steps[-1]["share_of_problem"] == pytest.approx(round(here["a"]) / round(top["here"]["a"]))
    assert [step["share_of_volume"] for step in steps] == sorted((step["share_of_volume"] for step in steps), reverse=True)
    assert out["path"]["sentence"] == (
        "31% of rows where status = \"Delivered\" AND delivered_date > promised_date come from 5.7% of rows where "
        "status = \"Delivered\": Kestrel Logistics → Reno NV → since Mar 9, 2026."
    )


def test_before_and_after_the_step_match_truth(practice):
    after = ask(practice, scope=SINCE, path=[KESTREL, RENO])
    assert after["here"]["n"] == PLANTED["delivered_after"]
    assert near(after["here"]["value"], PLANTED["late_rate_after"])
    assert near(after["here"]["rest"]["value"], PLANTED["rest_late_rate_after"])
    excess = (after["here"]["value"] - after["here"]["rest"]["value"]) * after["here"]["b"]
    assert round(excess, 1) == PLANTED["excess_late_shipments_after"]

    before = ask(practice, scope=BEFORE, path=[KESTREL, RENO])
    assert near(before["here"]["value"], PLANTED["late_rate_before"])
    assert near(ask(practice, scope=BEFORE)["here"]["value"], TRUTH["late_rate"]["before"])
    assert near(ask(practice, scope=SINCE)["here"]["value"], TRUTH["late_rate"]["after"])


@pytest.mark.parametrize("period, scope", [("before", BEFORE), ("after", SINCE)])
@pytest.mark.parametrize("column, table", [("carrier", "late_rate_by_carrier"), ("origin_dc", "late_rate_by_dc"), ("service_level", "late_rate_by_service")])
def test_every_card_matches_truth(practice, period, scope, column, table):
    out = ask(practice, scope=scope, dims=[{"col": column}])
    card = out["dims"][0]
    assert {segment["key"]: (segment["n"], round(segment["value"], 4)) for segment in card["segments"]} == {
        key: (found["n"], found["late_rate"]) for key, found in TRUTH[table][period].items()
    }
    if column == "carrier":
        assert {segment["key"]: round(segment["share"], 4) for segment in card["segments"]} == TRUTH["carrier_share_of_delivered"][period]


def test_a_share_of_the_delivered_population_gives_the_same_numbers(practice):
    """The other way to say the measure: population "status is Delivered", % of rows where late."""
    share = {"kind": "share", "name": "Late rate", "where": LATE}
    out = ask(practice, measure=share, scope=DELIVERED, path=[KESTREL, RENO, SINCE])
    assert out["rows"] == {"scope": TRUTH["delivered_shipments"], "here": 1334}
    assert out["here"]["n"] == 1334 and near(out["here"]["value"], PLANTED["late_rate_after"])
    assert out["here"]["left_out"] == {"rows": 0, "why": None, "text": None, "filter": None}
    assert out["measure"]["keep"] == {"sql": "(\ndelivered_date > promised_date\n) IS NOT NULL"}
    assert hot_spots(ask(practice, measure=share, scope=DELIVERED))[0]["filter"] == [KESTREL, RENO]


def test_open_shipments_are_left_out_of_a_late_share(practice):
    """Without the population filter, rows with no delivery date cannot be judged: they are left
    out and counted, not treated as on time (design 2.1)."""
    out = ask(practice, measure={"kind": "share", "name": "Late rate", "where": LATE})
    assert out["here"]["n"] == TRUTH["delivered_shipments"]
    assert near(out["here"]["value"], TRUTH["late_rate"]["overall"])
    assert out["here"]["left_out"]["rows"] == 24016 - TRUTH["delivered_shipments"]
    assert out["here"]["left_out"]["text"] == (
        "523 rows left out: delivered_date > promised_date has a blank value"
    )
