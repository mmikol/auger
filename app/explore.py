"""Explore: one request in, everything the Explore view shows out (SPEC 8, design
root-cause-analytics.md).

`explore(case, body, lane)` answers `POST C/explore`: the measure on the rows of scope AND path
("here") against everything else in the scope, its trend with a verdict, one card per dimension
with every segment against the rest, what stands out, and the path's share of volume and of the
problem. All the maths is ``app/stats.py``; the pieces around it:

    explore_measure.py    a Measure as two per-row parts a and b, the rows left out and why
    explore_dims.py       the facts of a table, automatic dimensions, the timeline and its grain
    explore_scan.py       the one-statement scan (GROUPING SETS) and its reader
    explore_trend.py      points, unfinished periods, the time verdict
    explore_cards.py      segments against the rest, noise labels, card order, the folded tail
    explore_standouts.py  cautions, time, segments (de-duplicated), concentration, ranges, bright spot
    explore_compare.py    A against B: the two sides, the bridge of every dimension, the like-for-like guard
    explore_pairs.py      two dimensions at once: hot spots and their heatmaps
    explore_size.py       `POST C/explore/size`: what closing a gap would be worth
    explore_words.py      numbers and conditions in plain words

Every threshold is a named constant below, so the method can be tuned in one place; the modules
take them as rule tuples. Results are remembered per (table, request). docs/METHODS.md says in
plain words what every rule does.
"""

from __future__ import annotations

import math
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

import duckdb
import orjson

from app import engine, measures, nodes, stats
from app.case import Case
from app.errors import UserError
from app.explore_cards import NO_GAP, CardRules, Seg, View, build_cards, card_body, history_totals
from app.explore_compare import (
    CompareRules,
    cells_of_pair,
    compare_body,
    compare_standouts,
    find_drivers,
    flag_sets,
    from_rest,
    from_tables,
    guard_body,
    guard_positions,
    path_columns,
    plan_sides,
    read_flags,
    rest_sets,
    sides_sets,
)
from app.explore_dims import DimRules, Facts, automatic_dims, date_window, explicit_dims, table_facts, time_columns, time_plan
from app.explore_measure import MeasureModel, measure_model
from app.explore_scan import (
    DAY_HI,
    DAY_LO,
    ROWS,
    Scan,
    ScanPlan,
    context_sql,
    extras_sql,
    flag_sql,
    grouped_sql,
    overlap_sql,
    read_context,
    read_extras,
    read_grouped,
    read_overlap,
    read_scan,
    read_tops,
    ref_sql,
    scan_sql,
    tops_sql,
)
from app.explore_pairs import PairRules, combination_standout, pair_positions, pairs_body, read_pairs
from app.explore_standouts import (
    Overlaps,
    StandoutRules,
    bands_standouts,
    build_standouts,
    candidates,
    cautions,
    pick,
    split_picked,
    standout,
)
from app.explore_trend import Trend, TrendRules, build_trend
from app.explore_words import condition_label, fmt_count, fmt_gap, fmt_share
from app.filters import compile_filter, describe_filter
from app.sqlutil import db_error, time_limit

# ---------------------------------------------------------------- thresholds (design document values)

# dimensions (design 2.2)
MAX_DIMS = 30  # dimensions scanned at most
AS_IS_MAX = 50  # a dimension with more values than this is a long list ...
LONG_LIST_TOP = 12  # ... shown as its 12 largest segments plus "All others"
LONG_LIST_MAX = 2000  # more values than this cannot be broken down
NUMBERS_AS_IS = 8  # a number column with at most 8 values is used value by value
BANDS = 5  # ranges a number column is cut into
ID_ROWS_PER_VALUE = 3  # under 3 rows per value a column identifies rows
WEEKDAY_MIN_DAYS = 28  # a weekday dimension from 4 weeks of data
RESTATES = 0.90  # a column explaining over 90% of a % measure's variation restates it
TWIN_PAIRS = 12  # pairs of columns checked for saying the same thing

# segments (design 2.4) and noise labels (design 2.8)
MIN_ROWS = stats.MIN_ROWS  # rows on each side before a gap is judged
MIN_HITS = stats.MIN_HITS  # % measures: hits and misses on each side
MATERIAL_GAP = stats.MATERIAL_GAP  # a gap must be 10% of the overall value
CAUTION = stats.CAUTION  # conservative gap = |gap| - 2 SE
SOLID_CHANCE = stats.SOLID_CHANCE
LIKELY_CHANCE = stats.LIKELY_CHANCE
SIGN_CHANCE = stats.SIGN_CHANCE
SIGN_MIN_PERIODS = stats.SIGN_MIN_PERIODS
SIGN_MIN_ROWS = stats.SIGN_MIN_ROWS  # rows on each side for a period to count

# standouts (design 2.4)
MAX_STANDOUTS = 5
MAX_CAUTIONS = 2
MAX_PER_DIM = 2
MERGE_FROM = 3  # this many same-direction segments of a column become one sentence
OVERLAP_SHARE = stats.OVERLAP_SHARE
EXCESS_KEPT = stats.EXCESS_KEPT
CANDIDATES = 12  # best-scoring candidates checked against each other for overlap
CONCENTRATION_SHARE = stats.CONCENTRATION_SHARE
CONCENTRATION_MIN = 5  # values a column needs before "k of K make up ..." is said
CONCENTRATION_PART = 1 / 3  # ... and k is at most a third of K
MIN_ORDERED_BANDS = stats.MIN_ORDERED_BANDS

# cautions (design 3)
GIANT_FENCE = 10.0  # a giant row lies beyond Q3 + 10 IQR
GIANT_SHARE = 0.10  # ... and such rows hold over 10% of the total
GIANT_ROWS = 25  # ... being fewer than this many rows (the scan brings back this many top values)
LEFT_OUT_SHARE = 0.05  # rows left out of the measure are a caution from 5% of the rows
HOLLOW_SHARE = 0.10  # a period is unfinished when over 10% of its rows are left out ...
HOLLOW_TIMES = 2.0  # ... and that is over twice the usual share ...
HOLLOW_ROWS = 10  # ... and at least 10 rows; only the latest periods can be unfinished this way

# comparisons and the like-for-like guard (design 2.5, 2.6)
GUARD_DIMS = 5  # other dimensions a gap is checked like-for-like on
GUARD_SHOWN = 4  # segment standouts that get a guard (and the bright spot)
GUARD_MAX_VALUES = AS_IS_MAX  # a long list is no guard dimension: its cells are too thin
DRIVERS = 3  # segments named as drivers of a difference ...
DRIVERS_PER_DIM = 2  # ... of one column at most
DRIVER_LIFT = 1.5  # a driver accounts for 1.5 times its share of volume, or it is just a large segment
PER_DAY_UNDER = 14  # totals of periods shorter than 14 days are shown per day, else per week
PAIRING_MIN_ROWS = stats.PAIRINGS_MIN_ROWS  # rows a period needs before periods are compared one against another

# two dimensions (design 2.10)
PAIR_DIMS = 6  # pairs of the 6 most telling dimensions
PAIR_MAX_VALUES = 12  # values of a column in a heatmap; the rest fold into one
MAX_PAIRS = 3
HOT_MIN_ROWS = stats.HOT_MIN_ROWS
HOT_MAX_CELLS = stats.HOT_MAX_CELLS
HOT_MIN_SHARE = stats.HOT_MIN_SHARE

# trend (design 2.2, 2.7)
GRAIN_MIN_POINTS = stats.GRAIN_MIN_POINTS
GRAIN_MAX_POINTS = stats.GRAIN_MAX_POINTS
ROWS_PER_POINT = 20  # the automatic grain keeps about 20 rows in a period
TREND_MIN_ROWS = 20  # a rate over fewer rows than this in a period is not judged
MAX_POINTS = 1000  # longest trend drawn
EXTRA_MEASURES = 2

CACHE_SIZE = 48  # responses remembered per case
WHOLE_LIMIT = 2**63  # whole numbers from here on are taken as decimal numbers
MAX_NESTING = 64  # levels of nesting a request may have (a filter inside a filter inside ...)
QUERY_LIMIT_S = 30.0
SUGGESTED_MEASURES = 12

GAP_RULES = {"min_rows": MIN_ROWS, "min_hits": MIN_HITS, "material": MATERIAL_GAP, "caution": CAUTION}
LABEL_RULES = {
    "min_rows": MIN_ROWS,
    "solid": SOLID_CHANCE,
    "likely": LIKELY_CHANCE,
    "sign_chance": SIGN_CHANCE,
    "min_periods": SIGN_MIN_PERIODS,
}
DIM_RULES = DimRules(
    max_dims=MAX_DIMS,
    long_list_max=LONG_LIST_MAX,
    numbers_as_is=NUMBERS_AS_IS,
    bands=BANDS,
    id_rows_per_value=ID_ROWS_PER_VALUE,
    weekday_min_days=WEEKDAY_MIN_DAYS,
    grain_min_points=GRAIN_MIN_POINTS,
    grain_max_points=GRAIN_MAX_POINTS,
    rows_per_point=ROWS_PER_POINT,
    max_points=MAX_POINTS,
    twin_pairs=TWIN_PAIRS,
)
TREND_RULES = TrendRules(
    hollow_share=HOLLOW_SHARE, hollow_times=HOLLOW_TIMES, hollow_rows=HOLLOW_ROWS, min_rows=TREND_MIN_ROWS, likely=LIKELY_CHANCE
)
CARD_RULES = CardRules(
    gap=GAP_RULES,
    label=LABEL_RULES,
    sign_min_rows=SIGN_MIN_ROWS,
    as_is_max=AS_IS_MAX,
    long_list_top=LONG_LIST_TOP,
    restates=RESTATES,
)
STANDOUT_RULES = StandoutRules(
    max_standouts=MAX_STANDOUTS,
    max_cautions=MAX_CAUTIONS,
    max_per_dim=MAX_PER_DIM,
    merge_from=MERGE_FROM,
    overlap_share=OVERLAP_SHARE,
    excess_kept=EXCESS_KEPT,
    candidates=CANDIDATES,
    giant_fence=GIANT_FENCE,
    giant_share=GIANT_SHARE,
    giant_rows=GIANT_ROWS,
    left_out_share=LEFT_OUT_SHARE,
    concentration_share=CONCENTRATION_SHARE,
    concentration_min=CONCENTRATION_MIN,
    concentration_part=CONCENTRATION_PART,
    min_bands=MIN_ORDERED_BANDS,
)
COMPARE_RULES = CompareRules(
    guard_dims=GUARD_DIMS,
    guard_shown=GUARD_SHOWN,
    drivers=DRIVERS,
    per_dim=DRIVERS_PER_DIM,
    per_day_under=PER_DAY_UNDER,
    material=MATERIAL_GAP,
    lift=DRIVER_LIFT,
    pairing_rows=PAIRING_MIN_ROWS,
    max_values=GUARD_MAX_VALUES,
)
PAIR_RULES = PairRules(
    dims=PAIR_DIMS,
    max_values=PAIR_MAX_VALUES,
    max_pairs=MAX_PAIRS,
    min_rows=HOT_MIN_ROWS,
    likely=LIKELY_CHANCE,
    max_cells=HOT_MAX_CELLS,
    min_share=HOT_MIN_SHARE,
)


# ---------------------------------------------------------------- the request


@dataclass(frozen=True)
class Request:
    """`POST C/explore` as asked (SPEC 8)."""

    node: str
    measure: Any
    scope: Any
    path: tuple
    time: Any  # None = pick the timeline, False = no trend, or {"col", "grain"}
    dims: list | None
    compare: Any
    extras: tuple

    def key(self, *more: str) -> bytes:
        asked = [self.node, self.measure, self.scope, self.path, self.time, self.dims, self.compare, self.extras, more]
        return orjson.dumps(asked, option=orjson.OPT_SORT_KEYS)


def _tame(value: Any, depth: int = 0) -> Any:
    """The request with every whole number beyond 64 bits as a decimal number: such a number
    compares the same way, and it can be written back into the response. A request nested deeper
    than any filter built by hand is refused before anything walks down it."""
    if depth > MAX_NESTING:
        raise UserError("That request is nested too deeply to read.", "Simplify the filter first.")
    if isinstance(value, dict):
        return {key: _tame(inner, depth + 1) for key, inner in value.items()}
    if isinstance(value, list):
        return [_tame(inner, depth + 1) for inner in value]
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) >= WHOLE_LIMIT:
        try:
            return float(value)
        except OverflowError:
            raise UserError("A number in that request is too large to work with.") from None
    return value


def parse_request(body: Any) -> Request:
    """The request body checked for shape; what it names is checked against the table later."""
    if not isinstance(body, dict):
        raise UserError("That request cannot be read.")
    body = _tame(body)
    node = body.get("node")
    if not isinstance(node, str) or not node:
        raise UserError("Pick a table to explore.")
    scope, path, dims_asked = body.get("scope"), body.get("path") or [], body.get("dims")
    extras, compare, timeline = body.get("extra_measures") or [], body.get("compare"), body.get("time")
    if scope is not None and not isinstance(scope, dict):
        raise UserError("The filter on what counts cannot be read.")
    if not isinstance(path, list) or not all(isinstance(step, dict) for step in path):
        raise UserError("The drill-down must be a list of conditions.")
    if dims_asked is not None and not isinstance(dims_asked, list):
        raise UserError("The columns to break down by must be a list.")
    if compare is not None and not isinstance(compare, dict):
        raise UserError("The comparison cannot be read.")
    if not isinstance(extras, list):
        raise UserError("The extra measures of the trend must be a list.")
    if len(extras) > EXTRA_MEASURES:
        raise UserError(f"The trend takes at most {EXTRA_MEASURES} extra measures.")
    if timeline is not None and timeline is not False and not isinstance(timeline, dict):
        raise UserError("The time column of the trend cannot be read.")
    return Request(node, body.get("measure"), scope, tuple(path), timeline, dims_asked, compare, tuple(extras))


# ---------------------------------------------------------------- remembered results


def _recall(case: Case, key: bytes) -> dict | None:
    with case.lock:
        store: OrderedDict = case.memo.setdefault("explore", OrderedDict())
        found = store.get(key)
        if found is not None:
            store.move_to_end(key)
        return found


def _remember(case: Case, key: bytes, response: dict) -> None:
    with case.lock:
        store: OrderedDict = case.memo.setdefault("explore", OrderedDict())
        store[key] = response
        store.move_to_end(key)
        while len(store) > CACHE_SIZE:
            store.popitem(last=False)


# ---------------------------------------------------------------- pieces of the response


def _reasons(counted: list[tuple[int, str]]) -> str:
    if len(counted) == 1:
        return counted[0][1]
    return ", ".join(f"{words} ({fmt_count(count)} {'row' if count == 1 else 'rows'})" for count, words in counted)


def _left_out(scan: Scan, measure: MeasureModel, here_row: tuple | None, left: int) -> tuple[dict, int, str]:
    """The rows on the path that the measure leaves out and why, in plain words; and, for the
    caution, how many of them cannot be judged (the measure's own condition aside) and why."""
    if not left:
        return {"rows": 0, "why": None, "text": None, "filter": None}, 0, ""
    counted = [(count, reason) for count, reason in zip(scan.reasons(here_row), measure.reasons) if count]
    why = _reasons([(count, reason.words) for count, reason in counted])
    unjudged = [(count, reason.words) for count, reason in counted if not reason.chosen]
    body = {
        "rows": left,
        "why": why,
        "text": stats.left_out_sentence(left, why),
        "filter": {"not": measure.keep} if measure.keep is not None else None,
    }
    return body, sum(count for count, _ in unjudged), _reasons(unjudged) if unjudged else ""


def _here_noise(view: View, scan: Scan) -> dict | None:
    """The path as a whole against everything else in the scope: a noise label like a segment's.
    The cut is usually picked off a card because its bar stood out, so its gap has to beat as many
    chances as there are segments on screen, like the segment it was before the click: on tables
    with nothing in them, the widest bar of a card read "Likely real" or "Solid" in 28 of 40 drills
    when it was given one chance only."""
    if view.rest is None:
        return None
    measure, trend = view.measure, view.trend
    gap = stats.segment_vs_rest(view.total, view.total + view.rest, rest=view.rest, **GAP_RULES)
    evidence: dict[str, Any] = dict(LABEL_RULES, m=view.scanned)
    if gap.lo is not None and gap.hi is not None:
        evidence.update(lo=fmt_gap(gap.lo, measure.format), hi=fmt_gap(gap.hi, measure.format))
    if trend is not None:
        whole = {
            t: scan.total(by_period[t] for by_period in scan.periods.values() if t in by_period) for t in trend.periods
        }
        unfinished = {t for t, flag in zip(trend.periods, trend.partial) if flag}
        k, periods = stats.same_side_periods(
            dict(zip(trend.periods, trend.here)), whole, gap.gap, min_rows=SIGN_MIN_ROWS, skip=unfinished
        )
        evidence.update(same_side=k, periods=periods, grain=scan.plan.time.grain)
    noise = stats.segment_noise(gap, better=measure.better, **evidence)
    if gap.gap == 0 and gap.se == 0:  # a count of rows, or a measure that is the same on every row: nothing to judge
        noise = stats.Noise(noise.label, NO_GAP, noise.evidence, (NO_GAP,))
    return noise.as_dict()


def _path(view: View, scan: Scan) -> dict | None:
    """Each step of the drill path with the share of volume and of the problem that is left after it."""
    depth = scan.plan.depth
    if not depth:
        return None
    measure = view.measure
    whole = scan.total(scan.depth.values())
    # the problem of a hit rate is its misses; what the measure counts is read off the whole scope,
    # which the shares are taken of (a handful of path rows can look like a % by accident)
    missed = whole.looks_like_percent() and measure.better == "higher"
    steps, shares = [], (None, None)
    for level, step in enumerate(view.path, 1):
        left = scan.total(row for passed, row in scan.depth.items() if passed >= level)
        problem = left.complement().top_share(whole.complement()) if missed else left.top_share(whole)
        shares = (left.share(whole), problem)
        steps.append(
            {"filter": step, "label": view.path_words[level - 1], "share_of_volume": shares[0], "share_of_problem": shares[1]}
        )
    volume, problem = shares
    if problem is None:
        sentence = f"{fmt_share(volume)} of {measure.volume_words}: {' → '.join(view.path_words)}."
    else:
        words = f"the rows {measure.name} misses" if missed else measure.top_words
        sentence = stats.path_sentence(fmt_share(problem), words, fmt_share(volume), measure.volume_words, view.path_words)
    return {"steps": steps, "sentence": sentence}


def _suggest(facts: Facts, columns: list[dict], trend: Trend | None, measure: MeasureModel) -> dict:
    """Measures and time columns worth offering, and the date to split at when the trend steps."""
    offered: list[dict] = [{"kind": "agg", "agg": "count", "name": "Rows"}]
    for column in columns:
        known = facts.columns.get(column["name"])
        if known is None:
            continue
        if known["role"] == "measure":
            offered.append({"kind": "agg", "agg": "sum", "col": column["name"]})
        elif known["family"] == "bool":
            offered.append({"kind": "share", "where": {"col": column["name"], "op": "=", "value": True}})
    split = trend.split_at if trend is not None else None
    return {
        "measures": offered[:SUGGESTED_MEASURES],
        "time_cols": time_columns(facts, measure),
        "split_at": split.isoformat() if split is not None else None,
    }


def _join_growth(case: Case, nid: str, table: str) -> list[dict]:
    """A caution when the table sits on a join that has more rows than its left input: some rows
    are repeated, so counts and totals come out too high (design 3, pitfall 1)."""
    store = case.memo.setdefault("explore_joins", {})
    if table in store:
        return store[table]
    recipe, found, seen, queue = case.recipe, [], set(), [nid]
    while queue:
        current = queue.pop()
        node = recipe["nodes"].get(current)
        if node is None or current in seen:
            continue
        seen.add(current)
        queue.extend(node.get("inputs") or [])
        if node["kind"] != "join" or node["params"].get("how") not in ("left", "inner") or len(node["inputs"]) != 2:
            continue
        left, right = (recipe["nodes"].get(source) for source in node["inputs"])
        rows = engine.node_status(case, current)["rows"]
        left_rows = engine.node_status(case, node["inputs"][0])["rows"] if left else None
        if left is None or right is None or rows is None or left_rows is None or rows <= left_rows:
            continue
        more = rows - left_rows
        found.append(standout(
            "caution",
            f'"{node["name"]}" has {fmt_count(more)} more {"row" if more == 1 else "rows"} than "{left["name"]}": the join '
            f'repeats some rows, so counts and totals come out too high. Keep one row per key in "{right["name"]}" first.',
            why=f'A join that finds two rows in "{right["name"]}" for one key writes the row of "{left["name"]}" twice.',
        ))  # fmt: skip
    if len(store) >= 16:
        store.clear()
    store[table] = found
    return found


def _run(cur: duckdb.DuckDBPyConnection, plan: ScanPlan) -> Scan:
    """Send the statements of a request, one by one on its cursor, and read them into a Scan."""
    scan = Scan(plan)
    if plan.centred:
        found = cur.execute(ref_sql(plan)).fetchone()[0]
        scan.ref = float(found) if found is not None and math.isfinite(found) else 0.0
    read_scan(scan, cur.execute(scan_sql(plan, scan.ref)).fetchall())
    read_context(scan, cur.execute(context_sql(plan, scan.ref)).fetchall())
    if plan.extras:
        read_extras(scan, cur.execute(extras_sql(plan)).fetchall())
    if plan.top_values:
        read_tops(scan, cur.execute(tops_sql(plan)).fetchall())
    return scan


def _overlaps(cur: duckdb.DuckDBPyConnection, view: View, pool: list[Seg]) -> Overlaps:
    """How the standout candidates share rows. Candidates of one column share none; for more than
    one column a follow-up statement counts every combination of them that occurs."""
    scan = view.scan
    for position, seg in enumerate(pool):
        seg.flag = position
    if len({seg.dim for seg in pool}) > 1:
        flags = [flag_sql(scan.plan, seg.dim, list(seg.keys)) for seg in pool]
        combos = read_overlap(scan, len(flags), cur.execute(overlap_sql(scan.plan, scan.ref, flags)).fetchall())
    else:  # segments of one column: each on its own rows, and the rows of none of them
        combos = [(tuple(i == seg.flag for i in range(len(pool))), seg.sums) for seg in pool]
        combos.append(((False,) * len(pool), view.total - scan.total(seg.sums for seg in pool)))
    return Overlaps(combos, scan.sums(None))


def _grouped(cur: duckdb.DuckDBPyConnection, scan: Scan, columns: list[str], sets: list[tuple[str, ...]], where: str,
             extra: tuple[str, ...] = ()) -> list[dict[tuple, stats.Sums]]:  # fmt: skip
    """One more statement on the request's cursor: the sums of every group of each of `sets`."""
    if not sets:
        return []
    return read_grouped(scan, columns, sets, cur.execute(grouped_sql(scan.plan, scan.ref, columns, sets, where, extra)).fetchall())


def _two_way(cur: duckdb.DuckDBPyConnection, view: View, picked: list[Seg]) -> tuple[list, dict[int, dict | None]]:
    """(the pair tables of the most telling dimensions, the like-for-like guard of the segments
    that may be told - by id), read with one statement over the path rows. The cells of a guard
    come out of a pair table where there is one; a segment judged with others set aside, or on a
    column outside the pairs, gets groupings of its own."""
    scan, plan = view.scan, view.scan.plan
    worse, better = split_picked(view, picked)
    told = worse[: COMPARE_RULES.guard_shown] + better[:1]
    pairs = pair_positions(view, PAIR_RULES)
    checked = [guard_positions(view, {seg.dim} | {other.dim for other in seg.aside}, COMPARE_RULES) for seg in told]
    asked = [
        (seg, [position for position in positions if seg.aside or tuple(sorted((seg.dim, position))) not in pairs])
        for seg, positions in zip(told, checked)
    ]
    extra, flags, flagged = flag_sets(plan, asked)
    pair_sets = [(plan.key(one), plan.key(other)) for one, other in pairs]
    sets = pair_sets + flagged
    named = {name for names in sets for name in names}  # a segment with nothing to be checked on has no set
    columns = [flag for flag in flags if flag in named] + sorted(named - set(flags))
    tables = _grouped(cur, scan, columns, sets, f"__p = {plan.depth} AND __a IS NOT NULL", tuple(extra))
    by_pair = dict(zip(pairs, tables))
    guards = {}
    for seg, positions, (_, wanted), (rest, mine) in zip(told, checked, asked, read_flags(asked, tables[len(pair_sets) :])):
        for position in positions:
            if position not in wanted:
                found = cells_of_pair(by_pair[tuple(sorted((seg.dim, position)))], seg.keys, seg.dim < position)
                rest[position], mine[position] = found
        guards[id(seg)] = guard_body(
            view, rest, {position: mine[position] for position in positions}, (seg.base or seg).label
        )
    return read_pairs(view, pairs, tables[: len(pair_sets)], PAIR_RULES), guards


def _rest_by_dims(cur: duckdb.DuckDBPyConnection, view: View, positions: list[int]) -> dict[int, dict[Any, stats.Sums]]:
    """Everything else in the scope (off the path) by each of some dimensions: segment -> Sums."""
    if not positions:
        return {}
    columns, sets = rest_sets(view.scan.plan, positions)
    tables = _grouped(cur, view.scan, columns, sets, f"__p < {view.scan.plan.depth} AND __a IS NOT NULL")
    return {position: {key[0]: sums for key, sums in table.items() if sums.n} for position, table in zip(positions, tables)}


def _span(scan: Scan) -> dict | None:
    """The days the numbers cover: the days of the scope that hold rows, inside the dates the
    request's own conditions pick. Size-it turns a gain into a weekly and a yearly figure with it."""
    time = scan.plan.time
    lows = [row[DAY_LO] for by_period in scan.periods.values() for row in by_period.values() if row[DAY_LO] is not None]
    highs = [row[DAY_HI] for by_period in scan.periods.values() for row in by_period.values() if row[DAY_HI] is not None]
    if time is None or not lows:
        return None
    first, last = min(lows), max(highs)
    if time.first is not None and time.last is not None:
        first, last = max(first, time.first), min(last, time.last)
    if last < first:
        return None
    return {"col": time.col, "first": first.isoformat(), "last": last.isoformat(), "days": (last - first).days + 1}


# ---------------------------------------------------------------- the answer


def explore(case: Case, body: Any, lane: str | None = None) -> dict:
    """The response of `POST C/explore` (SPEC 8).

    `lane` is the request's lane ("explore"). The whole request is one call on it: it stops the
    older request still running there before it waits for the case, and ends with
    `errors.Cancelled` itself once a newer one arrives.
    """
    started = time.perf_counter()
    request = parse_request(body)
    try:
        with case.db(lane) as cur, time_limit(cur, QUERY_LIMIT_S):
            response, cached = answer(case, cur, request, lane)
    except duckdb.Error as exc:
        raise db_error(exc) from None
    return {**response, "ms": round((time.perf_counter() - started) * 1000), "cached": cached}


def answer(case: Case, cur: duckdb.DuckDBPyConnection, request: Request, lane: str | None) -> tuple[dict, bool]:
    """(the response without its timing, whether it was remembered). Runs under the case lock, on
    the request's cursor."""
    table = engine.ensure(case, request.node)
    columns = engine.columns(case, request.node)
    name = nodes.get_node(case.recipe, request.node)["name"]
    key = request.key(name, table)
    known = _recall(case, key)
    if known is not None:
        return known, True

    measure = measure_model(request.measure, columns, name)
    scope_sql = compile_filter(request.scope, columns, name)
    path_sql = tuple(compile_filter(step, columns, name) for step in request.path)
    facts = table_facts(case, table, columns, lane)
    timeline = time_plan(request.time, columns, facts, name, [request.scope, *request.path], DIM_RULES, measure)
    skipped: list[dict] = []
    if request.dims is None:
        plans, skipped = automatic_dims(case, table, name, columns, facts, measure, timeline, DIM_RULES, lane)
    else:
        plans = explicit_dims(case, table, name, columns, facts, request.dims, timeline, DIM_RULES, lane)
    extras = [measures.measure_sql(extra, columns, name) for extra in request.extras] if timeline else []
    window = [compile_filter(part, columns, name) for part in date_window(request.path, timeline.col)] if timeline else []
    path_words = [condition_label(step) for step in request.path]
    sides = plan_sides(request.compare, (request.scope, list(request.path), measure.keep), columns, name, path_words, timeline)
    plan = ScanPlan(
        table=table,
        scope_sql=scope_sql,
        path_sql=path_sql,
        measure=measure,
        dims=tuple(plans),
        time=timeline,
        extras=tuple(extra.value for extra in extras),
        top_values=GIANT_ROWS if measure.amount else 0,
        window_sql=" AND ".join(window) or None,
        more=sides.more if sides is not None else (),
    )
    scan = _run(cur, plan)
    depth = plan.depth
    view = View(
        nid=request.node,
        table_name=name,
        measure=measure,
        scan=scan,
        scope_filter=request.scope,
        path=list(request.path),
        scope_words=describe_filter(request.scope) if request.scope is not None else None,
        path_words=path_words,
        total=scan.sums(scan.here),
        rest=scan.total(row for passed, row in scan.depth.items() if passed < depth) if depth else None,
        rules=CARD_RULES,
    )
    view.trend = build_trend(scan, measure, [extra.name for extra in extras], TREND_RULES)
    view.cards = build_cards(scan, view.total, CARD_RULES)
    view.history_totals, view.history_skip = history_totals(scan, view.trend)
    view.scanned = max(1, sum(len(card.segs) for card in view.cards if card.standouts))

    here_row = scan.depth.get(depth)
    here_rows = int(here_row[ROWS]) if here_row is not None else 0
    left = here_rows - int(view.total.n)
    left_out, unjudged, unjudged_why = _left_out(scan, measure, here_row, left)
    warned = (_join_growth(case, request.node, table) + cautions(view, here_rows, unjudged, unjudged_why, STANDOUT_RULES))
    warned = warned[:MAX_CAUTIONS]

    # the path against everything else, like for like
    here_noise = _here_noise(view, scan)
    everything = sides is not None and sides.kind == "rest"
    checked = guard_positions(view, set(), COMPARE_RULES, path_columns(view.path)) if depth else []
    elsewhere = _rest_by_dims(cur, view, list(range(len(plans))) if everything else checked) if depth else {}
    mine = {position: {key: scan.sums(row) for key, row in scan.segments[position].items()} for position in checked}
    here_guard = guard_body(view, {position: elsewhere[position] for position in checked}, mine, " → ".join(path_words))

    compared = None
    if sides is None:
        bands = bands_standouts(view, STANDOUT_RULES)
        pool = candidates(view, STANDOUT_RULES, {card.position for card, _, _ in bands})
        picked = pick(view, pool, _overlaps(cur, view, pool), STANDOUT_RULES)
        tables, guards = _two_way(cur, view, picked)
        standouts, named = build_standouts(
            view, picked, bands, warned, STANDOUT_RULES, guards, lambda seg: combination_standout(view, tables, seg, PAIR_RULES)
        )
    else:  # the pairs do not depend on the comparison: they are told without it, and not read again here
        tables = []
        if everything:
            view.compare = from_rest(view, sides, elsewhere, COMPARE_RULES)
            guard = here_guard
        else:
            side_columns, side_sets = sides_sets(plan, sides)
            where = f"__p = {depth} AND __a IS NOT NULL AND __s IS NOT NULL"
            view.compare = from_tables(view, sides, _grouped(cur, scan, side_columns, side_sets, where), COMPARE_RULES)
            # a total's difference is told by its bridge (volume, mix, like-for-like), not by a guard
            over = guard_positions(view, set(), COMPARE_RULES, path_columns(view.path) | sides.columns)
            guard = None if measure.family == "sum" else guard_body(
                view,
                {position: view.compare.a_by[position] for position in over},
                {position: view.compare.b_by[position] for position in over},
                sides.b_label,
                sides.a_label,
            )
        drivers, offsets = find_drivers(view, view.compare, COMPARE_RULES)
        compared = compare_body(view, view.compare, here_noise, guard, drivers, offsets, COMPARE_RULES)
        standouts = compare_standouts(view, view.compare, guard, drivers, offsets, warned, compared, MAX_STANDOUTS)
        named = {(driver.position, (driver.part.key,)) for driver in drivers + offsets}

    cards = sorted((card for card in view.cards if not card.restates), key=lambda card: (card.plan.kind == "period", -card.spread))
    shown = [card_body(view, card, {keys for position, keys in named if position == card.position}) for card in cards]
    if shown and cards[0].plan.kind != "period" and cards[0].spread > 0:
        shown[0]["star"] = True
    for card in view.cards:
        if card.restates:
            text = f"{card.plan.label} is left out: it already says which rows count toward {measure.name}."
            skipped.append({"col": card.plan.dim["col"], "why": "restates", "text": text})
    response = {
        "measure": measure.as_dict(),
        "here": {
            **scan.body(view.total),
            "left_out": left_out,
            "rest": scan.body(view.rest) if view.rest is not None else None,
            "noise": here_noise,
            "guard": here_guard,
        },
        "trend": view.trend.body if view.trend is not None else None,
        "dims": shown,
        "standouts": standouts,
        "path": _path(view, scan),
        "compare": compared,
        "pairs": pairs_body(view, tables, PAIR_RULES),
        "suggest": _suggest(facts, columns, view.trend, measure),
        "rows": {"scope": sum(int(row[ROWS]) for row in scan.depth.values()), "here": here_rows},
        "span": _span(scan),
        "skipped": skipped,
    }
    _remember(case, key, response)
    return response, False
