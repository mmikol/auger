"""Size it (design 2.9, SPEC 8): what closing a gap would be worth.

`size(case, body, lane)` answers `POST C/explore/size`. The rows on the path are sized against a
benchmark: everything else in the scope ("rest"), the level the best quarter of peer volume already
reaches ("best_quarter"), or a typed target. The gain is (level - benchmark) x volume, in units of
the measure's top part; the range runs from half-way to all the way; with the days the rows cover
it becomes a weekly and a yearly figure, and with the cost of one unit it becomes money. The
arithmetic is ``stats.size_it``; this module finds the numbers that go into it and words the result.

It is built on the same answers as the Explore view (``explore.answer``), so every number in the
"math" line is one the view shows:

* Date conditions of the path are applied to the benchmark too: a segment "since Mar 9" is sized
  against everything else since Mar 9, not against the months before.
* After a step in the trend of the path rows, the sizing runs on the rows since the step (the
  run-rate), and says so. Pass `"since_jump": false` to size the whole period.
* When the like-for-like guard of the path does not hold, the gain is sized on the like-for-like
  gap and the raw figure is reported as overstated; the sentence then quotes the like-for-like
  level, the one the gain is worked out from.
* Sized against everything else, the gap carries the noise label of the path: a gain sized on a
  gap that could be noise, or on too few rows to say, says so in the sentence and in a caveat.
* The sentence and the "math" line name what the level is measured against together with its
  dates ("everything else since Mar 9, 2026"), so two sizings of one segment cannot be mistaken
  for each other.
* A problem the Data view has found on the table and that changes the figure (copies of rows, a
  repeated key, several spellings of a value the path or the measure reads) is told in the
  sentence and in a caveat until it is fixed or dismissed: the same sizing on the practice case
  is 504 late shipments on the table as it arrives and 548 once the offered fixes are taken.
* Money is put into words in one place, `"worth"`: the range from half-way to all the way, each
  end to the dollar from $1,000 up, for the period the sentence tells (a year, a week, or the
  rows counted). The sentence, the last step of the "math" line and the number on the Size slide
  all quote it. `"math_short"` is the same sum without its labels, short enough for the one line
  under the numbers of a slide.
* A measure that came without `"better"` has its direction guessed from its name. When that guess
  finds nothing to gain, the sentence says which way it took as better and how to turn it round.
"""

from __future__ import annotations

import math
from typing import Any

import duckdb

from app import engine, nodes, rows, stats
from app.case import Case
from app.errors import UserError
from app.explore import DIM_RULES, QUERY_LIMIT_S, Request, answer, parse_request
from app.explore_dims import date_window, explicit_dims, on_timeline, table_facts
from app.explore_measure import measure_model
from app.explore_scan import Scan, ScanPlan, read_scan, scan_sql
from app.explore_words import all_of, condition_label, fmt_count, fmt_gap, fmt_number, fmt_value, period_label, plural
from app.filters import compile_filter
from app.sqlutil import cell, db_error, norm, time_limit

BENCHMARKS = ("rest", "best_quarter")
_SEGMENT_OPS = ("=", "in", "is_blank")


def _number(value: Any, what: str, least: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise UserError(f"{what} must be a number.")
    if least is not None and value < least:
        raise UserError(f"{what} cannot be below {fmt_number(least)}.")
    return float(value)


def _peer_step(path: list) -> int | None:
    """The last step of a path that names one or more values of a column: its other values are the peers."""
    for position in range(len(path) - 1, -1, -1):
        step = path[position]
        if isinstance(step, dict) and isinstance(step.get("col"), str) and step.get("op") in _SEGMENT_OPS:
            return position
    return None


def _peers(case: Case, cur: duckdb.DuckDBPyConnection, request: Request, scope: Any, path: list, lane: str | None) -> tuple[float | None, str]:
    """(the level the best quarter of peer volume reaches, the peers in words). The peers are the
    other values of the column the last segment step of the path names, with the rest of the path
    kept: for Kestrel out of Reno, Kestrel out of the other origins."""
    at = _peer_step(path)
    if at is None:
        raise UserError(
            "The best quarter needs peers: a drill-down that ends on a value of a column, like one carrier or one lane.",
            "Drill into a segment first, or size against everything else or a target.",
        )
    step = path[at]
    table = engine.ensure(case, request.node)
    columns = engine.columns(case, request.node)
    name = nodes.get_node(case.recipe, request.node)["name"]
    measure = measure_model(request.measure, columns, name)
    facts = table_facts(case, table, columns, lane)
    dim = {key: step[key] for key in ("col", "grain", "bins") if step.get(key) is not None}
    plan = explicit_dims(case, table, name, columns, facts, [dim], None, DIM_RULES, lane)[0]
    others = [part for position, part in enumerate(path) if position != at]
    scan = Scan(ScanPlan(
        table=table,
        scope_sql=compile_filter(scope, columns, name),
        path_sql=tuple(compile_filter(part, columns, name) for part in others),
        measure=measure,
        dims=(plan,),
        time=None,
    ))  # fmt: skip
    read_scan(scan, cur.execute(scan_sql(scan.plan)).fetchall())
    value = step.get("value")
    sized = [None] if step["op"] == "is_blank" else value if isinstance(value, list) else [value]
    peers = [scan.sums(row) for key, row in scan.segments[0].items() if cell(key) not in sized]
    return stats.best_quarter_level(peers, better=measure.better), f"the best quarter of the other {plan.label} values"


def _open_problems(case: Case, nid: str, read: set[str], amounts: set[str]) -> list[str]:
    """What the Data view has found on the table, not fixed and not dismissed, that changes a sizing:
    copies of rows and repeated keys (rows counted twice), several spellings of a value in a column
    the path or the measure reads (rows under another spelling are missing here and sit in the
    benchmark), two units in the amount that is added up. One sentence each."""
    found = []
    for check in rows.known_checks(case, nid):
        named = {norm(name) for name in check.get("columns") or []}
        if check["kind"] in ("exact_copies", "repeated_key"):
            found.append(f"{check['title']}: counted more than once.")
        elif check["kind"] == "spellings" and named & read:
            found.append(f"{check['title']}: rows under other spellings are missing here.")
        elif check["kind"] == "mixed_units" and named & amounts:
            found.append(f"{check['title']}: amounts do not add up.")
    return found


def size(case: Case, body: Any, lane: str | None = None) -> dict:
    """The response of `POST C/explore/size` (SPEC 8)."""
    if not isinstance(body, dict):
        raise UserError("That request cannot be read.")
    benchmark = body.get("benchmark", "rest")
    typed = isinstance(benchmark, dict) and "target" in benchmark
    if not typed and benchmark not in BENCHMARKS:
        raise UserError("Size it against everything else, the best quarter of peers, or a target you type.")
    target = _number(benchmark["target"], "The target") if typed else None
    unit_cost = _number(body["unit_cost"], "The cost of one unit", 0.0) if body.get("unit_cost") is not None else None
    asked = parse_request({**body, "compare": None, "extra_measures": []})
    try:
        with case.db(lane) as cur, time_limit(cur, QUERY_LIMIT_S):
            return _size(case, cur, asked, benchmark, target, unit_cost, body, lane)
    except duckdb.Error as exc:
        raise db_error(exc) from None


def _size(case: Case, cur: duckdb.DuckDBPyConnection, asked: Request, benchmark: Any, target: float | None,
          unit_cost: float | None, body: dict, lane: str | None) -> dict:  # fmt: skip
    typed = target is not None
    first, _ = answer(case, cur, asked, lane)
    measure, trend = first["measure"], first["trend"]
    fmt, family, better = measure["format"], measure["family"], measure["better"]
    scope, path = asked.scope, list(asked.path)

    # the dates the path picks apply to the benchmark too; after a step, the rows since the step are sized
    col = trend["col"] if trend is not None else None
    dated = [step for step in path if col is not None and on_timeline(step, col)]
    since = None
    if dated and len(dated) < len(path):
        scope, path = all_of(scope, *dated), [step for step in path if step not in dated]
    elif not dated and trend is not None and body.get("since_jump", True) is not False:
        verdict = trend["verdict"]
        if verdict["kind"] == "jump" and verdict["label"] in (stats.SOLID, stats.LIKELY) and verdict["at"]:
            since = verdict["at"]
            scope = all_of(scope, {"col": col, "op": ">=", "value": since})
    moved = scope is not asked.scope
    # the dates the level and its benchmark are both taken over, as the sentence tells them
    window = [] if col is None else [*date_window([asked.scope], col), *dated, *([{"col": col, "op": ">=", "value": since}] if since else [])]
    labels = [condition_label(part) for part in window]
    plain = all(text.split(" ", 1)[0] in ("since", "after", "before", "up") for text in labels)
    when = "" if not labels else f" {' and '.join(labels)}" if plain else f" over the same dates ({', '.join(labels)})"
    sized = answer(case, cur, Request(asked.node, asked.measure, scope, tuple(path), asked.time, asked.dims, None, ()), lane)[0] if moved else first

    here = sized["here"]
    seg = stats.Sums.of(here["n"], here["a"], here["b"], family=family)
    if not seg.n:
        raise UserError("There are no rows here to size.", "Widen the filters or go up a step.")
    guard = None
    if typed:
        source, words = "typed in Size it", f"a target of {fmt_value(target, fmt)}"
    elif benchmark == "rest":
        if here["rest"] is None or not here["rest"]["n"]:
            raise UserError(
                "There is nothing else to size against yet.", "Drill into a segment first, or type a target."
            )
        rest = stats.Sums.of(here["rest"]["n"], here["rest"]["a"], here["rest"]["b"], family=family)
        target, source, words, guard = rest.per_row().value(), "worked out from the data", f"everything else{when}", here["guard"]
    else:
        target, words = _peers(case, cur, asked, scope, path, lane)
        words += when
        source = "worked out from the data"
        if target is None:
            raise UserError(
                "There are no peers with enough rows to set a benchmark.", "Size against everything else, or type a target."
            )
    if unit_cost is None and fmt == "currency":
        unit_cost = 1.0  # the gain is money already: a total of money, or money per unit times the units

    span = sized["span"]
    days = span["days"] if span is not None else None
    sizing = stats.size_it(
        seg,
        target,
        days=days,
        better=better,
        guard=guard["label"] if guard else None,
        like_for_like=guard["like_for_like"] if guard else None,
        rest_value=target if guard else None,
        unit_cost=unit_cost,
        since_jump=since is not None,
    )

    if not sizing.ok:
        raise UserError(
            f"{measure['name']} has no value on these rows (there is nothing to divide by), so there is nothing to size.",
            "Widen the filters, go up a step or pick another measure.",
        )
    # a gap to everything else that could be luck is sized all the same, and says so
    noise = here["noise"] if benchmark == "rest" and not typed else None
    doubt = None
    if noise is not None and sizing.gain > 0 and noise["label"] in (stats.NOISE, stats.FEW):
        doubt = "The gap could be noise." if noise["label"] == stats.NOISE else "Too few rows to call the gap real."

    # ---- words
    top = measure_model(asked.measure, engine.columns(case, asked.node), nodes.get_node(case.recipe, asked.node)["name"])
    per_row = " per row" if family == "sum" else ""
    count_fmt = fmt if family == "sum" or fmt == "currency" else "number"  # the top part of a rate is a count, or money
    direction = sizing.direction if top.counted or sizing.direction != "fewer" else "less"  # fewer late shipments, less cost

    def level(value: float | None) -> str:
        return fmt_value(value, fmt) + per_row

    def worked(value: float | None) -> str:
        return fmt_value(value, count_fmt)

    def amount(value: float | None) -> str:
        """An amount as the sentence tells it: rows are counted, so "548 fewer late shipments", never
        "547.9" (the working keeps the decimals, so that it multiplies out)."""
        return fmt_count(value) if top.counted and value is not None and abs(value) >= 0.5 else worked(value)

    def money(value: float | None) -> str:
        return fmt_value(value, "currency")

    named = str(body.get("unit_name") or "").strip()  # one unit, as typed: "late shipment"
    unit = (named if named.endswith("s") else f"{named}s") if named else top.top_words
    adjusted = "like_for_like" in sizing.codes  # sized on the like-for-like gap; the first caveat says so
    label = " → ".join(condition_label(step) for step in path) or "all rows"
    paid = sizing.money
    worth = None
    if paid is not None:
        told = [("a year", paid["per_year_low"], paid["per_year"]), ("a week", paid["per_week_low"], paid["per_week"]), ("in all", paid["low"], paid["high"])]
        per, low, high = next(found for found in told if found[2] is not None)
        ends = money(round(low) if abs(high) >= 1000 else low), money(high)  # both ends to the dollar
        worth = {"per": per, "low": ends[0], "high": ends[1], "range": "–".join(ends)}
    caveats = list(sizing.caveats)
    # the level the gain is worked out from: like-for-like when the raw gap is partly mix
    sized_level = f"{level(sizing.level_used)} like-for-like" if adjusted else level(sizing.level)
    if sizing.gain <= 0:
        sentence = f"{label} is already at or better than {words} ({sized_level} vs {level(sizing.target)}): nothing to gain."
        if (asked.measure or {}).get("better") not in ("lower", "higher"):  # the direction was guessed from the name: say so
            sentence += f" Takes {better} as better, from the measure's name."
    elif days is None:
        sentence = (f"If {label} matched {words} ({sized_level} → {level(sizing.target)}): about {amount(sizing.gain)} "
                    f"{direction} {unit}.{f' {caveats[0]}' if adjusted else ''}")  # fmt: skip
    else:
        yearly = sizing.per_year is not None
        sentence = stats.size_sentence(
            label, words, sized_level, level(sizing.target), amount(sizing.gain), unit, days,
            annual=amount(sizing.per_year) if yearly else None,
            per_week=None if yearly else amount(sizing.per_week),
            money_lo=worth["low"] if worth else None,
            money_hi=worth["high"] if worth else None,
            direction=direction,
            caveat=caveats[0] if adjusted else None,
        )  # fmt: skip

    if doubt is not None:
        sentence = f"{sentence} {doubt}"
        caveats.append(noise["text"])
    read = {norm(step["col"]) for step in asked.path if isinstance(step, dict) and isinstance(step.get("col"), str)} | set(top.columns)
    problems = _open_problems(case, asked.node, read, {norm(top.amount)} if top.amount else set())
    if problems:
        sentence = f"{sentence} Not final: {fmt_count(len(problems))} open data {plural('problem', len(problems))}."
        caveats += [f"Open in Data - {problem}" for problem in problems]

    volume = "rows" if family == "sum" else "of volume"
    gap = f"({level(sizing.level)} here − {level(sizing.target)} {'target' if typed else words})"
    if adjusted:
        gap = f"{fmt_gap(sizing.level_used - sizing.target, fmt)[1:]}{per_row} like-for-like (raw: {gap})"
    steps = [f"{gap} × {fmt_number(sizing.base)} {volume} = {worked(sizing.gain)} {unit}"
             + (f" in {fmt_count(days)} {plural('day', days)}" if days else "")]  # fmt: skip
    if sizing.per_week is not None:
        steps.append(f"× 7 ÷ {fmt_count(days)} = {worked(sizing.per_week)} a week")
    if sizing.per_year is not None:
        steps.append(f"× 365 ÷ {fmt_count(days)} = {worked(sizing.per_year)} a year")
    priced = worth is not None and body.get("unit_cost") is not None
    if priced:
        steps.append(f"× {money(unit_cost)} each = {worth['high']} {worth['per']}")
    steps.append(f"half-way: {worked(sizing.gain_half)}")
    # the same sum for the one line under the numbers of a slide: no labels, one run to the last figure
    spread = [(sizing.per_year, "a year"), (sizing.per_week, "a week")]
    short = (f"{fmt_gap(sizing.level_used - sizing.target, fmt)[1:]}{per_row} like-for-like" if adjusted else f"({level(sizing.level)} − {level(sizing.target)})")
    short += f" × {fmt_number(sizing.base)} = {worked(sizing.gain)} {unit}" + (f" in {fmt_count(days)} {plural('day', days)}" if days else "")
    short += next((f" = {worked(value)} {per}" for value, per in spread if value is not None), "")
    if priced:
        short += f" × {money(unit_cost)} = {worth['high']} {worth['per']}"

    assumptions = [
        {"text": f"Benchmark: {words}", "value": sizing.target, "unit": measure["name"], "source": source},
        {"text": "Volume stays the same", "value": sizing.base, "unit": volume if family == "sum" else "volume", "source": "worked out from the data"},
    ]
    if body.get("unit_cost") is not None:
        assumptions.append({"text": f"Cost of one {named or 'unit'}", "value": unit_cost, "unit": "money", "source": "typed in Size it"})
    if sizing.per_year is not None:
        assumptions.append({"text": f"The rest of the year looks like these {fmt_count(days)} days", "value": days, "unit": "days",
                            "source": f"{span['col']}, {span['first']} to {span['last']}"})  # fmt: skip
    if since is not None:
        assumptions.append({"text": f"Sized on the rows since the step around {period_label('day', since)}", "value": since,
                            "unit": "date", "source": "the trend of these rows"})  # fmt: skip
    if dated and moved:
        assumptions.append({"text": f"Compared with everything else over the same dates ({', '.join(condition_label(step) for step in dated)})",
                            "value": None, "unit": None, "source": "the drill-down"})  # fmt: skip
    return {
        **sizing.as_dict(),
        "caveats": caveats,
        "raw_gain": sizing.raw_gain,
        "overstated": sizing.overstated,
        "level": sizing.level,
        "level_used": sizing.level_used,
        "target": sizing.target,
        "base": sizing.base,
        "direction": direction,
        "benchmark": {"kind": "target" if typed else benchmark, "label": words, "value": sizing.target},
        "unit": unit,
        "guard": guard,
        "noise": noise,
        "since": since,
        "scope": scope,
        "path": path,
        "rows": int(seg.n),
        "sentence": sentence,
        "worth": worth,
        "math": "; ".join(steps) + ".",
        "math_short": short,
        "assumptions": assumptions,
    }

