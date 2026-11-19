"""What stands out (design 2.4, SPEC 8): at most a handful of finished sentences, each with the
filter that drills to it and a chart spec (SPEC 9) ready to pin.

Order: data cautions, the time verdict, segments (with a concentration or an ordered-ranges
sentence where one fits), one bright spot. Segments are taken greedily from the best score and
de-duplicated as the design says: a two-value column reports its smaller side; three or more
same-direction segments of a column are one sentence; the narrowest segment that keeps most of a
wider one's excess is preferred (when the wider one no longer stands out without it: a lane
that merely carries most of a carrier's volume does not explain the carrier); and a candidate is
re-scored with a picked segment set aside
(its rows taken out on both sides) when most of its rows are that segment's, when it contains
most of that segment, or when it points the other way - a segment must not look good only
because a bad one sits in its "elsewhere". Two columns that hold exactly the same rows (a code and
its joined name, a joined attribute that is one-to-one with it) are told once, by the one a person
would say on a slide (``said_first``). Thresholds come from ``app/explore.py`` as a
``StandoutRules``.

A chart spec draws the numbers its sentence quotes: a segment judged with others set aside is
charted without their rows, and a total that rises across ordered ranges is told and charted as
its average per row.
"""

from __future__ import annotations

import re
from typing import Any, Callable, NamedTuple

from app import measures, stats
from app.explore_cards import Card, Seg, View, noise_of, segment_filter
from app.explore_dims import reads_as_code
from app.explore_words import all_of, fmt_count, fmt_gap, fmt_share, fmt_times, fmt_value, period_label, plural
from app.sqlutil import listing
from app.stats import Sums

MISSED = "missed"  # a % above 80% is told by what is missing: "3% missed vs 1%"
PERCENT_WORDS = frozenset("pct percent percentage rate share ratio margin".split())  # a column that holds rates


class Overlaps:
    """How the standout candidates share rows. `combos` lists every combination of the candidates'
    flags that occurs among the kept path rows, with the Sums of those rows."""

    def __init__(self, combos: list[tuple[tuple[bool, ...], Sums]], empty: Sums) -> None:
        self.combos = combos
        self.empty = empty

    @staticmethod
    def _holds(seg: Seg, flags: tuple[bool, ...]) -> bool:
        return flags[seg.flag] and not any(flags[other.flag] for other in seg.aside)

    def _total(self, wanted: Callable[[tuple[bool, ...]], bool]) -> Sums:
        out = self.empty
        for flags, sums in self.combos:
            if wanted(flags):
                out = out + sums
        return out

    def shared(self, one: Seg, other: Seg) -> Sums:
        """The rows both segments hold."""
        return self._total(lambda flags: self._holds(one, flags) and self._holds(other, flags))

    def apart(self, seg: Seg, aside: tuple[Seg, ...]) -> tuple[Sums, Sums]:
        """(the segment's rows, all rows) once the rows of the `aside` segments are taken out."""
        def kept(flags: tuple[bool, ...]) -> bool:
            return not any(flags[other.flag] for other in aside)

        return self._total(lambda flags: kept(flags) and flags[seg.flag]), self._total(kept)


class StandoutRules(NamedTuple):
    """Thresholds of the standouts (set in ``app/explore.py``)."""

    max_standouts: int
    max_cautions: int
    max_per_dim: int  # segments of one column reported at most
    merge_from: int  # this many same-direction segments of a column become one sentence
    overlap_share: float  # a candidate with this share of its rows inside a picked segment is re-scored
    excess_kept: float  # a narrower segment keeping this share of a wider one's excess is preferred
    candidates: int  # best-scoring candidates checked against each other
    giant_fence: float  # a giant row lies beyond Q3 + this many IQRs ...
    giant_share: float  # ... and together they hold at least this share of the total
    giant_rows: int  # ... being fewer than this many rows
    left_out_share: float  # rows left out are a caution from this share of the rows
    concentration_share: float
    concentration_min: int  # segments a column needs before "k of K make up ..." is said
    concentration_part: float  # ... and k must be at most this part of K
    min_bands: int


# ---------------------------------------------------------------- chart specs (SPEC 9)


def without(view: View, aside: tuple[Seg, ...] | list[Seg]) -> list[dict]:
    """The conditions that leave the rows of some segments out: one per column they belong to."""
    keys: dict[int, list] = {}
    for seg in aside:
        keys.setdefault(seg.dim, []).extend(seg.keys)
    return [segment_filter(view.cards[position].plan, tuple(found), exclude=True) for position, found in keys.items()]


def chart_spec(
    view: View,
    kind: str,
    x: dict,
    title: str,
    by: str,
    highlight: list[str] | None = None,
    aside: tuple[Seg, ...] = (),
    told: tuple[dict, str] | None = None,
) -> dict:
    """A chart of the measure over the rows of this view, ready to pin. `aside` are the segments a
    standout was judged without: the chart leaves their rows out too, so it draws the numbers the
    sentence quotes. `told` is (measure, its name) when the sentence quotes a figure of its own
    (across ordered ranges a total is told as its average per row)."""
    measure, name = told or (view.measure.spec, view.measure.name)
    where = [view.scope_words] if view.scope_words else []
    told_without = [f"without {listing([seg.label for seg in aside], 3)}"] if aside else []
    return {
        "type": kind,
        "title": title,
        "subtitle": ", ".join([f"{name} by {by}", *where, *view.path_words, *told_without]),
        "node": view.nid,
        "measure": measure,
        "x": x,
        "series": None,
        "filter": all_of(view.scope_filter, *view.path, view.measure.keep, *without(view, aside)),
        "sort": "value_desc" if kind == "bar" else "none",
        "top": 10 if kind == "bar" else None,
        "highlight": highlight or [],
        "reference": {"kind": "overall"} if (told is not None or view.measure.family == "rate") and kind != "line" else None,
        "labels": "auto",
        "compare": None,
        "note": "",
    }


def _card_chart(view: View, card: Card, title: str, highlight: list[str], aside: tuple[Seg, ...] = (),
                told: tuple[dict, str] | None = None) -> dict:  # fmt: skip
    kind = "column" if card.plan.ordered else "bar"
    return chart_spec(view, kind, card.plan.dim, title, card.plan.label, highlight, aside, told)


# ---------------------------------------------------------------- sentences


def _value(view: View, x: Any) -> str:
    return fmt_value(x, view.measure.format)


def segment_sentence(view: View, seg: Seg) -> str:
    """The standout sentence of a segment: a rate against the rest, or a sum's share of rows against
    its share of the total."""
    gap, measure = seg.gap, view.measure
    if gap.family == "sum":
        return stats.sum_sentence(seg.label, fmt_share(gap.share), "rows", fmt_share(gap.top_share), measure.top_words)
    told, suffix = gap, ""
    if view.complement:
        whole = view.total if seg.population is None else seg.population
        told = stats.segment_vs_rest(seg.sums.complement(), whole.complement(), **view.rules.gap)
        suffix = f" {MISSED}"
    return stats.standout_sentence(
        seg.label,
        _value(view, told.value) + suffix,
        _value(view, told.rest_value) + suffix,
        share=fmt_share(told.share),
        volume=measure.volume_words,
        overall=_value(view, told.overall) + suffix,
        times=fmt_times(told.value, told.rest_value),
        gap=fmt_gap(told.gap, measure.format),
    )


def _title(view: View, seg: Seg) -> str:
    gap = seg.gap
    if gap.family == "sum":
        return f"{seg.label}: {fmt_share(gap.top_share)} of {view.measure.top_words} on {fmt_share(gap.share)} of rows"
    return f"{seg.label}: {view.measure.name} {_value(view, gap.value)} vs {_value(view, gap.rest_value)} elsewhere"


def _why(noise: stats.Noise | None) -> str:
    return " ".join(noise.why) if noise is not None and noise.why else ""


def standout(kind: str, sentence: str, **fields: Any) -> dict:
    return {"kind": kind, "sentence": sentence, "why": "", "dim": None, "filter": None, "noise": None, "guard": None,
            "chart": None, **fields}  # fmt: skip


# ---------------------------------------------------------------- candidates and de-duplication


def _clear(view: View, gap: stats.SegmentGap) -> bool:
    """The rows alone leave the gap standing once every segment scanned had its chance (design 3,
    pitfall 5): a gap that luck would produce somewhere among them is not told as a standout."""
    chance = stats.chance_by_luck(gap.z_luck)
    return gap.eligible and gap.score > 0 and chance is not None and chance * view.scanned <= view.rules.label["likely"]


def _union(view: View, card: Card, segs: list[Seg]) -> Seg:
    """Several segments of one column taken together, as one segment against the rest."""
    ranked = sorted(segs, key=lambda seg: -seg.gap.score)
    sums = Sums.total(seg.sums for seg in ranked)
    label = listing([seg.label for seg in ranked], 2) + " together"
    keys = tuple(key for seg in ranked for key in seg.keys)
    return Seg(card.position, keys, label, sums, stats.segment_vs_rest(sums, view.total, **view.rules.gap))


def candidates(view: View, rules: StandoutRules, skip: set[int]) -> list[Seg]:
    """The segments that may be reported, best score first: eligible, clear of luck, not blank, at
    most `max_per_dim` a column and direction (three or more become one), a two-value column's
    smaller side only. `skip` holds the positions of columns that are told another way."""
    found: list[Seg] = []
    for card in view.cards:
        if not card.standouts or card.position in skip:
            continue
        able = [seg for seg in card.segs if _clear(view, seg.gap) and seg.keys[0] is not None]
        if len(card.segs) == 2 and able:
            smaller = min(card.segs, key=lambda seg: seg.sums.weight)
            able = [seg for seg in able if seg is smaller]
        for side in (1, -1):
            group = [seg for seg in able if (seg.gap.gap > 0) == (side > 0)]
            if len(group) >= rules.merge_from:
                merged = _union(view, card, group)
                half = (merged.gap.share or 0.0) <= 0.5  # most of the volume is the backdrop, not a segment
                if half and _clear(view, merged.gap):
                    group = [merged]
            found += sorted(group, key=lambda seg: -seg.gap.score)[: rules.max_per_dim]
    found.sort(key=lambda seg: -seg.gap.score)
    return found[: rules.candidates]


def said_first(view: View, position: int, label: str) -> tuple:
    """A sort key for segments of different columns that hold the same rows: first the one a person
    would say on a slide. A name before a code (a column called an id, a code or a number, or a
    value with a digit in it: "Harbor", not "C01"), then the column with more values (the thing
    itself, not an attribute it happens to have alone), then the column that comes first."""
    card = view.cards[position]
    return reads_as_code(card.plan.dim["col"], [label]), -(card.plan.values or len(card.segs)), position


def _to_say(view: View, seg: Seg, queue: list[Seg], overlaps: Overlaps) -> Seg:
    """The candidate itself, or the one of another column that holds exactly its rows and is said
    first. The other of the two is then left untold like any segment of the same rows."""
    twins = [
        other
        for other in queue
        if other.dim != seg.dim and not other.aside and other.sums.n == seg.sums.n == overlaps.shared(seg, other).n
    ]
    return min([seg, *twins], key=lambda found: said_first(view, found.dim, found.label))


def _front(queue: list[Seg], seg: Seg, instead: Seg) -> Seg:
    """`instead` is taken out of the queue now, and `seg` waits at its front."""
    queue.remove(instead)
    queue.insert(0, seg)
    return instead


def _same_side(a: Seg, b: Seg) -> bool:
    return (a.gap.gap > 0) == (b.gap.gap > 0)


def _set_aside(view: View, seg: Seg, picked: list[Seg], overlaps: Overlaps, rules: StandoutRules) -> tuple[Seg, ...]:
    """The picked segments a candidate must be judged without, beyond those it already is: the ones
    it shares most rows with (either way round) and the ones that point the other way."""
    found: list[Seg] = []
    for earlier in picked:
        base = earlier.base or earlier
        if base in seg.aside or base in found:
            continue
        inside = overlaps.shared(seg, earlier)
        mostly_same = (stats.overlap_share(seg.sums, inside) or 0.0) >= rules.overlap_share
        holds_it = (stats.overlap_share(earlier.sums, inside) or 0.0) >= rules.overlap_share
        if mostly_same or holds_it or not _same_side(seg, earlier):
            found += [other for other in (base, *earlier.aside) if other not in seg.aside and other not in found]
            if (seg.base or seg).chip is None:
                why = stats.same_rows_chip(base.label) if mostly_same else f"the gap comes from {base.label}" if holds_it else None
                (seg.base or seg).chip = why or f"stands out only next to {base.label}"
    return tuple(found)


def _rescored(view: View, seg: Seg, aside: tuple[Seg, ...], overlaps: Overlaps) -> Seg | None:
    """The candidate with more picked segments set aside, or None when nothing is left of it (the
    chip on the candidate then says why it has no sentence of its own)."""
    base = seg.base or seg
    everything = seg.aside + aside
    rows, population = overlaps.apart(base, everything)
    gap = stats.segment_vs_rest(rows, population, **view.rules.gap)
    if not _clear(view, gap) or (gap.gap > 0) != (seg.gap.gap > 0):
        return None
    names = [other.label for other in everything]
    label = f"{base.label} ({' and '.join(names) if len(names) <= 2 else listing(names, 2)} aside)"
    return Seg(base.dim, base.keys, label, rows, gap, flag=base.flag, base=base, aside=everything, population=population)


def pick(view: View, pool: list[Seg], overlaps: Overlaps, rules: StandoutRules) -> list[Seg]:
    """The candidates that stand on their own, greedily from the best score (design 2.4)."""
    queue = sorted(pool, key=lambda seg: -seg.gap.score)
    picked: list[Seg] = []
    while queue:
        seg = queue.pop(0)
        if not seg.aside:  # prefer the narrowest segment that keeps most of this one's excess
            narrower = [
                other
                for other in queue
                if other.dim != seg.dim
                and not other.aside
                and other.gap.n < seg.gap.n
                and _same_side(other, seg)
                and (stats.overlap_share(other.sums, overlaps.shared(other, seg)) or 0.0) >= rules.overlap_share
                and (stats.excess_kept(other.gap, seg.gap) or 0.0) >= rules.excess_kept
                and _rescored(view, seg, (other,), overlaps) is None  # ... and nothing is left of this one without it
            ]
            if narrower:
                seg = _front(queue, seg, min(narrower, key=lambda other: other.gap.n))
            said = _to_say(view, seg, queue, overlaps)
            if said is not seg:
                seg = _front(queue, seg, said)
        aside = _set_aside(view, seg, picked, overlaps, rules)
        if not aside:
            (seg.base or seg).chip = None  # it is told after all
            picked.append(seg)
            continue
        again = _rescored(view, seg, aside, overlaps)
        if again is not None:  # it queues again with what is left of its score
            queue.append(again)
            queue.sort(key=lambda item: -item.gap.score)
    return picked


# ---------------------------------------------------------------- the kinds of standout


def _segmentstandout(view: View, seg: Seg, kind: str) -> dict:
    card = view.cards[seg.dim]
    noise = noise_of(view, seg)
    drill: Any = segment_filter(card.plan, seg.keys)
    highlight = [view.cards[seg.dim].label_of(key) for key in seg.keys]
    elsewhere = [other for other in seg.aside if other.dim != seg.dim]
    if elsewhere:  # the rows of the segment that are in none of the segments set aside
        drill = [drill, *without(view, elsewhere)]
    return standout(
        kind,
        segment_sentence(view, seg),
        why=_why(noise),
        dim=card.plan.dim,
        filter=drill,
        noise=noise.as_dict(),
        chart=_card_chart(view, card, _title(view, seg), highlight, seg.aside),
        score=seg.gap.score,
    )


def _ranges_figure(view: View) -> tuple[dict, str] | None:
    """(measure, its name): the figure that is told, and charted, as rising or falling across
    ordered ranges. A rate is told as it is. A total grows with the rows a range happens to hold, so
    its average per row is told instead. None for a count and for a total of some rows only, which
    have no such plain companion."""
    measure, spec = view.measure, view.measure.spec
    if measure.family == "rate":
        return spec, measure.name
    if spec.get("kind", "agg") != "agg" or spec.get("agg") != "sum" or spec.get("where") is not None:
        return None
    average = {"kind": "agg", "agg": "avg", "col": measure.amount, "format": measure.format}
    return average, measures.measure_name(average, 1)


def bands_standouts(view: View, rules: StandoutRules) -> list[tuple[Card, dict, float]]:
    """(card, standout, score) for every column of ordered ranges whose value moves strictly one
    way across at least four of them, with a first-to-last gap that is clear (design 2.11). For a
    total the value is its average per row, and the sentence and the chart say so."""
    found = []
    told = _ranges_figure(view)
    if told is None:
        return found
    name = told[1]
    ordered = [card for card in view.cards if card.standouts and card.plan.ordered and card.plan.kind != "part"]
    for card in ordered:
        bands = [seg for seg in card.segs if seg.keys[0] is not None]
        if len(bands) < rules.min_bands or any(seg.gap.n < view.rules.gap["min_rows"] for seg in bands):
            continue
        way = stats.ordered_bands([seg.gap.value for seg in bands], rules.min_bands)
        if way is None:
            continue
        first, last = bands[0], bands[-1]
        ends = stats.segment_vs_rest(last.sums, first.sums + last.sums, **view.rules.gap)
        label = dict(view.rules.label, m=len(ordered), word="higher" if way == "rising" else "lower")
        if ends.lo is not None and ends.hi is not None:
            label.update(lo=fmt_gap(ends.lo, view.measure.format), hi=fmt_gap(ends.hi, view.measure.format))
        noise = stats.noise_label(ends.n, ends.n_rest, ends.z_luck, **label)
        if not ends.eligible or noise.label not in (stats.SOLID, stats.LIKELY):
            continue
        sentence = stats.bands_sentence(
            card.plan.dim["col"],
            name,
            _value(view, first.gap.value),
            first.label,
            _value(view, last.gap.value),
            last.label,
            direction="higher" if way == "rising" else "lower",
        )
        title = f"{name} {'rises' if way == 'rising' else 'falls'} with {card.plan.dim['col']}"
        body = standout(
            "bands", sentence, why=_why(noise), dim=card.plan.dim, noise=noise.as_dict(),
            chart=_card_chart(view, card, title, [], told=told), score=max(seg.gap.score for seg in bands),
        )  # fmt: skip
        found.append((card, body, body["score"]))
    return found


def concentrationstandout(view: View, rules: StandoutRules) -> dict | None:
    """ "{k} of {K} {column} values make up {p}% of {measure}", for the column of a sum where the
    fewest values hold most of the total."""
    if view.measure.family != "sum" or view.total.sa <= 0:
        return None
    best = None
    for card in view.cards:
        if not card.standouts or card.plan.kind != "category":
            continue
        parts = [seg.sums.sa for seg in card.segs]
        if any(part < 0 for part in parts):
            continue
        found = stats.concentration(parts, rules.concentration_share)
        if found.total < rules.concentration_min or found.k > found.total * rules.concentration_part:
            continue
        if best is None or found.k / found.total < best[1].k / best[1].total:
            best = (card, found)
    if best is None:
        return None
    card, found = best
    top = sorted(card.segs, key=lambda seg: -seg.sums.sa)[: found.k]
    sentence = stats.concentration_sentence(
        found.k, found.total, f"{card.plan.label} values", fmt_share(found.share), view.measure.top_words
    )
    keys = tuple(key for seg in top for key in seg.keys)
    title = f"{fmt_count(found.k)} of {fmt_count(found.total)} {card.plan.label} values hold {fmt_share(found.share)}"
    return standout(
        "concentration", sentence, why="Segments are added up from the largest until they hold four fifths of the total.",
        dim=card.plan.dim, filter=segment_filter(card.plan, keys),
        chart=_card_chart(view, card, title, [seg.label for seg in top]),
    )  # fmt: skip


def timestandout(view: View) -> dict | None:
    """The trend's verdict as a standout, with the condition that drills to "since the step"."""
    trend = view.trend
    if trend is None or trend.verdict.kind == "none":
        return None
    time, verdict = view.scan.plan.time, trend.verdict
    dim = {"col": time.col, "grain": time.grain}
    drill = None
    if verdict.kind == "jump":
        drill = {"col": time.col, "op": ">=", "value": trend.periods[verdict.at].isoformat()}
    elif verdict.kind == "one_off":
        drill = {**dim, "op": "=", "value": trend.periods[verdict.at].isoformat()}
    noise = verdict.noise(time.grain)
    return standout(
        "time", trend.sentence, why=noise.text, dim=dim, filter=drill, noise=noise.as_dict(),
        chart=chart_spec(view, "line", dim, f"{view.measure.name} by {time.grain}", f"{time.grain} of {time.col}"),
    )  # fmt: skip


def _holds_percentages(column: str) -> bool:
    """True when a column's name says it already holds a rate (pct, percent, rate, share, ratio, margin)."""
    words = re.findall(r"[a-z]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", column).lower())
    return any(word in PERCENT_WORDS for word in words)


def cautions(view: View, here_rows: int, unjudged: int, why: str, rules: StandoutRules) -> list[dict]:
    """Data cautions read off the scan: a few giant rows, unfinished periods, many rows that cannot
    be judged (`unjudged` of the `here_rows` rows on the path, for the reasons in `why`)."""
    found = []
    measure, scan = view.measure, view.scan
    q1, q3 = scan.quartiles
    if measure.amount and q1 is not None and q3 is not None and view.total.sa > 0:
        fence = q3 + rules.giant_fence * (q3 - q1)
        beyond = [value for value in scan.tops if value > fence]
        share = sum(beyond) / view.total.sa
        if beyond and len(beyond) < rules.giant_rows and share >= rules.giant_share:
            count = len(beyond)
            found.append(standout(
                "caution",
                f"{fmt_count(count)} {plural('row', count)} {'holds' if count == 1 else 'hold'} {fmt_share(share)} of "
                f"{measure.top_words}: a typo or a unit mix-up?",
                why=f"Beyond {_value(view, fence)}; three quarters of the rows are at most {_value(view, q3)}.",
                filter={"col": measure.amount, "op": ">", "value": fence},
            ))  # fmt: skip
    trend = view.trend
    grain = scan.plan.time.grain if trend is not None else None
    marked = zip(trend.periods, trend.partial, trend.cut) if trend is not None else ()  # cut: by the path's own dates
    unfinished = [period_label(grain, t) for t, flag, cut in marked if flag and not cut]
    if unfinished:
        count = len(unfinished)
        found.append(standout(
            "caution",
            f"{fmt_count(count)} unfinished {plural(grain, count)} ({listing(unfinished, 3)}) left out of the trend's verdict.",
            why="The data stops part-way through, or far more rows than usual cannot be judged yet.",
        ))  # fmt: skip
    spec = measure.spec
    if spec.get("kind", "agg") == "agg" and spec.get("agg") == "avg" and _holds_percentages(str(spec.get("col"))):
        found.append(standout(
            "caution",
            f"Averaging {spec['col']} weighs every row the same, whatever its volume: a ratio of two totals does not.",
            why="An average of percentages is the overall percentage only when every row carries the same volume.",
        ))  # fmt: skip
    if here_rows and unjudged / here_rows >= rules.left_out_share:
        found.append(standout(
            "caution",
            f"{fmt_count(unjudged)} of {fmt_count(here_rows)} rows left out of {measure.name}: {why}.",
            why="Counted here, kept out of every number.",
            filter={"not": measure.keep} if measure.keep is not None else None,
        ))  # fmt: skip
    return found


def split_picked(view: View, picked: list[Seg]) -> tuple[list[Seg], list[Seg]]:
    """(the picked segments on the worse side, best score first; the ones on the better side)."""
    worse = [seg for seg in picked if stats.direction_word(seg.gap.gap, view.measure.better) == "worse"]
    return worse, [seg for seg in picked if seg not in worse]


def build_standouts(view: View, picked: list[Seg], bands: list[tuple[Card, dict, float]], found_cautions: list[dict],
                    rules: StandoutRules, guards: dict[int, dict | None] | None = None,
                    combine: Callable[[Seg], tuple[tuple, dict] | None] | None = None) -> tuple[list[dict], set[tuple[int, tuple]]]:  # fmt: skip
    """The standouts of a response, in the order of the design (cautions, time, segments, bright
    spot), and the segments they name as (card position, (key,)). `picked` are the segments that
    stand on their own (`pick`); `guards` holds the like-for-like guard of each by id; `combine`
    gives (which cells, the standout) when a combination of two columns is told in a segment's
    place (design 2.10) - a combination two segments lead to is told once."""
    out = list(found_cautions)
    told = timestandout(view)
    if told is not None:
        out.append(told)
    seen: set[tuple] = set()

    def body_of(seg: Seg, kind: str) -> dict | None:
        found = combine(seg) if combine is not None and kind == "segment" else None
        if found is None:
            return {**_segmentstandout(view, seg, kind), "guard": (guards or {}).get(id(seg))}
        if found[0] in seen:
            return None
        seen.add(found[0])
        return found[1]

    worse, better = split_picked(view, picked)
    ranked = [(seg.gap.score, body_of(seg, "segment")) for seg in worse]
    ranked = [(score, body) for score, body in ranked if body is not None]
    ranked += [(score, body) for _, body, score in bands]
    ranked.sort(key=lambda item: -item[0])
    extras = [body for body in (concentrationstandout(view, rules),) if body is not None]
    bright = [body_of(better[0], "bright_spot")] if better else []
    room = max(1, rules.max_standouts - len(out) - len(extras) - len(bright))
    body = [item for _, item in ranked[:room]] + extras
    if not body and not bright and view.cards:
        body = [standout("segment", stats.NOTHING_STANDS_OUT)]
    named = {(seg.dim, (key,)) for seg in picked for key in seg.keys}
    return out + body + bright, named
