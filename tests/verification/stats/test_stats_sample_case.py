"""app.stats end to end on the sample case (tests/fixtures/late_deliveries): from rows to six sums to
every figure, label and sentence - and the planted truth in truth.json comes out the other end.

Only the csv module and app.stats are used; the file's traps (duplicate rows, stale copies, label
variants, two date formats) are cleaned here by hand. If the sample files are missing or have
changed shape, the test is skipped rather than failed."""

from __future__ import annotations

import collections
import csv
import datetime as dt
import json
import pathlib

import pytest

from app.stats import (
    SOLID,
    Sums,
    auto_grain,
    bridge,
    change_noise,
    combination,
    hot_cells,
    jump_sentence,
    same_side_periods,
    segment_noise,
    segment_vs_rest,
    size_it,
    time_verdict,
)

FOLDER = pathlib.Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"


def as_date(text):
    text = text.strip()
    if not text:
        return None
    if "/" in text:
        month, day, year = text.split("/")
        return dt.date(int(year), int(month), int(day))
    return dt.date.fromisoformat(text[:10])


def sums(rows):
    hits = sum(r["late"] for r in rows)
    return Sums.of(len(rows), hits, len(rows), hits, hits, len(rows))


def week_of(day):
    return day - dt.timedelta(day.weekday())


@pytest.fixture(scope="module")
def case():
    if not (FOLDER / "shipments.csv").exists() or not (FOLDER / "truth.json").exists():
        pytest.skip("the sample case is not in this checkout")
    truth = json.loads((FOLDER / "truth.json").read_text())
    with open(FOLDER / "shipments.csv", newline="") as handle:
        last_copy = {row["shipment_id"]: row for row in csv.DictReader(handle)}  # duplicates and stale copies go
    rows = []
    for row in last_copy.values():
        if row["status"].strip().lower() != "delivered":
            continue
        delivered, promised, shipped = (as_date(row[c]) for c in ("delivered_date", "promised_date", "ship_date"))
        if delivered is None or promised is None or shipped is None:
            continue
        carrier = " ".join(row["carrier"].split()).title().replace("Logisitcs", "Logistics")
        rows.append({"late": 1.0 if delivered > promised else 0.0, "ship": shipped, "carrier": carrier, "dc": row["origin_dc"].strip()})
    if len(rows) != truth.get("delivered_shipments"):
        pytest.skip("the sample case has changed shape: this test's cleaning no longer fits it")
    return rows, truth


def test_the_overall_rates_match_the_truth(case):
    rows, truth = case
    change = dt.date.fromisoformat(truth["period"]["change_date"])
    assert sums(rows).value() == pytest.approx(truth["late_rate"]["overall"], abs=5e-5)
    assert sums([r for r in rows if r["ship"] < change]).value() == pytest.approx(truth["late_rate"]["before"], abs=5e-5)
    assert sums([r for r in rows if r["ship"] >= change]).value() == pytest.approx(truth["late_rate"]["after"], abs=5e-5)


def test_the_trend_steps_up_on_the_planted_date(case):
    rows, truth = case
    change = dt.date.fromisoformat(truth["period"]["change_date"])
    first, last = min(r["ship"] for r in rows), max(r["ship"] for r in rows)
    span = (last - first).days + 1
    assert auto_grain(span) == "day"  # 56 days: daily points
    by_day = collections.defaultdict(list)
    for r in rows:
        by_day[r["ship"]].append(r)
    days = [first + dt.timedelta(i) for i in range(span)]
    points = [sums(by_day.get(day, [])) for day in days]
    verdict = time_verdict([p.value() for p in points], rows=[p.n for p in points], min_rows=30)
    assert verdict.kind == "jump" and verdict.label == SOLID and verdict.direction == 1
    assert days[verdict.at] == change
    assert verdict.before == pytest.approx(truth["late_rate"]["before"], abs=0.01)
    assert verdict.after == pytest.approx(truth["late_rate"]["after"], abs=0.015)
    sentence = jump_sentence("Late rate", "9 Mar", f"{verdict.before:.1%}", f"{verdict.after:.1%}")
    assert sentence.startswith("Late rate stepped up around 9 Mar: 6.")


def test_the_planted_segment_gets_the_spec_sentence_and_the_right_size(case):
    rows, truth = case
    planted = truth["planted_segment"]
    change = dt.date.fromisoformat(planted["from"])
    here = [r for r in rows if r["carrier"] == planted["carrier"] and r["dc"] == planted["origin_dc"] and r["ship"] >= change]
    total, seg = sums(rows), sums(here)
    assert seg.n == planted["delivered_after"]
    gap = segment_vs_rest(seg, total)
    assert gap.value == pytest.approx(planted["late_rate_after"], abs=5e-5) and gap.eligible
    assert gap.z_luck == gap.z > 20  # the worse side of a low rate: judged exactly as designed
    by_week, here_by_week = collections.defaultdict(list), collections.defaultdict(list)
    for r in rows:
        by_week[week_of(r["ship"])].append(r)
    for r in here:
        here_by_week[week_of(r["ship"])].append(r)
    k, periods = same_side_periods(
        {w: sums(v) for w, v in here_by_week.items()}, {w: sums(v) for w, v in by_week.items()}, gap.gap
    )
    assert (k, periods) == (planted["weeks_after"], planted["weeks_after"])
    label = segment_noise(gap, better="lower", same_side=k, periods=periods)
    rest = truth["delivered_shipments"] - planted["delivered_after"]
    assert label.label == SOLID
    assert label.text == f"Solid: {planted['delivered_after']:,} rows vs {rest:,}; worse in {k} of {periods} weeks."
    # sizing against everything else since the change: the truth's excess and penalty per week
    others = sums([r for r in rows if r["ship"] >= change]) - seg
    assert others.value() == pytest.approx(planted["rest_late_rate_after"], abs=5e-5)
    sizing = size_it(seg, others.value(), days=7 * planted["weeks_after"], unit_cost=planted["penalty_per_late_shipment"])
    assert sizing.gain == pytest.approx(planted["excess_late_shipments_after"], abs=0.06)
    assert sizing.money["per_week"] == pytest.approx(planted["excess_penalty_per_week_usd"], abs=0.02)
    assert sizing.per_year is None and sizing.codes == ("short",)  # 21 days: per week only


def test_it_is_the_combination_not_the_carrier_or_the_site_alone(case):
    rows, truth = case
    planted = truth["planted_segment"]
    change = dt.date.fromisoformat(planted["from"])
    cells = collections.defaultdict(list)
    for r in rows:
        if r["ship"] >= change:
            cells[(r["carrier"], r["dc"])].append(r)
    table = {key: sums(group) for key, group in cells.items()}
    hot = hot_cells(table, better="lower")
    assert [(h.row, h.col) for h in hot if h.hot] == [(planted["carrier"], planted["origin_dc"])]
    combo = combination(table, hot, row=planted["carrier"])
    assert combo.replaces and combo.share > 0.9
    assert combination(table, hot, col=planted["origin_dc"]).replaces


def test_the_change_is_carried_by_the_planted_carrier(case):
    rows, truth = case
    change = dt.date.fromisoformat(truth["period"]["change_date"])
    before, after = collections.defaultdict(list), collections.defaultdict(list)
    for r in rows:
        (before if r["ship"] < change else after)[r["carrier"]].append(r)
    result = bridge({k: sums(v) for k, v in before.items()}, {k: sums(v) for k, v in after.items()})
    assert result.delta == pytest.approx(truth["late_rate"]["after"] - truth["late_rate"]["before"], abs=1e-4)
    assert result.like_for_like + result.mix == pytest.approx(result.delta, abs=1e-12)
    top = max(result.segments, key=lambda s: abs(s.contribution))
    assert top.key == truth["planted_segment"]["carrier"] and top.contribution == pytest.approx(result.delta, rel=0.1)
    # 5 weeks against 3: too few a side for pairings, so the change is set against the usual swing
    by_week = collections.defaultdict(list)
    for r in rows:
        by_week[week_of(r["ship"])].append(r)
    weeks = sorted(by_week)
    a = sums([r for r in rows if r["ship"] < change])
    b = sums([r for r in rows if r["ship"] >= change])
    label = change_noise(
        a,
        b,
        a_periods=[sums(by_week[w]).value() for w in weeks if w < change],
        b_periods=[sums(by_week[w]).value() for w in weeks if w >= change],
        better="lower",
    )
    assert label.label == "likely" and label.evidence["time_check"] == "swing" and label.evidence["swing"] > 4
    assert label.text.startswith("Likely real: clear gap, ") and "times the usual week-to-week swing" in label.text
