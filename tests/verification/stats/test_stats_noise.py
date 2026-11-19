"""app.stats, part 3: "Is it noise?" (design 2.8) - evidence 1 (rows), evidence 2 (periods:
sign check, period-against-period pairings, swing ratio), the label decision at every threshold,
and the plain sentence of each label."""

from __future__ import annotations

import itertools
import math
import random
import statistics

import pytest

from app.stats import (
    BIG,
    Noise,
    Pairings,
    Sums,
    chance_by_luck,
    change_gap,
    change_noise,
    could_be_noise_sentence,
    count_same_side,
    finest_grain,
    likely_sentence,
    mann_whitney,
    noise_label,
    same_side_periods,
    segment_noise,
    segment_vs_rest,
    sign_test,
    solid_sentence,
    swing_ratio,
    too_few_rows_sentence,
    usual_swing,
)
from app.stats import LIKELY, SOLID, luck_z


def pct(hits, n):
    return Sums.of(n, hits, n, hits, hits, n)


def total_of(values):
    return Sums.of(len(values), math.fsum(values), saa=math.fsum(v * v for v in values), family="sum")


# ---- evidence 1: rows -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "z, chance",
    [(0.0, 1.0), (1.0, 0.3173105078629141), (1.959963984540054, 0.05), (2.5758293035489004, 0.01), (3.2905267314919255, 0.001)],
)
def test_chance_by_luck_is_the_two_sided_normal_tail(z, chance):
    assert chance_by_luck(z) == pytest.approx(chance, rel=1e-9)
    assert chance_by_luck(-z) == pytest.approx(chance, rel=1e-9)


def test_chance_by_luck_edges():
    assert chance_by_luck(None) is None and chance_by_luck(float("nan")) is None
    assert chance_by_luck(BIG) == 0.0
    assert chance_by_luck(40.0) >= 0.0


# ---- evidence 2: the sign check -------------------------------------------------------------


@pytest.mark.parametrize(
    "k, t, expected",
    [
        (9, 10, 11 / 1024),  # the deck's "about 1 in 100"
        (6, 6, 1 / 64),
        (5, 6, 7 / 64),
        (7, 8, 9 / 256),
        (11, 12, 13 / 4096),
        (3, 3, 1 / 8),
        (0, 5, 1.0),
        (1, 1, 0.5),
    ],
)
def test_sign_test_values(k, t, expected):
    assert sign_test(k, t) == pytest.approx(expected, rel=1e-12)


@pytest.mark.parametrize("t", range(1, 11))
def test_sign_test_against_every_coin_sequence(t):
    heads = [sum(flips) for flips in itertools.product((0, 1), repeat=t)]
    for k in range(t + 1):
        assert sign_test(k, t) == pytest.approx(sum(h >= k for h in heads) / len(heads), rel=1e-12)


def test_sign_test_tails_mirror_each_other():
    for t in range(1, 40):
        for k in range(1, t + 1):
            assert sign_test(k, t) + sign_test(t - k + 1, t) == pytest.approx(1.0, abs=1e-12)


def test_sign_test_degenerate():
    assert sign_test(0, 0) == 1.0 and sign_test(5, 0) == 1.0
    assert sign_test(9, 6) == sign_test(6, 6)  # more wins than periods is read as all of them
    assert sign_test(None, None) == 1.0
    assert 0.0 < sign_test(900, 1000) < 1e-100  # big counts neither overflow nor round to nonsense


def test_sign_test_stays_quick_and_right_for_absurd_period_counts():
    # regression: a million periods used to add up a million huge whole numbers (minutes)
    assert sign_test(1, 10**6) == 1.0 and sign_test(10**6, 10**6) == 0.0
    assert sign_test(501_000, 10**6) == pytest.approx(0.0228, abs=0.0005)  # two usual wiggles above half
    # beyond 1,000 periods a normal curve stands in; it tracks the exact count closely
    for k in (760, 780, 800, 830):
        exact = sum(math.comb(1500, i) for i in range(k, 1501)) / 2**1500
        assert sign_test(k, 1500) == pytest.approx(exact, rel=0.03)
    assert sign_test(520, 1000) == pytest.approx(sum(math.comb(1000, i) for i in range(520, 1001)) / 2**1000, rel=1e-12)


def test_same_side_periods_counts_usable_periods_only():
    total = {w: pct(60, 600) for w in range(8)}  # 10% everywhere
    seg = {
        0: pct(12, 60),  # 20% vs 8.9%: same side as a positive gap
        1: pct(12, 60),
        2: pct(3, 60),  # 5% vs 10.6%: the other side
        3: pct(6, 60),  # 10% vs 10%: a tie is not the same side
        4: pct(5, 19),  # under 20 rows: not usable
        5: pct(590 * 0 + 60, 590),  # the rest has 10 rows: not usable
        # 6: no rows at all for the segment
        7: pct(12, 60),
    }
    assert same_side_periods(seg, total, +0.05) == (3, 5)
    assert same_side_periods(seg, total, -0.05) == (1, 5)
    assert same_side_periods(seg, total, 0.0) == (0, 5)  # no gap, no side
    assert same_side_periods(seg, total, +0.05, skip=[0, 7]) == (1, 3)  # unfinished periods left out
    # weeks 4 and 5 now count, and both are higher: 5/19 = 26% vs 9.5%, and 60/590 = 10.2% vs 0 of 10
    assert same_side_periods(seg, total, +0.05, min_rows=10) == (5, 7)
    assert same_side_periods(seg, total, -0.05, min_rows=10) == (1, 7)
    assert same_side_periods({}, total, 0.1) == (0, 0)
    pairs = [(seg[w], total[w] - seg[w]) for w in (0, 1, 2)]
    assert count_same_side(pairs, 1.0) == (2, 3)


def test_same_side_periods_for_a_sum_compares_per_row():
    seg = {w: total_of([30.0] * 25) for w in range(6)}
    total = {w: seg[w] + total_of([10.0] * 100) for w in range(6)}
    assert same_side_periods(seg, total, +20.0) == (6, 6)


# ---- evidence 2: period against period (Mann-Whitney) -----------------------------------------


def brute_force(xs, ys):
    """U of the B periods and its exact two-sided chance, by dealing the pooled values into
    the two sides every possible way."""
    pooled, take = list(xs) + list(ys), len(ys)

    def u_of(chosen):
        b = [pooled[i] for i in chosen]
        a = [pooled[i] for i in range(len(pooled)) if i not in chosen]
        return sum((y > x) + 0.5 * (y == x) for x in a for y in b)

    deals = [u_of(set(c)) for c in itertools.combinations(range(len(pooled)), take)]
    u = u_of(set(range(len(xs), len(pooled))))
    at_most, at_least = sum(d <= u for d in deals), sum(d >= u for d in deals)
    return u, min(1.0, 2 * min(at_most, at_least) / len(deals))


@pytest.mark.parametrize("n_a, n_b", [(3, 4), (4, 4), (2, 6), (5, 5), (6, 3), (1, 5), (7, 4)])
def test_exact_chance_matches_every_possible_deal(n_a, n_b):
    rng = random.Random(100 * n_a + n_b)
    for _ in range(12):
        shift = rng.choice([0.0, 0.8, 2.0])
        xs = [rng.gauss(0.0, 1.0) for _ in range(n_a)]
        ys = [rng.gauss(shift, 1.0) for _ in range(n_b)]
        result = mann_whitney(xs, ys)
        u, chance = brute_force(xs, ys)
        assert result.method == "exact"
        assert result.u == u
        assert result.chance == pytest.approx(chance, rel=1e-12)


@pytest.mark.parametrize("n_a, n_b", [(4, 4), (5, 4), (3, 6), (6, 6)])
def test_exact_chance_with_ties_matches_every_possible_deal(n_a, n_b):
    rng = random.Random(7 * n_a + n_b)
    for _ in range(12):
        xs = [float(rng.randrange(0, 4)) for _ in range(n_a)]  # few distinct values: many ties
        ys = [float(rng.randrange(1, 5)) for _ in range(n_b)]
        result = mann_whitney(xs, ys)
        u, chance = brute_force(xs, ys)
        assert result.u == u
        assert result.chance == pytest.approx(chance, rel=1e-12)
        assert result.higher + result.lower + result.ties == result.pairs == n_a * n_b
        assert result.u == result.higher + result.ties / 2


def test_hand_worked_pairings():
    apart = mann_whitney([1, 2, 3, 4, 5], [6, 7, 8, 9, 10])
    assert (apart.higher, apart.lower, apart.pairs, apart.direction) == (25, 0, 25, 1)
    assert apart.chance == pytest.approx(2 / 252)  # 2 of the C(10,5) deals are this lopsided
    # one B period dips into A: U_A = 2, and 4 of 252 deals give 2 or less (0: 1, 1: 1, 2: 2)
    dipped = mann_whitney([1, 2, 3, 4, 5], [3.5, 6, 7, 8, 9])
    assert (dipped.higher, dipped.lower) == (23, 2)
    assert dipped.chance == pytest.approx(8 / 252)
    down = mann_whitney([6, 7, 8, 9, 10], [1, 2, 3, 4, 5])
    assert down.direction == -1 and down.chance == pytest.approx(2 / 252)
    assert (down.won(), down.won(+1)) == (25, 0)


def test_five_a_side_is_where_likely_becomes_reachable():
    # complete separation: 4 v 4 cannot reach 0.01, 5 v 5 can; 0.001 needs 7 v 7
    assert mann_whitney(range(4), range(4, 8)).chance == pytest.approx(2 / 70)
    assert mann_whitney(range(5), range(5, 10)).chance < 0.01
    assert mann_whitney(range(6), range(6, 12)).chance > 0.001
    assert mann_whitney(range(7), range(7, 14)).chance < 0.001


def test_exact_up_to_thirteen_a_side_then_a_normal_curve():
    rng = random.Random(13)
    xs = [rng.gauss(0, 1) for _ in range(13)]
    assert mann_whitney(xs, [rng.gauss(0, 1) for _ in range(13)]).method == "exact"
    assert mann_whitney(xs, [rng.gauss(0, 1) for _ in range(14)]).method == "normal"
    assert mann_whitney(xs + [0.5], xs).method == "normal"
    assert mann_whitney(xs, xs, exact_max=5).method == "normal"


def test_normal_curve_agrees_with_the_exact_chance_at_the_switch():
    rng = random.Random(1313)
    for _ in range(40):
        shift = rng.choice([0.0, 0.5, 1.0, 1.5])
        xs = [rng.gauss(0.0, 1.0) for _ in range(13)]
        ys = [rng.gauss(shift, 1.0) for _ in range(13)]
        exact, normal = mann_whitney(xs, ys), mann_whitney(xs, ys, exact_max=0)
        assert (exact.method, normal.method) == ("exact", "normal")
        assert normal.chance == pytest.approx(exact.chance, abs=0.012)
        assert (exact.u, exact.higher, exact.direction) == (normal.u, normal.higher, normal.direction)


def every_deal_with_ties(xs, ys):
    """{U: number of deals} over every way of dealing the pooled values into the two sides,
    counted by how many of each distinct value land in B (so 15 v 16 stays cheap)."""
    pooled = sorted(xs + ys)
    values = sorted(set(pooled))
    counts = [pooled.count(v) for v in values]
    deals: dict[float, int] = {}
    for take in itertools.product(*[range(c + 1) for c in counts]):
        if sum(take) != len(ys):
            continue
        ways = math.prod(math.comb(c, k) for c, k in zip(counts, take))
        u = 0.0
        below = 0  # A values below the current one
        for c, k in zip(counts, take):
            u += k * (below + 0.5 * (c - k))
            below += c - k
        deals[u] = deals.get(u, 0) + ways
    return deals


def test_normal_curve_with_ties_uses_the_true_spread_of_u():
    # 15 v 16 periods taking only the values 0..3: every deal is counted, which gives the
    # true spread of U (smaller than the no-ties formula says) and the true two-sided chance
    xs = [0.0] * 6 + [1.0] * 5 + [2.0] * 3 + [3.0]
    ys = [0.0] * 3 + [1.0] * 4 + [2.0] * 5 + [3.0] * 4
    result = mann_whitney(xs, ys)
    assert result.method == "normal" and result.ties == 57 and result.u == 163.5
    deals = every_deal_with_ties(xs, ys)
    total = sum(deals.values())
    assert total == math.comb(31, 16)
    centre = math.fsum(u * w for u, w in deals.items()) / total
    spread = math.sqrt(math.fsum(w * (u - centre) ** 2 for u, w in deals.items()) / total)
    assert centre == pytest.approx(15 * 16 / 2, rel=1e-12)
    no_ties = math.sqrt(15 * 16 * 32 / 12)
    assert spread < 0.97 * no_ties  # the ties matter here
    # the curve the code draws: centred on n_a n_b / 2, as wide as the true spread, half a step off
    z = (abs(result.u - centre) - 0.5) / spread
    assert result.chance == pytest.approx(math.erfc(z / math.sqrt(2)), rel=1e-9)
    assert result.chance != pytest.approx(math.erfc((abs(result.u - centre) - 0.5) / no_ties / math.sqrt(2)), rel=0.05)
    # ... and it lands near the true chance (0.088), which the exact count reproduces to the last digit
    at_most = sum(w for u, w in deals.items() if u <= result.u)
    at_least = sum(w for u, w in deals.items() if u >= result.u)
    true_chance = 2 * min(at_most, at_least) / total
    assert result.chance == pytest.approx(true_chance, abs=0.012)
    assert mann_whitney(xs, ys, exact_max=16).chance == pytest.approx(true_chance, rel=1e-12)


@pytest.mark.parametrize("n_a, n_b", [(3, 4), (5, 5), (4, 6)])
def test_normal_curve_spread_matches_every_deal_on_small_tied_samples(n_a, n_b):
    rng = random.Random(11 * n_a + n_b)
    for _ in range(10):
        xs = [float(rng.randrange(0, 3)) for _ in range(n_a)]
        ys = [float(rng.randrange(0, 4)) for _ in range(n_b)]
        result = mann_whitney(xs, ys, exact_max=0)  # force the normal curve
        assert result.method == "normal"
        us = [brute_force_u(xs + ys, set(c)) for c in itertools.combinations(range(n_a + n_b), n_b)]
        spread = statistics.pstdev(us)
        shift = abs(result.u - n_a * n_b / 2)
        if spread == 0:
            assert result.chance == 1.0
            continue
        z = max(0.0, shift - 0.5) / spread
        assert result.chance == pytest.approx(math.erfc(z / math.sqrt(2)), rel=1e-9)


def brute_force_u(pooled, chosen):
    b = [pooled[i] for i in chosen]
    a = [pooled[i] for i in range(len(pooled)) if i not in chosen]
    return sum((y > x) + 0.5 * (y == x) for x in a for y in b)


def test_pairings_degenerate():
    assert mann_whitney([], [1, 2, 3]).chance == 1.0
    assert mann_whitney([1, 2], []).method == "none"
    flat = mann_whitney([5] * 6, [5] * 7)
    assert flat.chance == 1.0 and flat.direction == 0 and flat.ties == 42
    wide = mann_whitney([5] * 20, [5] * 20)  # the normal curve has no width here
    assert wide.chance == 1.0
    mixed = mann_whitney([1, None, float("nan"), 2], [3, "x", 4])  # blanks are skipped
    assert (mixed.n_a, mixed.n_b, mixed.higher) == (2, 2, 4)


# ---- evidence 2: swing ratio ----------------------------------------------------------------


def test_swing_ratio_by_hand():
    series = [10, 12, 9, 11, 10, 13, 11, 12]  # changes 2, 3, 2, 1, 3, 2, 1: the usual swing is 2
    assert usual_swing(series) == 2
    assert swing_ratio(9.0, series) == pytest.approx(4.5)
    assert swing_ratio(-9.0, series) == pytest.approx(4.5)
    assert swing_ratio(9.0, series[:7]) is None  # needs 8 periods overall
    assert swing_ratio(None, series) is None
    assert swing_ratio(0.0, [7] * 8) == 0.0
    assert swing_ratio(1.0, [7] * 8) == BIG  # a series that never moves: any change is beyond measure
    assert usual_swing([3]) is None


# ---- the label: each threshold ---------------------------------------------------------------


def test_too_few_rows_under_thirty_a_side():
    assert noise_label(29, 5000, chance=1e-9).label == "few"
    assert noise_label(5000, 29, chance=1e-9).label == "few"
    assert noise_label(30, 30, chance=1e-9).label == "solid"
    assert noise_label(12, 2300, chance=1e-9).text == "Too few rows: 12 rows vs 2,300; 30 needed on each side."
    assert noise_label(40, 40, chance=1e-9, min_rows=50).label == "few"


@pytest.mark.parametrize(
    "chance, m, label",
    [
        (0.01, 1, "solid"),
        (0.010000001, 1, "likely"),
        (0.10, 1, "likely"),
        (0.100000001, 1, "noise"),
        (0.001, 10, "solid"),  # 0.001 x 10 segments scanned = 0.01
        (0.001, 11, "likely"),
        (0.001, 100, "likely"),
        (0.001, 101, "noise"),
        (0.6, 500, "noise"),  # the product is capped at 1
    ],
)
def test_evidence_one_alone_when_there_are_no_usable_periods(chance, m, label):
    result = noise_label(400, 5000, chance=chance, m=m)
    assert result.label == label
    assert result.evidence["time_check"] == "none"
    assert result.evidence["chance_scanned"] == pytest.approx(min(1.0, chance * m))
    if label != "noise":
        assert result.text.endswith("; not checked over time.")


def test_z_and_chance_are_the_same_evidence():
    assert noise_label(400, 5000, 2.5758293035489004 + 1e-9).label == "solid"
    assert noise_label(400, 5000, 2.5758293035489004 - 1e-6).label == "likely"
    assert noise_label(400, 5000, 1.6448536269514722 + 1e-9).label == "likely"
    assert noise_label(400, 5000, 1.6448536269514722 - 1e-6).label == "noise"
    assert noise_label(400, 5000).label == "noise"  # no evidence at all


@pytest.mark.parametrize(
    "k, t, label",
    [
        (6, 6, "solid"),  # 1/64
        (5, 6, "likely"),  # 7/64 > 0.05, 5/6 >= 2/3
        (4, 6, "likely"),  # exactly 2/3
        (3, 6, "noise"),
        (7, 8, "solid"),  # 9/256
        (6, 8, "likely"),  # 37/256
        (5, 8, "noise"),  # 5/8 < 2/3
        (6, 7, "likely"),  # 8/128 = 0.0625
        (7, 7, "solid"),
        (8, 12, "likely"),  # exactly 2/3
        (7, 12, "noise"),
        (10, 12, "solid"),  # 79/4096
        (26, 40, "solid"),  # sign chance 0.04 although 26/40 is under 2/3
        (25, 40, "noise"),
    ],
)
def test_sign_check_decides_between_solid_likely_and_noise(k, t, label):
    result = noise_label(400, 5000, chance=1e-6, same_side=k, periods=t)
    assert result.label == label
    assert result.evidence["time_check"] == "periods"
    assert result.evidence["time_chance"] == pytest.approx(sign_test(k, t))


def test_sign_chance_threshold_is_inclusive():
    at = sign_test(7, 8)
    assert noise_label(400, 5000, chance=1e-6, same_side=7, periods=8, sign_chance=at).label == "solid"
    assert noise_label(400, 5000, chance=1e-6, same_side=7, periods=8, sign_chance=at * 0.999).label == "likely"


def test_the_label_is_the_weaker_of_the_two():
    strong_time = dict(same_side=12, periods=12)
    assert noise_label(400, 5000, chance=0.001, **strong_time).label == "solid"
    assert noise_label(400, 5000, chance=0.05, **strong_time).label == "likely"  # rows hold it back
    assert noise_label(400, 5000, chance=0.5, **strong_time).label == "noise"
    assert noise_label(400, 5000, chance=1e-9, same_side=6, periods=12).label == "noise"  # periods hold it back
    assert noise_label(400, 5000, chance=0.05, same_side=9, periods=12).label == "likely"
    assert noise_label(400, 5000, chance=0.05, **strong_time).evidence["limited_by"] == "rows"
    assert noise_label(400, 5000, chance=1e-9, same_side=9, periods=12).evidence["limited_by"] == "time"
    assert noise_label(400, 5000, chance=0.05, same_side=9, periods=12).evidence["limited_by"] == "both"
    assert noise_label(400, 5000, chance=0.001, **strong_time).evidence["limited_by"] is None


def test_under_six_periods_evidence_one_decides_unless_the_periods_disagree():
    few = lambda k, t, chance=1e-6: noise_label(400, 5000, chance=chance, same_side=k, periods=t)  # noqa: E731
    assert few(3, 3).label == "solid"  # the spec's own example: worse in 3 of 3 weeks
    assert few(2, 3).label == "solid"  # 2/3 of the periods
    assert few(1, 3).label == "likely"  # held at Likely: the gap sat in one period
    assert few(3, 5).label == "likely"
    assert few(4, 5).label == "solid"
    assert few(5, 5, chance=0.05).label == "likely"  # evidence 1 is only Likely
    assert few(5, 5, chance=0.5).label == "noise"
    assert few(3, 3).evidence["time_check"] == "few_periods"
    assert few(1, 1).evidence["time_check"] == "none"  # one period is no check at all
    assert few(1, 1).label == "solid"
    assert few(6, 6).evidence["time_check"] == "periods"


def result_with(chance, agrees=True, **kw):
    pairings = Pairings(n_a=6, n_b=6, higher=30, lower=6, ties=0, pairs=36, u=30.0, chance=chance, method="exact", direction=1)
    return noise_label(400, 5000, chance=1e-6, pairings=pairings, agrees=agrees, **kw)


@pytest.mark.parametrize(
    "chance, label",
    [(0.001, "solid"), (0.0010001, "likely"), (0.01, "likely"), (0.010001, "noise"), (0.5, "noise")],
)
def test_pairings_thresholds(chance, label):
    result = result_with(chance)
    assert result.label == label
    assert result.evidence["time_check"] == "pairings"
    assert (result.evidence["pairings_won"], result.evidence["pairings"]) == (30, 36)


def test_pairings_leaning_the_other_way_do_not_support_the_change():
    result = result_with(0.0001, agrees=False)
    assert result.label == "noise"
    assert "lean the other way" in result.text
    assert result.evidence["pairings_won"] == 6


@pytest.mark.parametrize("ratio, label", [(4.0, "likely"), (3.999, "noise"), (40.0, "likely"), (BIG, "likely"), (0.0, "noise")])
def test_swing_ratio_never_exceeds_likely(ratio, label):
    result = noise_label(400, 5000, chance=1e-12, swing=ratio)
    assert result.label == label
    assert result.evidence["time_check"] == "swing"


def test_swing_with_weak_rows_is_noise():
    assert noise_label(400, 5000, chance=0.2, swing=9.0).label == "noise"
    assert noise_label(400, 5000, chance=0.05, swing=9.0).label == "likely"


def test_thresholds_can_be_overridden_by_the_caller():
    assert noise_label(400, 5000, chance=0.02).label == "likely"
    assert noise_label(400, 5000, chance=0.02, solid=0.05).label == "solid"
    assert noise_label(400, 5000, chance=0.2, likely=0.25).label == "likely"
    assert noise_label(400, 5000, chance=1e-6, same_side=5, periods=5, min_periods=5).label == "solid"
    assert noise_label(400, 5000, chance=1e-6, swing=3.0, swing_likely=3.0).label == "likely"
    assert result_with(0.004, pairings_solid=0.005).label == "solid"


# ---- the sentences ---------------------------------------------------------------------------


def test_the_spec_example_sentence():
    seg = pct(630, 1334)
    total = seg + pct(1365, 22159)
    gap = segment_vs_rest(seg, total)
    result = segment_noise(gap, m=40, same_side=3, periods=3, grain="week", word="worse")
    assert result.label == "solid"
    assert result.text == "Solid: 1,334 rows vs 22,159; worse in 3 of 3 weeks."
    assert result.name == "Solid"
    assert result.as_dict()["label"] == "solid"
    assert set(result.as_dict()) == {"label", "text", "evidence"}
    assert result.evidence["rows"] == 1334 and result.evidence["rows_rest"] == 22159
    assert result.evidence["scanned"] == 40


def test_label_sentences_follow_the_design_templates():
    assert solid_sentence(1334, 22159, 11, 12) == "Solid: 1,334 rows vs 22,159; worse in 11 of 12 weeks."
    assert solid_sentence("1,334", "22,159", 3, 3, grain="day", word="better") == "Solid: 1,334 rows vs 22,159; better in 3 of 3 days."
    assert solid_sentence(1334, 22159) == "Solid: 1,334 rows vs 22,159; not checked over time."
    assert likely_sentence(4, 6) == "Likely real: clear gap, but held in only 4 of 6 weeks."
    assert could_be_noise_sentence(85, "-1.2", "+4.0 points") == (
        "Could be noise: 85 rows; likely range -1.2 to +4.0 points."
    )
    assert could_be_noise_sentence(85) == "Could be noise: 85 rows."
    assert too_few_rows_sentence(12, 2300) == "Too few rows: 12 rows vs 2,300; 30 needed on each side."


def test_each_label_reads_as_a_plain_sentence():
    said = lambda **kw: noise_label(85, 2100, **kw).text  # noqa: E731
    assert said(chance=1e-6, same_side=11, periods=12) == "Solid: 85 rows vs 2,100; worse in 11 of 12 weeks."
    assert said(chance=1e-6, same_side=9, periods=12) == "Likely real: clear gap, but held in only 9 of 12 weeks."
    assert said(chance=1e-6, same_side=1, periods=3) == "Likely real: clear gap, but held in only 1 of 3 weeks."
    assert said(chance=0.05, same_side=12, periods=12, word="better", grain="month") == (
        "Likely real: better in 12 of 12 months, but the gap is modest for 85 rows vs 2,100."
    )
    assert said(chance=0.05, same_side=9, periods=12) == "Likely real: 85 rows vs 2,100; worse in 9 of 12 weeks."
    assert said(chance=0.05) == "Likely real: 85 rows vs 2,100; not checked over time."
    assert said(chance=0.4, lo="-1.2", hi="+4.0 points") == (
        "Could be noise: 85 rows; likely range -1.2 to +4.0 points."
    )
    assert said(chance=0.4, same_side=12, periods=12) == "Could be noise: 85 rows."
    assert said(chance=0.02, m=30, lo="1%", hi="9%") == (
        "Could be noise: 30 segments scanned; likely range 1% to 9%."
    )
    assert said(chance=1e-6, same_side=5, periods=8) == "Could be noise: clear gap overall, but worse in only 5 of 8 weeks."
    assert said(chance=1e-6, swing=6.3) == (
        "Likely real: clear gap, 6.3 times the usual week-to-week swing, but too few weeks to check further."
    )
    assert said(chance=1e-6, swing=2.0) == "Could be noise: the change is only 2 times the usual week-to-week swing."
    assert said() == "Could be noise: the gap could not be measured against luck."


def test_pairings_sentences():
    full = Pairings(5, 5, 25, 0, 0, 25, 25.0, 2 / 252, "exact", 1)
    part = Pairings(8, 8, 60, 4, 0, 64, 60.0, 0.0006, "exact", 1)
    weak = Pairings(8, 8, 50, 14, 0, 64, 50.0, 0.004, "exact", 1)
    said = lambda p, **kw: noise_label(9280, 14213, chance=1e-9, pairings=p, word="higher", **kw).text  # noqa: E731
    assert said(part) == "Solid: 9,280 rows vs 14,213; higher in 60 of 64 week-to-week pairings."
    assert said(full) == "Likely real: clear gap, higher in 25 of 25 week-to-week pairings, but too few weeks to be sure."
    assert said(weak) == "Likely real: clear gap, but held in only 50 of 64 week-to-week pairings."
    assert said(part, grain="day") == "Solid: 9,280 rows vs 14,213; higher in 60 of 64 day-to-day pairings."


def test_why_lines_explain_both_pieces_of_evidence():
    result = noise_label(1334, 22159, chance=1e-9, m=40, same_side=7, periods=8)
    rows, time = result.why
    assert rows == (
        "1,334 rows vs 22,159: by luck less than 1 time in a million (40 segments scanned)."
    )
    assert time == "Over time: worse in 7 of 8 weeks; by luck about 1 time in 30."
    alone = noise_label(1334, 22159, chance=0.004)
    assert alone.why == (
        "1,334 rows vs 22,159: by luck about 1 time in 200.",
        "Not checked over time.",
    )
    assert noise_label(3, 9, chance=0.004).why[0].startswith("Only 3 rows vs 9:")
    assert isinstance(result, Noise) and result.as_dict()["evidence"]["why"] == list(result.why)


# ---- A vs B ---------------------------------------------------------------------------------


def test_change_gap_for_a_rate():
    a, b = pct(100, 1000), pct(180, 1200)
    change = change_gap(a, b)
    se = math.sqrt(0.1 * 0.9 / 999 + 0.15 * 0.85 / 1199)
    assert (change.a_value, change.b_value) == (pytest.approx(0.10), pytest.approx(0.15))
    assert change.delta == pytest.approx(0.05)
    assert change.relative == pytest.approx(0.5)
    assert change.se == pytest.approx(se, rel=1e-12)
    assert change.z == pytest.approx(0.05 / se, rel=1e-12)
    assert (change.lo, change.hi) == (pytest.approx(0.05 - 2 * se), pytest.approx(0.05 + 2 * se))
    assert change_gap(a, b, per_a=5, per_b=3).delta == pytest.approx(0.05)  # rates ignore period lengths


def test_change_gap_for_a_sum_uses_the_sums_of_squares():
    a, b = total_of([10.0, 20.0, 30.0]), total_of([40.0, 50.0])
    change = change_gap(a, b)
    assert (change.a_value, change.b_value, change.delta) == (60.0, 90.0, 30.0)
    assert change.se == pytest.approx(math.sqrt(1400 + 4100))  # z = delta / sqrt(saa_A + saa_B)
    assert change.z == pytest.approx(30 / math.sqrt(5500))
    weekly = change_gap(a, b, per_a=2, per_b=1)  # A covers two weeks, B one
    assert (weekly.a_value, weekly.b_value, weekly.delta) == (30.0, 90.0, 60.0)
    assert weekly.se == pytest.approx(math.sqrt(1400 / 4 + 4100))


def test_sum_change_beyond_two_se_happens_about_one_time_in_twenty_when_nothing_changed():
    # each side: a random number of rows (about 200) with random sizes; same process both sides
    rng = random.Random(606)
    beyond, squares = 0, []
    for _ in range(500):
        sides = []
        for _ in range(2):
            rows = rng.binomialvariate(20000, 0.01)
            sides.append(total_of([rng.lognormvariate(2.0, 0.6) for _ in range(rows)]))
        z = change_gap(*sides).z
        beyond += z > 1.96
        squares.append(z * z)
    assert 0.025 <= beyond / 500 <= 0.08
    assert statistics.fmean(squares) == pytest.approx(1.0, abs=0.2)


def test_change_noise_picks_the_right_second_evidence():
    a, b = pct(1000, 15000), pct(1100, 9000)
    before, after = [0.066, 0.064, 0.068, 0.065, 0.067, 0.063], [0.12, 0.125, 0.119, 0.13, 0.121]
    paired = change_noise(a, b, a_periods=before, b_periods=after, better="lower")
    assert paired.evidence["time_check"] == "pairings"
    assert (paired.evidence["pairings_won"], paired.evidence["pairings"]) == (30, 30)
    assert paired.label == "likely"  # 6 v 5 complete separation: 2/462 = 0.0043, short of 0.001
    assert paired.text == "Likely real: clear gap, worse in 30 of 30 week-to-week pairings, but too few weeks to be sure."

    short = change_noise(a, b, a_periods=before[:5], b_periods=after[:3], better="lower")
    assert short.evidence["time_check"] == "swing"  # under 5 a side, 8 overall
    assert short.label == "likely"
    assert short.evidence["swing"] == pytest.approx(abs(b.value() - a.value()) / usual_swing(before[:5] + after[:3]))

    bare = change_noise(a, b, a_periods=before[:4], b_periods=after[:3])
    assert bare.evidence["time_check"] == "none"  # 7 periods overall: evidence 1 alone
    assert bare.label == "solid"
    assert bare.text == "Solid: 9,000 rows vs 15,000; not checked over time."
    assert change_noise(a, b).label == "solid"

    long_run = change_noise(
        a, b, a_periods=[0.066, 0.064, 0.068, 0.065, 0.067, 0.063, 0.0655], b_periods=[0.12, 0.125, 0.119, 0.13, 0.121, 0.122, 0.118]
    )
    assert long_run.label == "solid"  # 7 v 7 apart: 2/3432
    assert long_run.text == "Solid: 9,000 rows vs 15,000; higher in 49 of 49 week-to-week pairings."


def test_change_noise_notices_periods_leaning_against_the_overall_change():
    # overall the rate rises, but period by period B sits lower: the mix of periods did it
    a, b = pct(1000, 15000), pct(1100, 9000)
    result = change_noise(a, b, a_periods=[0.2, 0.21, 0.22, 0.23, 0.24], b_periods=[0.1, 0.11, 0.12, 0.13, 0.14])
    assert result.label == "noise"
    assert result.evidence["time_says"] == "noise"


def test_change_noise_for_a_sum_sets_the_typical_period_against_the_usual_swing():
    a = total_of([100.0] * 50)
    b = total_of([100.0] * 80)
    result = change_noise(a, b, a_periods=[1000, 1040, 980, 1010, 990], b_periods=[1600, 1640, 1560], grain="week")
    assert result.evidence["time_check"] == "swing"
    # typical period: 1004 before, 1600 after; usual week-to-week swing = median |change|
    swing = usual_swing([1000, 1040, 980, 1010, 990, 1600, 1640, 1560])
    assert result.evidence["swing"] == pytest.approx((1600 - 1004) / swing)


def test_change_between_different_families_is_blank_not_a_crash():
    result = change_noise(pct(10, 100), total_of([1.0] * 100))
    assert result.label == "noise"
    assert change_gap(pct(10, 100), total_of([1.0] * 100)).delta is None


def test_finest_grain_with_thirty_rows_in_every_period():
    rows = {"day": [40, 12, 55, 60], "week": [167, 300], "month": [467]}
    assert finest_grain(rows) == "week"
    assert finest_grain({"day": [31, 30, 45], "week": [106]}) == "day"
    assert finest_grain({"day": [3, 4], "week": [7]}) is None
    assert finest_grain({"day": [], "month": [900]}) == "month"
    assert finest_grain(rows, min_rows=10) == "day"


# ---- evidence 1 on the cautious reading: pure noise must not be called Solid ------------------


def avg(values):
    return Sums.of(len(values), math.fsum(values), len(values), math.fsum(v * v for v in values), math.fsum(values), len(values))


def test_luck_z_by_hand():
    seg, rest = pct(1, 100), pct(540, 5900)  # 1% against 9.2% elsewhere
    gap = segment_vs_rest(seg, seg + rest)
    width = 540 / 5900 - 0.01
    # the design's z lets each side bring its own spread: 1 late of 100 looks very steady
    own = math.sqrt(0.01 * 0.99 / 99 + (540 / 5900) * (1 - 540 / 5900) / 5899)
    assert gap.z == pytest.approx(width / own, rel=1e-9)  # 7.6
    # under luck alone every row shares the overall rate, 541 of 6,000
    p = 541 / 6000
    shared = math.sqrt(p * (1 - p) * 6000 / 5999 * (1 / 100 + 1 / 5900))
    assert luck_z(seg, rest) == pytest.approx(width / shared, rel=1e-9)  # 2.8
    assert gap.z_luck == luck_z(seg, rest) < gap.z
    assert gap.se == pytest.approx(own, rel=1e-9)  # the gap's own uncertainty, range and score are untouched


def test_luck_z_for_an_average_is_the_shared_spread_form():
    rng = random.Random(4)
    xs = [rng.gauss(50, 2) for _ in range(40)]  # a tight segment
    ys = [rng.gauss(51, 12) for _ in range(900)]  # a wide rest
    width = abs(statistics.fmean(xs) - statistics.fmean(ys))
    spread = statistics.variance(xs + ys, xbar=statistics.fmean(xs + ys))
    shared = math.sqrt(spread * (1 / 40 + 1 / 900))
    own = math.sqrt(statistics.variance(xs) / 40 + statistics.variance(ys) / 900)
    assert luck_z(avg(xs), avg(ys)) == pytest.approx(min(width / own, width / shared), rel=1e-9)
    assert width / shared < width / own  # the tight segment is not allowed to vouch for itself
    # the other way round - a noisy segment against a tight rest - the design's z is the cautious one
    noisy = [rng.gauss(53, 12) for _ in range(40)]
    tight = [rng.gauss(50, 2) for _ in range(900)]
    gap = segment_vs_rest(avg(noisy), avg(noisy) + avg(tight))
    assert gap.z_luck == gap.z == pytest.approx(luck_z(avg(noisy), avg(tight)), rel=1e-12)


def test_a_segment_that_runs_worse_keeps_the_design_z():
    seg, rest = pct(630, 1334), pct(1365, 22159)  # the sample case: 47% late against 6%
    gap = segment_vs_rest(seg, seg + rest)
    assert gap.z_luck == gap.z == pytest.approx(29.83, abs=0.01)
    label = segment_noise(gap, better="lower", m=40, same_side=3, periods=3)
    assert label.text == "Solid: 1,334 rows vs 22,159; worse in 3 of 3 weeks."


def test_the_side_word_follows_the_gap():
    # regression: the word used to be "worse" whatever the direction, so a bright spot read as a problem
    low = segment_vs_rest(pct(20, 1000), pct(20, 1000) + pct(900, 9000))  # 2% against 10%
    high = segment_vs_rest(pct(300, 1000), pct(300, 1000) + pct(900, 9000))
    assert segment_noise(low, same_side=11, periods=12).text == "Solid: 1,000 rows vs 9,000; lower in 11 of 12 weeks."
    assert segment_noise(high, same_side=11, periods=12).text == "Solid: 1,000 rows vs 9,000; higher in 11 of 12 weeks."
    assert segment_noise(low, better="lower", same_side=11, periods=12).text.endswith("better in 11 of 12 weeks.")
    assert segment_noise(low, better="higher", same_side=11, periods=12).text.endswith("worse in 11 of 12 weeks.")
    assert segment_noise(high, better="lower", word="later", same_side=11, periods=12).text.endswith("later in 11 of 12 weeks.")


def test_none_at_all_among_many_rows_is_still_solid():
    seg, rest = pct(0, 2000), pct(2380, 238000)  # no late shipment in 2,000 where 1 in 100 is usual
    gap = segment_vs_rest(seg, seg + rest)
    assert gap.z_luck == pytest.approx(4.49, abs=0.01)
    assert segment_noise(gap, m=120).label == SOLID
    lucky = segment_vs_rest(pct(7, 2000), pct(7, 2000) + rest)  # 7 where 20 are expected: 1 table in 10 has one
    assert lucky.z > 4.8 and segment_noise(lucky, m=120).label == "noise"


@pytest.mark.parametrize("segments, rows, rate", [(60, 100, 0.09), (40, 500, 0.01), (40, 300, 0.95)])
def test_pure_noise_with_low_counts_is_not_called_solid(segments, rows, rate):
    # regression: with each side's own spread, a segment that came out low by luck looked far
    # steadier than it was, and 1 to 6 in 10 pure-noise tables had a "Solid" segment
    rng = random.Random(segments * rows)
    tables = 150
    solid = likely = by_own_spread = 0
    for _ in range(tables):
        groups = [pct(rng.binomialvariate(rows, rate), rows) for _ in range(segments)]
        total = Sums.total(groups)
        gaps = [segment_vs_rest(g, total) for g in groups]
        labels = {segment_noise(gap, m=segments).label for gap in gaps}
        solid += SOLID in labels
        likely += bool(labels & {SOLID, LIKELY})
        by_own_spread += any(chance_by_luck(gap.z) * segments <= 0.01 for gap in gaps)
    assert solid / tables <= 0.02  # the label's own bar: 1 table in 100
    assert likely / tables <= 0.10
    assert by_own_spread / tables >= 0.10  # what the design's z alone would have said


def test_pure_noise_in_a_skewed_average_is_not_called_solid():
    rng = random.Random(77)
    tables = 60
    solid = by_own_spread = 0
    for _ in range(tables):
        groups = [avg([rng.lognormvariate(3.0, 1.2) for _ in range(150)]) for _ in range(40)]
        total = Sums.total(groups)
        gaps = [segment_vs_rest(g, total) for g in groups]
        solid += any(segment_noise(gap, m=40).label == SOLID for gap in gaps)
        by_own_spread += any(chance_by_luck(gap.z) * 40 <= 0.01 for gap in gaps)
    assert solid / tables <= 0.02 and by_own_spread / tables >= 0.05


def test_a_real_gap_on_the_worse_side_loses_no_power():
    rng = random.Random(12)
    found = same = 0
    for _ in range(200):
        groups = [pct(rng.binomialvariate(750, 0.09 + (0.06 if i == 0 else 0.0)), 750) for i in range(40)]
        gap = segment_vs_rest(groups[0], Sums.total(groups))
        found += segment_noise(gap, m=40).label == SOLID
        same += gap.z_luck == gap.z
    assert same == 200 and found / 200 >= 0.75


def test_the_cautious_reading_can_be_switched_off(monkeypatch):
    from app import stats

    seg, rest = pct(1, 100), pct(540, 5900)
    assert segment_noise(segment_vs_rest(seg, seg + rest), m=120).label == "noise"
    monkeypatch.setattr(stats, "CAUTIOUS_Z", False)  # the design's raw z everywhere
    gap = segment_vs_rest(seg, seg + rest)
    assert gap.z_luck == gap.z == luck_z(seg, rest) and segment_noise(gap, m=120).label == SOLID
    assert change_gap(rest, seg).z_luck == change_gap(rest, seg).z


def test_change_noise_uses_the_cautious_reading_for_rates():
    a, b = pct(540, 5900), pct(1, 100)  # B came out at 1 of 100
    change = change_gap(a, b)
    assert change.z_luck == pytest.approx(luck_z(b, a)) and change.z_luck < change.z
    assert change_noise(a, b, m=120).label == "noise" and noise_label(100, 5900, change.z, m=120).label == SOLID
    totals = change_gap(total_of([5.0] * 40), total_of([9.0] * 50))
    assert totals.z_luck == totals.z  # sums keep the design's z = change / sqrt(sum a^2 + sum a^2)
