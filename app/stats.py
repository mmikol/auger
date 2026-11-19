"""The maths behind the Explore view (docs/design/root-cause-analytics.md, SPEC section 8).

Pure Python, standard library only. The SQL scan and the API response live in
``app/explore.py``; this module turns plain numbers into every figure, label and sentence
Explore shows. Nothing here touches a database, and no function raises on thin, empty or
absurd data: what cannot be worked out comes back as ``None`` (blank), never as NaN or
infinity.

From "six sums per group" to the screen::

    total = Sums.of(n, sa, sb, saa, sab, sbb, family="rate")       # the () row of the scan
    seg = Sums.of(...)                                             # one (d1) row
    gap = segment_vs_rest(seg, total)                              # value, gap, SE, score, impact
    k, t = same_side_periods(seg_by_period, total_by_period, gap.gap)
    noise = segment_noise(gap, better="lower", m=scanned, same_side=k, periods=t)
    spread = dimension_spread(all_segments, total)                 # card order
    change = bridge(a_by_segment, b_by_segment)                    # mix / like-for-like, exact
    guard = like_for_like_guard(rest_by_cell, seg_by_cell)         # Holds / Mostly mix / Reverses
    verdict = time_verdict([p.value() for p in points], partial=hollow)
    sizing = size_it(seg, gap.rest_value, days=56, unit_cost=12.5)

Measure model (design 2.1): every measure is two per-row parts, a (top) and b (bottom), and
its value is sum(a) / sum(b). A sum or a count has no bottom part (``sb is None``); it gets a
hidden per-row companion rate (b = 1 on every row) wherever a gap is needed.

Thresholds are the design document's, as named constants below. Where a caller may want to
tune one it is also a keyword argument of the function that uses it (the default is fixed
when this module loads). The others are read from the module on every call:
CAUTIOUS_Z, COMPLEMENT_ABOVE, SAME_SIDE_SHARE, SWING_MIN_PERIODS, TREND_MIN_POINTS,
JUMP_MIN_POINTS, ONE_OFF_MIN_POINTS, ONE_OFF_MAX, TIME_MAX_POINTS, YEAR_MIN_DAYS,
YEAR_CAVEAT_DAYS.
OVERLAP_SHARE, EXCESS_KEPT and BAND_QUANTILES are here only for ``explore.py`` to use.

Words: sentences built here are plain English. Numbers that carry a unit (rates, money,
points) arrive already formatted by the caller; only whole counts are formatted here.

Where this module departs from the design document, and why (each has a test)
------------------------------------------------------------------------------
* Evidence 1 of a label is ``z_luck``, not the raw z: the smaller of the design's
  z = |gap| / sqrt(V_seg + V_rest) and the same gap over the spread luck alone would give
  (both sides sharing the overall spread), see ``luck_z``. With the raw z a segment that
  came out low by luck vouches for itself: 27-64% of pure-noise tables with 40-60 small
  segments had a "Solid" one, 0% now. A segment smaller than the rest that runs worse on a
  rate under 50% normally keeps the design's z (the sample case does: 29.8). ``se``, the
  likely range, ``gap_c`` and the score are the design's. ``stats.CAUTIOUS_Z = False``
  switches every label back to the raw z.
* Under 6 usable periods the sign check cannot run: evidence 1 decides (so 3 of 3 weeks
  can be Solid), except that a segment on the gap's side in fewer than 2/3 of them is held
  at Likely. From 6 periods a sign chance <= 0.05 also counts as Likely-level evidence when
  k / T is under 2/3 (only possible beyond about 40 periods): the label is the weaker of two.
* Like-for-like guard: when one side has cells the other lacks, L is the bridge's
  like-for-like sum divided by the weight of the shared cells (the gap "on the same"
  cells); the design's plain sum is that gap shrunk by the volume that cannot be compared.
  With every cell on both sides nothing changes. Reverses also asks |L| >= 2 x L's own SE.
* Materiality (|gap| >= 10% of the overall value) is measured against what is missing for
  a % above 80%, the way such a measure is phrased ("3% missed vs 1%").
* Jump: the check is the design's (largest |U_k|, 4 points a side). The step is then
  reported where two flat levels fit best (3 points a side). When the check did not fire
  there is one more way in, for a step with only 3 periods on one side (5 | 3 in 8 weeks,
  9 | 3 in 12), which the 4-a-side check cannot see: at the placed split the two sides do
  not overlap and the gap between them is at least the wider side's whole range
  (``JUMP_PLACED_GAP``, twice the "clear gap") -> Likely, never Solid. On pure noise this
  adds 0.1-0.2 points to the jump rule's false alarms at 8 periods (2.4-2.9% in all, inside
  the design's 3%) and nothing from 12 periods on; a 5 | 3 step of 6 wiggles is then found
  82% of the time instead of 17%.
* One-off: more than 2 flagged periods is a spiky series, not a one-off; neighbours are
  lined up along a steady rise; when most period-to-period changes are identical the mean
  size of the changes stands in for the median. A flagged period must also clear 5 x a
  second measure of the wiggle - the average change away from the flagged periods and the
  step, raised by 1.5 / n for the n changes used (``ONE_OFF_SHORT``): the median of 11
  changes is a loose measure, and a coarse one over whole numbers. On pure noise the
  design's rule alone gave a one-off verdict in 3.5-4.3% of 12-point series (up to 6% for
  rates over 40 rows at any length); with the second measure 1.3-1.8% (every verdict
  together 2.6-3.4% at 12 points, 1.0-2.1% at 26). A planted one-off of 10 spreads is
  found 89% of the time at 12 points, 97% at 26.
* Band edges: an edge is the multiple of the coarsest 1 / 2.5 / 5 x 10^k step within a
  quarter of the way to its neighbours (so 1, 2, 2.5 and 5 x 10^k are all reachable), not
  always a bare 1 / 2 / 2.5 / 5 x 10^k: quantiles such as 340, 560, 910, 1200 would
  otherwise collapse into two bands.
* Numbers: the sign check is counted exactly up to 1,000 periods and by a normal curve
  beyond; a spread taken from plain sums that is below 1e-10 of sum(a^2) cannot be told
  from rounding and is taken as that much (pass the centred sums for such columns).

Public API
----------
Labels and names: SOLID, LIKELY, NOISE, FEW = "solid", "likely", "noise", "few";
HOLDS, PARTLY, MOSTLY_MIX, REVERSES, CANNOT = "holds", "partly", "mostly_mix", "reverses",
"cannot"; LABEL_NAMES, GUARD_NAMES (label -> words shown); NOTHING_STANDS_OUT; GRAINS;
BIG (1e9: stands in for "beyond measure"); Key (any hashable segment key).

1. One group's scan results
    Sums(n=0, sa=0.0, sb=None, saa=None, sab=None, sbb=None, ref=None, sum_e=None,
         sum_ee=None, sum_eb=None, ok=True)   frozen; scan column order; sb None = a sum
    Sums.of(n=0, sa=None, sb=None, saa=None, sab=None, sbb=None, *, family="rate") -> Sums
        a scan row (SQL blanks count as 0); family "sum" drops the b sums
    Sums.centred(n, sum_e, sb, sum_ee, sum_eb, sbb, ref, *, sa=None) -> Sums
        from the centred scan e = a - ref*b (sb None for a sum); keeps full precision
    Sums.total(groups) -> Sums                all groups added; x + y, x - y, sum([...]) work
                                              (rest = total - segment; never negative)
    .is_sum, .family ("sum" | "rate"), .weight (sum(b), rows for a sum), .hits, .misses
    .value() -> float | None                  sum(a) / sum(b); sum(a) for a sum
    .variance() -> float | None               SE squared, design 2.1 (sum: sum(a^2))
    .uncertainty() -> float | None            SE
    .spread_about(level) -> float | None      sum of (a - level*b)^2 over the rows
    .share(total) -> float | None             share of volume (of sum(b); of rows for a sum)
    .top_share(total) -> float | None         share of the top part ("31% of late shipments")
    .per_row() -> Sums                        a sum's companion rate; a rate unchanged
    .complement() -> Sums                     the rate counted the other way (b - a over b)
    .recentred(ref) -> Sums                   centred sums moved to another reference
    .looks_like_percent() -> bool             both parts are 0/1 per row
    .as_dict() -> {"value", "n", "a", "b"}

2. Segment vs rest
    segment_vs_rest(seg, total, *, rest=None, percent=None, min_rows=30, min_hits=5,
                    material=0.10, caution=2.0) -> SegmentGap
    SegmentGap: family, n, n_rest, value, rest_value, overall, share, top_share, gap, se,
        z, z_luck, gap_c, lo, hi, times, score, impact, eligible,
        reason (None | "no_value" | "few_rows" | "few_hits" | "small_gap");
        .big_gap(min_share=0.02) -> float; .as_dict() -> value, share, rest_value, gap,
        impact, score. For a sum: value / rest_value / gap are per row.
    luck_z(x, y) -> float | None              evidence 1: the more cautious z of x against y
    dimension_spread(segments, total=None) -> float          card order
    use_complement(overall, percent=True, above=0.80) -> bool   phrase a % by what is missing
    direction_word(gap, better=None) -> "worse" | "better" | "higher" | "lower"
    overlap_share(candidate, overlap) -> float | None        de-duplication rule 2
    rescore_outside(candidate, overlap, picked, total, **rules) -> SegmentGap
    excess_kept(narrow, wide) -> float | None                 de-duplication rule 3
    path_stop(depth, label, n, score, previous_score=None, *, max_depth=3, min_rows=100,
              min_score=0.25) -> None | "depth" | "label" | "rows" | "score"
    concentration(values, at_least=0.80) -> Concentration(k, total, share)
    ordered_bands(values, min_bands=4) -> "rising" | "falling" | None

3. Is it noise?
    chance_by_luck(z) -> float | None         erfc(z / sqrt 2)
    sign_test(k, t) -> float                  chance of k or more of t on one side
    count_same_side(pairs, gap, *, min_rows=20) -> (k, T')   pairs of (segment, rest) Sums
    same_side_periods(seg_by_period, total_by_period, gap, *, min_rows=20, skip=())
        -> (k, T')                            straight from the (t, d) and (t) scan rows
    mann_whitney(a, b, *, exact_max=13) -> Pairings(n_a, n_b, higher, lower, ties, pairs,
        u, chance, method "exact" | "normal" | "none", direction); .won(direction=None)
    usual_swing(series) -> float | None       median size of period-to-period changes
    swing_ratio(delta, series, *, min_periods=8) -> float | None
    finest_grain(rows_by_grain, *, min_rows=30, grains=GRAINS) -> str | None
    noise_label(n, n_rest, z=None, *, chance=None, m=1, same_side=None, periods=None,
                pairings=None, agrees=True, swing=None, lo=None, hi=None, grain="week",
                word="worse", min_rows=30, solid=0.01, likely=0.10, sign_chance=0.05,
                min_periods=6, pairings_solid=0.001, pairings_likely=0.01,
                swing_likely=4.0) -> Noise
    Noise: label, text, evidence (rows, rows_rest, z, chance, scanned, chance_scanned,
        rows_say, time_check "periods" | "few_periods" | "pairings" | "swing" | "none",
        same_side, periods, pairings_won, pairings, time_chance, swing, time_says,
        limited_by, range), why (two plain sentences); .name; .as_dict() -> label, text,
        evidence (with "why")
    segment_noise(gap, *, better=None, **evidence) -> Noise    label of a SegmentGap
    change_gap(a, b, *, per_a=1.0, per_b=1.0, caution=2.0) -> Change(family, n_a, n_b,
        a_value, b_value, delta, relative, se, z, lo, hi, z_luck)
    change_noise(a, b, *, a_periods=None, b_periods=None, per_a=1.0, per_b=1.0,
                 better=None, min_side=5, exact_max=13, **evidence) -> Noise
    solid_sentence(n, n_rest, k=None, periods=None, *, grain="week", word="worse") -> str
    likely_sentence(k, periods, *, grain="week") -> str
    could_be_noise_sentence(n, lo=None, hi=None) -> str
    too_few_rows_sentence(n, n_rest, min_rows=30) -> str

4. A vs B
    contributions(a, b, *, per_a=1.0, per_b=1.0) -> Contributions(a, b, delta, items);
        items: Contribution(key, a, b, delta, share, tag "new" | "gone" | None)
    bridge(a, b, *, per_a=1.0, per_b=1.0) -> Bridge(ok, family, a_value, b_value, delta,
        like_for_like, mix, top_a, top_b, top_delta, base_a, base_b, volume, top_mix,
        top_like_for_like, segments); like_for_like + mix == delta and
        volume + top_mix + top_like_for_like == top_delta; .as_dict(total=None)
        -> delta, like_for_like, mix, volume
    BridgeSegment(key, a_value, b_value, a_share, b_share, delta, like_for_like, mix,
        contribution, top_a, top_b, top_delta, tag); .as_dict(additive=False) -> the "cmp"
        block of the response
    round_to_total(values, digits=0, total=None) -> list[float]     largest remainder
    round_bridge(start, steps, end, digits=0) -> (start, steps, end)   a waterfall that adds up

5. Like-for-like guard
    like_for_like_guard(rest, seg, *, se=None, min_comparable=0.30, holds=0.8, partly=0.5,
                        caution=2.0) -> Guard(label, gap, like_for_like, mix, ratio,
        comparable, se, like_se, cells, cells_same, cells_opposite, hidden_offset, bridge);
        .name. For A vs B pass A as ``rest`` and B as ``seg``.
    comparable_share(a, b) -> float | None
    hidden_offset(delta, like_for_like, mix, se, caution=2.0) -> bool
    combine_guards(guards) -> GuardSummary(label, dim, guard, like_for_like, held,
        checked, hidden_offset)             guards maps dimension -> Guard; the worst label wins

6. Time verdict
    time_verdict(values, *, partial=None, rows=None, min_rows=None, min_side=4,
                 locate_side=3, wiggles=5.0, solid=0.001, likely=0.01) -> TimeVerdict
    TimeVerdict: kind "jump" | "rise" | "fall" | "one_off" | "none", label, at (position
        in ``values``), direction, before, after, value, usual, slope, total, higher,
        pairs, points, used, before_at, after_at, trend, jump, one_off, one_offs;
        .noise(grain="week") -> Noise; .as_dict()
    mann_kendall(values, *, min_points=6, solid=0.001, likely=0.01) -> Trend | None
        Trend(points, s, z, chance, slope, intercept, total, higher, lower, pairs, miss, label)
    pettitt(values, *, min_points=8, min_side=4, locate_side=3, solid=0.001, likely=0.01)
        -> Jump | None; Jump(points, k, at, tested_k, u, chance, direction, before, after,
        higher, lower, pairs, no_overlap, gap, clear_gap, miss, tested_miss, label, placed)
    one_offs(values, *, split=None, slope=0.0, min_points=12, wiggles=5.0) -> list[OneOff]
        OneOff(at, value, usual, wiggles, back_to_normal)
    hollow_periods(left_out, kept, *, share=0.10, times=2.0) -> list[bool]   unfinished periods

7. Size it
    size_it(seg, target, *, days=None, better="lower", guard=None, like_for_like=None,
            rest_value=None, unit_cost=None, since_jump=False) -> Sizing(ok, level,
        level_used, target, base, gain, gain_half, raw_gain, overstated, direction, days,
        per_week, per_week_half, per_year, per_year_half, unit_cost, money, codes,
        caveats); .as_dict() -> gain, gain_half, per_week, per_year, money, days, caveats
    best_quarter_level(peers, *, better="lower", min_rows=30, min_share=0.01, quarter=0.25)
        -> float | None

8. Two dimensions
    hot_cells(cells, *, better=None, m=None, min_rows=30, likely=0.10) -> list[HotCell];
        cells maps (row, col) -> Sums; HotCell(row, col, n, value, row_elsewhere,
        col_elsewhere, gap_row, gap_col, chance_row, chance_col, hot, direction)
    combination(cells, hot, *, row=None, col=None, total=None, max_cells=3, min_share=0.60)
        -> Combination(share, cells, excess, replaces)

9. Number helpers
    band_edges(quantiles, *, lo=None, hi=None, max_bands=5, whole=False, tolerance=0.25)
        -> list[float]                        edges for Dim.bins; pass lo and hi
    grain_points(days) -> {grain: points}
    auto_grain(points, *, least=8, most=60, prefer="finest") -> str

10. Sentences (arguments are display text unless a count)
    standout_sentence(seg, value, rest_value, *, share, volume, overall, times=None, gap=None)
    sum_sentence(seg, share, rows, top_share, measure)
    concentration_sentence(k, total, dims, share, measure)
    change_sentence(measure, a, b, delta, *, seg=None, contribution=None, share=None,
                    offset_seg=None, offset=None)
    bridge_sentence(delta, *, mix, like_for_like, measure, dims, volume=None, toward="higher")
    reverses_sentence(a, b, dim, n, total, more_of, *, worse="worse", better="better")
    mostly_mix_sentence(seg, gap, like_for_like, dim)
    partly_mix_sentence(seg, gap, like_for_like, dim)
    holds_sentence(like_for_like, dims, *, word="worse")
    cannot_compare_sentence(seg, dim)
    hidden_offset_sentence(measure, like_for_like, mix, dims)
    trend_sentence(measure, slope, total, periods, higher, pairs, *, grain="week", direction=1)
    jump_sentence(measure, date, before, after, *, direction=1)
    one_off_sentence(date, value, usual, *, back_to_normal=True)
    no_pattern_sentence(measure, periods, *, grain="week")
    hot_spot_sentence(row, col, value, row_elsewhere, col_elsewhere)
    bands_sentence(column, measure, first_value, first_band, last_value, last_band, *,
                   more="higher", direction="higher")
    path_sentence(problem_share, problem, volume_share, volume, steps)
    size_sentence(seg, benchmark, level, target, gain, unit, days, *, annual=None,
                  per_week=None, money_lo=None, money_hi=None, direction="fewer", caveat=None)
    same_rows_chip(seg); left_out_sentence(n, why)
"""

from __future__ import annotations

import functools
import itertools
import math
import statistics
from dataclasses import dataclass
from typing import Any, Hashable, Iterable, Mapping, Sequence

# --------------------------------------------------------------------------------------
# Thresholds (design document values)
# --------------------------------------------------------------------------------------

MIN_ROWS = 30  # rows needed on each side before a gap is judged at all
MIN_HITS = 5  # % measures: hits and misses needed on each side
MATERIAL_GAP = 0.10  # a gap must be at least 10% of the overall value
CAUTION = 2.0  # conservative gap = |gap| - 2 x SE
BIG_GAP_MIN_SHARE = 0.02  # "Biggest gap" sort: segments with at least 2% of volume
COMPLEMENT_ABOVE = 0.80  # % measures above 80% are phrased by what is missing

CAUTIOUS_Z = True  # evidence 1 on the more cautious of two readings (see luck_z); False = the design's raw z
SOLID_CHANCE = 0.01  # evidence 1: chance x segments scanned
LIKELY_CHANCE = 0.10
SIGN_CHANCE = 0.05  # evidence 2, same side in k of T periods
SIGN_MIN_PERIODS = 6
SIGN_MIN_ROWS = 20  # rows on each side for a period to count
SAME_SIDE_SHARE = (2, 3)  # k / T >= 2/3, kept as whole numbers so 4 of 6 is exact
PAIRINGS_SOLID = 0.001  # evidence 2 for A vs B: period-against-period pairings
PAIRINGS_LIKELY = 0.01
PAIRINGS_EXACT_MAX = 13  # exact up to 13 periods a side, a normal curve beyond
PAIRINGS_MIN_PERIODS = 5  # under 5 periods a side: the swing ratio instead
PAIRINGS_MIN_ROWS = 30  # finest grain with at least 30 rows in every period
SWING_LIKELY = 4.0  # |change| / usual one-period swing; never better than Likely
SWING_MIN_PERIODS = 8

GUARD_HOLDS = 0.8  # like-for-like part of the gap: Holds from 80%
GUARD_PARTLY = 0.5  # Partly mix from 50%, Mostly mix below
GUARD_MIN_COMPARABLE = 0.30  # under 30% comparable volume: cannot compare

TREND_MIN_POINTS = 6
JUMP_MIN_POINTS = 8
JUMP_MIN_SIDE = 4
JUMP_LOCATE_SIDE = 3  # the step is placed where two levels fit best, 3+ points each side
JUMP_PLACED_GAP = 1.0  # a step placed off the tested split counts when the gap is the wider side's whole range
ONE_OFF_MIN_POINTS = 12
ONE_OFF_WIGGLES = 5.0
ONE_OFF_MAX = 2  # more flagged periods than this is a spiky series, not a one-off
ONE_OFF_MIN_CALM = 4  # changes away from the flagged periods needed to measure the wiggle a second time
ONE_OFF_SHORT = 1.5  # ... which n such changes do loosely: that measure is raised by 1.5 / n
TIME_SOLID = 0.001
TIME_LIKELY = 0.01
TIME_MAX_POINTS = 400  # longer series: the latest 400 complete periods are judged

PEER_MIN_ROWS = 30
PEER_MIN_SHARE = 0.01
BEST_QUARTER = 0.25
YEAR_MIN_DAYS = 28  # under 28 days: per week only
YEAR_CAVEAT_DAYS = 180  # 28 to 179 days: yearly figure carries a caveat

HOT_MIN_ROWS = 30
HOT_MAX_CELLS = 3
HOT_MIN_SHARE = 0.60

OVERLAP_SHARE = 0.80  # de-duplication: candidate mostly inside a picked segment
EXCESS_KEPT = 0.80  # prefer the narrower segment keeping 80% of the excess
PATH_MAX_DEPTH = 3
PATH_MIN_ROWS = 100
PATH_MIN_SCORE = 0.25  # of the previous step's score

BAND_QUANTILES = (0.2, 0.4, 0.6, 0.8)
MAX_BANDS = 5
BAND_TOLERANCE = 0.25  # an edge moves at most a quarter of the way to its neighbour
GRAINS = ("day", "week", "month", "quarter", "year")
GRAIN_MIN_POINTS = 8
GRAIN_MAX_POINTS = 60
CONCENTRATION_SHARE = 0.80
MIN_ORDERED_BANDS = 4

BIG = 1e9  # stands in for "beyond measure" where a ratio has nothing underneath it

SOLID, LIKELY, NOISE, FEW = "solid", "likely", "noise", "few"
LABEL_NAMES = {SOLID: "Solid", LIKELY: "Likely real", NOISE: "Could be noise", FEW: "Too few rows to say"}
HOLDS, PARTLY, MOSTLY_MIX, REVERSES, CANNOT = "holds", "partly", "mostly_mix", "reverses", "cannot"
GUARD_NAMES = {
    HOLDS: "Holds",
    PARTLY: "Partly mix",
    MOSTLY_MIX: "Mostly mix",
    REVERSES: "Reverses",
    CANNOT: "Cannot compare",
}
NOTHING_STANDS_OUT = "No single cut explains much."

_SQRT2 = math.sqrt(2.0)
_EXACT_INT = 2**53
_LIMIT = 1e150  # beyond this a number is treated as unusable (its square would overflow)
_GRADE = {3: SOLID, 2: LIKELY, 1: NOISE}
_SIGN_EXACT_MAX = 1000  # the sign check is counted exactly up to this many periods
_DUST = 1e-12  # what is left of x - y this far below x and y is rounding, not a number
_ROUNDING = 1e-10  # a spread below this share of the sums it is taken from is lost in their rounding

Key = Hashable

# --------------------------------------------------------------------------------------
# Small safe helpers
# --------------------------------------------------------------------------------------


def _f(x: Any) -> float | None:
    """A usable number as given (whole numbers stay whole); anything else is None."""
    if x is None:
        return None
    kind = type(x)
    if kind is float:
        return x if -_LIMIT < x < _LIMIT else None  # NaN fails both comparisons
    if kind is int and -_EXACT_INT <= x <= _EXACT_INT:
        return x
    try:
        value = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if -_LIMIT < value < _LIMIT else None


def _fin(x: float | None) -> float | None:
    """x when it is a finite number, else None."""
    if x is None or x != x or x in (math.inf, -math.inf):
        return None
    return x


def _div(a: float | None, b: float | None) -> float | None:
    if a is None or b is None or b == 0:
        return None
    return _fin(a / b)


def _sqrt(x: float | None) -> float | None:
    if x is None or x != x or x < 0 or x == math.inf:
        return None
    return math.sqrt(x)


def _sign(x: float | None) -> int:
    if x is None:
        return 0
    return (x > 0) - (x < 0)


def _fsum(parts: Iterable[float]) -> float | None:
    try:
        return _fin(math.fsum(parts))
    except (ValueError, OverflowError):
        return None


def _undusted(left: float, x: float, y: float) -> float:
    """``left`` = x - y (or x + y with opposite signs) with rounding dust taken as 0: a remainder
    a million million times smaller than what it was taken from is not a number."""
    return 0.0 if abs(left) <= _DUST * (abs(x) + abs(y)) else left


def _resolved(parts: Sequence[float], whole: bool) -> float | None:
    """A spread worked out as a difference of large sums (sum a^2 - 2 r sum ab + r^2 sum b^2).

    What is left after the subtraction is trusted only above the rounding noise of the sums
    themselves. Below that the spread is taken as the most it can be, so huge values with a
    tiny spread lean towards "could be noise" instead of towards no uncertainty at all
    (design pitfall 6; the centred sums avoid the loss altogether). An exact zero from
    whole-number sums - every row alike - stays zero.
    """
    total = _fsum(parts)
    if total is None:
        return None
    floor = _ROUNDING * max(abs(part) for part in parts)
    if total >= floor or (whole and total == 0.0):
        return max(0.0, total)
    return floor


def _clean(values: Iterable[Any] | None) -> list[float]:
    """The usable numbers of a series, in order."""
    if values is None:
        return []
    return [v for v in map(_f, values) if v is not None]


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def _per(x: Any) -> float:
    """A side's length (weeks, days) to divide its totals by: 1 unless it is a usable
    number above zero."""
    value = _f(x)
    return float(value) if value is not None and value > 0 else 1.0


def _z(gap: float | None, se: float | None) -> float | None:
    """|gap| in units of its uncertainty, capped at BIG when the uncertainty is zero."""
    if gap is None or se is None:
        return None
    if se <= 0:
        return 0.0 if gap == 0 else BIG
    return min(abs(gap) / se, BIG)


def _count(n: Any) -> str:
    """A whole count for a sentence: 22159 -> "22,159". Text passes through untouched."""
    if isinstance(n, str):
        return n
    value = _f(n)
    if value is None:
        return "0"
    return f"{int(round(value)):,}"


def _plural(word: str) -> str:
    return word if word.endswith("s") else word + "s"


def _is_one(n: Any) -> bool:
    if isinstance(n, str):
        return n.strip() == "1"
    value = _f(n)
    return value is not None and round(value) == 1


def _noun(n: Any, word: str) -> str:
    """The noun that goes with a count: "row" for 1, "rows" for anything else."""
    return word if _is_one(n) else _plural(word)


def _times(x: float | None) -> str:
    """A plain multiple for a sentence: 4.2 -> "4.2", 12.7 -> "13"."""
    value = _f(x)
    if value is None:
        return "several"
    value = abs(value)
    if value >= 1000:
        return "over 1,000"
    if value >= 10:
        return f"{value:.0f}"
    text = f"{value:.1f}"
    return text[:-2] if text.endswith(".0") else text


def _one_in(chance: float | None) -> str:
    """A chance in plain words: 0.012 -> "about 1 time in 80"."""
    p = _f(chance)
    if p is None:
        return "an unknown share of the time"
    if p >= 0.5:
        return "more often than not"
    if p <= 1e-6:
        return "less than 1 time in a million"
    odds = 1.0 / p
    scale = 10.0 ** math.floor(math.log10(odds))
    odds = max(2.0, round(odds / scale) * scale)
    return f"about 1 time in {int(round(odds)):,}"


# --------------------------------------------------------------------------------------
# 1. Sums: one group's scan results
# --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Sums:
    """The scan results of one group: rows, and sums over the two per-row parts a and b.

    ``Sums(n, sa, sb, saa, sab, sbb)`` in the scan's column order: count(*), sum(a), sum(b),
    sum(a*a), sum(a*b), sum(b*b). A sum or count measure has no bottom part: ``sb``, ``sab``
    and ``sbb`` are None, its value is ``sa`` and its uncertainty comes from ``saa``.

    Centred form (design pitfall 6, for huge values): with e = a - R*b for one fixed
    reference R, pass sum(e), sum(e*e), sum(e*b) through ``Sums.centred``; value and
    variance then use those and lose no precision. Sums add and subtract
    (``rest = total - segment``); a group that is used up comes back empty, not negative.

    ``ok`` turns False when a field was not a usable number (NaN, infinity) or two
    different measure families were combined; every result is then blank.
    """

    n: float = 0
    sa: float = 0.0
    sb: float | None = None
    saa: float | None = None
    sab: float | None = None
    sbb: float | None = None
    ref: float | None = None
    sum_e: float | None = None
    sum_ee: float | None = None
    sum_eb: float | None = None
    ok: bool = True

    def __post_init__(self) -> None:
        put = object.__setattr__
        ok = bool(self.ok)
        for name in ("n", "sa"):
            raw = getattr(self, name)
            value = 0.0 if raw is None else _f(raw)
            if value is None:
                ok, value = False, 0.0
            if value is not raw:
                put(self, name, value)
        for name in ("sb", "saa", "sab", "sbb", "ref", "sum_e", "sum_ee", "sum_eb"):
            raw = getattr(self, name)
            if raw is None:
                continue
            value = _f(raw)
            if value is None:
                ok, value = False, 0.0
            if value is not raw:
                put(self, name, value)
        if self.sb is None:
            put(self, "sab", None)
            put(self, "sbb", None)
            put(self, "sum_eb", None)
        if self.ref is None or self.sum_e is None or self.sum_ee is None:
            put(self, "ref", None)
            put(self, "sum_e", None)
            put(self, "sum_ee", None)
            put(self, "sum_eb", None)
        if self.n < 0:
            put(self, "n", 0)
        put(self, "ok", ok)

    # ---- construction ---------------------------------------------------------------

    @classmethod
    def of(
        cls,
        n: Any = 0,
        sa: Any = None,
        sb: Any = None,
        saa: Any = None,
        sab: Any = None,
        sbb: Any = None,
        *,
        family: str = "rate",
    ) -> Sums:
        """A scan row as Sums. Blanks (SQL sums over no rows) count as 0.

        ``family`` is "rate" (two parts) or "sum" (top part only: the b sums are ignored).
        """
        zero = lambda v: 0.0 if v is None else v  # noqa: E731
        if family == "sum":
            return cls(zero(n), zero(sa), None, zero(saa), None, None)
        return cls(zero(n), zero(sa), zero(sb), zero(saa), zero(sab), zero(sbb))

    @classmethod
    def centred(
        cls,
        n: Any,
        sum_e: Any,
        sb: Any,
        sum_ee: Any,
        sum_eb: Any,
        sbb: Any,
        ref: Any,
        *,
        sa: Any = None,
    ) -> Sums:
        """Sums from the centred scan: e = a - ref*b, in the order n, sum(e), sum(b),
        sum(e*e), sum(e*b), sum(b*b), ref. For a sum or count measure pass ``sb=None``
        (then e = a - ref and ``sum_eb`` / ``sbb`` are ignored).

        The plain sums are filled in from these, so everything else keeps working; value and
        variance use the centred sums. ``sa`` may be given when the scan has it exactly.
        """
        zero = lambda v: 0.0 if v is None else v  # noqa: E731
        n, sum_e, sum_ee, ref = zero(_f(n)), zero(_f(sum_e)), zero(_f(sum_ee)), _f(ref)
        if ref is None:
            return cls(n, zero(sa), None if sb is None else sb, ok=False)
        if sb is None:
            top = _undusted(sum_e + ref * n, sum_e, ref * n) if sa is None else sa
            return cls(n, top, None, sum_ee + 2 * ref * sum_e + ref * ref * n, None, None, ref, sum_e, sum_ee, None)
        sb, sum_eb, sbb = zero(_f(sb)), zero(_f(sum_eb)), zero(_f(sbb))
        top = _undusted(sum_e + ref * sb, sum_e, ref * sb) if sa is None else sa
        return cls(
            n,
            top,
            sb,
            sum_ee + 2 * ref * sum_eb + ref * ref * sbb,
            sum_eb + ref * sbb,
            sbb,
            ref,
            sum_e,
            sum_ee,
            sum_eb,
        )

    @classmethod
    def total(cls, groups: Iterable[Sums]) -> Sums:
        """All the groups added up (an empty list gives an empty Sums)."""
        out: Sums | None = None
        for group in groups:
            out = group if out is None else out + group
        return cls() if out is None else out

    # ---- what kind of measure -------------------------------------------------------

    @property
    def is_sum(self) -> bool:
        """True for a sum or count measure (no bottom part)."""
        return self.sb is None

    @property
    def family(self) -> str:
        return "sum" if self.sb is None else "rate"

    @property
    def weight(self) -> float:
        """The volume a share is taken of: sum(b), or rows for a sum."""
        return self.n if self.sb is None else self.sb

    @property
    def hits(self) -> float:
        """% measures: rows that count (sum of a)."""
        return self.sa

    @property
    def misses(self) -> float:
        """% measures: rows that could have counted and did not (sum(b) - sum(a))."""
        return (self.n if self.sb is None else self.sb) - self.sa

    def looks_like_percent(self) -> bool:
        """True when both parts are 0/1 per row (a "% of rows where" measure)."""
        if not self.ok or self.sb is None or self.n <= 0:
            return False
        if self.saa is None or self.sab is None or self.sbb is None:
            return False
        slack = 1e-9 * max(1.0, abs(self.sb))
        return (
            abs(self.saa - self.sa) <= slack
            and abs(self.sbb - self.sb) <= slack
            and abs(self.sab - self.sa) <= slack
            and -slack <= self.sa <= self.sb + slack
        )

    # ---- the numbers ----------------------------------------------------------------

    def value(self) -> float | None:
        """The measure for this group: sum(a) / sum(b), or sum(a) for a sum. Blank when
        there is nothing underneath (sum(b) = 0)."""
        if not self.ok:
            return None
        if self.sb is None:
            return _fin(self.sa)
        if self.sb == 0:
            return None
        # the centred sums are for the spread; the value is the plain sum(a) / sum(b), which is as
        # precise and gives exactly 0 for a group with nothing on top (ref + sum(e) / sum(b) gave
        # the rounding dust of ref - ref there, -5e-18)
        return _fin(self.sa / self.sb)

    def variance(self) -> float | None:
        """Uncertainty (SE squared) of the value, design 2.1.

        Rate: V = n/(n-1) * (saa - 2r*sab + r^2*sbb) / sb^2, about s^2/n for an average and
        p(1-p)/n for a %. Sum: V = saa. Blank under 2 rows or with nothing underneath.
        """
        if not self.ok:
            return None
        if self.sb is None:
            return None if self.saa is None else max(0.0, self.saa)
        if self.n < 2 or self.sb == 0 or self.sbb is None:
            return None
        if self.ref is not None and self.sum_eb is not None:
            shift = self.sum_e / self.sb
            spread = _resolved((self.sum_ee, -2.0 * shift * self.sum_eb, shift * shift * self.sbb), self._whole())
        elif self.saa is None or self.sab is None:
            return None
        else:
            r = self.sa / self.sb
            spread = _resolved((self.saa, -2.0 * r * self.sab, r * r * self.sbb), self._whole())
        if spread is None:
            return None
        return _div(self.n / (self.n - 1) * spread, self.sb * self.sb)

    def _whole(self) -> bool:
        """True when every sum is a whole number small enough to be exact."""
        for x in (self.sa, self.sb, self.saa, self.sab, self.sbb, self.sum_e, self.sum_ee, self.sum_eb):
            if x is not None and not (-_EXACT_INT < x < _EXACT_INT and float(x).is_integer()):
                return False
        return True

    def uncertainty(self) -> float | None:
        """SE of the value: the square root of ``variance()``."""
        return _sqrt(self.variance())

    def spread_about(self, level: float | None) -> float | None:
        """Sum over the rows of (a - level * b)^2: how far the rows sit from a given level
        (b = 1 on every row for a sum). Uses the centred sums when the group has them."""
        if not self.ok or level is None:
            return None
        s = self.per_row()
        if s.saa is None or s.sab is None or s.sbb is None:
            return None
        if s.ref is not None and s.sum_eb is not None:
            d = s.ref - level  # a - level b = e + d b
            return _resolved((s.sum_ee, 2.0 * d * s.sum_eb, d * d * s.sbb), s._whole())
        return _resolved((s.saa, -2.0 * level * s.sab, level * level * s.sbb), s._whole())

    def share(self, total: Sums) -> float | None:
        """This group's share of the total's volume (of sum(b); of rows for a sum)."""
        if not self.ok or not total.ok:
            return None
        return _div(self.weight, total.weight)

    def top_share(self, total: Sums) -> float | None:
        """This group's share of the total's top part: "31% of late shipments"."""
        if not self.ok or not total.ok:
            return None
        return _div(self.sa, total.sa)

    def per_row(self) -> Sums:
        """The per-row companion rate of a sum (b = 1 on every row); a rate is returned
        unchanged. Gaps, scores and labels for sums are worked out on this."""
        if self.sb is not None:
            return self
        return Sums(
            self.n, self.sa, self.n, self.saa, self.sa, self.n, self.ref, self.sum_e, self.sum_ee, self.sum_e, self.ok
        )

    def complement(self) -> Sums:
        """The same rate counted the other way round (a becomes b - a): "3% missed"
        instead of "97% on time". A sum is returned unchanged."""
        if self.sb is None or self.saa is None or self.sab is None or self.sbb is None:
            return self
        flipped = self.ref is not None and self.sum_eb is not None
        return Sums(
            self.n,
            self.sb - self.sa,
            self.sb,
            max(0.0, self.sbb - 2 * self.sab + self.saa),
            self.sbb - self.sab,
            self.sbb,
            1.0 - self.ref if flipped else None,
            -self.sum_e if flipped else None,
            self.sum_ee if flipped else None,
            -self.sum_eb if flipped else None,
            self.ok,
        )

    def recentred(self, ref: float) -> Sums:
        """The same group with its centred sums moved to another reference."""
        if self.ref is None or self.ref == ref:
            return self
        d = self.ref - ref  # the new e is the old e + d*b
        if self.sb is None:
            base, cross, square = self.n, self.sum_e, self.n
        else:
            base, cross, square = self.sb, self.sum_eb, self.sbb
        if cross is None or square is None:
            return Sums(self.n, self.sa, self.sb, self.saa, self.sab, self.sbb, ok=self.ok)
        return Sums(
            self.n,
            self.sa,
            self.sb,
            self.saa,
            self.sab,
            self.sbb,
            ref,
            self.sum_e + d * base,
            self.sum_ee + 2 * d * cross + d * d * square,
            None if self.sb is None else cross + d * square,
            self.ok,
        )

    def as_dict(self) -> dict[str, Any]:
        """``{"value", "n", "a", "b"}`` as the Explore response carries them."""
        n = int(self.n) if float(self.n).is_integer() else self.n
        return {"value": self.value(), "n": n, "a": self.sa if self.ok else None, "b": self.sb if self.ok else None}

    # ---- adding and subtracting -----------------------------------------------------

    def _empty(self, ok: bool) -> Sums:
        centred = self.ref is not None
        if self.sb is None:
            return Sums(0, 0.0, None, 0.0, None, None, self.ref, 0.0 if centred else None, 0.0 if centred else None, None, ok)
        zero = 0.0 if centred else None
        return Sums(0, 0.0, 0.0, 0.0, 0.0, 0.0, self.ref, zero, zero, zero, ok)

    def _combine(self, other: Sums, sign: int) -> Sums:
        ok = self.ok and other.ok
        if (self.sb is None) != (other.sb is None):
            # one of them may be a blank placeholder such as Sums(); two real groups of
            # different families cannot be combined
            if other.n == 0 and other.sa == 0:
                return self if ok else self._empty(False)
            if self.n == 0 and self.sa == 0 and sign > 0:
                return other if ok else other._empty(False)
            return self._empty(False)
        n = self.n + sign * other.n
        if sign < 0 and n <= 0:
            return self._empty(ok)

        def both(x: float | None, y: float | None) -> float | None:
            return None if x is None or y is None else x + sign * y

        sb = both(self.sb, other.sb)
        sa = self.sa + sign * other.sa
        if sign < 0:  # float dust from subtracting equals
            sa = _undusted(sa, self.sa, other.sa)
            if sb is not None:
                sb = _undusted(sb, self.sb, other.sb)
        ref = sum_e = sum_ee = sum_eb = None
        if self.ref is not None and other.ref is not None:
            moved = other.recentred(self.ref)
            if moved.ref is not None:
                ref = self.ref
                sum_e, sum_ee = both(self.sum_e, moved.sum_e), both(self.sum_ee, moved.sum_ee)
                sum_eb = both(self.sum_eb, moved.sum_eb)
        elif self.ref is not None and other.n == 0:
            ref, sum_e, sum_ee, sum_eb = self.ref, self.sum_e, self.sum_ee, self.sum_eb
        elif other.ref is not None and self.n == 0 and sign > 0:
            ref, sum_e, sum_ee, sum_eb = other.ref, other.sum_e, other.sum_ee, other.sum_eb
        return Sums(
            n,
            sa,
            sb,
            both(self.saa, other.saa),
            both(self.sab, other.sab),
            both(self.sbb, other.sbb),
            ref,
            sum_e,
            sum_ee,
            sum_eb,
            ok,
        )

    def __add__(self, other: Sums) -> Sums:
        if not isinstance(other, Sums):
            return NotImplemented
        return self._combine(other, 1)

    def __radd__(self, other: Any) -> Sums:
        if other == 0:  # lets sum(list_of_sums) work
            return self
        return NotImplemented

    def __sub__(self, other: Sums) -> Sums:
        if not isinstance(other, Sums):
            return NotImplemented
        return self._combine(other, -1)


# --------------------------------------------------------------------------------------
# 2. Segment vs rest: gap, SE, conservative gap, score, eligibility, spread, impact
# --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SegmentGap:
    """One segment against everything else (design 2.4).

    For a sum or count measure ``value`` / ``rest_value`` / ``gap`` are per row (the hidden
    companion rate), ``share`` is the share of rows and ``top_share`` the share of the
    measure itself: "12% of shipments, 31% of detention cost".
    """

    family: str  # "rate" | "sum"
    n: float  # rows in the segment
    n_rest: float  # rows in everything else
    value: float | None  # r_seg
    rest_value: float | None  # r_rest: also what the overall would be without the segment
    overall: float | None  # R
    share: float | None  # w: share of volume
    top_share: float | None  # share of the top part (of the problem)
    gap: float | None  # g = r_seg - r_rest
    se: float | None  # sqrt(V_seg + V_rest)
    z: float | None  # |g| / SE
    z_luck: float | None  # evidence 1 for the noise label: the more cautious z, see ``luck_z``
    gap_c: float  # conservative gap: sign(g) * max(0, |g| - 2 SE)
    lo: float | None  # likely range of the gap: g - 2 SE
    hi: float | None  # ... to g + 2 SE
    times: float | None  # r_seg / r_rest, the "x" of "(7.7x, +41 points)"
    score: float  # standout score w (1 - w) |g_c|
    impact: float | None  # excess (r_seg - r_rest) * sum(b)_seg, in units of the top part
    eligible: bool  # may be shown as a standout
    reason: str | None  # why not: "no_value" | "few_rows" | "few_hits" | "small_gap"

    def big_gap(self, min_share: float = BIG_GAP_MIN_SHARE) -> float:
        """Sort key for "Biggest gap": |g_c| among segments with at least 2% of volume."""
        if self.share is None or self.share < min_share:
            return 0.0
        return abs(self.gap_c)

    def as_dict(self) -> dict[str, Any]:
        """The number fields of a segment in the Explore response."""
        return {
            "value": self.value,
            "share": self.share,
            "rest_value": self.rest_value,
            "gap": self.gap,
            "impact": self.impact,
            "score": self.score,
        }


def use_complement(overall: float | None, percent: bool = True, above: float = COMPLEMENT_ABOVE) -> bool:
    """True when a % measure should be phrased by what is missing (design 2.1: above 80%,
    "3% missed vs 1%")."""
    value = _f(overall)
    return bool(percent) and value is not None and value > above


def direction_word(gap: float | None, better: str | None = None) -> str:
    """The plain word for the side a gap is on: "worse" / "better" when the good direction
    is known ("lower" or "higher"), otherwise "higher" / "lower"."""
    up = (_f(gap) or 0.0) >= 0
    if better == "lower":
        return "worse" if up else "better"
    if better == "higher":
        return "better" if up else "worse"
    return "higher" if up else "lower"


def _compare(x: Sums, y: Sums, caution: float) -> tuple[Any, ...]:
    """x against y: (value_x, value_y, gap, se, z, lo, hi)."""
    value, other = x.value(), y.value()
    gap = None if value is None or other is None else _fin(value - other)
    v_x, v_y = x.variance(), y.variance()
    se = None if v_x is None or v_y is None else _sqrt(_fin(v_x + v_y))
    if gap is None or se is None:
        return value, other, gap, se, _z(gap, se), None, None
    return value, other, gap, se, _z(gap, se), _fin(gap - caution * se), _fin(gap + caution * se)


def luck_z(x: Sums, y: Sums) -> float | None:
    """Evidence 1 for x against y (two separate sets of rows, both rates or both sums): how
    many uncertainties wide the gap is, on the more cautious of two readings.

    The design's z = |gap| / sqrt(V_x + V_y) lets each side bring its own spread. A side
    that came out low by luck then also looks steadier than it is (3 late of 500 has an
    SE near zero), and its gap is over-rated. So z is also worked out with the spread luck
    alone would give - every row's distance from the overall value, e = a - R b, pooled
    over both sides: V0 = S^2 (n_x / sb_x^2 + n_y / sb_y^2), S^2 = sum of e^2 / (n - 1) -
    and the smaller of the two is returned. For a segment smaller than the rest that runs
    worse on a rate under 50% the design's z is normally the smaller one already, so the
    usual standout is judged exactly as designed. None when the gap or its uncertainty
    cannot be worked out. With ``CAUTIOUS_Z = False`` (read on every call) this is the
    design's z and nothing else.
    """
    s, r = x.per_row(), y.per_row()
    value, other, gap, se, z, _, _ = _compare(s, r, CAUTION)
    if z is None or gap is None or not CAUTIOUS_Z:
        return z
    both = s + r
    level = both.value()
    spread_x, spread_y = s.spread_about(level), r.spread_about(level)
    if level is None or spread_x is None or spread_y is None or both.n < 2:
        return z
    per_row = _div(spread_x + spread_y, both.n - 1)
    weight_x, weight_y = _div(s.n, s.weight * s.weight), _div(r.n, r.weight * r.weight)
    if per_row is None or weight_x is None or weight_y is None:
        return z
    shared = _z(gap, _sqrt(_fin(per_row * (weight_x + weight_y))))
    return z if shared is None else min(z, shared)


def segment_vs_rest(
    seg: Sums,
    total: Sums,
    *,
    rest: Sums | None = None,
    percent: bool | None = None,
    min_rows: int = MIN_ROWS,
    min_hits: int = MIN_HITS,
    material: float = MATERIAL_GAP,
    caution: float = CAUTION,
) -> SegmentGap:
    """A segment against everything else: gap, SE, conservative gap, score, impact and
    whether it may be shown (design 2.4).

    ``rest`` defaults to ``total - seg``. ``percent`` says the measure is a % of rows (then
    5 hits and 5 misses are needed on each side); None works it out from the sums.
    Eligible: ``min_rows`` rows each side and |gap| at least ``material`` of the overall
    value (of what is missing, for a % above 80%, since that is how it is phrased).
    """
    family = "sum" if seg.is_sum else "rate"
    if rest is None:
        rest = total - seg
    top_share = seg.top_share(total)
    s, r, t = seg.per_row(), rest.per_row(), total.per_row()
    value, rest_value, gap, se, z, lo, hi = _compare(s, r, caution)
    overall = t.value()
    share = s.share(t)
    gap_c = 0.0
    if gap is not None and se is not None:
        gap_c = math.copysign(max(0.0, abs(gap) - caution * se), gap) + 0.0
    w = 0.0 if share is None else min(1.0, max(0.0, share))
    score = _fin(w * (1.0 - w) * abs(gap_c)) or 0.0
    impact = None if gap is None else _fin(gap * s.weight)

    is_percent = t.looks_like_percent() if percent is None else bool(percent)
    reason = None
    if value is None or rest_value is None or gap is None or overall is None:
        reason = "no_value"
    elif s.n < min_rows or r.n < min_rows:
        reason = "few_rows"
    elif is_percent and min(s.hits, s.misses, r.hits, r.misses) < min_hits:
        reason = "few_hits"
    else:
        base = abs(overall)
        if is_percent and overall > COMPLEMENT_ABOVE:
            base = abs(1.0 - overall)
        if gap == 0 or abs(gap) < material * base:
            reason = "small_gap"
    return SegmentGap(
        family,
        s.n,
        r.n,
        value,
        rest_value,
        overall,
        share,
        top_share,
        gap,
        se,
        z,
        luck_z(s, r),
        gap_c,
        lo,
        hi,
        _div(value, rest_value),
        score,
        impact,
        reason is None,
        reason,
    )


def dimension_spread(segments: Iterable[Sums], total: Sums | None = None) -> float:
    """How strongly a dimension separates the measure (card order, design 2.4):
    sqrt( sum of w * max(0, (r_seg - R)^2 - V_seg) ). Segments too thin to have an
    uncertainty add nothing."""
    groups = [g.per_row() for g in segments]
    whole = Sums.total(groups) if total is None else total.per_row()
    overall, volume = whole.value(), whole.weight
    if overall is None or not volume:
        return 0.0
    acc = 0.0
    for g in groups:
        r, v = g.value(), g.variance()
        w = _div(g.weight, volume)
        if r is None or v is None or w is None or w <= 0:
            continue
        acc += w * max(0.0, (r - overall) * (r - overall) - v)
    return _sqrt(_fin(acc)) or 0.0


def overlap_share(candidate: Sums, overlap: Sums) -> float | None:
    """Share of a candidate's rows that sit inside an already picked segment
    (de-duplication rule 2: at 80% or more, re-score on the rows outside)."""
    return _div(overlap.n, candidate.n)


def rescore_outside(candidate: Sums, overlap: Sums, picked: Sums, total: Sums, **rules: Any) -> SegmentGap:
    """A candidate re-scored on the rows outside a picked segment: (candidate - overlap)
    against the rest of (total - picked). Dropped by the caller when it has under 30 rows
    or a conservative gap of 0."""
    return segment_vs_rest(candidate - overlap, total - picked, **rules)


def excess_kept(narrow: SegmentGap | float | None, wide: SegmentGap | float | None) -> float | None:
    """Share of the wider segment's excess that the narrower one keeps (de-duplication
    rule 3: prefer the narrowest keeping at least 80%)."""
    a = narrow.impact if isinstance(narrow, SegmentGap) else _f(narrow)
    b = wide.impact if isinstance(wide, SegmentGap) else _f(wide)
    return _div(a, b)


def path_stop(
    depth: int,
    label: str | None,
    n: float,
    score: float,
    previous_score: float | None = None,
    *,
    max_depth: int = PATH_MAX_DEPTH,
    min_rows: int = PATH_MIN_ROWS,
    min_score: float = PATH_MIN_SCORE,
) -> str | None:
    """Why the root-cause path stops before taking a step, or None to go on.

    ``depth`` = steps already on the path; ``label`` / ``n`` / ``score`` describe the best
    segment of the next scan. Reasons: "depth", "label" (below Likely), "rows" (under 100),
    "score" (under 25% of the previous step).
    """
    if depth >= max_depth:
        return "depth"
    if label not in (SOLID, LIKELY):
        return "label"
    if (_f(n) or 0) < min_rows:
        return "rows"
    previous = _f(previous_score)
    if previous is not None and previous > 0 and (_f(score) or 0.0) < min_score * previous:
        return "score"
    return None


@dataclass(frozen=True, slots=True)
class Concentration:
    """ "{k} of {total} {dims} make up {share} of {measure}." """

    k: int  # segments needed
    total: int  # segments with anything in them
    share: float | None  # what those k hold


def concentration(values: Iterable[Any], at_least: float = CONCENTRATION_SHARE) -> Concentration:
    """The fewest segments whose parts add up to ``at_least`` of the total (largest first).
    Parts that are zero, negative or not numbers are left out."""
    parts = sorted((v for v in _clean(values) if v > 0), reverse=True)
    whole = math.fsum(parts)
    if not parts or whole <= 0:
        return Concentration(0, 0, None)
    running = 0.0
    for k, part in enumerate(parts, 1):
        running += part
        if running >= at_least * whole - 1e-12 * whole:
            return Concentration(k, len(parts), min(1.0, running / whole))
    return Concentration(len(parts), len(parts), 1.0)


def ordered_bands(values: Sequence[Any], min_bands: int = MIN_ORDERED_BANDS) -> str | None:
    """ "rising" or "falling" when at least 4 ordered bands move strictly one way, else None."""
    if any(_f(v) is None for v in values):
        return None
    series = [float(v) for v in values]
    if len(series) < min_bands:
        return None
    steps = [b - a for a, b in itertools.pairwise(series)]
    if all(step > 0 for step in steps):
        return "rising"
    if all(step < 0 for step in steps):
        return "falling"
    return None


# --------------------------------------------------------------------------------------
# 3. "Is it noise?" (design 2.8)
# --------------------------------------------------------------------------------------


def chance_by_luck(z: float | None) -> float | None:
    """Evidence 1: the chance that luck alone gives a gap at least this many SEs wide,
    erfc(z / sqrt 2)."""
    value = _f(z)
    if value is None:
        return None
    return math.erfc(abs(value) / _SQRT2)


def sign_test(k: int, t: int) -> float:
    """Evidence 2: the chance that a fair coin lands the same way in at least k of t
    periods, sum of C(t, i) for i >= k, over 2^t."""
    t = int(_f(t) or 0)
    k = int(_f(k) or 0)
    if t <= 0 or k <= 0:
        return 1.0
    k = min(k, t)
    if t > _SIGN_EXACT_MAX:
        # far more periods than a trend ever has: a normal curve, half a step in, keeps this quick
        z = (k - 0.5 - t / 2.0) / math.sqrt(t / 4.0)
        return min(1.0, 0.5 * math.erfc(z / _SQRT2))
    term = math.comb(t, k)
    total = 0
    for i in range(k, t + 1):  # C(t, i + 1) = C(t, i) (t - i) / (i + 1), in whole numbers
        total += term
        term = term * (t - i) // (i + 1)
    return total / 2**t


def count_same_side(
    pairs: Iterable[tuple[Sums, Sums]], gap: float | None, *, min_rows: int = SIGN_MIN_ROWS
) -> tuple[int, int]:
    """(k, T'): over (segment, rest) pairs, one per period, how many usable periods there
    are (``min_rows`` rows on each side, both values known) and in how many the segment
    sits on the same side of the rest as the overall ``gap``. A tie is not the same side."""
    side = _sign(_f(gap))
    k = t = 0
    for seg, rest in pairs:
        s, r = seg.per_row(), rest.per_row()
        if s.n < min_rows or r.n < min_rows:
            continue
        a, b = s.value(), r.value()
        if a is None or b is None:
            continue
        t += 1
        if side and _sign(a - b) == side:
            k += 1
    return k, t


def same_side_periods(
    seg_by_period: Mapping[Key, Sums],
    total_by_period: Mapping[Key, Sums],
    gap: float | None,
    *,
    min_rows: int = SIGN_MIN_ROWS,
    skip: Iterable[Key] = (),
) -> tuple[int, int]:
    """(k, T') for the sign check, straight from the scan: the segment's Sums per period
    (the (t, d) rows) and everything's Sums per period (the (t) rows). The rest of each
    period is total - segment. ``skip`` names unfinished periods to leave out."""
    left_out = set(skip)
    empty = Sums()
    pairs = []
    for period, whole in total_by_period.items():
        if period in left_out:
            continue
        seg = seg_by_period.get(period, empty)
        pairs.append((seg if seg.n else whole._empty(True), whole - seg))
    return count_same_side(pairs, gap, min_rows=min_rows)


@dataclass(frozen=True, slots=True)
class Pairings:
    """Every period of B against every period of A (Mann-Whitney)."""

    n_a: int  # periods in A
    n_b: int  # periods in B
    higher: int  # pairings where the B period is higher
    lower: int  # ... where it is lower
    ties: int
    pairs: int  # n_a * n_b
    u: float  # higher + ties / 2
    chance: float  # two-sided chance of a split this lopsided by luck
    method: str  # "exact" | "normal" | "none"
    direction: int  # +1 B tends higher, -1 lower, 0 neither

    def won(self, direction: int | None = None) -> int:
        """Pairings that went the given way (default: the way B tends)."""
        side = self.direction if direction is None else direction
        return self.higher if side >= 0 else self.lower


@functools.lru_cache(maxsize=256)
def _rank_sum_counts(ranks: tuple[int, ...], take: int) -> tuple[int, ...]:
    """counts[s] = the number of ways ``take`` of the ranks add up to s. Each count sits
    in its own slot of one big whole number, so adding a rank is one shift and one add."""
    width = math.comb(len(ranks), take).bit_length() + 1
    slots = [0] * (take + 1)
    slots[0] = 1
    for seen, rank in enumerate(ranks):
        shift = rank * width
        for j in range(min(seen, take - 1), -1, -1):
            if slots[j]:
                slots[j + 1] += slots[j] << shift
    packed, mask, counts = slots[take], (1 << width) - 1, []
    while packed:
        counts.append(packed & mask)
        packed >>= width
    return tuple(counts)


def mann_whitney(a: Iterable[Any], b: Iterable[Any], *, exact_max: int = PAIRINGS_EXACT_MAX) -> Pairings:
    """Period values of A against period values of B (design 2.8, A vs B).

    Up to ``exact_max`` periods a side the chance is exact: every way of dealing the
    observed values into the two sides is counted (ties keep their shared middle rank).
    Beyond that a normal curve with the correction for ties and for whole steps is used.
    Two-sided: 2 x the smaller tail, capped at 1.
    """
    xs, ys = sorted(_clean(a)), sorted(_clean(b))
    n_a, n_b = len(xs), len(ys)
    if not n_a or not n_b:
        return Pairings(n_a, n_b, 0, 0, 0, 0, 0.0, 1.0, "none", 0)
    higher = ties = below = upto = 0
    for y in ys:
        while below < n_a and xs[below] < y:
            below += 1
        upto = max(upto, below)
        while upto < n_a and xs[upto] <= y:
            upto += 1
        higher += below
        ties += upto - below
    pairs = n_a * n_b
    lower = pairs - higher - ties
    u = higher + ties / 2.0
    groups = [(value, len(list(run))) for value, run in itertools.groupby(sorted(xs + ys))]
    size = n_a + n_b
    if max(n_a, n_b) <= exact_max:
        doubled: dict[float, int] = {}
        ranks: list[int] = []
        position = 0
        for value, count in groups:
            rank = (position + 1) + (position + count)  # twice the shared middle rank
            doubled[value] = rank
            ranks.extend([rank] * count)
            position += count
        observed = sum(doubled[y] for y in ys)
        counts = _rank_sum_counts(tuple(ranks), n_b)
        at_most, at_least = sum(counts[: observed + 1]), sum(counts[observed:])
        chance = min(1.0, 2.0 * min(at_most, at_least) / math.comb(size, n_b))
        method = "exact"
    else:
        tie_term = sum(c * c * c - c for _, c in groups) / (size * (size - 1))
        variance = pairs / 12.0 * ((size + 1) - tie_term)
        if variance <= 0:
            chance = 1.0
        else:
            z = max(0.0, abs(u - pairs / 2.0) - 0.5) / math.sqrt(variance)
            chance = math.erfc(z / _SQRT2)
        method = "normal"
    return Pairings(n_a, n_b, higher, lower, ties, pairs, u, chance, method, _sign(higher - lower))


def usual_swing(series: Iterable[Any]) -> float | None:
    """The usual one-period swing: the median size of period-to-period changes."""
    values = _clean(series)
    if len(values) < 2:
        return None
    return statistics.median(abs(b - a) for a, b in itertools.pairwise(values))


def swing_ratio(delta: float | None, series: Iterable[Any], *, min_periods: int = SWING_MIN_PERIODS) -> float | None:
    """|change| / usual one-period swing, for A vs B with under 5 periods a side. Needs at
    least 8 periods overall, else None. Capped at BIG when the series never moves."""
    values = _clean(series)
    change = _f(delta)
    if change is None or len(values) < min_periods:
        return None
    swing = usual_swing(values)
    if swing is None:
        return None
    if swing <= 0:
        return 0.0 if change == 0 else BIG
    return min(abs(change) / swing, BIG)


def finest_grain(
    rows_by_grain: Mapping[str, Iterable[Any]], *, min_rows: int = PAIRINGS_MIN_ROWS, grains: Sequence[str] = GRAINS
) -> str | None:
    """The finest grain whose every complete period has at least 30 rows (the grain the
    period-against-period check runs on). ``rows_by_grain`` maps a grain to its periods'
    row counts; None when no grain qualifies."""
    for grain in grains:
        counts = rows_by_grain.get(grain)
        if counts is None:
            continue
        counts = _clean(counts)
        if counts and min(counts) >= min_rows:
            return grain
    return None


@dataclass(frozen=True, slots=True)
class Noise:
    """A noise label with its plain sentence and the numbers behind it."""

    label: str  # "solid" | "likely" | "noise" | "few"
    text: str  # "Solid: 1,334 rows vs 22,159; worse in 3 of 3 weeks."
    evidence: dict[str, Any]
    why: tuple[str, ...] = ()  # plain sentences for the "why" popover

    @property
    def name(self) -> str:
        return LABEL_NAMES[self.label]

    def as_dict(self) -> dict[str, Any]:
        """``{"label", "text", "evidence"}`` as the Explore response carries it."""
        return {"label": self.label, "text": self.text, "evidence": dict(self.evidence, why=list(self.why))}


def solid_sentence(n: Any, n_rest: Any, k: Any = None, periods: Any = None, *, grain: str = "week", word: str = "worse") -> str:
    """ "Solid: {n} rows vs {n_rest}; worse in {k} of {T} weeks." Without periods it says
    the gap was not checked over time."""
    rows = f"{_count(n)} {_noun(n, 'row')} vs {_count(n_rest)}"
    if k is None or periods is None:
        return f"Solid: {rows}; not checked over time."
    return f"Solid: {rows}; {word} in {_count(k)} of {_count(periods)} {_noun(periods, grain)}."


def likely_sentence(k: Any, periods: Any, *, grain: str = "week") -> str:
    """ "Likely real: clear gap, but held in only {k} of {T} weeks." """
    return f"Likely real: clear gap, but held in only {_count(k)} of {_count(periods)} {_noun(periods, grain)}."


def could_be_noise_sentence(n: Any, lo: str | None = None, hi: str | None = None) -> str:
    """ "Could be noise: {n} rows; likely range {lo} to {hi}." The range is left off when it
    is not given."""
    text = f"Could be noise: {_count(n)} {_noun(n, 'row')}"
    if lo is not None and hi is not None:
        text += f"; likely range {lo} to {hi}"
    return text + "."


def too_few_rows_sentence(n: Any, n_rest: Any, min_rows: int = MIN_ROWS) -> str:
    """ "Too few rows: {n} rows vs {n_rest}; 30 needed on each side." """
    return f"Too few rows: {_count(n)} {_noun(n, 'row')} vs {_count(n_rest)}; {min_rows} needed on each side."


def noise_label(
    n: Any,
    n_rest: Any,
    z: float | None = None,
    *,
    chance: float | None = None,
    m: int = 1,
    same_side: int | None = None,
    periods: int | None = None,
    pairings: Pairings | None = None,
    agrees: bool = True,
    swing: float | None = None,
    lo: str | None = None,
    hi: str | None = None,
    grain: str = "week",
    word: str = "worse",
    min_rows: int = MIN_ROWS,
    solid: float = SOLID_CHANCE,
    likely: float = LIKELY_CHANCE,
    sign_chance: float = SIGN_CHANCE,
    min_periods: int = SIGN_MIN_PERIODS,
    pairings_solid: float = PAIRINGS_SOLID,
    pairings_likely: float = PAIRINGS_LIKELY,
    swing_likely: float = SWING_LIKELY,
) -> Noise:
    """The noise label (design 2.8): two pieces of evidence, the label is the weaker.

    Evidence 1, rows: ``z`` = |gap| / SE (or ``chance`` directly), chance = erfc(z / sqrt 2),
    times ``m`` (segments scanned; 1 when the user picked it).
    Evidence 2, periods - pass one of:
      * ``same_side`` and ``periods``: the segment was on the gap's side in k of T' usable
        periods (sign check; from T' = 6);
      * ``pairings``: a ``mann_whitney`` result for A vs B (``agrees`` False when the
        periods lean the other way from the overall change);
      * ``swing``: |change| / usual one-period swing (never better than Likely).
    With none of them the label rests on evidence 1 and the sentence says so.

    Solid: chance x m <= 0.01 and (sign chance <= 0.05 or pairings chance <= 0.001).
    Likely: chance x m <= 0.10 and (k/T' >= 2/3 or pairings chance <= 0.01 or swing >= 4).
    Too few rows: under ``min_rows`` on either side. Could be noise: anything else.
    Under 6 periods the sign check cannot run: evidence 1 decides, except that a segment on
    the gap's side in fewer than 2/3 of them is held at Likely.

    ``lo`` / ``hi`` are the gap's likely range already formatted, ``word`` the side
    ("worse", "better", "higher", "lower"), ``grain`` the period name.
    """
    rows, rows_rest = _f(n) or 0, _f(n_rest) or 0
    scanned = max(1, int(_f(m) or 1))
    z = _f(z)
    luck = _f(chance)
    if luck is None:
        luck = chance_by_luck(z)
    adjusted = None if luck is None else min(1.0, max(0.0, luck) * scanned)
    grade_rows = 1
    if adjusted is not None:
        grade_rows = 3 if adjusted <= solid else 2 if adjusted <= likely else 1

    k, t = int(_f(same_side) or 0), int(_f(periods) or 0)
    k = max(0, min(k, t))
    kind, grade_time, time_chance, ratio = "none", None, None, _f(swing)
    need, of = SAME_SIDE_SHARE
    if same_side is not None and periods is not None and t >= 2:
        if t >= min_periods:
            kind, time_chance = "periods", sign_test(k, t)
            grade_time = 3 if time_chance <= sign_chance else 2 if of * k >= need * t else 1
        else:
            kind = "few_periods"
            grade_time = 3 if of * k >= need * t else 2
    elif pairings is not None and pairings.pairs > 0:
        kind, time_chance = "pairings", pairings.chance
        grade_time = 1
        if agrees:
            grade_time = 3 if time_chance <= pairings_solid else 2 if time_chance <= pairings_likely else 1
    elif ratio is not None:
        kind = "swing"
        grade_time = 2 if ratio >= swing_likely else 1

    few = rows < min_rows or rows_rest < min_rows
    label = FEW if few else _GRADE[min(grade_rows, 3 if grade_time is None else grade_time)]
    limited = None
    if not few:
        if grade_time is None:
            limited = "rows" if grade_rows < 3 else None
        elif grade_rows < grade_time:
            limited = "rows"
        elif grade_time < grade_rows:
            limited = "time"
        elif grade_rows < 3:
            limited = "both"

    g, gs = grain, _plural(grain)
    both_rows = f"{_count(rows)} {_noun(rows, 'row')} vs {_count(rows_rest)}"
    won = pairings.won(None if agrees else -pairings.direction) if pairings is not None else 0
    all_pairs = pairings.pairs if pairings is not None else 0
    if kind in ("periods", "few_periods"):
        held = f"{word} in {k:,} of {t:,} {_noun(t, grain)}"
    elif kind == "pairings":
        held = f"{word} in {won:,} of {all_pairs:,} {g}-to-{g} {_noun(all_pairs, 'pairing')}"
    elif kind == "swing":
        held = f"{_times(ratio)} times the usual {g}-to-{g} swing"
    else:
        held = "not checked over time"

    if label == FEW:
        text = too_few_rows_sentence(rows, rows_rest, min_rows)
    elif label == SOLID:
        text = f"Solid: {both_rows}; {held}."
    elif label == LIKELY:
        if limited == "time":
            if kind == "pairings" and won == all_pairs:
                text = f"Likely real: clear gap, {held}, but too few {gs} to be sure."
            elif kind == "pairings":
                text = (
                    f"Likely real: clear gap, but held in only {won:,} of {all_pairs:,} "
                    f"{g}-to-{g} {_noun(all_pairs, 'pairing')}."
                )
            elif kind == "swing":
                text = f"Likely real: clear gap, {held}, but too few {gs} to check further."
            else:
                text = likely_sentence(k, t, grain=grain)
        elif limited == "rows" and grade_time is not None:
            text = f"Likely real: {held}, but the gap is modest for {both_rows}."
        else:
            text = f"Likely real: {both_rows}; {held}."
    elif grade_rows == 1:
        if luck is None:
            text = "Could be noise: the gap could not be measured against luck."
        elif scanned > 1 and luck <= likely:
            text = f"Could be noise: {scanned:,} segments scanned"
            text += f"; likely range {lo} to {hi}." if lo is not None and hi is not None else "."
        else:
            text = could_be_noise_sentence(rows, lo, hi)
    elif kind == "pairings" and not agrees:
        text = f"Could be noise: clear gap overall, but the {gs} lean the other way ({held})."
    elif kind == "swing":
        text = f"Could be noise: the change is only {held}."
    else:
        text = f"Could be noise: clear gap overall, but {held.replace(' in ', ' in only ', 1)}."

    if few:
        why_rows = f"Only {both_rows}: {min_rows} needed on each side."
    elif adjusted is None:
        why_rows = f"{both_rows[:1].upper()}{both_rows[1:]}: the gap could not be measured against luck."
    else:
        why_rows = f"{both_rows[:1].upper()}{both_rows[1:]}: by luck {_one_in(adjusted)}"
        why_rows += f" ({scanned:,} segments scanned)." if scanned > 1 else "."
    if kind in ("periods", "pairings"):
        why_time = f"Over time: {held}; by luck {_one_in(time_chance)}."
    elif kind == "few_periods":
        why_time = f"Over time: {held}; too few {gs} to test."
    elif kind == "swing":
        why_time = f"Over time: the change is {held}; too few {gs} to test further."
    else:
        why_time = "Not checked over time."

    evidence = {
        "rows": rows,
        "rows_rest": rows_rest,
        "z": z,
        "chance": luck,
        "scanned": scanned,
        "chance_scanned": adjusted,
        "rows_say": _GRADE[grade_rows],
        "time_check": kind,
        "same_side": k if kind in ("periods", "few_periods") else None,
        "periods": t if kind in ("periods", "few_periods") else None,
        "pairings_won": won if kind == "pairings" else None,
        "pairings": all_pairs if kind == "pairings" else None,
        "time_chance": time_chance,
        "swing": ratio if kind == "swing" else None,
        "time_says": None if grade_time is None else _GRADE[grade_time],
        "limited_by": limited,
        "range": [lo, hi] if lo is not None and hi is not None else None,
    }
    return Noise(label, text, evidence, (why_rows, why_time))


def segment_noise(gap: SegmentGap, *, better: str | None = None, **evidence: Any) -> Noise:
    """The noise label of a segment-vs-rest gap. Keyword arguments as ``noise_label``
    (``m``, ``same_side``, ``periods``, ``lo``, ``hi``, ``grain``, ``word``). Evidence 1 is
    ``gap.z_luck``, the more cautious reading of the gap's width (see ``luck_z``).

    The side word follows the gap: with ``better`` ("lower" / "higher", the measure's good
    direction) it is "worse" or "better", without it "higher" or "lower"; an explicit
    ``word`` wins."""
    evidence.setdefault("word", direction_word(gap.gap, better))
    return noise_label(gap.n, gap.n_rest, gap.z_luck, **evidence)


@dataclass(frozen=True, slots=True)
class Change:
    """A (before) against B (after) as a whole."""

    family: str
    n_a: float
    n_b: float
    a_value: float | None  # R_A (a sum: the total, per week when scaled)
    b_value: float | None
    delta: float | None  # B - A
    relative: float | None  # delta / |A|
    se: float | None
    z: float | None
    lo: float | None  # likely range of the change: delta - 2 SE
    hi: float | None
    z_luck: float | None = None  # evidence 1 for the noise label (rates: see ``luck_z``; sums: z)


def change_gap(a: Sums, b: Sums, *, per_a: float = 1.0, per_b: float = 1.0, caution: float = CAUTION) -> Change:
    """The change from A to B with its uncertainty (evidence 1 for A vs B).

    Rate: delta = R_B - R_A, SE = sqrt(V_A + V_B). Sum: delta = N_B - N_A and
    z = delta / sqrt(saa_A + saa_B). ``per_a`` / ``per_b`` divide a sum's totals (weeks or
    days on each side) when the two periods differ in length; rates ignore them.
    """
    family = "sum" if a.is_sum else "rate"
    if a.is_sum != b.is_sum or not a.ok or not b.ok:
        return Change(family, a.n, b.n, None, None, None, None, None, None, None, None)
    if a.is_sum:
        pa, pb = _per(per_a), _per(per_b)
        a_value, b_value = _div(a.sa, pa), _div(b.sa, pb)
        v_a, v_b = a.variance(), b.variance()
        part_a, part_b = _div(v_a, pa * pa), _div(v_b, pb * pb)
        se = None if part_a is None or part_b is None else _sqrt(_fin(part_a + part_b))
        delta = None if a_value is None or b_value is None else _fin(b_value - a_value)
        z = _z(delta, se)
        lo = hi = None
        if delta is not None and se is not None:
            lo, hi = _fin(delta - caution * se), _fin(delta + caution * se)
        cautious = z
    else:
        b_value, a_value, delta, se, z, lo, hi = _compare(b, a, caution)
        cautious = luck_z(b, a)
    relative = None if delta is None or a_value is None else _div(delta, abs(a_value))
    return Change(family, a.n, b.n, a_value, b_value, delta, relative, se, z, lo, hi, cautious)


def change_noise(
    a: Sums,
    b: Sums,
    *,
    a_periods: Iterable[Any] | None = None,
    b_periods: Iterable[Any] | None = None,
    per_a: float = 1.0,
    per_b: float = 1.0,
    better: str | None = None,
    min_side: int = PAIRINGS_MIN_PERIODS,
    exact_max: int = PAIRINGS_EXACT_MAX,
    **evidence: Any,
) -> Noise:
    """The noise label of an A-vs-B change (design 2.8, rows 2 and 3 of the table).

    ``a_periods`` / ``b_periods`` are the period values on each side, in time order, at the
    finest grain with at least 30 rows per period (see ``finest_grain``). With 5 or more
    periods a side they are compared pairing by pairing; with fewer, and 8 or more overall,
    the change is set against the usual one-period swing; otherwise evidence 1 stands
    alone. Other keyword arguments as ``noise_label`` (``m``, ``lo``, ``hi``, ``grain``).
    """
    change = change_gap(a, b, per_a=per_a, per_b=per_b)
    xs, ys = _clean(a_periods), _clean(b_periods)
    evidence.setdefault("word", direction_word(change.delta, better))
    if len(xs) >= min_side and len(ys) >= min_side:
        result = mann_whitney(xs, ys, exact_max=exact_max)
        evidence["pairings"] = result
        evidence["agrees"] = result.direction != 0 and result.direction == _sign(change.delta)
    elif xs and ys and len(xs) + len(ys) >= SWING_MIN_PERIODS:
        step = change.delta
        if a.is_sum:  # period totals: compare the typical period on each side
            step = statistics.fmean(ys) - statistics.fmean(xs)
        evidence["swing"] = swing_ratio(step, xs + ys)
    return noise_label(b.n, a.n, change.z_luck, **evidence)


# --------------------------------------------------------------------------------------
# 4. A vs B: contributions, the exact mix / like-for-like bridge, rounding
# --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Contribution:
    key: Key
    a: float  # the part in A
    b: float  # the part in B
    delta: float  # c_s = b - a
    share: float | None  # of the total change (blank when the total did not move)
    tag: str | None  # "new" | "gone" | None


@dataclass(frozen=True, slots=True)
class Contributions:
    """Additive change: the parts' changes add up to the total's (design 2.5, sums)."""

    a: float
    b: float
    delta: float  # exactly the sum of the items' deltas
    items: tuple[Contribution, ...]


def contributions(
    a: Mapping[Key, Sums | float | None],
    b: Mapping[Key, Sums | float | None],
    *,
    per_a: float = 1.0,
    per_b: float = 1.0,
) -> Contributions:
    """Who moved a total: c_s = N_sB - N_sA for every segment, and they add up to the
    change. Values are Sums (their top part is used) or plain numbers. ``per_a`` /
    ``per_b`` divide each side (weeks, days) when the periods differ in length."""
    pa, pb = _per(per_a), _per(per_b)

    def part(source: Mapping[Key, Any], key: Key, per: float) -> tuple[float, bool]:
        item = source.get(key)
        if isinstance(item, Sums):
            value = _div(item.sa, per) if item.ok and item.n > 0 else None
        else:
            value = _div(_f(item), per)
        return (0.0, False) if value is None else (value, True)

    keys = list(a) + [key for key in b if key not in a]
    rows = []
    for key in keys:
        (x, in_a), (y, in_b) = part(a, key, pa), part(b, key, pb)
        change = _fin(y - x)
        if (not in_a and not in_b) or change is None:
            continue
        rows.append((key, x, y, change, "new" if not in_a else "gone" if not in_b else None))
    delta = _fsum(row[3] for row in rows) or 0.0
    items = tuple(Contribution(key, x, y, c, _div(c, delta), tag) for key, x, y, c, tag in rows)
    return Contributions(_fsum(row[1] for row in rows) or 0.0, _fsum(row[2] for row in rows) or 0.0, delta, items)


@dataclass(frozen=True, slots=True)
class BridgeSegment:
    """One segment's part in a rate change."""

    key: Key
    a_value: float | None  # r_sA (blank when the segment is not in A)
    b_value: float | None  # r_sB
    a_share: float  # w_sA: share of sum(b) in A
    b_share: float  # w_sB
    delta: float | None  # r_sB - r_sA (blank for new and gone segments)
    like_for_like: float  # 1/2 (w_sA + w_sB) (r_sB - r_sA)
    mix: float  # (w_sB - w_sA) (1/2 (r_sA + r_sB) - 1/2 (R_A + R_B))
    contribution: float  # like_for_like + mix
    top_a: float  # N_sA, the top part in A (scaled by per_a)
    top_b: float  # N_sB
    top_delta: float  # N_sB - N_sA: the additive contribution to the total
    tag: str | None  # "new" | "gone" | None

    def as_dict(self, additive: bool = False) -> dict[str, Any]:
        """The ``cmp`` block of a segment in the Explore response. ``additive`` gives the
        form for sums: values are the parts and the contribution is their difference."""
        if additive:
            return {
                "a_value": self.top_a,
                "b_value": self.top_b,
                "a_share": self.a_share,
                "b_share": self.b_share,
                "delta": self.top_delta,
                "like_for_like": None,
                "mix": None,
                "contribution": self.top_delta,
                "tag": self.tag,
            }
        return {
            "a_value": self.a_value,
            "b_value": self.b_value,
            "a_share": self.a_share,
            "b_share": self.b_share,
            "delta": self.delta,
            "like_for_like": self.like_for_like,
            "mix": self.mix,
            "contribution": self.contribution,
            "tag": self.tag,
        }


@dataclass(frozen=True, slots=True)
class Bridge:
    """The exact change bridge (design 2.5).

    Rate: ``like_for_like + mix == delta`` (= R_B - R_A), nothing left over.
    Total with a rate behind it: ``volume + top_mix + top_like_for_like == top_delta``
    (= N_B - N_A), with volume = mid rate x change in sum(b).
    ``ok`` is False when either side has nothing underneath; the numbers are then 0 / blank.
    """

    ok: bool
    family: str  # of the measure given: "rate" | "sum"
    a_value: float | None  # R_A
    b_value: float | None  # R_B
    delta: float | None  # R_B - R_A
    like_for_like: float  # the same segments performing differently
    mix: float  # volume shifting between segments
    top_a: float  # N_A
    top_b: float  # N_B
    top_delta: float  # N_B - N_A
    base_a: float  # D_A = sum(b) in A (rows for a sum)
    base_b: float
    volume: float | None  # mid rate x (D_B - D_A)
    top_mix: float | None  # mid volume x mix
    top_like_for_like: float | None  # mid volume x like_for_like
    segments: tuple[BridgeSegment, ...]

    def as_dict(self, total: bool | None = None) -> dict[str, Any]:
        """``{"delta", "like_for_like", "mix", "volume"}``. ``total`` picks the split of
        the total (with volume) over the split of the rate; default: by measure family."""
        if self.family == "sum" if total is None else total:
            return {
                "delta": self.top_delta,
                "like_for_like": self.top_like_for_like,
                "mix": self.top_mix,
                "volume": self.volume,
            }
        return {"delta": self.delta, "like_for_like": self.like_for_like, "mix": self.mix, "volume": None}


def bridge(
    a: Mapping[Key, Sums],
    b: Mapping[Key, Sums],
    *,
    per_a: float = 1.0,
    per_b: float = 1.0,
) -> Bridge:
    """The exact mix / like-for-like bridge from A to B over one dimension (design 2.5).

    ``a`` and ``b`` map every segment of the dimension (the folded "All others" included)
    to its Sums on that side; the overall values are taken from their totals. For each
    segment, with w = its share of sum(b) on that side and R = the overall value::

        like_for_like_s = 1/2 (w_sA + w_sB) (r_sB - r_sA)
        mix_s           = (w_sB - w_sA) (1/2 (r_sA + r_sB) - 1/2 (R_A + R_B))

    and the two columns add up to R_B - R_A exactly. A segment only in B takes
    r_sA := r_sB, so all of its effect is mix (tag "new"); one only in A is mirrored
    ("gone"). A sum or count is bridged through its per-row rate, which also gives the
    split of the total: change = volume + mix + like-for-like, each in the total's units.
    ``per_a`` / ``per_b`` divide the totals when the two sides differ in length.
    """
    family = "sum" if any(s.is_sum for s in itertools.chain(a.values(), b.values())) else "rate"
    pa, pb = _per(per_a), _per(per_b)
    keys = list(a) + [key for key in b if key not in a]
    empty = Sums.of(0)
    rows = []
    for key in keys:
        x, y = a.get(key, empty).per_row(), b.get(key, empty).per_row()
        if not x.ok or not y.ok:
            continue
        rows.append((key, x.sa, x.weight, y.sa, y.weight))
    top_a, base_a = math.fsum(r[1] for r in rows), math.fsum(r[2] for r in rows)
    top_b, base_b = math.fsum(r[3] for r in rows), math.fsum(r[4] for r in rows)
    scaled = tuple(_fin(x) or 0.0 for x in (top_a / pa, top_b / pb, base_a / pa, base_b / pb))
    blank = Bridge(
        False,
        family,
        _div(top_a, base_a),
        _div(top_b, base_b),
        None,
        0.0,
        0.0,
        scaled[0],
        scaled[1],
        _fin(scaled[1] - scaled[0]) or 0.0,
        scaled[2],
        scaled[3],
        None,
        None,
        None,
        (),
    )
    if base_a == 0 or base_b == 0:
        return blank
    try:
        result = _bridge_parts(family, rows, top_a, base_a, top_b, base_b, pa, pb, scaled)
    except (ValueError, OverflowError, ZeroDivisionError):
        return blank
    numbers = [result.a_value, result.b_value, result.delta, result.like_for_like, result.mix]
    numbers += [result.top_delta, result.volume, result.top_mix, result.top_like_for_like]
    for part in result.segments:
        numbers += [part.a_value, part.b_value, part.a_share, part.b_share, part.like_for_like, part.mix]
        numbers += [part.contribution, part.top_a, part.top_b, part.top_delta, part.delta]
    if any(x is not None and not math.isfinite(x) for x in numbers):
        return blank  # numbers too extreme to carry through: blank, not NaN
    return result


def _bridge_parts(
    family: str,
    rows: list[tuple[Any, ...]],
    top_a: float,
    base_a: float,
    top_b: float,
    base_b: float,
    pa: float,
    pb: float,
    scaled: tuple[float, ...],
) -> Bridge:
    value_a, value_b = top_a / base_a, top_b / base_b
    middle = 0.5 * (value_a + value_b)
    segments = []
    for key, na, da, nb, db in rows:
        if na == 0 and da == 0 and nb == 0 and db == 0:
            continue
        wa, wb = da / base_a, db / base_b
        ra = na / da if da else None
        rb = nb / db if db else None
        tag = None
        if ra is None and rb is None:
            left = right = middle  # nothing underneath on either side: only strays below
        elif ra is None:
            left = right = rb
            tag = "new"
        elif rb is None:
            left = right = ra
            tag = "gone"
        else:
            left, right = ra, rb
        like = 0.5 * (wa + wb) * (right - left)
        mix = (wb - wa) * (0.5 * (left + right) - middle)
        # a top part with nothing underneath (a without b) still moves the overall value
        if da == 0 and na:
            mix -= na / base_a
        if db == 0 and nb:
            mix += nb / base_b
        segments.append(
            BridgeSegment(
                key,
                ra,
                rb,
                wa,
                wb,
                None if tag or ra is None or rb is None else rb - ra,
                like,
                mix,
                like + mix,
                na / pa,
                nb / pb,
                nb / pb - na / pa,
                tag,
            )
        )
    like_total = math.fsum(s.like_for_like for s in segments)
    mix_total = math.fsum(s.mix for s in segments)
    mid_base = 0.5 * (scaled[2] + scaled[3])
    return Bridge(
        True,
        family,
        value_a,
        value_b,
        value_b - value_a,
        like_total,
        mix_total,
        scaled[0],
        scaled[1],
        scaled[1] - scaled[0],
        scaled[2],
        scaled[3],
        middle * (scaled[3] - scaled[2]),
        mid_base * mix_total,
        mid_base * like_total,
        tuple(segments),
    )


def _digits(digits: Any) -> int:
    """Decimals to round to, kept within what a float can carry."""
    value = _f(digits)
    return 0 if value is None else max(-100, min(15, int(value)))


def _half_up(x: float) -> int:
    """Round to the nearest whole number, halves away from zero."""
    return int(math.floor(x + 0.5)) if x >= 0 else -int(math.floor(-x + 0.5))


def round_to_total(values: Iterable[Any], digits: int = 0, total: float | None = None) -> list[float]:
    """Round each value to ``digits`` decimals so that the rounded values add up to the
    rounded total (largest remainder). ``total`` defaults to the sum of the values; pass
    the figure shown on screen when the bars must add up to it. No value moves by a full
    step unless the total itself disagrees with the parts."""
    digits = _digits(digits)
    step = 10.0 ** (-digits)
    scaled = []
    for value in values:
        x = (_f(value) or 0.0) / step
        nearest = round(x)
        scaled.append(float(nearest) if abs(x - nearest) <= 1e-9 * max(1.0, abs(x)) else x)
    if not scaled:
        return []
    goal = _f(total)
    target = _half_up(math.fsum(scaled) if goal is None else goal / step)
    floors = [math.floor(x) for x in scaled]
    spare = target - sum(floors)
    each, extra = divmod(spare, len(scaled))
    order = sorted(range(len(scaled)), key=lambda i: (floors[i] - scaled[i], i))  # largest remainder first
    units = [f + each for f in floors]
    for i in order[:extra]:
        units[i] += 1
    if digits > 0:
        return [round(u * step, digits) + 0.0 for u in units]
    return [float(u * 10 ** (-digits)) for u in units]


def round_bridge(start: float, steps: Iterable[Any], end: float, digits: int = 0) -> tuple[float, list[float], float]:
    """A waterfall's numbers rounded so the picture adds up: rounded start + rounded steps
    = rounded end, exactly. Returns (start, steps, end)."""
    digits = _digits(digits)
    step = 10.0 ** (-digits)

    def near(x: Any) -> float:
        units = _half_up((_f(x) or 0.0) / step)
        return round(units * step, digits) + 0.0 if digits > 0 else float(units * 10 ** (-digits))

    first, last = near(start), near(end)
    return first, round_to_total(steps, digits, total=last - first), last


# --------------------------------------------------------------------------------------
# 5. Like-for-like guard (design 2.6)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Guard:
    """Does a gap survive comparing like with like over one other dimension?"""

    label: str  # "holds" | "partly" | "mostly_mix" | "reverses" | "cannot"
    gap: float | None  # g: the raw gap (segment - rest, or B - A)
    like_for_like: float | None  # L: the gap on the cells both sides have
    mix: float | None  # g - L: the part that is where the volume sits
    ratio: float | None  # L / g
    comparable: float | None  # share of volume that can be compared: sum of min(share, share)
    se: float | None  # SE of the raw gap
    like_se: float | None  # SE of L itself (cells weighted as in the bridge)
    cells: int  # cells present on both sides
    cells_same: int  # ... where the gap points the same way as the raw gap
    cells_opposite: int  # ... where it points the other way
    hidden_offset: bool  # raw gap within noise, but L and mix both clear and opposite
    bridge: Bridge | None

    @property
    def name(self) -> str:
        return GUARD_NAMES[self.label]


def comparable_share(a: Mapping[Key, Sums], b: Mapping[Key, Sums]) -> float | None:
    """Sum over cells of min(share in A, share in B): how much of the two sides' volume
    sits in the same places. Under 30% they cannot be compared like-for-like."""
    base_a = math.fsum(s.per_row().weight for s in a.values() if s.ok)
    base_b = math.fsum(s.per_row().weight for s in b.values() if s.ok)
    if base_a <= 0 or base_b <= 0:
        return None
    acc = 0.0
    for key, x in a.items():
        y = b.get(key)
        if y is None or not x.ok or not y.ok:
            continue
        acc += max(0.0, min(x.per_row().weight / base_a, y.per_row().weight / base_b))
    return min(1.0, acc)


def hidden_offset(
    delta: float | None, like_for_like: float | None, mix: float | None, se: float | None, caution: float = CAUTION
) -> bool:
    """A vs B "hidden offset": the total change is within noise, but the like-for-like
    part and the mix part are each at least 2 SE and pull in opposite directions."""
    d, like, shift, noise = _f(delta), _f(like_for_like), _f(mix), _f(se)
    if d is None or like is None or shift is None or noise is None or noise <= 0:
        return False
    bar = caution * noise
    return abs(d) < bar and abs(like) >= bar and abs(shift) >= bar and like * shift < 0


def like_for_like_guard(
    rest: Mapping[Key, Sums],
    seg: Mapping[Key, Sums],
    *,
    se: float | None = None,
    min_comparable: float = GUARD_MIN_COMPARABLE,
    holds: float = GUARD_HOLDS,
    partly: float = GUARD_PARTLY,
    caution: float = CAUTION,
) -> Guard:
    """The like-for-like guard of a gap over one other dimension (design 2.6).

    ``rest`` and ``seg`` map the other dimension's values (cells) to the Sums of everything
    else and of the segment in that cell: the bridge is run with A = rest, B = segment.
    For A vs B pass A as ``rest`` and B as ``seg``. g = raw gap, L = the gap on the same
    cells, mix = g - L.

    L is the bridge's sum of like-for-like parts, 1/2 (w_A + w_B) (r_B - r_A) over the cells
    both sides have, divided by the weight of those cells, sum of 1/2 (w_A + w_B). When
    every cell is on both sides that weight is 1 and L is exactly the design's sum. When
    one side has cells the other lacks, the plain sum would shrink with the volume that
    cannot be compared (a gap of 10 points on every shared lane would read 6.5 when the
    rest has 30% of its volume there); re-based, L stays what the sentences call it: the
    gap "on the same" cells.

    Holds L/g >= 0.8; Partly mix 0.5 to 0.8; Mostly mix 0 to 0.5; Reverses L/g < 0 and
    |L| >= 2 SE (an L of the other sign that is not clear of noise is Mostly mix: the gap
    just vanishes). Comparable share under 30%: cannot compare. ``se`` is the raw gap's SE,
    worked out from the cells' totals when not given; Reverses also asks |L| >= 2 x the SE
    of L itself, which is wider when the two sides sit in different places. The hidden
    offset is judged on the exact bridge (``Guard.bridge``), the one the waterfall shows.
    """
    result = bridge(rest, seg)
    share = comparable_share(rest, seg)
    whole_a = Sums.total(s for s in rest.values()).per_row()
    whole_b = Sums.total(s for s in seg.values()).per_row()
    if se is None:
        v_a, v_b = whole_a.variance(), whole_b.variance()
        se = None if v_a is None or v_b is None else _sqrt(_fin(v_a + v_b))
    else:
        se = _f(se)
    if not result.ok or result.delta is None:
        return Guard(CANNOT, result.delta, None, None, None, share, se, None, 0, 0, 0, False, result)

    gap = result.delta
    side = _sign(gap)
    cells = same = opposite = 0
    one_sided = False
    shared = 0.0  # the weight of the cells both sides have
    spread: float | None = 0.0
    scale_a = None if whole_a.variance() is None else whole_a.variance() * whole_a.weight
    scale_b = None if whole_b.variance() is None else whole_b.variance() * whole_b.weight
    for part in result.segments:
        if part.tag or part.delta is None:
            one_sided = True
            continue
        cells += 1
        shared += 0.5 * (part.a_share + part.b_share)
        way = _sign(part.delta)
        same += way != 0 and way == side
        opposite += way != 0 and way == -side
        x, y = rest[part.key].per_row(), seg[part.key].per_row()
        v_x, v_y = x.variance(), y.variance()
        # a cell too thin for its own uncertainty borrows the side's row-level spread
        if v_x is None:
            v_x = _div(scale_a, x.weight)
        if v_y is None:
            v_y = _div(scale_b, y.weight)
        if v_x is None or v_y is None or spread is None:
            spread = None
            continue
        weight = 0.5 * (part.a_share + part.b_share)
        spread += weight * weight * (v_x + v_y)
    like_se = _sqrt(_fin(spread)) if cells else None
    like: float | None = result.like_for_like
    if one_sided:  # re-base on the cells both sides have
        like = _div(result.like_for_like, shared) if shared > 0 else None
        like_se = _div(like_se, shared) if shared > 0 else None
    shift = None if like is None else _fin(gap - like)
    if not one_sided:
        shift = result.mix

    ratio = _div(like, gap)
    if share is None or share < min_comparable or like is None:
        label = CANNOT
    elif ratio is None:
        label = HOLDS if like == 0 else MOSTLY_MIX
    elif ratio >= holds:
        label = HOLDS
    elif ratio >= partly:
        label = PARTLY
    elif ratio >= 0:
        label = MOSTLY_MIX
    else:
        bar = None if se is None else caution * max(se, like_se or 0.0)
        label = REVERSES if bar is not None and abs(like) >= bar else MOSTLY_MIX
    return Guard(
        label,
        gap,
        like,
        shift,
        ratio,
        share,
        se,
        like_se,
        cells,
        same,
        opposite,
        hidden_offset(gap, result.like_for_like, result.mix, se, caution),
        result,
    )


@dataclass(frozen=True, slots=True)
class GuardSummary:
    """The guards of one gap over several other dimensions, boiled down to one label."""

    label: str  # the worst label found (dimensions that cannot be compared are set aside)
    dim: Key | None  # the dimension that gives that label
    guard: Guard | None  # ... and its guard
    like_for_like: float | None  # the L to quote: the smallest one when the gap holds
    held: tuple[Key, ...]  # dimensions on which the gap holds
    checked: tuple[Key, ...]  # dimensions that could be compared
    hidden_offset: bool


_GUARD_RANK = {REVERSES: 4, MOSTLY_MIX: 3, PARTLY: 2, HOLDS: 1}


def combine_guards(guards: Mapping[Key, Guard]) -> GuardSummary:
    """One verdict from the guards over the top other dimensions (design 2.6 checks up to
    5): the worst label wins - Reverses, then Mostly mix, Partly mix, Holds. Dimensions
    that cannot be compared are left out; if none can, the answer is "cannot"."""
    usable = [(dim, g) for dim, g in guards.items() if g.label != CANNOT]
    if not usable:
        first = next(iter(guards.items()), (None, None))
        return GuardSummary(CANNOT, first[0], first[1], None, (), (), False)

    def badness(item: tuple[Key, Guard]) -> tuple[int, float]:
        return (-_GUARD_RANK[item[1].label], item[1].ratio if item[1].ratio is not None else 0.0)

    dim, worst = min(usable, key=badness)
    held = tuple(d for d, g in usable if g.label == HOLDS)
    like = worst.like_for_like
    if worst.label == HOLDS:
        sizes = [g.like_for_like for _, g in usable if g.like_for_like is not None]
        like = min(sizes, key=abs) if sizes else like
    return GuardSummary(
        worst.label, dim, worst, like, held, tuple(d for d, _ in usable), any(g.hidden_offset for _, g in usable)
    )


# --------------------------------------------------------------------------------------
# 6. Time verdict (design 2.7)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Trend:
    """Steady rise or fall (Mann-Kendall with the median pairwise slope)."""

    points: int  # T
    s: int  # sum of sign(y_j - y_i) over i < j
    z: float
    chance: float
    slope: float  # median of all pairwise slopes, per period
    intercept: float
    total: float  # slope x (last period - first period)
    higher: int  # pairings where the later period is higher
    lower: int
    pairs: int  # T (T - 1) / 2
    miss: float  # total distance of the points from the straight line
    label: str | None  # "solid" | "likely" when it fires


@dataclass(frozen=True, slots=True)
class Jump:
    """A step between two levels (Pettitt).

    The check itself (``u``, ``chance``, ``label``) is run at the split with the largest
    |U_k| and at least 4 points each side, ``tested_k``. The step is then *placed* where
    two flat levels fit the series best (``k``, at least 3 points each side); every other
    field describes that placing. ``placed`` is True when the check did not fire and the
    label comes from the placing instead: no overlap there and a gap of at least the wider
    side's whole range (a step with 3 periods on one side).
    """

    points: int  # T
    k: int  # points before the step
    at: int  # position in the series given of the first period at the new level
    tested_k: int  # points before the split the check was run at
    u: int  # U at the tested split: sum of sign(y_j - y_i) over i before, j after
    chance: float
    direction: int  # +1 up, -1 down
    before: float  # typical (median) level before
    after: float
    higher: int  # pairings where the period after is higher than the one before
    lower: int
    pairs: int  # k (T - k)
    no_overlap: bool  # every period after is beyond every period before
    gap: float  # distance between the two sides when they do not overlap, else 0
    clear_gap: bool  # that gap is at least half the wider side's range
    miss: float  # total distance of the points from their side's level
    tested_miss: float  # the same at the tested split (what the tie-break with a rise uses)
    label: str | None  # "solid" | "likely" when it fires
    placed: bool = False  # the label comes from the placed split (then the tie-break uses ``miss``)


@dataclass(frozen=True, slots=True)
class OneOff:
    """One period far from its neighbours."""

    at: int  # position in the series given
    value: float
    usual: float  # median of its (up to 4) neighbours
    wiggles: float  # distance from usual, in usual wiggles
    back_to_normal: bool  # a later period exists and is not itself flagged


@dataclass(frozen=True, slots=True)
class TimeVerdict:
    """What a trend line does: "jump", "rise", "fall", "one_off" or "none"."""

    kind: str
    label: str  # noise label of the verdict: "solid" | "likely" | "noise" | "few"
    at: int | None  # jump: first period of the new level; one-off: that period (position in the input)
    direction: int  # +1 up / higher, -1 down / lower, 0 none
    before: float | None  # jump: typical level before
    after: float | None  # jump: typical level since
    value: float | None  # one-off: the period's value
    usual: float | None  # one-off: the usual level around it
    slope: float | None  # rise / fall: change per period
    total: float | None  # rise / fall: slope x the periods spanned
    higher: int | None  # pairings pointing the verdict's way (rise/fall: later vs earlier; jump: after vs before)
    pairs: int | None
    points: int  # complete periods judged
    used: tuple[int, ...]  # their positions in the input
    before_at: tuple[int, ...]  # jump: positions before the step
    after_at: tuple[int, ...]  # jump: positions since
    trend: Trend | None
    jump: Jump | None
    one_off: OneOff | None
    one_offs: tuple[OneOff, ...]

    def noise(self, grain: str = "week") -> Noise:
        """The verdict's noise label with its plain sentence."""
        g, gs = grain, _plural(grain)
        evidence: dict[str, Any] = {"kind": self.kind, "periods": self.points}
        name = LABEL_NAMES.get(self.label, "Could be noise")
        if self.kind in ("rise", "fall") and self.trend is not None:
            word = "higher" if self.kind == "rise" else "lower"
            evidence.update(pairings_won=self.higher, pairings=self.pairs, chance=self.trend.chance, z=self.trend.z)
            text = f"{name}: later {gs} were {word} in {self.higher:,} of {self.pairs:,} pairings."
        elif self.kind == "jump" and self.jump is not None:
            word = "above" if self.direction > 0 else "below"
            evidence.update(
                pairings_won=self.higher,
                pairings=self.pairs,
                chance=self.jump.chance,
                no_overlap=self.jump.no_overlap,
                clear_gap=self.jump.clear_gap,
            )
            if self.jump.no_overlap:
                text = f"{name}: every {g} since is {word} every {g} before"
                if self.jump.clear_gap:
                    text += ", with a clear gap between the two levels."
                elif self.label == SOLID:
                    text += "."
                else:
                    text += ", but the two levels sit close together."
            else:
                way = "higher" if self.direction > 0 else "lower"
                text = f"{name}: {gs} since were {way} than {gs} before in {self.higher:,} of {self.pairs:,} pairings."
        elif self.kind == "one_off" and self.one_off is not None:
            evidence.update(wiggles=self.one_off.wiggles)
            text = f"{name}: about {_times(self.one_off.wiggles)} times the usual {g}-to-{g} change, in one {g} only."
        elif self.label == FEW:
            text = f"Too few {gs} to say: {self.points:,} complete; a pattern needs at least {TREND_MIN_POINTS}."
        else:
            text = f"Could be noise: no steady rise or fall, lasting step or one-off stands out over {self.points:,} {gs}."
        return Noise(self.label, text, evidence)

    def as_dict(self) -> dict[str, Any]:
        """The number fields of the trend verdict (dates and sentences are the caller's)."""
        return {
            "kind": self.kind,
            "label": self.label,
            "at": self.at,
            "before": self.before,
            "after": self.after,
            "value": self.value,
            "usual": self.usual,
            "slope": self.slope,
            "total": self.total,
            "higher": self.higher,
            "pairs": self.pairs,
            "periods": self.points,
        }


def _time_label(chance: float, solid: float, likely: float) -> str | None:
    return SOLID if chance <= solid else LIKELY if chance <= likely else None


def _sign_table(ys: Sequence[float]) -> list[list[int]]:
    """One table of pair comparisons: row i holds sign(y_j - y_i) for j = i+1 .. T-1."""
    return [[(later > y) - (later < y) for later in ys[i + 1 :]] for i, y in enumerate(ys)]


def _trend(xs: Sequence[float], ys: Sequence[float], table: list[list[int]], solid: float, likely: float) -> Trend:
    points = len(ys)
    s = higher = lower = 0
    for row in table:
        for sign in row:
            s += sign
            higher += sign > 0
            lower += sign < 0
    pairs = points * (points - 1) // 2
    ties = sum(c * (c - 1) * (2 * c + 5) for c in (len(list(run)) for _, run in itertools.groupby(sorted(ys))))
    variance = (points * (points - 1) * (2 * points + 5) - ties) / 18.0
    z = 0.0 if s == 0 or variance <= 0 else (s - _sign(s)) / math.sqrt(variance)
    chance = math.erfc(abs(z) / _SQRT2)
    slopes = [
        (ys[j] - ys[i]) / (xs[j] - xs[i]) for i in range(points) for j in range(i + 1, points) if xs[j] != xs[i]
    ]
    slope = _fin(statistics.median(slopes)) if slopes else 0.0
    slope = slope or 0.0
    intercept = statistics.median(y - slope * x for x, y in zip(xs, ys))
    miss = math.fsum(abs(y - intercept - slope * x) for x, y in zip(xs, ys))
    return Trend(
        points,
        s,
        z,
        chance,
        slope,
        intercept,
        slope * (xs[-1] - xs[0]),
        higher,
        lower,
        pairs,
        miss,
        _time_label(chance, solid, likely),
    )


def _two_levels(ys: Sequence[float], k: int) -> tuple[float, float, float]:
    """(level before, level after, total miss) for a step after the first k points."""
    before, after = ys[:k], ys[k:]
    level_b, level_a = statistics.median(before), statistics.median(after)
    miss = math.fsum(abs(y - level_b) for y in before) + math.fsum(abs(y - level_a) for y in after)
    return level_b, level_a, miss


def _separation(before: Sequence[float], after: Sequence[float], direction: int) -> tuple[bool, float, bool]:
    """(no overlap, gap between the sides, gap >= half the wider side's range)."""
    gap = min(after) - max(before) if direction >= 0 else min(before) - max(after)
    wider = max(max(before) - min(before), max(after) - min(after))
    return gap > 0, max(gap, 0.0), gap > 0 and gap >= 0.5 * wider


def _jump(
    index: Sequence[int],
    ys: Sequence[float],
    table: list[list[int]],
    min_side: int,
    locate_side: int,
    solid: float,
    likely: float,
) -> Jump | None:
    points = len(ys)
    if points < 2 * min_side:
        return None
    # moving point t from "after" to "before" adds sign(y_j - y_t) over every other j
    below = [0] * points
    for i, row in enumerate(table):
        for offset, sign in enumerate(row):
            below[i + 1 + offset] += sign
    u, running = [], 0
    for t in range(points - 1):
        running += sum(table[t]) - below[t]
        u.append(running)  # u[t] = U_k for k = t + 1 points before

    # the check: largest |U_k| with min_side points each side (equal ones: the better fit)
    tested, size, fit = None, -1, math.inf
    for k in range(min_side, points - min_side + 1):
        here = abs(u[k - 1])
        if here < size:
            continue
        miss = _two_levels(ys, k)[2]
        if here > size or miss < fit:
            tested, size, fit = k, here, miss
    if tested is None:
        return None
    stat = u[tested - 1]
    level_b, level_a, tested_miss = _two_levels(ys, tested)
    direction = _sign(stat) or _sign(level_a - level_b)
    chance = min(1.0, 2.0 * math.exp(-6.0 * size * size / (points**3 + points**2)))
    no_overlap, _, clear = _separation(ys[:tested], ys[tested:], direction)
    label = _time_label(chance, solid, likely)
    if no_overlap and clear:
        label = SOLID
    elif no_overlap and label is None:
        label = LIKELY

    # the placing: where two flat levels fit best, same direction, nearest the tested split
    k, miss = tested, tested_miss
    side = max(2, min(locate_side, min_side))
    for other in range(side, points - side + 1):
        b, a, m = _two_levels(ys, other)
        if direction and _sign(a - b) != direction:
            continue
        if m < miss or (m == miss and abs(other - tested) < abs(k - tested)):
            k, level_b, level_a, miss = other, b, a, m
    before, after = ys[:k], ys[k:]
    higher = lower = 0
    for i in range(k):
        across = table[i][k - i - 1 :]
        higher += across.count(1)
        lower += across.count(-1)
    no_overlap, gap, clear = _separation(before, after, direction)
    # a step the tested split cannot see (3 points on one side): two levels far apart at the placing
    wider = max(max(before) - min(before), max(after) - min(after))
    placed = label is None and no_overlap and gap >= JUMP_PLACED_GAP * wider
    if placed:
        label = LIKELY
    return Jump(
        points, k, index[k], tested, stat, chance, direction, level_b, level_a, higher, lower, k * (points - k),
        no_overlap, gap, clear, miss, tested_miss, label, placed,
    )  # fmt: skip


def _one_offs(
    index: Sequence[int],
    ys: Sequence[float],
    split: int | None,
    slope: float,
    wiggles: float,
) -> list[OneOff]:
    points = len(ys)
    changes = [b - a for a, b in itertools.pairwise(ys)]
    if not changes:
        return []
    centre = statistics.median(changes)
    wiggle = 1.4826 * statistics.median(abs(d - centre) for d in changes) / _SQRT2
    if wiggle <= 0:  # more than half the changes are identical: fall back on the mean size
        wiggle = 1.2533 * statistics.fmean(abs(d - centre) for d in changes) / _SQRT2
    if not wiggle > 0:
        return []
    sides = [(0, points)] if not split else [(0, split), (split, points)]
    flagged = []
    for start, stop in sides:
        for t in range(start, stop):
            close = range(max(start, t - 4), min(stop, t + 5))  # the 4 nearest are never further than 4 away
            near = sorted((s for s in close if s != t), key=lambda s: (abs(s - t), s))[:4]
            if len(near) < 3:
                continue
            usual = statistics.median(ys[s] + slope * (index[t] - index[s]) for s in near)
            size = abs(ys[t] - usual) / wiggle
            if size >= wiggles:
                flagged.append((t, usual, min(size, BIG)))
    # the median measures the wiggle loosely over a dozen periods, and coarsely when the values come
    # in whole steps: a flagged period must also clear the average change of the periods around it
    hit = {t for t, _, _ in flagged}
    calm = [abs(d - centre) for t, d in enumerate(changes) if t not in hit and t + 1 not in hit and t + 1 != split]
    if hit and len(calm) >= ONE_OFF_MIN_CALM:
        steady = max(wiggle, 1.2533 * statistics.fmean(calm) / _SQRT2 * (1.0 + ONE_OFF_SHORT / len(calm)))
        flagged = [(t, usual, size * wiggle / steady) for t, usual, size in flagged if size * wiggle >= wiggles * steady]
        hit = {t for t, _, _ in flagged}
    return [
        OneOff(index[t], ys[t], usual, size, t + 1 < points and (t + 1) not in hit) for t, usual, size in flagged
    ]


def mann_kendall(
    values: Iterable[Any], *, min_points: int = TREND_MIN_POINTS, solid: float = TIME_SOLID, likely: float = TIME_LIKELY
) -> Trend | None:
    """Steady rise or fall over a series of period values (design 2.7): S = sum of
    sign(y_j - y_i), z = (S -/+ 1) / sqrt(T (T-1) (2T+5) / 18) with the usual correction
    for ties, slope = median of all pairwise slopes. None under 6 usable points.
    Blanks are skipped; positions keep their place, so a gap in the series is respected."""
    pairs = [(i, v) for i, v in enumerate(map(_f, values)) if v is not None][-TIME_MAX_POINTS:]
    if len(pairs) < max(2, min_points):
        return None
    xs, ys = [float(i) for i, _ in pairs], [float(v) for _, v in pairs]
    return _trend(xs, ys, _sign_table(ys), solid, likely)


def pettitt(
    values: Iterable[Any],
    *,
    min_points: int = JUMP_MIN_POINTS,
    min_side: int = JUMP_MIN_SIDE,
    locate_side: int = JUMP_LOCATE_SIDE,
    solid: float = TIME_SOLID,
    likely: float = TIME_LIKELY,
) -> Jump | None:
    """The most likely step in a series (design 2.7): U_k = sum of sign(y_j - y_i) for i
    among the first k points and j after; the split is at the largest |U_k| with at least 4
    points each side; chance ~ 2 exp(-6 K^2 / (T^3 + T^2)). Short series cannot reach the
    thresholds that way, so: no overlap between before and after is Likely, and with a gap
    of at least half the wider side's range Solid. A step with 3 points on one side, which
    that split cannot see, is Likely when the placed split (3+ a side) has no overlap and a
    gap of at least the wider side's whole range. None under 8 usable points.
    ``label`` is None when the step does not fire."""
    pairs = [(i, v) for i, v in enumerate(map(_f, values)) if v is not None][-TIME_MAX_POINTS:]
    if len(pairs) < max(min_points, 2 * min_side, 2):
        return None
    ys = [float(v) for _, v in pairs]
    return _jump([i for i, _ in pairs], ys, _sign_table(ys), max(1, min_side), locate_side, solid, likely)


def one_offs(
    values: Iterable[Any],
    *,
    split: int | None = None,
    slope: float = 0.0,
    min_points: int = ONE_OFF_MIN_POINTS,
    wiggles: float = ONE_OFF_WIGGLES,
) -> list[OneOff]:
    """Periods far from their neighbours (design 2.7): |y_t - median of its 4 neighbours|
    >= 5 x usual wiggle, wiggle = 1.4826 x median|d - median(d)| / sqrt 2 over the
    period-to-period changes d - and, because that median measures the wiggle loosely over a
    dozen periods and coarsely over whole numbers, also >= 5 x a second wiggle: 1.2533 x the
    average |d - median(d)| / sqrt 2 over the n changes that touch no flagged period and do not
    cross the step, raised by 1.5 / n (skipped under 4 such changes). ``wiggles`` of a OneOff is
    counted in the larger of the two. Needs 12 usable points. ``split`` (a position in the
    series given) keeps neighbours on the same side of a step; ``slope`` lines neighbours
    up along a steady rise so the ends of a climbing series are not flagged."""
    pairs = [(i, v) for i, v in enumerate(map(_f, values)) if v is not None][-TIME_MAX_POINTS:]
    if len(pairs) < max(min_points, 4):
        return []
    index = [i for i, _ in pairs]
    cut = None
    if split is not None:
        cut = sum(1 for i in index if i < split)
        if cut < 1 or cut >= len(index):
            cut = None
    return _one_offs(index, [float(v) for _, v in pairs], cut, _f(slope) or 0.0, wiggles)


def hollow_periods(
    left_out: Sequence[Any], kept: Sequence[Any], *, share: float = 0.10, times: float = 2.0
) -> list[bool]:
    """Which periods are unfinished (design pitfall 2): the share of rows left out of the
    measure is over 10% and over twice the usual share. Such periods are drawn hollow and
    kept out of verdicts and out of B."""
    shares = []
    for out, rows in zip(left_out, kept):
        out, rows = max(0.0, _f(out) or 0.0), max(0.0, _f(rows) or 0.0)
        shares.append(out / (out + rows) if out + rows > 0 else 0.0)
    if not shares:
        return []
    usual = statistics.median(shares)
    return [s > share and s > times * usual for s in shares]


def time_verdict(
    values: Sequence[Any],
    *,
    partial: Sequence[Any] | None = None,
    rows: Sequence[Any] | None = None,
    min_rows: float | None = None,
    min_side: int = JUMP_MIN_SIDE,
    locate_side: int = JUMP_LOCATE_SIDE,
    wiggles: float = ONE_OFF_WIGGLES,
    solid: float = TIME_SOLID,
    likely: float = TIME_LIKELY,
) -> TimeVerdict:
    """The time verdict of a trend (design 2.7): Jump, Steady rise / fall, One-off, or no
    clear pattern.

    ``values`` are the period values in time order (blank = no value). ``partial`` marks
    unfinished periods; with ``rows`` and ``min_rows``, periods with fewer rows are left
    out too (use it for rates on thin periods, not for sums). Only complete periods are
    judged; positions in the result refer to ``values``.

    A rise / fall needs 6 points, a jump 8 (4 each side), a one-off 12. When both a jump
    and a rise fire, the one with the smaller total miss is kept (two flat levels against a
    straight line). A one-off is the verdict only when neither fires; its neighbours come
    from the same side of a jump.
    """
    series = [_f(v) for v in values]
    used = []
    for i, value in enumerate(series):
        if value is None:
            continue
        if partial is not None and i < len(partial) and partial[i]:
            continue
        if rows is not None and min_rows is not None and i < len(rows) and (_f(rows[i]) or 0.0) < min_rows:
            continue
        used.append(i)
    used = used[-TIME_MAX_POINTS:]
    ys = [float(series[i]) for i in used]
    points = len(ys)

    def verdict(kind: str, label: str, **fields: Any) -> TimeVerdict:
        base: dict[str, Any] = dict(
            at=None,
            direction=0,
            before=None,
            after=None,
            value=None,
            usual=None,
            slope=None,
            total=None,
            higher=None,
            pairs=None,
            before_at=(),
            after_at=(),
            trend=None,
            jump=None,
            one_off=None,
            one_offs=(),
        )
        base.update(fields)
        return TimeVerdict(kind=kind, label=label, points=points, used=tuple(used), **base)

    if points < TREND_MIN_POINTS:
        return verdict("none", FEW)
    table = _sign_table(ys)
    trend = _trend([float(i) for i in used], ys, table, solid, likely)
    jump = None
    if points >= JUMP_MIN_POINTS:
        jump = _jump(used, ys, table, max(1, min_side), locate_side, solid, likely)
    trend_fires = trend.label is not None and trend.s != 0
    jump_fires = jump is not None and jump.label is not None
    if trend_fires and jump_fires:
        if (jump.miss if jump.placed else jump.tested_miss) <= trend.miss:
            trend_fires = False
        else:
            jump_fires = False

    spikes: list[OneOff] = []
    if points >= ONE_OFF_MIN_POINTS:
        spikes = _one_offs(used, ys, jump.k if jump_fires else None, trend.slope if trend_fires else 0.0, wiggles)
    spikes.sort(key=lambda spike: -spike.wiggles)
    common = dict(trend=trend, jump=jump, one_offs=tuple(spikes), one_off=spikes[0] if spikes else None)

    if jump_fires:
        won = jump.higher if jump.direction >= 0 else jump.lower
        return verdict(
            "jump",
            jump.label,
            at=jump.at,
            direction=jump.direction,
            before=jump.before,
            after=jump.after,
            higher=won,
            pairs=jump.pairs,
            before_at=tuple(used[: jump.k]),
            after_at=tuple(used[jump.k :]),
            **common,
        )
    if trend_fires:
        rising = trend.s > 0
        return verdict(
            "rise" if rising else "fall",
            trend.label,
            direction=1 if rising else -1,
            slope=trend.slope,
            total=trend.total,
            higher=trend.higher if rising else trend.lower,
            pairs=trend.pairs,
            **common,
        )
    if 1 <= len(spikes) <= ONE_OFF_MAX:
        spike = spikes[0]
        return verdict(
            "one_off",
            LIKELY,
            at=spike.at,
            direction=_sign(spike.value - spike.usual),
            value=spike.value,
            usual=spike.usual,
            **common,
        )
    return verdict("none", NOISE, **common)


# --------------------------------------------------------------------------------------
# 7. Size it (design 2.9)
# --------------------------------------------------------------------------------------


def best_quarter_level(
    peers: Iterable[Sums],
    *,
    better: str = "lower",
    min_rows: int = PEER_MIN_ROWS,
    min_share: float = PEER_MIN_SHARE,
    quarter: float = BEST_QUARTER,
) -> float | None:
    """The level the best quarter of peer volume already achieves: peers (the other
    segments of the dimension, the sized one left out) with at least 30 rows and 1% of
    peer volume are lined up best first, and the level is the value reached once a quarter
    of their volume is counted. ``better`` is "lower" or "higher". None without peers."""
    groups = [p.per_row() for p in peers]
    volume = math.fsum(g.weight for g in groups if g.ok)
    if volume <= 0:
        return None
    usable = []
    for g in groups:
        value = g.value()
        if value is None or g.n < min_rows or g.weight <= 0 or g.weight / volume < min_share:
            continue
        usable.append((value, g.weight))
    if not usable:
        return None
    usable.sort(key=lambda item: item[0], reverse=better == "higher")
    goal = quarter * math.fsum(w for _, w in usable)
    running = 0.0
    for value, weight in usable:
        running += weight
        if running >= goal * (1 - 1e-12):
            return value
    return usable[-1][0]


@dataclass(frozen=True, slots=True)
class Sizing:
    """What matching a benchmark would be worth."""

    ok: bool  # False when the level or the benchmark is unknown
    level: float | None  # r_seg today
    level_used: float | None  # the level sized from: like-for-like when the guard does not hold
    target: float | None  # r*
    base: float  # sum(b) of the segment (rows for a sum)
    gain: float  # all the way, in units of the top part, over the days covered (never negative)
    gain_half: float  # half-way
    raw_gain: float  # from the raw gap, before the like-for-like adjustment
    overstated: bool  # the raw figure overstates it (guard not "holds")
    direction: str  # "fewer" (lower is better) | "more"
    days: float | None
    per_week: float | None
    per_week_half: float | None
    per_year: float | None  # blank under 28 days
    per_year_half: float | None
    unit_cost: float | None
    money: dict[str, float | None] | None  # low / high over the days covered, per week, per year
    codes: tuple[str, ...]  # "short" | "part_year" | "since_jump" | "like_for_like" | "no_gap" | "no_days" | ...
    caveats: tuple[str, ...]  # the same as plain sentences

    def as_dict(self) -> dict[str, Any]:
        """The number fields of the size-it response."""
        return {
            "gain": self.gain,
            "gain_half": self.gain_half,
            "per_week": self.per_week,
            "per_year": self.per_year,
            "money": self.money,
            "days": self.days,
            "caveats": list(self.caveats),
        }


def size_it(
    seg: Sums,
    target: float | None,
    *,
    days: float | None = None,
    better: str = "lower",
    guard: str | None = None,
    like_for_like: float | None = None,
    rest_value: float | None = None,
    unit_cost: float | None = None,
    since_jump: bool = False,
) -> Sizing:
    """Size the prize (design 2.9): gain = (r_seg - r*) x sum(b)_seg, in units of the top
    part; the range runs from half-way to all the way.

    ``target`` is r*: the rest's value, ``best_quarter_level(peers)`` or a typed target.
    ``better`` ("lower" / "higher") says which way is a gain. When the like-for-like
    ``guard`` label is not "holds", pass ``like_for_like`` (L against the rest) and
    ``rest_value``: the size is then taken from rest + L and the raw figure is marked as
    overstated. ``days`` = days covered: yearly = gain x 365 / days, blank under 28 days
    (per week only), with a caveat from 28 to 179. ``since_jump`` marks sums that already
    cover only the run since a step. ``unit_cost`` turns the gain into money.
    """
    s = seg.per_row()
    level, goal = s.value(), _f(target)
    base = s.weight
    span = _f(days)
    if span is not None and span <= 0:
        span = None
    direction = "more" if better == "higher" else "fewer"
    way = -1.0 if better == "higher" else 1.0
    codes: list[str] = []
    caveats: list[str] = []
    if level is None or goal is None:
        return Sizing(
            False, level, None, goal, base, 0.0, 0.0, 0.0, False, direction, span, None, None, None, None, None, None,
            ("no_level",), ("There is nothing to size here yet.",),
        )  # fmt: skip
    raw_gain = max(0.0, _fin(way * (level - goal) * base) or 0.0)
    used = level
    overstated = False
    like, elsewhere = _f(like_for_like), _f(rest_value)
    if guard not in (None, HOLDS, CANNOT) and like is not None and elsewhere is not None:
        used = elsewhere + like
        codes.append("like_for_like")
    elif guard == CANNOT:
        codes.append("not_compared")
        caveats.append("Could not be compared like-for-like, so this is the raw gap.")
    gain = max(0.0, _fin(way * (used - goal) * base) or 0.0)
    if "like_for_like" in codes:
        overstated = gain < raw_gain
        caveats.append(
            "Part of the raw gap is mix, so this is sized like-for-like; the raw figure overstates it."
            if overstated
            else "Sized like-for-like, on the same mix as everything else."
        )
    if gain <= 0:
        codes.append("no_gap")
        caveats.append("Already at or better than the benchmark: nothing to gain here.")
    half = 0.5 * gain

    per_week = per_week_half = per_year = per_year_half = None
    if span is None:
        codes.append("no_days")
        caveats.append("No dates to turn this into a weekly or yearly figure.")
    else:
        per_week, per_week_half = _div(gain * 7.0, span), _div(half * 7.0, span)
        if span < YEAR_MIN_DAYS:
            codes.append("short")
            caveats.append(f"Only {_count(span)} {_noun(span, 'day')} of data: shown per week, not per year.")
        else:
            per_year, per_year_half = _div(gain * 365.0, span), _div(half * 365.0, span)
            if span < YEAR_CAVEAT_DAYS:
                codes.append("part_year")
                caveats.append(f"Assumes the rest of the year looks like these {_count(span)} days.")
    if since_jump:
        codes.append("since_jump")
        caveats.append("Sized on the run-rate since the step, not on the whole period.")

    cost = _f(unit_cost)
    money = None
    if cost is not None:

        def priced(x: float | None) -> float | None:
            return None if x is None else _fin(x * cost)

        money = {
            "low": priced(half),
            "high": priced(gain),
            "per_week": priced(per_week),
            "per_week_low": priced(per_week_half),
            "per_year": priced(per_year),
            "per_year_low": priced(per_year_half),
        }
    return Sizing(
        True,
        level,
        used,
        goal,
        base,
        gain,
        half,
        raw_gain,
        overstated,
        direction,
        span,
        per_week,
        per_week_half,
        per_year,
        per_year_half,
        cost,
        money,
        tuple(codes),
        tuple(caveats),
    )


# --------------------------------------------------------------------------------------
# 8. Two dimensions: hot spots (design 2.10)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HotCell:
    """One cell of two dimensions against "same row elsewhere" and "same column elsewhere"."""

    row: Key
    col: Key
    n: float
    value: float | None  # r_st
    row_elsewhere: float | None  # the row's value on its other columns
    col_elsewhere: float | None  # the column's value on its other rows
    gap_row: float | None  # value - row_elsewhere
    gap_col: float | None  # value - col_elsewhere
    chance_row: float | None  # chance x cells scanned
    chance_col: float | None
    hot: bool  # 30+ rows and Likely-or-better beyond both, on the same side
    direction: int  # +1 higher than both, -1 lower than both, 0 neither


@dataclass(frozen=True, slots=True)
class Combination:
    """Do a few hot cells carry a standout segment's excess?"""

    share: float | None  # share of the segment's excess held by its hot cells (up to 3)
    cells: tuple[HotCell, ...]  # those cells, largest first
    excess: float | None  # the segment's excess: (r_seg - r_rest) x sum(b)_seg
    replaces: bool  # True: the combination sentence replaces the single-cut one


def hot_cells(
    cells: Mapping[tuple[Key, Key], Sums],
    *,
    better: str | None = None,
    m: int | None = None,
    min_rows: int = HOT_MIN_ROWS,
    likely: float = LIKELY_CHANCE,
) -> list[HotCell]:
    """Every cell of a (row, column) table judged as a hot spot (design 2.10).

    A cell is hot with at least 30 rows when it is Likely-or-better worse than both "the
    same row elsewhere" and "the same column elsewhere" (each with 30+ rows): chance x
    ``m`` <= 0.10 on both, ``m`` = cells scanned (default: the cells with 30+ rows).
    ``better`` ("lower" / "higher") says which side is worse; without it a cell beyond
    both on either side counts. Pass every cell of the table, thin ones too, so that
    "elsewhere" is complete. One whole bad row is a stripe, not a hot spot: its cells are
    no worse than the same row elsewhere.
    """
    row_total: dict[Key, Sums] = {}
    col_total: dict[Key, Sums] = {}
    for (row, col), sums in cells.items():
        row_total[row] = sums if row not in row_total else row_total[row] + sums
        col_total[col] = sums if col not in col_total else col_total[col] + sums
    scanned = max(1, int(_f(m) or sum(1 for s in cells.values() if s.n >= min_rows) or 1))
    want = 1 if better == "lower" else -1 if better == "higher" else 0
    out = []
    for (row, col), sums in cells.items():
        cell = sums.per_row()
        along, down = (row_total[row] - sums).per_row(), (col_total[col] - sums).per_row()
        value, row_else, gap_row, _, _, _, _ = _compare(cell, along, CAUTION)
        _, col_else, gap_col, _, _, _, _ = _compare(cell, down, CAUTION)
        p_row, p_col = chance_by_luck(luck_z(cell, along)), chance_by_luck(luck_z(cell, down))
        p_row = None if p_row is None else min(1.0, p_row * scanned)
        p_col = None if p_col is None else min(1.0, p_col * scanned)
        side = _sign(gap_row) if _sign(gap_row) == _sign(gap_col) else 0
        hot = (
            side != 0
            and (want == 0 or side == want)
            and cell.n >= min_rows
            and along.n >= min_rows
            and down.n >= min_rows
            and p_row is not None
            and p_col is not None
            and p_row <= likely
            and p_col <= likely
        )
        out.append(HotCell(row, col, cell.n, value, row_else, col_else, gap_row, gap_col, p_row, p_col, hot, side))
    return out


def combination(
    cells: Mapping[tuple[Key, Key], Sums],
    hot: Iterable[HotCell],
    *,
    row: Key | None = None,
    col: Key | None = None,
    total: Sums | None = None,
    max_cells: int = HOT_MAX_CELLS,
    min_share: float = HOT_MIN_SHARE,
) -> Combination:
    """Whether up to 3 hot cells hold at least 60% of a standout segment's excess (design
    2.10); if so the combination sentence replaces the single-cut one.

    Name the standout segment with ``row=`` or ``col=`` (its key on that side of the
    table). Its excess over everything else, (r_seg - r_rest) x sum(b)_seg, splits exactly
    over its cells as sum(a)_cell - r_rest x sum(b)_cell. ``total`` defaults to all cells.
    """
    axis = 0 if row is not None else 1
    name = row if row is not None else col
    mine = {key: s for key, s in cells.items() if key[axis] == name}
    if not mine:
        return Combination(None, (), None, False)
    whole = Sums.total(cells.values()) if total is None else total
    seg = Sums.total(mine.values())
    rest_value = (whole - seg).per_row().value()
    seg_row = seg.per_row()
    if rest_value is None or not seg_row.ok:
        return Combination(None, (), None, False)
    excess = _fin(seg_row.sa - rest_value * seg_row.weight)
    if excess is None or excess == 0:
        return Combination(None, (), excess, False)
    picked = []
    for cell in hot:
        key = (cell.row, cell.col)
        if not cell.hot or key not in mine:
            continue
        part = mine[key].per_row()
        piece = part.sa - rest_value * part.weight
        if piece * excess > 0:
            picked.append((abs(piece), piece, cell))
    picked.sort(key=lambda item: -item[0])
    picked = picked[: max(0, max_cells)]
    share = _div(math.fsum(piece for _, piece, _ in picked), excess) if picked else 0.0
    return Combination(
        share, tuple(cell for _, _, cell in picked), excess, bool(picked) and share is not None and share >= min_share
    )


# --------------------------------------------------------------------------------------
# 9. Number helpers: clean band edges, time grain
# --------------------------------------------------------------------------------------

# Steps tried within one power of ten, coarsest first. Multiples of 2 x 10^k are multiples of
# 10^k too and no rounder than their neighbours (80 is not cleaner than 70), so 2 has no step
# of its own: 20, 200, ... are reached as multiples of 10^k, nearest to the quantile.
_NICE = (5.0, 1.0, 2.5)


def _roundest(lo: float, hi: float, near: float, whole: bool) -> float | None:
    """The roundest number in [lo, hi]: a multiple of the coarsest step of the form
    1 / 2.5 / 5 x 10^k that lands there, the one nearest to ``near`` (so 1, 2, 2.5 and
    5 x 10^k are all within reach, and 0 wins whenever the window spans it)."""
    if lo > hi:
        lo, hi = hi, lo
    if lo <= 0.0 <= hi:
        return 0.0
    top = math.floor(math.log10(max(abs(lo), abs(hi)))) + 1
    for power in range(top, top - 18, -1):
        for lead in _NICE:
            if whole and (power < 0 or (lead == 2.5 and power < 1)):
                continue
            step = lead * 10.0**power
            if not step > 0 or not math.isfinite(hi / step):
                continue  # beyond what a float can hold
            first, last = math.ceil(lo / step - 1e-9), math.floor(hi / step + 1e-9)
            if first > last:
                continue
            pick = min(max(round(near / step), first), last)
            places = max(0, -power + (1 if lead == 2.5 else 0))
            return round(pick * step, places) + 0.0
    return None


def band_edges(
    quantiles: Iterable[Any],
    *,
    lo: float | None = None,
    hi: float | None = None,
    max_bands: int = MAX_BANDS,
    whole: bool = False,
    tolerance: float = BAND_TOLERANCE,
) -> list[float]:
    """Clean band edges for a number column from its quantiles (design 2.2).

    ``quantiles`` are the cut points of equal-count bands, normally
    ``quantile_cont(x, [.2, .4, .6, .8])``. Each is snapped to the roundest number near
    it - a multiple of the coarsest step of the form 1 / 2 / 2.5 / 5 x 10^k that lies
    within a quarter of the way to its neighbours - so the bands stay close to
    equal-count. Returns strictly increasing edges, at most ``max_bands - 1`` of them,
    for ``Dim.bins`` ("< e0", "e0 to e1", ..., ">= ek").

    ``lo`` / ``hi`` are the column's smallest and largest value; when given, every edge
    lies above ``lo`` and at or below ``hi``, so the first and the last band hold rows.
    ``whole`` keeps the edges whole numbers. The list is empty only when there is no
    usable number at all.
    """
    given = sorted({float(q) for q in _clean(quantiles)})
    low, high = _f(lo), _f(hi)
    low, high = (None if low is None else float(low)), (None if high is None else float(high))
    if low is not None and high is not None and low > high:
        low, high = high, low
    cuts = [q for q in given if (low is None or q > low) and (high is None or q <= high)]
    limit = max(1, int(max_bands) - 1)
    if len(cuts) > limit:
        # more cut points than bands wanted: keep evenly spaced ones, so the bands stay equal-count
        # (deciles and 5 bands keep the 20 / 40 / 60 / 80% points, not the two ends)
        picks = sorted({_half_up((j + 1) * (len(cuts) + 1) / (limit + 1)) - 1 for j in range(limit)})
        cuts = [cuts[min(max(i, 0), len(cuts) - 1)] for i in picks]

    if not cuts:
        # nothing between the ends (most rows share the smallest value, or no quantiles)
        if low is not None and high is not None and high > low:
            span = high - low
            edge = _roundest(low + 0.1 * span, low + 0.5 * span, low + 0.25 * span, whole)
            if edge is None or not low < edge <= high:
                edge = high
            return [edge]
        if given:
            centre = given[len(given) // 2]
            edge = _roundest(centre - tolerance * abs(centre), centre + tolerance * abs(centre), centre, whole)
            return [centre if edge is None else edge]
        return [] if low is None and high is None else [high if high is not None else low]

    edges: list[float] = []
    for i, q in enumerate(cuts):
        left = cuts[i - 1] if i else low
        right = cuts[i + 1] if i + 1 < len(cuts) else high
        gaps = [g for g in (None if left is None else q - left, None if right is None else right - q) if g]
        if (left is None or right is None) and q:
            # an end that is not known: never move further than a quarter of the edge's own size,
            # so a column of positive numbers cannot get an edge at 0 with nothing below it
            gaps.append(abs(q))
        reach = tolerance * (min(gaps) if gaps else abs(q))
        floor_, ceiling = q - reach, q + reach
        if high is not None:
            ceiling = min(ceiling, high)
        edge = _roundest(floor_, ceiling, q, whole)
        if edge is None:
            # nothing clean within reach; for whole numbers x < q is the same split as x < ceil(q)
            edge = float(math.ceil(q)) if whole else q
        if low is not None and edge <= low:
            continue
        if high is not None and edge > high:
            continue
        if not edges or edge > edges[-1]:
            edges.append(edge)
    return edges or [cuts[len(cuts) // 2]]


def grain_points(days: float | None) -> dict[str, int]:
    """About how many points each grain gives for a span of ``days`` calendar days (first
    and last day included). The scan's own counts are better when they are at hand."""
    span = max(0.0, _f(days) or 0.0)
    per = {"day": 1.0, "week": 7.0, "month": 30.4375, "quarter": 91.3125, "year": 365.25}
    return {grain: int(math.ceil(span / per[grain])) for grain in GRAINS}


def auto_grain(
    points: Mapping[str, Any] | float | None,
    *,
    least: int = GRAIN_MIN_POINTS,
    most: int = GRAIN_MAX_POINTS,
    prefer: str = "finest",
) -> str:
    """The time grain for a trend: 8 to 60 points (design 2.2).

    ``points`` maps grain -> number of periods (as counted by the scan), or is the span in
    days. The finest grain with at most 60 points is picked - days up to 60 days, weeks to
    about 14 months, then months, quarters, years - which is also the grain that leaves the
    time verdict the most to work with. ``prefer="coarsest"`` picks the coarsest grain
    that still has 8 points instead. A span too short for 8 points gets days; one too
    long for 60 yearly points gets years.
    """
    counts = grain_points(points) if not isinstance(points, Mapping) else points  # type: ignore[arg-type]
    known = [(grain, _f(counts.get(grain))) for grain in GRAINS]
    known = [(grain, n) for grain, n in known if n is not None]
    if not known:
        return "day"
    if prefer == "coarsest":
        for grain, n in reversed(known):
            if least <= n <= most:
                return grain
    for grain, n in known:
        if n <= most:
            return grain
    return known[-1][0]


# --------------------------------------------------------------------------------------
# 10. Sentences (design 2.11). Every argument is final display text unless noted.
# --------------------------------------------------------------------------------------


def standout_sentence(
    seg: str,
    value: str,
    rest_value: str,
    *,
    share: str,
    volume: str,
    overall: str,
    times: str | None = None,
    gap: str | None = None,
) -> str:
    """ "{Seg}: {r} vs {r_rest} elsewhere ({x}×, +{g} points), {w}% of {volume}; overall {R}."
    ``share`` carries its % sign and ``gap`` its sign and unit ("+41 points")."""
    extra = ", ".join(part for part in (f"{times}×" if times else None, gap) if part)
    extra = f" ({extra})" if extra else ""
    return f"{seg}: {value} vs {rest_value} elsewhere{extra}, {share} of {volume}; overall {overall}."


def sum_sentence(seg: str, share: str, rows: str, top_share: str, measure: str) -> str:
    """ "{Seg}: {w}% of {rows}, {p}% of {measure}." """
    return f"{seg}: {share} of {rows}, {top_share} of {measure}."


def concentration_sentence(k: Any, total: Any, dims: str, share: str, measure: str) -> str:
    """ "{k} of {K} {dims} make up {p}% of {measure}." """
    return f"{_count(k)} of {_count(total)} {dims} {'makes' if _is_one(k) else 'make'} up {share} of {measure}."


def change_sentence(
    measure: str,
    a: str,
    b: str,
    delta: str,
    *,
    seg: str | None = None,
    contribution: str | None = None,
    share: str | None = None,
    offset_seg: str | None = None,
    offset: str | None = None,
) -> str:
    """ "{Measure} went {A} → {B} ({Δ}). {Seg} accounts for {c} ({share}%); {Seg2} offset
    {c2}." The second sentence and its offset half are left off when not given."""
    text = f"{measure} went {a} → {b} ({delta})."
    if seg and contribution:
        text += f" {seg} accounts for {contribution}"
        text += f" ({share})" if share else ""
        text += f"; {offset_seg} offset {offset}" if offset_seg and offset else ""
        text += "."
    return text


def bridge_sentence(
    delta: str,
    *,
    mix: str,
    like_for_like: str,
    measure: str,
    dims: str,
    volume: str | None = None,
    toward: str = "higher",
) -> str:
    """ "Of the {Δ}: {v} from more volume, {m} from volume moving to {dims} where {measure} is
    higher, {l} from {measure} changing within them." Volume is left off for a rate."""
    parts = [f"{volume} from {'less' if volume.lstrip().startswith(('-', '−')) else 'more'} volume"] if volume else []
    parts.append(f"{mix} from volume moving to {dims} where {measure} is {toward}")
    parts.append(f"{like_for_like} from {measure} changing within them")
    return f"Of the {delta}: " + ", ".join(parts) + "."


def reverses_sentence(
    a: str, b: str, dim: str, n: Any, total: Any, more_of: str, *, worse: str = "worse", better: str = "better"
) -> str:
    """ "Careful: {B} looks worse than {A} overall but is better in {n} of {N} on the same
    {dim}: {B} does more {seg}." """
    return (
        f"Careful: {b} looks {worse} than {a} overall but is {better} in {_count(n)} of {_count(total)} "
        f"on the same {dim}: {b} does more {more_of}."
    )


def mostly_mix_sentence(seg: str, gap: str, like_for_like: str, dim: str) -> str:
    """ "{Seg}: {g} → {L} on the same {dim}: where it operates, not how it performs." """
    return f"{seg}: {gap} → {like_for_like} on the same {dim}: where it operates, not how it performs."


def partly_mix_sentence(seg: str, gap: str, like_for_like: str, dim: str) -> str:
    """Partly mix: the gap shrinks but most of it stays."""
    return f"{seg}: {gap} → {like_for_like} on the same {dim}: partly where it operates."


def holds_sentence(like_for_like: str, dims: Sequence[str], *, word: str = "worse") -> str:
    """ "Still {L} worse on the same {dim1}, {dim2}, {dim3}." """
    return f"Still {like_for_like} {word} on the same {', '.join(dims)}."


def cannot_compare_sentence(seg: str, dim: str) -> str:
    """Comparable share under 30%."""
    return f"No like-for-like: {seg} and the rest share too few {dim}."


def hidden_offset_sentence(measure: str, like_for_like: str, mix: str, dims: str) -> str:
    """A flat total hiding two opposite moves (design 2.6, hidden offset)."""
    return f"{measure} looks flat, but two moves cancel: {like_for_like} on the same {dims}, {mix} from volume moving between them."


def trend_sentence(
    measure: str,
    slope: str,
    total: str,
    periods: Any,
    higher: Any,
    pairs: Any,
    *,
    grain: str = "week",
    direction: int | str = 1,
) -> str:
    """ "{Measure} has climbed about {slope} per {grain}, {total} over {T} {grain}s; later
    {grain}s were higher in {c} of {P} pairings." A fall ("down", -1) says fallen / lower."""
    up = direction not in (-1, "down", "fall", "lower")
    gs = _plural(grain)
    return (
        f"{measure} {'climbed' if up else 'fell'} about {slope} per {grain}, {total} over "
        f"{_count(periods)} {gs}; later {gs} {'higher' if up else 'lower'} in "
        f"{_count(higher)} of {_count(pairs)} pairings."
    )


def jump_sentence(measure: str, date: str, before: str, after: str, *, direction: int | str = 1) -> str:
    """ "{Measure} stepped up around {date}: {b} → {a}." (the typical level before and since) """
    up = direction not in (-1, "down", "fall", "lower")
    return f"{measure} stepped {'up' if up else 'down'} around {date}: {before} → {after}."


def one_off_sentence(date: str, value: str, usual: str, *, back_to_normal: bool = True) -> str:
    """ "{date} was a one-off: {y} vs a usual {med}." For the latest
    period there is no "after" yet, and the sentence says so."""
    if back_to_normal:
        return f"{date} was a one-off: {value} vs a usual {usual}."
    return f"{date} stands apart: {value} vs a usual {usual}; too early to say if it lasts."


def no_pattern_sentence(measure: str, periods: Any, *, grain: str = "week") -> str:
    """The "no clear pattern" verdict."""
    span = f"this 1 {grain}" if _is_one(periods) else f"these {_count(periods)} {_plural(grain)}"
    return f"{measure}: no clear pattern over {span}."


def hot_spot_sentence(row: str, col: str, value: str, row_elsewhere: str, col_elsewhere: str) -> str:
    """ "{s} + {t}: {r_st} ({s} elsewhere {r1}, others on {t} {r2})." """
    return f"{row} + {col}: {value} ({row} elsewhere {row_elsewhere}, others on {col} {col_elsewhere})."


def bands_sentence(
    column: str,
    measure: str,
    first_value: str,
    first_band: str,
    last_value: str,
    last_band: str,
    *,
    more: str = "higher",
    direction: str = "higher",
) -> str:
    """ "The longer the {column}, the higher the {measure}: {r1} ({band1}) to {rK}
    ({bandK})." ``more`` is the word for a larger column value ("longer", "heavier")."""
    return f"The {more} the {column}, the {direction} the {measure}: {first_value} ({first_band}) to {last_value} ({last_band})."


def path_sentence(problem_share: str, problem: str, volume_share: str, volume: str, steps: Sequence[str]) -> str:
    """ "{p}% of {problem} come from {q}% of {volume}: {s1} → {s2} → {s3}." """
    return f"{problem_share} of {problem} come from {volume_share} of {volume}: {' → '.join(steps)}."


def size_sentence(
    seg: str,
    benchmark: str,
    level: str,
    target: str,
    gain: str,
    unit: str,
    days: Any,
    *,
    annual: str | None = None,
    per_week: str | None = None,
    money_lo: str | None = None,
    money_hi: str | None = None,
    direction: str = "fewer",
    caveat: str | None = None,
) -> str:
    """ "If {seg} matched {benchmark} ({r} → {r*}): about {gain} fewer {unit} in {days} days,
    {annual} a year ({$lo}–{$hi})." Under 28 days pass ``per_week`` instead of ``annual``;
    ``caveat`` is added at the end. (That volume stays the same is in the assumptions.)"""
    span = "1 day" if _is_one(days) else f"{_count(days)} days"
    text = f"If {seg} matched {benchmark} ({level} → {target}): about {gain} {direction} {unit} in {span}"
    if annual:
        text += f", {annual} a year"
    elif per_week:
        text += f", {per_week} a week"
    if money_lo and money_hi:
        text += f" ({money_lo}–{money_hi})"
    text += "."
    return f"{text} {caveat}" if caveat else text


def same_rows_chip(seg: str) -> str:
    """The chip on a candidate dropped for overlap: "mostly the same rows as XPO"."""
    return f"mostly the same rows as {seg}"


def left_out_sentence(n: Any, why: str) -> str:
    """The measure chip: "1,204 rows left out: delivery date blank"."""
    return f"{_count(n)} {_noun(n, 'row')} left out: {why}"
