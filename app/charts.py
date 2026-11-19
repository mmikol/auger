"""Charts and pins (SPEC 9, 10 and 14): a chart spec in, the data the browser draws out; a pin
keeps a chart with the headline and the facts it was written from, and puts it on the deck.

    histogram(case, nid, col, at=None, bins=None, top=None, grain=None, how=None, lane=None) -> dict
        How one column is spread at a step: bands for numbers, bars by date, the most common values of text.
    chart_data(case, spec, lane=None, at=None) -> dict
        The data of `POST C/charts/data`, in the exact shape `static/js/charts/render.js` draws
        for the spec's type, plus "format" ("number" | "percent" | "currency"), "source"
        ("orders, 22,600 rows, Feb 2 - Mar 29 2026"), "measure" (its name) and "fingerprint"
        (a hash of the keys and numbers, the same for numbers that differ only by float noise).
    pin(case, body) -> {"chart", "deck", "slide", "tiles"}    POST C/pin ("replace": id changes a pin where it is)
    status(case, lane=None) -> {"charts": {id: {...}}}        GET C/charts/status
    refresh(case, chart_id) -> {"chart", "deck"}              POST C/charts/{id}/refresh
    delete(case, chart_id) -> {"charts", "deck"}              DELETE C/charts/{id}
    chart_story(spec, data) -> (facts, headline)
        What a headline is written from, [{"key", "text", "value"}], and the headline itself.
        Numbers are worded by `say` / `say_change`, which follow the renderer's formatters digit
        for digit, so a headline never disagrees with the label on the bar it describes.

A spec with "plain": true is a chart built by hand in the chart panel (see "plain charts" below):
its data is a plain group-by in one shape, nothing is written about it (`chart_story` gives no
facts and the title that was typed), and its source line is the table's name.

Where the numbers come from. Segments, lines, cells, tiles and tables are plain group-bys of
`measures.measure_sql` over `dims.dim_sql`, so every Measure of SPEC 2.3 can be drawn. What does
not fit is never dropped from a total: "Other" is the measure worked out again on exactly the rows
outside the shown segments (right for medians and rates too), and its `filter` selects those rows.
Waterfall, bridge and dumbbell ask Explore (`explore.answer` with the chart's column as its only
dimension), so a pinned comparison shows the numbers Explore told. A histogram is the column's
profile (`profile.profile_table`). A scatter of rows keeps the 2,000 rows with the lowest hash of
their row identity: the same rows on every call, whatever else changes in the table.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

import duckdb
import orjson

from app import dims, engine, explore, measures, nodes, profile, stats
from app.case import Case, now
from app.config import limit_said, limits
from app.errors import NotFound, UserError
from app.explore_compare import plan_sides
from app.explore_measure import guess_better
from app.explore_words import all_of, period_label
from app.filters import compile_filter
from app.sqlutil import ORD, RID, cell, db_error, find_column, lit, missing_column, qi, time_limit

TYPES = ("bar", "column", "line", "stacked", "heatmap", "waterfall", "bridge", "dumbbell", "hist", "scatter", "table", "number")
SORTS = ("value_desc", "value_asc", "label", "none")
QUERY_LIMIT_S = limits.READ_SECONDS  # AUGER_READ_SECONDS
TOP = {"bar": 10, "column": 12, "line": 12, "stacked": 12, "heatmap": 8, "waterfall": 5, "bridge": 5, "dumbbell": 8}
TOP_MAX = 50  # segments a chart shows at most, whatever the spec asks for
MAX_BUCKETS = limits.CHART_BUCKETS  # time buckets or ranges along an axis; more is a request for a coarser grain (AUGER_CHART_BUCKETS)
MAX_LINES = 6  # lines of a line chart, "Other" included
MAX_STACK = 8  # colours of a stacked chart, "Other" included
MAX_POINTS = limits.CHART_POINTS  # dots of a scatter (AUGER_CHART_POINTS)
TABLE_ROWS = 12
TABLE_COLUMNS = 6
TILES = 4
SLIDE_TILES = 3  # number tiles of a slide with the "numbers" layout
THIN = 30  # fewer rows than this is too few to name in a headline (render.js draws it hollow)
DIGITS = 9  # significant digits of a number that count toward a fingerprint
OTHER = "Other"
OTHERS = "All others"
BRIDGE_VOLUME = "How much volume, and where it goes"  # the two bars of a total's bridge
BRIDGE_SAME = "The same segments performing differently"
ROLES = ("answer", "driver", "size", "plan", "risks", "custom")
SLOTS = {"chart": 1, "two_charts": 2}  # chart slots of a slide layout
STORY_KEYS = ("segment", "top")  # facts that name a segment: a different one is a different story
SIGNED_KEYS = ("gap", "change", "step", "mix", "rate")  # facts whose sign is the direction of the story
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_UNITS = ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "k"))
_DATES = ("date", "datetime")
_TIMELINE = ("day", "week", "month", "quarter", "year")  # grains a trend runs along
_NUMBERS = ("int", "decimal")


# ---------------------------------------------------------------- numbers in words (render.js `formatters`)


def _usable(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _fixed(value: float, places: int) -> str:
    """The number to at most `places` decimals with thousands commas, rounded the way the browser's
    number format does it: from the digits the number is written with, halves away from zero
    (0.575 is "57.5%" before it is "58%", although the double sits a hair under)."""
    rounded = Decimal(repr(float(value))).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    text = f"{rounded:,f}"
    text = text.rstrip("0").rstrip(".") if "." in text else text
    return "0" if text in ("-0", "") else text


def _plain(value: float) -> str:
    """A number in full under 10,000 and compact from there on ("24.1k", "1.2M")."""
    size = abs(value)
    if size < 10000:
        return _fixed(value, 0 if size >= 100 or value == int(value) else 1 if size >= 1 else 2)
    unit, letter = next((unit, letter) for unit, letter in _UNITS if size >= unit)
    return f"{_fixed(value / unit, 1 if size / unit < 100 else 0)}{letter}"


def say(value: Any, fmt: str) -> str:
    """A value as the chart labels it: "47%", "7.1%", "1.2M", "24.1k", "756"; "" for no value. "currency" writes no
    sign: the page's charts (render.js `formatters`) add one only from the column's own currency (SPEC 28), never a "$"
    nobody wrote."""
    number = _usable(value)
    if number is None:
        return ""
    if fmt == "percent":
        return f"{_fixed(float(Decimal(repr(number)) * 100), 1 if abs(number) < 0.0995 else 0)}%"
    if fmt == "currency":
        size = _plain(abs(number))
        return f"{'-' if number < 0 and size != '0' else ''}{size}"
    return _plain(number)


def say_change(value: Any, fmt: str, signed: bool = True) -> str:
    """A difference: "+41 points", "-$1.2k", "+756"; a difference of percentages is in points.
    One that rounds to nothing carries no sign: "0 points"."""
    number = _usable(value)
    if number is None:
        return ""
    if fmt == "percent":
        points = _fixed(float(Decimal(repr(abs(number))) * 100), 1)
        size = f"{points} {'point' if points == '1' else 'points'}"
    else:
        size = say(abs(number), fmt)
    nothing = not any(digit in size for digit in "123456789")
    return size if nothing or not signed or not number else f"{'+' if number > 0 else '-'}{size}"


def _day(value: date) -> str:
    return f"{_MONTHS[value.month - 1]} {value.day}"


def date_range(first: date, last: date) -> str:
    """ "Feb 2 - Mar 29 2026", "Dec 28 2025 - Mar 29 2026", or one day as "Mar 9 2026"."""
    if first == last:
        return f"{_day(last)} {last.year}"
    return f"{_day(first)}{'' if first.year == last.year else f' {first.year}'} - {_day(last)} {last.year}"


# ---------------------------------------------------------------- the spec against the table


@dataclass(frozen=True)
class _Ctx:
    """The table a chart reads and the rows of it that count."""

    case: Case
    cur: duckdb.DuckDBPyConnection
    lane: str | None
    spec: dict
    table: str  # the materialized table, as it goes into SQL
    name: str  # the table's name, as the user knows it
    columns: list[dict]
    where: str | None  # the chart's filter, compiled

    def rows(self, more: str | None = None) -> str:
        """FROM clause of the rows that count, narrowed by one more condition."""
        conditions = [f"({condition})" for condition in (self.where, more) if condition]
        return f"FROM {self.table} WHERE {' AND '.join(conditions)}" if conditions else f"FROM {self.table}"

    def narrowed(self, more: str | None) -> "_Ctx":
        """The same chart on fewer rows."""
        if not more:
            return self
        where = f"({self.where}) AND ({more})" if self.where else more
        return _Ctx(self.case, self.cur, self.lane, self.spec, self.table, self.name, self.columns, where)

    def column(self, name: Any, what: str) -> dict:
        found = find_column(self.columns, name)
        if found is None:
            raise UserError(f"Pick {what}.") if not isinstance(name, str) or not name else missing_column(name, self.name)
        return found

    def number(self, name: Any, what: str) -> dict:
        found = self.column(name, what)
        if found["family"] not in _NUMBERS:
            raise UserError(f'"{found["name"]}" is not a number.', "Cast it to a number first.")
        return found

    def condition(self, model: Any) -> str | None:
        return compile_filter(model, self.columns, self.name)

    def measure(self, model: Any) -> measures.MeasureSql:
        """The measure compiled. What a chart draws is a number: the lowest or highest value of a
        date or a text column is refused here (a sum or an average of one already is)."""
        compiled = measures.measure_sql(model, self.columns, self.name)
        parts = [model.get("num"), model.get("den")] if model.get("kind") == "ratio" else [model]
        for part in parts:
            found = find_column(self.columns, part.get("col")) if part.get("agg") in ("min", "max") else None
            if found is not None and found["family"] not in _NUMBERS:
                word = "lowest" if part["agg"] == "min" else "highest"
                raise UserError(f'"{found["name"]}" is not a number, so its {word} value cannot be drawn.', "Count its rows or its different values instead.")
        return compiled


def _check_spec(spec: Any) -> dict:
    if not isinstance(spec, dict):
        raise UserError("That chart cannot be read.")
    if spec.get("plain") is True:
        return _check_plain(spec)
    if spec.get("type") not in TYPES:
        raise UserError(f'"{spec.get("type")}" is not a kind of chart. Use one of: {", ".join(TYPES)}.')
    if spec.get("sort") not in (None, *SORTS):
        raise UserError(f'"{spec["sort"]}" is not a way to sort a chart. Use one of: {", ".join(SORTS)}.')
    if spec.get("filter") is not None and not isinstance(spec["filter"], dict):
        raise UserError("The filter of that chart cannot be read.")
    if spec.get("compare") is not None and not isinstance(spec["compare"], dict):
        raise UserError("The comparison of that chart cannot be read.")
    return spec


def _dim(spec: dict, field: str, what: str) -> dict:
    found = spec.get(field)
    found = {"col": found} if isinstance(found, str) else found
    if not isinstance(found, dict) or not isinstance(found.get("col"), str) or not found["col"]:
        raise UserError(f"Pick {what}.")
    return {key: found[key] for key in ("col", "grain", "bins") if found.get(key) is not None}


def _ordered(dim: dict) -> bool:
    """True when the segments have an order of their own (time buckets, ranges) that is kept."""
    return bool(dim.get("grain") or dim.get("bins"))


def _measure_spec(spec: dict) -> dict:
    return spec["measure"] if spec.get("measure") is not None else {"kind": "agg", "agg": "count"}


def _format(model: Any, compiled: measures.MeasureSql) -> str:
    """The number format: "auto" is a percentage for a ratio of two counts, a plain number otherwise."""
    if compiled.format != "auto":
        return compiled.format
    parts = [model.get("num"), model.get("den")] if model.get("kind") == "ratio" else []
    return "percent" if parts and all(isinstance(part, dict) and part.get("agg") == "count" for part in parts) else "number"


def _top(spec: dict, default: int | None = None) -> int:
    asked = spec.get("top")
    if asked is None:
        return default or TOP[spec["type"]]
    if isinstance(asked, bool) or not isinstance(asked, int) or asked < 1:
        raise UserError("The number of segments to show must be a whole number from 1.")
    return min(asked, TOP_MAX)


def _highlight(spec: dict) -> list[str]:
    marked = spec.get("highlight") or []
    return [str(item) for item in marked if item is not None] if isinstance(marked, list) else []


def _number(value: Any) -> float | int | None:
    """A measure's value for JSON: a finite number or blank."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if abs(value) < 2**53 else float(value)
    number = float(value)
    return number if math.isfinite(number) else None


def _figures(compiled: measures.MeasureSql, row: tuple | list | None) -> dict | None:
    """{"value", "n", "num", "den"} from a (value, n, num, den) result row; None when no row counts."""
    if row is None or not row[1]:
        return None
    rate = compiled.kind == "rate"
    return {"value": _number(row[0]), "n": int(row[1]), "num": _number(row[2]) if rate else None, "den": _number(row[3]) if rate else None}


def _select(compiled: measures.MeasureSql) -> str:
    return f"{compiled.value}, count(*), {compiled.num}, {compiled.den}"


def _one(cur: duckdb.DuckDBPyConnection, sql: str) -> tuple | None:
    return cur.execute(sql).fetchone()


# ---------------------------------------------------------------- one axis: which segments are shown


@dataclass(frozen=True)
class _Axis:
    dim: dict
    expr: str  # SQL of the segment value
    keys: list  # keys of the shown segments as JSON has them (`sqlutil.cell`), in the order they are drawn
    total: int  # segments there are
    kept: dict | None  # Filter selecting the rows of the shown segments; None when every segment is shown
    rest: dict | None  # Filter selecting every other row

    @property
    def cut(self) -> int:
        return self.total - len(self.keys)

    def labels(self) -> list[str]:
        return [dims.dim_label(self.dim, key) for key in self.keys]


def _is_marked(marked: list[str], fam: str) -> str:
    """SQL that is true for a segment value k the spec highlights, by its key or by its label."""
    texts = set(marked)
    if fam == "bool":
        texts |= {word for label, word in (("Yes", "true"), ("No", "false")) if label in texts}
    if fam == "decimal":  # 5 is written 5.0 as a decimal
        texts |= {f"{text}.0" for text in marked if text.lstrip("-").isdigit()}
    found = f"CAST(k AS VARCHAR) IN ({', '.join(lit(text) for text in sorted(texts))})"
    return f"({found} OR k IS NULL)" if dims.BLANK_LABEL in texts else found


def _axis(ctx: _Ctx, dim: dict, top: int, natural: bool = False, compiled: measures.MeasureSql | None = None,
          order: str | None = None) -> _Axis:  # fmt: skip
    """The segments of one dimension a chart shows: every bucket of an ordered one (dates by
    grain, ranges), otherwise the `top` segments by `order` (over k, o, n and - with a measure -
    v; default: most rows first) and the highlighted ones. They are drawn in that order or, with
    `natural`, in their own."""
    expr, fam = dims.dim_sql(dim, ctx.columns, ctx.name)
    own = dims.dim_order_sql(dim, ctx.columns, ctx.name)
    ordered = _ordered(dim)
    rank = "o NULLS LAST" if ordered else order or "n DESC, o NULLS LAST"
    marked = _highlight(ctx.spec)
    listed = f" OR {_is_marked(marked, fam)}" if marked and not ordered else ""
    value = f", {compiled.value} AS v" if compiled is not None else ""
    found = ctx.cur.execute(
        f"SELECT k, count(*) OVER (), row_number() OVER (ORDER BY {rank}) AS r, row_number() OVER (ORDER BY o NULLS LAST) "
        f"FROM (SELECT {expr} AS k, any_value({own}) AS o, count(*) AS n{value} {ctx.rows()} GROUP BY 1) "
        f"QUALIFY r <= {MAX_BUCKETS if ordered else top}{listed} ORDER BY r"
    ).fetchall()
    total = int(found[0][1]) if found else 0
    if ordered and total > MAX_BUCKETS:
        title = dims.dim_title(dim)
        raise UserError(
            f"{title[:1].upper()}{title[1:]} gives {total:,} points, more than {limit_said('CHART_BUCKETS', MAX_BUCKETS, 'points')} can draw.",
            "Group the dates by week or month, or use fewer ranges.",
        )
    if not ordered:
        hot = [row for row in found if str(cell(row[0])) in marked or dims.dim_label(dim, row[0]) in marked][:top]
        plain = [row for row in found if row not in hot and row[2] <= top][: top - len(hot)]
        found = sorted(hot + plain, key=lambda row: row[3] if natural else row[2])
    keys = [cell(row[0]) for row in found]
    if len(keys) == total:
        return _Axis(dim, expr, keys, total, None, None)
    return _Axis(dim, expr, keys, total, {**dim, "op": "in", "value": keys}, {**dim, "op": "not_in", "value": keys})


# ---------------------------------------------------------------- bar and column


def _segments(ctx: _Ctx) -> dict:
    spec = ctx.spec
    compiled = ctx.measure(_measure_spec(spec))
    sort = spec.get("sort") or ("value_desc" if spec["type"] == "bar" else "none")
    by_value = sort in ("value_desc", "value_asc")
    order = f"v {'DESC' if sort == 'value_desc' else 'ASC'} NULLS LAST, n DESC, o NULLS LAST" if by_value else None
    x = _axis(ctx, _dim(spec, "x", "a column to break the number down by"), _top(spec), not by_value, compiled, order)
    found = {cell(row[0]): row[1:] for row in ctx.cur.execute(
        f"SELECT {x.expr}, {_select(compiled)} {ctx.rows(ctx.condition(x.kept) if x.kept else None)} GROUP BY 1").fetchall()}  # fmt: skip
    rows = [{"key": key, "label": label, **figures} for key, label in zip(x.keys, x.labels())
            if (figures := _figures(compiled, found.get(key))) is not None]  # fmt: skip
    other = None
    if x.rest is not None:
        figures = _figures(compiled, _one(ctx.cur, f"SELECT {_select(compiled)} {ctx.rows(ctx.condition(x.rest))}"))
        if figures is not None:
            other = {"label": f"{OTHER} ({x.cut:,})", "count": x.cut, "filter": x.rest, **figures}
    return {"rows": rows, "other": other, "segments": x.total}


# ---------------------------------------------------------------- line and stacked


def _series(ctx: _Ctx) -> dict:
    spec = ctx.spec
    model = _measure_spec(spec)
    compiled = ctx.measure(model)
    additive = compiled.kind == "additive"
    x = _axis(ctx, _dim(spec, "x", "a column for the horizontal axis"), _top(spec), natural=(spec.get("sort") or "none") in ("label", "none"))
    if not x.keys:
        return {"x": [], "series": [], "cut": 0}
    narrowed = ctx.condition(x.kept) if x.kept else None
    blank = 0 if additive else None
    if spec.get("series") is None:
        if spec["type"] == "stacked":
            raise UserError("A stacked chart needs a second column to split the bars by.", "Pick it as the series.")
        found = {cell(row[0]): row for row in ctx.cur.execute(
            f"SELECT {x.expr}, {compiled.value}, count(*) {ctx.rows(narrowed)} GROUP BY 1").fetchall()}  # fmt: skip
        hits = [found.get(key) for key in x.keys]
        line = {"name": compiled.name, "values": [_number(hit[1]) if hit else blank for hit in hits], "n": [int(hit[2]) if hit else 0 for hit in hits]}
        return {"x": x.keys, "series": [line], "cut": x.cut, **_verdict_of(ctx, x.dim, None, None)}
    lines = MAX_LINES if spec["type"] == "line" else MAX_STACK
    by = _dim(spec, "series", "a column to split the lines by")
    head = _axis(ctx.narrowed(narrowed), by, lines)
    if _ordered(by) and head.total > lines:
        raise UserError(
            f"{dims.dim_title(by)[:1].upper()}{dims.dim_title(by)[1:]} gives {head.total:,} series, too many to tell apart.",
            "Split by a column with fewer values, or by a coarser grain.",
        )
    if head.cut:  # one of the places goes to "Other"
        head = _axis(ctx.narrowed(narrowed), by, lines - 1)
    folded = ctx.condition(head.rest) if head.rest else "FALSE"
    found = ctx.cur.execute(
        f"SELECT __x, __f, __s, {compiled.value}, count(*) "
        f"FROM (SELECT *, {x.expr} AS __x, {folded} AS __f, CASE WHEN {folded} THEN NULL ELSE {head.expr} END AS __s "
        f"{ctx.rows(narrowed)}) GROUP BY 1, 2, 3"
    ).fetchall()
    at = {(cell(row[0]), bool(row[1]), cell(row[2])): row for row in found}

    def line(name: str, key: Any, other: bool) -> dict:
        hits = [at.get((point, other, key)) for point in x.keys]
        return {"name": name, "values": [_number(hit[3]) if hit else blank for hit in hits], "n": [int(hit[4]) if hit else 0 for hit in hits]}

    series = [{"key": key, **line(label, key, False)} for key, label in zip(head.keys, head.labels())]
    told = _marked(spec, series, "name") or (series[0] if series else None)
    if head.cut:
        series.append({**line(OTHER, None, True), "other": True, "count": head.cut, "filter": head.rest})
    return {"x": x.keys, "series": series, "cut": x.cut, **_verdict_of(ctx, x.dim, by, told)}


def _verdict_of(ctx: _Ctx, x: dict, by: dict | None, line: dict | None) -> dict:
    """{"verdict": ...} for a line over time: what Explore says the trend does (a step, a steady
    rise or fall, a one-off, nothing clear), so a headline tells the story Explore told and
    unfinished periods never make one. For a chart of several lines it is the verdict of `line`,
    the highlighted or the largest one. Nothing for other charts, or when Explore cannot judge."""
    if ctx.spec["type"] != "line" or x.get("grain") not in _TIMELINE or (by is not None and line is None):
        return {}
    path = [] if line is None else [{**by, "op": "is_blank"} if line["key"] is None else {**by, "op": "=", "value": line["key"]}]
    asked = {"node": ctx.spec["node"], "measure": _measure_spec(ctx.spec), "scope": ctx.spec.get("filter"), "path": path,
             "time": {"col": x["col"], "grain": x["grain"]}, "dims": [x]}  # fmt: skip
    try:
        trend = explore.answer(ctx.case, ctx.cur, explore.parse_request(asked), ctx.lane)[0]["trend"]
    except UserError:
        return {}
    if not trend or trend["grain"] != x["grain"]:
        return {}
    found = trend["verdict"]
    return {"verdict": {**{key: found.get(key) for key in ("kind", "at", "before", "after", "sentence")},
                        "series": line["name"] if line is not None else None}}  # fmt: skip


# ---------------------------------------------------------------- heatmap


def _heatmap(ctx: _Ctx) -> dict:
    spec = ctx.spec
    compiled = ctx.measure(_measure_spec(spec))
    top = _top(spec)
    x = _axis(ctx, _dim(spec, "x", "a column for the columns of the heatmap"), top)
    y = _axis(ctx, _dim(spec, "series", "a second column, for the rows of the heatmap"), top)
    kept = all_of(x.kept, y.kept)
    found = ctx.cur.execute(
        f"SELECT {x.expr}, {y.expr}, {compiled.value}, count(*) {ctx.rows(ctx.condition(kept) if kept else None)} GROUP BY 1, 2"
    ).fetchall()
    at = {(cell(row[0]), cell(row[1])): row for row in found}
    cells = [[a, b, _number(at[a, b][2]), int(at[a, b][3])] for b in y.keys for a in x.keys if (a, b) in at]
    return {"x": x.keys, "y": y.keys, "cells": cells, "cut": {"x": x.cut, "y": y.cut}}


# ---------------------------------------------------------------- comparisons: waterfall, bridge, dumbbell


def _side_filters(compare: dict) -> tuple[dict, dict]:
    """The rows of side A and of side B as Filters (the comparison was checked by Explore)."""
    if compare.get("kind") == "split":
        return ({"col": compare["col"], "op": "<", "value": compare["at"]}, {"col": compare["col"], "op": ">=", "value": compare["at"]})
    return compare["a"], compare["b"]


def _compared(ctx: _Ctx) -> tuple[dict, dict, dict]:
    """(Explore's card of the chart's column, its compare block, its measure) for the spec."""
    spec = ctx.spec
    if not isinstance(spec.get("compare"), dict):
        raise UserError("This chart shows a comparison, and none is set.", "Compare before and after a date, or two filters.")
    if spec["compare"].get("kind") == "rest":
        raise UserError("A chart compares two sets of rows.", "Compare before and after a date, or two filters.")
    asked = {"node": spec["node"], "measure": _measure_spec(spec), "scope": spec.get("filter"), "path": [], "time": spec.get("time"),
             "dims": [_dim(spec, "x", "a column to break the difference down by")], "compare": spec["compare"]}  # fmt: skip
    response = explore.answer(ctx.case, ctx.cur, explore.parse_request(asked), ctx.lane)[0]
    if not response["dims"]:
        column = asked["dims"][0]["col"]
        raise UserError(f'"{column}" already says which rows count, so the difference cannot be broken down by it.', "Pick another column.")
    return response["dims"][0], response["compare"], response["measure"]


def _over_time(ctx: _Ctx) -> bool:
    """True when the chart compares before and after a date (not two sets of rows side by side)."""
    compare = ctx.spec["compare"]
    found = find_column(ctx.columns, compare.get("col")) if compare.get("kind") == "split" else None
    return found is not None and found["family"] in _DATES


def _ends(ctx: _Ctx, compared: dict) -> dict:
    return {
        "start": {"label": compared["a"]["label"], "value": compared["a"]["value"]},
        "end": {"label": compared["b"]["label"], "value": compared["b"]["value"]},
        "per": compared["per"],
        "over_time": _over_time(ctx),
    }


def _parts(card: dict) -> list[dict]:
    """The segments of a card that are on either side of the comparison."""
    return [segment for segment in card["segments"] if segment.get("cmp")]


def _largest(ctx: _Ctx, card: dict, parts: list[dict], size: Any) -> tuple[list[dict], list[dict]]:
    """(the parts shown, the parts folded): the `top` largest by `size` and the highlighted ones,
    in the column's own order when it has one."""
    top, marked = _top(ctx.spec), _highlight(ctx.spec)
    ranked = sorted(range(len(parts)), key=lambda i: (-abs(size(parts[i]) or 0.0), i))
    hot = [i for i in ranked if parts[i]["label"] in marked or str(parts[i]["key"]) in marked][:top]
    keep = set(hot) | set([i for i in ranked if i not in hot][: top - len(hot)])
    order = sorted(keep) if card["ordered"] or (ctx.spec.get("sort") or "value_desc") in ("label", "none") else [i for i in ranked if i in keep]
    return [parts[i] for i in order], [part for i, part in enumerate(parts) if i not in keep]


def _others_filter(card: dict, shown: list[dict]) -> dict:
    base = {key: value for key, value in card["dim"].items() if key in ("col", "grain", "bins")}
    return {**base, "op": "not_in", "value": [part["key"] for part in shown]}


def _waterfall(ctx: _Ctx) -> dict:
    card, compared, _ = _compared(ctx)
    parts = _parts(card)
    shown, folded = _largest(ctx, card, parts, lambda part: part["cmp"]["contribution"])
    steps = [{"key": part["key"], "label": part["label"], "delta": part["cmp"]["contribution"], "filter": part["filter"]} for part in shown]
    rest = [part["cmp"]["contribution"] for part in folded]
    if card["other"] is not None and card["other"].get("cmp"):
        rest.append(card["other"]["cmp"]["contribution"])
    if rest:
        count = len(folded) + (card["other"]["values"] if card["other"] is not None else 0)
        steps.append({"label": OTHERS, "delta": math.fsum(rest), "other": True, "count": count, "filter": _others_filter(card, shown)})
    return {**_ends(ctx, compared), "steps": steps}


def _bridge(ctx: _Ctx) -> dict:
    card, compared, measure = _compared(ctx)
    split = card["bridge"]
    if split is None or split["like_for_like"] is None or split["mix"] is None:
        raise UserError(f"The difference in {measure['name']} cannot be split by {card['label']}.", "Use a waterfall to show what moved it.")
    if measure["family"] != "rate":  # a total moves with the volume too: that goes with where the volume sits
        moved = math.fsum([split["volume"] or 0.0, split["mix"]])
        return {**_ends(ctx, compared), "mix": {"label": BRIDGE_VOLUME, "delta": moved}, "rate": {"label": BRIDGE_SAME, "delta": split["like_for_like"]},
                "volume": split["volume"], "by_segment": []}  # fmt: skip
    shown, _ = _largest(ctx, card, _parts(card), lambda part: part["cmp"]["contribution"])
    by_segment = [
        {"key": part["key"], "label": part["label"], "mix": part["cmp"]["mix"], "rate": part["cmp"]["like_for_like"], "filter": part["filter"]}
        for part in shown
    ]
    return {**_ends(ctx, compared), "mix": card["bridge"]["mix"], "rate": card["bridge"]["like_for_like"], "by_segment": by_segment}


def _dumbbell(ctx: _Ctx) -> dict:
    card, compared, _ = _compared(ctx)
    shown, folded = _largest(ctx, card, _parts(card), lambda part: part["cmp"]["delta"])
    a, b = (ctx.condition(side) for side in _side_filters(ctx.spec["compare"]))
    expr = dims.dim_sql(card["dim"], ctx.columns, ctx.name)[0]
    counted = {cell(row[0]): row for row in ctx.cur.execute(
        f"SELECT {expr}, count(*) FILTER (WHERE {a}), count(*) FILTER (WHERE {b}) {ctx.rows()} GROUP BY 1").fetchall()}  # fmt: skip
    rows = []
    for part in shown:
        sides = counted.get(part["key"])
        rows.append({
            "key": part["key"], "label": part["label"], "a": part["cmp"]["a_value"], "b": part["cmp"]["b_value"],
            "n_a": int(sides[1]) if sides else 0, "n_b": int(sides[2]) if sides else 0, "filter": part["filter"],
        })  # fmt: skip
    return {"rows": rows, "a_label": compared["a"]["label"], "b_label": compared["b"]["label"], "per": compared["per"],
            "over_time": _over_time(ctx), "cut": len(folded) + (card["other"]["values"] if card["other"] is not None else 0)}  # fmt: skip


# ---------------------------------------------------------------- hist, scatter, table, number


def _hist(ctx: _Ctx) -> dict:
    column = ctx.number(_dim(ctx.spec, "x", "a number column to show the spread of")["col"], "a number column")
    found = profile.profile_table(ctx.cur, ctx.table, [column], ctx.where)["columns"][0]
    filled = sum(bar["n"] for bar in found["hist"])
    return {"bins": found["hist"], "median": found["median"], "mean": found["mean"], "n": filled, "blank": found["blank"]}


def _x_measure(ctx: _Ctx) -> Any:
    """What a dot's horizontal position is, for a scatter of segments: a Measure given as `x`,
    the average of the number column named there, or the segment's rows."""
    x = ctx.spec.get("x")
    if isinstance(x, dict) and ("agg" in x or "kind" in x):
        return x
    if x is None:
        return {"kind": "agg", "agg": "count"}
    return {"kind": "agg", "agg": "avg", "col": ctx.number(_dim(ctx.spec, "x", "a number column")["col"], "a number column")["name"]}


def _scatter(ctx: _Ctx) -> dict:
    spec = ctx.spec
    if spec.get("series") is not None:  # one dot per segment
        by = _dim(spec, "series", "a column: every value of it becomes a dot")
        across, up = ctx.measure(_x_measure(ctx)), ctx.measure(_measure_spec(spec))
        expr = dims.dim_sql(by, ctx.columns, ctx.name)[0]
        found = ctx.cur.execute(
            f"SELECT k, x, y, count(*) OVER () FROM (SELECT {expr} AS k, {across.value} AS x, {up.value} AS y, count(*) AS n "
            f"{ctx.rows()} GROUP BY 1) WHERE x IS NOT NULL AND y IS NOT NULL ORDER BY n DESC, k NULLS LAST LIMIT {MAX_POINTS}"
        ).fetchall()
        points = [[_number(row[1]), _number(row[2]), dims.dim_label(by, row[0]), cell(row[0])] for row in found]
        total = int(found[0][3]) if found else 0
        return {"points": points, "x_label": across.name, "y_label": up.name, "total": total, "sampled": total > len(points)}
    across = ctx.number(_dim(spec, "x", "a number column for the horizontal axis")["col"], "a number column")
    y = spec.get("y") if spec.get("y") is not None else (spec.get("measure") or {}).get("col")
    up = ctx.number(y.get("col") if isinstance(y, dict) else y, "a number column for the vertical axis")
    pair = f"CAST({qi(across['name'])} AS DOUBLE) AS x, CAST({qi(up['name'])} AS DOUBLE) AS y"
    found = ctx.cur.execute(
        f"SELECT x, y, count(*) OVER () FROM (SELECT {pair}, {RID} {ctx.rows()}) WHERE isfinite(x) AND isfinite(y) "
        f"ORDER BY hash({RID}), {RID} LIMIT {MAX_POINTS}"
    ).fetchall()
    total = int(found[0][2]) if found else 0
    points = [[row[0], row[1], None] for row in found]
    return {"points": points, "x_label": across["name"], "y_label": up["name"], "total": total, "sampled": total > len(points)}


def _measure_list(spec: dict, limit: int, what: str) -> list:
    more = spec.get("measures") or []
    if not isinstance(more, list):
        raise UserError("The numbers to show must be a list.")
    listed = ([spec["measure"]] if spec.get("measure") is not None else []) + more
    if len(listed) > limit:
        raise UserError(f"{what} takes at most {limit} numbers.")
    return listed or [{"kind": "agg", "agg": "count"}]


def _table(ctx: _Ctx) -> dict:
    spec = ctx.spec
    rows_shown = min(_top(spec, TABLE_ROWS), TABLE_ROWS)
    if spec.get("x") is None:  # the rows themselves
        asked = spec.get("columns") or [column["name"] for column in ctx.columns[:TABLE_COLUMNS]]
        if not isinstance(asked, list) or len(asked) > TABLE_COLUMNS:
            raise UserError(f"A table on a slide takes at most {TABLE_COLUMNS} columns.")
        shown = [ctx.column(name, "the columns to show") for name in asked]
        found = ctx.cur.execute(
            f"SELECT {', '.join(qi(column['name']) for column in shown)}, count(*) OVER () {ctx.rows()} ORDER BY {ORD} LIMIT {rows_shown}"
        ).fetchall()
        whole = [column["family"] == "int" for column in shown]  # ids and years read wrong with commas: as written
        rows = [[str(value) if is_whole and value is not None else cell(value) for value, is_whole in zip(row, whole)] for row in found]
        return {"columns": [column["name"] for column in shown], "rows": rows, "total": int(found[0][-1]) if found else 0}
    by = spec["x"] if isinstance(spec["x"], list) else [spec["x"]]
    by = [_dim({"x": dim}, "x", "the columns to group by") for dim in by]
    if spec.get("series") is not None:
        by.append(_dim(spec, "series", "the second column to group by"))
    listed = _measure_list(spec, TABLE_COLUMNS - len(by), "A table on a slide")
    compiled = [ctx.measure(model) for model in listed]
    groups = [dims.dim_sql(dim, ctx.columns, ctx.name)[0] for dim in by]
    natural = ", ".join(f"o{i} NULLS LAST" for i in range(len(by)))
    sort = spec.get("sort") or "value_desc"
    order = f"m0 {'ASC' if sort == 'value_asc' else 'DESC'} NULLS LAST, n DESC, {natural}" if sort in ("value_desc", "value_asc") else natural
    found = ctx.cur.execute(
        "SELECT * EXCLUDE (n, " + ", ".join(f"o{i}" for i in range(len(by))) + "), count(*) OVER () FROM (SELECT "
        + ", ".join(f"{group} AS k{i}" for i, group in enumerate(groups)) + ", "
        + ", ".join(f"{one.value} AS m{i}" for i, one in enumerate(compiled)) + ", count(*) AS n, "
        + ", ".join(f"any_value({dims.dim_order_sql(dim, ctx.columns, ctx.name)}) AS o{i}" for i, dim in enumerate(by))
        + f" {ctx.rows()} GROUP BY {', '.join(str(i + 1) for i in range(len(by)))}) ORDER BY {order} LIMIT {rows_shown}"
    ).fetchall()
    rows = [
        [dims.dim_label(dim, value) for dim, value in zip(by, row)] + [_number(value) for value in row[len(by) : -1]] for row in found
    ]
    columns = [dims.dim_title(dim) for dim in by] + [{"name": one.name, "format": _format(model, one)} for model, one in zip(listed, compiled)]
    return {"columns": columns, "rows": rows, "total": int(found[0][-1]) if found else 0}


def _tiles(ctx: _Ctx) -> dict:
    spec = ctx.spec
    listed = _measure_list(spec, TILES, "A row of big numbers")
    sides = None
    if spec.get("compare") is not None:
        planned = plan_sides(spec["compare"], (None, [], None), ctx.columns, ctx.name, [], None)
        if planned is None or planned.kind == "rest":
            raise UserError("A number compares two sets of rows.", "Compare before and after a date, or two filters.")
        a, b = (ctx.condition(side) for side in _side_filters(planned.spec))
        sides = (a, b, planned.a_label, planned.b_label)
    items = []
    for model in listed:
        compiled = ctx.measure(model)
        fmt = _format(model, compiled)
        if sides is None:
            items.append({"label": compiled.name, "value": _number(_one(ctx.cur, f"SELECT {compiled.value} {ctx.rows()}")[0]), "format": fmt})
            continue
        before = _number(_one(ctx.cur, f"SELECT {compiled.value} {ctx.rows(sides[0])}")[0])
        after = _number(_one(ctx.cur, f"SELECT {compiled.value} {ctx.rows(sides[1])}")[0])
        item = {"label": compiled.name, "value": after, "format": fmt}
        if before is not None and after is not None:
            good = "down" if (model.get("better") or guess_better(compiled.name)) == "lower" else "up"
            item["delta"] = {"value": after - before, "label": f"against {sides[2]}", "good": good}
        items.append(item)
    return {"items": items} if sides is None else {"items": items, "a_label": sides[2], "b_label": sides[3], "over_time": _over_time(ctx)}


# ---------------------------------------------------------------- source line and fingerprint


def _date_column(ctx: _Ctx) -> dict | None:
    """The date column the source line gives the range of: the chart's own, else the table's first."""
    spec = ctx.spec
    named = [part.get("col") for part in (spec.get("x"), spec.get("compare"), spec.get("series")) if isinstance(part, dict)]
    for name in named:
        found = find_column(ctx.columns, name)
        if found is not None and found["family"] in _DATES:
            return found
    return next((column for column in ctx.columns if column["family"] in _DATES), None)


def _whole(ctx: _Ctx, compiled: measures.MeasureSql | None) -> tuple[dict | None, str]:
    """(the measure over every row that counts, the source line)."""
    dated = _date_column(ctx)
    span = f", min({qi(dated['name'])}), max({qi(dated['name'])})" if dated else ""
    select = _select(compiled) if compiled is not None else "NULL, count(*), NULL, NULL"
    found = _one(ctx.cur, f"SELECT {select}{span} {ctx.rows()}")
    rows = int(found[1])
    source = f"{ctx.name}, {rows:,} {'row' if rows == 1 else 'rows'}"
    if dated and found[4] is not None and 1 <= found[4].year <= 9999 and 1 <= found[5].year <= 9999:
        first, last = (date(moment.year, moment.month, moment.day) for moment in found[4:6])
        source += f", {date_range(first, last)}"
    return (_figures(compiled, found[:4]) if compiled is not None else None), source


def _canon(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _canon(inner) for key, inner in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canon(inner) for inner in value]
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    number = float(value)
    return f"{number:.{DIGITS}g}" if number else "0"


def fingerprint(data: dict) -> str:
    """A hash of everything a chart draws: keys, labels and numbers to nine digits that count, so
    the float noise of a sum taken in another order does not change it and a changed number does."""
    drawn = {key: value for key, value in data.items() if key not in ("source", "fingerprint")}
    return hashlib.sha1(orjson.dumps(_canon(drawn), option=orjson.OPT_SORT_KEYS)).hexdigest()[:16]


# ---------------------------------------------------------------- plain charts (the chart panel)
#
# A spec with "plain": true is a chart the user built by hand: nothing about it is judged or worded.
#   type      one of PLAIN_TYPES
#   x         {"col", "grain"? | "bins"? | "step"?}   step: bands of that width along a number column
#   measures  [Measure, ...] (or "measure"); default: the rows
#   series    a second column: the colours of a split, the rows of a heat map, the columns of a table
#   y         {"col"}: the number column of a scatter (with x) or of a box plot
#   sort      one of PLAIN_SORTS (default: by label along dates and bands, largest first otherwise)
#   top       show the N largest values of x      other   false leaves the rest out instead of folding it into "Other"
#   bins      about how many bars a histogram has  format  "number" | "percent" | "currency" for every number
# The answer of the category charts (bar, stacked, line, area, pie, heatmap, table) has one shape:
#   {"cats": [{"key", "label", "other"?}], "series": [{"name", "format", "values": [per cat], "key"?, "other"?}],
#    "x_title", "split_title", "cut": {"x", "series"} (values not shown on their own), "n" (rows counted)}
# scatter: {"points": [[x, y, series index | null]], "series": [{"name", "other"?}], "x_label", "y_label", "total", "sampled"}
# hist:    {"bins": [{"lo", "hi", "n"}], "n", "blank", "x_label"}       each bar holds lo <= value < hi
# box:     {"cats": [...], "boxes": [{"min", "q1", "median", "q3", "max", "n"}], "y_label", "cut": {"x"}}
# "Other" is always worked out on exactly the rows outside the shown values.

PLAIN_TYPES = ("bar", "stacked", "line", "area", "pie", "heatmap", "table", "scatter", "hist", "box")
PLAIN_SORTS = ("value_desc", "value_asc", "label")
PLAIN_FORMATS = ("number", "percent", "currency")
PLAIN_CATS = limits.CHART_CATEGORIES  # values along the axis when the spec names no `top` (AUGER_CHART_CATEGORIES)
PLAIN_TOP_MAX = limits.CHART_TOP_MAX  # AUGER_CHART_TOP_MAX
PLAIN_SERIES = limits.CHART_SERIES  # colours of a split, "Other" included (AUGER_CHART_SERIES)
PLAIN_GRID = limits.CHART_GRID  # rows of a heat map, columns of a table (AUGER_CHART_GRID)
PLAIN_MEASURES = limits.CHART_MEASURES  # AUGER_CHART_MEASURES
HIST_BINS = limits.HIST_BINS  # AUGER_HIST_BINS
HIST_BINS_MAX = limits.HIST_BINS_MAX  # AUGER_HIST_BINS_MAX
_PICK = "v DESC NULLS LAST, n DESC, o NULLS LAST"
_SHOW = {"value_desc": _PICK, "value_asc": "v ASC NULLS LAST, n DESC, o NULLS LAST", "label": "o NULLS LAST"}


def _check_plain(spec: dict) -> dict:
    if spec.get("type") not in PLAIN_TYPES:
        raise UserError(f'"{spec.get("type")}" is not a kind of chart. Use one of: {", ".join(PLAIN_TYPES)}.')
    if spec.get("sort") not in (None, *PLAIN_SORTS):
        raise UserError(f'"{spec["sort"]}" is not a way to sort a chart. Use one of: {", ".join(PLAIN_SORTS)}.')
    if spec.get("format") not in (None, *PLAIN_FORMATS):
        raise UserError(f'"{spec["format"]}" is not a number format. Use one of: {", ".join(PLAIN_FORMATS)}.')
    if spec.get("filter") is not None and not isinstance(spec["filter"], dict):
        raise UserError("The filter of that chart cannot be read.")
    if spec.get("other") not in (None, True, False):
        raise UserError('"other" is true or false.')
    return spec


def _tidy(number: float) -> str:
    """A band edge without float noise: 0.30000000000000004 reads "0.3"."""
    return f"{number:,.10g}" if abs(number) < 1e15 else f"{number:.6g}"


@dataclass(frozen=True)
class _PlainDim:
    expr: str  # SQL of the value
    order: str  # SQL the values sort by
    title: str
    ordered: bool  # dates by grain and bands keep their own order
    dim: dict

    def label(self, key: Any) -> str:
        step = self.dim.get("step")
        if step is None or key is None:
            return dims.dim_label(self.dim, key)
        return f"{_tidy(float(key))} to {_tidy(float(key) + step)}"


def _plain_dim(ctx: _Ctx, given: Any, what: str) -> _PlainDim:
    given = {"col": given} if isinstance(given, str) else given
    if not isinstance(given, dict) or not isinstance(given.get("col"), str) or not given["col"]:
        raise UserError(f"Pick {what}.")
    step = given.get("step")
    if step is None:
        dim = {key: given[key] for key in ("col", "grain", "bins") if given.get(key) is not None}
        expr = dims.dim_sql(dim, ctx.columns, ctx.name)[0]
        return _PlainDim(expr, dims.dim_order_sql(dim, ctx.columns, ctx.name), dims.dim_title(dim), _ordered(dim), dim)
    width = _usable(step)
    if width is None or width <= 0 or given.get("grain") or given.get("bins"):
        raise UserError("The width of the bands must be a number above 0.")
    column = ctx.number(given["col"], what)
    expr = f"(floor(CAST({qi(column['name'])} AS DOUBLE) / {width!r}) * {width!r})"
    return _PlainDim(expr, expr, column["name"], True, {"col": column["name"], "step": width})


def _plain_measures(ctx: _Ctx) -> list[tuple[dict, measures.MeasureSql]]:
    spec = ctx.spec
    listed = spec.get("measures") if spec.get("measures") is not None else [spec["measure"]] if spec.get("measure") is not None else []
    if not isinstance(listed, list) or len(listed) > PLAIN_MEASURES:
        raise UserError(f"A chart takes at most {limit_said('CHART_MEASURES', PLAIN_MEASURES)}.")
    listed = listed or [{"kind": "agg", "agg": "count"}]
    return [(model, ctx.measure(model)) for model in listed]


def _plain_top(spec: dict) -> int | None:
    asked = spec.get("top")
    if asked is None:
        return None
    if isinstance(asked, bool) or not isinstance(asked, int) or asked < 1:
        raise UserError("The number of values to show must be a whole number from 1.")
    return min(asked, PLAIN_TOP_MAX)


@dataclass(frozen=True)
class _Shown:
    """The values of one column a plain chart shows."""

    sql: str  # SELECT of the shown values (`key`) and their place (`place`, from 1)
    keys: list  # as fetched, in the order they are drawn
    total: int  # values there are

    @property
    def cut(self) -> int:
        return self.total - len(self.keys)


def _shown(ctx: _Ctx, dim: _PlainDim, value: str, limit: str, show: str, key: str, place: str) -> _Shown:
    """The values with a place `p` (by `_PICK`: largest first) that passes `limit`, drawn in the order of `show`."""
    sql = (
        f"SELECT k AS {key}, row_number() OVER (ORDER BY {show}) AS {place}, t FROM ("
        f"SELECT k, o, v, n, row_number() OVER (ORDER BY {_PICK}) AS p, count(*) OVER () AS t "
        f"FROM (SELECT {dim.expr} AS k, any_value({dim.order}) AS o, count(*) AS n, {value} AS v {ctx.rows()} GROUP BY 1)"
        f") WHERE {limit}"
    )
    found = ctx.cur.execute(f"SELECT {key}, t FROM ({sql}) ORDER BY {place}").fetchall()
    return _Shown(f"SELECT {key}, {place} FROM ({sql})", [row[0] for row in found], int(found[0][1]) if found else 0)


def _plain_x(ctx: _Ctx, dim: _PlainDim, value: str) -> _Shown:
    """The values along the axis: the `top` largest by the first number (every date or band when
    no `top` is given), in the order of the spec's sort."""
    top = _plain_top(ctx.spec)
    show = _SHOW[ctx.spec.get("sort") or ("label" if dim.ordered else "value_desc")]
    limit = top if top is not None else MAX_BUCKETS if dim.ordered else PLAIN_CATS
    shown = _shown(ctx, dim, value, f"p <= {limit}", show, "__xk", "__xr")
    if dim.ordered and top is None and shown.total > MAX_BUCKETS:
        raise UserError(
            f"{dim.title[:1].upper()}{dim.title[1:]} gives {shown.total:,} points, more than {limit_said('CHART_BUCKETS', MAX_BUCKETS, 'points')} can draw.",
            "Group the dates by week or month, use wider bands, or show only the largest.",
        )
    return shown


def _plain_split(ctx: _Ctx, dim: _PlainDim, room: int) -> _Shown:
    """The values of the second column: the ones with the most rows, in their own order. When
    there are more than `room`, one place is kept for "Other" (unless the rest is left out)."""
    keep = f"CASE WHEN t > {room} THEN {room - 1} ELSE {room} END" if ctx.spec.get("other") is not False else str(room)
    return _shown(ctx, dim, "count(*)", f"p <= {keep}", "o NULLS LAST", "__sk", "__sr")


def _cats(dim: _PlainDim, shown: _Shown, folded: bool) -> list[dict]:
    cats = [{"key": cell(key), "label": dim.label(key)} for key in shown.keys]
    return cats + [{"key": None, "label": OTHER, "other": True, "count": shown.cut}] if folded else cats


def _joined(ctx: _Ctx, x: tuple[_PlainDim, _Shown] | None, split: tuple[_PlainDim, _Shown] | None, more: str = "") -> str:
    """FROM and WHERE of the rows with the place of their x value (`__xr`) and of their split value
    (`__sr`); a row outside the shown values has no place. With "other": false those rows are left out."""
    exprs = "".join(f", {dim.expr} AS {name}" for name, part in (("__x", x), ("__s", split)) if part for dim in [part[0]])
    sql = f"FROM (SELECT *{exprs}{more} {ctx.rows()}) b"
    kept = []
    for name, key, place, part in (("__x", "__xk", "__xr", x), ("__s", "__sk", "__sr", split)):
        if part:
            sql += f" LEFT JOIN ({part[1].sql}) {name}j ON b.{name} IS NOT DISTINCT FROM {name}j.{key}"
            kept.append(f"{place} IS NOT NULL")
    return f"{sql} WHERE {' AND '.join(kept)}" if kept and ctx.spec.get("other") is False else sql


def _plain_grid(ctx: _Ctx) -> dict:
    spec, kind = ctx.spec, ctx.spec["type"]
    listed = _plain_measures(ctx)
    x = _plain_dim(ctx, spec.get("x"), "a column for the categories")
    split = None
    if kind == "heatmap" and spec.get("series") is None:
        raise UserError("A heat map needs a second column.", "Pick it under Split by.")
    if spec.get("series") is not None and kind != "pie":
        if len(listed) > 1:
            raise UserError("Split by works with one number.", "Remove the split, or keep one number.")
        split = _plain_dim(ctx, spec["series"], "a column to split by")
    shown = _plain_x(ctx, x, listed[0][1].value)
    heads = _plain_split(ctx, split, PLAIN_GRID if kind in ("heatmap", "table") else PLAIN_SERIES) if split else None
    values = ", ".join(compiled.value for _, compiled in listed)
    found = ctx.cur.execute(
        f"SELECT __xr, {'__sr' if split else 'NULL'}, count(*), {values} "
        f"{_joined(ctx, (x, shown), (split, heads) if split else None)} GROUP BY 1, 2"
    ).fetchall()
    at = {(row[0], row[1]): row[3:] for row in found}
    places = [*range(1, len(shown.keys) + 1), *([None] if any(row[0] is None for row in found) else [])]
    cats = _cats(x, shown, places[-1:] == [None])
    forced = spec.get("format")
    if split:
        compiled = listed[0][1]
        blank = 0 if compiled.kind == "additive" else None
        fmt = forced or _format(listed[0][0], compiled)
        heads_at = [*range(1, len(heads.keys) + 1), *([None] if any(row[1] is None for row in found) else [])]
        series = [
            {"name": name, "format": fmt, "values": [_number(at[p, s][0]) if (p, s) in at else blank for p in places], **extra}
            for s, name, extra in [
                *((i + 1, split.label(key), {"key": cell(key)}) for i, key in enumerate(heads.keys)),
                *([(None, OTHER, {"other": True, "count": heads.cut})] if heads_at[-1:] == [None] else []),
            ]
        ]
    else:
        series = [
            {"name": compiled.name, "format": forced or _format(model, compiled),
             "values": [_number(at[p, None][i]) if (p, None) in at else (0 if compiled.kind == "additive" else None) for p in places]}
            for i, (model, compiled) in enumerate(listed)
        ]  # fmt: skip
    data = {
        "cats": cats, "series": series, "x_title": x.title, "split_title": split.title if split else None,
        "cut": {"x": shown.cut, "series": heads.cut if heads else 0}, "n": sum(int(row[2]) for row in found),
        "format": series[0]["format"], "measure": listed[0][1].name,
    }  # fmt: skip
    if kind == "table":  # also in the shape every table on a slide has
        data["columns"] = [x.title, *({"name": one["name"], "format": one["format"]} for one in series)]
        data["rows"] = [[cat["label"], *(one["values"][i] for one in series)] for i, cat in enumerate(cats)]
        data["total"] = len(cats)
    return data


def _plain_scatter(ctx: _Ctx) -> dict:
    spec = ctx.spec
    across = ctx.number(_dim(spec, "x", "a number column for the horizontal axis")["col"], "a number column")
    up = ctx.number(_dim(spec, "y", "a number column for the vertical axis")["col"], "a number column")
    split = _plain_dim(ctx, spec["series"], "a column to split by") if spec.get("series") is not None else None
    heads = _plain_split(ctx, split, PLAIN_SERIES) if split else None
    pair = f", CAST({qi(across['name'])} AS DOUBLE) AS __px, CAST({qi(up['name'])} AS DOUBLE) AS __py"
    source = _joined(ctx, None, (split, heads) if split else None, pair)
    found = ctx.cur.execute(
        f"SELECT __px, __py, {'__sr' if split else 'NULL'}, count(*) OVER () FROM (SELECT * {source}) "
        f"WHERE isfinite(__px) AND isfinite(__py) ORDER BY hash({RID}), {RID} LIMIT {MAX_POINTS}"
    ).fetchall()
    series = [{"name": split.label(key), "key": cell(key)} for key in heads.keys] if split else []
    if split and any(row[2] is None for row in found):
        series.append({"name": OTHER, "other": True, "count": heads.cut})
    points = [[row[0], row[1], None if not split else len(series) - 1 if row[2] is None else int(row[2]) - 1] for row in found]
    total = int(found[0][3]) if found else 0
    note = f"{len(points):,} of {total:,} points (AUGER_CHART_POINTS)" if total > len(points) else None  # shown under the chart
    return {"points": points, "series": series, "x_label": across["name"], "y_label": up["name"], "split_title": split.title if split else None,
            "total": total, "sampled": total > len(points), "note": note, "format": spec.get("format") or "number"}  # fmt: skip


def nice_step(raw: float) -> float:
    """The width of a histogram bar: the first of 1, 2, 5, 10 times a power of ten that is at least `raw`."""
    size = 10.0 ** math.floor(math.log10(raw))
    return next(times * size for times in (1.0, 2.0, 5.0, 10.0) if raw <= times * size * (1 + 1e-12))


def _plain_hist(ctx: _Ctx) -> dict:
    spec = ctx.spec
    column = ctx.number(_dim(spec, "x", "a number column")["col"], "a number column")
    asked = spec.get("bins", HIST_BINS)
    if isinstance(asked, bool) or not isinstance(asked, int) or not 1 <= asked <= HIST_BINS_MAX:
        raise UserError(f"The number of bars must be a whole number from 1 to {HIST_BINS_MAX} (AUGER_HIST_BINS_MAX).")
    value = f"CAST({qi(column['name'])} AS DOUBLE)"
    rows = f"FROM (SELECT CASE WHEN isfinite({value}) THEN {value} END AS v {ctx.rows()})"
    low, high, filled, blank = _one(ctx.cur, f"SELECT min(v), max(v), count(v), count(*) - count(v) {rows}")
    base = {"x_label": column["name"], "n": int(filled), "blank": int(blank), "format": spec.get("format") or "number"}
    if not filled:
        return {"bins": [], **base}
    step = nice_step((high - low) / asked) if high > low else 1.0
    start = math.floor(low / step) * step
    found = dict(ctx.cur.execute(f"SELECT CAST(floor((v - {start!r}) / {step!r}) AS BIGINT), count(*) {rows} WHERE v IS NOT NULL GROUP BY 1").fetchall())
    bars = [{"lo": start + i * step, "hi": start + (i + 1) * step, "n": int(found.get(i, 0))} for i in range(max(found) + 1)]
    return {"bins": bars, **base}


def _plain_box(ctx: _Ctx) -> dict:
    spec = ctx.spec
    column = ctx.number(_dim(spec, "y", "a number column")["col"], "a number column")
    value = f"CAST({qi(column['name'])} AS DOUBLE)"
    ctx = ctx.narrowed(f"isfinite({value})")
    x = _plain_dim(ctx, spec["x"], "a column for the categories") if spec.get("x") is not None else None
    shown = _plain_x(ctx, x, f"median({value})") if x else None
    figures = f"min({value}), quantile_cont({value}, 0.25), median({value}), quantile_cont({value}, 0.75), max({value}), count(*)"
    found = {row[0]: row[1:] for row in ctx.cur.execute(
        f"SELECT {'__xr' if x else 'NULL'}, {figures} {_joined(ctx, (x, shown) if x else None, None)} GROUP BY 1").fetchall()}  # fmt: skip
    found = {place: row for place, row in found.items() if row[5]}
    places = [*range(1, len(shown.keys) + 1), *([None] if None in found else [])] if x else [None] if found else []
    cats = _cats(x, shown, places[-1:] == [None]) if x else [{"key": None, "label": column["name"]} for _ in places]
    boxes = [dict(zip(("min", "q1", "median", "q3", "max", "n"), (*map(_number, found[place][:5]), int(found[place][5])))) for place in places]
    return {"cats": cats, "boxes": boxes, "x_title": x.title if x else None, "y_label": column["name"], "cut": {"x": shown.cut if x else 0},
            "format": spec.get("format") or "number"}  # fmt: skip


_PLAIN = {"scatter": _plain_scatter, "hist": _plain_hist, "box": _plain_box}


def _by_hand(ctx: _Ctx) -> dict:
    """The data of a chart built by hand. Its source line is the table's name and nothing else."""
    data = {"plain": True, **_PLAIN.get(ctx.spec["type"], _plain_grid)(ctx), "source": ctx.name}
    data["fingerprint"] = fingerprint(data)
    return data


# ---------------------------------------------------------------- chart data


_BUILDERS = {
    "bar": _segments, "column": _segments, "line": _series, "stacked": _series, "heatmap": _heatmap, "waterfall": _waterfall,
    "bridge": _bridge, "dumbbell": _dumbbell, "hist": _hist, "scatter": _scatter, "table": _table, "number": _tiles,
}  # fmt: skip
_OWN_FORMAT = ("hist", "table", "number")  # types whose numbers are not the measure's


def _reference(spec: dict, overall: dict | None) -> dict | None:
    asked = spec.get("reference")
    if not isinstance(asked, dict):
        return None
    if asked.get("kind") == "overall":
        return {"value": overall["value"], "label": "Overall"} if overall and overall["value"] is not None else None
    value = _usable(asked.get("value"))
    return {"value": value, "label": str(asked.get("label") or "Target")} if asked.get("kind") == "value" and value is not None else None


def _data(case: Case, cur: duckdb.DuckDBPyConnection, spec: Any, lane: str | None, at: str | None = None) -> dict:
    spec = _check_spec(spec)
    node = nodes.get_node(case.recipe, spec.get("node"))
    table, columns = engine.ensure_at(case, node["id"], at), engine.columns_at(case, node["id"], at)
    where = compile_filter(spec.get("filter"), columns, node["name"])
    ctx = _Ctx(case, cur, lane, spec, table, node["name"], columns, where)
    if spec.get("plain") is True:
        return _by_hand(ctx)
    kind = spec["type"]
    data = _BUILDERS[kind](ctx)
    measured = kind not in _OWN_FORMAT and not (kind == "scatter" and spec.get("series") is None)
    model = _measure_spec(spec)
    compiled = ctx.measure(model) if measured else None
    overall, source = _whole(ctx, compiled)
    data["format"] = _format(model, compiled) if compiled is not None else "number"
    if compiled is not None:
        data["measure"] = compiled.name
        data["overall"] = overall
        data["reference"] = _reference(spec, overall)
    data["source"] = source
    data["fingerprint"] = fingerprint(data)
    return data


def chart_data(case: Case, spec: Any, lane: str | None = None, at: Any = None) -> dict:
    """The data of one chart (see the module docstring); the answer of `POST C/charts/data`.
    With `at`, a step id of the spec's table, the chart draws the rows as they leave that step."""
    if at is not None and not isinstance(at, str):
        raise UserError("The step to draw the chart at is named by its id.")
    try:
        with case.db(lane) as cur, time_limit(cur, QUERY_LIMIT_S):
            return _data(case, cur, spec, lane, at or None)
    except duckdb.Error as exc:
        raise db_error(exc) from None


# ---------------------------------------------------------------- the histogram board

HIST_TOP = limits.HIST_BINS  # values of a text column that get a bar of their own when the request names no `top` (AUGER_HIST_BINS)
_SPANS = ((45, "day"), (400, "week"), (2200, "month"), (9200, "quarter"))  # a date column up to this many days long is drawn by ...


def _band_bars(ctx: _Ctx, column: dict, bins: Any) -> dict:
    """Bars of equal, round width along a number column (`_plain_hist`); each holds lo <= value < hi."""
    data = _plain_hist(_Ctx(ctx.case, ctx.cur, ctx.lane, {"x": {"col": column["name"]}, "bins": HIST_BINS if bins is None else bins},
                            ctx.table, ctx.name, ctx.columns, None))  # fmt: skip
    name = column["name"]
    bars = [
        {"label": f"{_tidy(bar['lo'])} to {_tidy(bar['hi'])}", "lo": bar["lo"], "hi": bar["hi"], "n": bar["n"],
         "filter": {"all": [{"col": name, "op": ">=", "value": bar["lo"]}, {"col": name, "op": "<", "value": bar["hi"]}]}}
        for bar in data["bins"]
    ]  # fmt: skip
    return {"kind": "bands", "bars": bars, "n": data["n"], "blank": data["blank"]}


def _value_bars(ctx: _Ctx, dim: dict, top: int | None) -> dict:
    """One bar per value of a dimension: every value in its own order (dates by grain), or with
    `top` the most common ones, largest first, and one bar "Other" for the rest."""
    name = dim["col"]
    value, fam = dims.dim_sql(dim, ctx.columns, ctx.name)
    value = f"CAST({value} AS VARCHAR)" if fam == "other" else value
    counted = f"SELECT {value} AS v, count(*) AS n {ctx.rows()} GROUP BY 1"
    filled, blank, different = _one(
        ctx.cur, f"SELECT coalesce(sum(n) FILTER (WHERE v IS NOT NULL), 0), coalesce(sum(n) FILTER (WHERE v IS NULL), 0), count(v) FROM ({counted})"
    )
    if top is None and different > MAX_BUCKETS:
        raise UserError(f"{dims.dim_title(dim)[:1].upper()}{dims.dim_title(dim)[1:]} gives {different:,} bars, more than {limit_said('CHART_BUCKETS', MAX_BUCKETS, 'bars')} can draw.", "Group the dates by week, month or year.")
    order, limit = ("n DESC, v", top) if top is not None else ("v", MAX_BUCKETS)
    found = ctx.cur.execute(f"SELECT v, n FROM ({counted}) WHERE v IS NOT NULL ORDER BY {order} LIMIT {limit}").fetchall()
    where = {key: dim[key] for key in ("col", "grain") if dim.get(key)}
    bars = [{"key": cell(key), "label": dims.dim_label(dim, key), "n": int(n), "filter": {**where, "op": "=", "value": cell(key)}} for key, n in found]
    rest = int(filled) - sum(bar["n"] for bar in bars)
    if rest:
        outside = {"all": [{**where, "op": "not_in", "value": [bar["key"] for bar in bars]}, {"col": name, "op": "not_blank"}]}
        bars.append({"key": None, "label": OTHER, "other": True, "values": int(different) - len(bars), "n": rest, "filter": outside})
    return {"kind": "values", "bars": bars, "n": int(filled), "blank": int(blank)}


def histogram(
    case: Case, nid: str, col: Any, at: Any = None, bins: Any = None, top: Any = None, grain: Any = None, how: Any = None,
    lane: str | None = None,
) -> dict:  # fmt: skip
    """How one column is spread, for the table as it leaves the step `at`:

        {"col", "family", "kind": "bands" | "dates" | "values", "grain"?, "n": filled rows, "blank": blank rows,
         "bars": [{"label", "n", "filter", "lo"?, "hi"?, "key"?, "other"?, "values"?}]}

    A number column gets `bins` bands of a round width (about 20), each lo <= value < hi; a date
    column one bar per day, week, month, quarter or year (`grain`, or the finest that keeps the
    bars few); any other column one bar per value, the `top` most common (20) and "Other" for the
    rest ("values": how many). `how` = "values" counts a number or a date column value by value
    as well. Every bar carries the Filter that selects its rows; the blank rows are
    {"col", "op": "is_blank"}."""
    if how not in (None, "bands", "values"):
        raise UserError('A histogram is drawn in "bands" or by "values".')
    if at is not None and not isinstance(at, str):
        raise UserError("The step to read the column at is named by its id.")
    try:
        with case.db(lane) as cur, time_limit(cur, QUERY_LIMIT_S):
            node = nodes.get_node(case.recipe, nid)
            table, columns = engine.ensure_at(case, nid, at or None), engine.columns_at(case, nid, at or None)
            ctx = _Ctx(case, cur, lane, {}, table, node["name"], columns, None)
            column = ctx.column(col, "a column")
            fam, name = column["family"], column["name"]
            if fam in _NUMBERS and how != "values":
                found = _band_bars(ctx, column, bins)
            elif fam in _DATES and how != "values":
                if grain is None:
                    first, last = _one(cur, f"SELECT min(CAST({qi(name)} AS DATE)), max(CAST({qi(name)} AS DATE)) FROM {table}")
                    days = (last - first).days if first is not None else 0
                    grain = next((unit for most, unit in _SPANS if days <= most), "year")
                found = {**_value_bars(ctx, {"col": name, "grain": grain}, None), "kind": "dates", "grain": grain}
            else:
                found = _value_bars(ctx, {"col": name}, _plain_top({"top": HIST_TOP if top is None else top}))
            return {"col": name, "family": fam, **found}
    except duckdb.Error as exc:
        raise db_error(exc) from None


# ---------------------------------------------------------------- facts and headlines


def _fact(key: str, text: str, value: Any) -> dict:
    return {"key": key, "text": text, "value": value}


def _lower(name: str) -> str:
    """A measure's name inside a sentence: "Late rate" -> "late rate"; "OTIF rate" stays."""
    return name[:1].lower() + name[1:] if name[1:2].islower() or name[1:2] == " " else name


def _article(word: str) -> str:
    start = word[:3].lower()
    return "an" if start[:1] in "aeio" or (start[:1] == "u" and start not in ("uni", "use", "usa", "usu", "uti")) else "a"


def _moved(change: float) -> str:
    return "rose" if change > 0 else "fell"


def _size(change: float, fmt: str) -> str:
    """The size of a change before a noun: "14.2-point", "$1.2k", "350"."""
    told = say_change(abs(change), fmt, signed=False)
    return told.replace(" points", "-point").replace(" point", "-point") if fmt == "percent" else told


def _same(change: float, fmt: str) -> bool:
    """True when a difference rounds to nothing in the words it would be told in."""
    return say_change(change, fmt) == say_change(0.0, fmt)


def _named(dim: dict, label: str) -> str:
    """A segment in a sentence: a range carries its column ("weight >= 10"), a week says it is one."""
    if dim.get("bins"):
        return f"{dim['col']} {label}"
    return f"the week of {label}" if dim.get("grain") == "week" else label


def _lead(who: str) -> str:
    """A segment at the start of a sentence. Labels are data and stay as they are written
    ("iPhone"); only the words put in front of one take a capital."""
    return f"The {who[4:]}" if who.startswith("the week of ") else who


def _marked(spec: dict, items: list[dict], label: str = "label") -> dict | None:
    """The first item the spec highlights, by label or by key."""
    marked = _highlight(spec)
    return next((item for item in items if str(item.get(label)) in marked or str(item.get("key")) in marked), None)


def _solid(items: list[dict], *counts: str) -> list[dict]:
    """The items with enough rows to be named in a headline; all of them when none has."""
    enough = [item for item in items if all((item.get(count) or 0) >= THIN for count in counts)]
    return enough or items


def _against(name: str, who: str, fmt: str, value: float, other: float | None, words: str) -> str:
    """ "Store 12 has a return rate of 20%, 14.2 points above the rest" """
    told = say(value, fmt)
    lead = f"{_lead(who)} has {_article(name)} {_lower(name)} of {told}" if name[:1].isalpha() else f"{name} is {told} for {who}"
    if other is None:
        return lead
    gap = value - other
    if _same(gap, fmt):
        return f"{lead}, the same as {words}"
    return f"{lead}, {say_change(abs(gap), fmt, signed=False)} {'above' if gap > 0 else 'below'} {words}"


def _additive(spec: dict) -> bool:
    model = _measure_spec(spec)
    return isinstance(model, dict) and model.get("kind", "agg") == "agg" and model.get("agg") in ("sum", "count")


def _share_story(name: str, fmt: str, who: str, key: str, value: float, total: float | None) -> tuple[list[dict], str]:
    lead = _lead(who)
    facts = [_fact(key, who, who), _fact("value", say(value, fmt), value)]
    if not total or total <= 0 or value < 0:
        return facts, f"{lead} has {say(value, fmt)} {_lower(name)}"
    share = value / total
    facts.append(_fact("share", say(share, "percent"), share))
    return facts, f"{lead} accounts for {say(share, 'percent')} of {_lower(name)} ({say(value, fmt)} of {say(total, fmt)})"


def _bands_story(spec: dict, data: dict, rows: list[dict], dim: dict) -> tuple[list[dict], str] | None:
    """ "Average price rises with size: 5.8 (< 1.2) to 46 (>= 10)", when the ranges of a
    number column move one way from the first to the last."""
    solid = [row for row in rows if row["n"] >= THIN]
    way = stats.ordered_bands([row["value"] for row in solid]) if dim.get("bins") and len(solid) == len(rows) else None
    if way is None or _marked(spec, rows) is not None:
        return None
    fmt, first, last = data["format"], rows[0], rows[-1]
    facts = [_fact("first", say(first["value"], fmt), first["value"]), _fact("last", say(last["value"], fmt), last["value"]),
             _fact("change", say_change(last["value"] - first["value"], fmt), last["value"] - first["value"])]  # fmt: skip
    return facts, (f"{data['measure']} {'rises' if way == 'rising' else 'falls'} with {dim['col']}: "
                   f"{say(first['value'], fmt)} ({first['label']}) to {say(last['value'], fmt)} ({last['label']})")  # fmt: skip


def _segments_story(spec: dict, data: dict) -> tuple[list[dict], str]:
    rows = [row for row in data["rows"] if row["value"] is not None]
    if not rows:
        return [], ""
    name, fmt, overall = data["measure"], data["format"], data["overall"] or {}
    dim = _dim(spec, "x", "a column")
    additive = _additive(spec)
    banded = None if additive else _bands_story(spec, data, rows, dim)
    if banded is not None:
        return banded
    lowest = spec.get("sort") == "value_asc"
    leader = (min if lowest else max)(_solid(rows, "n"), key=lambda row: row["value"])
    focal = _marked(spec, rows) or leader
    who = _named(dim, focal["label"])
    facts = [_fact("segment", who, who)] if focal is not leader else []
    facts.append(_fact("top", _named(dim, leader["label"]), _named(dim, leader["label"])))
    if additive:
        told, headline = _share_story(name, fmt, who, "top", focal["value"], overall.get("value"))
        return facts + told[1:], headline
    facts.append(_fact("value", say(focal["value"], fmt), focal["value"]))
    other, words = None, "the rest"
    if focal["den"] is not None and overall.get("den") is not None:
        if overall["den"] - focal["den"] > 0:
            other = (overall["num"] - focal["num"]) / (overall["den"] - focal["den"])
    elif overall.get("value") is not None and len(data["rows"]) + bool(data["other"]) > 1:
        other, words = overall["value"], "the overall figure"
    if other is not None:
        facts.append(_fact("rest", say(other, fmt), other))
        facts.append(_fact("gap", say_change(focal["value"] - other, fmt), focal["value"] - other))
    return facts, _against(name, who, fmt, focal["value"], other, words)


def _trend_story(spec: dict, data: dict, line: dict, split: bool) -> tuple[list[dict], str]:
    """A line in a sentence: Explore's verdict when it has one (a step, a steady rise or fall, a
    one-off), otherwise only what is always true of it, the range it runs in."""
    name, fmt = data["measure"], data["format"]
    dim = _dim(spec, "x", "a column")
    who = f"{name} for {line['name']}" if split else name
    facts = [_fact("segment", line["name"], line["name"])] if split else []
    verdict = data.get("verdict") or {}
    if verdict.get("kind") == "jump" and verdict.get("before") is not None and verdict.get("after") is not None:
        when = period_label(dim["grain"], verdict["at"])
        change = verdict["after"] - verdict["before"]
        facts += [_fact("at", when, verdict["at"]), _fact("before", say(verdict["before"], fmt), verdict["before"]),
                  _fact("after", say(verdict["after"], fmt), verdict["after"]), _fact("change", say_change(change, fmt), change)]  # fmt: skip
        told = stats.jump_sentence(who, when, say(verdict["before"], fmt), say(verdict["after"], fmt), direction=1 if change > 0 else -1)
        return facts, told.rstrip(".")
    if verdict.get("kind") in ("rise", "fall", "one_off") and verdict.get("sentence"):
        facts.append(_fact("trend", verdict["kind"], verdict["kind"]))
        told = str(verdict["sentence"]).rstrip(".")
        return facts, f"{line['name']}: {told}" if split else told
    values = [value for value in line["values"] if value is not None]
    if len(values) < 2:
        return [], ""
    low, high = min(values), max(values)
    facts += [_fact("low", say(low, fmt), low), _fact("high", say(high, fmt), high)]
    if say(low, fmt) == say(high, fmt):
        return facts, f"{who} holds at {say(high, fmt)} by {dims.dim_title(dim)}"
    return facts, f"{who} runs between {say(low, fmt)} and {say(high, fmt)} by {dims.dim_title(dim)}"


def _series_story(spec: dict, data: dict) -> tuple[list[dict], str]:
    named = [line for line in data["series"] if not line.get("other")]
    if not named:
        return [], ""
    split = spec.get("series") is not None
    if spec["type"] == "stacked" and _additive(spec):
        totals = [math.fsum(value or 0 for value in line["values"]) for line in data["series"]]
        leader = max(named, key=lambda line: totals[data["series"].index(line)])
        focal = _marked(spec, named, "name") or leader
        key = "segment" if focal is not leader else "top"
        told, headline = _share_story(data["measure"], data["format"], focal["name"], key, totals[data["series"].index(focal)], math.fsum(totals))
        return ([_fact("top", leader["name"], leader["name"])] if focal is not leader else []) + told, headline
    judged = (data.get("verdict") or {}).get("series")
    line = next((line for line in named if line["name"] == judged), None) or _marked(spec, named, "name") or named[0]
    return _trend_story(spec, data, line, split)


def _heatmap_story(spec: dict, data: dict) -> tuple[list[dict], str]:
    x, y = _dim(spec, "x", "a column"), _dim(spec, "series", "a column")
    cells = [{"x": dims.dim_label(x, a), "y": dims.dim_label(y, b), "value": value, "n": n} for a, b, value, n in data["cells"] if value is not None]
    if not cells:
        return [], ""
    name, fmt, overall = data["measure"], data["format"], (data["overall"] or {}).get("value")
    marked = _highlight(spec)
    top = next((found for found in cells if found["x"] in marked and found["y"] in marked), None)
    top = top or max(_solid(cells, "n"), key=lambda found: found["value"])
    who = f"{_named(x, top['x'])} on {_named(y, top['y'])}"
    if _additive(spec):
        return _share_story(name, fmt, who, "top", top["value"], overall)
    facts = [_fact("top", who, who), _fact("value", say(top["value"], fmt), top["value"])]
    if overall is not None:
        facts += [_fact("overall", say(overall, fmt), overall), _fact("gap", say_change(top["value"] - overall, fmt), top["value"] - overall)]
    return facts, _against(name, who, fmt, top["value"], overall, "the overall figure")


def _per(data: dict) -> str:
    return f" a {data['per']}" if data.get("per") else ""


def _sides(data: dict, a_label: str, b_label: str) -> tuple[str, str]:
    """What follows a value of side A and of side B: "before Mar 9, 2026", "for Store 12"."""
    return (a_label, b_label) if data.get("over_time") else (f"for {a_label}", f"for {b_label}")


def _ends_facts(data: dict) -> tuple[list[dict], float | None]:
    fmt, start, end = data["format"], data["start"]["value"], data["end"]["value"]
    if start is None or end is None:
        return [], None
    change = end - start
    return [_fact("start", say(start, fmt), start), _fact("end", say(end, fmt), end), _fact("change", say_change(change, fmt), change)], change


def _ends_words(data: dict, change: float) -> str:
    """The two ends of a comparison: "Late rate rose by 5.9 points, from 6.6% to 12%" over time,
    "Return rate is 20% for Store 12 against 6.2% for everything else" side by side."""
    name, fmt = data["measure"], data["format"]
    start, end = say(data["start"]["value"], fmt), say(data["end"]["value"], fmt)
    a_words, b_words = _sides(data, data["start"]["label"], data["end"]["label"])
    if not data.get("over_time"):
        return f"{name} is {end}{_per(data)} {b_words} against {start} {a_words}"
    if _same(change, fmt):
        return f"{name} held at {end}{_per(data)}"
    return f"{name} {_moved(change)} by {say_change(abs(change), fmt, signed=False)}{_per(data)}, from {start} to {end}"


def _waterfall_story(spec: dict, data: dict) -> tuple[list[dict], str]:
    facts, change = _ends_facts(data)
    if change is None:
        return [], ""
    fmt, headline = data["format"], _ends_words(data, change)
    steps = [step for step in data["steps"] if not step.get("other") and step["delta"] is not None]
    if not steps or _same(change, fmt):
        return facts, headline
    top = _marked(spec, steps) or max(steps, key=lambda step: abs(step["delta"]))
    who = _named(_dim(spec, "x", "a column"), top["label"])
    facts = [_fact("top", who, who), *facts, _fact("step", say_change(top["delta"], fmt), top["delta"])]
    if data.get("over_time"):
        return facts, f"{headline}; {who} {'added' if top['delta'] > 0 else 'took off'} {say_change(abs(top['delta']), fmt, signed=False)}"
    return facts, f"{headline}; {who} accounts for {say_change(top['delta'], fmt)} of the {say_change(change, fmt)} difference"


def _bridge_story(spec: dict, data: dict) -> tuple[list[dict], str]:
    facts, change = _ends_facts(data)
    if change is None:
        return [], ""
    name, fmt = data["measure"], data["format"]
    total = isinstance(data["mix"], dict)  # a total's bridge: volume and mix in one bar (see `_bridge`)
    rate, mix = (data["rate"]["delta"], data["mix"]["delta"]) if total else (data["rate"], data["mix"])
    facts += [_fact("rate", say_change(rate, fmt), rate), _fact("mix", say_change(mix, fmt), mix)]
    if _same(change, fmt):
        return facts, _ends_words(data, change)
    what = f"{'rise' if change > 0 else 'drop'} in {_lower(name)}{_per(data)}"
    if not data.get("over_time"):
        what = f"gap in {_lower(name)}{_per(data)} between {data['end']['label']} and {data['start']['label']}"
    return facts, (
        f"Of the {_size(change, fmt)} {what}, {say_change(rate, fmt)} is the same segments performing differently "
        f"and {say_change(mix, fmt)} is {'how much volume there is and where it goes' if total else 'a shift in where volume goes'}"
    )


def _dumbbell_story(spec: dict, data: dict) -> tuple[list[dict], str]:
    rows = [row for row in data["rows"] if row["a"] is not None and row["b"] is not None]
    if not rows:
        return [], ""
    name, fmt = data["measure"], data["format"]
    dim = _dim(spec, "x", "a column")
    leader = max(_solid(rows, "n_a", "n_b"), key=lambda row: abs(row["b"] - row["a"]))
    focal = _marked(spec, rows) or leader
    change = focal["b"] - focal["a"]
    who = _named(dim, focal["label"])
    facts = [_fact("segment", who, who)] if focal is not leader else []
    facts += [_fact("top", _named(dim, leader["label"]), _named(dim, leader["label"])), _fact("before", say(focal["a"], fmt), focal["a"]),
              _fact("after", say(focal["b"], fmt), focal["b"]), _fact("change", say_change(change, fmt), change)]  # fmt: skip
    a, b = say(focal["a"], fmt), say(focal["b"], fmt)
    if not data.get("over_time"):
        a_words, b_words = _sides(data, data["a_label"], data["b_label"])
        return facts, f"{name} for {who} is {b}{_per(data)} {b_words} against {a} {a_words}"
    if a == b:
        return facts, f"{name} for {who} held at {b}{_per(data)}"
    return facts, f"{name} for {who} {_moved(change)} from {a} to {b}{_per(data)}"


def _hist_story(spec: dict, data: dict) -> tuple[list[dict], str]:
    if data["median"] is None or data["mean"] is None:
        return [], ""
    column = _dim(spec, "x", "a column")["col"]
    median, mean = say(data["median"], "number"), say(data["mean"], "number")
    return [_fact("median", median, data["median"]), _fact("mean", mean, data["mean"])], (
        f"Half of the rows have {column} under {median}; the average is {mean}"
    )


def _tiles_story(spec: dict, data: dict) -> tuple[list[dict], str]:
    items = [item for item in data["items"] if item["value"] is not None]
    if not items:
        return [], ""
    facts = [_fact(f"value{i + 1}" if i else "value", say(item["value"], item["format"]), item["value"]) for i, item in enumerate(items)]
    first = items[0]
    fmt, value, delta = first["format"], first["value"], first.get("delta")
    if not delta:
        return facts, f"{first['label']} is {say(value, fmt)}"
    change = delta["value"]
    facts.append(_fact("change", say_change(change, fmt), change))
    a_words, b_words = _sides(data, data["a_label"], data["b_label"])
    lead, before = f"{first['label']} is {say(value, fmt)} {b_words}", say(value - change, fmt)
    if _same(change, fmt):
        return facts, f"{lead}, the same as {a_words}"
    if data.get("over_time"):
        return facts, f"{lead}, {'up' if change > 0 else 'down'} {say_change(abs(change), fmt, signed=False)} from {before} {a_words}"
    return facts, f"{lead}, {say_change(abs(change), fmt, signed=False)} {'above' if change > 0 else 'below'} the {before} {a_words}"


_STORIES = {
    "bar": _segments_story, "column": _segments_story, "line": _series_story, "stacked": _series_story, "heatmap": _heatmap_story,
    "waterfall": _waterfall_story, "bridge": _bridge_story, "dumbbell": _dumbbell_story, "hist": _hist_story, "number": _tiles_story,
}  # fmt: skip


def chart_story(spec: dict, data: dict) -> tuple[list[dict], str]:
    """(facts, headline) of a chart: the numbers a headline is written from and the headline, a
    full sentence with the number in it. A chart that tells no single number (a scatter, a table,
    nothing to draw) has no facts and keeps its title as the headline."""
    if spec.get("plain") is True:  # built by hand: the title that was typed, and nothing written about it
        return [], str(spec.get("title") or "")
    facts, headline = _STORIES[spec["type"]](spec, data) if spec["type"] in _STORIES else ([], "")
    return facts, headline or str(spec.get("title") or spec.get("subtitle") or data.get("measure") or "")


# ---------------------------------------------------------------- the documents


def _next_id(doc: dict, kind: str, prefix: str, taken: list) -> str:
    """The next id of a document's own counter, never one that was used: the counter is a plain
    number (SPEC 10) or one per kind (`Case.next_id`), and is kept the way it was found."""
    counter = doc.get("seq")
    seen = counter.get(kind, 0) if isinstance(counter, dict) else counter
    used = [int(str(item)[len(prefix) :]) for item in taken if str(item).startswith(prefix) and str(item)[len(prefix) :].isdigit()]
    number = max([int(seen) if isinstance(seen, int) and not isinstance(seen, bool) else 0, *used]) + 1
    if isinstance(counter, dict):
        counter[kind] = number
    else:
        doc["seq"] = number
    return f"{prefix}{number}"


def _blank_slide(slide_id: str, role: str, layout: str, group: str = "main") -> dict:
    return {
        "id": slide_id, "group": group, "role": role, "layout": layout, "kicker": "", "title": "", "edited": False,
        "tiles": [], "math": "", "bullets": [], "callout": {"number": "", "text": ""}, "charts": [], "subheads": [], "strip": "",
        "plan": [], "left": {"head": "", "items": []}, "right": {"head": "", "items": []},
        "table": {"columns": [], "rows": []}, "source": "auto", "notes": "",
    }  # fmt: skip


def _skeleton(title: str) -> dict:
    """The five-slide deck of a new case (SPEC 10), for when the deck module has not made one."""
    made = [("answer", "numbers"), ("driver", "chart"), ("size", "numbers"), ("plan", "plan"), ("risks", "two_columns")]
    slides = [_blank_slide(f"sl{i + 1}", role, layout) for i, (role, layout) in enumerate(made)]
    slides[3]["plan"] = [{"label": label, "action": "", "owner": "", "when": "", "kpi": ""} for label in ("Stop it now", "Fix the cause", "Keep it fixed")]
    return {"seq": len(slides), "title": title, "slides": slides}


def _deck(case: Case) -> dict:
    """The deck document, made now when the case has none yet."""
    found = case.get_doc("deck")
    if isinstance(found.get("slides"), list):
        return found
    try:
        from app import deck  # the deck module is built beside this one and may import it
    except ModuleNotFoundError as exc:
        if exc.name != "app.deck":
            raise
        return _skeleton(case.name)
    made = deck.new_deck() if callable(getattr(deck, "new_deck", None)) else None
    if not isinstance(made, dict) or not isinstance(made.get("slides"), list):
        return _skeleton(case.name)
    return {**made, "title": made.get("title") or case.name}


def _charts(case: Case) -> dict:
    found = case.get_doc("charts")
    return found if isinstance(found.get("charts"), list) else {"seq": 0, "charts": []}


def _find(doc: dict, chart_id: str) -> dict:
    found = next((chart for chart in doc["charts"] if isinstance(chart, dict) and chart.get("id") == chart_id), None)
    if found is None:
        raise NotFound(f'There is no chart "{chart_id}" in this EDA.')
    return found


def _on_slide(slide: dict) -> list[str]:
    """The ids of the charts on a slide."""
    listed = slide.get("charts") if isinstance(slide.get("charts"), list) else []
    return [str(item.get("id") if isinstance(item, dict) else item) for item in listed if item and (not isinstance(item, dict) or item.get("id"))]


def _slides(deck: dict) -> list[dict]:
    return [slide for slide in deck["slides"] if isinstance(slide, dict)]


def _slots(slide: dict) -> int:
    layout = slide.get("layout")
    if isinstance(layout, str) and layout:
        return SLOTS.get(layout, 0)
    return int(slide.get("role") == "driver")


def _add_slide(deck: dict, at: int, role: str, group: str, chart: dict) -> str:
    slide = _blank_slide(_next_id(deck, "slide", "sl", [found.get("id") for found in _slides(deck)]), role, "chart", group)
    slide.update(title=chart["headline"], charts=[chart["id"]])
    deck["slides"].insert(at, slide)
    return slide["id"]


def _place(deck: dict, chart: dict, target: str) -> str | None:
    """Put a pinned chart on the deck and say where it went (None: the tray, which is every chart
    no slide shows). An empty chart slot of the target slide is filled, and a title nobody typed
    takes the headline; a slide without a free slot gets a new slide right after it. Nothing
    that is on a slide is replaced."""
    slides = deck["slides"]
    if target == "tray":
        return None
    main = sum(1 for slide in slides if not isinstance(slide, dict) or slide.get("group") != "appendix")
    if target == "appendix":
        return _add_slide(deck, len(slides), "custom", "appendix", chart)
    if target.startswith("new:"):
        return _add_slide(deck, main, target[4:], "main", chart)
    at = next(i for i, slide in enumerate(slides) if isinstance(slide, dict) and slide.get("id") == target)
    slide = slides[at]
    shown = _on_slide(slide)
    if len(shown) >= _slots(slide):
        return _add_slide(deck, at + 1, "custom", "appendix" if slide.get("group") == "appendix" else "main", chart)
    slide["charts"] = [*shown, chart["id"]]
    if not shown:
        if not slide.get("edited"):
            slide["title"] = chart["headline"]
    elif _slots(slide) > 1:  # the second chart of two: the headline it brings is its subhead, when that is free
        subheads = [str(text or "") for text in (slide.get("subheads") if isinstance(slide.get("subheads"), list) else [])]
        subheads += [""] * (len(slide["charts"]) - len(subheads))
        if not subheads[len(shown)]:
            subheads[len(shown)] = chart["headline"]
        slide["subheads"] = subheads
    return slide["id"]


def _check_target(deck: dict, target: Any) -> str:
    if target is None:
        return "tray"
    if not isinstance(target, str) or not target:
        raise UserError('Say where the chart goes: a slide, "tray", "new:<role>" or "appendix".')
    if target in ("tray", "appendix"):
        return target
    if target.startswith("new:"):
        if target[4:] not in ROLES:
            raise UserError(f'"{target[4:]}" is not a kind of slide. Use one of: {", ".join(ROLES)}.')
        return target
    if not any(slide.get("id") == target for slide in _slides(deck)):
        raise NotFound(f'There is no slide "{target}" in the deck.')
    return target


# ---------------------------------------------------------------- pins


_SET_BY_PIN = ("id", "headline", "headline_auto", "facts", "fingerprint", "source", "explore", "look", "pinned_at")


def _check_tiles(body: dict) -> tuple[list[dict], str, dict | None]:
    """(tiles, math, sizing) of a pin that brings numbers for a slide, each tile with its "value"
    (required), "label" and "basis" as text."""
    tiles, math_line, sizing = body.get("tiles"), body.get("math"), body.get("sizing")
    listed = [] if tiles is None else tiles
    if not isinstance(listed, list) or not all(isinstance(tile, dict) and _text(tile.get("value")) for tile in listed):
        raise UserError("The numbers for the slide cannot be read.", "Each one needs a value.")
    if len(listed) > SLIDE_TILES:
        raise UserError(f"A slide shows {SLIDE_TILES} numbers at most.")
    if math_line is not None and not isinstance(math_line, str):
        raise UserError("The line of arithmetic under the numbers cannot be read.")
    if sizing is not None and not isinstance(sizing, dict):
        raise UserError("The Size it request behind the numbers cannot be read.")
    made = [{**tile, "label": _text(tile.get("label")), "value": _text(tile["value"]), "basis": _text(tile.get("basis"))} for tile in listed]
    return made, (math_line or "").strip(), sizing


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else "" if value is None or isinstance(value, (bool, dict, list)) else str(value)


def _tile_taken(tile: Any) -> bool:
    return isinstance(tile, dict) and bool(_text(tile.get("value")) or _text(tile.get("number")))


def _place_tiles(deck: dict, chart: dict, target: str, tiles: list[dict], math_line: str, sizing: dict | None) -> bool:
    """Write number tiles onto the target slide when it shows numbers (the Answer and Size slides)
    and has room for all of them: empty tiles are filled in order, tiles that hold a number stay.
    A title nobody typed takes the chart's headline, an empty line of arithmetic takes `math_line`,
    and `sizing` (the Size it request the numbers came from, read for the appendix) is kept on the
    slide. False, and nothing changed, when the numbers do not go there."""
    slide = next((slide for slide in _slides(deck) if slide.get("id") == target), None)
    if not tiles or slide is None or slide.get("layout") != "numbers":
        return False
    have = slide.get("tiles") if isinstance(slide.get("tiles"), list) else []
    free = sum(1 for tile in have if not _tile_taken(tile)) + max(0, SLIDE_TILES - len(have))
    if free < len(tiles):
        return False
    waiting = list(tiles)
    filled = [tile if _tile_taken(tile) or not waiting else waiting.pop(0) for tile in have]
    slide["tiles"] = filled + waiting
    if not slide.get("edited") and not _text(slide.get("title")):
        slide["title"] = chart["headline"]
    if math_line and not _text(slide.get("math")):
        slide["math"] = math_line
    if sizing is not None:
        slide["sizing"] = sizing
    return True


def pin(case: Case, body: Any) -> dict:
    """`POST C/pin {"chart": spec, "explore": request | null, "slide": target, "replace": chart id | null}`: keep the chart
    with its headline, facts, fingerprint and source line, and place it (see `_place`). The chart
    must draw: a spec that fails is refused and nothing is stored.

    A pin may bring numbers for a slide that shows numbers: `"tiles": [{"value", "label"?,
    "basis"?}, ...]` (3 at most), `"math"` (the line of arithmetic under them) and `"sizing"` (the
    Size it request they came from). When the target is such a slide with room for them, the
    numbers go onto it (see `_place_tiles`) and the chart waits in the tray: the answer then has
    "tiles": true and "slide": the slide that took them. Everywhere else they are left out, the
    chart is placed as always and "tiles" is false."""
    if not isinstance(body, dict):
        raise UserError("That request cannot be read.")
    spec = _check_spec(body.get("chart"))
    asked = body.get("explore")
    if asked is not None and not isinstance(asked, dict):
        raise UserError("The Explore request behind the chart cannot be read.")
    tiles, math_line, sizing = _check_tiles(body)
    with case.lock:
        deck = _deck(case)
        target = _check_target(deck, body.get("slide"))
        data = chart_data(case, spec)
        facts, headline = chart_story(spec, data)
        doc = _charts(case)
        look = spec.get("look") if isinstance(spec.get("look"), dict) else {}
        chart = {
            **{key: value for key, value in spec.items() if key not in _SET_BY_PIN},
            "id": _next_id(doc, "chart", "ch", [found.get("id") for found in doc["charts"] if isinstance(found, dict)]),
            "headline": headline,
            "headline_auto": headline,
            "facts": facts,
            "fingerprint": data["fingerprint"],
            "source": data["source"],
            "explore": asked,
            "look": {"highlight": _highlight(spec), "top": 7, "labels": spec.get("labels") or "auto",
                     "note": str(spec.get("note") or ""), "order": "value", **look},  # fmt: skip
            "pinned_at": now(),
        }
        if body.get("replace") is not None:
            chart, slide, as_tiles = _replace(doc, deck, body["replace"], chart), None, False
        else:
            doc["charts"].append(chart)
            as_tiles = _place_tiles(deck, chart, target, tiles, math_line, sizing)
            slide = target if as_tiles else _place(deck, chart, target)
        case.put_doc("charts", doc)
        case.put_doc("deck", deck)
    return {"chart": chart, "deck": deck, "slide": slide, "tiles": as_tiles}


def _replace(doc: dict, deck: dict, chart_id: Any, made: dict) -> dict:
    """`"replace": chart id` of a pin: the chart with that id becomes `made` where it is. It keeps
    its id and the slides it is on; a slide title that was its headline, and that nobody typed
    over, follows the new one."""
    chart = _find(doc, str(chart_id))
    old = chart.get("headline")
    kept = {"id": chart["id"], "pinned_at": chart.get("pinned_at", made["pinned_at"])}
    chart.clear()
    chart.update({**made, **kept})
    for slide in _slides(deck):
        if not slide.get("edited") and old and slide.get("title") == old and chart["id"] in _on_slide(slide):
            slide["title"] = chart["headline"]
    return chart


def _spec_of(chart: dict) -> dict:
    return {key: value for key, value in chart.items() if key not in _SET_BY_PIN}


def _verdict(was: list[dict], current: list[dict]) -> tuple[str, str]:
    """(status, message) of a pin: what its headline was written from against what the data says now."""
    old = {fact["key"]: fact for fact in was if isinstance(fact, dict) and "key" in fact}
    new = {fact["key"]: fact for fact in current}
    for key in STORY_KEYS:
        if key in old and key in new and old[key].get("value") != new[key]["value"]:
            return "story_changed", f"Story changed: this was about {old[key].get('text')}, and {new[key]['text']} is now on top."
    for key in SIGNED_KEYS:
        before, after = _usable(old.get(key, {}).get("value")), _usable(new.get(key, {}).get("value"))
        if before is not None and after is not None and before * after < 0:
            return "story_changed", f"Story changed: says {old[key].get('text')}, now {new[key]['text']}."
    if old and not new:
        return "numbers_changed", "Numbers changed: no rows are left behind this chart."
    moved = [key for key in new if key in old and old[key].get("text") != new[key]["text"]] or [key for key in new if key not in old]
    if not moved and len(old) == len(new):
        return "ok", ""
    told = next((key for key in moved if key in old), None)
    if told is None:
        return "numbers_changed", "Numbers changed since this was pinned."
    return "numbers_changed", f"Numbers changed: says {old[told].get('text')}, now {new[told]['text']}."


def status(case: Case, lane: str | None = None) -> dict:
    """`GET C/charts/status`: for every pin "ok", "numbers_changed" (the facts read differently
    now), "story_changed" (another segment on top, or a difference that changed sign) or "broken"
    (the chart cannot be drawn any more, with the reason). `was` are the stored facts, `now`
    today's; `headline` is the one today's numbers would give."""
    out: dict[str, dict] = {}
    with case.db(lane) as cur, time_limit(cur, QUERY_LIMIT_S):
        for chart in _charts(case)["charts"]:
            if not isinstance(chart, dict) or not chart.get("id"):
                continue
            was = chart.get("facts") if isinstance(chart.get("facts"), list) else []
            try:
                spec = _spec_of(chart)
                data = _data(case, cur, spec, lane)
                current, headline = chart_story(spec, data)
            except (UserError, duckdb.Error) as exc:
                problem = exc if isinstance(exc, UserError) else db_error(exc)
                out[chart["id"]] = {"status": "broken", "was": was, "now": [], "message": problem.sentence()}
                continue
            verdict, message = _verdict(was, current)
            out[chart["id"]] = {"status": verdict, "was": was, "now": current, "message": message, "headline": headline,
                                "fingerprint": data["fingerprint"], "redrawn": data["fingerprint"] != chart.get("fingerprint")}  # fmt: skip
    return {"charts": out}


def refresh(case: Case, chart_id: str) -> dict:
    """`POST C/charts/{id}/refresh`: take today's facts, fingerprint and source line. A headline
    nobody edited is written again, here and as the title of a slide that still carries it."""
    with case.lock:
        doc = _charts(case)
        chart = _find(doc, chart_id)
        spec = _spec_of(chart)
        data = chart_data(case, spec)
        facts, headline = chart_story(spec, data)
        old = chart.get("headline")
        untouched = old == chart.get("headline_auto")
        chart.update(facts=facts, fingerprint=data["fingerprint"], source=data["source"], headline_auto=headline)
        deck = case.get_doc("deck")
        if untouched and old != headline:
            chart["headline"] = headline
            retitled = [slide for slide in deck.get("slides") or []
                        if isinstance(slide, dict) and not slide.get("edited") and slide.get("title") == old and chart_id in _on_slide(slide)]  # fmt: skip
            for slide in retitled:
                slide["title"] = headline
            if retitled:
                case.put_doc("deck", deck)
        case.put_doc("charts", doc)
    return {"chart": chart, "deck": deck}


def delete(case: Case, chart_id: str) -> dict:
    """`DELETE C/charts/{id}`: remove a pin, also from the slides that show it. A slide keeps
    everything else it holds; a title that was only this chart's headline goes with it."""
    with case.lock:
        doc = _charts(case)
        chart = _find(doc, chart_id)
        doc["charts"].remove(chart)
        deck = case.get_doc("deck")
        changed = False
        for slide in deck.get("slides") or []:
            if not isinstance(slide, dict) or chart_id not in _on_slide(slide):
                continue
            slide["charts"] = [found for found in _on_slide(slide) if found != chart_id]
            if not slide.get("edited") and slide.get("title") == chart.get("headline"):
                slide["title"] = ""
            changed = True
        case.put_doc("charts", doc)
        if changed:
            case.put_doc("deck", deck)
    return {"charts": doc, "deck": deck}
