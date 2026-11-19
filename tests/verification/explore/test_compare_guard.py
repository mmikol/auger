"""The like-for-like guard (design 2.6) and the hot-spot test (design 2.10) on tables whose answer
is known by construction: a gap that is all mix, one that reverses, one that holds; a hot cell and
a stripe that is none."""

from __future__ import annotations

import pytest

from app import explore
from tests.helpers import add_table

LATE = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}}
K = {"col": "carrier", "op": "=", "value": "K"}


def build(case, cells: dict, name: str = "shipments") -> str:
    """A table from {(carrier, lane): (rows, late rows)}; lateness is spread evenly inside a cell."""
    rows = []
    for (carrier, lane), (count, late) in cells.items():
        rows += [[carrier, lane, "yes" if i < late else "no"] for i in range(count)]
    return add_table(case, name, ["carrier", "lane", "late"], rows, types={"late": "bool"})


def ask(case, nid, **changes):
    return explore.explore(case, {"node": nid, "measure": LATE, "dims": [{"col": "carrier"}, {"col": "lane"}], **changes})


def like_for_like(cells: dict, carrier: str = "K") -> tuple[float, float]:
    """(raw gap, L) of a carrier against the others over the lanes: L = sum of 1/2 (w_rest + w_seg) (r_seg - r_rest)."""
    lanes = sorted({lane for _, lane in cells})
    mine = {lane: cells[(carrier, lane)] for lane in lanes}
    rest = {lane: tuple(sum(cells[key][i] for key in cells if key[1] == lane and key[0] != carrier) for i in (0, 1)) for lane in lanes}
    n_mine, n_rest = sum(n for n, _ in mine.values()), sum(n for n, _ in rest.values())
    gap = sum(late for _, late in mine.values()) / n_mine - sum(late for _, late in rest.values()) / n_rest
    like = sum(0.5 * (mine[lane][0] / n_mine + rest[lane][0] / n_rest) * (mine[lane][1] / mine[lane][0] - rest[lane][1] / rest[lane][0])
               for lane in lanes)  # fmt: skip
    return gap, like


ALL_MIX = {("K", "hard"): (3200, 960), ("K", "easy"): (800, 40), ("M", "hard"): (800, 240), ("M", "easy"): (3200, 160),
           ("N", "hard"): (800, 240), ("N", "easy"): (3200, 160)}  # fmt: skip
REVERSES = {("K", "hard"): (3200, 800), ("K", "easy"): (800, 24), ("M", "hard"): (800, 240), ("M", "easy"): (3200, 160),
            ("N", "hard"): (800, 240), ("N", "easy"): (3200, 160)}  # fmt: skip
HOLDS = {("K", "hard"): (2000, 800), ("K", "easy"): (2000, 400), ("M", "hard"): (2000, 400), ("M", "easy"): (2000, 100),
         ("N", "hard"): (2000, 400), ("N", "easy"): (2000, 100)}  # fmt: skip


@pytest.mark.parametrize(
    "cells, label, text",
    [
        (ALL_MIX, "mostly_mix", "K: +15.0 points → +0.0 points on the same lane: where it operates, not how it performs."),
        (REVERSES, "reverses", "Careful: K looks worse than everything else overall but is better in 2 of 2 on the same lane: "
                               "K does more hard."),
        (HOLDS, "holds", "Still 17.5 points worse on the same lane."),
    ],
    ids=["all mix", "reverses", "holds"],
)  # fmt: skip
def test_the_guard_of_the_path_against_everything_else(case, cells, label, text):
    out = ask(case, build(case, cells), path=[K])
    guard = out["here"]["guard"]
    gap, like = like_for_like(cells)
    assert (guard["label"], guard["text"], guard["dim"]) == (label, text, {"col": "lane"})
    assert guard["gap"] == pytest.approx(gap) and guard["like_for_like"] == pytest.approx(like, abs=1e-12)
    assert guard["mix"] == pytest.approx(gap - like) and guard["comparable"] == pytest.approx(0.4 if cells is not HOLDS else 1.0)
    assert guard["checked"] == ["lane"] and guard["held"] == (["lane"] if label == "holds" else [])
    assert out["here"]["noise"]["label"] == "solid"  # the raw gap is real; the guard says what it is made of
    compared = ask(case, build(case, cells, "again"), path=[K], compare={"kind": "rest"})
    assert compared["compare"]["guard"] == guard
    if label == "reverses":
        assert compared["standouts"][0]["kind"] == "caution" and compared["standouts"][0]["sentence"] == text


def test_a_standout_carries_its_guard_and_the_top_level_has_none(case):
    cells = {(carrier, lane): (2000, 600 if carrier == "K" else 200) for carrier in "KMN" for lane in ("hard", "easy")}
    out = ask(case, build(case, cells))
    assert out["here"]["guard"] is None
    (told,) = out["standouts"]
    gap, like = like_for_like(cells)
    assert told["kind"] == "segment" and told["filter"] == K and told["guard"]["label"] == "holds"
    assert told["guard"]["like_for_like"] == pytest.approx(like) and told["guard"]["gap"] == pytest.approx(gap) == pytest.approx(0.2)
    assert told["guard"]["text"] == "Still 20.0 points worse on the same lane."
    counted = explore.explore(case, {"node": out["standouts"][0]["chart"]["node"], "measure": {"kind": "agg", "agg": "count"}, "path": [K]})
    assert counted["here"]["guard"] is None  # a count of rows has no gap to guard


def test_a_comparison_of_two_filters_is_guarded_a_against_b(case):
    """Hard lanes against easy lanes, checked on the same carriers."""
    nid = build(case, HOLDS)
    compare = {"kind": "filters", "a": {"col": "lane", "op": "=", "value": "easy"}, "b": {"col": "lane", "op": "=", "value": "hard"}}
    out = ask(case, nid, compare=compare)
    guard = out["compare"]["guard"]
    assert guard["label"] == "holds" and guard["dim"] == {"col": "carrier"} and guard["checked"] == ["carrier"]
    assert guard["like_for_like"] == pytest.approx(1600 / 6000 - 600 / 6000)  # every carrier has the same volume on both
    assert out["here"]["guard"] is None


def test_a_flat_total_that_hides_two_opposite_moves_is_a_caution(case):
    """Before: 1,000 hard at 30% late, 3,000 easy at 5%. After: 3,000 hard at 13.3%, 1,000 easy at
    5%. Overall 11.25% both times - but hard lanes got 16.7 points better while the work moved onto them."""
    rows = []
    for phase, lane, count, late in (("before", "hard", 1000, 300), ("before", "easy", 3000, 150), ("after", "hard", 3000, 400), ("after", "easy", 1000, 50)):
        rows += [[phase, lane, "MN"[i % 2], "yes" if i < late else "no"] for i in range(count)]
    nid = add_table(case, "moves", ["phase", "lane", "carrier", "late"], rows, types={"late": "bool"})
    compare = {"kind": "filters", "a": {"col": "phase", "op": "=", "value": "before"}, "b": {"col": "phase", "op": "=", "value": "after"}}
    out = explore.explore(case, {"node": nid, "measure": LATE, "dims": [{"col": "lane"}, {"col": "carrier"}], "compare": compare})
    assert out["compare"]["delta"] == 0 and out["compare"]["noise"]["label"] == "noise"
    guard = out["compare"]["guard"]
    assert guard["hidden_offset"] is True and guard["dim"] == {"col": "lane"}
    assert guard["like_for_like"] == pytest.approx(0.5 * (0.25 + 0.75) * (400 / 3000 - 0.30)) and guard["mix"] == pytest.approx(-guard["like_for_like"])
    text = ("Late rate looks flat, but two moves cancel: -8.3 points on the same lane values, +8.3 points from volume moving between them.")  # fmt: skip
    assert guard["text"] == text
    assert [(standout["kind"], standout["sentence"]) for standout in out["standouts"]][0] == ("caution", text)
    lane = next(card for card in out["dims"] if card["dim"] == {"col": "lane"})
    assert lane["bridge"]["like_for_like"] == pytest.approx(guard["like_for_like"]) and lane["bridge"]["mix"] == pytest.approx(guard["mix"])


HOT = {(carrier, dc): (400, 200 if (carrier, dc) == ("A", "x") else 100 if carrier == "B" else 32)
       for carrier in "ABCD" for dc in "wxyz"}  # fmt: skip


def test_a_hot_cell_is_found_and_a_stripe_is_not(case):
    """A at x runs 50% where A elsewhere and the others at x run 8%: a hot spot. B runs 25%
    everywhere: a bad carrier, not a combination."""
    out = ask(case, build(case, HOT))
    assert len(out["pairs"]) == 1
    pair = out["pairs"][0]
    assert pair["dims"] == [{"col": "carrier"}, {"col": "lane"}] and pair["labels"] == ["carrier", "lane"]
    assert pair["sentence"] == "A + x: 50.0% (A elsewhere 8.0%, others on x 13.7%)."
    cell = pair["cells"][0]
    assert (cell["row"], cell["col"], cell["n"]) == ("A", "x", 400) and len(pair["cells"]) == 1
    assert cell["filter"] == [{"col": "carrier", "op": "=", "value": "A"}, {"col": "lane", "op": "=", "value": "x"}]
    assert (cell["value"], cell["row_elsewhere"]) == (0.5, 0.08) and cell["col_elsewhere"] == pytest.approx((100 + 32 + 32) / 1200)
    chart = pair["chart"]
    assert (chart["type"], chart["x"], chart["series"], chart["top"]) == ("heatmap", {"col": "carrier"}, {"col": "lane"}, 12)
    assert chart["highlight"] == ["A", "x"] and chart["reference"] == {"kind": "overall"} and chart["measure"] == LATE
    # told once, in place of "x runs ..." (the first to stand out, so x leads) and of "A runs ..."
    assert [standout["kind"] for standout in out["standouts"]] == ["segment", "hot_spot"]
    other, hot = out["standouts"]
    assert other["filter"] == {"col": "carrier", "op": "=", "value": "B"} and other["guard"]["label"] == "holds"
    assert hot["filter"] == cell["filter"][::-1] and hot["guard"] is None
    assert hot["sentence"] == (
        "x + A: 50.0% (x elsewhere 13.7%, others on A 8.0%). 90% of what sets x apart."
    )
    assert hot["noise"]["label"] == "solid" and hot["chart"] == chart


def test_no_pair_is_offered_when_no_combination_stands_out(case):
    cells = {(carrier, dc): (400, 100 if carrier == "B" else 32) for carrier in "ABCD" for dc in "wxyz"}
    out = ask(case, build(case, cells))
    assert out["pairs"] == [] and [standout["kind"] for standout in out["standouts"]] == ["segment"]


def test_a_long_column_is_folded_in_a_pair_table(case):
    """30 lanes: the pair table keeps the 11 largest and folds the others; a hot cell in a kept lane is still found."""
    cells = {}
    for number in range(30):
        for carrier in "ABC":
            rows = 600 if number < 11 else 60
            cells[(carrier, f"lane {number:02d}")] = (rows, rows // 2 if (carrier, number) == ("A", 3) else rows // 20)
    out = ask(case, build(case, cells))
    assert [cell["row"] + " / " + cell["col"] for pair in out["pairs"] for cell in pair["cells"]] == ["A / lane 03"]
    assert out["pairs"][0]["chart"]["top"] == 12


def test_a_standout_with_no_other_column_to_be_checked_on_has_no_guard(case):
    """One column only: there is nothing to compare like-for-like on (this used to end in a
    database error, a grouping asked for and never used)."""
    cells = {(carrier, "all"): (2000, 600 if carrier == "K" else 200) for carrier in "KMN"}
    out = explore.explore(case, {"node": build(case, cells), "measure": LATE, "dims": [{"col": "carrier"}]})
    (told,) = out["standouts"]
    assert told["filter"] == K and told["guard"] is None and out["pairs"] == []


def test_the_quick_look_before_the_hot_spot_test_never_hides_a_hot_cell():
    """`_may_be_hot` lets `stats.hot_cells` be skipped for most tables: on random tables of every
    kind of measure it must say "may be" whenever the full test finds a hot cell."""
    import random

    from app import stats
    from app.explore import PAIR_RULES
    from app.explore_pairs import _may_be_hot
    from app.stats import Sums

    rng = random.Random(11)
    with_hot = skipped = 0
    for _ in range(900):
        family, better = rng.choice(["percent", "rate", "sum", "centred"]), rng.choice(["lower", "higher"])
        height, width = rng.randint(1, 6), rng.randint(1, 6)
        hot_at = (rng.randrange(height), rng.randrange(width)) if rng.random() < 0.6 else None
        cells = {}
        for row in range(height):
            for col in range(width):
                n = rng.choice([0, 1, 5, 29, 30, 31, 60, 200, 1000])
                lift = rng.choice([0.05, 0.1, 0.3, -0.2]) if (row, col) == hot_at else 0.0
                if family == "percent":
                    level = min(1.0, max(0.0, rng.choice([0.0, 0.05, 0.3, 0.9, 1.0]) + lift))  # cells differ: some are hot by themselves
                    pairs = [(1.0 if rng.random() < level else 0.0, 1.0) for _ in range(n)]
                elif family == "rate":
                    pairs = [(rng.uniform(0, 10) * (1 + 3 * lift), rng.choice([0.0, 1.0, 2.0, 5.0])) for _ in range(n)]
                else:
                    pairs = [(rng.gauss(100, 20) * (1 + 3 * lift) if rng.random() < 0.9 else rng.choice([0.0, -50.0, 1e6]), 1.0) for _ in range(n)]
                if not n:
                    continue
                top = sum(a for a, _ in pairs)
                if family in ("percent", "rate"):
                    cells[(row, col)] = Sums.of(n, top, sum(b for _, b in pairs), sum(a * a for a, _ in pairs),
                                                sum(a * b for a, b in pairs), sum(b * b for _, b in pairs))  # fmt: skip
                elif family == "sum":
                    cells[(row, col)] = Sums.of(n, top, None, sum(a * a for a, _ in pairs), family="sum")
                else:
                    cells[(row, col)] = Sums.centred(n, sum(a - 100.0 for a, _ in pairs), None, sum((a - 100.0) ** 2 for a, _ in pairs),
                                                     None, None, 100.0, sa=top)  # fmt: skip
        if not cells:
            continue
        own = max(1, sum(1 for sums in cells.values() if sums.n >= PAIR_RULES.min_rows))
        scanned = own * rng.choice([1, 1, 3, 15])  # the cells of every pair table of the view count as chances
        found = any(cell.hot for cell in stats.hot_cells(cells, better=better, m=scanned, min_rows=PAIR_RULES.min_rows, likely=PAIR_RULES.likely))
        may = _may_be_hot(cells, better, PAIR_RULES, scanned)
        assert may or not found, (family, better, {key: (sums.n, sums.value()) for key, sums in cells.items()})
        with_hot += found
        skipped += not may
    assert with_hot > 50 and skipped > 200  # the test saw both, and the quick look does spare most of the work


def test_a_hot_cell_has_to_beat_the_cells_of_every_pair_table():
    """Two pair tables are judged together: a cell that is clear of luck among its own 4 cells is
    not once the 400 cells of the table next to it are counted as chances too."""
    from types import SimpleNamespace

    from app.explore import PAIR_RULES
    from app.explore_pairs import read_pairs
    from app.stats import Sums

    def rate(n: int, late: int) -> Sums:
        return Sums.of(n, float(late), float(n), float(late), float(late), float(n))

    small = {("a", "x"): rate(400, 64), ("a", "y"): rate(400, 40), ("b", "x"): rate(400, 40), ("b", "y"): rate(400, 40)}
    wide = {(f"r{row}", f"c{col}"): rate(40, 4) for row in range(20) for col in range(20)}
    segs = [SimpleNamespace(keys=(key,), sums=rate(40, 4)) for key in range(4)]
    view = SimpleNamespace(cards=[SimpleNamespace(segs=segs)] * 4, measure=SimpleNamespace(better="lower"))
    alone = read_pairs(view, [(0, 1)], [small], PAIR_RULES)[0]
    assert [(cell.row, cell.col) for cell in alone.hot] == [("a", "x")] and alone.scanned == 4
    together = read_pairs(view, [(0, 1), (2, 3)], [small, wide], PAIR_RULES)
    assert together[0].hot == [] and together[0].scanned == together[1].scanned > 100
