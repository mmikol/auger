"""app.stats, part 2: a segment against everything else (design 2.4) - gap, SE, conservative
gap, standout score, eligibility, dimension spread, impact, and the de-duplication helpers."""

from __future__ import annotations

import math
import random

import pytest

from app import stats
from app.stats import (
    Sums,
    concentration,
    dimension_spread,
    direction_word,
    excess_kept,
    ordered_bands,
    overlap_share,
    path_stop,
    rescore_outside,
    segment_noise,
    segment_vs_rest,
    use_complement,
)


def pct(hits, n):
    """A "% of rows" group: n rows that can be judged, `hits` of them count."""
    return Sums.of(n, hits, n, hits, hits, n)


def avg(values):
    """An average: a = x, b = 1."""
    return Sums.of(len(values), math.fsum(values), len(values), math.fsum(v * v for v in values), math.fsum(values), len(values))


def total_of(values):
    """A sum measure: a = x, no bottom part."""
    return Sums.of(len(values), math.fsum(values), saa=math.fsum(v * v for v in values), family="sum")


# ---- the numbers of one segment -------------------------------------------------------------


def test_gap_se_conservative_gap_score_and_impact_by_hand():
    seg, rest = pct(30, 100), pct(90, 900)
    g = segment_vs_rest(seg, seg + rest)
    se = math.sqrt(0.3 * 0.7 / 99 + 0.1 * 0.9 / 899)
    assert g.family == "rate"
    assert (g.n, g.n_rest) == (100, 900)
    assert g.value == pytest.approx(0.30) and g.rest_value == pytest.approx(0.10)
    assert g.overall == pytest.approx(0.12)
    assert g.share == pytest.approx(0.10)  # w
    assert g.top_share == pytest.approx(0.25)  # 30 of 120 hits
    assert g.gap == pytest.approx(0.20)
    assert g.se == pytest.approx(se, rel=1e-12)
    assert g.z == pytest.approx(0.20 / se, rel=1e-12)
    assert g.gap_c == pytest.approx(0.20 - 2 * se, rel=1e-12)  # sign(g) * max(0, |g| - 2 SE)
    assert (g.lo, g.hi) == (pytest.approx(0.20 - 2 * se), pytest.approx(0.20 + 2 * se))
    assert g.score == pytest.approx(0.1 * 0.9 * (0.20 - 2 * se), rel=1e-12)  # w (1 - w) |g_c|
    assert g.impact == pytest.approx(20.0)  # (r_seg - r_rest) * sum(b)_seg: 20 extra hits
    assert g.times == pytest.approx(3.0)
    assert g.eligible and g.reason is None


def test_conservative_gap_keeps_the_sign_of_a_gap_below_the_rest():
    seg, rest = pct(20, 400), pct(240, 1600)
    g = segment_vs_rest(seg, seg + rest)
    assert g.gap == pytest.approx(-0.10)
    assert -0.10 < g.gap_c < 0
    assert g.impact == pytest.approx(-40.0)
    assert g.score > 0  # the score is a size, never negative


def test_a_gap_within_two_se_scores_nothing():
    seg, rest = pct(13, 100), pct(100, 900)  # 13% vs 11.1%: well inside the noise of 100 rows
    g = segment_vs_rest(seg, seg + rest)
    assert abs(g.gap) < 2 * g.se
    assert g.gap_c == 0.0 and g.score == 0.0
    assert g.lo < 0 < g.hi


def test_tiny_segments_die_on_the_se_term():
    rest = pct(1000, 10000)
    tiny = segment_vs_rest(pct(2, 4), pct(2, 4) + rest)  # 50% vs 10%, on four rows
    big = segment_vs_rest(pct(200, 1000), pct(200, 1000) + rest)  # 20% vs 10%, on a thousand
    assert tiny.gap > big.gap
    assert tiny.gap_c == 0.0 and tiny.score == 0.0
    assert big.score > 0


def test_score_compares_effect_times_volume():
    rest = pct(500, 5000)
    small = segment_vs_rest(pct(60, 200), pct(60, 200) + rest)  # +20 points on 200 rows
    wide = segment_vs_rest(pct(400, 2000), pct(400, 2000) + rest)  # +10 points on 2,000 rows
    assert small.gap > wide.gap
    assert wide.score > small.score


def test_rest_can_be_given_explicitly():
    seg, rest = pct(30, 100), pct(90, 900)
    other_rest = pct(10, 500)
    g = segment_vs_rest(seg, seg + rest, rest=other_rest)
    assert g.rest_value == pytest.approx(0.02) and g.n_rest == 500
    assert g.overall == pytest.approx(0.12)  # the overall value still comes from the total


# ---- sums: the hidden per-row companion -------------------------------------------------------


def test_a_sum_is_judged_per_row_and_reports_both_shares():
    # "12% of shipments, 31% of detention cost"
    rng = random.Random(1)
    seg = [rng.uniform(15.0, 25.0) for _ in range(120)]
    rest = [rng.uniform(3.0, 7.0) for _ in range(880)]
    g = segment_vs_rest(total_of(seg), total_of(seg + rest))
    assert g.family == "sum"
    assert g.share == pytest.approx(0.12)  # of rows
    assert g.top_share == pytest.approx(sum(seg) / sum(seg + rest))  # of the measure
    assert g.value == pytest.approx(sum(seg) / 120)  # per row
    assert g.rest_value == pytest.approx(sum(rest) / 880)
    assert g.impact == pytest.approx((sum(seg) / 120 - sum(rest) / 880) * 120)  # in the measure's units
    same = segment_vs_rest(avg(seg), avg(seg + rest))
    assert (g.gap, g.se, g.score) == (pytest.approx(same.gap), pytest.approx(same.se), pytest.approx(same.score))


def test_a_count_has_no_gap_to_show():
    ones = lambda n: Sums.of(n, n, saa=n, family="sum")  # noqa: E731
    g = segment_vs_rest(ones(200), ones(1000))
    assert g.value == 1.0 and g.rest_value == 1.0 and g.gap == 0.0
    assert g.score == 0.0 and not g.eligible
    assert g.share == pytest.approx(0.2)


# ---- eligibility (design 2.4) ---------------------------------------------------------------


@pytest.mark.parametrize(
    "seg_n, rest_n, eligible",
    [(30, 30, True), (29, 500, False), (500, 29, False), (30, 500, True)],
)
def test_thirty_rows_each_side(seg_n, rest_n, eligible):
    seg, rest = avg([10.0, 30.0] * (seg_n // 2) + [20.0] * (seg_n % 2)), avg([5.0, 9.0] * (rest_n // 2) + [7.0] * (rest_n % 2))
    g = segment_vs_rest(seg, seg + rest)
    assert g.eligible is eligible
    assert g.reason == (None if eligible else "few_rows")


@pytest.mark.parametrize(
    "seg, rest, reason",
    [
        (pct(5, 40), pct(300, 1000), None),  # 5 hits, 35 misses | 300 hits, 700 misses
        (pct(4, 40), pct(300, 1000), "few_hits"),  # 4 hits in the segment
        (pct(36, 40), pct(300, 1000), "few_hits"),  # 4 misses in the segment
        (pct(35, 40), pct(300, 1000), None),
        (pct(20, 40), pct(4, 1000), "few_hits"),  # 4 hits in the rest
        (pct(20, 40), pct(996, 1000), "few_hits"),  # 4 misses in the rest
    ],
)
def test_percent_measures_need_five_hits_and_five_misses_each_side(seg, rest, reason):
    g = segment_vs_rest(seg, seg + rest)
    assert g.reason == reason and g.eligible is (reason is None)


def test_hits_rule_applies_to_percent_measures_only():
    # an average with small whole values is not a "% of rows": no hits rule
    seg, rest = avg([0.0] * 37 + [3.0] * 3), avg([1.0, 2.0] * 300)
    assert segment_vs_rest(seg, seg + rest).reason is None
    # the caller can also say so, either way
    p_seg, p_rest = pct(4, 40), pct(300, 1000)
    assert segment_vs_rest(p_seg, p_seg + p_rest, percent=False).reason is None
    assert segment_vs_rest(p_seg, p_seg + p_rest, percent=True).reason == "few_hits"


def test_gap_must_be_ten_percent_of_the_overall_value():
    # 100 rows in the segment, 900 elsewhere, overall held at 20.0: the bar is a gap of 2.0
    def world(seg_value):
        seg = avg([seg_value - 1.0, seg_value + 1.0] * 50)
        rest_mean = (20.0 * 1000 - seg_value * 100) / 900
        rest = avg([rest_mean - 2.0, rest_mean + 2.0] * 450)
        return segment_vs_rest(seg, seg + rest)

    above = world(22.5)  # 22.5 vs 19.72: gap 2.78
    assert above.overall == pytest.approx(20.0) and above.gap == pytest.approx(25 / 9)
    assert above.eligible
    below = world(21.7)  # 21.7 vs 19.81: gap 1.89
    assert below.gap == pytest.approx(17 / 9)
    assert below.reason == "small_gap" and not below.eligible
    # the uncertainty plays no part in this rule: the smaller gap is still far outside noise
    assert below.gap_c > 0


def test_materiality_threshold_is_inclusive():
    seg, rest = pct(60, 100), pct(450, 900)  # 60% vs 50%, overall 51%
    g = segment_vs_rest(seg, seg + rest)
    assert g.eligible
    assert segment_vs_rest(seg, seg + rest, material=g.gap / g.overall).eligible  # exactly at the bar
    assert segment_vs_rest(seg, seg + rest, material=g.gap / g.overall * 1.0001).reason == "small_gap"


def test_a_percent_above_eighty_is_measured_against_what_is_missing():
    # on time 90% vs 96%: 6 points is small against 95%, large against the 5% that is late
    seg, rest = pct(180, 200), pct(1728, 1800)
    g = segment_vs_rest(seg, seg + rest)
    assert g.overall == pytest.approx(0.954)
    assert g.gap == pytest.approx(-0.06)
    assert g.eligible  # |gap| >= 10% of (1 - 0.954)
    assert use_complement(g.overall) and not use_complement(0.8) and not use_complement(0.954, percent=False)
    # the same data counted as "late" gives the same verdict
    late = segment_vs_rest(seg.complement(), (seg + rest).complement())
    assert late.eligible and late.gap == pytest.approx(0.06) and late.se == pytest.approx(g.se)


def test_ineligible_when_there_is_nothing_to_compare():
    seg = pct(30, 100)
    alone = segment_vs_rest(seg, seg)  # the only segment: no rest
    assert alone.rest_value is None and alone.gap is None
    assert alone.reason == "no_value" and not alone.eligible and alone.score == 0.0 and alone.gap_c == 0.0
    empty = segment_vs_rest(Sums.of(0), pct(10, 100))
    assert empty.value is None and empty.reason == "no_value"


def test_big_gap_sort_needs_two_percent_of_volume():
    rest = pct(1000, 10000)
    thin = segment_vs_rest(pct(90, 150), pct(90, 150) + rest)  # 1.5% of volume
    wide = segment_vs_rest(pct(120, 300), pct(120, 300) + rest)  # 2.9% of volume
    assert thin.share < 0.02 < wide.share
    assert thin.big_gap() == 0.0
    assert wide.big_gap() == pytest.approx(abs(wide.gap_c))
    assert thin.big_gap(min_share=0.01) == pytest.approx(abs(thin.gap_c))


# ---- dimension spread -----------------------------------------------------------------------


def test_spread_by_hand():
    a, b = pct(300, 1000), pct(100, 1000)  # 30% and 10%, overall 20%
    expect = math.sqrt(0.5 * (0.01 - 0.3 * 0.7 / 999) + 0.5 * (0.01 - 0.1 * 0.9 / 999))
    assert dimension_spread([a, b]) == pytest.approx(expect, rel=1e-12)
    assert dimension_spread([a, b], a + b) == pytest.approx(expect, rel=1e-12)


def test_spread_is_zero_when_segments_differ_by_less_than_their_noise():
    assert dimension_spread([pct(20, 100), pct(21, 100), pct(19, 100)]) == 0.0
    assert dimension_spread([pct(20, 100)]) == 0.0  # a single segment
    assert dimension_spread([]) == 0.0
    assert dimension_spread([pct(1, 1), pct(0, 1)]) == 0.0  # too thin to have an uncertainty


def test_spread_ranks_the_dimension_that_separates_the_measure_first():
    rng = random.Random(21)

    def draw(rate, n):
        return pct(sum(rng.random() < rate for _ in range(n)), n)

    telling = [draw(0.30, 800), draw(0.08, 2500), draw(0.07, 2700)]
    idle = [draw(0.10, 2000) for _ in range(3)]
    assert dimension_spread(telling) > 5 * dimension_spread(idle)


# ---- pure noise gets no label; the planted segment ranks first (design pitfall 5) ---------------


def test_one_planted_segment_among_sixty_five_noise_segments():
    rng = random.Random(404)

    def draw(rate, n):
        return pct(sum(rng.random() < rate for _ in range(n)), n)

    segments = {f"noise {i}": draw(0.10, rng.randrange(60, 900)) for i in range(65)}
    segments["planted"] = draw(0.22, 500)
    total = Sums.total(segments.values())
    gaps = {name: segment_vs_rest(seg, total) for name, seg in segments.items()}
    scanned = len(segments)
    labels = {name: segment_noise(g, m=scanned).label for name, g in gaps.items()}
    assert max(gaps, key=lambda name: gaps[name].score) == "planted"
    assert labels["planted"] == "solid"
    assert [name for name, label in labels.items() if name != "planted" and label in ("solid", "likely")] == []


# ---- de-duplication and path helpers --------------------------------------------------------


def test_overlap_share_and_rescoring_on_the_rows_outside():
    total = pct(1300, 10000)
    picked = pct(600, 1500)  # the segment already shown (say a carrier)
    candidate = pct(430, 1000)  # a lane that mostly belongs to that carrier
    overlap = pct(410, 900)  # rows in both
    assert overlap_share(candidate, overlap) == pytest.approx(0.9)
    outside = rescore_outside(candidate, overlap, picked, total)
    direct = segment_vs_rest(pct(20, 100), pct(700, 8500))  # candidate rows outside, in the world outside
    assert (outside.n, outside.n_rest) == (100, 8400)
    assert outside.value == pytest.approx(0.20)
    assert outside.rest_value == pytest.approx(680 / 8400)
    assert outside.score == pytest.approx(direct.score)
    assert overlap_share(Sums.of(0), overlap) is None


def test_excess_kept():
    total = pct(2000, 20000)
    wide = segment_vs_rest(pct(900, 3000), total)
    narrow = segment_vs_rest(pct(700, 1500), total)
    assert excess_kept(narrow, wide) == pytest.approx(narrow.impact / wide.impact)
    assert excess_kept(40.0, 50.0) == pytest.approx(0.8)
    assert excess_kept(40.0, 0.0) is None and excess_kept(None, 50.0) is None


def test_path_stops_at_depth_label_rows_or_a_weak_step():
    assert path_stop(0, "solid", 5000, 0.02) is None
    assert path_stop(2, "likely", 100, 0.005, previous_score=0.02) is None  # exactly 25%, exactly 100 rows
    assert path_stop(3, "solid", 5000, 0.02) == "depth"
    assert path_stop(1, "noise", 5000, 0.02) == "label"
    assert path_stop(1, "few", 5000, 0.02) == "label"
    assert path_stop(1, "solid", 99, 0.02) == "rows"
    assert path_stop(1, "solid", 5000, 0.0049, previous_score=0.02) == "score"
    assert path_stop(1, "solid", 5000, 0.0, previous_score=None) is None


def test_concentration_finds_the_fewest_segments_reaching_the_share():
    c = concentration([50, 30, 10, 5, 3, 2])
    assert (c.k, c.total, c.share) == (2, 6, pytest.approx(0.8))
    c = concentration([5, 50, 2, 30, 10, 3], at_least=0.85)
    assert (c.k, c.share) == (3, pytest.approx(0.9))
    assert concentration([0, None, -4, float("nan")]) == stats.Concentration(0, 0, None)
    assert concentration([7.0]).k == 1


def test_ordered_bands_needs_four_strictly_one_way():
    assert ordered_bands([0.02, 0.04, 0.07, 0.11]) == "rising"
    assert ordered_bands([9, 7, 4, 1, 0.5]) == "falling"
    assert ordered_bands([0.02, 0.04, 0.04, 0.11]) is None  # not strictly
    assert ordered_bands([0.02, 0.04, 0.07]) is None  # only three bands
    assert ordered_bands([0.02, None, 0.07, 0.11]) is None


def test_direction_words():
    assert direction_word(0.1, "lower") == "worse" and direction_word(-0.1, "lower") == "better"
    assert direction_word(0.1, "higher") == "better" and direction_word(-0.1, "higher") == "worse"
    assert direction_word(0.1) == "higher" and direction_word(-0.1) == "lower"
    assert direction_word(None) in ("higher", "lower")


def test_segment_gap_as_dict_has_the_response_fields():
    seg, rest = pct(30, 100), pct(90, 900)
    d = segment_vs_rest(seg, seg + rest).as_dict()
    assert set(d) == {"value", "share", "rest_value", "gap", "impact", "score"}
    assert d["impact"] == pytest.approx(20.0)
