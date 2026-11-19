"""app.stats, parts 7 and 8: size it (design 2.9) - the gain against the rest, the best quarter of
peer volume or a typed target, the half-way to all-the-way range, the yearly rules and their
caveats, sizing like-for-like - and the hot-spot test for two dimensions (design 2.10)."""

from __future__ import annotations

import math
import random

import pytest

from app.stats import (
    Sums,
    best_quarter_level,
    chance_by_luck,
    combination,
    hot_cells,
    segment_vs_rest,
    size_it,
)


def pct(hits, n):
    return Sums.of(n, hits, n, hits, hits, n)


def total_of(values):
    return Sums.of(len(values), math.fsum(values), saa=math.fsum(v * v for v in values), family="sum")


def finite(x):
    return x is None or isinstance(x, (str, bool)) or math.isfinite(x)


# ---- size it ------------------------------------------------------------------------------------


def test_gain_against_the_rest_is_the_excess():
    # the sample case: 630 of 1,334 late against 6.16% elsewhere, 21 days, 12.50 per late shipment
    seg = pct(630, 1334)
    sizing = size_it(seg, 0.0616, days=21, unit_cost=12.5)
    assert sizing.ok and sizing.direction == "fewer"
    assert sizing.level == pytest.approx(630 / 1334) and sizing.target == 0.0616 and sizing.base == 1334
    assert sizing.gain == pytest.approx(630 - 0.0616 * 1334)  # (r_seg - r*) x sum(b)_seg = 547.8 late shipments
    assert sizing.gain_half == pytest.approx(sizing.gain / 2)  # the range: half-way to all the way
    assert sizing.per_week == pytest.approx(sizing.gain / 3) and sizing.per_week_half == pytest.approx(sizing.gain / 6)
    assert sizing.money["high"] == pytest.approx(12.5 * sizing.gain) and sizing.money["low"] == pytest.approx(6.25 * sizing.gain)
    assert sizing.money["per_week"] == pytest.approx(2282.6, abs=0.1)
    # the gain is the segment's impact from segment_vs_rest when the benchmark is the rest
    rest = pct(1365, 22159)
    gap = segment_vs_rest(seg, seg + rest)
    assert size_it(seg, gap.rest_value).gain == pytest.approx(gap.impact, rel=1e-12)


@pytest.mark.parametrize(
    "days, codes, yearly",
    [
        (7, ("short",), False),
        (27, ("short",), False),  # under 28 days: per week only
        (28, ("part_year",), True),  # 28 to 179 days: a yearly figure with a caveat
        (179, ("part_year",), True),
        (180, (), True),
        (365, (), True),
        (730, (), True),
    ],
)
def test_yearly_rules(days, codes, yearly):
    sizing = size_it(pct(300, 1000), 0.10, days=days, unit_cost=2.0)
    assert sizing.gain == pytest.approx(200.0)
    assert sizing.codes == codes
    assert sizing.per_week == pytest.approx(200.0 * 7 / days)
    if yearly:
        assert sizing.per_year == pytest.approx(200.0 * 365 / days)  # gain x 365 / days covered
        assert sizing.per_year_half == pytest.approx(100.0 * 365 / days)
        assert sizing.money["per_year"] == pytest.approx(400.0 * 365 / days)
        assert sizing.money["per_year_low"] == pytest.approx(200.0 * 365 / days)
    else:
        assert sizing.per_year is None and sizing.per_year_half is None and sizing.money["per_year"] is None
        assert sizing.caveats == (f"Only {days} days of data: shown per week, not per year.",)
    if codes == ("part_year",):
        assert sizing.caveats == (f"Assumes the rest of the year looks like these {days} days.",)
    assert sizing.as_dict()["per_year"] == sizing.per_year and sizing.as_dict()["days"] == days


def test_no_dates_no_weekly_or_yearly_figure():
    for days in (None, 0, -3, float("nan")):
        sizing = size_it(pct(300, 1000), 0.10, days=days)
        assert sizing.gain == pytest.approx(200.0) and sizing.days is None
        assert sizing.per_week is None and sizing.per_year is None and sizing.codes == ("no_days",)
    assert size_it(pct(300, 1000), 0.10, days=1).caveats == ("Only 1 day of data: shown per week, not per year.",)


def test_higher_is_better_turns_the_gain_round():
    seg = pct(700, 1000)  # 70% on time against a target of 90%
    sizing = size_it(seg, 0.90, days=365, better="higher")
    assert sizing.direction == "more" and sizing.gain == pytest.approx(200.0) and sizing.per_year == pytest.approx(200.0)
    assert size_it(seg, 0.60, better="higher").gain == 0.0  # already beyond the benchmark


def test_already_at_the_benchmark_is_no_gain_not_a_negative_one():
    sizing = size_it(pct(50, 1000), 0.08, days=100)
    assert sizing.gain == 0.0 and sizing.gain_half == 0.0 and sizing.per_year == 0.0
    assert "no_gap" in sizing.codes
    assert "Already at or better than the benchmark: nothing to gain here." in sizing.caveats
    assert size_it(pct(80, 1000), 0.08).gain == pytest.approx(0.0, abs=1e-9)


def test_guard_not_holds_sizes_on_like_for_like():
    seg = pct(300, 1000)  # 30% against 10% elsewhere: raw excess 200
    raw = size_it(seg, 0.10, days=90)
    assert raw.gain == pytest.approx(200.0) and not raw.overstated and raw.level_used == raw.level
    holds = size_it(seg, 0.10, days=90, guard="holds", like_for_like=0.19, rest_value=0.10)
    assert holds.gain == pytest.approx(200.0) and "like_for_like" not in holds.codes
    for label in ("partly", "mostly_mix", "reverses"):
        sizing = size_it(seg, 0.10, days=90, guard=label, like_for_like=0.02, rest_value=0.10)
        assert sizing.gain == pytest.approx(0.02 * 1000)  # L x sum(b)_seg
        assert sizing.raw_gain == pytest.approx(200.0) and sizing.overstated
        assert sizing.level_used == pytest.approx(0.12)
        assert sizing.codes[0] == "like_for_like"
        assert sizing.caveats[0] == "Part of the raw gap is mix, so this is sized like-for-like; the raw figure overstates it."
    # like-for-like against another benchmark: the level is the rest plus L
    typed = size_it(seg, 0.05, guard="mostly_mix", like_for_like=0.02, rest_value=0.10)
    assert typed.gain == pytest.approx((0.12 - 0.05) * 1000) and typed.raw_gain == pytest.approx(250.0)
    # a reversal leaves nothing to gain; "cannot compare" falls back on the raw gap and says so
    assert size_it(seg, 0.10, guard="reverses", like_for_like=-0.03, rest_value=0.10).gain == 0.0
    cannot = size_it(seg, 0.10, guard="cannot", like_for_like=0.02, rest_value=0.10)
    assert cannot.gain == pytest.approx(200.0) and cannot.codes == ("not_compared", "no_days")


def test_after_a_jump_the_run_rate_since_is_sized():
    since = pct(630, 1334)  # the caller passes the rows since the step and the days since
    sizing = size_it(since, 0.0616, days=21, since_jump=True)
    assert "since_jump" in sizing.codes
    assert "Sized on the run-rate since the step, not on the whole period." in sizing.caveats


def test_sizing_a_sum_uses_its_per_row_level():
    seg = total_of([120.0] * 50)  # detention cost: 120 per shipment on 50 shipments, others pay 80
    sizing = size_it(seg, 80.0, days=365)
    assert sizing.level == pytest.approx(120.0) and sizing.base == 50
    assert sizing.gain == pytest.approx(40.0 * 50) and sizing.money is None


@pytest.mark.parametrize(
    "seg, target",
    [
        (pct(0, 0), 0.1),
        (pct(5, 50), None),
        (pct(5, 50), float("nan")),
        (Sums.of(10, float("inf"), 10), 0.1),
        (total_of([]), 3.0),
        (Sums(), 1.0),
    ],
)
def test_sizing_without_a_level_or_a_benchmark_is_blank(seg, target):
    sizing = size_it(seg, target, days=30, unit_cost=5.0)
    assert not sizing.ok and sizing.gain == 0.0 and sizing.gain_half == 0.0 and sizing.per_year is None
    assert sizing.codes == ("no_level",) and sizing.money is None
    assert all(finite(v) for v in sizing.as_dict().values() if not isinstance(v, (list, dict)))


def test_sizing_survives_huge_and_tiny_numbers():
    big = size_it(Sums.of(1e9, 3e11, 1e12, 1e11, 3e11, 1e15), 0.1, days=365, unit_cost=1e6)
    assert big.gain == pytest.approx(2e11) and math.isfinite(big.money["per_year"])
    tiny = size_it(pct(3, 10_000_000), 1e-7, days=365)
    assert tiny.gain == pytest.approx(2.0)


# ---- the best quarter of peer volume ------------------------------------------------------------


def test_best_quarter_level_by_hand():
    peers = [pct(50, 1000), pct(240, 3000), pct(480, 4000), pct(400, 2000)]  # 5%, 8%, 12%, 20%
    # best first: 1,000 rows at 5% are not yet a quarter of 10,000; with the 3,000 at 8% they are
    assert best_quarter_level(peers) == pytest.approx(0.08)
    assert best_quarter_level(peers, better="higher") == pytest.approx(0.12)  # 2,000 at 20%, then 4,000 at 12%
    assert best_quarter_level(peers, quarter=0.10) == pytest.approx(0.05)  # exactly a tenth of the volume counts
    assert best_quarter_level(peers, quarter=0.101) == pytest.approx(0.08)


def test_thin_peers_do_not_set_the_benchmark():
    peers = [pct(50, 1000), pct(240, 3000), pct(480, 4000), pct(400, 2000)]
    lucky = [pct(0, 29), pct(0, 60)]  # under 30 rows; under 1% of peer volume
    assert best_quarter_level(peers + lucky) == pytest.approx(0.08)
    # a real peer counts with its volume: 3,000 rows at 0% and then 1,000 at 5% make a quarter of 13,000
    assert best_quarter_level(peers + [pct(0, 3000)]) == pytest.approx(0.05)
    assert best_quarter_level(peers + [pct(0, 3500)]) == pytest.approx(0.0)
    assert best_quarter_level([pct(0, 29), pct(1, 12)]) is None and best_quarter_level([]) is None
    assert best_quarter_level([pct(0, 0), Sums.of(50, float("nan"), 50)]) is None
    assert best_quarter_level([pct(3, 40)]) == pytest.approx(0.075)  # a single usable peer is the benchmark


def test_best_quarter_of_sums_is_per_row():
    peers = [total_of([10.0] * 100), total_of([20.0] * 100), total_of([30.0] * 200)]
    assert best_quarter_level(peers) == 10.0 and best_quarter_level(peers, better="higher") == 30.0


# ---- hot spots ----------------------------------------------------------------------------------


def table(rate=0.10, n=1000, rows="KBS", cols=("Reno", "Dallas", "Memphis")):
    return {(r, c): pct(rate * n, n) for r in rows for c in cols}


def test_one_bad_combination_is_a_hot_cell():
    cells = table()
    cells[("K", "Reno")] = pct(400, 1000)
    hot = {(h.row, h.col): h for h in hot_cells(cells, better="lower")}
    spot = hot[("K", "Reno")]
    assert spot.hot and spot.direction == 1 and spot.n == 1000
    assert spot.value == pytest.approx(0.40)
    assert spot.row_elsewhere == pytest.approx(0.10) and spot.col_elsewhere == pytest.approx(0.10)
    assert spot.gap_row == pytest.approx(0.30) and spot.gap_col == pytest.approx(0.30)
    se = math.sqrt(0.4 * 0.6 / 999 + 0.1 * 0.9 / 1999)
    assert spot.chance_row == pytest.approx(9 * chance_by_luck(0.30 / se), rel=1e-6)  # x the 9 cells scanned
    assert [key for key, h in hot.items() if h.hot] == [("K", "Reno")]
    # its neighbours look better than their own row or column only because of that one cell
    assert hot[("K", "Dallas")].gap_row == pytest.approx(-0.15) and not hot[("K", "Dallas")].hot
    assert hot[("B", "Dallas")].direction == 0


def test_a_whole_bad_row_is_a_stripe_not_a_hot_spot():
    cells = table()
    for col in ("Reno", "Dallas", "Memphis"):
        cells[("K", col)] = pct(400, 1000)
    hot = hot_cells(cells, better="lower")
    assert not any(h.hot for h in hot)
    k_reno = next(h for h in hot if (h.row, h.col) == ("K", "Reno"))
    assert k_reno.gap_row == pytest.approx(0.0) and k_reno.gap_col == pytest.approx(0.30)


def test_hot_cell_needs_thirty_rows_in_the_cell_and_elsewhere():
    cells = table()
    cells[("K", "Reno")] = pct(20, 29)
    assert not any(h.hot for h in hot_cells(cells, better="lower"))
    cells[("K", "Reno")] = pct(20, 30)
    assert [h.hot for h in hot_cells(cells, better="lower") if (h.row, h.col) == ("K", "Reno")] == [True]
    lonely = {("K", "Reno"): pct(400, 1000), ("K", "Dallas"): pct(2, 20), ("B", "Reno"): pct(100, 1000), ("B", "Dallas"): pct(100, 1000)}
    assert not any(h.hot for h in hot_cells(lonely))  # "K elsewhere" is only 20 rows


def test_hot_cell_must_be_likely_or_better_after_counting_the_cells_scanned():
    cells = table(n=400)
    cells[("K", "Reno")] = pct(62, 400)  # 15.5% against 10%: clear on its own, not among many cells
    spot = next(h for h in hot_cells(cells, m=1) if h.row == "K" and h.col == "Reno")
    alone = spot.chance_row
    assert alone < 0.10 and spot.hot
    m = math.ceil(0.10 / alone) + 1
    many = next(h for h in hot_cells(cells, m=m) if h.row == "K" and h.col == "Reno")
    assert many.chance_row == pytest.approx(min(1.0, alone * m)) and many.chance_row > 0.10 and not many.hot
    default = next(h for h in hot_cells(cells) if h.row == "K" and h.col == "Reno")
    assert default.chance_row == pytest.approx(min(1.0, alone * 9))  # default: the cells with 30+ rows


def test_direction_of_worse_follows_the_measure():
    cells = table()
    cells[("K", "Reno")] = pct(400, 1000)
    cells[("S", "Memphis")] = pct(10, 1000)  # far better than both
    by_key = lambda hot: sorted((h.row, h.col) for h in hot if h.hot)  # noqa: E731
    assert by_key(hot_cells(cells, better="lower")) == [("K", "Reno")]
    assert by_key(hot_cells(cells, better="higher")) == [("S", "Memphis")]
    assert by_key(hot_cells(cells)) == [("K", "Reno"), ("S", "Memphis")]  # no direction: either side


def test_pure_noise_tables_have_almost_no_hot_cells():
    rng = random.Random(3)
    tables = hot = 0
    for _ in range(60):
        cells = {(r, c): pct(sum(rng.random() < 0.12 for _ in range(150)), 150) for r in range(5) for c in range(6)}
        tables += 1
        hot += any(h.hot for h in hot_cells(cells))
    assert hot / tables <= 0.05  # 30 cells each, both comparisons needed, chance x 30


def test_combination_replaces_the_single_cut_when_hot_cells_hold_the_excess():
    cells = table()
    cells[("K", "Reno")] = pct(400, 1000)
    hot = hot_cells(cells, better="lower")
    combo = combination(cells, hot, row="K")
    # K: 600 late of 3,000 against 10% elsewhere: excess 300, all of it in K x Reno (400 - 100)
    assert combo.excess == pytest.approx(300.0) and combo.share == pytest.approx(1.0) and combo.replaces
    assert [(c.row, c.col) for c in combo.cells] == [("K", "Reno")]
    by_col = combination(cells, hot, col="Reno")
    assert by_col.excess == pytest.approx(300.0) and by_col.replaces
    assert combination(cells, hot, row="B").replaces is False  # B has no excess to speak of


def test_combination_needs_sixty_percent_in_at_most_three_cells():
    cells = table()
    cells[("K", "Reno")] = pct(300, 1000)
    cells[("K", "Dallas")] = pct(200, 1000)
    cells[("K", "Memphis")] = pct(200, 1000)
    hot = hot_cells(cells, better="lower")
    combo = combination(cells, hot, row="K")
    # K is 20% everywhere and 30% on Reno: excess 700 - 300 = 400, the hot cell holds 300 - 100 = 200
    assert [(c.row, c.col) for c in combo.cells] == [("K", "Reno")]
    assert combo.excess == pytest.approx(400.0) and combo.share == pytest.approx(0.5) and not combo.replaces
    assert combination(cells, hot, row="K", min_share=0.5).replaces
    # four hot cells that share the excess evenly: the best three hold 75%
    wide = table(cols=("a", "b", "c", "d", "e", "f", "g", "h"))
    for col in "abcd":
        wide[("K", col)] = pct(400, 1000)
    hot = hot_cells(wide, better="lower")
    assert sum(h.hot for h in hot) == 4
    combo = combination(wide, hot, row="K")
    assert len(combo.cells) == 3 and combo.share == pytest.approx(0.75) and combo.replaces
    assert combination(wide, hot, row="K", max_cells=2).share == pytest.approx(0.5)


def test_hot_spots_on_degenerate_tables():
    assert hot_cells({}) == []
    single = hot_cells({("a", "b"): pct(5, 50)})
    assert len(single) == 1 and not single[0].hot and single[0].row_elsewhere is None
    assert all(finite(getattr(single[0], f)) for f in single[0].__dataclass_fields__ if f not in ("row", "col"))
    empty = hot_cells({("a", "b"): pct(0, 0), ("a", "c"): pct(0, 0)})
    assert not any(h.hot for h in empty) and all(h.value is None for h in empty)
    assert combination({}, [], row="x") == combination({("a", "b"): pct(5, 50)}, [], row="zzz")
    flat = table()
    combo = combination(flat, hot_cells(flat), row="K")
    assert combo.share is None and combo.cells == () and not combo.replaces and combo.excess == pytest.approx(0.0, abs=1e-9)
    sums = {(r, c): total_of([float(10 + 30 * (r == "K" and c == "x"))] * 40) for r in "KB" for c in "xyz"}
    hot = hot_cells(sums, better="lower")
    assert [(h.row, h.col) for h in hot if h.hot] == [("K", "x")]  # a sum is judged per row
