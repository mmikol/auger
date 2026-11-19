"""The deck: its document, the appendix that writes itself, the readout check and the PowerPoint
export (SPEC 10, 12.4, 14; design deck-and-story.md).

The deck document (`C/docs/deck`) holds the main slides and the appendix slides the user pinned.
The automatic appendix is never stored: it is worked out from the data, the pinned charts and
the Notes each time it is asked for (and remembered until one of them changes).

Public API (`case` is the open Case; `lane` the lane of a read request, passed on to Explore):

    new_deck(title="") -> dict             the five-slide skeleton: Answer, Driver, Size, Plan, Risks
    blank_slide(sid, role="custom", layout=None, group="main") -> dict     one empty slide, every field present
    get_deck(case) -> dict                 the deck document; written as the skeleton on first read
    deck_doc(case) -> dict                 the same document without writing anything: what GET C/docs/deck
                                           answers, so a deck nobody has looked at yet already names its five slides
    is_filled(slide) -> bool               False for a slide that holds only its prompts (not exported)
    auto_appendix(case, lane=None) -> [slide, ...]    always six, ids A1..A6, group "appendix":
        A1 Is it noise?   A2 What did I assume?   A3 What was wrong with the data, and what did I do?
        A4 What else did I check?   A5 How is each number defined?   A6 With more time
        Each also carries "empty" (nothing to show yet: not exported), "hint" (what would fill it)
        and "number" (the label it is exported under, None when empty).
    readout_check(case, lane=None) -> {"items": [{"level": "fix" | "note", "slide": id | None, "text", "kind"}]}
    view(case, lane=None) -> {"deck", "appendix", "pages", "boxes", "check", "charts", "status", "notes"}
        pages: every page in presenting order [{"id", "slide", "group", "number", "label", "part", "parts"}];
        boxes: {page id: [box, ...]} from pptx_export.slide_boxes (a page id is the slide id, or
        "<slide id>.<part>" for the further pages of a long table); status: {slide id: "empty" |
        "drafted" | "backed"}; notes: {slide id: speaker notes as they will be exported}.
    boxes(case, slide) -> {"boxes", "warnings": [{"box", "text"}], "parts"}    a slide being edited
    export_pptx(case, images, lane=None, stamp=None) -> Export(filename, data, missing)
        images: {chart id: "data:image/png;base64,..."}; missing: chart ids exported without a
        picture (as the chart's table when its numbers can be read, else as a plain panel).
    decode_images(images) -> ({chart id: bytes}, [chart ids refused])
    plain_view(case) -> {"deck", "pages", "boxes"}          the slides as they were typed, nothing added:
    plain_boxes(case, slide) -> {"boxes", "warnings"}       what the Deck page reads. Neither writes a
    plain_export(case, images, lane=None, stamp=None)       deck document; the export leaves out empty slides.

app.charts is written next to this module and is imported only when it is there: chart status,
chart data and source lines come from it, with a plain fallback for each when it is missing.
"""

from __future__ import annotations

import base64
import binascii
import copy
import datetime
import hashlib
import importlib
import logging
import math
import re
from typing import Any, Callable, NamedTuple

import duckdb
import orjson

from app import dims, engine, explore, explore_size, measures, nodes, pptx_export, rows, stats, steps
from app.case import Case
from app.errors import UserError
from app.explore_measure import measure_model
from app.explore_words import condition_label, fmt_count, fmt_gap, fmt_number, fmt_percent, fmt_value, period_label
from app.filters import compile_filter, describe_filter
from app.sqlutil import lit

log = logging.getLogger("auger.deck")

MAIN_SLIDES = 5  # "aim for 5"
HEADLINE_MAX = 120  # characters, the two-line limit at 24 pt
BULLETS_MAX = 3
ITEMS_MAX = 3  # risks and next steps, each
THIN_ROWS = stats.MIN_ROWS  # a segment under 30 rows is not judged, highlighted or named
LIGHT_ROWS = 100  # 30-99 rows: said to be thin
KEEPS = 0.70  # share of the gap that must remain without the worst period
WOBBLE_OUTSIDE = 2.0  # gap / normal period-to-period movement: from here "outside normal"
WOBBLE_WELL = 3.0  # ... and from here "well outside"
WOBBLE_PERIODS = 4  # finished periods needed before the normal movement is measured
SWING = 0.20  # assumptions are flexed 20% down and up
THIN_LISTED = 4  # thin segments named on "With more time"
MAX_IMAGES = 80
MAX_IMAGE_BYTES = 12_000_000  # one decoded picture
MAX_IMAGES_BYTES = 120_000_000  # all decoded pictures of one export
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
TABLE_ROWS = 12  # rows of a chart's table when its picture is missing
REMEMBERED = 64  # answers kept per case for the charts on the deck (source lines, rows behind a highlight)

PLAN_LABELS = ("Stop it now", "Fix the cause", "Keep it fixed")
ROLE_NAMES = {"answer": "Answer", "driver": "Driver", "size": "Size", "plan": "Plan", "risks": "Risks and next steps"}
SOURCE_NAMES = {"prompt": "The prompt", "data": "The data", "estimate": "My estimate"}
QUESTIONS = {
    "A1": "Is it noise?",
    "A2": "What did I assume?",
    "A3": "What was wrong with the data, and what did I do?",
    "A4": "What else did I check?",
    "A5": "How is each number defined?",
    "A6": "With more time",
}
FOUND = {  # what a clean-up step answers to, for "What I found"
    "set_types": "Numbers or dates stored as text",
    "rename": "Column names that needed tidying",
    "drop_columns": "Columns the analysis does not use",
    "keep_columns": "Columns the analysis does not use",
    "reorder_columns": "Columns in an awkward order",
    "split": "Several things in one column",
    "merge_columns": "One thing spread over several columns",
    "formula": "A number that had to be worked out",
    "edit_cells": "Single cells that were wrong",
    "delete_rows": "Single rows that do not belong",
    "filter": "Rows that do not belong",
    "dedupe": "Repeated rows",
    "sort": "Rows in an awkward order",
    "replace": "Text that needed correcting",
    "map_values": "One value spelled several ways",
    "text": "Stray spaces or mixed capitals",
    "fill": "Blank cells",
    "update": "Values that needed correcting",
}
NODE_FOUND = {
    "join": "Facts spread over two tables",
    "append": "The same kind of rows in several tables",
    "group": "Rows finer than the question needs",
    "pivot": "Values to compare side by side",
    "unpivot": "One measure spread over several columns",
    "sql": "A table that had to be worked out",
}


class Export(NamedTuple):
    filename: str
    data: bytes
    missing: list[str]


# ------------------------------------------------------------------------------ small helpers


def _t(value: Any) -> str:
    """A document value as clean text ('' for anything that is not text or a number)."""
    if isinstance(value, bool) or value is None:
        return ""
    if isinstance(value, float):
        return fmt_number(value) if math.isfinite(value) else ""
    if isinstance(value, (str, int)):
        return " ".join(str(value).split())
    return ""


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _plural(n: Any, word: str) -> str:
    return word if n == 1 else f"{word}s"


def _sentence(text: str) -> str:
    """A fragment as a sentence: first letter capital, one full stop."""
    text = text.strip()
    if not text:
        return ""
    text = text[0].upper() + text[1:]
    return text if text[-1] in ".!?" else f"{text}."


def _charts_fn(*names: str) -> Callable | None:
    """A function of app.charts by one of its possible names, or None while the module (or the
    function) is not there."""
    try:
        module = importlib.import_module("app.charts")
    except ModuleNotFoundError as exc:
        if exc.name != "app.charts":
            raise
        return None
    for name in names:
        found = getattr(module, name, None)
        if callable(found):
            return found
    return None


# ------------------------------------------------------------------------- the deck document


def blank_slide(sid: str, role: str = "custom", layout: str | None = None, group: str = "main") -> dict:
    """One empty slide with every field of SPEC 10 present."""
    return {
        "id": sid,
        "group": "appendix" if group == "appendix" else "main",
        "role": role,
        "layout": layout or {"answer": "numbers", "driver": "chart", "size": "numbers", "plan": "plan", "risks": "two_columns"}.get(role, "chart"),
        "kicker": "",
        "title": "",
        "edited": False,
        "tiles": [],
        "math": "",
        "bullets": [],
        "callout": {"number": "", "text": ""},
        "charts": [],
        "subheads": [],
        "strip": "",
        "plan": [],
        "left": {"head": "", "items": []},
        "right": {"head": "", "items": []},
        "table": {"columns": [], "rows": []},
        "source": "auto",
        "notes": "",
    }  # fmt: skip


def new_deck(title: str = "") -> dict:
    """The five-slide skeleton of a new case. Every text is empty (the editor shows its prompts in
    those places and none of it is exported), except the labels a layout is built around: the
    three plan rows and the two column heads of the last slide."""
    slides = [blank_slide(f"sl{i}", role) for i, role in enumerate(("answer", "driver", "size", "plan", "risks"), 1)]
    slides[0]["tiles"] = [{"label": "", "value": "", "basis": ""} for _ in range(3)]
    slides[2]["tiles"] = [{"label": "", "value": "", "basis": ""} for _ in range(3)]
    slides[3]["plan"] = [{"label": label, "action": "", "owner": "", "when": "", "kpi": ""} for label in PLAN_LABELS]
    slides[4]["left"]["head"] = "Risks"
    slides[4]["right"]["head"] = "Next steps"
    return {"seq": {"slide": len(slides)}, "title": _t(title), "slides": slides}


def deck_doc(case: Case) -> dict:
    """The deck document as it was saved; for a case where none was ever saved, the skeleton it
    will start from. Nothing is written: the slide ids of the skeleton are always sl1 .. sl5, so
    they can be named before the deck exists."""
    return case.get_doc("deck") or new_deck(case.name)


def get_deck(case: Case) -> dict:
    """The deck document. A case that has none yet gets the skeleton, saved, on this first read."""
    with case.lock:
        doc = case.get_doc("deck")
        if isinstance(doc.get("slides"), list):
            return doc
        doc = {**doc, **new_deck(_t(doc.get("title")) or case.name)}
        case.put_doc("deck", doc)
        return doc


def _slides(deck: dict, group: str) -> list[dict]:
    found = [s for s in _list(_dict(deck).get("slides")) if isinstance(s, dict)]
    return [s for s in found if (_t(s.get("group")).lower() == "appendix") == (group == "appendix")]


def _chart_ids(slide: dict) -> list[str]:
    out = []
    for entry in _list(slide.get("charts")):
        cid = _t(entry.get("id")) if isinstance(entry, dict) else _t(entry)
        if cid:
            out.append(cid)
    return out


def _bullets(slide: dict) -> list[str]:
    raw = slide.get("bullets")
    raw = raw.splitlines() if isinstance(raw, str) else _list(raw)
    found = [_t(b.get("text")) or _t(b.get("bold")) if isinstance(b, dict) else _t(b) for b in raw]
    return [b for b in found if b]


def _plan_rows(slide: dict) -> list[dict]:
    """The plan rows that hold anything: {"n", "label", "action", "owner", "when", "kpi"}."""
    out = []
    for i, row in enumerate(_list(slide.get("plan")), 1):
        row = _dict(row)
        cells = {key: _t(row.get(key)) for key in ("action", "owner", "when", "kpi")}
        if any(cells.values()):
            out.append({"n": i, "label": _t(row.get("label")), **cells})
    return out


def _items(slide: dict, side: str) -> list[dict]:
    found = []
    for item in _list(_dict(slide.get(side)).get("items")):
        item = item if isinstance(item, dict) else {"text": item}
        if _t(item.get("bold")) or _t(item.get("text")):
            found.append(item)
    return found


def _table_rows(slide: dict) -> list:
    table = slide.get("table")
    found = _list(table.get("rows")) if isinstance(table, dict) else _list(table)
    return [r for r in found if (any(_t(v) for v in r.values()) if isinstance(r, dict) else any(_t(v) for v in _list(r)) or _t(r))]


def _tiles(slide: dict) -> list[dict]:
    return [t for t in _list(slide.get("tiles")) if isinstance(t, dict) and (_t(t.get("value")) or _t(t.get("number")))]


def is_filled(slide: dict) -> bool:
    """Whether a slide says anything of its own. The labels a new slide starts with (a kicker, the
    plan row labels, the two column heads, tile labels without a number) do not count: such a
    slide is still a prompt, and prompts are not exported."""
    callout = slide.get("callout")
    callout = callout if isinstance(callout, dict) else {"text": callout}
    return bool(
        _t(slide.get("title"))
        or _tiles(slide)
        or _t(slide.get("math"))
        or _bullets(slide)
        or _t(callout.get("number"))
        or _t(callout.get("text"))
        or _chart_ids(slide)
        or _t(slide.get("strip"))
        or _plan_rows(slide)
        or _items(slide, "left")
        or _items(slide, "right")
        or _table_rows(slide)
    )


def _chart_index(doc: Any) -> dict[str, dict]:
    return {_t(c.get("id")): c for c in _list(_dict(doc).get("charts")) if isinstance(c, dict) and _t(c.get("id"))}


def _slide_name(slide: dict, number: int | str) -> str:
    role = ROLE_NAMES.get(_t(slide.get("role")).lower())
    return f"Slide {number} ({role})" if role else f"Slide {number}"


# ------------------------------------------------------------- what app.charts knows, or a fallback


def _chart_node(case: Case, chart: dict) -> dict | None:
    return case.recipe["nodes"].get(_t(chart.get("node")) or _t(_dict(chart.get("explore")).get("node")))


def chart_status(case: Case, charts: dict[str, dict], lane: Any = None) -> dict[str, dict]:
    """{chart id: {"status", "was", "now", "message"}} as `GET C/charts/status` gives it. While
    app.charts cannot say, every chart whose table is still there counts as unchanged."""
    if not charts:
        return {}
    status = _charts_fn("status")
    if status is not None:
        try:
            found = _dict(_dict(status(case, lane)).get("charts"))
            return {cid: found[cid] for cid in charts if isinstance(found.get(cid), dict)}
        except UserError as exc:  # it took too long, say: the deck is still shown, without the comparison
            log.warning("chart status not available: %s", exc)
    out = {}
    for cid, chart in charts.items():
        facts = _list(chart.get("facts"))
        if _chart_node(case, chart) is None:
            out[cid] = {"status": "broken", "was": facts, "now": [], "message": "The table behind this chart no longer exists."}
        else:
            out[cid] = {"status": "ok", "was": facts, "now": facts, "message": ""}
    return out


def _still_wanted(case: Case, lane: Any) -> None:
    """Ends the request with `Cancelled` when a newer one took its lane. Asked before an answer
    is remembered: work that was stopped half-way may have fallen back to less than the truth."""
    if lane is not None:
        with case.db(lane):
            pass


def _remembered(case: Case, what: str, chart: dict, lane: Any, work: Callable[[], Any]) -> Any:
    """`work()` for a chart, remembered until the chart or the table it reads changes."""
    node = _chart_node(case, chart)
    if node is None:
        return work()
    memo = case.memo.setdefault("deck_charts", {})
    parts = [what, engine.hashes(case).get(node["id"]), chart, _charts_fn("chart_data") is not None]
    key = hashlib.sha1(orjson.dumps(parts, option=orjson.OPT_SORT_KEYS, default=str)).hexdigest()
    if key not in memo:
        found = work()
        _still_wanted(case, lane)
        if len(memo) >= REMEMBERED:
            memo.clear()
        memo[key] = found
    return memo[key]


def _chart_data(case: Case, chart: dict, lane: Any) -> dict | None:
    """The chart's data from app.charts, or None when it cannot be had."""
    data = _charts_fn("chart_data")
    if data is None:
        return None
    try:
        found = data(case, chart, lane)
    except UserError:
        return None
    return found if isinstance(found, dict) else None


def _measure_rows(case: Case, chart: dict, lane: Any, labels: list[str] | None = None) -> list[tuple[str, Any, int]] | None:
    """(label, value, rows) of a chart of one measure by one plain column, read here when
    app.charts cannot be asked: the largest segments, or just the ones named in `labels`."""
    node, x, measure = _chart_node(case, chart), chart.get("x"), chart.get("measure")
    if node is None or not isinstance(x, dict) or not isinstance(measure, dict):
        return None
    try:
        with case.db(lane) as cur:
            table = engine.ensure(case, node["id"])
            columns = engine.columns(case, node["id"])
            expr, _ = dims.dim_sql(x, columns, node["name"])
            compiled = measures.measure_sql(measure, columns, node["name"])
            where = compile_filter(chart.get("filter"), columns, node["name"]) or "TRUE"
            label = f"coalesce(nullif(trim(CAST({expr} AS VARCHAR)), ''), '(blank)')"
            keep = f" AND {label} IN ({', '.join(lit(v) for v in labels)})" if labels else ""
            sql = (
                f"SELECT {label} AS label, {compiled.value} AS value, {compiled.n} AS n FROM {table} "
                f"WHERE ({where}){keep} GROUP BY 1 ORDER BY value DESC NULLS LAST, label LIMIT {TABLE_ROWS}"
            )
            return [(str(label), value, int(n or 0)) for label, value, n in cur.execute(sql).fetchall()]
    except UserError:
        return None
    except duckdb.Error:  # the chart's own settings no longer fit the table
        return None


def _chart_format(chart: dict, data: dict | None) -> str:
    fmt = _dict(data).get("format")
    if isinstance(fmt, dict):
        fmt = fmt.get("kind") or fmt.get("format") or fmt.get("type")
    if fmt not in ("percent", "currency", "number"):
        measure = _dict(chart.get("measure"))
        fmt = measure.get("format")
        if fmt not in ("percent", "currency", "number"):
            fmt = "percent" if measure.get("kind") == "share" else "number"
    return fmt


def _cell(value: Any, fmt: str) -> str:
    """A number as the chart itself prints it (app.charts.say follows the renderer digit for
    digit), so the table that stands in for a picture never disagrees with the headline."""
    if isinstance(value, bool) or value is None:
        return ""
    if not isinstance(value, (int, float)):
        return _t(value)
    say = _charts_fn("say")
    return say(value, fmt) if say is not None else fmt_value(value, fmt)


def chart_table(case: Case, chart: dict, lane: Any = None) -> dict | None:
    """A chart as a small table {"columns", "rows"} of printed values, for the slide of a chart
    whose picture is missing. None when its numbers cannot be read as a table."""
    data = _chart_data(case, chart, lane)
    fmt = _chart_format(chart, data)
    x_name = _t(_dict(chart.get("x")).get("col")) or "Segment"
    try:
        name = measures.measure_name(chart.get("measure"), 1) if isinstance(chart.get("measure"), dict) else "Value"
    except UserError:
        name = "Value"
    name = _t(_dict(chart.get("measure")).get("name")) or name
    if data is None:
        found = _measure_rows(case, chart, lane)
        if not found:
            return None
        return {"columns": [x_name, name, "Rows"], "rows": [[label, _cell(value, fmt), fmt_count(n)] for label, value, n in found]}
    if isinstance(data.get("columns"), list) and isinstance(data.get("rows"), list):
        return {"columns": data["columns"], "rows": data["rows"][:TABLE_ROWS]}
    if isinstance(data.get("rows"), list) and all(isinstance(r, dict) for r in data["rows"]):
        listed = data["rows"][:TABLE_ROWS] + ([data["other"]] if isinstance(data.get("other"), dict) else [])
        if listed and "value" in listed[0]:
            body = [[_t(r.get("label")), _cell(r.get("value"), fmt), fmt_count(r.get("n"))] for r in listed]
            return {"columns": [x_name, name, "Rows"], "rows": body}
        if listed and "a" in listed[0] and "b" in listed[0]:
            body = [[_t(r.get("label")), _cell(r.get("a"), fmt), _cell(r.get("b"), fmt)] for r in listed]
            return {"columns": [x_name, "Before", "After"], "rows": body}
    if isinstance(data.get("x"), list) and isinstance(data.get("series"), list):
        series = [s for s in data["series"] if isinstance(s, dict) and isinstance(s.get("values"), list)][:5]
        if series:
            points = list(enumerate(data["x"]))[-TABLE_ROWS:]
            body = [[_t(x)] + [_cell(s["values"][i] if i < len(s["values"]) else None, fmt) for s in series] for i, x in points]
            return {"columns": [x_name] + [_t(s.get("name")) or name for s in series], "rows": body}
    if isinstance(data.get("items"), list):
        items = [i for i in data["items"] if isinstance(i, dict)][:TABLE_ROWS]
        body = [[_t(i.get("label")), _cell(i.get("value"), i.get("format") if i.get("format") in ("percent", "currency", "number") else fmt)] for i in items]
        return {"columns": ["Number", "Value"], "rows": body} if body else None
    if isinstance(data.get("steps"), list):
        body = [[_t(s.get("label")), _cell(s.get("delta"), fmt)] for s in data["steps"] if isinstance(s, dict)][:TABLE_ROWS]
        return {"columns": ["Step", "Change"], "rows": body} if body else None
    return None


def _with_sources(case: Case, charts: dict[str, dict], lane: Any, used: set[str]) -> dict[str, dict]:
    """The pinned charts, each with a "source" line. A chart on a slide that was stored without
    one gets it from its data, or else "<table>, <n> rows"."""
    out = {}
    for cid, chart in charts.items():
        node = _chart_node(case, chart)
        if cid not in used or _t(chart.get("source")) or node is None:
            out[cid] = chart
            continue
        source = _remembered(
            case, "source", chart, lane,
            lambda chart=chart, node=node: _t(_dict(_chart_data(case, chart, lane)).get("source")) or _plain_source(case, chart, node, lane),
        )  # fmt: skip
        out[cid] = {**chart, "source": source} if source else chart
    return out


def _count_rows(case: Case, node: dict, where: Any, lane: Any) -> int | None:
    try:
        with case.db(lane) as cur:
            table = engine.ensure(case, node["id"])
            compiled = compile_filter(where, engine.columns(case, node["id"]), node["name"])
            return int(cur.execute(f"SELECT count(*) FROM {table}" + (f" WHERE {compiled}" if compiled else "")).fetchone()[0])
    except UserError:
        return None


def _plain_source(case: Case, chart: dict, node: dict, lane: Any) -> str:
    counted = _count_rows(case, node, chart.get("filter"), lane)
    if counted is None:
        return node["name"]
    return f"{node['name']}, {fmt_count(counted)} {_plural(counted, 'row')}"


# --------------------------------------------------------------------------- the driver finding


def _driver_slide(deck: dict) -> dict | None:
    return next((s for s in _slides(deck, "main") if _t(s.get("role")).lower() == "driver"), None)


def _driver_chart(deck: dict, charts: dict[str, dict]) -> dict | None:
    slide = _driver_slide(deck)
    return next((charts[cid] for cid in _chart_ids(slide or {}) if cid in charts), None)


def _highlight_path(chart: dict) -> list[dict]:
    """The highlighted segment of a chart as a drill path, when its x is a plain column."""
    x, marked = chart.get("x"), [h for h in _list(chart.get("highlight")) if isinstance(h, (str, int, float)) and not isinstance(h, bool)]
    look = _dict(chart.get("look")).get("highlight")
    marked = marked or [h for h in _list(look) if isinstance(h, (str, int, float)) and not isinstance(h, bool)]
    if not isinstance(x, dict) or not _t(x.get("col")) or x.get("grain") or x.get("bins") or not marked or "(blank)" in marked:
        return []
    if len(marked) == 1:
        return [{"col": x["col"], "op": "=", "value": marked[0]}]
    return [{"col": x["col"], "op": "in", "value": marked}]


def _driver_request(chart: dict) -> dict | None:
    """The Explore request behind a pinned chart: the one it was pinned with, or one read off
    its spec (its measure on its rows, the highlighted segment as the path)."""
    asked = _dict(chart.get("explore"))
    node = _t(asked.get("node")) or _t(chart.get("node"))
    measure = asked.get("measure") if isinstance(asked.get("measure"), dict) else chart.get("measure")
    if not node or not isinstance(measure, dict):
        return None
    scope = asked.get("scope") if "node" in asked else chart.get("filter")
    path = [step for step in _list(asked.get("path")) if isinstance(step, dict)] or _highlight_path(chart)
    return {
        "node": node,
        "measure": measure,
        "scope": scope,
        "path": path,
        "time": asked.get("time") if isinstance(asked.get("time"), dict) else None,
        "dims": None,
        "compare": None,
        "extra_measures": [],
    }


def _size_request(deck: dict, charts: dict[str, dict]) -> dict | None:
    """The Size-it request the deck's size rests on: kept on the Size slide as "sizing", or the
    Explore request of a pinned chart that carries a benchmark or a unit cost."""
    for slide in _slides(deck, "main"):
        asked = slide.get("sizing")
        if isinstance(asked, dict) and asked.get("node") and isinstance(asked.get("measure"), dict):
            return asked
    for chart in charts.values():
        asked = _dict(chart.get("explore"))
        if asked.get("node") and isinstance(asked.get("measure"), dict) and ("benchmark" in asked or "unit_cost" in asked):
            return asked
    return None


class _Finding:
    """What Explore says about the Driver slide's chart: the path against everything else
    (`here`), and the whole scope with every dimension scored (`whole`)."""

    def __init__(self, case: Case, chart: dict | None, lane: Any) -> None:
        self.chart = chart
        self.request = _driver_request(chart) if chart is not None else None
        self.here: dict | None = None
        self.whole: dict | None = None
        self.problem = ""
        if chart is None:
            self.problem = "No chart on the Driver slide yet."
            return
        if self.request is None:
            self.problem = "The chart on the Driver slide has no measure to test."
            return
        try:
            self.here = explore.explore(case, self.request, lane)
            trend = self.here.get("trend")
            time = {"col": trend["col"], "grain": trend["grain"]} if trend else self.request["time"]
            self.whole = explore.explore(case, {**self.request, "path": [], "time": time}, lane) if self.request["path"] else self.here
        except UserError as exc:
            self.problem = exc.sentence()

    @property
    def rate(self) -> bool:
        return bool(self.here) and self.here["measure"]["family"] == "rate"

    @property
    def fmt(self) -> str:
        return self.here["measure"]["format"] if self.here else "number"

    def level(self, part: dict | None) -> float | None:
        """The measure on a group of rows: top over bottom for a rate, the amount per row for a total."""
        if not part:
            return None
        top, bottom = _number(part.get("a")), _number(part.get("b") if self.rate else part.get("n"))
        return top / bottom if top is not None and bottom else None

    def counts_rows(self) -> bool:
        """A plain count of rows: one per row everywhere, so no segment can differ from another."""
        here = self.here["here"] if self.here else {}
        return not self.rate and here.get("n") and here.get("a") == here.get("n") and _dict(here.get("rest")).get("a") == _dict(here.get("rest")).get("n")

    def gap_words(self, gap: float) -> str:
        return fmt_gap(gap, self.fmt) + ("" if self.rate else " per row")

    def size_words(self, size: float) -> str:
        return fmt_gap(abs(size), self.fmt).lstrip("+") + ("" if self.rate else " per row")

    def value_words(self, value: float | None) -> str:
        return fmt_value(value, self.fmt) + ("" if self.rate else " per row")

    def path_words(self) -> str:
        return " → ".join(condition_label(step) for step in self.request["path"]) if self.request else ""

    def path_columns(self) -> set[str]:
        found: set[str] = set()

        def walk(model: Any) -> None:
            if isinstance(model, dict):
                if isinstance(model.get("col"), str):
                    found.add(model["col"].lower())
                for key in ("all", "any"):
                    for part in _list(model.get(key)):
                        walk(part)
                walk(model.get("not"))

        for step in self.request["path"] if self.request else []:
            walk(step)
        return found


# ------------------------------------------------------------------------------ appendix pages


def _page(key: str, **fields: Any) -> dict:
    slide = blank_slide(key, "custom", "table", "appendix")
    slide.update(title=QUESTIONS[key], empty=False, hint="", number=None)
    slide.update(fields)
    return slide


def _nothing(key: str, hint: str) -> dict:
    return _page(key, empty=True, hint=hint, strip=hint)


def _table(columns: list[str], body: list[list[str]]) -> dict:
    return {"columns": columns, "rows": body}


def _minus(whole: dict | None, part: dict | None) -> dict:
    """The a / b / n of a group without one of its parts."""
    out = {}
    for key in ("a", "b", "n"):
        total, less = _number(_dict(whole).get(key)), _number(_dict(part).get(key))
        out[key] = None if total is None else total - (less or 0.0)
    return out


def _noise_checks(found: _Finding) -> tuple[list[list[str]], int, list[str]] | None:
    """The four checks of A1 as table rows, how many pass, and what to say. None when the chart
    does not set one group of rows against the rest."""
    here = found.here["here"]
    rest, noise = here.get("rest"), here.get("noise")
    level, level_rest = found.level(here), found.level(rest)
    if not rest or not noise or level is None or level_rest is None or level == level_rest:
        return None
    gap = level - level_rest
    evidence = noise["evidence"]
    why = [w for w in _list(evidence.get("why")) if isinstance(w, str)]
    trend = found.here.get("trend")
    grain = trend["grain"] if trend else "period"
    mine = {p["t"]: p for p in trend["points"]} if trend else {}
    every = {p["t"]: p for p in (found.whole.get("trend") or {}).get("points", [])} if found.whole and trend else {}
    elsewhere = {t: _minus(p, mine.get(t)) for t, p in every.items()}
    passed, lines = [], []

    def add(name: str, says: str, ok: bool | None) -> None:
        passed.append(bool(ok))
        lines.append([name, says, "Not checked" if ok is None else "Passes" if ok else "Does not pass"])

    # 1. the gap against how much the measure moves from one period to the next anyway
    finished = [found.level(elsewhere[t]) for t in sorted(elsewhere) if not every[t].get("partial")]
    wobble = stats.usual_swing(finished) if len([v for v in finished if v is not None]) >= WOBBLE_PERIODS else None
    if wobble:
        times = abs(gap) / wobble
        where = "well outside" if times >= WOBBLE_WELL else "outside" if times >= WOBBLE_OUTSIDE else "inside"
        says = (
            f"The gap is {found.size_words(gap)}; elsewhere the number moves about {found.size_words(wobble)} a {grain}: "
            f"{fmt_number(round(times, 1))} times the normal wobble, {where} it."
        )
        add("Bigger than the normal wobble?", says, times >= WOBBLE_OUTSIDE)
    else:
        says = why[0] if why else "The gap could not be measured against luck."
        add("Bigger than luck?", says, evidence.get("rows_say") == "solid")

    # 2. the same side period after period
    kind = evidence.get("time_check")
    if kind in ("periods", "few_periods", "pairings", "swing") and len(why) > 1:
        add("The same story every " + grain + "?", _sentence(why[1].removeprefix("Over time: ")), evidence.get("time_says") == "solid")
    elif trend:
        add("The same story every " + grain + "?", f"Too few {grain}s with enough rows on both sides.", None)
    else:
        add("The same story every " + grain + "?", "No date column.", None)

    # 3. enough rows on both sides
    n, n_rest = int(evidence.get("rows") or 0), int(evidence.get("rows_rest") or 0)
    least = min(n, n_rest)
    says = f"{fmt_count(n)} {_plural(n, 'row')} vs {fmt_count(n_rest)} elsewhere"
    says += ": too few to judge." if least < THIN_ROWS else ": thin." if least < LIGHT_ROWS else "."
    enough = least >= THIN_ROWS
    if found.rate and found.fmt == "percent" and 0.0 < level < 1.0 and n > 0:
        margin = 1.96 * math.sqrt(level * (1.0 - level) / n)
        says += f" Luck alone moves a rate on {fmt_count(n)} rows by about ±{found.size_words(margin)}; the gap is {found.size_words(gap)}."
        enough = enough and abs(gap) > margin
    add("Enough rows?", says, enough)

    # 4. the gap without its worst period
    remains = []
    for t, point in mine.items():
        if t not in elsewhere or not (point.get("n") or 0):  # a period without rows of the driver changes nothing
            continue
        a, b = found.level(_minus(here, point)), found.level(_minus(rest, elsewhere[t]))
        if a is not None and b is not None:
            remains.append(((a - b) / gap, t, a - b))
    if len(remains) >= 3:
        kept, worst, left = min(remains)
        share = max(0.0, kept)
        says = (
            f"Without {period_label(grain, worst)} the gap is {found.gap_words(left)}, not {found.gap_words(gap)}: "
            f"{fmt_percent(min(share, 9.99)) if share < 0.995 or share > 1.005 else '100%'} remains."
        )
        add("More than one bad " + grain + "?", says, kept >= KEEPS)
    else:
        add("More than one bad " + grain + "?", f"Fewer than 3 {grain}s.", None)
    return lines, sum(passed), why


def _noise_page(found: _Finding) -> dict:
    if found.here is None:
        return _nothing("A1", found.problem)
    checks = _noise_checks(found) if found.request["path"] else None
    if checks is None and found.request["path"] and found.counts_rows():
        return _nothing("A1", "The Driver chart counts rows: no rate or average to test.")
    if checks is None:
        return _nothing("A1", "The Driver chart highlights no group to test.")
    lines, passed, why = checks
    here = found.here["here"]
    noise = here["noise"]
    by_count = "Looks real" if passed == 4 else "Probably real, thin data" if passed >= 2 else "Could be noise: say so"
    ceiling = {"solid": 0, "likely": 1}.get(noise["label"], 2)
    verdict = ("Looks real", "Probably real, thin data", "Could be noise: say so")[max(ceiling, ("Looks real", "Probably real, thin data", "Could be noise: say so").index(by_count))]
    name = found.here["measure"]["name"]
    tested = f"{found.path_words()}: {name} {found.value_words(found.level(here))} vs {found.value_words(found.level(here['rest']))} elsewhere"
    notes = ["SAY", f"{verdict}. {noise['text']}", "NUMBERS", tested + ".", *why]
    return _page(
        "A1",
        kicker=tested,
        table=_table(["Check", "What the data says", "Result"], lines),
        strip=f"{verdict}: {passed} of 4 checks pass.",
        notes="\n".join(notes),
        verdict=verdict,
        passed=passed,
    )


def _value_words(value: float, unit: str) -> str:
    unit = unit.strip()
    if unit.lower() in ("money", "$", "usd", "dollars", "currency"):
        return fmt_value(value, "currency")
    if unit in ("%", "percent"):
        return f"{fmt_number(value)}%"
    return f"{fmt_number(value)} {unit}".strip()


def _money(result: dict) -> tuple[float, str] | None:
    paid = _dict(result.get("money"))
    for key, per in (("per_year", "a year"), ("per_week", "a week"), ("high", "in all")):
        if _number(paid.get(key)) is not None:
            return float(paid[key]), per
    return None


def _assumption_pages(case: Case, notes: dict, sizing: dict | None, lane: Any) -> dict:
    listed = [a for a in _list(notes.get("assumptions")) if isinstance(a, dict) and _t(a.get("text"))]
    if not listed:
        return _nothing("A2", "No assumptions in Notes yet.")
    cost = _number(_dict(sizing).get("unit_cost"))
    flexed: dict[float, tuple[float, str] | None] = {}
    if cost:
        try:
            for factor in (1.0 - SWING, 1.0, 1.0 + SWING):
                flexed[factor] = _money(explore_size.size(case, {**sizing, "unit_cost": cost * factor}, lane))
        except UserError:
            flexed = {}
    body = []
    for row in listed:
        value, unit, source = _number(row.get("value")), _t(row.get("unit")), _t(row.get("source"))
        wrong = ""
        if value is not None and value != 0:
            low, high = sorted((value * (1.0 - SWING), value * (1.0 + SWING)))
            linked = cost and math.isclose(value, cost, rel_tol=1e-9) and all(flexed.get(f) for f in (1.0 - SWING, 1.0, 1.0 + SWING))
            if linked:
                (down, per), (now, _), (up, _) = flexed[1.0 - SWING], flexed[1.0], flexed[1.0 + SWING]
                wrong = (
                    f"At {_value_words(cost * (1.0 - SWING), unit or 'money')} the size is {fmt_value(down, 'currency')} {per}; "
                    f"at {_value_words(cost * (1.0 + SWING), unit or 'money')}, {fmt_value(up, 'currency')} (now {fmt_value(now, 'currency')})."
                )
            elif source in ("prompt", "estimate"):
                wrong = f"20% lower or higher is {_value_words(low, unit)} to {_value_words(high, unit)}: redo the numbers built on it."
        body.append([_t(row.get("text")), _value_words(value, unit) if value is not None else "", SOURCE_NAMES.get(source, _sentence(source).rstrip(".")), wrong])
    return _page("A2", table=_table(["Assumption", "Value", "Comes from", "If it is wrong"], body))


def _lineage(case: Case, charts: dict[str, dict]) -> list[dict]:
    """The tables behind the pinned charts (every table when nothing is pinned), inputs first."""
    recipe = case.recipe
    starts = [node["id"] for node in (_chart_node(case, chart) for chart in charts.values()) if node is not None]
    starts = starts or list(recipe["nodes"])
    seen: dict[str, dict] = {}

    def visit(nid: str) -> None:
        node = recipe["nodes"].get(nid)
        if node is None or nid in seen:
            return
        for source in node.get("inputs") or []:
            visit(source)
        seen[nid] = node

    for nid in starts:
        visit(nid)
    return list(seen.values())


def _step_row(table: str, step: dict, effect: dict | None) -> list[str]:
    done = _sentence(steps.describe(step, effect))
    found = FOUND.get(step["op"], "Something to tidy")
    if effect is None:
        return [found, table, "", done, "This step did not run: the table stops before it."]
    before, after = effect.get("rows_before"), effect.get("rows_after")
    lost = {column: n for column, n in _dict(effect.get("lost")).items() if n}
    missed = effect.get("not_applied") or 0
    touched = ""
    says = f"The table keeps its {fmt_count(after)} {_plural(after, 'row')}." if isinstance(after, int) else ""
    if isinstance(before, int) and isinstance(after, int) and before != after:
        removed = before - after
        touched = fmt_count(abs(removed))
        share = f": {fmt_percent(removed / before)} removed" if before and removed > 0 else ""
        says = f"{fmt_count(before)} rows became {fmt_count(after)}{share}."
    if lost:
        cells = sum(lost.values())
        touched = touched or fmt_count(cells)
        listed = ", ".join(f"{column} ({fmt_count(n)})" for column, n in list(lost.items())[:4])
        says = f"{says} {fmt_count(cells)} filled {_plural(cells, 'cell')} could not be read and turned blank: {listed}.".strip()
    if missed:
        says = f"{says} {fmt_count(missed)} of these changes no longer {'finds its row' if missed == 1 else 'find their rows'}.".strip()
    return [found, table, touched, done, says]


def _data_page(case: Case, tables: list[dict], lane: Any) -> dict:
    body = []
    for node in tables:
        if node["kind"] != "source":
            try:
                counted = engine.node_status(case, node["id"]).get("rows")
            except UserError:
                counted = None
            says = f"The table has {fmt_count(counted)} {_plural(counted, 'row')}." if counted is not None else "This table could not be built."
            body.append([NODE_FOUND.get(node["kind"], "A table that had to be built"), node["name"], "", _sentence(nodes.describe(node, case.recipe, case.files)), says])
        enabled = [step for step in node.get("steps") or [] if step.get("enabled", True)]
        if not enabled:
            continue
        try:
            effects = engine.effects(case, node["id"], lane)
        except UserError:
            effects = {}
        body.extend(_step_row(node["name"], step, effects.get(step["id"])) for step in enabled)
    if not body:
        return _nothing("A3", "No clean-up steps behind the pinned charts.")
    return _page("A3", table=_table(["What I found", "Where", "Rows", "What I did", "Effect"], body))


def _largest(card: dict) -> dict | None:
    judged = [s for s in card.get("segments") or [] if (s.get("n") or 0) >= THIN_ROWS and _seg_gap(s) is not None]
    return max(judged, key=lambda s: abs(_seg_gap(s)), default=None)


def _seg_gap(segment: dict) -> float | None:
    gap = segment.get("gap")
    return _number(gap) if gap is not None else _number(_dict(segment.get("per_row")).get("gap"))


def _seg_levels(segment: dict) -> tuple[Any, Any]:
    per_row = segment.get("per_row")
    if isinstance(per_row, dict):
        return per_row.get("value"), per_row.get("rest_value")
    return segment.get("value"), segment.get("rest_value")


def _else_page(found: _Finding) -> dict:
    if found.whole is None:
        return _nothing("A4", found.problem)
    if found.counts_rows():
        return _nothing("A4", "The Driver chart counts rows: no rates or averages to compare.")
    driver_gap = None
    if found.request["path"] and found.here["here"].get("rest"):
        a, b = found.level(found.here["here"]), found.level(found.here["here"]["rest"])
        driver_gap = a - b if a is not None and b is not None else None
    on_path = found.path_columns()
    body = []
    for card in found.whole.get("dims") or []:
        top = _largest(card)
        label = _t(card.get("label")) or _t(_dict(card.get("dim")).get("col"))
        if top is None:
            body.append([label, "No value has 30 rows", "Too few rows in every value to judge a gap."])
            continue
        gap = _seg_gap(top)
        value, rest = _seg_levels(top)
        says = f"{_t(top.get('label'))}: {found.value_words(value)} vs {found.value_words(rest)} elsewhere ({found.gap_words(gap)})"
        noise = _dict(top.get("noise"))
        dim = _dict(card.get("dim"))
        named = _t(dim.get("col")).lower() in on_path
        if named and not dim.get("grain") and not dim.get("bins"):
            why = "Part of the story: the driver is one of its values."
        elif named and dim.get("grain") not in ("dow", "hour"):
            why = "Part of the story: the driver's gap has a start date."
        elif noise.get("label") in ("noise", "few"):
            why = _t(noise.get("text"))
        elif not top.get("eligible"):
            why = "Too small next to the overall level to matter."
        elif driver_gap is not None and abs(gap) < abs(driver_gap):
            why = f"A real gap, but smaller than the driver's {found.size_words(driver_gap)}."
        else:
            why = "It also stands out: name it as a risk or drill into it next."
        body.append([label, says, why])
    for skipped in found.whole.get("skipped") or []:
        if isinstance(skipped, dict) and _t(skipped.get("col")):
            body.append([_t(skipped["col"]), "Not broken down", _sentence(_t(skipped.get("text")))])
    if not body:
        return _nothing("A4", "No column to break the driver's number down by.")
    name = found.here["measure"]["name"]
    return _page("A4", kicker=f"{name}, every column Explore scored", table=_table(["What I checked", "Largest gap", "Why it is not the story"], body))


def _match_rate(case: Case, node: dict, lane: Any) -> str | None:
    """ "97.2% of the rows of "shipments" found a match in "carriers" (23,345 of 24,016)" for a join."""
    params, inputs = node.get("params") or {}, node.get("inputs") or []
    pairs = [({"name": p["left"]}, {"name": p["right"]}) for p in _list(params.get("on")) if isinstance(p, dict) and "left" in p and "right" in p]
    if len(inputs) != 2 or not pairs:
        return None
    left, right = (case.recipe["nodes"].get(nid) for nid in inputs)
    if left is None or right is None:
        return None
    key = ("deck_match", engine.hashes(case).get(node["id"]))
    memo = case.memo.setdefault("deck_joins", {})
    if key not in memo:
        try:
            with case.db(lane) as cur:
                tables = [engine.ensure(case, nid) for nid in inputs]
                on = nodes.join_condition(pairs, nodes.join_match(params))
                total = cur.execute(f"SELECT count(*) FROM {tables[0]}").fetchone()[0]
                matched = cur.execute(f"SELECT count(*) FROM {tables[0]} l SEMI JOIN {tables[1]} r ON {on}").fetchone()[0]
        except UserError:
            return None
        if len(memo) >= 64:
            memo.clear()
        memo[key] = (int(total), int(matched))
    total, matched = memo[key]
    if not total:
        return None
    share = "all" if matched == total else fmt_percent(matched / total)
    return f'{share} of the rows of "{left["name"]}" found a match in "{right["name"]}" ({fmt_count(matched)} of {fmt_count(total)})'


def _upstream(case: Case, nid: str) -> list[dict]:
    seen: dict[str, dict] = {}
    queue = [nid]
    while queue:
        node = case.recipe["nodes"].get(queue.pop())
        if node is not None and node["id"] not in seen:
            seen[node["id"]] = node
            queue.extend(node.get("inputs") or [])
    return list(seen.values())


def _defined_page(case: Case, charts: dict[str, dict], lane: Any) -> dict:
    body, told = [], set()
    for chart in charts.values():
        node, measure = _chart_node(case, chart), chart.get("measure")
        if node is None or not isinstance(measure, dict):
            continue
        where = chart.get("filter")
        key = orjson.dumps([node["id"], measure, where], option=orjson.OPT_SORT_KEYS, default=str)
        if key in told:
            continue
        told.add(key)
        try:
            columns = engine.columns(case, node["id"])
            try:
                model = measure_model(measure, columns, node["name"]).as_dict()
                name, words = model["name"], _sentence(model["words"])
            except UserError:
                name = measures.measure_sql(measure, columns, node["name"]).name
                words = _sentence(measures.measure_name(measure, 1))
        except UserError as exc:
            name, words = _t(measure.get("name")) or "A number", exc.sentence()
        source = re.sub(r"^sources?\s*:\s*", "", _t(chart.get("source")), flags=re.I).rstrip(".")
        if source:  # the chart's own line: table, rows and dates
            covers = source + (f". Only rows where {describe_filter(where)}" if where is not None else "")
        else:
            covers = f'"{node["name"]}"'
            if where is not None:
                covers += f", rows where {describe_filter(where)}"
            counted = _count_rows(case, node, where, lane)
            if counted is not None:
                covers += f": {fmt_count(counted)} {_plural(counted, 'row')}"
        joined = [_match_rate(case, up, lane) for up in _upstream(case, node["id"]) if up["kind"] == "join"]
        joined = [_sentence(j) for j in joined if j]
        body.append([name, words, covers if covers.endswith(".") else covers + ".", " ".join(joined) or "No join behind it."])
    if not body:
        return _nothing("A5", "No pinned chart yet.")
    return _page("A5", table=_table(["Number", "How it is worked out", "Rows it covers", "Joins behind it"], body))


def _more_page(case: Case, notes: dict, tables: list[dict], found: _Finding, lane: Any) -> dict:
    body = []
    questions = notes.get("questions")
    asked = questions.splitlines() if isinstance(questions, str) else [_t(q.get("text")) if isinstance(q, dict) else q for q in _list(questions)]
    for line in asked:
        line = _t(line).lstrip("-*• ").strip()
        if line:
            body.append(["Open question", line])
    stored = _dict(case.get_doc("ui").get("dismissed"))
    for node in tables:
        left = [cid for cid in _list(stored.get(node["id"])) if isinstance(cid, str)]
        if not left:
            continue
        try:
            known = {check["id"]: check for check in rows.table_checks(case, node["id"], lane)["checks"]}
        except UserError:
            continue
        for cid in left:
            if cid in known:
                check = known[cid]
                says = _t(check.get("says")) or _t(check.get("title"))
                body.append(["Left as it is", f'{node["name"]}: {says}'])
    if found.whole is not None:
        thin = []
        for card in found.whole.get("dims") or []:
            for segment in card.get("segments") or []:
                n = segment.get("n") or 0
                if 0 < n < THIN_ROWS:
                    thin.append((n, _t(segment.get("label")), _t(card.get("label")), _seg_levels(segment)[0]))
        thin.sort(key=lambda item: (-item[0], item[1]))
        for n, label, column, value in thin[:THIN_LISTED]:
            body.append(["Thin data", f"{label} ({column}) has only {fmt_count(n)} {_plural(n, 'row')}: its {found.value_words(value)} is not judged. More history would settle it."])
        if len(thin) > THIN_LISTED:
            more = len(thin) - THIN_LISTED
            body.append(["Thin data", f"{fmt_count(more)} more {_plural(more, 'value')} with under {THIN_ROWS} rows each were not judged."])
    if not body:
        return _nothing("A6", "No open questions, issues or thin segments.")
    return _page("A6", table=_table(["Kind", "What is still open"], body))


def _appendix_key(case: Case, deck: dict, charts_doc: dict, notes: dict) -> str:
    driver = _driver_slide(deck)
    parts = [
        engine.hashes(case),
        charts_doc,
        {key: notes.get(key) for key in ("assumptions", "questions")},
        case.get_doc("ui").get("dismissed"),
        _chart_ids(driver or {}),
        [s.get("sizing") for s in _slides(deck, "main")],
    ]
    return hashlib.sha1(orjson.dumps(parts, option=orjson.OPT_SORT_KEYS, default=str)).hexdigest()


def auto_appendix(case: Case, lane: Any = None) -> list[dict]:
    """The automatic appendix: six slides, ids A1..A6, in the slide shape of the deck document.
    A page that has nothing to show carries "empty": True and a "hint"; the others are numbered
    A1, A2, ... in "number", which is how they are exported. Remembered until the tables, the
    pinned charts, the Notes or the Driver slide's chart change."""
    with case.db(lane):  # the lane first: a newer request stops this one, whatever it is doing
        return _appendix(case, lane)


def _appendix(case: Case, lane: Any) -> list[dict]:
    deck, charts_doc, notes = get_deck(case), case.get_doc("charts"), case.get_doc("notes")
    key = _appendix_key(case, deck, charts_doc, notes)
    known = case.memo.get("deck_appendix")
    if known is not None and known[0] == key:
        return copy.deepcopy(known[1])
    charts = _chart_index(charts_doc)
    found = _Finding(case, _driver_chart(deck, charts), lane)
    tables = _lineage(case, charts)
    builders: list[tuple[str, Callable[[], dict]]] = [
        ("A1", lambda: _noise_page(found)),
        ("A2", lambda: _assumption_pages(case, notes, _size_request(deck, charts), lane)),
        ("A3", lambda: _data_page(case, tables, lane)),
        ("A4", lambda: _else_page(found)),
        ("A5", lambda: _defined_page(case, charts, lane)),
        ("A6", lambda: _more_page(case, notes, tables, found, lane)),
    ]
    pages, count = [], 0
    for page_id, build in builders:
        try:
            page = build()
        except UserError as exc:
            page = _nothing(page_id, exc.sentence())
        if not page["empty"]:
            count += 1
            page["number"] = f"A{count}"
        pages.append(page)
    _still_wanted(case, lane)
    case.memo["deck_appendix"] = (key, pages)
    return copy.deepcopy(pages)


# ------------------------------------------------------------------------------ readout check

_DIGIT = re.compile(r"\d")
_NUMBER_WORDS = re.compile(
    r"\b(half|twice|double[ds]?|triple[ds]?|quarter|third|one|two|three|four|five|six|seven|eight|nine|ten|dozen|hundred|thousand|million|billion)\b",
    re.I,
)
_LABEL_WORDS = re.compile(r"\b(by|per|vs\.?|versus)\b", re.I)
_WORD = re.compile(r"[^\s]+")


def _reads_like_a_label(title: str) -> bool:
    words = _WORD.findall(title)
    if len(words) < 5 or title.rstrip().endswith(":"):
        return True
    return len(words) <= 9 and not _DIGIT.search(title) and bool(_LABEL_WORDS.search(title))


def _fact_words(fact: Any) -> str:
    fact = _dict(fact)
    return _t(fact.get("text")) or _t(fact.get("value"))


def _changed_words(state: dict) -> str:
    """ "says 61%, now 58%" from the facts a headline was written from and the facts of today."""
    was = {_t(_dict(f).get("key")): _fact_words(f) for f in _list(state.get("was"))}
    pairs = []
    for fact in _list(state.get("now")):
        key, now = _t(_dict(fact).get("key")), _fact_words(fact)
        if key in was and was[key] and now and was[key] != now:
            pairs.append(f"says {was[key]}, now {now}")
    return "; ".join(pairs[:2])


def _thin_highlights(case: Case, chart: dict, lane: Any) -> list[tuple[str, int]]:
    """The highlighted segments of a chart that stand on fewer than 30 rows."""
    marked = [_t(h) for h in _list(chart.get("highlight")) or _list(_dict(chart.get("look")).get("highlight"))]
    marked = [h for h in marked if h]
    if not marked:
        return []

    def count() -> dict[str, int]:
        data = _chart_data(case, chart, lane)
        if data is not None and isinstance(data.get("rows"), list):
            return {_t(row.get("label")): int(row["n"]) for row in data["rows"] if isinstance(row, dict) and _number(row.get("n")) is not None}
        x = _dict(chart.get("x"))
        if x.get("grain") or x.get("bins"):
            return {}
        return {label: n for label, _, n in _measure_rows(case, chart, lane, marked) or []}

    counted = _remembered(case, "rows", chart, lane, count)
    return [(label, counted[label]) for label in marked if label in counted and counted[label] < THIN_ROWS]


def _check_items(case: Case, deck: dict, charts: dict[str, dict], status: dict[str, dict], notes: dict, lane: Any) -> list[dict]:
    items: list[dict] = []

    def add(level: str, slide: dict | None, kind: str, text: str) -> None:
        items.append({"level": level, "slide": _t(slide.get("id")) if slide else None, "kind": kind, "text": text})

    main = _slides(deck, "main")
    pages = {page.get("id"): page for page in pptx_export.deck_pages({"slides": main + _slides(deck, "appendix")}, charts) if page.get("part") == 1}
    for number, slide in enumerate(main, 1):
        name = _slide_name(slide, number)
        if not is_filled(slide):
            add("fix", slide, "empty", f"{name}: empty")
            continue
        title, role = _t(slide.get("title")), _t(slide.get("role")).lower()
        if not title:
            add("fix", slide, "headline_empty", f"{name}: no headline")
        else:
            if _reads_like_a_label(title):
                add("fix", slide, "headline_label", f"{name}: headline reads like a label")
            elif not _DIGIT.search(title) and not _NUMBER_WORDS.search(title):
                add("note" if role in ("plan", "risks") else "fix", slide, "headline_number", f"{name}: headline has no number")
            if len(title) > HEADLINE_MAX:
                add("fix", slide, "headline_long", f"{name}: headline {len(title)} characters, limit {HEADLINE_MAX}")
        bullets = _bullets(slide)
        if len(bullets) > BULLETS_MAX:
            add("fix", slide, "bullets", f"{name}: {len(bullets)} bullets, limit {BULLETS_MAX}")
        for side, what in (("left", "risks"), ("right", "next steps")):
            listed = _items(slide, side)
            if len(listed) > ITEMS_MAX:
                add("note", slide, "items", f"{name}: {len(listed)} {_t(_dict(slide.get(side)).get('head')).lower() or what}, limit {ITEMS_MAX}")
        shown = _chart_ids(slide)
        for cid in shown:
            chart, state = charts.get(cid), status.get(cid) or {}
            if chart is None:
                add("fix", slide, "chart_gone", f"{name}: chart no longer pinned")
                continue
            kind = state.get("status")
            told = _t(state.get("message")) or _sentence(_changed_words(state))
            if kind == "numbers_changed":
                add("fix", slide, "numbers_changed", f"{name}: chart numbers changed since pinned. {told}".strip())
            elif kind == "story_changed":
                add("fix", slide, "story_changed", f"{name}: chart story changed since pinned. {told}".strip())
            elif kind == "broken":
                add("fix", slide, "chart_broken", f"{name}: chart cannot be drawn. {_t(state.get('message'))}".strip())
            for label, n in _thin_highlights(case, chart, lane) if kind != "broken" else []:
                add("fix", slide, "thin_highlight", f"{name}: {label} stands on only {fmt_count(n)} {_plural(n, 'row')} (under {THIN_ROWS})")
        numbers = shown or _tiles(slide) or _table_rows(slide) or _t(_dict(slide.get("callout")).get("number"))
        if numbers and not _t(_dict(pages.get(slide.get("id"))).get("source")):
            add("note", slide, "source", f"{name}: numbers without a source line")
        for row in _plan_rows(slide):
            lacking = [word for key, word in (("owner", "owner"), ("when", "date"), ("kpi", "KPI")) if not row[key]]
            if lacking:
                what = f' ("{row["label"]}")' if row["label"] else ""
                listed = " or ".join([", ".join(lacking[:-1]), lacking[-1]] if len(lacking) > 1 else lacking)
                add("fix", slide, "plan_row", f"{name}: plan row {row['n']}{what} has no {listed}.")
    if len(main) > MAIN_SLIDES:
        add("note", None, "too_many", f"{len(main)} main slides, aim for {MAIN_SLIDES}")
    if not [a for a in _list(notes.get("assumptions")) if isinstance(a, dict) and _t(a.get("text"))]:
        add("note", None, "assumptions", "No assumptions listed in Notes")
    filled = [s for s in main if is_filled(s)] + [s for s in _slides(deck, "appendix") if is_filled(s)]
    names = {_t(slide.get("id")): _slide_name(slide, number) for number, slide in enumerate(main, 1)}
    for warning in pptx_export.check_fit({"slides": filled}, charts):
        slide = next((s for s in filled if _t(s.get("id")) == warning["slide"]), None)
        name, text = names.get(warning["slide"]) or f"Slide {warning['page']}", warning["text"]
        add("note", slide, "fit", f"{name}: {text[:1].lower()}{text[1:]}")  # two slides can both have a "big number 3"
    items.sort(key=lambda item: item["level"] != "fix")
    return items


def readout_check(case: Case, lane: Any = None) -> dict:
    """The readout check (SPEC 10): what to fix and what to look at before presenting."""
    with case.db(lane):
        deck, charts = get_deck(case), _chart_index(case.get_doc("charts"))
        used = {cid for slide in _slides(deck, "main") + _slides(deck, "appendix") for cid in _chart_ids(slide)}
        sourced = _with_sources(case, charts, lane, used)
        return {"items": _check_items(case, deck, sourced, chart_status(case, charts, lane), case.get_doc("notes"), lane)}


# ---------------------------------------------------------------------- pages, view and boxes


def _paged(slides: list[dict], charts: dict[str, dict]) -> list[dict]:
    """The slides as numbered pages, each with an "pid" of its own."""
    pages = pptx_export.deck_pages({"slides": slides}, charts)
    for page in pages:
        page["pid"] = _t(page.get("id")) if page.get("part", 1) == 1 else f"{_t(page.get('id'))}.{page['part']}"
    return pages


def _speaker_notes(slide: dict, notes: dict, numbers: dict[str, str | None]) -> Any:
    """The speaker notes a main slide is exported with: what the user wrote, then the blocks
    the user did not write (SAY, ASSUMPTIONS, IF ASKED) from what the app knows. NUMBERS, when
    the user wrote none, is added by the export from the slide's charts (what each measures and
    its source line). Notes kept as an object or a list are the user's own blocks: left alone."""
    if isinstance(slide.get("notes"), (dict, list)):
        return slide["notes"]
    own = slide.get("notes") if isinstance(slide.get("notes"), str) else ""
    if not is_filled(slide):
        return own.strip()
    heads = {m.group(1).upper().replace("_", " ") for m in re.finditer(r"(?im)^\s*(say|numbers|assumptions|if[ _]asked)\s*:?", own)}
    role = _t(slide.get("role")).lower()
    blocks: list[str] = []
    title = _t(slide.get("title"))
    if not own.strip() and title:
        blocks += ["SAY", _sentence(title)]
    if "ASSUMPTIONS" not in heads and role in ("size", "answer"):
        listed = [_t(a.get("text")) for a in _list(notes.get("assumptions")) if isinstance(a, dict) and _t(a.get("text"))][:5]
        if listed:
            blocks += ["ASSUMPTIONS", *listed]
    if "IF ASKED" not in heads:
        asks = {
            "answer": ("A5",),
            "driver": ("A1", "A4", "A3"),
            "size": ("A2",),
            "risks": ("A6",),
        }.get(role, ())
        lines = [f"{QUESTIONS[key]} → page {numbers[key]}" for key in asks if numbers.get(key)]
        if lines:
            blocks += ["IF ASKED", *lines]
    return "\n".join([own.strip(), *blocks]).strip()


def _slide_status(slide: dict, charts: dict[str, dict]) -> str:
    if not is_filled(slide):
        return "empty"
    return "backed" if any(cid in charts for cid in _chart_ids(slide)) else "drafted"


def view(case: Case, lane: Any = None) -> dict:
    """Everything the Deck view and present mode need in one call (SPEC 14)."""
    with case.db(lane):
        return _view(case, lane)


def _view(case: Case, lane: Any) -> dict:
    deck, charts = get_deck(case), _chart_index(case.get_doc("charts"))
    notes = case.get_doc("notes")
    appendix = _appendix(case, lane)
    status = chart_status(case, charts, lane)
    main, pinned = _slides(deck, "main"), _slides(deck, "appendix")
    used = {cid for slide in main + pinned for cid in _chart_ids(slide)}
    sourced = _with_sources(case, charts, lane, used)
    shown = [page for page in appendix if not page["empty"]]
    pages = _paged(main + shown + pinned, sourced)
    boxes = {page["pid"]: pptx_export.slide_boxes(page) for page in pages}
    for page in appendix:
        if page["empty"]:
            boxes[page["id"]] = pptx_export.slide_boxes(page)
    numbers = {page["id"]: page["number"] for page in appendix}
    return {
        "deck": deck,
        "appendix": appendix,
        "pages": [
            {"id": p["pid"], "slide": _t(p.get("id")), "group": "appendix" if _t(p.get("group")).lower() == "appendix" else "main",
             "number": p["number"], "label": p["page"], "part": p["part"], "parts": p["parts"], "source": p["source"]}
            for p in pages
        ],
        "boxes": boxes,
        "check": {"items": _check_items(case, deck, sourced, status, notes, lane)},
        "charts": status,
        "status": {_t(s.get("id")): _slide_status(s, charts) for s in main + pinned},
        "notes": {_t(s.get("id")): _speaker_notes(s, notes, numbers) for s in main},
    }  # fmt: skip


def boxes(case: Case, slide: Any) -> dict:
    """The boxes of a slide being edited, with what does not fit (SPEC 14). The slide is placed
    where the stored slide of the same id stands, so its page number and source line are the
    real ones; "part" picks the page of a long table."""
    if not isinstance(slide, dict):
        raise UserError("That slide cannot be read.", "Send the slide as it is in the deck document.")
    deck, charts = get_deck(case), _chart_index(case.get_doc("charts"))
    sid = _t(slide.get("id"))
    main, pinned = _slides(deck, "main"), _slides(deck, "appendix")
    remembered = case.memo.get("deck_appendix")
    shown = [page for page in remembered[1] if not page["empty"]] if remembered else []
    posted = {key: value for key, value in slide.items() if key not in ("page", "number", "parts")} | {"_posted": True}
    every = main + shown + pinned
    if sid and any(_t(s.get("id")) == sid for s in every):
        every = [posted if _t(s.get("id")) == sid else s for s in every]
    elif _t(slide.get("group")).lower() == "appendix":
        every = every + [posted]
    else:
        every = main + [posted] + shown + pinned
    used = set(_chart_ids(slide))
    pages = [p for p in _paged(every, _with_sources(case, charts, None, used)) if p.get("_posted")]
    try:
        part = max(1, min(int(slide.get("part") or 1), len(pages)))
    except (TypeError, ValueError):
        part = 1
    found = pptx_export.slide_boxes(pages[part - 1])
    warnings = [{"box": box["name"], "text": text} for box in found for text in box.get("warnings", ())]
    return {"boxes": found, "warnings": warnings, "parts": len(pages)}


def _typed_slides(case: Case) -> list[dict]:
    """The slides of the deck document in the order they are numbered. Nothing is written."""
    deck = case.get_doc("deck")
    return _slides(deck, "main") + _slides(deck, "appendix")


def _page_facts(page: dict) -> dict:
    return {"id": page["pid"], "slide": _t(page.get("id")), "number": page["number"], "label": page["page"]}


def plain_view(case: Case) -> dict:
    """The deck as it was typed: its pages and their boxes, with nothing the app wrote added."""
    pages = _paged(_typed_slides(case), {})
    return {
        "deck": case.get_doc("deck"),
        "pages": [_page_facts(page) for page in pages],
        "boxes": {page["pid"]: pptx_export.slide_boxes(page) for page in pages},
    }


def plain_boxes(case: Case, slide: Any) -> dict:
    """The boxes of a slide being edited, numbered as the stored slide of the same id (or as the
    next slide when there is none yet)."""
    if not isinstance(slide, dict):
        raise UserError("That slide cannot be read.", "Send the slide as it is in the deck document.")
    posted = {key: value for key, value in slide.items() if key not in ("page", "number", "part", "parts")} | {"_posted": True}
    every, sid = _typed_slides(case), _t(slide.get("id"))
    if any(_t(s.get("id")) == sid for s in every):
        every = [posted if _t(s.get("id")) == sid else s for s in every]
    else:
        every = every + [posted]
    found = pptx_export.slide_boxes(next(page for page in _paged(every, {}) if page.get("_posted")))
    return {"boxes": found, "warnings": [{"box": box["name"], "text": text} for box in found for text in box.get("warnings", ())]}


def plain_export(case: Case, images: Any, lane: Any = None, stamp: Any = None) -> Export:
    """The typed slides as a PowerPoint file: every slide that holds something, its charts as the
    posted pictures (a chart without one goes in as its table), its notes as typed."""
    pictures, _ = decode_images(images)
    with case.db(lane):
        charts = _chart_index(case.get_doc("charts"))
        slides: list[dict] = []
        used: set[str] = set()
        for slide in _typed_slides(case):
            if not is_filled(slide):
                continue
            shown = [cid for cid in _chart_ids(slide) if cid in charts]
            used.update(shown)
            slides.extend(_without_pictures(case, {**slide, "charts": shown}, charts, set(pictures), lane))
        return _built(case, case.name, slides, charts, pictures, sorted(cid for cid in used if cid not in pictures), stamp)


# ------------------------------------------------------------------------------------ export


def decode_images(images: Any) -> tuple[dict[str, bytes], list[str]]:
    """The posted chart pictures as PNG bytes by chart id, and the ids whose picture was refused
    (not a PNG data URL, not readable, or too large). A refused picture never stops an export."""
    if images is None:
        return {}, []
    if not isinstance(images, dict):
        raise UserError("The chart pictures cannot be read.", 'Send them as {"images": {chart id: "data:image/png;base64,..."}}.')
    if len(images) > MAX_IMAGES:
        raise UserError(f"That is {len(images):,} chart pictures; an export takes at most {MAX_IMAGES}.")
    good: dict[str, bytes] = {}
    refused: list[str] = []
    total = 0
    for cid, value in images.items():
        blob = None
        if isinstance(value, str) and len(value) <= MAX_IMAGE_BYTES * 4 // 3 + 64:
            head, comma, body = value.partition(",")
            if comma and re.fullmatch(r"data:image/png(;[\w=.-]+)*;base64", head.strip(), flags=re.I):
                try:
                    blob = base64.b64decode(body.strip(), validate=True)
                except (binascii.Error, ValueError):
                    blob = None
        if blob is None or not blob.startswith(PNG_SIGNATURE) or len(blob) > MAX_IMAGE_BYTES or total + len(blob) > MAX_IMAGES_BYTES:
            refused.append(str(cid))
            continue
        total += len(blob)
        good[str(cid)] = blob
    return good, refused


def _without_pictures(case: Case, slide: dict, charts: dict[str, dict], have: set[str], lane: Any) -> list[dict]:
    """A slide as it is exported when some of its chart pictures are missing: each such chart
    becomes its table on a slide of its own (the first one keeps the slide's headline, strip and
    notes when no picture is left on it). A chart whose numbers cannot be read stays where it
    is, as a plain panel that says so."""
    out, kept, extra = [], [], []
    for cid in _chart_ids(slide):
        table = None
        if cid not in have and cid in charts:
            try:
                table = chart_table(case, charts[cid], lane)
            except UserError:
                table = None
        if table is None:
            kept.append(cid)
        else:
            extra.append((cid, table))
    if not extra:
        return [slide]
    if kept:
        out.append({**slide, "charts": kept})
    for i, (cid, table) in enumerate(extra):
        chart = charts[cid]
        page = {**slide, "layout": "table", "charts": [], "table": table, "bullets": [], "tiles": [], "plan": []}
        callout = _dict(slide.get("callout"))
        takeaway = _t(slide.get("strip")) or " ".join(t for t in (_t(callout.get("number")), _t(callout.get("text"))) if t)
        if out or i:  # a further slide: the chart's own headline, no second copy of the notes
            page.update(id=f"{_t(slide.get('id'))}-{cid}", title=_t(chart.get("headline")) or _t(chart.get("title")) or _t(slide.get("title")), notes="", strip="")
        else:
            page.update(strip=takeaway)
        source = _t(chart.get("source"))
        if _t(slide.get("source")).lower() in ("", "auto") and source:
            page["source"] = source if source.lower().startswith("source") else f"Source: {source}"
        out.append(page)
    return out


def export_pptx(case: Case, images: Any, lane: Any = None, stamp: Any = None) -> Export:
    """The deck as a PowerPoint file: the filled main slides, the automatic appendix pages that
    have something to show, then the appendix slides the user pinned. Built and reopened by
    pptx_export.build_pptx; named "<case name>_<yyyymmdd_hhmm>.pptx" (`stamp` is the browser's
    own "yyyymmdd_hhmm"; the server's clock when it is left out)."""
    pictures, _ = decode_images(images)
    with case.db(lane):
        return _export(case, pictures, lane, stamp)


def _export(case: Case, pictures: dict[str, bytes], lane: Any, stamp: Any) -> Export:
    deck, charts = get_deck(case), _chart_index(case.get_doc("charts"))
    notes = case.get_doc("notes")
    try:
        appendix = _appendix(case, lane)
    except UserError as exc:  # the appendix is a bonus: without it the deck still goes out
        log.warning("deck export without the automatic appendix: %s", exc)
        appendix = []
    main = [s for s in _slides(deck, "main") if is_filled(s)]
    pinned = [s for s in _slides(deck, "appendix") if is_filled(s)]
    used = {cid for slide in main + pinned for cid in _chart_ids(slide)}
    sourced = _with_sources(case, charts, lane, used)
    numbers = {page["id"]: page["number"] for page in appendix}
    slides: list[dict] = []
    for slide in main:
        slide = {**slide, "notes": _speaker_notes(slide, notes, numbers), "charts": [cid for cid in _chart_ids(slide) if cid in charts]}
        slides.extend(_without_pictures(case, slide, sourced, set(pictures), lane))
    slides.extend(page for page in appendix if not page["empty"])
    for slide in pinned:
        slide = {**slide, "charts": [cid for cid in _chart_ids(slide) if cid in charts]}
        slides.extend(_without_pictures(case, slide, sourced, set(pictures), lane))
    missing = sorted(cid for cid in used if cid in charts and cid not in pictures)
    return _built(case, _t(deck.get("title")) or case.name, slides, sourced, pictures, missing, stamp)


def _built(case: Case, title: str, slides: list[dict], charts: dict[str, dict], pictures: dict[str, bytes], missing: list[str], stamp: Any) -> Export:
    """The slides as the finished file, named after the case and `stamp` (the browser's clock)."""
    when = datetime.datetime.now()
    if isinstance(stamp, str) and re.fullmatch(r"\d{8}_\d{4}", stamp):
        try:
            when = datetime.datetime.strptime(stamp, "%Y%m%d_%H%M")
        except ValueError:
            pass
    try:
        data = pptx_export.build_pptx(
            {"title": title, "slides": slides}, charts, pictures, case_name=case.name, when=when
        )
    except pptx_export.ExportError as exc:
        raise UserError(str(exc), status=500, code="export_failed") from None
    return Export(pptx_export.export_filename(case.name, when), data, missing)

