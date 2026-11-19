"""app.stats, parts 9 and 10: number helpers (clean band edges, the time grain), the sentence
builders of design 2.11, plain words everywhere, and a sweep of degenerate inputs through every
public function: nothing raises, nothing comes back as NaN or infinity."""

from __future__ import annotations

import ast
import dataclasses
import inspect
import itertools
import math
import pathlib
import random
import re
import statistics

import pytest

from app import stats
from app.stats import (
    Sums,
    auto_grain,
    band_edges,
    grain_points,
    noise_label,
    size_it,
    time_verdict,
)

BANNED = ("p-value", "p value", "significant", "standard error", "null", "simpson", "blend")


def pct(hits, n):
    return Sums.of(n, hits, n, hits, hits, n)


def total_of(values):
    return Sums.of(len(values), math.fsum(values), saa=math.fsum(v * v for v in values), family="sum")


# ---- clean band edges (design 2.2) --------------------------------------------------------------


def clean_steps(width):
    """Steps of the form 1 / 2 / 2.5 / 5 x 10^k that are coarse for a window this wide."""
    k = math.floor(math.log10(width))
    return [lead * 10.0**power for power in (k - 2, k - 1, k, k + 1, k + 2) for lead in (1, 2, 2.5, 5) if lead * 10.0**power >= width / 10]


def is_multiple(value, step):
    return abs(value / step - round(value / step)) < 1e-9


def test_band_edges_by_hand():
    assert band_edges([12.7, 48.2, 103.9, 277.0]) == [10.0, 50.0, 100.0, 300.0]
    assert band_edges([0.012, 0.047, 0.11, 0.26]) == [0.01, 0.05, 0.1, 0.25]
    assert band_edges([1.37, 2.9, 4.4, 7.7]) == [1.5, 3.0, 4.5, 8.0]
    assert band_edges([340, 560, 910, 1200], lo=3, hi=9000) == [300.0, 600.0, 900.0, 1200.0]
    assert band_edges([123456, 234567, 345678, 456789]) == [100000.0, 250000.0, 350000.0, 450000.0]
    assert band_edges([-30.5, -12.2, 4.1, 18.9]) == [-30.0, -10.0, 5.0, 20.0]
    assert band_edges([1e-9, 3e-9, 5e-9, 9e-9]) == [1e-09, 3e-09, 5e-09, 1e-08]
    assert band_edges([1e12, 3e12, 5e12, 9e12]) == [1e12, 3e12, 5e12, 1e13]


def test_an_edge_never_moves_more_than_a_quarter_of_the_way_to_its_neighbour():
    quantiles = [12.7, 48.2, 103.9, 277.0]
    edges = band_edges(quantiles, lo=0.4, hi=1890.0)
    ends = [0.4] + quantiles + [1890.0]
    for i, edge in enumerate(edges, 1):
        reach = 0.25 * min(ends[i] - ends[i - 1], ends[i + 1] - ends[i])
        assert abs(edge - ends[i]) <= reach + 1e-9


@pytest.mark.parametrize("seed", range(30))
def test_band_edges_are_clean_increasing_and_never_empty(seed):
    rng = random.Random(seed)
    scale = 10.0 ** rng.uniform(-4, 9)
    shape = rng.choice(["skewed", "even", "tight", "negative"])
    if shape == "skewed":
        data = [scale * rng.lognormvariate(0, 1.2) for _ in range(400)]
    elif shape == "even":
        data = [scale * rng.uniform(0, 1) for _ in range(400)]
    elif shape == "tight":
        data = [scale * (100 + rng.gauss(0, 1)) for _ in range(400)]
    else:
        data = [scale * rng.gauss(0, 1) for _ in range(400)]
    quantiles = statistics.quantiles(data, n=5)  # the 20 / 40 / 60 / 80% points
    lo, hi = min(data), max(data)
    edges = band_edges(quantiles, lo=lo, hi=hi)
    assert 1 <= len(edges) <= 4
    assert all(b > a for a, b in itertools.pairwise(edges))  # strictly increasing
    assert all(lo < e <= hi for e in edges)  # the first and the last band hold rows
    assert all(math.isfinite(e) for e in edges)
    ends = [lo] + quantiles + [hi]
    assert len(edges) == 4  # well-separated quantiles each keep their edge
    for i, edge in enumerate(edges, 1):
        window = 0.5 * min(ends[i] - ends[i - 1], ends[i + 1] - ends[i])  # a quarter of the way, both sides
        assert abs(edge - ends[i]) <= window / 2 + 1e-9 * abs(edge)
        # clean: 0, or a multiple of a 1 / 2 / 2.5 / 5 x 10^k step that is coarse for the room it had
        assert edge == 0 or any(is_multiple(edge, step) for step in clean_steps(window)), (edge, window)
    # and each band still holds rows
    counts = [sum(a <= x < b for x in data) for a, b in itertools.pairwise([-math.inf] + edges + [math.inf])]
    assert all(c > 0 for c in counts)
    assert max(counts) <= 0.40 * len(data)  # still close to equal-count (20% each before snapping)


def test_band_edges_for_whole_numbers():
    assert band_edges([2.2, 3.7, 5.1, 8.8], whole=True) == [2.0, 4.0, 5.0, 9.0]
    assert band_edges([1, 2, 3, 4], whole=True, lo=1, hi=5) == [2.0, 3.0, 4.0]  # nothing sits below the smallest value
    assert band_edges([0.5, 0.5, 2.5, 2.5], whole=True, lo=0, hi=9) == [1.0, 2.0]  # x < 0.5 is x < 1 for whole numbers
    rng = random.Random(1)
    for _ in range(40):
        data = sorted(rng.randrange(0, rng.choice([12, 400, 90000])) for _ in range(300))
        edges = band_edges(statistics.quantiles(data, n=5), whole=True, lo=data[0], hi=data[-1])
        assert edges and all(float(e).is_integer() for e in edges)
        assert all(b > a for a, b in itertools.pairwise(edges)) and all(data[0] < e <= data[-1] for e in edges)


def test_band_edges_with_piled_up_values():
    assert band_edges([5, 5, 5, 5]) == [5.0]
    assert band_edges([0, 0, 0, 3], lo=0, hi=40) == [3.0]  # most rows are 0: one edge above them
    assert band_edges([0, 0, 0, 0], lo=0, hi=40) == [10.0]  # no cut point between the ends: one clean edge inside
    assert band_edges([7, 7, 7, 7], lo=7, hi=7) == [7.0]
    assert band_edges([3, 3, 4, 250], lo=3, hi=9000, whole=True) == [4.0, 200.0]
    assert band_edges([10, 10, 10, 20], lo=10, hi=20) == [20.0]  # an edge may sit on the largest value, never above


def test_band_edges_without_the_ends_do_not_cut_below_positive_numbers():
    # without lo, the first edge may not drift to 0: "< 0" would be an empty band
    assert band_edges([1, 10, 100, 1000]) == [1.0, 10.0, 100.0, 1000.0]
    assert band_edges([10, 90]) == [10.0, 100.0]  # 0 is within a quarter of the way from 10 to 90, but not taken
    assert band_edges([10, 90], lo=1, hi=95) == [10.0, 90.0]  # with the largest value known, 100 is out of reach
    assert band_edges([3.2]) == [3.0] and band_edges([-3.2]) == [-3.0]


def test_more_cut_points_than_bands_keeps_evenly_spaced_ones():
    deciles = [10, 20, 30, 40, 50, 60, 70, 80, 90]
    assert band_edges(deciles) == [20.0, 40.0, 60.0, 80.0]  # 5 bands of a fifth each, not the two ends
    assert band_edges(deciles, max_bands=3) == [30.0, 70.0]
    assert band_edges(deciles, max_bands=2) == [50.0]
    assert band_edges(deciles, max_bands=1) == [50.0]  # never empty
    assert len(band_edges(range(1, 100), max_bands=5)) == 4


@pytest.mark.parametrize(
    "quantiles, kwargs",
    [
        ([], {}),
        ([None, float("nan"), float("inf")], {}),
        (["x"], {}),
        ([], {"lo": None, "hi": None}),
    ],
)
def test_band_edges_are_empty_only_without_any_usable_number(quantiles, kwargs):
    assert band_edges(quantiles, **kwargs) == []


@pytest.mark.parametrize(
    "quantiles, kwargs",
    [
        ([], {"lo": 1, "hi": 9}),
        ([], {"lo": 4, "hi": 4}),
        ([], {"lo": 4}),
        ([0, 0, 0, 0], {}),
        ([0.0], {"lo": 0, "hi": 0}),
        ([1e-300, 2e-300], {}),
        ([1e140, 3e140], {}),
        ([5, 1, 3, 2], {"lo": 9, "hi": 0}),  # ends the wrong way round
        ([2, 2.0000000001], {}),
        ([float("nan"), 7], {"hi": 3}),
    ],
)
def test_band_edges_never_empty_never_nan(quantiles, kwargs):
    edges = band_edges(quantiles, **kwargs)
    assert edges and all(isinstance(e, float) and math.isfinite(e) for e in edges)
    assert all(b > a for a, b in itertools.pairwise(edges))


# ---- time grain ---------------------------------------------------------------------------------


def test_auto_grain_gives_eight_to_sixty_points():
    for days in range(8, 60 * 365):
        grain = auto_grain(days)
        assert 8 <= grain_points(days)[grain] <= 60, (days, grain)
    assert [auto_grain(d) for d in (30, 60, 61, 420, 421, 1826, 1827, 5478, 5479)] == [
        "day", "day", "week", "week", "month", "month", "quarter", "quarter", "year",
    ]  # fmt: skip


def test_auto_grain_edges():
    assert auto_grain(3) == "day" and auto_grain(0) == "day" and auto_grain(None) == "day"  # too short for 8 points
    assert auto_grain(400 * 365) == "year"  # too long for 60 yearly points
    assert auto_grain(float("nan")) == "day" and auto_grain(-5) == "day"
    assert grain_points(61) == {"day": 61, "week": 9, "month": 3, "quarter": 1, "year": 1}


def test_auto_grain_from_the_scan_counts():
    counts = {"day": 400, "week": 58, "month": 14, "quarter": 5, "year": 2}
    assert auto_grain(counts) == "week"  # the finest with at most 60 points
    assert auto_grain(counts, prefer="coarsest") == "month"  # the coarsest that still has 8
    assert auto_grain({"day": 900, "week": 130, "month": 30, "quarter": 10, "year": 3}, prefer="coarsest") == "quarter"
    assert auto_grain({"week": 3}) == "week" and auto_grain({}) == "day"
    assert auto_grain({"day": 500, "week": 80}) == "week"  # nothing fits: the coarsest known
    assert auto_grain(counts, least=4, most=10) == "quarter"


# ---- the sentences of design 2.11, word for word ------------------------------------------------


def test_standout_and_sum_sentences():
    assert stats.standout_sentence(
        "Kestrel on Reno", "47.2%", "6.2%", share="5.7%", volume="shipments", overall="8.5%", times="7.7", gap="+41 points"
    ) == (
        "Kestrel on Reno: 47.2% vs 6.2% elsewhere (7.7×, +41 points), 5.7% of shipments; overall 8.5%."
    )
    plain = stats.standout_sentence("XPO", "$310", "$240", share="12%", volume="shipments", overall="$248")
    assert plain == "XPO: $310 vs $240 elsewhere, 12% of shipments; overall $248."
    assert stats.sum_sentence("XPO", "12%", "shipments", "31%", "detention cost") == "XPO: 12% of shipments, 31% of detention cost."
    assert stats.concentration_sentence(4, 37, "lanes", "80%", "late shipments") == "4 of 37 lanes make up 80% of late shipments."
    assert stats.NOTHING_STANDS_OUT == "No single cut explains much."
    assert stats.same_rows_chip("XPO") == "mostly the same rows as XPO"
    assert stats.left_out_sentence(1204, "delivery date blank") == "1,204 rows left out: delivery date blank"


def test_change_and_bridge_sentences():
    assert stats.change_sentence(
        "Late rate", "6.6%", "12.4%", "+5.8 points", seg="Kestrel", contribution="+5.1 points", share="88%",
        offset_seg="Summit", offset="−0.3 points",
    ) == "Late rate went 6.6% → 12.4% (+5.8 points). Kestrel accounts for +5.1 points (88%); Summit offset −0.3 points."  # fmt: skip
    assert stats.change_sentence("Cost", "$1.2M", "$1.5M", "+$0.3M") == "Cost went $1.2M → $1.5M (+$0.3M)."
    assert (
        stats.change_sentence("Cost", "$1.2M", "$1.5M", "+$0.3M", seg="XPO", contribution="+$0.2M")
        == "Cost went $1.2M → $1.5M (+$0.3M). XPO accounts for +$0.2M."
    )
    assert stats.bridge_sentence(
        "+$310k", volume="$120k", mix="$40k", like_for_like="$150k", measure="cost", dims="lanes"
    ) == "Of the +$310k: $120k from more volume, $40k from volume moving to lanes where cost is higher, $150k from cost changing within them."
    assert stats.bridge_sentence(
        "+5.8 points", mix="+0.9", like_for_like="+4.9", measure="late rate", dims="carriers"
    ) == "Of the +5.8 points: +0.9 from volume moving to carriers where late rate is higher, +4.9 from late rate changing within them."


def test_guard_sentences():
    assert stats.reverses_sentence("Summit", "Kestrel", "lanes", 7, 9, "long-haul") == (
        "Careful: Kestrel looks worse than Summit overall but is better in 7 of 9 on the same lanes: Kestrel does more long-haul."
    )
    assert stats.mostly_mix_sentence("Kestrel", "8.1 points", "1.2 points", "lanes") == (
        "Kestrel: 8.1 points → 1.2 points on the same lanes: where it operates, not how it performs."
    )
    assert stats.holds_sentence("7.6 points", ["lanes", "service levels", "weeks"]) == (
        "Still 7.6 points worse on the same lanes, service levels, weeks."
    )
    assert stats.holds_sentence("7.6 points", ["lanes"], word="higher") == "Still 7.6 points higher on the same lanes."
    assert "partly where it operates" in stats.partly_mix_sentence("Kestrel", "8.1 points", "5.0 points", "lanes")
    assert stats.cannot_compare_sentence("Kestrel", "lanes") == (
        "No like-for-like: Kestrel and the rest share too few lanes."
    )
    hidden = stats.hidden_offset_sentence("Late rate", "+5 points", "−5 points", "lanes")
    assert hidden.startswith("Late rate looks flat, but two moves cancel: ")


def test_time_sentences():
    assert stats.trend_sentence("Late rate", "0.4 points", "4.8 points", 12, 58, 66) == (
        "Late rate climbed about 0.4 points per week, 4.8 points over 12 weeks; later weeks higher in 58 of 66 pairings."
    )
    assert stats.trend_sentence("Cost", "$3k", "$36k", 12, 60, 66, grain="month", direction=-1) == (
        "Cost fell about $3k per month, $36k over 12 months; later months lower in 60 of 66 pairings."
    )
    assert stats.jump_sentence("Late rate", "9 Mar", "6.6%", "12.4%") == (
        "Late rate stepped up around 9 Mar: 6.6% → 12.4%."
    )
    assert stats.jump_sentence("Late rate", "9 Mar", "12%", "7%", direction="down").startswith("Late rate stepped down around")
    assert stats.one_off_sentence("16 Feb", "31%", "8%") == "16 Feb was a one-off: 31% vs a usual 8%."
    latest = stats.one_off_sentence("16 Feb", "31%", "8%", back_to_normal=False)
    assert "back to normal" not in latest and latest.startswith("16 Feb stands apart: 31% vs a usual 8%")
    assert stats.no_pattern_sentence("Late rate", 9) == "Late rate: no clear pattern over these 9 weeks."


def test_hot_spot_bands_path_and_size_sentences():
    assert stats.hot_spot_sentence("Kestrel", "Reno", "47%", "8%", "6%") == (
        "Kestrel + Reno: 47% (Kestrel elsewhere 8%, others on Reno 6%)."
    )
    assert stats.bands_sentence("distance", "late rate", "4%", "under 200 mi", "15%", "1,000+ mi", more="longer") == (
        "The longer the distance, the higher the late rate: 4% (under 200 mi) to 15% (1,000+ mi)."
    )
    assert stats.path_sentence("31%", "late shipments", "4%", "shipments", ["XPO", "Reno–Dallas", "since 3 Mar"]) == (
        "31% of late shipments come from 4% of shipments: XPO → Reno–Dallas → since 3 Mar."
    )
    assert stats.size_sentence(
        "Kestrel on Reno", "the rest", "47%", "6%", "548", "late shipments", 56, annual="3,570", money_lo="$22k", money_hi="$45k"
    ) == (
        "If Kestrel on Reno matched the rest (47% → 6%): about 548 fewer late shipments in 56 days, 3,570 a year ($22k–$45k)."
    )
    short = stats.size_sentence("Kestrel", "the rest", "47%", "6%", "548", "late shipments", 21, per_week="183")
    assert short == (
        "If Kestrel matched the rest (47% → 6%): about 548 fewer late shipments in 21 days, 183 a week."
    )
    more = stats.size_sentence("Dock 4", "the best quarter", "70%", "90%", "200", "on-time loads", 90, direction="more", caveat="Assumes the rest of the year looks like these 90 days.")  # fmt: skip
    assert "about 200 more on-time loads in 90 days." in more and more.endswith("looks like these 90 days.")


def test_label_sentences_word_for_word():
    assert stats.solid_sentence(1334, 22159, 3, 3) == "Solid: 1,334 rows vs 22,159; worse in 3 of 3 weeks."
    assert stats.likely_sentence(7, 12) == "Likely real: clear gap, but held in only 7 of 12 weeks."
    assert stats.could_be_noise_sentence(41, "−2 points", "+9 points") == (
        "Could be noise: 41 rows; likely range −2 points to +9 points."
    )
    assert stats.too_few_rows_sentence(12, 880) == "Too few rows: 12 rows vs 880; 30 needed on each side."


def test_counts_agree_in_number():
    assert stats.solid_sentence(1, 22159, 1, 1) == "Solid: 1 row vs 22,159; worse in 1 of 1 week."
    assert stats.solid_sentence(2, 1, 0, 2, grain="day") == "Solid: 2 rows vs 1; worse in 0 of 2 days."
    assert stats.likely_sentence(1, 1, grain="month") == "Likely real: clear gap, but held in only 1 of 1 month."
    assert stats.could_be_noise_sentence(1) == "Could be noise: 1 row."
    assert stats.too_few_rows_sentence(1, 500) == "Too few rows: 1 row vs 500; 30 needed on each side."
    assert stats.left_out_sentence(1, "weight blank") == "1 row left out: weight blank"
    assert stats.left_out_sentence("1", "weight blank") == "1 row left out: weight blank"  # counts may arrive as text
    assert stats.concentration_sentence(1, 12, "carriers", "83%", "cost") == "1 of 12 carriers makes up 83% of cost."
    assert stats.no_pattern_sentence("Cost", 1, grain="month") == "Cost: no clear pattern over this 1 month."
    one_day = stats.size_sentence("XPO", "the rest", "9%", "6%", "3", "late shipments", 1)
    assert one_day.endswith(" in 1 day.") and "1 days" not in one_day
    few = noise_label(1, 500, 3.0)
    assert few.text == "Too few rows: 1 row vs 500; 30 needed on each side."
    assert few.why[0].startswith("Only 1 row vs 500:")
    two = noise_label(400, 500, 5.0, same_side=2, periods=2, grain="quarter")
    assert two.text == "Solid: 400 rows vs 500; worse in 2 of 2 quarters."
    assert size_it(pct(9, 100), 0.05, days=1).caveats[0] == "Only 1 day of data: shown per week, not per year."
    assert time_verdict([3.0]).noise("day").text == "Too few days to say: 1 complete; a pattern needs at least 6."


# ---- plain words --------------------------------------------------------------------------------


def every_sentence():
    """One call of every text-producing path, with ordinary arguments."""
    out = [
        stats.standout_sentence("XPO", "30%", "10%", share="12%", volume="shipments", overall="12%", times="3", gap="+20 points"),
        stats.sum_sentence("XPO", "12%", "shipments", "31%", "cost"),
        stats.concentration_sentence(4, 37, "lanes", "80%", "cost"),
        stats.change_sentence("Cost", "1", "2", "+1", seg="XPO", contribution="+1", share="100%", offset_seg="DHL", offset="0"),
        stats.bridge_sentence("+1", volume="0.2", mix="0.3", like_for_like="0.5", measure="cost", dims="lanes"),
        stats.reverses_sentence("A", "B", "lanes", 3, 4, "long-haul"),
        stats.mostly_mix_sentence("XPO", "8", "1", "lanes"),
        stats.partly_mix_sentence("XPO", "8", "5", "lanes"),
        stats.holds_sentence("7", ["lanes", "weeks"]),
        stats.cannot_compare_sentence("XPO", "lanes"),
        stats.hidden_offset_sentence("Cost", "+5", "−5", "lanes"),
        stats.trend_sentence("Cost", "1", "12", 12, 60, 66),
        stats.jump_sentence("Cost", "9 Mar", "1", "2"),
        stats.one_off_sentence("9 Mar", "9", "2"),
        stats.one_off_sentence("9 Mar", "9", "2", back_to_normal=False),
        stats.no_pattern_sentence("Cost", 12),
        stats.hot_spot_sentence("XPO", "Reno", "47%", "8%", "6%"),
        stats.bands_sentence("distance", "cost", "1", "short", "9", "long"),
        stats.path_sentence("31%", "late shipments", "4%", "shipments", ["XPO", "Reno"]),
        stats.size_sentence("XPO", "the rest", "9%", "6%", "30", "late shipments", 56, annual="200", money_lo="$1", money_hi="$2"),
        stats.same_rows_chip("XPO"),
        stats.left_out_sentence(12, "date blank"),
        stats.solid_sentence(100, 900),
        stats.NOTHING_STANDS_OUT,
        *stats.LABEL_NAMES.values(),
        *stats.GUARD_NAMES.values(),
    ]
    pairings = stats.mann_whitney([1, 2, 3, 4, 5, 6], [4, 5, 6, 7, 8, 9])
    for z, extra in itertools.product(
        (0.5, 2.0, 3.0, 9.0),
        (
            {},
            {"m": 40},
            {"same_side": 3, "periods": 3},
            {"same_side": 1, "periods": 4},
            {"same_side": 11, "periods": 12},
            {"same_side": 8, "periods": 12},
            {"same_side": 5, "periods": 12},
            {"pairings": pairings},
            {"pairings": pairings, "agrees": False},
            {"swing": 6.0},
            {"swing": 1.5},
            {"lo": "1", "hi": "2", "m": 12},
        ),
    ):
        for rows in (500, 12):
            label = noise_label(rows, 900, z, **extra)
            out += [label.text, *label.why]
    for series in ([1, 2, 3], [3.0] * 14, list(range(14)), [1, 2, 1, 2, 9, 9, 8, 9, 9, 8, 9, 9], [5, 6, 5, 6, 5, 40, 5, 6, 5, 6, 5, 6, 5, 6]):
        out.append(time_verdict(series).noise("week").text)
    for guard in (None, "holds", "partly", "mostly_mix", "reverses", "cannot"):
        for days in (None, 5, 60, 400):
            out += size_it(pct(30, 100), 0.1, days=days, guard=guard, like_for_like=0.05, rest_value=0.1, since_jump=True).caveats
    out += size_it(pct(1, 100), 0.1, days=9).caveats + size_it(pct(0, 0), 0.1).caveats
    return out


def test_every_sentence_is_plain_english():
    sentences = every_sentence()
    assert len(sentences) > 150
    for text in sentences:
        low = text.lower()
        assert not any(word in low for word in BANNED), text
        assert "none" not in low.split() and "nan" not in low.split() and "inf" not in low, text
        assert "  " not in text and text == text.strip(), text
        assert text[0].isupper() or text[0].isdigit() or text.startswith("mostly the same rows"), text
        assert " 1 rows" not in text and " 1 weeks" not in text and " 1 days" not in text, text


def test_no_jargon_in_any_text_the_module_can_produce():
    # every piece of text in the source that is not a docstring, including f-string parts
    source = pathlib.Path(stats.__file__).read_text()
    tree = ast.parse(source)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef)) and ast.get_docstring(node, clean=False) is not None:
            docstrings.add(id(node.body[0].value))
    words = BANNED + ("variance", "deviation", "z-score", "hypothesis", "outlier", "median", "probability", "statistic")
    texts = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings]
    assert len(texts) > 200
    for text in texts:
        assert not any(word in text.lower() for word in words), text


# ---- degenerate inputs: nothing raises, nothing is NaN or infinite --------------------------------

ODD_SUMS = [
    Sums(),
    Sums.of(0),
    pct(0, 0),
    pct(0, 1),
    pct(1, 1),
    pct(2, 2),
    pct(0, 50),
    pct(50, 50),
    pct(7, 40),
    Sums.of(10, 5.0, 0.0, 5.0, 0.0, 0.0),  # rows, but nothing underneath
    Sums.of(10, -5.0, 10.0, 25.0, -5.0, 10.0),  # a negative top part
    Sums.of(10, 5.0, -10.0, 25.0, -5.0, 10.0),  # a negative bottom part
    Sums.of(1, float("nan"), 1.0),
    Sums.of(5, float("inf"), 5.0, 1.0, 1.0, 5.0),
    Sums.of(3, 1e200, 3.0, 1e300, 1e200, 3.0),
    Sums.of(1000, 3e14, 1e3, 9.1e25, 3e14, 1e3),  # huge values
    Sums.of(10**7, 3.0, 1e7, 3.0, 3.0, 1e7),  # a tiny rate
    total_of([]),
    total_of([5.0]),
    total_of([4.0, 4.0, 4.0]),
    total_of([-3.0, 8.0, 1e9]),
    Sums.centred(4, 0.0, 4.0, 0.0, 0.0, 4.0, 0.25),
    Sums.centred(0, None, None, None, None, None, 2.0),
    Sums.centred(3, 1.0, 3.0, 2.0, 1.0, 3.0, None),
]

ODD_SERIES = [
    [],
    [None],
    [1.0],
    [1.0, 1.0],
    [2.0] * 5,
    [2.0] * 13,
    [0.0] * 40,
    [float("nan")] * 12,
    [float("inf"), 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
    [1e12, 1e12 + 1, 1e12 - 1, 1e12, 1e12 + 2, 1e12, 1e12 - 2, 1e12 + 1, 1e12, 1e12, 1e12 + 1, 1e12 - 1],
    [1e-12, 2e-12, 1e-12, 3e-12, 1e-12, 2e-12, 5e-12, 1e-12, 2e-12, 1e-12, 2e-12, 1e-12],
    [1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2, 2],
    [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1e9],
    ["a", None, 3, 4.5, True, 6, 7, 8, 9, 10],
    list(range(500)),
]


def numbers_in(obj, depth=0):
    """Every number anywhere inside a result (dataclasses, dicts, lists, tuples)."""
    if isinstance(obj, bool) or obj is None or isinstance(obj, str) or depth > 6:
        return
    if isinstance(obj, (int, float)):
        yield obj
    elif dataclasses.is_dataclass(obj):
        for field in dataclasses.fields(obj):
            yield from numbers_in(getattr(obj, field.name), depth + 1)
    elif isinstance(obj, dict):
        for value in obj.values():
            yield from numbers_in(value, depth + 1)
    elif isinstance(obj, (list, tuple)):
        for value in obj:
            yield from numbers_in(value, depth + 1)


def check(result):
    for value in numbers_in(result):
        assert math.isfinite(value), result
    return result


def test_sums_methods_on_odd_groups():
    for s in ODD_SUMS:
        for value in (s.value(), s.variance(), s.uncertainty(), s.weight, s.hits, s.misses):
            assert value is None or math.isfinite(value), s
        check(s.as_dict())
        check(s.per_row())
        check(s.complement())
        check(s.recentred(1.5))
        assert isinstance(s.looks_like_percent(), bool) and s.family in ("sum", "rate")
    for s, t in itertools.product(ODD_SUMS, repeat=2):
        check(s + t)
        check(s - t)
        assert s.share(t) is None or math.isfinite(s.share(t))
        assert s.top_share(t) is None or math.isfinite(s.top_share(t))
    check(Sums.total(ODD_SUMS))
    check(sum(ODD_SUMS[:6]))


def test_segment_functions_on_odd_groups():
    for seg, total in itertools.product(ODD_SUMS, repeat=2):
        gap = check(stats.segment_vs_rest(seg, total))
        assert isinstance(gap.eligible, bool) and gap.score >= 0 and isinstance(gap.big_gap(), float)
        check(gap.as_dict())
        label = stats.segment_noise(gap, m=7, same_side=3, periods=8)
        assert label.label in ("solid", "likely", "noise", "few") and label.text.endswith(".")
        check(label.as_dict())
        check(stats.rescore_outside(seg, total, total, seg))
        assert stats.overlap_share(seg, total) is None or math.isfinite(stats.overlap_share(seg, total))
        check(stats.change_gap(seg, total, per_a=0, per_b=3))
        check(stats.change_noise(seg, total, a_periods=[1, 2, None], b_periods=[]).as_dict())
        check(stats.size_it(seg, total.value(), days=30, unit_cost=2.0))
        check(stats.size_it(seg, 0.1, days=0, guard="partly", like_for_like=float("nan"), rest_value=None))
    assert math.isfinite(stats.dimension_spread(ODD_SUMS)) and stats.dimension_spread([]) == 0.0
    assert stats.dimension_spread(ODD_SUMS, pct(5, 0)) == 0.0
    assert stats.excess_kept(None, 3.0) is None and stats.excess_kept(1.0, 0.0) is None
    assert stats.best_quarter_level(ODD_SUMS) is None or math.isfinite(stats.best_quarter_level(ODD_SUMS))
    assert stats.path_stop(0, None, float("nan"), float("nan")) == "label"
    assert stats.path_stop(1, "solid", None, 0.5, 0.0) == "rows" and stats.path_stop(9, "solid", 1e9, 1.0) == "depth"
    check(stats.concentration([None, float("nan"), -3, 0])) and check(stats.concentration([]))
    assert stats.ordered_bands([]) is None and stats.ordered_bands([1, None, 3, 4]) is None and stats.ordered_bands([2, 2, 2, 2]) is None


def test_noise_functions_on_odd_input():
    for z in (None, float("nan"), float("inf"), -1.0, 0.0, 1e308, "x"):
        chance = stats.chance_by_luck(z)
        assert chance is None or 0.0 <= chance <= 1.0
        for extra in ({}, {"same_side": None, "periods": 0}, {"same_side": 9, "periods": 3}, {"swing": float("nan")}, {"m": 0}, {"m": None}, {"chance": 7.0}):
            label = noise_label(None, float("nan"), z, **extra)
            assert label.label == "few" and isinstance(label.text, str)
            check(noise_label(100, 100, z, **extra).as_dict())
    for k, t in itertools.product((None, -3, 0, 1, 5, 10**6, 2.5, float("nan")), repeat=2):
        assert 0.0 <= stats.sign_test(k, t) <= 1.0
    for a, b in itertools.product(ODD_SERIES[:12], repeat=2):
        result = check(stats.mann_whitney(a, b))
        assert 0.0 <= result.chance <= 1.0
        assert stats.usual_swing(a) is None or math.isfinite(stats.usual_swing(a))
        ratio = stats.swing_ratio(3.0, a)
        assert ratio is None or math.isfinite(ratio)
    assert stats.swing_ratio(None, [1, 2, 3, 4, 5, 6, 7, 8, 9]) is None
    assert stats.swing_ratio(5.0, [2.0] * 9) == stats.BIG and stats.swing_ratio(0.0, [2.0] * 9) == 0.0
    assert stats.count_same_side([], 1.0) == (0, 0) and stats.same_side_periods({}, {}, None) == (0, 0)
    assert stats.same_side_periods({1: pct(0, 0)}, {1: pct(0, 0), 2: Sums()}, float("nan")) == (0, 0)
    assert stats.finest_grain({}) is None and stats.finest_grain({"day": [], "week": [None], "month": [float("nan"), 40]}) == "month"


def test_bridge_and_guard_on_odd_groups():
    for a, b in itertools.product(ODD_SUMS, repeat=2):
        check(stats.bridge({"x": a, "y": b}, {"x": b, "z": a}))
        check(stats.bridge({"x": a}, {"x": b}, per_a=0, per_b=float("nan")).as_dict(total=True))
        guard = check(stats.like_for_like_guard({"x": a, "y": b}, {"x": b, "y": a}))
        assert guard.label in stats.GUARD_NAMES
        check(stats.contributions({"x": a, "y": 3.0, "z": None}, {"x": b, "w": float("inf")}, per_a=0))
        share = stats.comparable_share({"x": a}, {"x": b})
        assert share is None or 0.0 <= share <= 1.0
    check(stats.combine_guards({i: stats.like_for_like_guard({"x": a}, {"x": pct(7, 40)}) for i, a in enumerate(ODD_SUMS)}))
    assert stats.round_to_total([float("nan"), None, float("inf"), 1e300, "x"]) == [0.0] * 5
    assert stats.round_to_total([1.26, 2.24], digits=1, total=float("nan")) == [1.3, 2.2]
    assert all(math.isfinite(v) for v in stats.round_to_total([1e15 + 0.5, -1e15, 0.5], digits=-3))
    start, steps, end = stats.round_bridge(None, [None, 1.5], float("nan"), 2)
    assert (start, end) == (0.0, 0.0) and sum(steps) == 0.0


def test_time_functions_on_odd_series():
    for series in ODD_SERIES:
        verdict = check(time_verdict(series, partial=[False, True], rows=[1, None, "x"], min_rows=1))
        assert verdict.kind in ("jump", "rise", "fall", "one_off", "none")
        check(verdict.as_dict()) and check(verdict.noise().as_dict())
        check(stats.mann_kendall(series))
        check(stats.pettitt(series))
        check(stats.one_offs(series, split=3, slope=float("nan")))
        check(stats.one_offs(series, split=-1))
    assert stats.hollow_periods([1, None], [0]) == [False]  # a single period has no usual share to stand out from
    assert stats.hollow_periods([0, 0], [0, 0]) == [False, False]


def test_two_dimension_functions_on_odd_groups():
    cells = {(i % 4, i % 3): s for i, s in enumerate(ODD_SUMS)}
    hot = stats.hot_cells(cells, better="lower", m=0)
    for cell in hot:
        check(cell)
    check(stats.combination(cells, hot, row=1))
    check(stats.combination(cells, hot, col=2, total=Sums()))
    check(stats.combination(cells, hot))  # neither a row nor a column named


# ---- numbers at the edge of what a float holds (regression: these raised or gave NaN) -------------


def test_numbers_at_the_edge_of_what_a_float_holds():
    tiny = Sums.of(10, 1.0, 5e-324, 1.0, 1.0, 1.0)  # a bottom part whose square is 0
    assert tiny.value() is None and tiny.variance() is None and tiny.uncertainty() is None
    check(stats.segment_vs_rest(tiny, tiny + pct(5, 50)))
    check(stats.segment_vs_rest(pct(5, 50), pct(5, 50) + tiny, rest=tiny))
    assert stats.dimension_spread([tiny, pct(3, 30)]) == 0.0
    assert stats.like_for_like_guard({1: tiny, 2: pct(3, 30)}, {1: pct(5, 50), 2: tiny}).label in stats.GUARD_NAMES
    check(stats.hot_cells({(0, 0): tiny, (0, 1): pct(3, 30), (1, 0): pct(4, 40), (1, 1): pct(5, 50)}))
    # a side's length so small that dividing by it overflows
    change = check(stats.change_gap(total_of([1.0, 2.0]), total_of([3.0]), per_a=1e-200, per_b=1e-200))
    assert change.se is None and change.z is None
    assert stats.change_gap(total_of([1.0, 2.0]), total_of([3.0]), per_a=-2, per_b=0).delta == 0.0  # unusable: taken as 1
    moved = check(stats.contributions({"x": 1e149, "y": -1e149}, {"x": -1e149}, per_a=1e-200))
    assert [(c.key, c.tag) for c in moved.items] == [("x", "new")]
    # a rate too large to carry through the bridge: blank, not NaN
    wild = stats.bridge({"x": Sums.of(5, 1e149, 1e-160, 1.0, 1.0, 1.0)}, {"x": Sums.of(5, -1e149, 1e-160, 1.0, 1.0, 1.0)})
    assert not wild.ok and wild.delta is None and wild.segments == () and check(wild)
    mixed = check(stats.bridge({"x": total_of([1e140] * 3), "y": pct(1, 2)}, {"x": pct(2, 3), "y": total_of([-1e140])}))
    assert mixed.family == "sum"
    assert stats.size_it(pct(30, 100), 0.1, days=5e-324).per_week is None
    assert stats.band_edges([5e-324, 1e-308]) == [5e-324, 1e-308] and stats.band_edges([1e149, 9e149]) == [1e149, 1e150]
    assert stats.round_to_total([1.26, 2.24], digits=400) == [1.26, 2.24]  # decimals capped at what a float carries
    assert stats.round_to_total([1.26, 2.24], digits=-400) == [0.0, 0.0] and stats.round_to_total([1.26], digits=None) == [1.0]


def odd_number(rng):
    kind = rng.random()
    if kind < 0.15:
        return 0.0
    if kind < 0.3:
        return rng.choice([1e-150, 1e-12, 1e12, 1e149, 5e-324, 1e-308, 1.7e308, float("nan"), float("inf"), -float("inf")])
    return rng.choice([-1, 1, 1, 1]) * 10 ** rng.uniform(-14, 14)


def odd_sums(rng):
    n = rng.choice([0, 1, 2, 3, 29, 30, 1000, 10**9, 2**53, 2.5, -4])
    kind = rng.random()
    if kind < 0.25:
        return Sums.of(n, odd_number(rng), family="sum", saa=abs(odd_number(rng)))
    if kind < 0.35:
        return Sums.centred(n, odd_number(rng), odd_number(rng), abs(odd_number(rng)), odd_number(rng), abs(odd_number(rng)), odd_number(rng))
    return Sums.of(n, odd_number(rng), odd_number(rng), abs(odd_number(rng)), odd_number(rng), abs(odd_number(rng)))


def test_random_extreme_inputs_never_raise_and_never_give_nan():
    rng = random.Random(2026)
    for _ in range(250):
        a, b, c, d = (odd_sums(rng) for _ in range(4))
        series = [odd_number(rng) for _ in range(rng.randrange(0, 30))]
        other = [odd_number(rng) for _ in range(rng.randrange(0, 16))]
        for s in (a, b):
            check([s.value(), s.variance(), s.uncertainty(), s.share(c), s.top_share(c), s.spread_about(odd_number(rng))])
            check([s.per_row(), s.complement(), s.recentred(odd_number(rng)), s + c, s - c])
        gap = check(stats.segment_vs_rest(a, b))
        check(stats.segment_vs_rest(a, b, rest=c, percent=rng.choice([None, True, False])))
        check(stats.segment_noise(gap, m=rng.choice([1, 40, 0, -3, 10**9]), same_side=rng.choice([None, 3]), periods=rng.choice([None, 8])).as_dict())
        check([stats.luck_z(a, b), stats.dimension_spread([a, b, c], rng.choice([None, d])), stats.overlap_share(a, b)])
        check(stats.change_gap(a, b, per_a=odd_number(rng), per_b=odd_number(rng)))
        check(stats.change_noise(a, b, a_periods=series, b_periods=other, per_a=odd_number(rng)).as_dict())
        check(stats.contributions({1: a, 2: odd_number(rng), 3: c}, {1: b, 3: odd_number(rng), 4: d}, per_a=odd_number(rng)))
        bridged = check(stats.bridge({1: a, 2: b, 3: c}, {1: d, 2: c, 4: a}, per_a=odd_number(rng), per_b=odd_number(rng)))
        check([bridged.as_dict(True), bridged.as_dict(False), [seg.as_dict(True) for seg in bridged.segments]])
        guard = check(stats.like_for_like_guard({1: a, 2: b, 3: c}, {1: d, 2: c, 4: a}, se=rng.choice([None, odd_number(rng)])))
        check(stats.combine_guards({"x": guard, "y": stats.like_for_like_guard({1: a, 2: b}, {1: c, 2: d})}))
        check(stats.round_to_total(series, rng.choice([-3, 0, 2, 9, -20, 30]), rng.choice([None, odd_number(rng)])))
        check(stats.round_bridge(odd_number(rng), series, odd_number(rng), rng.choice([-3, 0, 2, 9])))
        check([stats.mann_whitney(series, other), stats.swing_ratio(odd_number(rng), series), stats.sign_test(odd_number(rng), odd_number(rng))])
        check(noise_label(odd_number(rng), odd_number(rng), odd_number(rng), m=odd_number(rng), same_side=odd_number(rng), periods=odd_number(rng), swing=odd_number(rng)).as_dict())
        verdict = check(time_verdict(series, partial=[rng.random() < 0.1 for _ in series], rows=other, min_rows=rng.choice([None, 5])))
        check([verdict.as_dict(), verdict.noise().as_dict(), stats.one_offs(series, split=rng.choice([None, 3]), slope=odd_number(rng))])
        check(stats.size_it(a, odd_number(rng), days=odd_number(rng), guard=rng.choice([None, "partly", "cannot"]), like_for_like=odd_number(rng), rest_value=odd_number(rng), unit_cost=odd_number(rng)))
        cells = {(i % 3, i % 2): s for i, s in enumerate([a, b, c, d, a, c])}
        hot = check(stats.hot_cells(cells, better=rng.choice([None, "lower", "higher"]), m=rng.choice([None, 0, 50])))
        check(stats.combination(cells, hot, row=rng.choice([0, 1, 9])))
        check(stats.best_quarter_level([a, b, c, d]))
        edges = stats.band_edges(series, lo=rng.choice([None, odd_number(rng)]), hi=rng.choice([None, odd_number(rng)]), whole=rng.random() < 0.3)
        assert all(math.isfinite(e) for e in edges) and all(y > x for x, y in itertools.pairwise(edges))
        assert auto_grain(rng.choice([odd_number(rng), {"day": odd_number(rng), "week": odd_number(rng)}, None])) in stats.GRAINS


# ---- the API list in the module docstring is what the code really offers ------------------------


def listed_parameters(doc, name):
    """[(parameter, default text or None)] as the docstring's API list gives them for `name`."""
    found = re.search(rf"(?<![\w.]){re.escape(name)}\(", doc)
    assert found, f"{name} is missing from the API list"
    depth, start, parts = 1, found.end(), []
    for i in range(found.end(), len(doc)):
        ch = doc[i]
        depth += ch in "([{"
        depth -= ch in ")]}"
        if depth == 0 or (ch == "," and depth == 1):
            parts.append(doc[start:i])
            start = i + 1
        if depth == 0:
            break
    out = []
    for part in parts:
        text = " ".join(part.split())
        if text:
            head, _, default = text.partition("=")
            out.append((head.strip().lstrip("*") or "*", default.strip() or None))
    return out


def test_docstring_lists_the_public_api_exactly():
    doc = stats.__doc__.split("Public API", 1)[1]
    tree = ast.parse(pathlib.Path(stats.__file__).read_text())
    public = [n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and not n.name.startswith("_")]
    assert len(public) > 80
    for name in public:
        obj = getattr(stats, name)
        if inspect.isclass(obj):
            assert re.search(rf"(?<![\w.]){name}\b", doc), name
            for field in dataclasses.fields(obj):
                assert re.search(rf"\b{field.name}\b", doc), (name, field.name)
            continue
        actual, star = [], False
        for param in inspect.signature(obj).parameters.values():
            if param.kind is param.KEYWORD_ONLY and not star:
                actual.append(("*", None))
                star = True
            actual.append((param.name, param.default))
        listed = listed_parameters(doc, name)
        assert [n for n, _ in listed] == [n for n, _ in actual], name
        for (param, shown), (_, default) in zip(listed, actual):
            if shown is None:
                continue
            try:
                value = ast.literal_eval(shown)
            except (ValueError, SyntaxError):
                value = getattr(stats, shown)  # a named constant such as GRAINS
            assert value == default and default is not inspect.Parameter.empty, (name, param, shown, default)
    for method in ("of", "centred"):
        listed = [n for n, _ in listed_parameters(doc, f"Sums.{method}")]
        actual = list(inspect.signature(getattr(Sums, method)).parameters)
        assert [n for n in listed if n != "*"] == actual, method
    for constant in ("SOLID", "LIKELY", "NOISE", "FEW", "HOLDS", "PARTLY", "MOSTLY_MIX", "REVERSES", "CANNOT", "LABEL_NAMES", "GUARD_NAMES", "GRAINS", "BIG"):
        assert constant in doc and hasattr(stats, constant)
