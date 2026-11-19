"""Two dimensions at once (design 2.10, SPEC 8): the hot-spot test over the pairs of the most
telling dimensions, each hot pair with a heatmap chart spec ready to pin.

A cell (one value of each of two columns) is hot when it holds at least 30 rows and is clearly
worse than both "the same row elsewhere" and "the same column elsewhere" (``stats.hot_cells``).
One bad carrier is a stripe, not a hot spot: its cells are no worse than the carrier elsewhere.
When up to three hot cells hold most of what sets a standout segment apart
(``stats.combination``), the combination is told in place of the segment.

A column with more than twelve values keeps its eleven largest and folds the others into one
cell, which is part of every "elsewhere" but is never reported itself.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, NamedTuple

from app import stats
from app.explore_cards import Seg, View, segment_filter
from app.explore_standouts import chart_spec, standout
from app.explore_words import fmt_share, fmt_value
from app.sqlutil import norm
from app.stats import HotCell, Noise, Sums


class _Folded:
    """The key of the cell that holds the folded tail of a long column."""

    def __repr__(self) -> str:
        return "(all others)"


FOLDED = _Folded()


class PairRules(NamedTuple):
    """Thresholds of the hot-spot test (set in ``app/explore.py``)."""

    dims: int  # the most telling dimensions whose pairs are looked at
    max_values: int  # values a column keeps in a pair table; the rest fold into one
    max_pairs: int  # pairs reported
    min_rows: int
    likely: float
    max_cells: int  # hot cells that may stand in for a segment
    min_share: float  # ... when they hold this share of what sets it apart


@dataclass
class PairTable:
    """One pair of dimensions: every cell, and the hot ones that can be reported."""

    positions: tuple[int, int]
    cells: dict[tuple[Any, Any], Sums]
    hot: list[HotCell]
    scanned: int


def pair_positions(view: View, rules: PairRules) -> list[tuple[int, int]]:
    """The pairs to look at: every two of the dimensions that separate the measure most (two cuts
    of one column aside)."""
    cards = [card for card in view.cards if card.standouts and len(card.segs) >= 2 and card.spread > 0]
    cards.sort(key=lambda card: -card.spread)
    top = sorted(card.position for card in cards[: rules.dims])
    return [
        (one, other)
        for i, one in enumerate(top)
        for other in top[i + 1 :]
        if norm(view.cards[one].plan.dim["col"]) != norm(view.cards[other].plan.dim["col"])
    ]


def _kept(view: View, position: int, rules: PairRules) -> set | None:
    """The values of a column that keep a cell of their own; None when all do."""
    segs = view.cards[position].segs
    if len(segs) <= rules.max_values:
        return None
    largest = sorted(segs, key=lambda seg: -seg.sums.weight)[: rules.max_values - 1]
    return {seg.keys[0] for seg in largest}


def read_pairs(view: View, pairs: list[tuple[int, int]], tables: list[dict[tuple, Sums]], rules: PairRules) -> list[PairTable]:
    """The pair tables as fetched, folded and judged. A cell has to beat the chances of every cell
    looked at, in all the pair tables together: with only its own table counted, tables with
    nothing in them (30,000 rows, 12 columns) showed a "Likely real" combination in 5 of 40 views."""
    folded = []
    for (one, other), table in zip(pairs, tables):
        keep_row, keep_col = _kept(view, one, rules), _kept(view, other, rules)
        cells: dict[tuple[Any, Any], Sums] = {}
        for (row, col), sums in table.items():
            if not sums.n:
                continue
            key = (row if keep_row is None or row in keep_row else FOLDED, col if keep_col is None or col in keep_col else FOLDED)
            cells[key] = cells[key] + sums if key in cells else sums
        folded.append(cells)
    scanned = max(1, sum(1 for cells in folded for sums in cells.values() if sums.n >= rules.min_rows))
    out = []
    for (one, other), cells in zip(pairs, folded):
        hot = []
        if _may_be_hot(cells, view.measure.better, rules, scanned):
            judged = stats.hot_cells(cells, better=view.measure.better, m=scanned, min_rows=rules.min_rows, likely=rules.likely)
            hot = [cell for cell in judged if cell.hot and not any(key is None or key is FOLDED for key in (cell.row, cell.col))]
        out.append(PairTable((one, other), cells, hot, scanned))
    return out


def _may_be_hot(cells: dict[tuple[Any, Any], Sums], better: str, rules: PairRules, scanned: int) -> bool:
    """False when no cell of a pair table can pass ``stats.hot_cells``, which then need not run
    (most tables hold no hot cell, and judging every cell of every table is most of the work).

    A hot cell is on the worse side of both of its "elsewheres" and clear of each: chance x cells
    scanned <= `likely`. Its z is never more than |gap| / its own uncertainty, so a cell whose gaps
    are under z_min of those - z_min being the z that just meets the chance - cannot be hot.
    """
    low, high = 0.0, 40.0
    for _ in range(40):  # the z whose chance by luck is `likely` / scanned
        middle = (low + high) / 2
        low, high = (middle, high) if stats.chance_by_luck(middle) * scanned > rules.likely else (low, middle)
    z_min = low * (1 - 1e-9)
    rows: dict[Any, list[float]] = {}
    cols: dict[Any, list[float]] = {}
    flat = []
    for (row, col), sums in cells.items():
        cell = sums.per_row()
        top, weight = cell.sa, cell.weight
        for totals, key in ((rows, row), (cols, col)):
            found = totals.setdefault(key, [0.0, 0.0])
            found[0] += top
            found[1] += weight
        if sums.n >= rules.min_rows and weight > 0:
            flat.append((row, col, cell, top, weight))
    worse = 1.0 if better == "lower" else -1.0
    for row, col, cell, top, weight in flat:
        (row_top, row_weight), (col_top, col_weight) = rows[row], cols[col]
        if row_weight - weight <= 0 or col_weight - weight <= 0:
            continue
        value = top / weight
        gap_row = worse * (value - (row_top - top) / (row_weight - weight))
        gap_col = worse * (value - (col_top - top) / (col_weight - weight))
        if gap_row <= 0 or gap_col <= 0:
            continue
        variance = cell.variance()
        if variance is not None and min(gap_row, gap_col) >= z_min * math.sqrt(max(0.0, variance)):
            return True
    return False


def _weight(table: PairTable, cell: HotCell) -> float:
    """How much a hot cell matters: its distance from the nearer of its two "elsewheres", times its volume."""
    return min(abs(cell.gap_row), abs(cell.gap_col)) * table.cells[(cell.row, cell.col)].per_row().weight


def _noise(view: View, table: PairTable, cell: HotCell) -> Noise:
    """The noise label of a hot cell: against whichever "elsewhere" it is less clear of."""
    sums = table.cells[(cell.row, cell.col)]
    along = Sums.total(found for (row, col), found in table.cells.items() if row == cell.row and col != cell.col)
    down = Sums.total(found for (row, col), found in table.cells.items() if col == cell.col and row != cell.row)
    other = along if (cell.chance_row or 0.0) >= (cell.chance_col or 0.0) else down
    gap = cell.gap_row if other is along else cell.gap_col
    return stats.noise_label(
        sums.n,
        other.n,
        stats.luck_z(sums.per_row(), other.per_row()),
        **dict(view.rules.label, m=table.scanned, word=stats.direction_word(gap, view.measure.better)),
    )


def _told(view: View, value: float | None) -> str:
    text = fmt_value(value, view.measure.format)
    return f"{text} per row" if view.measure.family == "sum" else text


def _sentence(view: View, table: PairTable, cell: HotCell, column_first: bool = False) -> str:
    """ "It is the combination: {s} on {t} runs ..; {s} elsewhere ..; others on {t} ..", with the
    table's column as {s} when `column_first` (the segment a standout started from leads)."""
    one, other = (view.cards[position] for position in table.positions)
    row, col = one.label_of(cell.row), other.label_of(cell.col)
    if column_first:
        return stats.hot_spot_sentence(col, row, _told(view, cell.value), _told(view, cell.col_elsewhere), _told(view, cell.row_elsewhere))
    return stats.hot_spot_sentence(row, col, _told(view, cell.value), _told(view, cell.row_elsewhere), _told(view, cell.col_elsewhere))


def _filter(view: View, table: PairTable, cell: HotCell, column_first: bool = False) -> list[dict]:
    one, other = (view.cards[position] for position in table.positions)
    found = [segment_filter(one.plan, (cell.row,)), segment_filter(other.plan, (cell.col,))]
    return found[::-1] if column_first else found


def _chart(view: View, table: PairTable, cell: HotCell, rules: PairRules) -> dict:
    one, other = (view.cards[position] for position in table.positions)
    row, col = one.label_of(cell.row), other.label_of(cell.col)
    title = f"{row} on {col}: {view.measure.name} {_told(view, cell.value)}"
    spec = chart_spec(view, "heatmap", one.plan.dim, title, f"{one.plan.label} and {other.plan.label}", [row, col])
    spec.update(series=other.plan.dim, top=rules.max_values, reference={"kind": "overall"})
    return spec


def _cell_body(view: View, table: PairTable, cell: HotCell) -> dict:
    one, other = (view.cards[position] for position in table.positions)
    return {
        "row": one.label_of(cell.row),
        "col": other.label_of(cell.col),
        "filter": _filter(view, table, cell),
        "n": int(cell.n),
        "value": cell.value,
        "row_elsewhere": cell.row_elsewhere,
        "col_elsewhere": cell.col_elsewhere,
    }


def pairs_body(view: View, tables: list[PairTable], rules: PairRules) -> list[dict]:
    """The `pairs` of the response: the pairs with a hot cell, the most telling first."""
    found = []
    for table in tables:
        if not table.hot:
            continue
        ranked = sorted(table.hot, key=lambda cell: -_weight(table, cell))
        top = ranked[0]
        one, other = (view.cards[position] for position in table.positions)
        found.append((_weight(table, top), {
            "dims": [one.plan.dim, other.plan.dim],
            "labels": [one.plan.label, other.plan.label],
            "sentence": _sentence(view, table, top),
            "cells": [_cell_body(view, table, cell) for cell in ranked[: rules.max_cells]],
            "noise": _noise(view, table, top).as_dict(),
            "chart": _chart(view, table, top, rules),
        }))  # fmt: skip
    found.sort(key=lambda item: -item[0])
    return [body for _, body in found[: rules.max_pairs]]


def combination_standout(view: View, tables: list[PairTable], seg: Seg, rules: PairRules) -> tuple[tuple, dict] | None:
    """(which cell, the standout) when up to three hot cells of one pair table hold most of what
    sets a standout segment apart: the combination is then told in place of the segment."""
    if len(seg.keys) != 1 or seg.aside or seg.keys[0] is None:
        return None
    best = None
    for table in tables:
        if seg.dim not in table.positions or not table.hot:
            continue
        side = {"row": seg.keys[0]} if table.positions[0] == seg.dim else {"col": seg.keys[0]}
        if not any(key[0 if "row" in side else 1] == seg.keys[0] for key in table.cells):
            continue  # the segment sits in the folded tail of this table
        found = stats.combination(table.cells, table.hot, total=view.total, max_cells=rules.max_cells,
                                  min_share=rules.min_share, **side)  # fmt: skip
        # of the tables whose hot cells stand in for the segment, the one with the weightiest cell
        if found.replaces and (best is None or _weight(table, found.cells[0]) > _weight(best[0], best[1].cells[0])):
            best = (table, found)
    if best is None:
        return None
    table, found = best
    top = found.cells[0]
    flip = table.positions[1] == seg.dim
    noise = _noise(view, table, top)
    more = len(found.cells) - 1
    holds = f"{f'{len(found.cells)} such combinations: ' if more else ''}{fmt_share(min(1.0, found.share))}"
    sentence = f"{_sentence(view, table, top, flip)} {holds} of what sets {seg.label} apart."
    body = standout(
        "hot_spot",
        sentence,
        why=" ".join(noise.why) if noise.why else "",
        dim=view.cards[seg.dim].plan.dim,
        filter=_filter(view, table, top, flip),
        noise=noise.as_dict(),
        chart=_chart(view, table, top, rules),
        score=seg.gap.score,
        cells=[_cell_body(view, table, cell) for cell in found.cells],
    )
    return (table.positions, top.row, top.col), body  # positions are in card order, so a cell has one name
