"""Comparisons in Explore (SPEC 8, design 2.5 and 2.6): A against B, the exact bridge of the
difference over every dimension, and the like-for-like guard.

Three kinds of comparison, all inside the scope:

    {"kind": "rest"}                     A = everything else (scope AND NOT path), B = the path rows
    {"kind": "split", "col", "at"}       A = path rows with col < at, B = path rows with col >= at
    {"kind": "filters", "a", "b", ...}   A, B = the path rows each filter picks (a row both pick
                                         counts on both sides, and the response says how many)

The maths is ``app/stats.py``: `change_gap` and `change_noise` for the two sides as a whole,
`bridge` for each dimension (like-for-like + mix = the difference, exactly; totals add volume),
`like_for_like_guard` / `combine_guards` for the guard. This module reads the two sides out of the
database (one statement), lines the segments up, and words the result.

Totals over two periods of different length are shown per week (per day when either side is
shorter than 14 days) and `per` says so; rates need no such scaling.

The guard is the same bridge run with A = everything else and B = a segment over the other
dimensions that separate the measure most: how much of the gap is left on the same cells (L), and
how much is where the volume sits. It is worked out for the path as a whole (`here.guard`), for
every segment a standout names, and for a comparison (`compare.guard`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, NamedTuple

from app import stats
from app.errors import UserError
from app.explore_cards import Seg, View, segment_filter
from app.explore_scan import ScanPlan, flag_sql
from app.explore_standouts import chart_spec, said_first, standout
from app.explore_trend import bucket, following
from app.explore_words import all_of, condition_label, fmt_apart, fmt_gap, fmt_share, fmt_value
from app.filters import compile_filter, describe_filter
from app.sqlutil import find_column, missing_column, norm, qi, shorten
from app.stats import Bridge, Sums

A_ONLY, B_ONLY, BOTH = 1, 2, 3  # values of __s, the side of a row
ELSEWHERE = "everything else"
_OPPOSITE = {"worse": "better", "better": "worse", "higher": "lower", "lower": "higher"}
_SPLIT_FAMILIES = ("date", "datetime", "int", "decimal")
_PAIRING_GRAINS = ("day", "week", "month")


class CompareRules(NamedTuple):
    """Thresholds of comparisons and guards (set in ``app/explore.py``)."""

    guard_dims: int  # other dimensions a gap is checked like-for-like on
    guard_shown: int  # standouts that get a guard
    drivers: int  # segments named as drivers of a difference
    per_dim: int  # ... of one column at most
    per_day_under: int  # totals of periods shorter than this many days are shown per day, else per week
    material: float  # a driver accounts for at least this share of the difference ...
    lift: float  # ... and for this many times its share of the volume (else it is just a large segment)
    pairing_rows: int  # rows a period needs before periods are compared one against another
    max_values: int  # a column with more values than this is no guard dimension


@dataclass(frozen=True)
class Sides:
    """A comparison as asked, checked against the table."""

    kind: str
    a_label: str  # "before Mar 9, 2026", "everything else"
    b_label: str
    a_words: str  # what follows a value in a sentence: "before Mar 9, 2026", "elsewhere", "for Ground"
    b_words: str
    spec: dict  # the comparison as a chart spec carries it (it stands on its own)
    spec_filter: Any  # ... and the filter that goes with it
    more: tuple[str, ...] = ()  # columns of `src`: the side of a row, the day it falls on
    day: str | None = None  # the name of that day column
    at: date | None = None  # a split on a date column: the first day of B
    mid_day: bool = False  # ... which A has a part of too (a split at a time of day)
    columns: frozenset[str] = frozenset()  # the columns the sides are made of (normalised): no drivers, no guard on them


def plan_sides(compare: Any, view_filters: tuple[Any, list, Any], columns: list[dict], table_name: str,
               path_words: list[str], timeline: Any) -> Sides | None:  # fmt: skip
    """The comparison a request asks for; None when it asks for none. `view_filters` is (scope,
    path, the filter of the rows the measure keeps)."""
    if compare is None:
        return None
    scope, path, keep = view_filters
    kind = compare.get("kind")
    if kind == "rest":
        if not path:
            raise UserError(
                "There is nothing else to compare with yet.", "Drill into a segment first, or compare before and after a date."
            )
        on_path = all_of(*path)
        spec = {"kind": "filters", "a": {"not": on_path}, "b": on_path, "a_label": ELSEWHERE, "b_label": " → ".join(path_words)}
        return Sides("rest", ELSEWHERE, " → ".join(path_words), "elsewhere", "here", spec, all_of(scope, keep))
    if kind == "split":
        name, at = compare.get("col"), compare.get("at")
        if not isinstance(name, str) or not name:
            raise UserError("Pick the column to split on.", "A date such as the ship date, or a number.")
        column = find_column(columns, name)
        if column is None:
            raise missing_column(name, table_name)
        if column["family"] not in _SPLIT_FAMILIES:
            raise UserError(
                f'"{column["name"]}" is neither a date nor a number, so rows cannot be split before and after a value of it.',
                "Pick a date or a number column.",
            )
        if at is None or (isinstance(at, str) and not at.strip()):
            raise UserError(f'Pick the value of "{column["name"]}" to split at.')
        before = {"col": column["name"], "op": "<", "value": at}
        since = {"col": column["name"], "op": ">=", "value": at}
        a_sql, b_sql = compile_filter(before, columns, table_name), compile_filter(since, columns, table_name)
        dated = column["family"] in ("date", "datetime")
        day, mid_day = None, False
        if dated:
            try:
                moment = datetime.fromisoformat(str(at).strip())
            except ValueError:
                raise UserError(f'"{at}" is not a date to split "{column["name"]}" at.', "Write it as 2026-03-09.") from None
            day, mid_day = moment.date(), column["family"] == "datetime" and moment.time() != time()
        a_label, b_label = condition_label(before), condition_label(since)
        more = [_side_sql(a_sql, b_sql)]
        if dated:
            more.append(f"CAST({qi(column['name'])} AS DATE) AS __cd")
        spec = {"kind": "split", "col": column["name"], "at": at}
        return Sides("split", a_label, b_label, a_label, b_label, spec, all_of(scope, *path, keep), tuple(more),
                     "__cd" if dated else None, day, mid_day, frozenset({norm(column["name"])}))  # fmt: skip
    if kind == "filters":
        a, b = compare.get("a"), compare.get("b")
        if not isinstance(a, dict) or not isinstance(b, dict):
            raise UserError("A comparison needs two sides.", "Pick the rows of A and the rows of B.")
        a_sql, b_sql = compile_filter(a, columns, table_name), compile_filter(b, columns, table_name)
        a_label = str(compare.get("a_label") or describe_filter(a))
        b_label = str(compare.get("b_label") or describe_filter(b))
        spec = {"kind": "filters", "a": a, "b": b, "a_label": a_label, "b_label": b_label}
        return Sides("filters", a_label, b_label, f"for {a_label}", f"for {b_label}", spec, all_of(scope, *path, keep),
                     (_side_sql(a_sql, b_sql),), "__day" if timeline is not None else None,
                     columns=frozenset(path_columns([a, b])))  # fmt: skip
    raise UserError("That kind of comparison is not known.", "Compare with everything else, before and after a date, or two filters.")


def _side_sql(a_sql: str | None, b_sql: str | None) -> str:
    a, b = f"coalesce(({a_sql or 'TRUE'}), FALSE)", f"coalesce(({b_sql or 'TRUE'}), FALSE)"
    return f"(CASE WHEN {a} AND {b} THEN {BOTH} WHEN {a} THEN {A_ONLY} WHEN {b} THEN {B_ONLY} END) AS __s"


# ---------------------------------------------------------------- statements


def rest_sets(plan: ScanPlan, positions: list[int]) -> tuple[list[str], list[tuple[str, ...]]]:
    """(columns, sets) for `grouped_sql` over the kept rows off the path: by each of some dimensions."""
    columns = [plan.key(position) for position in positions]
    return columns, [(name,) for name in columns]


def sides_sets(plan: ScanPlan, sides: Sides) -> tuple[list[str], list[tuple[str, ...]]]:
    """(columns, sets) for `grouped_sql` over the kept path rows that are on a side: each side as a
    whole, by day and by every dimension. `plan` carries the columns of the sides."""
    keys = [plan.key(position) for position in range(len(plan.dims))]
    columns = ["__s", *([sides.day] if sides.day else []), *keys]
    return columns, [("__s",), *([("__s", sides.day)] if sides.day else []), *(("__s", key) for key in keys)]


def flag_sets(plan: ScanPlan, asked: list[tuple[Seg, list[int]]]) -> tuple[list[str], list[str], list[tuple[str, ...]]]:
    """(extra columns over `src`, their names, sets) for `grouped_sql` over the kept path rows: each
    of some segments and everything else on the path, by each of the other dimensions its gap is
    checked on. A segment judged with others set aside leaves their rows out here too (its flag is
    NULL on them)."""
    extra, flags, sets = [], [], []
    for number, (seg, positions) in enumerate(asked):
        mine = flag_sql(plan, seg.dim, list(seg.keys))
        aside = [flag_sql(plan, other.dim, list(other.keys)) for other in seg.aside]
        test = f"CASE WHEN {' OR '.join(aside)} THEN NULL ELSE {mine} END" if aside else mine
        extra.append(f"{test} AS __f{number}")
        flags.append(f"__f{number}")
        sets += [(f"__f{number}", plan.key(position)) for position in positions]
    return extra, flags, sets


# ---------------------------------------------------------------- the two sides


@dataclass
class Comparison:
    """The two sides of a comparison, lined up on every dimension."""

    sides: Sides
    a: Sums
    b: Sums
    a_by: list[dict[Any, Sums]]  # per dimension: segment -> Sums on side A
    b_by: list[dict[Any, Sums]]
    a_days: dict[date, Sums] = field(default_factory=dict)
    b_days: dict[date, Sums] = field(default_factory=dict)
    both: int = 0  # kept rows that are on both sides
    per: str | None = None  # "week" | "day": totals are shown per this
    per_a: float = 1.0
    per_b: float = 1.0
    days_a: int | None = None
    days_b: int | None = None
    bridges: list[Bridge] = field(default_factory=list)
    change: stats.Change | None = None

    def parts(self, position: int) -> dict[Any, stats.BridgeSegment]:
        return {part.key: part for part in self.bridges[position].segments}

    def cmp_of(self, position: int, keys: tuple) -> dict | None:
        """The `cmp` block of one segment, or of several folded into one (their parts added up)."""
        parts = self.parts(position)
        found = [parts[key] for key in keys if key in parts]
        additive = self.bridges[position].family == "sum"
        if not found:
            return None
        if len(found) == 1:
            return found[0].as_dict(additive)
        a = Sums.total(self.a_by[position][part.key] for part in found if part.key in self.a_by[position])
        b = Sums.total(self.b_by[position][part.key] for part in found if part.key in self.b_by[position])
        top_a, top_b = sum(part.top_a for part in found), sum(part.top_b for part in found)
        a_value, b_value = (top_a, top_b) if additive else (a.value() if a.n else None, b.value() if b.n else None)
        delta = top_b - top_a if additive else None if a_value is None or b_value is None else b_value - a_value
        contribution = top_b - top_a if additive else sum(part.contribution for part in found)
        return {
            "a_value": a_value,
            "b_value": b_value,
            "a_share": sum(part.a_share for part in found),
            "b_share": sum(part.b_share for part in found),
            "delta": delta,
            "like_for_like": None if additive else sum(part.like_for_like for part in found),
            "mix": None if additive else sum(part.mix for part in found),
            "contribution": contribution,
            "tag": "new" if not a.n else "gone" if not b.n else None,
        }

    def bridge_body(self, position: int) -> dict | None:
        found = self.bridges[position]
        return found.as_dict() if found.ok else None


def _sided(table: dict[tuple, Sums], scan: Any) -> tuple[dict[Any, Sums], dict[Any, Sums]]:
    """A table keyed by (side, value) as (A: value -> Sums, B: value -> Sums); rows of both sides count on both."""
    a: dict[Any, Sums] = {}
    b: dict[Any, Sums] = {}
    for (side, *rest), sums in table.items():
        key = rest[0] if rest else None
        for out, wanted in ((a, (A_ONLY, BOTH)), (b, (B_ONLY, BOTH))):
            if side in wanted and sums.n:
                out[key] = out[key] + sums if key in out else sums
    return a, b


def _empty(view: View, label: str) -> UserError:
    return UserError(
        f"There are no rows {shorten(label, 60)} that {view.measure.name} can be worked out on, so there is nothing to compare.",
        "Pick another split, or widen the filters.",
    )


def from_rest(view: View, sides: Sides, rest_tables: dict[int, dict[Any, Sums]], rules: CompareRules) -> Comparison:
    """This against everything else: B = the path rows (the scan has them), A = the rest of the scope."""
    scan = view.scan
    count = len(scan.plan.dims)
    b_by = [{key: scan.sums(row) for key, row in scan.segments[position].items()} for position in range(count)]
    out = Comparison(sides, view.rest, view.total, [rest_tables.get(position, {}) for position in range(count)], b_by)
    return _finish(view, out, rules)


def from_tables(view: View, sides: Sides, tables: list[dict[tuple, Sums]], rules: CompareRules) -> Comparison:
    """A split or two filters: the sides as read with `sides_sets`."""
    scan = view.scan
    whole_a, whole_b = _sided(tables[0], scan)
    out = Comparison(sides, whole_a.get(None, scan.sums(None)), whole_b.get(None, scan.sums(None)), [], [])
    out.both = int(tables[0][(BOTH,)].n) if (BOTH,) in tables[0] else 0
    first = 1
    if sides.day:
        days_a, days_b = _sided(tables[1], scan)
        out.a_days = {day: sums for day, sums in days_a.items() if day is not None}
        out.b_days = {day: sums for day, sums in days_b.items() if day is not None}
        first = 2
    for table in tables[first:]:
        a, b = _sided(table, scan)
        out.a_by.append(a)
        out.b_by.append(b)
    return _finish(view, out, rules)


def _finish(view: View, out: Comparison, rules: CompareRules) -> Comparison:
    sides = out.sides
    if not out.a.n:
        raise _empty(view, "elsewhere" if sides.kind == "rest" else sides.a_words)
    if not out.b.n:
        raise _empty(view, "here" if sides.kind == "rest" else sides.b_words)
    if view.measure.family == "sum":
        out.days_a, out.days_b = _lengths(out)
        if out.days_a and out.days_b and out.days_a != out.days_b:
            out.per = "day" if min(out.days_a, out.days_b) < rules.per_day_under else "week"
            unit = 1.0 if out.per == "day" else 7.0
            out.per_a, out.per_b = out.days_a / unit, out.days_b / unit
    out.change = stats.change_gap(out.a, out.b, per_a=out.per_a, per_b=out.per_b)
    out.bridges = [stats.bridge(a, b, per_a=out.per_a, per_b=out.per_b) for a, b in zip(out.a_by, out.b_by)]
    return out


def _lengths(out: Comparison) -> tuple[int | None, int | None]:
    """How many days each side covers, when the two sides are two periods: a split on a date runs
    from the first day with rows to the day before the split, and from the split to the last day
    with rows (a split at a time of day counts that day on both sides); two filters count when
    their days do not overlap."""
    if not out.a_days or not out.b_days:
        return None, None
    a_first, a_last, b_first, b_last = min(out.a_days), max(out.a_days), min(out.b_days), max(out.b_days)
    if out.sides.at is not None:
        return (out.sides.at - a_first).days + out.sides.mid_day, (b_last - out.sides.at).days + 1
    if a_last < b_first or b_last < a_first:
        return (a_last - a_first).days + 1, (b_last - b_first).days + 1
    return None, None


# ---------------------------------------------------------------- the compare block


def _period_values(out: Comparison, family: str, min_rows: int) -> tuple[list[float], list[float], str] | None:
    """The values of each side's periods in time order, at the finest grain (day, week, month)
    whose every period holds enough rows. A period of a total counts only when the side covers the
    whole of it (a week cut in two by the split would look like a small week)."""
    if not out.a_days or not out.b_days:
        return None
    one_day = timedelta(days=1)
    spans = []
    for days, is_b in ((out.a_days, False), (out.b_days, True)):
        first, last = min(days), max(days)
        if out.sides.at is not None:  # a split: each side runs up to the split itself
            first, last = (out.sides.at, last) if is_b else (first, out.sides.at - (not out.sides.mid_day) * one_day)
        spans.append((first, last))
    grouped: dict[str, list[dict[date, Sums]]] = {}
    for grain in _PAIRING_GRAINS:
        grouped[grain] = []
        for days, (first, last) in zip((out.a_days, out.b_days), spans):
            periods: dict[date, Sums] = {}
            for day, sums in days.items():
                start = bucket(day, grain)
                if family == "sum" and (start < first or following(start, grain) - one_day > last):
                    continue
                periods[start] = periods[start] + sums if start in periods else sums
            grouped[grain].append(periods)
    rows = {grain: [sums.n for side in pair for sums in side.values()] for grain, pair in grouped.items() if pair[0] and pair[1]}
    grain = stats.finest_grain(rows, min_rows=min_rows, grains=_PAIRING_GRAINS)
    if grain is None:
        return None
    values = [[side[start].sa if family == "sum" else side[start].value() for start in sorted(side)] for side in grouped[grain]]
    return values[0], values[1], grain


def _noise(view: View, out: Comparison, here_noise: dict | None, rules: CompareRules) -> dict | None:
    """The noise label of the difference. This-against-the-rest is the path's own label."""
    if out.sides.kind == "rest":
        return here_noise
    measure, change = view.measure, out.change
    evidence: dict[str, Any] = dict(view.rules.label, m=1)
    if change.lo is not None and change.hi is not None:
        evidence.update(lo=fmt_gap(change.lo, measure.format), hi=fmt_gap(change.hi, measure.format))
    periods = _period_values(out, measure.family, rules.pairing_rows)
    if periods is not None:
        evidence.update(a_periods=periods[0], b_periods=periods[1], grain=periods[2])
    return stats.change_noise(out.a, out.b, per_a=out.per_a, per_b=out.per_b, better=measure.better, **evidence).as_dict()


def _shown(view: View, value: Any, out: Comparison | None = None) -> str:
    text = fmt_value(value, view.measure.format)
    return f"{text} per {out.per}" if out is not None and out.per else text


def _both(view: View, a: Any, b: Any, out: Comparison | None = None) -> tuple[str, str]:
    """(A, B) as they read side by side, B with "per week" where totals are scaled: two values
    that differ never read the same."""
    one, other = fmt_apart(a, b, view.measure.format)
    return one, f"{other} per {out.per}" if out is not None and out.per else other


def compare_body(view: View, out: Comparison, here_noise: dict | None, guard: dict | None, drivers: list[Driver],
                 offsets: list[Driver], rules: CompareRules) -> dict:  # fmt: skip
    """The `compare` object of the response."""
    change, sides, scan = out.change, out.sides, view.scan
    return {
        "kind": sides.kind,
        "a": {"label": sides.a_label, **scan.body(out.a), "value": change.a_value, "days": out.days_a},
        "b": {"label": sides.b_label, **scan.body(out.b), "value": change.b_value, "days": out.days_b},
        "delta": change.delta,
        "relative": change.relative,
        "noise": _noise(view, out, here_noise, rules),
        "guard": guard,
        "sentence": headline(view, out, drivers, offsets),
        "per": out.per,
        "both": out.both,
    }


# ---------------------------------------------------------------- the like-for-like guard


def guard_positions(view: View, own: set[int], rules: CompareRules, skip_columns: set[str] = frozenset()) -> list[int]:
    """The other dimensions a gap is checked like-for-like on: the ones that separate the measure
    most, a column with very many values and a column that restates the measure aside."""
    cards = [
        card
        for card in view.cards
        if card.position not in own
        and not card.restates
        and 2 <= len(card.segs) <= rules.max_values
        and norm(card.plan.dim["col"]) not in skip_columns
    ]
    cards.sort(key=lambda card: -card.spread)
    return [card.position for card in cards[: rules.guard_dims]]


def path_columns(path: list) -> set[str]:
    """The columns a drill path puts plain conditions on (normalised names)."""
    found = set()
    for step in path:
        parts = step.get("all") or [] if isinstance(step, dict) and set(step) == {"all"} else [step]
        found |= {norm(part["col"]) for part in parts if isinstance(part, dict) and isinstance(part.get("col"), str)}
    return found


def guard_body(view: View, rest: dict[int, dict[Any, Sums]], seg: dict[int, dict[Any, Sums]], seg_label: str,
               rest_label: str | None = None) -> dict | None:  # fmt: skip
    """The like-for-like guard of a gap (design 2.6) over the dimensions of `seg` / `rest`
    (position -> cell -> Sums of the segment / of everything else), as the response carries it.
    None when there is no gap to guard (a count of rows) or nothing to check it on. With
    `rest_label` the two are the sides A (`rest`) and B (`seg`) of a comparison, and the words say
    "the difference" where a segment has "its gap"."""
    guards = {position: stats.like_for_like_guard(rest.get(position, {}), cells) for position, cells in seg.items()}
    if not guards:
        return None
    summary = stats.combine_guards(guards)
    worst = summary.guard
    if worst is None or worst.gap is None or (worst.gap == 0 and not worst.hidden_offset):
        return None
    measure = view.measure
    per_row = " per row" if measure.family == "sum" else ""

    def signed(value: float | None) -> str:
        return fmt_gap(value, measure.format) + per_row

    def label(position: Any) -> str:
        return view.cards[position].plan.label

    dim = label(summary.dim)
    word = stats.direction_word(worst.gap, measure.better)
    like = summary.like_for_like
    if worst.hidden_offset:  # a flat total that hides two opposite moves is told as that, whatever the label
        text = stats.hidden_offset_sentence(measure.name, signed(like), signed(worst.gap - like), f"{dim} values")
    elif summary.label == stats.HOLDS:
        text = stats.holds_sentence(signed(abs(like))[1:], [label(position) for position in summary.held[:3]], word=word)
    elif summary.label in (stats.PARTLY, stats.MOSTLY_MIX) and rest_label is not None:
        much = "part" if summary.label == stats.PARTLY else "most"
        text = f"{signed(worst.gap)} → {signed(like)} on the same {dim} values: {much} is volume shifting."
    elif summary.label == stats.PARTLY:
        text = stats.partly_mix_sentence(seg_label, signed(worst.gap), signed(like), dim)
    elif summary.label == stats.MOSTLY_MIX:
        text = stats.mostly_mix_sentence(seg_label, signed(worst.gap), signed(like), dim)
    elif summary.label == stats.REVERSES:
        side = 1 if worst.gap > 0 else -1
        heaviest = max(worst.bridge.segments, key=lambda part: side * part.mix)
        more_of = view.cards[summary.dim].label_of(heaviest.key)
        text = stats.reverses_sentence(rest_label or ELSEWHERE, seg_label, dim, worst.cells_opposite, worst.cells, more_of,
                                       worse=word, better=_OPPOSITE[word])  # fmt: skip
    elif rest_label is not None:
        text = f"No like-for-like: {seg_label} and {rest_label} share too few {dim} values."
    else:
        text = stats.cannot_compare_sentence(seg_label, dim)
    return {
        "label": summary.label,
        "name": stats.GUARD_NAMES[summary.label],
        "text": text,
        "dim": view.cards[summary.dim].plan.dim,
        "gap": worst.gap,
        "like_for_like": like,
        "mix": None if like is None else worst.gap - like,
        "comparable": worst.comparable,
        "checked": [label(position) for position in summary.checked],
        "held": [label(position) for position in summary.held],
        "hidden_offset": worst.hidden_offset,
    }


def cells_of_pair(table: dict[tuple, Sums], keys: tuple, first: bool) -> tuple[dict[Any, Sums], dict[Any, Sums]]:
    """(everything else: cell -> Sums, the segment: the same) out of the pair table of the segment's
    column and another one; `first` says the segment's column is the table's first."""
    rest: dict[Any, Sums] = {}
    mine: dict[Any, Sums] = {}
    for (one, other), sums in table.items():
        own, cell = (one, other) if first else (other, one)
        out = mine if own in keys else rest
        if sums.n:
            out[cell] = out[cell] + sums if cell in out else sums
    return rest, mine


def read_flags(asked: list[tuple[Seg, list[int]]], tables: list[dict[tuple, Sums]]) -> list[tuple[dict, dict]]:
    """Per asked segment (rest: position -> cell -> Sums, segment: the same), from the tables of `flag_sets`."""
    out, number = [], 0
    for _, positions in asked:
        rest: dict[int, dict[Any, Sums]] = {}
        mine: dict[int, dict[Any, Sums]] = {}
        for position in positions:
            for (flag, key), sums in tables[number].items():
                if flag is not None and sums.n:
                    (mine if flag else rest).setdefault(position, {})[key] = sums
            mine.setdefault(position, {})
            number += 1
        out.append((rest, mine))
    return out


# ---------------------------------------------------------------- what stands out in a comparison


@dataclass
class Driver:
    """A segment that accounts for a good part of a difference."""

    position: int
    part: stats.BridgeSegment
    amount: float  # its contribution, in the units of the difference
    share: float  # ... as a share of it


def find_drivers(view: View, out: Comparison, rules: CompareRules) -> tuple[list[Driver], list[Driver]]:
    """(drivers, offsets): the segments that account for most of the difference, largest first and
    at most `per_dim` a column, and the ones that pull the other way. A segment counts with enough
    rows on its sides, a contribution of at least a tenth of the difference and - when it is on
    both sides - a change of its own that luck would not give among all the segments scanned. A
    driver also accounts for clearly more of the difference than it holds of the volume: where every
    segment moved alike, the largest one is no driver."""
    delta = out.change.delta
    min_rows, likely = view.rules.gap["min_rows"], view.rules.label["likely"]
    if not delta or min(out.a.n, out.b.n) < min_rows:  # no difference, or a side too thin to say what drives it
        return [], []
    additive = view.measure.family == "sum"
    drivers: list[Driver] = []
    offsets: list[Driver] = []
    for card in view.cards:
        if not card.standouts or len(out.a_by[card.position]) + len(out.b_by[card.position]) < 3:
            continue
        if norm(card.plan.dim["col"]) in out.sides.columns:
            continue
        found = []
        for part in out.bridges[card.position].segments:
            if part.key is None:
                continue
            amount = part.top_delta if additive else part.contribution
            a = out.a_by[card.position].get(part.key)
            b = out.b_by[card.position].get(part.key)
            rows = [side.n for side in (a, b) if side is not None]
            if abs(amount) < rules.material * abs(delta) or min(rows, default=0) < min_rows:
                continue
            if a is not None and b is not None:
                change = stats.change_gap(a, b, per_a=out.per_a, per_b=out.per_b)
                chance = stats.chance_by_luck(change.z_luck)
                if chance is None or chance * view.scanned > likely:
                    continue
            found.append(Driver(card.position, part, amount, amount / delta))
        found.sort(key=lambda driver: -abs(driver.amount))
        lifted = [driver for driver in found if driver.share >= rules.lift * 0.5 * (driver.part.a_share + driver.part.b_share)]
        drivers += lifted[: rules.per_dim]
        offsets += [driver for driver in found if driver.share < 0][:1]
    drivers, offsets = _told_once(view, out, drivers), _told_once(view, out, offsets)
    drivers.sort(key=lambda driver: -abs(driver.amount))
    offsets.sort(key=lambda driver: -abs(driver.amount))
    return drivers[: rules.drivers], offsets[:1]


def _same_rows(one: Sums | None, other: Sums | None) -> bool:
    """Two segments of different columns hold the same rows, as far as their sums can tell."""
    if one is None or other is None:
        return one is other
    pairs = ((one.sa, other.sa), (one.sb, other.sb))
    return one.n == other.n and all((a is None) == (b is None) and (a is None or math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)) for a, b in pairs)


def _told_once(view: View, out: Comparison, found: list[Driver]) -> list[Driver]:
    """The drivers without those that hold the same rows as another on both sides (a code and its
    joined name, a joined attribute that is one-to-one with a driver): such a difference is told
    once, by the column a person would say on a slide (`said_first`)."""

    def rows(driver: Driver) -> list[Sums | None]:
        return [by[driver.position].get(driver.part.key) for by in (out.a_by, out.b_by)]

    kept: list[Driver] = []
    for driver in sorted(found, key=lambda item: said_first(view, item.position, view.cards[item.position].label_of(item.part.key))):
        if not any(other.position != driver.position and all(map(_same_rows, rows(driver), rows(other))) for other in kept):
            kept.append(driver)
    return kept


def _part_of(share: float) -> str | None:
    """A driver's share of the difference in words; None when it is more than all of it (others
    pull the other way, and "140%" explains nothing)."""
    return fmt_share(share) if 0 <= share <= 1 else None


def headline(view: View, out: Comparison, drivers: list[Driver], offsets: list[Driver] | None = None) -> str:
    """ "{Measure} went {A} → {B} ({Δ}). {Seg} accounts for {c} ({share}); {Seg2} offset {c2}." """
    measure, change, sides = view.measure, out.change, out.sides
    fmt = measure.format
    (a, b), delta = _both(view, change.a_value, change.b_value, out), fmt_gap(change.delta, fmt)
    named: dict[str, Any] = {}
    if drivers:
        first = drivers[0]
        named.update(seg=view.cards[first.position].label_of(first.part.key), contribution=fmt_gap(first.amount, fmt),
                     share=_part_of(first.share))  # fmt: skip
        same_column = [offset for offset in offsets or [] if offset.position == first.position]
        if same_column:
            named.update(offset_seg=view.cards[first.position].label_of(same_column[0].part.key),
                         offset=fmt_gap(abs(same_column[0].amount), fmt)[1:])  # fmt: skip
    told = stats.change_sentence(measure.name, a, b, delta, **named)
    if sides.kind == "split":
        return told
    plain = stats.change_sentence(measure.name, a, b, delta)
    return f"{measure.name} is {b} {sides.b_words} vs {a} {sides.a_words} ({delta}).{told[len(plain) :]}"


def _compare_chart(view: View, out: Comparison, kind: str, position: int, title: str, highlight: list[str]) -> dict:
    card = view.cards[position]
    spec = chart_spec(view, kind, card.plan.dim, title, card.plan.label, highlight)
    spec.update(compare=out.sides.spec, filter=out.sides.spec_filter, reference=None, sort="none" if card.plan.ordered else "value_desc")
    spec["subtitle"] = f"{spec['subtitle']}: {out.sides.b_label} vs {out.sides.a_label}"
    return spec


def _driverstandout(view: View, out: Comparison, driver: Driver, kind: str) -> dict:
    measure, sides, part = view.measure, out.sides, driver.part
    card = view.cards[driver.position]
    fmt, label = measure.format, card.label_of(part.key)
    additive = measure.family == "sum"
    total = fmt_gap(out.change.delta, fmt)
    amount = fmt_gap(driver.amount, fmt)
    share = _part_of(driver.share)
    weight = f"{fmt_share(part.a_share)} → {fmt_share(part.b_share)} of {measure.volume_words}"
    if driver.share < 0:
        accounts = f"Pulls the other way: {amount} against {total} overall."
    else:
        accounts = f"{amount} of the {total} overall{f' ({share})' if share else ''}."
    if part.tag in ("new", "gone"):
        only, value = (sides.b_words, part.top_b if additive else part.b_value) if part.tag == "new" else (
            sides.a_words, part.top_a if additive else part.a_value)  # fmt: skip
        there = part.b_share if part.tag == "new" else part.a_share
        sentence = (f"{label} only {only}: {_shown(view, value, out if additive else None)}, {fmt_share(there)} "
                    f"of {measure.volume_words}. {accounts}")  # fmt: skip
    elif additive:
        was, now = _both(view, part.top_a, part.top_b, out)
        sentence = f"{label}: {was} → {now} ({fmt_gap(part.top_delta, fmt)}). {accounts}"
    else:
        was, now = _both(view, part.a_value, part.b_value)
        sentence = f"{label}: {was} → {now} ({fmt_gap(part.delta, fmt)}), {weight}. {accounts}"
    a, b = out.a_by[driver.position].get(part.key), out.b_by[driver.position].get(part.key)
    noise = None
    if a is not None and b is not None:
        noise = stats.change_noise(a, b, per_a=out.per_a, per_b=out.per_b, better=measure.better,
                                   **dict(view.rules.label, m=view.scanned))  # fmt: skip
    title = f"{label}: {' → '.join(_both(view, *((part.top_a, part.top_b, out) if additive else (part.a_value, part.b_value))))}"
    return standout(
        kind,
        sentence,
        why=" ".join(noise.why) if noise is not None and noise.why else "",
        dim=card.plan.dim,
        filter=segment_filter(card.plan, (part.key,)),
        noise=noise.as_dict() if noise is not None else None,
        chart=_compare_chart(view, out, "waterfall" if additive else "dumbbell", driver.position, title, [label]),
        score=abs(driver.amount),
    )


def _bridgestandout(view: View, out: Comparison, position: int) -> dict | None:
    """ "Of the {Δ}: {m} comes from more of the volume going to ... where {measure} is higher, {l} from ..." """
    found, measure, card = out.bridges[position], view.measure, view.cards[position]
    if not found.ok:
        return None
    parts = found.as_dict()
    if not parts["mix"] and not parts["like_for_like"]:
        return None  # a count of rows: all of the difference is volume
    fmt = measure.format
    name = f"{measure.name} per row" if measure.family == "sum" else measure.name
    sentence = stats.bridge_sentence(
        fmt_gap(parts["delta"], fmt),
        mix=fmt_gap(parts["mix"], fmt),
        like_for_like=fmt_gap(parts["like_for_like"], fmt),
        measure=name,
        dims=f"{card.plan.label} values",
        volume=fmt_gap(parts["volume"], fmt) if parts["volume"] is not None else None,
        toward="higher" if parts["mix"] >= 0 else "lower",
    )
    why = ("Like-for-like: each value's own change at its average share. Mix: the change in each value's share "
           "times its distance from the overall. The parts add up exactly.")  # fmt: skip
    title = f"{measure.name}: what is mix and what is like-for-like, by {card.plan.label}"
    return standout("change", sentence, why=why, dim=card.plan.dim,
                    chart=_compare_chart(view, out, "bridge", position, title, []))  # fmt: skip


def compare_standouts(view: View, out: Comparison, guard: dict | None, drivers: list[Driver], offsets: list[Driver],
                      cautions: list[dict], body: dict, most: int) -> list[dict]:  # fmt: skip
    """What stands out in a comparison: cautions (the data's, then a gap that reverses or two moves
    that cancel out like-for-like), the difference itself with its main driver, its split into mix
    and like-for-like, the segments that drive it and one that pulls the other way."""
    measure = view.measure
    found = list(cautions)
    if guard is not None and (guard["label"] == stats.REVERSES or guard["hidden_offset"]):
        why = f"The like-for-like check compares the two sides value by value of {guard['checked'][0]}."
        found.append(standout("caution", guard["text"], why=why, dim=guard["dim"]))
    eligible = [card for card in view.cards if card.standouts and out.bridges[card.position].ok]
    eligible.sort(key=lambda card: -card.spread)
    position = drivers[0].position if drivers else eligible[0].position if eligible else None
    told = []
    if position is not None:
        card = view.cards[position]
        additive = measure.family == "sum"
        title = f"{measure.name}: {' → '.join(_both(view, out.change.a_value, out.change.b_value, out))}"
        highlight = [card.label_of(drivers[0].part.key)] if drivers else []
        told.append(standout("change", body["sentence"], why=" ".join(body["noise"]["evidence"].get("why") or []) if body["noise"] else "",
                             dim=card.plan.dim, noise=body["noise"], guard=guard,
                             chart=_compare_chart(view, out, "waterfall" if additive else "dumbbell", position, title, highlight)))  # fmt: skip
        split = _bridgestandout(view, out, position)
        if split is not None:
            told.append(split)
    else:
        told.append(standout("change", body["sentence"], noise=body["noise"], guard=guard))
    # a segment that pulls the other way is a bright spot only when that way is the better one
    against = [
        _driverstandout(view, out, offset, "bright_spot" if stats.direction_word(offset.amount, measure.better) == "better" else "segment")
        for offset in offsets
    ]
    room = max(1, most - len(told) - len(against))
    told += [_driverstandout(view, out, driver, "segment") for driver in drivers[:room]]
    return found + told + against
