"""app.stats, part 6: the time verdict (design 2.7) - steady rise / fall (Mann-Kendall with the
median pairwise slope), jump (Pettitt, with the short-series rules), one-off (the wiggle rule, measured two ways), the
tie-break when a jump and a rise both fire, and unfinished periods left out."""

from __future__ import annotations

import itertools
import math
import random
import statistics

import pytest

from app import stats
from app.stats import (
    FEW,
    LIKELY,
    NOISE,
    SOLID,
    hollow_periods,
    mann_kendall,
    one_offs,
    pettitt,
    time_verdict,
)


def sign(x):
    return (x > 0) - (x < 0)


def s_of(ys):
    return sum(sign(ys[j] - ys[i]) for i in range(len(ys)) for j in range(i + 1, len(ys)))


def u_of(ys, k):
    """Pettitt's U for a split after the first k points."""
    return sum(sign(ys[j] - ys[i]) for i in range(k) for j in range(k, len(ys)))


def two_tails(z):
    return math.erfc(abs(z) / math.sqrt(2))


# ---- steady rise / fall (Mann-Kendall) --------------------------------------------------------


def test_mann_kendall_hand_worked():
    # 10, 15, 14, 20: five pairs go up, one goes down, so S = 4; T = 4
    small = mann_kendall([10, 15, 14, 20], min_points=4)
    assert (small.s, small.higher, small.lower, small.pairs) == (4, 5, 1, 6)
    assert small.z == pytest.approx(3 / math.sqrt(4 * 3 * 13 / 18), rel=1e-12)  # (S - 1) / sqrt(T(T-1)(2T+5)/18)
    assert small.chance == pytest.approx(two_tails(small.z), rel=1e-12)
    assert small.label is None
    # six points straight up: S = 15 of 15, z = 14 / sqrt(28.33) = 2.630, chance 0.0085: Likely, not Solid
    up = mann_kendall([1, 2, 3, 4, 5, 6])
    assert (up.s, up.pairs, up.points) == (15, 15, 6)
    assert up.z == pytest.approx(14 / math.sqrt(6 * 5 * 17 / 18), rel=1e-12)
    assert up.chance == pytest.approx(0.008535, abs=5e-6)
    assert up.label == LIKELY and up.slope == 1.0 and up.total == 5.0 and up.miss == 0.0
    down = mann_kendall([6, 5, 4, 3, 2, 1])
    assert down.s == -15 and down.z == pytest.approx(-up.z) and down.slope == -1.0 and down.label == LIKELY
    # eight points straight up reach Solid: z = 27 / sqrt(65.33) = 3.340
    assert mann_kendall(range(8)).label == SOLID
    assert mann_kendall(range(8)).chance == pytest.approx(two_tails(27 / math.sqrt(8 * 7 * 21 / 18)), rel=1e-12)


def test_mann_kendall_with_ties_hand_worked():
    # 1 1 2 2 3 3: twelve pairs go up, three are level; three tied pairs take 3 * 2*1*9 off the variance
    tied = mann_kendall([1, 1, 2, 2, 3, 3])
    assert (tied.s, tied.higher, tied.lower) == (12, 12, 0)
    assert tied.z == pytest.approx(11 / math.sqrt((6 * 5 * 17 - 3 * 18) / 18), rel=1e-12)


def test_mann_kendall_matches_every_ordering_of_six_points():
    # all 720 orderings: the spread of S is exactly T(T-1)(2T+5)/18, z follows from it, and the
    # normal curve never claims more than the true count of orderings by more than a whisker
    spread = 6 * 5 * 17 / 18
    seen = {}
    for order in itertools.permutations(range(6)):
        seen[s_of(order)] = seen.get(s_of(order), 0) + 1
    assert sum(seen.values()) == 720
    assert sum(s * s * c for s, c in seen.items()) / 720 == pytest.approx(spread, rel=1e-12)
    for order in ((0, 1, 2, 3, 4, 5), (1, 0, 2, 3, 5, 4), (2, 0, 4, 1, 5, 3), (5, 3, 4, 0, 2, 1), (0, 5, 1, 4, 2, 3)):
        result = mann_kendall(order)
        s = s_of(order)
        assert result.s == s
        assert result.z == pytest.approx((s - sign(s)) / math.sqrt(spread), abs=1e-12)
        true_chance = sum(c for value, c in seen.items() if abs(value) >= abs(s)) / 720
        assert result.chance >= true_chance - 0.03


def test_mann_kendall_spread_with_ties_matches_every_ordering():
    values = [1, 1, 2, 2, 2, 3]
    all_s = [s_of(order) for order in itertools.permutations(values)]
    spread = statistics.pvariance(all_s)
    assert spread == pytest.approx((6 * 5 * 17 - 2 * 1 * 9 - 3 * 2 * 11) / 18, rel=1e-12)
    result = mann_kendall([1, 2, 1, 2, 3, 2])
    assert result.z == pytest.approx((result.s - sign(result.s)) / math.sqrt(spread), rel=1e-12)


@pytest.mark.parametrize("seed", range(6))
def test_slope_is_the_median_of_all_pairwise_slopes(seed):
    rng = random.Random(seed)
    ys = [rng.gauss(0.3 * i, 1.0) for i in range(rng.randrange(6, 30))]
    result = mann_kendall(ys)
    slopes = [(ys[j] - ys[i]) / (j - i) for i in range(len(ys)) for j in range(i + 1, len(ys))]
    assert result.s == s_of(ys)
    assert result.slope == pytest.approx(statistics.median(slopes), rel=1e-12)
    assert result.total == pytest.approx(result.slope * (len(ys) - 1), rel=1e-12)
    assert result.higher - result.lower == result.s and result.pairs == len(slopes)


def test_a_blank_period_keeps_its_place_on_the_time_axis():
    ys = [1.0, 2.0, None, 4.0, 5.0, 6.0, 7.0]  # one missing week: the slope is still 1 per week
    result = mann_kendall(ys)
    assert result.points == 6 and result.slope == pytest.approx(1.0) and result.total == pytest.approx(6.0)


def test_mann_kendall_needs_six_points_and_survives_flat_series():
    assert mann_kendall([1, 2, 3, 4, 5]) is None
    assert mann_kendall([]) is None and mann_kendall([None, float("nan")]) is None
    flat = mann_kendall([7.0] * 10)
    assert (flat.s, flat.z, flat.chance, flat.slope, flat.total, flat.miss, flat.label) == (0, 0.0, 1.0, 0.0, 0.0, 0.0, None)


def test_pure_noise_is_rarely_called_a_trend():
    rng = random.Random(21)
    fired = sum(mann_kendall([rng.gauss(0, 1) for _ in range(rng.choice([6, 10, 20, 40]))]).label is not None for _ in range(600))
    assert fired / 600 <= 0.03  # the rule's own bar is 1 in 100


# ---- jump (Pettitt) ---------------------------------------------------------------------------


def test_pettitt_hand_worked():
    jump = pettitt([1, 2, 3, 4, 11, 12, 13, 14])
    assert (jump.points, jump.k, jump.at, jump.tested_k) == (8, 4, 4, 4)
    assert jump.u == 16  # all 4 x 4 pairings go up
    assert jump.chance == pytest.approx(2 * math.exp(-6 * 16**2 / (8**3 + 8**2)), rel=1e-12)  # 0.139
    assert (jump.before, jump.after, jump.direction) == (2.5, 12.5, 1)
    assert (jump.higher, jump.lower, jump.pairs) == (16, 0, 16)
    assert jump.no_overlap and jump.gap == 7.0 and jump.clear_gap
    assert jump.miss == 8.0 and jump.tested_miss == 8.0
    assert jump.label == SOLID  # too short for the formula, but nothing overlaps and the gap is clear


@pytest.mark.parametrize("seed", range(10))
def test_pettitt_statistic_matches_a_brute_force_count(seed):
    rng = random.Random(seed)
    points = rng.randrange(8, 40)
    ys = [rng.gauss(0, 1) + (2.5 if i >= points // 3 else 0) for i in range(points)]
    jump = pettitt(ys)
    best = max(abs(u_of(ys, k)) for k in range(4, points - 3))  # at least 4 points each side
    assert abs(jump.u) == best and jump.u == u_of(ys, jump.tested_k)
    assert 4 <= jump.tested_k <= points - 4
    assert jump.chance == pytest.approx(min(1.0, 2 * math.exp(-6 * best**2 / (points**3 + points**2))), rel=1e-12)
    before, after = ys[: jump.k], ys[jump.k :]
    assert jump.before == statistics.median(before) and jump.after == statistics.median(after)
    assert jump.higher == sum(y > x for x in before for y in after) and jump.pairs == len(before) * len(after)
    assert jump.miss == pytest.approx(sum(abs(y - jump.before) for y in before) + sum(abs(y - jump.after) for y in after))


def test_short_series_rules():
    # 4 + 4 points can never reach the formula's bar (best case 0.139), so:
    close = pettitt([0, 3, 1, 2, 3.5, 6, 4, 5])  # nothing overlaps, but the levels sit close
    assert close.no_overlap and not close.clear_gap and close.chance > 0.01
    assert close.label == LIKELY
    clear = pettitt([0, 1, 0.5, 0.2, 5, 6, 5.5, 5.2])  # gap 4 against a widest range of 1
    assert clear.no_overlap and clear.clear_gap and clear.label == SOLID
    edge = pettitt([0, 2, 1, 2, 3, 5, 4, 3.5])  # gap 1 = half of the wider range 2: counts
    assert edge.gap == 1.0 and edge.clear_gap and edge.label == SOLID
    overlap = pettitt([0, 3, 1, 2, 2.5, 6, 4, 5])  # one period since dips below one before: 15 up, 1 down
    assert overlap.tested_k == 4 and overlap.u == 14 and overlap.label is None
    down = pettitt([5, 6, 5.5, 5.2, 0, 1, 0.5, 0.2])
    assert down.direction == -1 and down.u == -16 and down.label == SOLID and (down.higher, down.lower) == (0, 16)


def test_every_way_of_splitting_eight_points_four_and_four():
    # 8 points: the only split is 4 | 4 and the formula cannot fire (0.139 at best), so the rule
    # fires exactly when the two halves do not overlap: 2 of the 70 ways to deal 8 values
    fired = []
    for first in itertools.combinations(range(1, 9), 4):
        second = [v for v in range(1, 9) if v not in first]
        jump = pettitt(list(first) + second)
        assert jump.tested_k == 4 and jump.u == u_of(list(first) + second, 4)
        assert jump.chance == pytest.approx(min(1.0, 2 * math.exp(-6 * jump.u**2 / 576)), rel=1e-12) and jump.chance > 0.01
        if jump.label is not None:
            fired.append(first)
            assert jump.label == LIKELY and abs(jump.u) == 16  # ranks 1-4 against 5-8: a gap of 1, ranges of 3
    assert fired == [(1, 2, 3, 4), (5, 6, 7, 8)]


def test_long_series_reach_the_formula_thresholds():
    rng = random.Random(5)
    ys = [rng.gauss(0, 1) for _ in range(30)] + [rng.gauss(1.5, 1) for _ in range(30)]
    jump = pettitt(ys)
    assert not jump.no_overlap and jump.chance <= 0.001 and jump.label == SOLID
    assert 26 <= jump.k <= 34 and jump.at == jump.k


def test_pettitt_needs_eight_points_with_four_a_side():
    assert pettitt([1, 2, 3, 4, 5, 6, 7]) is None
    assert pettitt([None] * 3 + [1, 2, 3, 4, 5, 6, 7]) is None
    flat = pettitt([3.0] * 9)
    assert flat.u == 0 and flat.chance == 1.0 and flat.label is None and not flat.no_overlap
    assert flat.before == flat.after == 3.0


def test_jump_is_checked_at_the_largest_u_and_placed_where_two_levels_fit_best():
    # a clean step after 4 of 12 points: the check and the placing agree
    clean = pettitt([1.0, 1.2, 0.9, 1.1, 5.1, 5.0, 4.8, 5.2, 5.1, 4.9, 5.0, 5.2])
    assert (clean.tested_k, clean.k, clean.at, clean.u) == (4, 4, 4, 32) and clean.label == SOLID
    # on noisy series the step is reported where two flat levels fit best (3+ points a side,
    # same direction as the check), which is never a worse fit than the split that was checked
    rng = random.Random(9)
    moved = 0
    for _ in range(60):
        points = rng.randrange(8, 30)
        ys = [rng.gauss(0, 1) + (2.0 if i >= points // 2 else 0.0) for i in range(points)]
        jump = pettitt(ys)

        def miss(k):
            b, a = statistics.median(ys[:k]), statistics.median(ys[k:])
            return sum(abs(y - b) for y in ys[:k]) + sum(abs(y - a) for y in ys[k:]), sign(a - b)

        fits = [miss(k)[0] for k in range(3, points - 2) if miss(k)[1] == jump.direction]
        assert jump.miss == pytest.approx(min(fits + [miss(jump.tested_k)[0]]), rel=1e-12)
        assert jump.miss <= jump.tested_miss == pytest.approx(miss(jump.tested_k)[0], rel=1e-12)
        assert 3 <= jump.k <= points - 3
        moved += jump.k != jump.tested_k
    assert moved > 0
    # a step with only 3 points on one side is not seen by the check (4 a side at least); it is called
    # Likely from the placing when the two levels are far apart (see the tests of the placed step below)
    early = pettitt([1.0, 1.2, 0.9, 5.1, 5.0, 4.8, 5.2, 5.1, 4.9, 5.0, 5.2, 4.9])
    assert early.k == 3 and early.tested_k >= 4 and early.label == LIKELY and early.placed
    gappy = [None, 1.0, 1.2, 0.9, 1.1, None, None, 5.1, 5.0, 4.8, 5.2]
    assert pettitt(gappy).at == 7  # the position in the series as given, blanks included


def test_pure_noise_is_rarely_called_a_jump():
    # the design's own figure: at most about 3% of pure-noise series; the worst case is 8 points,
    # where 2 of the 70 ways to split 4 | 4 have no overlap
    for points, limit in ((8, 0.05), (12, 0.03), (24, 0.02), (60, 0.02)):
        rng = random.Random(points)
        fired = sum(pettitt([rng.gauss(0, 1) for _ in range(points)]).label is not None for _ in range(400))
        assert fired / 400 <= limit, (points, fired)


# ---- a step with 3 periods on one side (regression: .build/defects-explore.md #2) ----------------

KESTREL_WEEKS = [0.0933, 0.0835, 0.0820, 0.0696, 0.0622, 0.3717, 0.3528, 0.2721]  # the practice case, by week


def test_a_plain_step_that_sits_5_3_in_8_periods_is_called():
    # five weeks near 8%, three near 35%: the 4 | 4 check sees an overlap and gives up; at the placed
    # split nothing overlaps and the gap (0.179) is well over the wider side's range (0.100)
    verdict = time_verdict(KESTREL_WEEKS)
    jump = verdict.jump
    assert (jump.tested_k, jump.k, jump.no_overlap, jump.clear_gap, jump.placed) == (4, 5, True, True, True)
    assert (verdict.kind, verdict.label, verdict.at, verdict.direction) == ("jump", LIKELY, 5, 1)
    assert verdict.before == pytest.approx(0.0820) and verdict.after == pytest.approx(0.3528)
    assert (verdict.higher, verdict.pairs) == (15, 15)
    assert verdict.noise("week").text == (
        "Likely real: every week since is above every week before, with a clear gap between the two levels."
    )
    # the same downwards, mirrored in time (3 | 5), and 9 | 3 in 12 periods
    down = time_verdict([-y for y in KESTREL_WEEKS])
    assert (down.kind, down.label, down.at, down.direction) == ("jump", LIKELY, 5, -1)
    mirrored = time_verdict(KESTREL_WEEKS[::-1])
    assert (mirrored.kind, mirrored.label, mirrored.at, mirrored.direction) == ("jump", LIKELY, 3, -1)
    late = time_verdict([1.0, 1.2, 0.9, 1.1, 1.0, 0.8, 1.2, 1.1, 0.9, 5.0, 5.3, 4.9])
    assert (late.kind, late.label, late.at) == ("jump", LIKELY, 9)


def test_a_placed_step_needs_a_gap_as_wide_as_the_wider_side_and_is_never_solid():
    # no overlap at 5 | 3 but the gap (0.5) is under the wider side's range (1.0): not called
    close = pettitt([1.0, 2.0, 1.5, 1.2, 1.8, 2.5, 3.0, 3.5])
    assert close.k == 5 and close.no_overlap and not close.placed and close.label is None
    # the gap is exactly the wider side's range: called, and Likely at most
    edge = pettitt([1.0, 2.0, 1.5, 1.2, 1.8, 3.0, 3.5, 4.0])
    assert edge.k == 5 and edge.gap == pytest.approx(1.0) and edge.placed and edge.label == LIKELY
    huge = pettitt([1.0, 1.0, 1.0, 1.0, 1.0, 900.0, 900.0, 900.0])
    assert huge.placed and huge.label == LIKELY
    # a step the check itself finds is not a placed one, and keeps its label
    clean = pettitt([1.0, 1.2, 0.9, 1.1, 5.1, 5.0, 4.8, 5.2])
    assert clean.label == SOLID and not clean.placed
    # an overlap at the placed split is never called this way
    mixed = pettitt([1.0, 1.2, 0.9, 1.1, 5.0, 1.05, 5.1, 5.2])
    assert not mixed.placed


def test_the_placed_step_stays_inside_the_false_alarm_budget():
    # pure noise: the jump rule as a whole fires in at most about 3% of series (the design's figure),
    # the placed step adding a sliver at 8-10 points and nothing on longer series
    for points, limit, most_placed in ((8, 0.032, 0.004), (9, 0.032, 0.003), (10, 0.03, 0.002), (12, 0.02, 0.001), (24, 0.01, 0.0)):
        rng = random.Random(40 + points)
        runs = 6000 if points <= 12 else 1500
        jumps = [pettitt([rng.gauss(0, 1) for _ in range(points)]) for _ in range(runs)]
        fired = sum(jump.label is not None for jump in jumps)
        placed = sum(jump.placed for jump in jumps)
        assert fired / runs <= limit, (points, fired)
        assert placed / runs <= most_placed, (points, placed)
    # rates of a few hundred rows a period behave the same
    rng = random.Random(77)
    series = [[sum(rng.random() < 0.08 for _ in range(150)) / 150 for _ in range(8)] for _ in range(4000)]
    assert sum(pettitt(ys).label is not None for ys in series) / 4000 <= 0.03


def test_a_planted_step_with_three_periods_on_one_side_is_mostly_caught():
    # 6 usual wiggles, 5 | 3 in 8 periods: found about 4 times in 5 (it was 1 in 6 before)
    rng = random.Random(8)
    caught = 0
    for _ in range(1000):
        verdict = time_verdict([rng.gauss(0, 1) + (6.0 if i >= 5 else 0.0) for i in range(8)])
        caught += verdict.kind == "jump" and verdict.at == 5
    assert caught >= 700, caught


def test_tie_break_of_a_placed_step_uses_its_own_fit():
    # two flat levels, 9 | 3: the straight line through them fits far worse than the placed step
    ys = [1.0, 1.1, 0.9, 1.0, 1.2, 1.0, 0.9, 1.1, 1.0, 9.0, 9.2, 9.1]
    verdict = time_verdict(ys)
    assert verdict.jump.placed and verdict.jump.miss < verdict.jump.tested_miss
    assert (verdict.kind, verdict.at) == ("jump", 9)


def test_a_planted_jump_is_caught():
    # a step of 4 usual wiggles from 8 points: the design says at least 96% of the time
    for points in (8, 12, 20):
        rng = random.Random(100 + points)
        caught = placed = 0
        for _ in range(300):
            ys = [rng.gauss(0, 1) + (4.0 if i >= points // 2 else 0.0) for i in range(points)]
            jump = pettitt(ys)
            caught += jump.label is not None and jump.direction == 1
            placed += abs(jump.k - points // 2) <= 1
        assert caught / 300 >= 0.95, (points, caught)
        assert placed / 300 >= 0.9, (points, placed)


# ---- one-off ------------------------------------------------------------------------------------


def usual_wiggle(ys):
    changes = [b - a for a, b in itertools.pairwise(ys)]
    centre = statistics.median(changes)
    return 1.4826 * statistics.median(abs(d - centre) for d in changes) / math.sqrt(2)


def test_one_off_hand_worked():
    ys = [10, 11, 10, 9, 10, 11, 30, 10, 9, 10, 11, 10, 9, 10]
    # changes: median 1, median distance from it 2, so one wiggle = 1.4826 * 2 / sqrt 2 = 2.097
    assert usual_wiggle(ys) == pytest.approx(2.0967, abs=1e-4)
    found = one_offs(ys)
    assert [(o.at, o.value, o.usual) for o in found] == [(6, 30.0, 10.0)]  # neighbours 11, 10, 10, 9
    assert found[0].wiggles == pytest.approx(20 / usual_wiggle(ys), rel=1e-12)  # 9.5 wiggles
    assert found[0].back_to_normal


def test_one_off_threshold_is_five_wiggles():
    base = [10, 11, 10, 9, 10, 11, 10, 10, 9, 10, 11, 10, 9, 10]
    for height, flagged in ((12.0, True), (10.0, False)):
        ys = list(base)
        ys[6] = 10 + height
        wiggle = usual_wiggle(ys)
        assert (height / wiggle >= 5.0) is flagged  # 5.7 wiggles and 4.8 wiggles
        assert [o.at for o in one_offs(ys)] == ([6] if flagged else [])
    ys = list(base)
    ys[6] = 22.0
    assert [o.at for o in one_offs(ys, wiggles=6.0)] == []  # the bar can be moved


def test_one_off_needs_twelve_points():
    ys = [10, 11, 10, 9, 10, 40, 10, 9, 10, 11, 10]
    assert one_offs(ys) == [] and len(ys) == 11
    assert [o.at for o in one_offs(ys + [9])] == [5]


def test_one_off_neighbours_stay_on_their_side_of_a_jump():
    ys = [10, 10.4, 9.8, 10.1, 9.9, 10.3, 10.0, 9.7, 20.2, 19.8, 20.1, 20.4, 19.9, 20.0, 20.3, 19.7]
    assert {o.at for o in one_offs(ys)} >= {7, 8}  # without the split the step's edges look like spikes
    assert one_offs(ys, split=8) == []
    verdict = time_verdict(ys)
    assert verdict.kind == "jump" and verdict.at == 8 and verdict.one_offs == ()


def test_latest_period_cannot_be_back_to_normal_yet():
    ys = [10, 11, 10, 9, 10, 11, 10, 10, 9, 10, 11, 10, 9, 31]
    found = one_offs(ys)
    assert [o.at for o in found] == [13] and not found[0].back_to_normal


def test_a_flat_series_has_no_one_offs_and_no_division_by_zero():
    assert one_offs([5.0] * 20) == []
    steady = [5.0] * 10 + [6.0] + [5.0] * 9  # most changes are exactly zero: the fallback wiggle is used
    found = one_offs(steady)
    assert [o.at for o in found] == [10] and math.isfinite(found[0].wiggles)



def test_a_one_off_must_also_clear_the_average_change_around_it():
    # whole numbers: half the changes are 0 or 1, so the median measures one wiggle as 1.4826 * 1 / sqrt 2 = 1.048
    # and 6 above the usual 4 is 5.7 of them. The 13 changes away from that period average 18 / 13 = 1.385:
    # a wiggle of 1.2533 * 1.385 / sqrt 2 = 1.227, raised by 1.5 / 13 to 1.369 - and 6 is 4.4 of those
    ys = [4, 5, 4, 4, 1, 4, 4, 10, 4, 4, 7, 4, 5, 4, 5, 4]
    assert usual_wiggle(ys) == pytest.approx(1.0484, abs=1e-4) and 6 / usual_wiggle(ys) >= 5.0
    second = 1.2533 * (18 / 13) / math.sqrt(2) * (1 + stats.ONE_OFF_SHORT / 13)
    assert second == pytest.approx(1.3687, abs=1e-4) and 6 / second < 5.0
    assert one_offs(ys) == [] and time_verdict(ys).kind == "none"
    ys[7] = 14  # 10 above: 7.3 of the larger wiggle, which is the size told
    found = one_offs(ys)
    assert [(o.at, o.usual) for o in found] == [(7, 4.0)] and found[0].wiggles == pytest.approx(10 / second, rel=1e-12)
    assert stats.ONE_OFF_SHORT == 1.5 and stats.ONE_OFF_MIN_CALM == 4


def test_two_one_offs_do_not_hide_each_other_and_a_step_does_not_hide_one():
    # the second measure leaves out the changes next to every flagged period and the change across the step
    ys = [10, 11, 10, 9, 10, 11, 30, 10, 9, 10, 11, -8, 9, 10]
    assert [(o.at, o.usual) for o in one_offs(ys)] == [(6, 10.0), (11, 10.0)]
    verdict = time_verdict(ys)
    assert (verdict.kind, verdict.at, len(verdict.one_offs)) == ("one_off", 6, 2)
    stepped = [10, 10.4, 9.8, 10.1, 9.9, 10.3, 10.0, 9.7, 20.2, 19.8, 20.1, 26.4, 19.9, 20.0, 20.3, 19.7]
    assert [o.at for o in one_offs(stepped, split=8)] == [11]
    verdict = time_verdict(stepped)
    assert (verdict.kind, verdict.at, [o.at for o in verdict.one_offs]) == ("jump", 8, [11])


def design_rule_alone(ys):
    """The one-off rule with the median wiggle only, as it was: does it flag one or two periods?"""
    wiggle, flagged = usual_wiggle(ys), 0
    for t in range(len(ys)):
        near = sorted((s for s in range(len(ys)) if s != t), key=lambda s: (abs(s - t), s))[:4]
        flagged += abs(ys[t] - statistics.median(ys[s] for s in near)) >= 5.0 * wiggle > 0
    return 1 <= flagged <= 2


@pytest.mark.parametrize("points, was, now", [(12, 0.03, 0.02), (26, 0.012, 0.008)])
def test_one_offs_on_pure_noise_stay_inside_the_budget(points, was, now):
    # 2,000 series of chance alone. Measured on 3,000: a one-off verdict in 3.9% of 12-point series before the
    # second measure and 1.3% with it (1.9% -> 0.4% at 26 points); every verdict together 2.6% (design 2.7: <= 3%)
    rng = random.Random(points)
    before = one_off = claimed = 0
    for _ in range(2000):
        ys = [rng.gauss(100.0, 10.0) for _ in range(points)]
        before += design_rule_alone(ys)
        verdict = time_verdict(ys)
        one_off += verdict.kind == "one_off"
        claimed += verdict.label in (SOLID, LIKELY)
    assert before >= was * 2000 and one_off <= now * 2000 and claimed <= 0.03 * 2000, (before, one_off, claimed)


@pytest.mark.parametrize("points, widths, share", [(12, 10, 0.85), (12, 15, 0.95), (26, 8, 0.85), (26, 10, 0.95)])
def test_a_planted_one_off_is_still_found(points, widths, share):
    # one period moved by `widths` times the spread of the others, 1,000 series
    rng = random.Random(points * 100 + widths)
    found = 0
    for _ in range(1000):
        ys = [rng.gauss(100.0, 10.0) for _ in range(points)]
        at = rng.randrange(1, points - 1)
        ys[at] += 10.0 * widths * rng.choice((-1, 1))
        verdict = time_verdict(ys)
        found += verdict.kind == "one_off" and verdict.at == at
    assert found >= share * 1000, found


# ---- the verdict --------------------------------------------------------------------------------


def test_verdict_jump_reports_levels_and_position():
    ys = [8.1, 7.9, 8.4, 8.0, 8.2, 7.8, 12.9, 13.2, 12.8, 13.1, 13.0, 12.7]
    verdict = time_verdict(ys)
    assert verdict.kind == "jump" and verdict.label == SOLID and verdict.direction == 1
    assert verdict.at == 6 and verdict.before == pytest.approx(8.05) and verdict.after == pytest.approx(12.95)
    assert verdict.before_at == (0, 1, 2, 3, 4, 5) and verdict.after_at == (6, 7, 8, 9, 10, 11)
    assert (verdict.higher, verdict.pairs, verdict.points) == (36, 36, 12)
    assert verdict.as_dict()["kind"] == "jump" and verdict.as_dict()["at"] == 6
    text = verdict.noise("week").text
    assert text == "Solid: every week since is above every week before, with a clear gap between the two levels."
    down = time_verdict(ys[::-1])
    assert down.kind == "jump" and down.direction == -1 and down.before == pytest.approx(12.95) and down.higher == 36


def test_verdict_rise_and_fall():
    ys = [10.0 + 0.5 * i + (0.2 if i % 2 else -0.2) for i in range(14)]
    up = time_verdict(ys)
    assert up.kind == "rise" and up.label == SOLID and up.direction == 1
    assert up.slope == pytest.approx(0.5, abs=0.06) and up.total == pytest.approx(up.slope * 13)
    assert up.higher == up.trend.higher and up.pairs == 91 and up.at is None and up.before is None
    assert up.noise("week").text.startswith("Solid: later weeks were higher in ")
    down = time_verdict([-y for y in ys])
    assert down.kind == "fall" and down.direction == -1 and down.slope == pytest.approx(-up.slope)
    assert down.higher == up.higher  # pairings that point the verdict's way
    assert down.noise("day").text.startswith("Solid: later days were lower in ")


def test_tie_break_keeps_the_smaller_total_miss():
    # both rules fire on both series; two flat levels fit the step, a straight line fits the ramp
    step = [1, 2, 3, 4, 11, 12, 13, 14]
    verdict = time_verdict(step)
    assert verdict.trend.label is not None and verdict.jump.label is not None
    assert verdict.jump.tested_miss == 8.0 and verdict.trend.miss == pytest.approx(10.0)  # line 0.5 + 2x
    assert verdict.kind == "jump"
    ramp = [float(i) for i in range(12)]
    verdict = time_verdict(ramp)
    assert verdict.trend.label is not None and verdict.jump.label is not None
    assert verdict.trend.miss == 0.0 and verdict.jump.tested_miss > 0
    assert verdict.kind == "rise"


def test_verdict_one_off_and_none():
    ys = [10, 11, 10, 9, 10, 11, 30, 10, 9, 10, 11, 10, 9, 10]
    verdict = time_verdict(ys)
    assert verdict.kind == "one_off" and verdict.label == LIKELY
    assert (verdict.at, verdict.value, verdict.usual, verdict.direction) == (6, 30.0, 10.0, 1)
    assert verdict.one_off.back_to_normal and len(verdict.one_offs) == 1
    assert verdict.noise("week").text == "Likely real: about 9.5 times the usual week-to-week change, in one week only."
    calm = time_verdict([10, 11, 10, 9, 10, 11, 10, 10, 9, 10, 11, 10, 9, 10])
    assert calm.kind == "none" and calm.label == NOISE and calm.at is None and calm.one_off is None
    assert calm.noise("week").text == "Could be noise: no steady rise or fall, lasting step or one-off stands out over 14 weeks."
    spiky = [10, 30, 10, 9, 10, 31, 10, 10, 9, 29, 11, 10, 9, 10, 10, 11, 10, 9, 10, 10]
    assert len(one_offs(spiky)) >= 3 and time_verdict(spiky).kind == "none"  # three spikes: no single one-off


def test_too_few_periods():
    verdict = time_verdict([1.0, 5.0, 9.0, 14.0, 20.0])
    assert verdict.kind == "none" and verdict.label == FEW and verdict.points == 5
    assert verdict.noise("week").text == "Too few weeks to say: 5 complete; a pattern needs at least 6."
    for empty in ([], [None, None], [float("nan")] * 9):
        verdict = time_verdict(empty)
        assert verdict.kind == "none" and verdict.label == FEW and verdict.points == 0 and verdict.used == ()


def test_unfinished_periods_are_left_out():
    ys = [8.1, 7.9, 8.4, 8.0, 8.2, 7.8, 8.3, 8.0, 7.9, 8.2, 8.1, 8.0, 2.0]  # the last week is half loaded
    assert time_verdict(ys).kind == "one_off"
    partial = [False] * 12 + [True]
    verdict = time_verdict(ys, partial=partial)
    assert verdict.kind == "none" and verdict.points == 12 and verdict.used == tuple(range(12))
    # thin periods can be left out by row count as well
    rows = [500] * 12 + [12]
    assert time_verdict(ys, rows=rows, min_rows=30).used == tuple(range(12))
    assert time_verdict(ys, rows=rows).points == 13  # no floor given: every period counts
    # positions always refer to the series as given
    stepped = [None, 8.1, 7.9, 8.4, 8.0, 99.0, 13.0, 13.2, 12.8, 13.1, 12.9]
    verdict = time_verdict(stepped, partial=[False] * 5 + [True] + [False] * 5)
    assert verdict.kind == "jump" and verdict.at == 6
    assert verdict.before_at == (1, 2, 3, 4) and verdict.after_at == (6, 7, 8, 9, 10)


def test_hollow_periods_rule():
    kept = [1000, 1000, 1000, 1000, 1000, 800]
    left_out = [20, 30, 25, 20, 30, 200]  # usual share about 2.4%; the last week has 20% left out
    assert hollow_periods(left_out, kept) == [False] * 5 + [True]
    assert hollow_periods([50] * 6, [450] * 6) == [False] * 6  # 10% everywhere is just how the data is
    assert hollow_periods([8, 8, 8, 8, 8, 30], [92, 92, 92, 92, 92, 270]) == [False] * 6  # 10% exactly: not over
    assert hollow_periods([], []) == [] and hollow_periods([None, 0, 5], [0, 10, 0]) == [False, False, True]


@pytest.mark.parametrize(
    "ys",
    [
        [4.0] * 6,
        [4.0] * 30,
        [0.0] * 12,
        [1e12 + i for i in range(20)],
        [1e-12 * i for i in range(20)],
        [5.0] * 8 + [5.0000001] * 8,
        [float("inf"), 1, 2, 3, 4, 5, 6, 7, None, 8, 9],
        [1, 1, 1, 1, 2, 2, 2, 2],
        list(range(400)) + [3] * 50,
    ],
)
def test_verdict_never_raises_and_never_gives_nan(ys):
    verdict = time_verdict(ys)
    assert verdict.kind in ("jump", "rise", "fall", "one_off", "none")
    for value in verdict.as_dict().values():
        assert value is None or isinstance(value, str) or math.isfinite(value)
    for part in (verdict.trend, verdict.jump):
        if part is not None:
            for name in part.__dataclass_fields__:
                value = getattr(part, name)
                assert value is None or isinstance(value, (str, bool)) or math.isfinite(value), name
    assert isinstance(verdict.noise("month").text, str) and verdict.points <= 400


def test_pure_noise_rarely_gets_any_verdict():
    for points, limit in ((8, 0.05), (12, 0.07), (26, 0.05), (52, 0.05)):
        rng = random.Random(points + 1)
        said = sum(time_verdict([rng.gauss(50, 4) for _ in range(points)]).kind != "none" for _ in range(400))
        assert said / 400 <= limit, (points, said)
