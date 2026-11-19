"""app.stats, part 1: the Sums container (design 2.1) - value, uncertainty, share, subtraction.

The uncertainty formula is proved three ways: against the textbook closed forms it must reduce
to, against a brute-force bootstrap, and by checking that gaps between two samples of the same
population land outside 2 SE as often as they should.
"""

from __future__ import annotations

import math
import random
import statistics

import pytest

from app.stats import Sums, segment_vs_rest


def sums(rows, family="rate"):
    """Six sums from per-row (a, b) pairs, exactly as the scan would return them."""
    return Sums.of(
        len(rows),
        math.fsum(a for a, _ in rows),
        math.fsum(b for _, b in rows),
        math.fsum(a * a for a, _ in rows),
        math.fsum(a * b for a, b in rows),
        math.fsum(b * b for _, b in rows),
        family=family,
    )


def centred(rows, ref, family="rate"):
    """The centred scan: e = a - ref * b (b = 1 for a sum)."""
    es = [(a - ref * (b if family == "rate" else 1.0), b) for a, b in rows]
    return Sums.centred(
        len(rows),
        math.fsum(e for e, _ in es),
        math.fsum(b for _, b in es) if family == "rate" else None,
        math.fsum(e * e for e, _ in es),
        math.fsum(e * b for e, b in es) if family == "rate" else None,
        math.fsum(b * b for _, b in es) if family == "rate" else None,
        ref,
    )


# ---- value, share ---------------------------------------------------------------------------


def test_value_is_top_over_bottom():
    s = Sums(n=4, sa=6.0, sb=8.0, saa=10.0, sab=12.0, sbb=20.0)
    assert s.value() == 0.75
    assert s.family == "rate" and not s.is_sum
    assert s.weight == 8.0


def test_a_sum_has_no_bottom_part():
    s = Sums(n=4, sa=6.0, saa=10.0)
    assert s.is_sum and s.family == "sum"
    assert s.value() == 6.0
    assert s.weight == 4  # shares of a sum are shares of rows
    assert s.variance() == 10.0  # design 2.1: for a sum, V = sum of a squared


def test_positional_order_is_the_scan_order():
    # count(*), sum(a), sum(b), sum(a*a), sum(a*b), sum(b*b)
    s = Sums(10, 3.0, 10.0, 3.0, 3.0, 10.0)
    assert (s.n, s.sa, s.sb, s.saa, s.sab, s.sbb) == (10, 3.0, 10.0, 3.0, 3.0, 10.0)
    assert s.value() == pytest.approx(0.3)


def test_share_is_of_the_bottom_part_and_of_rows_for_sums():
    total = Sums(100, 30.0, 400.0, 30.0, 60.0, 2000.0)
    seg = Sums(10, 12.0, 100.0, 12.0, 30.0, 1200.0)
    assert seg.share(total) == 0.25  # of sum(b), not of rows
    assert seg.top_share(total) == pytest.approx(0.4)
    assert Sums(10, 12.0, saa=20.0).share(Sums(100, 30.0, saa=50.0)) == 0.1
    assert seg.share(Sums.of(0)) is None  # nothing to take a share of


def test_as_dict_matches_the_response_shape():
    assert Sums(10, 3.0, 12.0, 3.0, 3.0, 20.0).as_dict() == {"value": 0.25, "n": 10, "a": 3.0, "b": 12.0}
    assert Sums(10, 3.0, saa=3.0).as_dict() == {"value": 3.0, "n": 10, "a": 3.0, "b": None}


def test_of_treats_sql_blanks_as_zero():
    blank = Sums.of(0, None, None, None, None, None, family="rate")
    assert (blank.n, blank.sa, blank.sb, blank.saa, blank.sab, blank.sbb) == (0, 0.0, 0.0, 0.0, 0.0, 0.0)
    assert blank.value() is None and blank.variance() is None
    total = Sums.of(0, None, None, None, None, None, family="sum")
    assert total.is_sum and total.value() == 0.0 and total.variance() == 0.0
    # a sum measure ignores whatever came back in the b columns
    assert Sums.of(3, 7.0, 99.0, 21.0, 99.0, 99.0, family="sum") == Sums(3, 7.0, None, 21.0)


# ---- the uncertainty formula against closed forms ---------------------------------------------


@pytest.mark.parametrize("hits, n", [(1, 2), (3, 10), (30, 100), (999, 1000), (0, 50), (50, 50)])
def test_variance_of_a_percent_is_p_times_one_minus_p_over_n_minus_one(hits, n):
    rows = [(1.0, 1.0)] * hits + [(0.0, 1.0)] * (n - hits)
    p = hits / n
    assert sums(rows).variance() == pytest.approx(p * (1 - p) / (n - 1), rel=1e-12, abs=1e-15)


def test_variance_of_an_average_is_sample_variance_over_n():
    rng = random.Random(11)
    xs = [rng.lognormvariate(3.0, 0.8) for _ in range(257)]
    s = sums([(x, 1.0) for x in xs])
    assert s.value() == pytest.approx(statistics.fmean(xs), rel=1e-12)
    assert s.variance() == pytest.approx(statistics.variance(xs) / len(xs), rel=1e-9)
    assert s.uncertainty() == pytest.approx(statistics.stdev(xs) / math.sqrt(len(xs)), rel=1e-9)


def test_variance_of_a_weighted_average_matches_the_residual_form():
    # r = sum(x*w)/sum(w); V = n/(n-1) * sum((x_i*w_i - r*w_i)^2) / sum(w)^2, written out per row
    rng = random.Random(5)
    rows = []
    for _ in range(80):
        w = rng.uniform(0.5, 9.0)
        rows.append((rng.gauss(20.0, 6.0) * w, w))
    s = sums(rows)
    r = s.value()
    by_rows = len(rows) / (len(rows) - 1) * math.fsum((a - r * b) ** 2 for a, b in rows) / s.sb**2
    assert s.variance() == pytest.approx(by_rows, rel=1e-9)


def test_ratio_uncertainty_matches_a_brute_force_bootstrap():
    rng = random.Random(2026)
    rows = []
    for _ in range(300):
        b = rng.uniform(0.2, 5.0)
        rows.append((b * rng.gauss(0.35, 0.25) + rng.gauss(0.0, 0.15), b))
    analytic = sums(rows).uncertainty()
    index = range(len(rows))
    replicas = []
    for _ in range(2500):
        pick = rng.choices(index, k=len(rows))
        replicas.append(math.fsum(rows[i][0] for i in pick) / math.fsum(rows[i][1] for i in pick))
    assert analytic == pytest.approx(statistics.pstdev(replicas), rel=0.08)


def test_gap_beyond_two_se_happens_about_one_time_in_twenty_when_nothing_is_there():
    # 600 worlds where the segment and the rest share one true rate: the SE is honest if
    # |gap| / SE behaves like a standard normal (about 5% beyond 1.96, mean square about 1)
    rng = random.Random(77)
    beyond, squares = 0, []
    for _ in range(600):
        seg = [(1.0 if rng.random() < 0.22 else 0.0, 1.0) for _ in range(150)]
        rest = [(1.0 if rng.random() < 0.22 else 0.0, 1.0) for _ in range(600)]
        gap = segment_vs_rest(sums(seg), sums(seg + rest))
        beyond += gap.z > 1.96
        squares.append(gap.z**2)
    assert 0.03 <= beyond / 600 <= 0.075
    assert statistics.fmean(squares) == pytest.approx(1.0, abs=0.15)


# ---- subtraction, addition ------------------------------------------------------------------


def test_total_minus_segment_is_the_rest():
    rng = random.Random(3)
    rows = [(rng.gauss(4.0, 2.0), rng.uniform(1.0, 3.0)) for _ in range(200)]
    seg_rows, rest_rows = rows[:37], rows[37:]
    rest, direct = sums(rows) - sums(seg_rows), sums(rest_rows)
    assert rest.n == direct.n
    for name in ("sa", "sb", "saa", "sab", "sbb"):
        assert getattr(rest, name) == pytest.approx(getattr(direct, name), rel=1e-9)
    assert rest.value() == pytest.approx(direct.value(), rel=1e-9)
    assert rest.variance() == pytest.approx(direct.variance(), rel=1e-7)
    assert (sums(seg_rows) + direct).value() == pytest.approx(sums(rows).value(), rel=1e-12)


def test_a_segment_that_is_everything_leaves_an_empty_rest():
    rows = [(0.1 * i, 0.3 * i + 0.7) for i in range(1, 40)]  # floats that do not subtract cleanly
    rest = sums(rows) - sums(rows)
    assert rest.n == 0 and rest.sb == 0.0 and rest.value() is None and rest.variance() is None
    over = sums(rows[:3]) - sums(rows)  # more taken away than there was
    assert over.n == 0 and over.value() is None


def test_builtin_sum_and_total_add_groups():
    parts = [sums([(1.0, 1.0)] * 3 + [(0.0, 1.0)] * 7), sums([(1.0, 1.0)] * 5 + [(0.0, 1.0)] * 5)]
    assert sum(parts).value() == pytest.approx(0.4)
    assert Sums.total(parts).value() == pytest.approx(0.4)
    assert Sums.total([]).n == 0
    assert (Sums() + parts[0]).value() == pytest.approx(0.3)  # a blank placeholder adds nothing


def test_mixing_a_sum_with_a_rate_gives_blanks_not_a_wrong_number():
    mixed = Sums(5, 10.0, saa=30.0) + Sums(5, 2.0, 5.0, 2.0, 2.0, 5.0)
    assert mixed.ok is False and mixed.value() is None and mixed.variance() is None


# ---- per-row companion, complement ----------------------------------------------------------


def test_per_row_companion_of_a_sum_is_its_average():
    costs = [12.0, 0.0, 40.0, 7.5, 3.0, 19.0]
    s = sums([(c, 1.0) for c in costs], family="sum")
    assert s.value() == pytest.approx(sum(costs))
    companion = s.per_row()
    assert not companion.is_sum
    assert companion.value() == pytest.approx(statistics.fmean(costs))
    assert companion.variance() == pytest.approx(statistics.variance(costs) / len(costs), rel=1e-9)
    rate = sums([(1.0, 1.0), (0.0, 1.0)])
    assert rate.per_row() is rate


def test_complement_counts_the_same_rate_the_other_way_round():
    rows = [(1.0, 1.0)] * 97 + [(0.0, 1.0)] * 3
    on_time = sums(rows)
    missed = on_time.complement()
    assert missed.value() == pytest.approx(0.03)
    assert missed.variance() == pytest.approx(on_time.variance(), rel=1e-9)
    assert (missed.hits, missed.misses) == (3.0, 97.0)
    assert on_time.looks_like_percent() and missed.looks_like_percent()
    assert not sums([(2.5, 1.0), (0.0, 1.0)]).looks_like_percent()


# ---- centred form (design pitfall 6) --------------------------------------------------------


def test_centred_sums_agree_with_plain_sums_on_ordinary_data():
    rng = random.Random(8)
    rows = [(b * rng.gauss(0.4, 0.2), b) for b in (rng.uniform(1.0, 4.0) for _ in range(120))]
    plain = sums(rows)
    for ref in (plain.value(), 0.0, 0.37, -2.0):
        c = centred(rows, ref)
        assert c.value() == pytest.approx(plain.value(), rel=1e-12)
        assert c.variance() == pytest.approx(plain.variance(), rel=1e-9)
        assert c.sa == pytest.approx(plain.sa, rel=1e-12)
        assert c.saa == pytest.approx(plain.saa, rel=1e-9)
        assert c.sab == pytest.approx(plain.sab, rel=1e-9)


def test_centred_sums_keep_precision_where_plain_sums_lose_it():
    # values near a billion that differ by a few units: the plain sum of squares has no
    # digits left for the spread, the centred one has all of them
    rng = random.Random(4)
    xs = [1e9 + rng.gauss(0.0, 2.0) for _ in range(400)]
    truth = statistics.variance(xs) / len(xs)  # statistics works in exact fractions
    rows = [(x, 1.0) for x in xs]
    assert centred(rows, statistics.fmean(xs)).variance() == pytest.approx(truth, rel=1e-9)
    assert centred(rows, 1e9).variance() == pytest.approx(truth, rel=1e-6)
    plain = sums(rows).variance()
    assert plain is not None and math.isfinite(plain)  # no crash; it is simply not trustworthy
    assert abs(plain - truth) > 1e-6 * truth
    assert plain >= truth  # ... and it errs on the wide side, never towards "no uncertainty"


def test_plain_sums_of_huge_values_fail_safe():
    # regression: a billion give or take one. The spread is far below the rounding of sum(a^2),
    # so the subtraction used to leave rubbish (often 0: no uncertainty at all, and any gap "Solid").
    # Now a spread that cannot be told from rounding is taken as the most it can be.
    for level, wiggle in ((1e9, 1.0), (1e12, 1e3), (1e4, 1e-3)):
        rng = random.Random(3)
        seg = [(level + rng.gauss(0, wiggle), 1.0) for _ in range(400)]
        rest = [(level + rng.gauss(0, wiggle), 1.0) for _ in range(4000)]
        true_se = math.sqrt(statistics.variance([a for a, _ in seg]) / 400 + statistics.variance([a for a, _ in rest]) / 4000)
        plain = segment_vs_rest(sums(seg), sums(seg) + sums(rest))
        assert plain.se >= true_se and plain.z_luck <= 1.75 and plain.gap_c == 0.0
        exact = segment_vs_rest(centred(seg, level), centred(seg, level) + centred(rest, level))
        assert exact.se == pytest.approx(true_se, rel=1e-6) and exact.z == pytest.approx(1.75, abs=0.01)
    # an ordinary spread on huge values is untouched (totals around 1e15, spread a tenth of the level)
    rng = random.Random(3)
    seg = [(1e12 + rng.gauss(0, 1e11), 1.0) for _ in range(400)]
    rest = [(1e12 + rng.gauss(0, 1e11), 1.0) for _ in range(4000)]
    true_se = math.sqrt(statistics.variance([a for a, _ in seg]) / 400 + statistics.variance([a for a, _ in rest]) / 4000)
    assert segment_vs_rest(sums(seg), sums(seg) + sums(rest)).se == pytest.approx(true_se, rel=1e-9)
    # and rows that are all alike keep an uncertainty of exactly zero when the sums are whole numbers
    assert sums([(7.0, 1.0)] * 50).variance() == 0.0 and sums([(1.0, 1.0)] * 50).variance() == 0.0
    assert sums([(6.0, 2.0)] * 50).variance() == 0.0


def running_sums(rows):
    """Six sums added up one row at a time, the way a database does it (rounding included)."""
    n = sa = sb = saa = sab = sbb = 0.0
    for a, b in rows:
        n, sa, sb, saa, sab, sbb = n + 1, sa + a, sb + b, saa + a * a, sab + a * b, sbb + b * b
    return Sums.of(n, sa, sb, saa, sab, sbb)


@pytest.mark.parametrize("value", [0.1, 0.3, 1 / 3, 2.675, 1e-7, 123456.789])
def test_a_column_that_never_varies_has_no_gap_to_call_solid(value):
    # regression: every row 0.3 - the two sides differ by rounding dust (1.7e-16), the spread came
    # out as exactly 0, and dust over nothing was "beyond measure": a Solid label on a constant
    seg, rest = running_sums([(value, 1.0)] * 37), running_sums([(value, 1.0)] * 113)
    gap = segment_vs_rest(seg, seg + rest)
    assert abs(gap.gap) < 1e-9 * value
    assert gap.z_luck < 1e-6 and gap.gap_c == 0.0 and gap.score == 0.0 and not gap.eligible


def test_centred_sums_subtract_and_can_be_recentred():
    rng = random.Random(9)
    rows = [(b * rng.gauss(50.0, 5.0), b) for b in (rng.uniform(1.0, 2.0) for _ in range(90))]
    ref = sums(rows).value()
    rest = centred(rows, ref) - centred(rows[:30], ref)
    direct = sums(rows[30:])
    assert rest.ref == ref
    assert rest.value() == pytest.approx(direct.value(), rel=1e-12)
    assert rest.variance() == pytest.approx(direct.variance(), rel=1e-9)
    # two different references: the second operand is moved onto the first's
    other = centred(rows, ref) - centred(rows[:30], ref + 3.0)
    assert other.variance() == pytest.approx(direct.variance(), rel=1e-9)
    moved = centred(rows, ref).recentred(ref - 1.5)
    assert moved.ref == ref - 1.5
    assert moved.variance() == pytest.approx(sums(rows).variance(), rel=1e-9)


def test_centred_form_of_a_sum_and_its_companion():
    rng = random.Random(10)
    xs = [5e8 + rng.gauss(0.0, 3.0) for _ in range(150)]
    c = centred([(x, 1.0) for x in xs], statistics.fmean(xs), family="sum")
    assert c.is_sum
    assert c.value() == pytest.approx(math.fsum(xs), rel=1e-12)
    assert c.variance() == pytest.approx(math.fsum(x * x for x in xs), rel=1e-9)  # V = sum of a squared
    assert c.per_row().variance() == pytest.approx(statistics.variance(xs) / len(xs), rel=1e-9)


def test_centred_complement():
    rows = [(1.0, 1.0)] * 190 + [(0.0, 1.0)] * 10
    c = centred(rows, 0.95).complement()
    assert c.value() == pytest.approx(0.05)
    assert c.variance() == pytest.approx(0.05 * 0.95 / 199, rel=1e-9)


# ---- a centred group with nothing on top is exactly 0 (regression: .build/defects-explore.md #3) --


def test_centred_group_with_nothing_on_top_is_exactly_zero():
    # every row 0 over a weight; the reference is some other group's level. sum(e) is -ref * sum(b)
    # up to rounding, and ref + sum(e) / sum(b) used to come out as -5e-18 instead of 0
    rng = random.Random(3)
    for ref in (0.1, 1 / 3, 0.0871, 123456.789, 5e8 + 1 / 7, -2.5e-7):
        rows = [(0.0, rng.uniform(0.1, 9.0)) for _ in range(rng.randrange(1, 400))]
        derived = centred(rows, ref)  # the top part worked out from the centred sums
        es = [(a - ref * b, b) for a, b in rows]
        given = Sums.centred(len(rows), math.fsum(e for e, _ in es), math.fsum(b for _, b in rows), math.fsum(e * e for e, _ in es),
                             math.fsum(e * b for e, b in es), math.fsum(b * b for _, b in rows), ref, sa=0.0)  # fmt: skip
        for group in (derived, given):
            assert group.value() == 0.0 and math.copysign(1.0, group.value()) == 1.0, (ref, group)
            assert group.as_dict()["value"] == 0.0 and group.sa == 0.0
            assert group.per_row().value() == 0.0
            assert group.complement().value() == 1.0
        # a sum (no bottom part) of rows that are all 0
        nothing = centred([(0.0, 1.0)] * 57, ref, family="sum")
        assert nothing.value() == 0.0 and nothing.per_row().value() == 0.0


def test_what_is_left_after_taking_every_row_with_something_on_top_is_exactly_zero():
    # rest = total - segment, where the segment holds all of the top part: the sums were added up in
    # a different order (as two queries would), so they differ by rounding dust, and the rest is 0
    rng = random.Random(4)
    hits = [(rng.uniform(0.01, 500.0), 1.0) for _ in range(900)]
    misses = [(0.0, 1.0)] * 300
    ref = math.fsum(a for a, _ in hits) / 1200
    total = centred(hits + misses, ref)
    shuffled = hits[:]
    rng.shuffle(shuffled)
    seg = Sums.centred(900, sum(a - ref for a, _ in shuffled), 900.0, sum((a - ref) ** 2 for a, _ in shuffled),
                       sum(a - ref for a, _ in shuffled), 900.0, ref, sa=sum(a for a, _ in shuffled))  # fmt: skip
    rest = total - seg
    assert rest.n == 300 and rest.sa == 0.0 and rest.value() == 0.0
    gap = segment_vs_rest(seg, total)
    assert gap.rest_value == 0.0 and gap.gap == pytest.approx(seg.value())


def test_a_small_value_that_is_a_number_is_kept():
    # one part in a million of the reference is a value, not dust; and the plain value keeps its digits
    rows = [(1e-6, 1.0)] * 40 + [(0.0, 1.0)] * 60
    group = centred(rows, 1.0)
    assert group.value() == pytest.approx(4e-7, rel=1e-9)
    given = Sums.centred(100, -100.0 + 4e-5, 100.0, 100.0, -100.0 + 4e-5, 100.0, 1.0, sa=4e-5)
    assert given.value() == pytest.approx(4e-7, rel=1e-12)
    big = centred([(5e8 + i, 1.0) for i in range(100)], 5e8 + 49.5)
    assert big.value() == pytest.approx(5e8 + 49.5, rel=1e-15)


# ---- degenerate input never raises and never gives NaN or infinity ----------------------------


@pytest.mark.parametrize(
    "group",
    [
        Sums(),
        Sums.of(0),
        Sums.of(1, 1.0, 1.0, 1.0, 1.0, 1.0),  # one row
        Sums.of(5, 3.0, 0.0, 9.0, 0.0, 0.0),  # nothing underneath
        Sums.of(5, 0.0, 5.0, 0.0, 0.0, 5.0),  # all zero on top
        Sums(5, 2.0, 5.0),  # squares never supplied
        Sums(3, 1.0, saa=None),
        Sums(-4, 1.0, 2.0, 1.0, 1.0, 2.0),  # a negative row count is treated as none
    ],
)
def test_thin_and_empty_groups_give_blanks(group):
    for result in (group.value(), group.variance(), group.uncertainty(), group.share(group)):
        assert result is None or math.isfinite(result)
    assert group.per_row().n == group.n
    assert (group - group).n == 0


def test_one_row_has_a_value_but_no_uncertainty():
    one = Sums.of(1, 4.0, 2.0, 16.0, 8.0, 4.0)
    assert one.value() == 2.0
    assert one.variance() is None and one.uncertainty() is None


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), -float("inf"), 1e200, "many"])
def test_unusable_numbers_turn_the_group_blank(bad):
    group = Sums(10, bad, 10.0, 4.0, 4.0, 10.0)
    assert group.ok is False
    assert group.value() is None and group.variance() is None
    assert math.isfinite(group.sa)
    rest = Sums.of(100, 20.0, 100.0, 20.0, 20.0, 100.0) - group
    assert rest.ok is False and rest.value() is None
    assert Sums(10, 3.0, 10.0, bad, 3.0, 10.0).variance() is None


def test_whole_numbers_and_decimals_from_the_database_are_accepted():
    from decimal import Decimal

    s = Sums(Decimal("10"), Decimal("2.5"), 10, Decimal("1.25"), Decimal("2.5"), 10)
    assert s.ok and s.value() == 0.25
    huge = Sums(2**70, 1.0, 2.0, 1.0, 1.0, 2.0)  # a count beyond exact floats still works
    assert huge.ok and huge.value() == 0.5
