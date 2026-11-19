"""The dimension cards of Explore (SPEC 8, design 2.4 and 2.8): every segment of every scanned
dimension against everything else, its noise label, the order of the cards and the folded tail.

The numbers come from ``app/stats.py``; this module feeds it the scan's groups and shapes the
result. A segment's `value` is the measure itself (a total for a sum, a rate for a rate); for a
sum the per-row figures behind its gap sit under `per_row`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, NamedTuple

from app import dims, stats
from app.explore_dims import DimPlan
from app.explore_measure import MeasureModel
from app.explore_scan import Scan
from app.explore_trend import Trend, bucket
from app.explore_words import fmt_gap, segment_label
from app.sqlutil import cell
from app.stats import Noise, SegmentGap, Sums

OTHERS_LABEL = "All others"
NOT_CHECKED = "Not checked over time: the gap could be luck."
NO_GAP = "No gap to judge: the measure is the same on every row here, so segments differ only in size."


class CardRules(NamedTuple):
    """Thresholds of the cards (set in ``app/explore.py``)."""

    gap: dict  # keyword arguments of stats.segment_vs_rest: min_rows, min_hits, material, caution
    label: dict  # keyword arguments of stats.noise_label: solid, likely, sign_chance, min_periods
    sign_min_rows: int  # rows on each side for a period to count in the check over time
    as_is_max: int  # a dimension with more values than this is a long list
    long_list_top: int  # segments of a long list shown, by volume
    restates: float  # share of the variation a column may explain before it restates the measure


@dataclass
class Seg:
    """One segment (or several of one dimension taken together) against everything else."""

    dim: int  # position of its dimension among the cards' plans
    keys: tuple  # the segment values it covers; None is the blank one
    label: str
    sums: Sums
    gap: SegmentGap
    noise: Noise | None = None
    chip: str | None = None  # why it is not a standout of its own ("mostly the same rows as ...")
    flag: int | None = None  # its column in the overlap statement, when it is a standout candidate
    base: Seg | None = None  # a re-scored standout: the candidate as it was ...
    aside: tuple[Seg, ...] = ()  # ... the picked segments whose rows are set aside on both sides ...
    population: Sums | None = None  # ... and the rows it is then compared within


@dataclass
class Card:
    """One dimension: its segments (in natural order, or by volume) and how telling it is."""

    position: int
    plan: DimPlan
    segs: list[Seg]
    spread: float
    restates: bool = False

    @property
    def standouts(self) -> bool:
        """Its segments may be reported as standouts (a period is the trend's business)."""
        return self.plan.kind != "period" and not self.restates

    def label_of(self, key: Any) -> str:
        return segment_label(self.plan.dim, key)


@dataclass
class View:
    """Everything a response is built from once the scan is read."""

    nid: str
    table_name: str
    measure: MeasureModel
    scan: Scan
    scope_filter: Any
    path: list
    scope_words: str | None  # the scope in plain words, for chart subtitles
    path_words: list[str]  # one crumb per step of the path
    total: Sums  # the kept rows on the path ("here")
    rest: Sums | None  # the kept rows of the scope off the path; None without a path
    cards: list[Card] = field(default_factory=list)
    trend: Trend | None = None
    scanned: int = 1  # segments looked at (a gap must beat this many chances)
    rules: CardRules | None = None
    history_totals: dict[date, Sums] = field(default_factory=dict)
    history_skip: set[date] = field(default_factory=set)
    compare: Any = None  # the Comparison of the request (explore_compare), when it asks for one

    @property
    def percent(self) -> bool:
        """The measure counts rows: both parts are 0 or 1 on every row."""
        return self.total.looks_like_percent()

    @property
    def complement(self) -> bool:
        """A % above 80% is phrased by what is missing (design 2.1)."""
        return stats.use_complement(self.total.value(), self.percent)

    @property
    def grain(self) -> str:
        return self.scan.plan.time.history_grain if self.scan.plan.time else "week"


def _order(plan: DimPlan, segs: list[Seg]) -> list[Seg]:
    """Segments in the order a card lists them: the natural one where there is one, else by volume."""
    if plan.kind == "bands":
        place = {label: i for i, label in enumerate(dims.bin_labels(plan.dim["bins"]))}
        return sorted(segs, key=lambda seg: (seg.keys[0] is None, place.get(seg.keys[0], len(place))))
    if plan.ordered:
        return sorted(segs, key=lambda seg: (seg.keys[0] is None, seg.keys[0] if seg.keys[0] is not None else 0))
    return sorted(segs, key=lambda seg: (-seg.sums.weight, seg.label))


def _within(group: Sums) -> float:
    """The variation left inside a group around its own value (sum of squared distances), from its
    uncertainty: variance = n/(n-1) x within / weight^2."""
    rows = group.per_row()
    variance = rows.variance()
    if variance is None or rows.n < 2:
        return 0.0
    return variance * rows.weight * rows.weight * (rows.n - 1) / rows.n


def explained(segments: list[Sums], total: Sums) -> float:
    """Share of the row-to-row variation of the measure that a dimension accounts for (0 to 1)."""
    whole = _within(total)
    if whole <= 0:
        return 0.0
    return max(0.0, 1.0 - sum(_within(group) for group in segments) / whole)


def build_cards(scan: Scan, total: Sums, rules: CardRules) -> list[Card]:
    """Every scanned dimension as a card: its segments against the rest of the path rows."""
    cards = []
    percent = total.looks_like_percent()
    for i, plan in enumerate(scan.plan.dims):
        segs = []
        for key, row in scan.segments[i].items():
            sums = scan.sums(row)
            segs.append(Seg(i, (key,), segment_label(plan.dim, key), sums, stats.segment_vs_rest(sums, total, **rules.gap)))
        groups = [seg.sums for seg in segs]
        restates = percent and plan.kind != "period" and explained(groups, total) > rules.restates
        cards.append(Card(i, plan, _order(plan, segs), stats.dimension_spread(groups, total), restates))
    return cards


def history_totals(scan: Scan, trend: Trend | None) -> tuple[dict[date, Sums], set[date]]:
    """The path rows per period of the grain segments are checked over time on, and the periods to
    leave out of that check because they are unfinished."""
    time = scan.plan.time
    if time is None or trend is None:
        return {}, set()
    totals: dict[date, Sums] = {}
    skip = set()
    for t, group, partial in zip(trend.periods, trend.here, trend.partial):
        period = bucket(t, time.history_grain)
        totals[period] = totals[period] + group if period in totals else group
        if partial:
            skip.add(period)
    return totals, skip


def same_side(view: View, seg: Seg) -> tuple[int, int] | None:
    """(k, T'): in how many usable periods the segment sat on the same side of the rest as overall."""
    if not view.history_totals or seg.aside:
        return None
    by_period: dict[date, Sums] = {}
    for key in seg.keys:
        for t, row in view.scan.history[seg.dim].get(key, {}).items():
            group = view.scan.sums(row)
            by_period[t] = by_period[t] + group if t in by_period else group
    return stats.same_side_periods(
        by_period, view.history_totals, seg.gap.gap, min_rows=view.rules.sign_min_rows, skip=view.history_skip
    )


def noise_of(view: View, seg: Seg) -> Noise:
    """The noise label of a segment (design 2.8). The check over time is only run when the rows
    alone leave the gap standing, since the label is the weaker of the two."""
    if seg.noise is not None:
        return seg.noise
    gap, fmt = seg.gap, view.measure.format
    evidence: dict[str, Any] = dict(view.rules.label, m=view.scanned, grain=view.grain)
    if gap.lo is not None and gap.hi is not None:
        evidence.update(lo=fmt_gap(gap.lo, fmt), hi=fmt_gap(gap.hi, fmt))
    chance = stats.chance_by_luck(gap.z_luck)
    clear = chance is not None and chance * view.scanned <= view.rules.label["likely"]
    enough = min(gap.n, gap.n_rest) >= view.rules.gap["min_rows"]
    checked = same_side(view, seg) if clear and enough else None
    if checked is not None:
        evidence.update(same_side=checked[0], periods=checked[1])
    noise = stats.segment_noise(gap, better=view.measure.better, **evidence)
    if enough and gap.gap == 0 and gap.se == 0:  # a count of rows, or a rate that is the same everywhere
        noise = Noise(noise.label, NO_GAP, noise.evidence, (NO_GAP,))
    elif checked is None and view.history_totals and not seg.aside and enough and not clear:
        noise = Noise(noise.label, noise.text, noise.evidence, (noise.why[0], NOT_CHECKED))
    seg.noise = noise
    return noise


def segment_filter(plan: DimPlan, keys: tuple, exclude: bool = False) -> dict:
    """The condition that drills to these segments of a dimension (or, with `exclude`, to all others)."""
    base = {key: value for key, value in plan.dim.items() if key in ("col", "grain", "bins")}
    values = [cell(key) for key in keys]
    if exclude:
        return {**base, "op": "not_in", "value": values}
    if len(values) > 1:
        return {**base, "op": "in", "value": values}
    return {**base, "op": "is_blank"} if values[0] is None else {**base, "op": "=", "value": values[0]}


def segment_body(view: View, seg: Seg) -> dict:
    """One segment as the response carries it."""
    gap, sums = seg.gap, seg.sums
    plan = view.cards[seg.dim].plan
    body = {
        "key": cell(seg.keys[0]) if len(seg.keys) == 1 else None,
        "label": seg.label,
        "filter": segment_filter(plan, seg.keys),
        **view.scan.body(sums),
        "share": gap.share,
        "top_share": gap.top_share,
        "rest_value": gap.rest_value,
        "gap": gap.gap,
        "per_row": None,
        "impact": gap.impact,
        "score": gap.score,
        "eligible": gap.eligible,
        "noise": noise_of(view, seg).as_dict(),
        "chip": seg.chip,
        "cmp": None,
    }
    if sums.is_sum:
        body["rest_value"] = (view.total - sums).value()
        body["gap"] = None
        body["per_row"] = {"value": gap.value, "rest_value": gap.rest_value, "gap": gap.gap}
    return body


def card_body(view: View, card: Card, pinned: set[tuple]) -> dict:
    """One dimension as the response carries it. A long list shows its largest segments (and any
    in `pinned`, the ones a standout names) and folds the others into one."""
    plan, segs, compare = card.plan, card.segs, view.compare
    other, tail = None, ()
    if len(segs) > view.rules.as_is_max:
        largest = sorted(segs, key=lambda seg: -seg.sums.weight)[: view.rules.long_list_top]
        shown = {id(seg) for seg in largest} | {id(seg) for seg in segs if seg.keys in pinned}
        folded = [seg for seg in segs if id(seg) not in shown]
        segs = [seg for seg in segs if id(seg) in shown]
        if folded:
            sums = Sums.total(seg.sums for seg in folded)
            keys = tuple(key for seg in segs for key in seg.keys)
            tail = Seg(card.position, tuple(key for seg in folded for key in seg.keys), OTHERS_LABEL, sums,
                       stats.segment_vs_rest(sums, view.total, **view.rules.gap))  # fmt: skip
            other = segment_body(view, tail)
            other.update(key=None, filter=segment_filter(plan, keys, exclude=True), values=len(folded))
            tail = tail.keys
    bodies = [segment_body(view, seg) for seg in segs]
    if compare is not None:
        # a segment that only the other side of the comparison has still gets its line - or, when
        # that would make the card a long list, its place in the folded tail
        absent = tuple(key for key in compare.parts(card.position) if key not in {seg.keys[0] for seg in card.segs})
        nothing = view.scan.sums(None)
        no_gap = stats.segment_vs_rest(nothing, view.total, **view.rules.gap)
        if other is None and len(card.segs) + len(absent) <= view.rules.as_is_max:
            stubs = [Seg(card.position, (key,), card.label_of(key), nothing, no_gap) for key in absent]
            segs, bodies = segs + stubs, bodies + [segment_body(view, seg) for seg in stubs]
        else:
            if other is None:
                other = segment_body(view, Seg(card.position, absent, OTHERS_LABEL, nothing, no_gap))
                shown = tuple(key for seg in segs for key in seg.keys)
                other.update(key=None, filter=segment_filter(plan, shown, exclude=True), values=len(absent))
            other["cmp"] = compare.cmp_of(card.position, tail + absent)
        for seg, body in zip(segs, bodies):
            body["cmp"] = compare.cmp_of(card.position, seg.keys)
    return {
        "dim": plan.dim,
        "label": plan.label,
        "kind": plan.kind,
        "ordered": plan.ordered,
        "values": len(card.segs),
        "spread": card.spread,
        "star": False,
        "restates": card.restates,
        "segments": bodies,
        "other": other,
        "bridge": compare.bridge_body(card.position) if compare is not None else None,
    }
