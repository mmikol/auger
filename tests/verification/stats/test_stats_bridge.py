"""app.stats, parts 4 and 5: A vs B (design 2.5) - additive contributions, the exact mix /
like-for-like bridge with new and gone segments, the volume / mix / like-for-like split of a
total, largest-remainder rounding - and the like-for-like guard (design 2.6)."""

from __future__ import annotations

import math
import random

import pytest

from app.stats import (
    CANNOT,
    HOLDS,
    MOSTLY_MIX,
    PARTLY,
    REVERSES,
    Sums,
    bridge,
    combine_guards,
    comparable_share,
    contributions,
    hidden_offset,
    like_for_like_guard,
    round_bridge,
    round_to_total,
)


def pct(hits, n):
    return Sums.of(n, hits, n, hits, hits, n)


def rate(top, bottom, n=None):
    """A rate group with a given top and bottom part (spread left at zero: values only)."""
    return Sums.of(bottom if n is None else n, top, bottom, 0.0, 0.0, 0.0)


def total_of(values):
    return Sums.of(len(values), math.fsum(values), saa=math.fsum(v * v for v in values), family="sum")


def finite(x):
    return x is None or (isinstance(x, (int, float)) and math.isfinite(x))


def random_sides(rng, segments, *, new=0, gone=0, strays=False):
    """Random (A, B) maps of rate Sums; `new` segments exist only in B, `gone` only in A."""
    a, b = {}, {}
    for i in range(segments):
        key = f"s{i}"
        bottom_a, bottom_b = rng.uniform(1, 500), rng.uniform(1, 500)
        in_a, in_b = i >= new, i < segments - gone
        if in_a:
            a[key] = rate(bottom_a * rng.uniform(-0.5, 2.0), bottom_a)
        if in_b:
            b[key] = rate(bottom_b * rng.uniform(-0.5, 2.0), bottom_b)
    if strays:  # a top part with nothing underneath it, and a segment with no volume at all
        a["stray"] = rate(rng.uniform(1, 9), 0.0, n=3)
        b["stray"] = rate(rng.uniform(1, 9), 0.0, n=2)
        a["empty"] = rate(0.0, 0.0, n=0)
    return a, b


# ---- the bridge is exact --------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(40))
def test_like_for_like_plus_mix_is_the_change_exactly(seed):
    rng = random.Random(seed)
    segments = rng.randrange(1, 12)
    new = rng.randrange(0, 1 + segments // 3)
    gone = rng.randrange(0, 1 + segments // 3)
    a, b = random_sides(rng, segments, new=new, gone=gone, strays=seed % 4 == 0)
    result = bridge(a, b)
    assert result.ok
    top_a, top_b = math.fsum(s.sa for s in a.values()), math.fsum(s.sa for s in b.values())
    base_a, base_b = math.fsum(s.sb for s in a.values()), math.fsum(s.sb for s in b.values())
    change = top_b / base_b - top_a / base_a
    assert result.delta == pytest.approx(change, abs=1e-12)
    assert result.like_for_like + result.mix == pytest.approx(change, abs=1e-9)  # nothing left over
    assert math.fsum(s.contribution for s in result.segments) == pytest.approx(change, abs=1e-9)
    for part in result.segments:
        assert part.contribution == pytest.approx(part.like_for_like + part.mix, abs=1e-12)
    # the split of the total: volume + mix + like-for-like = N_B - N_A, in the total's units
    assert result.top_delta == pytest.approx(top_b - top_a, abs=1e-9 * (abs(top_a) + abs(top_b)))
    whole = result.volume + result.top_mix + result.top_like_for_like
    assert whole == pytest.approx(top_b - top_a, abs=1e-9 * (abs(top_a) + abs(top_b) + 1))
    assert math.fsum(s.top_delta for s in result.segments) == pytest.approx(top_b - top_a, abs=1e-9 * (abs(top_a) + abs(top_b) + 1))


@pytest.mark.parametrize("seed", range(12))
def test_each_part_follows_the_design_formulas(seed):
    rng = random.Random(1000 + seed)
    a, b = random_sides(rng, 6, new=1, gone=2)
    result = bridge(a, b)
    base_a, base_b = math.fsum(s.sb for s in a.values()), math.fsum(s.sb for s in b.values())
    overall_a = math.fsum(s.sa for s in a.values()) / base_a
    overall_b = math.fsum(s.sa for s in b.values()) / base_b
    middle = 0.5 * (overall_a + overall_b)
    seen = {part.key: part for part in result.segments}
    assert set(seen) == set(a) | set(b)
    for key, part in seen.items():
        w_a = a[key].sb / base_a if key in a else 0.0
        w_b = b[key].sb / base_b if key in b else 0.0
        r_a = a[key].sa / a[key].sb if key in a else None
        r_b = b[key].sa / b[key].sb if key in b else None
        assert part.a_share == pytest.approx(w_a, abs=1e-12) and part.b_share == pytest.approx(w_b, abs=1e-12)
        if r_a is None:  # new: r_sA := r_sB, so everything it does is mix
            assert part.tag == "new" and part.like_for_like == 0.0 and part.delta is None
            assert part.a_value is None and part.b_value == pytest.approx(r_b)
            assert part.mix == pytest.approx(w_b * (r_b - middle), abs=1e-12)
        elif r_b is None:  # gone: mirrored
            assert part.tag == "gone" and part.like_for_like == 0.0 and part.delta is None
            assert part.b_value is None and part.a_value == pytest.approx(r_a)
            assert part.mix == pytest.approx(-w_a * (r_a - middle), abs=1e-12)
        else:
            assert part.tag is None and part.delta == pytest.approx(r_b - r_a, abs=1e-12)
            assert part.like_for_like == pytest.approx(0.5 * (w_a + w_b) * (r_b - r_a), abs=1e-12)
            assert part.mix == pytest.approx((w_b - w_a) * (0.5 * (r_a + r_b) - middle), abs=1e-12)


def test_pure_mix_by_hand():
    # nothing changes inside a segment; work moves toward the segment that runs higher
    a = {"X": pct(10, 100), "Y": pct(30, 100)}  # 10% and 30%, half each: 20% overall
    b = {"X": pct(5, 50), "Y": pct(45, 150)}  # same rates, a quarter and three quarters: 25%
    result = bridge(a, b)
    assert (result.a_value, result.b_value) == (pytest.approx(0.20), pytest.approx(0.25))
    assert result.like_for_like == pytest.approx(0.0, abs=1e-15)
    assert result.mix == pytest.approx(0.05, abs=1e-15)
    x, y = result.segments
    assert x.mix == pytest.approx((0.25 - 0.5) * (0.10 - 0.225))  # 0.03125: less of the low segment
    assert y.mix == pytest.approx((0.75 - 0.5) * (0.30 - 0.225))  # 0.01875: more of the high one
    assert result.as_dict() == {
        "delta": pytest.approx(0.05),
        "like_for_like": pytest.approx(0.0, abs=1e-15),
        "mix": pytest.approx(0.05),
        "volume": None,
    }


def test_pure_like_for_like_by_hand():
    a = {"X": pct(10, 100), "Y": pct(30, 300)}
    b = {"X": pct(30, 200), "Y": pct(120, 600)}  # same shares (1/4, 3/4); 10% -> 15% and 10% -> 20%
    result = bridge(a, b)
    assert result.mix == pytest.approx(0.0, abs=1e-15)
    assert result.like_for_like == pytest.approx(0.25 * 0.05 + 0.75 * 0.10)
    assert result.delta == pytest.approx(0.0875)
    assert [s.as_dict()["tag"] for s in result.segments] == [None, None]


def test_every_segment_improves_yet_the_overall_gets_worse():
    # the textbook reversal: both lanes run better in B, but B does far more of the hard lane
    a = {"easy": pct(80, 800), "hard": pct(80, 200)}  # 10% and 40%: 16% overall
    b = {"easy": pct(16, 200), "hard": pct(280, 800)}  # 8% and 35%: 29.6% overall
    result = bridge(a, b)
    assert result.delta == pytest.approx(0.136)
    assert result.like_for_like == pytest.approx(0.5 * (0.8 + 0.2) * -0.02 + 0.5 * (0.2 + 0.8) * -0.05)  # -0.035
    assert result.mix == pytest.approx(0.136 + 0.035)
    assert all(s.delta < 0 for s in result.segments)


def test_new_and_gone_segments_by_hand():
    a = {"old": pct(20, 100), "stays": pct(10, 100)}  # 15% overall
    b = {"stays": pct(10, 100), "fresh": pct(30, 100)}  # 20% overall
    result = bridge(a, b)
    parts = {s.key: s for s in result.segments}
    middle = 0.175
    assert parts["old"].tag == "gone" and parts["fresh"].tag == "new" and parts["stays"].tag is None
    assert parts["old"].mix == pytest.approx(-0.5 * (0.20 - middle))
    assert parts["fresh"].mix == pytest.approx(0.5 * (0.30 - middle))
    assert parts["stays"].like_for_like == 0.0 and parts["stays"].mix == pytest.approx(0.0, abs=1e-15)
    assert result.like_for_like == 0.0
    assert result.mix == pytest.approx(0.05) and result.delta == pytest.approx(0.05)
    assert [s.key for s in result.segments] == ["old", "stays", "fresh"]  # A's order, then B's newcomers


def test_a_single_segment_is_all_like_for_like():
    result = bridge({"only": pct(10, 100)}, {"only": pct(45, 300)})
    assert result.like_for_like == pytest.approx(0.05) and result.mix == pytest.approx(0.0, abs=1e-15)
    assert result.segments[0].a_share == 1.0 and result.segments[0].b_share == 1.0


def test_negative_values_and_large_sums_stay_exact():
    rng = random.Random(77)
    a = {i: rate(rng.uniform(-1e12, 1e12), rng.uniform(1e9, 1e12)) for i in range(8)}
    b = {i: rate(rng.uniform(-1e12, 1e12), rng.uniform(1e9, 1e12)) for i in range(1, 10)}
    result = bridge(a, b)
    assert result.like_for_like + result.mix == pytest.approx(result.delta, abs=1e-9)
    scale = abs(result.top_a) + abs(result.top_b)
    assert result.volume + result.top_mix + result.top_like_for_like == pytest.approx(result.top_delta, abs=1e-9 * scale)


# ---- a total with a rate behind it ----------------------------------------------------------


def test_total_splits_into_volume_mix_and_like_for_like_by_hand():
    # cost = shipments x cost per shipment: 100 shipments at 10 -> 150 shipments at 12
    a = {"all": total_of([10.0] * 100)}
    b = {"all": total_of([12.0] * 150)}
    result = bridge(a, b)
    assert result.family == "sum"
    assert (result.top_a, result.top_b, result.top_delta) == (1000.0, 1800.0, 800.0)
    assert (result.base_a, result.base_b) == (100.0, 150.0)
    assert result.volume == pytest.approx(11.0 * 50)  # mid rate x extra shipments
    assert result.top_like_for_like == pytest.approx(125 * 2.0)  # mid volume x extra cost each
    assert result.top_mix == pytest.approx(0.0, abs=1e-9)
    assert result.as_dict() == {
        "delta": 800.0,
        "like_for_like": pytest.approx(250.0),
        "mix": pytest.approx(0.0, abs=1e-9),
        "volume": pytest.approx(550.0),
    }
    assert result.segments[0].as_dict(additive=True)["contribution"] == 800.0


@pytest.mark.parametrize("seed", range(10))
def test_total_split_is_exact_for_sums_on_random_data(seed):
    rng = random.Random(500 + seed)
    a = {k: total_of([rng.uniform(-5, 60) for _ in range(rng.randrange(1, 40))]) for k in "abcde"}
    b = {k: total_of([rng.uniform(-5, 60) for _ in range(rng.randrange(1, 40))]) for k in "cdefg"}
    result = bridge(a, b)
    change = sum(s.sa for s in b.values()) - sum(s.sa for s in a.values())
    assert result.top_delta == pytest.approx(change, abs=1e-9)
    assert result.volume + result.top_mix + result.top_like_for_like == pytest.approx(change, abs=1e-9)
    assert result.base_a == sum(s.n for s in a.values()) and result.base_b == sum(s.n for s in b.values())
    assert {s.key: s.tag for s in result.segments} == {"a": "gone", "b": "gone", "c": None, "d": None, "e": None, "f": "new", "g": "new"}


def test_sides_of_different_length_are_put_on_the_same_footing():
    # A covers 4 weeks, B covers 2: totals per week, the rate itself untouched
    a = {"x": total_of([10.0] * 80), "y": total_of([20.0] * 40)}
    b = {"x": total_of([10.0] * 50), "y": total_of([20.0] * 30)}
    result = bridge(a, b, per_a=4, per_b=2)
    assert (result.top_a, result.top_b) == (pytest.approx(400.0), pytest.approx(550.0))
    assert (result.base_a, result.base_b) == (pytest.approx(30.0), pytest.approx(40.0))
    assert result.volume + result.top_mix + result.top_like_for_like == pytest.approx(150.0, abs=1e-9)
    assert result.like_for_like + result.mix == pytest.approx(result.delta, abs=1e-12)
    assert sum(s.top_delta for s in result.segments) == pytest.approx(150.0)


# ---- degenerate bridges ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "a, b",
    [
        ({}, {}),
        ({"x": pct(1, 10)}, {}),
        ({}, {"x": pct(1, 10)}),
        ({"x": pct(0, 0)}, {"x": pct(0, 0)}),
        ({"x": rate(5.0, 0.0)}, {"x": rate(7.0, 0.0)}),  # zero denominators on both sides
        ({"x": Sums.of(1, float("nan"), 1)}, {"x": pct(1, 10)}),
        ({"x": total_of([])}, {"x": total_of([1.0])}),
    ],
)
def test_bridge_with_nothing_underneath_is_blank_not_a_crash(a, b):
    result = bridge(a, b)
    assert not result.ok and result.delta is None and result.segments == ()
    assert result.like_for_like == 0.0 and result.mix == 0.0 and result.volume is None
    for field in ("a_value", "b_value", "top_a", "top_b", "top_delta", "base_a", "base_b"):
        assert finite(getattr(result, field))
    assert all(finite(v) for v in result.as_dict(total=True).values())


def test_identical_sides_change_nothing():
    side = {"x": pct(3, 40), "y": pct(9, 60)}
    result = bridge(side, dict(side))
    assert result.delta == 0.0 and result.like_for_like == 0.0 and result.mix == 0.0
    assert result.volume == 0.0 and result.top_delta == 0.0


def test_a_segment_with_no_volume_on_either_side_is_left_out():
    result = bridge({"x": pct(1, 10), "ghost": pct(0, 0)}, {"x": pct(2, 10), "ghost": pct(0, 0)})
    assert [s.key for s in result.segments] == ["x"]


# ---- additive contributions -----------------------------------------------------------------


def test_contributions_add_up_to_the_change():
    a = {"north": total_of([100.0, 50.0]), "south": total_of([80.0]), "old": total_of([40.0])}
    b = {"north": total_of([120.0, 90.0]), "south": total_of([50.0]), "fresh": total_of([25.0])}
    result = contributions(a, b)
    by_key = {c.key: c for c in result.items}
    assert (result.a, result.b, result.delta) == (270.0, 285.0, 15.0)
    assert by_key["north"].delta == 60.0 and by_key["south"].delta == -30.0
    assert by_key["old"].delta == -40.0 and by_key["old"].tag == "gone"
    assert by_key["fresh"].delta == 25.0 and by_key["fresh"].tag == "new"
    assert sum(c.delta for c in result.items) == result.delta  # sum of c_s = change
    assert by_key["north"].share == pytest.approx(4.0)  # 60 of a net 15: others offset it
    assert sum(c.share for c in result.items) == pytest.approx(1.0)


@pytest.mark.parametrize("seed", range(8))
def test_contributions_are_exact_on_random_data(seed):
    rng = random.Random(seed)
    a = {i: rng.uniform(-1e6, 1e6) for i in range(rng.randrange(1, 30))}
    b = {i: rng.uniform(-1e6, 1e6) for i in range(5, 5 + rng.randrange(1, 30))}
    result = contributions(a, b, per_a=3, per_b=2)
    change = math.fsum(b.values()) / 2 - math.fsum(a.values()) / 3
    assert result.delta == pytest.approx(change, abs=1e-6)
    assert math.fsum(c.delta for c in result.items) == pytest.approx(result.delta, abs=1e-9)
    assert result.b - result.a == pytest.approx(result.delta, abs=1e-6)
    assert all(c.tag == "gone" for c in result.items if c.key not in b)
    assert all(c.tag == "new" for c in result.items if c.key not in a)


def test_contributions_degenerate():
    assert contributions({}, {}).items == () and contributions({}, {}).delta == 0.0
    flat = contributions({"x": 5.0, "y": 5.0}, {"x": 7.0, "y": 3.0})
    assert flat.delta == 0.0 and all(c.share is None for c in flat.items)  # the total did not move
    odd = contributions({"x": None, "y": float("nan"), "z": 2.0}, {"x": 1.0})
    assert {c.key: c.tag for c in odd.items} == {"x": "new", "z": "gone"}
    assert all(finite(c.delta) and finite(c.share) for c in odd.items)


# ---- rounding so the bars add up to the total -----------------------------------------------


def test_largest_remainder_by_hand():
    assert round_to_total([33.3333, 33.3333, 33.3333]) == [34.0, 33.0, 33.0]  # 99.9999 -> 100
    assert round_to_total([0.4, 0.4, 0.2]) == [1.0, 0.0, 0.0]
    assert round_to_total([1.5, 2.5, 3.5]) == [2.0, 3.0, 3.0]  # total 7.5 -> 8, ties go to the first
    assert round_to_total([2.6, -1.3, -0.3]) == [2.0, -1.0, 0.0]  # total 1; floors 2, -2, -1; the two .7 remainders go up
    assert round_to_total([12.34, 0.11, 0.05], digits=1) == [12.3, 0.1, 0.1]  # 12.5
    assert round_to_total([1234.0, 2345.0, 3456.0], digits=-2) == [1200.0, 2300.0, 3500.0]  # 7035 -> 7000
    assert round_to_total([]) == []
    assert round_to_total([7.0]) == [7.0] and round_to_total([None, "x", 2.4]) == [0.0, 0.0, 2.0]


@pytest.mark.parametrize("digits", [-2, -1, 0, 1, 2, 3])
def test_rounded_parts_add_up_to_the_rounded_total(digits):
    rng = random.Random(digits + 10)
    step = 10.0 ** (-digits)
    for _ in range(150):
        values = [rng.uniform(-40, 90) * step * rng.choice([1, 1, 7.3]) for _ in range(rng.randrange(1, 15))]
        rounded = round_to_total(values, digits)
        shown_total = round(math.fsum(values), digits)  # the total as the screen shows it
        assert math.fsum(rounded) == pytest.approx(shown_total, abs=1e-6 * step)
        units = [r / step for r in rounded]
        assert all(abs(u - round(u)) < 1e-6 for u in units)  # each bar is a whole number of steps
        for value, shown in zip(values, rounded):
            assert abs(shown - value) < step * (1 + 1e-9)  # no bar moves a full step


def test_rounding_to_a_total_shown_elsewhere():
    assert round_to_total([10.4, 20.4, 30.4], total=62) == [11.0, 21.0, 30.0]  # ties: first come
    assert sum(round_to_total([10.4, 20.4, 30.4], total=62)) == 62
    assert sum(round_to_total([0.2, 0.2], total=3)) == 3  # a total that disagrees is still met


def test_waterfall_adds_up_after_rounding():
    start, steps, end = 20.449, [1.449, -0.951, 2.449], 23.396
    for digits in (0, 1, 2):
        first, bars, last = round_bridge(start, steps, end, digits)
        assert first == round(start, digits) and last == round(end, digits)
        assert round(first + math.fsum(bars), 9) == last
    rng = random.Random(4)
    for _ in range(200):
        steps = [rng.uniform(-30, 30) for _ in range(rng.randrange(1, 9))]
        start = rng.uniform(-100, 100)
        first, bars, last = round_bridge(start, steps, start + math.fsum(steps), 1)
        assert round(first + math.fsum(bars), 9) == last
        assert all(abs(bar - step) < 0.1 + 1e-9 for bar, step in zip(bars, steps))


# ---- like-for-like guard (design 2.6) ---------------------------------------------------------


def two_cells(share_seg, lift, base=(0.20, 0.12), n_seg=4000, n_rest=4000):
    """The rest sits half and half in two cells running `base`; the segment runs `lift` higher
    in both and puts `share_seg` of its volume in the first: L = lift exactly."""
    rest = {"c1": pct(base[0] * n_rest / 2, n_rest / 2), "c2": pct(base[1] * n_rest / 2, n_rest / 2)}
    n1 = n_seg * share_seg
    seg = {"c1": pct((base[0] + lift) * n1, n1), "c2": pct((base[1] + lift) * (n_seg - n1), n_seg - n1)}
    return rest, seg


def test_guard_holds_when_the_gap_is_there_on_the_same_cells():
    rest, seg = two_cells(0.5, 0.08)
    guard = like_for_like_guard(rest, seg)
    assert guard.label == HOLDS and guard.name == "Holds"
    assert guard.gap == pytest.approx(0.08) and guard.like_for_like == pytest.approx(0.08)
    assert guard.mix == pytest.approx(0.0, abs=1e-12) and guard.ratio == pytest.approx(1.0)
    assert guard.comparable == pytest.approx(1.0)
    assert (guard.cells, guard.cells_same, guard.cells_opposite) == (2, 2, 0)


@pytest.mark.parametrize(
    "share_seg, expected_ratio, label",
    [
        (0.75, 0.8, None),  # g = 0.08 + 0.25 * 0.08 = 0.10: right on the Holds line
        (0.70, 0.08 / 0.096, HOLDS),
        (0.80, 0.08 / 0.104, PARTLY),
        (0.95, 0.08 / 0.116, PARTLY),
    ],
)
def test_guard_ratio_is_like_for_like_over_the_raw_gap(share_seg, expected_ratio, label):
    rest, seg = two_cells(share_seg, 0.08)
    guard = like_for_like_guard(rest, seg)
    assert guard.like_for_like == pytest.approx(0.08, abs=1e-12)
    assert guard.ratio == pytest.approx(expected_ratio, rel=1e-9)
    if label is not None:
        assert guard.label == label


def test_guard_thresholds_are_inclusive():
    rest, seg = two_cells(0.9, 0.05)
    ratio = like_for_like_guard(rest, seg).ratio
    assert 0.5 < ratio < 0.8
    above = math.nextafter(ratio, math.inf)
    assert like_for_like_guard(rest, seg, holds=ratio).label == HOLDS  # L/g >= 0.8
    assert like_for_like_guard(rest, seg, holds=above).label == PARTLY
    assert like_for_like_guard(rest, seg, holds=0.99, partly=ratio).label == PARTLY  # 0.5 <= L/g
    assert like_for_like_guard(rest, seg, holds=0.99, partly=above).label == MOSTLY_MIX


def test_guard_mostly_mix_when_the_gap_is_where_the_segment_operates():
    # same rate in every cell as everyone else; the segment simply works the hard cell more
    rest = {"easy": pct(160, 1600), "hard": pct(160, 400)}
    seg = {"easy": pct(20, 200), "hard": pct(320, 800)}
    guard = like_for_like_guard(rest, seg)
    assert guard.gap == pytest.approx(0.34 - 0.16)
    assert guard.like_for_like == pytest.approx(0.0, abs=1e-12) and guard.ratio == pytest.approx(0.0, abs=1e-12)
    assert guard.label == MOSTLY_MIX and guard.name == "Mostly mix"
    assert guard.mix == pytest.approx(0.18)
    assert guard.comparable == pytest.approx(0.2 + 0.2)  # min(0.8, 0.2) + min(0.2, 0.8)
    assert (guard.cells_same, guard.cells_opposite) == (0, 0)


def test_guard_reverses_only_when_the_other_way_is_clear_of_noise():
    # the segment looks worse overall but is better in both cells
    rest = {"easy": pct(800, 8000), "hard": pct(800, 2000)}  # 10%, 40%: 16%
    seg = {"easy": pct(160, 2000), "hard": pct(2800, 8000)}  # 8%, 35%: 29.6%
    guard = like_for_like_guard(rest, seg)
    assert guard.gap > 0 > guard.like_for_like
    assert guard.like_for_like == pytest.approx(-0.035)
    assert abs(guard.like_for_like) >= 2 * max(guard.se, guard.like_se)
    assert guard.label == REVERSES and (guard.cells_same, guard.cells_opposite) == (0, 2)
    # the same picture on a hundredth of the rows: the reversal is not clear of noise
    thin_rest = {"easy": pct(8, 80), "hard": pct(8, 20)}
    thin_seg = {"easy": pct(2, 25), "hard": pct(28, 80)}
    thin = like_for_like_guard(thin_rest, thin_seg)
    assert thin.ratio < 0 and thin.label == MOSTLY_MIX
    # the raw gap's uncertainty can be handed in; a huge one also blocks the reversal
    assert like_for_like_guard(rest, seg, se=0.5).label == MOSTLY_MIX


def test_like_for_like_uncertainty_matches_simulation():
    # L = sum of 1/2 (w_A + w_B) (r_B - r_A): with the shares held fixed, its spread over
    # redrawn cells should match the like_se the guard reports
    rng = random.Random(8)
    sizes_a, sizes_b = [300, 60, 140], [50, 250, 200]
    rates_a, rates_b = [0.10, 0.30, 0.20], [0.14, 0.33, 0.26]
    draws, reported = [], []
    for _ in range(400):
        a = {i: pct(sum(rng.random() < p for _ in range(n)), n) for i, (n, p) in enumerate(zip(sizes_a, rates_a))}
        b = {i: pct(sum(rng.random() < p for _ in range(n)), n) for i, (n, p) in enumerate(zip(sizes_b, rates_b))}
        guard = like_for_like_guard(a, b)
        draws.append(guard.like_for_like)
        reported.append(guard.like_se)
    spread = math.sqrt(sum((d - sum(draws) / len(draws)) ** 2 for d in draws) / (len(draws) - 1))
    assert sum(reported) / len(reported) == pytest.approx(spread, rel=0.12)


def test_comparable_share_by_hand():
    a = {"x": pct(1, 60), "y": pct(1, 40)}
    b = {"x": pct(1, 10), "y": pct(1, 30), "z": pct(1, 60)}
    assert comparable_share(a, b) == pytest.approx(min(0.6, 0.1) + min(0.4, 0.3))  # z is only in B
    assert comparable_share(a, a) == pytest.approx(1.0)
    assert comparable_share(a, {"z": pct(1, 5)}) == 0.0
    assert comparable_share({}, b) is None and comparable_share(a, {"x": pct(0, 0)}) is None


def test_guard_measures_the_gap_on_the_cells_both_sides_have():
    # regression: the segment works 2 of the 5 lanes and runs 10 points higher on both. The
    # bridge books the three lanes it does not work as mix, so its like-for-like sum is only
    # 1/2 (0.4 + 1) of the gap; the guard re-bases it on the lanes both sides have.
    rest = {lane: pct(100, 1000) for lane in "abcde"}  # 10% on every lane
    seg = {"a": pct(120, 600), "b": pct(80, 400)}  # 20% on both
    guard = like_for_like_guard(rest, seg)
    assert guard.gap == pytest.approx(0.10) and guard.like_for_like == pytest.approx(0.10)
    assert guard.ratio == pytest.approx(1.0) and guard.label == HOLDS
    assert guard.mix == pytest.approx(0.0, abs=1e-12)
    assert guard.comparable == pytest.approx(0.4) and guard.cells == 2
    assert guard.bridge.like_for_like == pytest.approx(0.07) and guard.bridge.mix == pytest.approx(0.03)


def test_guard_with_cells_on_one_side_still_sees_a_gap_that_is_where_the_segment_works():
    # the same rate as everyone else on the shared lane; the gap comes from a lane only the segment works
    rest = {"a": pct(100, 1000), "b": pct(100, 1000)}
    seg = {"a": pct(50, 500), "own": pct(250, 500)}
    guard = like_for_like_guard(rest, seg)
    assert guard.gap == pytest.approx(0.20) and guard.like_for_like == pytest.approx(0.0, abs=1e-12)
    assert guard.mix == pytest.approx(0.20) and guard.label == MOSTLY_MIX
    # and a reversal on the shared lanes is still a reversal
    rest = {"easy": pct(800, 8000), "hard": pct(800, 2000), "other": pct(300, 3000)}
    seg = {"easy": pct(160, 2000), "hard": pct(2800, 8000)}
    guard = like_for_like_guard(rest, seg)
    assert guard.gap > 0 > guard.like_for_like and guard.label == REVERSES
    assert guard.like_for_like + guard.mix == pytest.approx(guard.gap, abs=1e-12)


@pytest.mark.parametrize("seed", range(8))
def test_guard_is_exactly_the_bridge_when_every_cell_is_on_both_sides(seed):
    rng = random.Random(seed)
    cells = range(rng.randrange(1, 9))
    rest = {c: pct(rng.randrange(0, 300), 300 + rng.randrange(900)) for c in cells}
    seg = {c: pct(rng.randrange(0, 80), 80 + rng.randrange(400)) for c in cells}
    guard = like_for_like_guard(rest, seg)
    assert guard.like_for_like == guard.bridge.like_for_like and guard.mix == guard.bridge.mix  # the design's L, untouched
    assert guard.like_for_like + guard.mix == pytest.approx(guard.gap, abs=1e-12)


@pytest.mark.parametrize("shared, label", [(0.29, CANNOT), (0.31, HOLDS)])
def test_cannot_compare_under_thirty_percent_of_shared_volume(shared, label):
    n = 10000
    rest = {"both": pct(0.10 * n, n), "rest_only": pct(0.10 * n, n)}
    seg = {"both": pct(0.20 * shared * n, shared * n), "seg_only": pct(0.20 * (1 - shared) * n, (1 - shared) * n)}
    guard = like_for_like_guard(rest, seg)
    assert guard.comparable == pytest.approx(shared)
    assert guard.label == label  # 20% against 10% on the one cell both sides have: the whole gap
    assert guard.cells == 1


def test_hidden_offset_needs_two_clear_opposite_moves_under_a_flat_total():
    assert hidden_offset(0.001, 0.03, -0.029, 0.01)
    assert not hidden_offset(0.021, 0.05, -0.029, 0.01)  # the total itself is clear of noise
    assert not hidden_offset(0.001, 0.019, -0.018, 0.01)  # the two parts are not clear
    assert not hidden_offset(0.0, 0.03, 0.03, 0.01)  # same direction
    assert hidden_offset(0.0, -0.02, 0.02, 0.01)  # 2 SE counts
    assert not hidden_offset(None, 0.03, -0.03, 0.01) and not hidden_offset(0.0, 0.03, -0.03, 0.0)
    assert not hidden_offset(0.0, 0.03, -0.03, None) and not hidden_offset(float("nan"), 0.03, -0.03, 0.01)


def test_guard_flags_a_hidden_offset_between_a_and_b():
    # A vs B: every lane got 5 points worse, but work moved to the easy lane, so the total is flat
    a = {"easy": pct(2000, 20000), "hard": pct(6000, 20000)}  # 10%, 30%: 20%
    b = {"easy": pct(4500, 30000), "hard": pct(3500, 10000)}  # 15%, 35%: 20%
    guard = like_for_like_guard(a, b)
    assert guard.gap == pytest.approx(0.0, abs=1e-12)
    assert guard.like_for_like == pytest.approx(0.05) and guard.mix == pytest.approx(-0.05)
    assert guard.hidden_offset
    assert not like_for_like_guard(*two_cells(0.5, 0.08)).hidden_offset


def test_combined_guard_takes_the_worst_dimension():
    holds = like_for_like_guard(*two_cells(0.5, 0.08))
    partly = like_for_like_guard(*two_cells(0.9, 0.08))
    cannot = like_for_like_guard({"x": pct(10, 100)}, {"y": pct(30, 100)})
    assert cannot.label == CANNOT and cannot.name == "Cannot compare"
    summary = combine_guards({"lane": holds, "week": partly, "plant": cannot})
    assert summary.label == PARTLY and summary.dim == "week" and summary.guard is partly
    assert summary.held == ("lane",) and summary.checked == ("lane", "week")
    assert summary.like_for_like == pytest.approx(0.08)
    assert combine_guards({"lane": holds}).label == HOLDS
    assert combine_guards({"plant": cannot}).label == CANNOT
    nothing = combine_guards({})
    assert nothing.label == CANNOT and nothing.dim is None and nothing.guard is None


@pytest.mark.parametrize(
    "rest, seg",
    [
        ({}, {}),
        ({"x": pct(0, 0)}, {"x": pct(0, 0)}),
        ({"x": pct(1, 1)}, {"x": pct(0, 1)}),  # one row each side: no uncertainty to be had
        ({"x": pct(5, 50)}, {}),
        ({"x": total_of([1.0, 2.0])}, {"x": total_of([5.0])}),
        ({"x": Sums.of(3, float("inf"), 3)}, {"x": pct(1, 3)}),
    ],
)
def test_guard_on_degenerate_input_never_raises(rest, seg):
    guard = like_for_like_guard(rest, seg)
    assert guard.label in (CANNOT, HOLDS, PARTLY, MOSTLY_MIX, REVERSES)
    for field in ("gap", "like_for_like", "mix", "ratio", "comparable", "se", "like_se"):
        assert finite(getattr(guard, field)), field
    assert guard.hidden_offset is False


def test_a_single_shared_cell_holds_trivially():
    guard = like_for_like_guard({"x": pct(50, 500)}, {"x": pct(100, 500)})
    assert guard.label == HOLDS and guard.ratio == pytest.approx(1.0) and guard.comparable == 1.0
