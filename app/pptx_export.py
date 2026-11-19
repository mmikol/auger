"""The deck document as a PowerPoint file.

A slide is a list of boxes in inches. ``slide_boxes`` works that list out and is the only
place layout is decided: ``build_pptx`` draws exactly those boxes, and the browser's slide
editor and present mode are handed the same boxes, so screen, PDF and PowerPoint agree.

Public API (this list is exact; nothing else is meant to be called from outside):

    build_pptx(deck: dict, charts: dict[str, dict], images: dict[str, bytes], *, case_name: str,
               when: datetime.datetime, author: str = "Auger") -> bytes
        The finished .pptx file. deck is the deck document of SPEC 10, {"title", "slides": [...]},
        with main and appendix slides in the one list (appendix slides have group "appendix");
        main slides are numbered 1..n, appendix slides A1.., whatever order they arrive in.
        charts: chart specs by id (the charts document {"charts": [...]} or a list of specs
        works too); only "headline" (else "title"), "subtitle" and "source" are read. images:
        PNG bytes by chart id (a "data:image/png;base64,..." string works too). Never raises on
        missing, empty or odd content. Raises ExportError only when the written file does not
        open again. Returns nothing but the bytes; what did not fit is check_fit's job.
    slide_boxes(slide: dict) -> list[dict]
        One slide as boxes in inches, in drawing order: [{"kind", "name", "field", "x", "y",
        "w", "h", "empty", ...}], kind one of kicker, title, rule, chart, callout, bullets,
        tile, math, table, strip, source, page, subhead, column. Every key is listed in the
        function's own docstring. Give it a page from deck_pages so that the page label, the
        finished source line and the right part of a long table are in it.
    check_fit(deck: dict, charts: dict) -> list[dict]
        What is too long for its space: [{"slide": slide id, "box": kind, "text": one plain
        sentence, "page": page label, "name": box name}], [] when everything fits.
    deck_pages(deck: dict, charts: dict | None = None) -> list[dict]
        The pages that get exported, in order: each slide copied with "number" ("3", "A2"),
        "page" (the printed label, "A3 (2 of 3)" on continuation pages), "part", "parts" and
        "source" (the finished source line) filled in. A long table gives several pages.
    export_filename(case_name: str, when: datetime.datetime) -> str
        "<case name>_<yyyymmdd_hhmm>.pptx" with characters a file name cannot hold replaced.
    ExportError(Exception)      the file was written but did not open again
    LAYOUTS                     ("numbers", "chart", "two_charts", "table", "plan", "two_columns")
    PLAIN_LAYOUTS               ("chart_only", "chart_text", "text"): a title with one chart, with a chart
                                and text beside it, or with text alone. Each chart has a heading of its own
                                ("subheads"). A slide with "plain": true has its notes written out as typed.

How text is made to fit (docs/design/deck-and-story.md 2.7): no font file is consulted and
PowerPoint's shrink-on-overflow is not used. Every text has a fixed box; its width is
measured with Arial's own letter widths (carried below as plain numbers), the box is
treated as 10% narrower than it is, and a line is budgeted at 1.2 x the font size. Text that
does not fit steps down through the sizes its style allows, and only then is cut with an
ellipsis. Either way ``check_fit`` reports it.

Everything this module reads from the document is cleaned first, so a missing key, a number
where text was expected or an empty slide never stops an export.
"""
from __future__ import annotations

import base64
import binascii
import datetime
import io
import math
import re
import unicodedata

from lxml import etree
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.constants import RELATIONSHIP_TYPE as RT
from pptx.oxml.ns import qn
from pptx.text.text import Font
from pptx.util import Emu, Pt

__all__ = ["build_pptx", "slide_boxes", "check_fit", "deck_pages", "export_filename", "ExportError", "LAYOUTS", "PLAIN_LAYOUTS"]


class ExportError(Exception):
    """The file was written but could not be opened again, so it must not be handed over."""


# ------------------------------------------------------------------------------ constants

SLIDE_W, SLIDE_H = 13.333, 7.5                    # inches
SLIDE_W_EMU, SLIDE_H_EMU = 12192000, 6858000      # Inches(13.333) would give 12191695
EMU_PER_INCH = 914400
FONT = "Arial"
LINE = 1.2        # one line of text is budgeted at 1.2 x its font size
SLACK = 0.10      # a box is treated as this much narrower than it is

INK, GRAY, HAIRLINE, FILL, ACCENT, WHITE = "#1A1A1A", "#5F6672", "#D9DCE1", "#F2F4F7", "#2A78D6", "#FFFFFF"

LAYOUTS = ("numbers", "chart", "two_charts", "table", "plan", "two_columns")
PLAIN_LAYOUTS = ("chart_only", "chart_text", "text")
_ROLE_LAYOUT = {"answer": "numbers", "driver": "chart", "size": "numbers", "plan": "plan",
                "risks": "two_columns"}

# Geometry in inches (x, y, w, h), from the design document section 2.3.
_KICKER = (0.6, 0.20, 12.13, 0.22)
_TITLE = (0.6, 0.45, 12.13, 1.05)
_RULE = (0.6, 1.58, 12.13)
_SOURCE = (0.6, 6.85, 11.2, 0.30)
_PAGE = (12.13, 6.85, 0.6, 0.30)
_STRIP = (0.6, 5.95, 12.13, 0.65)
_BODY = (0.6, 1.80, 12.13)
_HALF_X, _HALF_W = (0.6, 6.82), 5.92
_TILE_X, _TILE_W, _TILE_H = (0.6, 4.74, 8.88), 3.84, 2.10
_CHART_WIDE = (0.6, 1.80, 8.0, 4.80)
_CALLOUT = (8.9, 1.80, 3.83, 1.50)
_SIDE_BULLETS = (8.9, 3.55, 3.83, 3.05)
_MATH = (0.6, 4.05, 12.13, 0.40)
_WIDE_BULLETS = (0.6, 4.60, 12.13, 2.00)
_SUBHEAD_H, _UNDER_SUBHEAD = 0.35, 2.20
_PLAIN_BOTTOM = 6.65
_TABLE_H, _TABLE_H_APPENDIX = 4.00, 4.80
_HEADER_H = 0.40
_PLAN_W = (0.45, 4.90, 2.10, 1.50, 3.18)
_PLAN_HEAD = ("#", "Action", "Owner", "When", "KPI")
_PLAN_ROW_H = {1: 1.20, 2: 1.20, 3: 1.20, 4: 0.90, 5: 0.72, 6: 0.60}
_PLAN_PAD = 0.10

_BULLET, _BULLET_INDENT, _BULLET_GAP_PT = "\u2022", 0.22, 6
_ITEM_GAP_PT, _ITEM_LINE_GAP_PT = 10, 2
_STRIP_PAD = 0.20
_CALLOUT_BAR = 0.06
_CELL_GAP = 0.20          # blank space to the right of a table column. The last column is drawn
#                           without it but budgeted with it: some viewers (macOS Quick Look) ignore
#                           cell margins and pad every cell themselves.
_CELL_BOTTOM = 0.03
_ROW_MIN = 0.45
_MAX_COLS = 8
_MAX_CELL_LINES = 4

# Type: (sizes to try in order, how many of them are the design's own, bold, colour).
# Sizes past the design's own are a rescue for long text and are reported by check_fit.
_T_KICKER = ((10,), 1, False, GRAY)
_T_TITLE = ((28, 24), 2, True, INK)
_T_SUBHEAD = ((14, 12), 1, True, INK)
_T_COLUMN_HEAD = ((16, 14), 1, True, INK)
_T_TILE_LABEL = ((14, 12), 1, False, GRAY)
_T_TILE_NUMBER = ((54, 44, 36, 30, 24, 20), 2, True, INK)
_T_TILE_BASIS = ((12,), 1, False, GRAY)
_T_CALLOUT_NUMBER = ((40, 32, 26, 20), 1, True, ACCENT)
_T_CALLOUT_TEXT = ((14, 12), 1, False, INK)
_T_MATH = ((16, 14, 12), 1, False, INK)
_T_STRIP = ((14, 12), 1, True, INK)
_T_FOOT = ((10,), 1, False, GRAY)
_SIDE_BULLET_SIZES = (16, 14)
_WIDE_BULLET_SIZES = (18, 16, 14)
_ITEM_SIZES = (14, 12)
_TABLE_SIZES = (14, 12)
_APPENDIX_TABLE_SIZES = (12, 11)
_NOTES_PT = 12


def _msg_cut(label: str, plural: bool = False) -> str:
    return (f"{label} {'are' if plural else 'is'} too long for {'their' if plural else 'its'} space, so the "
            f"end is cut off in PowerPoint. Shorten {'them' if plural else 'it'}.")


def _msg_small(label: str, plural: bool = False) -> str:
    return (f"{label} {'are' if plural else 'is'} long, so {'they are' if plural else 'it is'} shown in "
            f"smaller type to fit. Shorten {'them' if plural else 'it'} to keep the usual size.")


# -------------------------------------------------------------- reading the document safely

_BAD = re.compile("[\x00-\x08\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufeff\ufffe\uffff]")
_GAPS = re.compile("[ \t\r\n\x0b\x0c\u2028\u2029]+")


def _s(value) -> str:
    """Any document value as one clean line of text ('' for nothing or for a non-text value)."""
    if value is None or isinstance(value, (bool, dict, list, tuple, set, bytes, bytearray)):
        return ""
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return ""
        text = str(value)
        value = text[:-2] if text.endswith(".0") else text
    try:
        text = str(value)
    except Exception:                                  # a whole number too long for Python to write out
        return ""
    return _GAPS.sub(" ", _BAD.sub("", text)).strip()


def _list(value) -> list:
    if isinstance(value, (list, tuple)):
        return list(value)
    return [] if value is None or value == "" or isinstance(value, dict) else [value]


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _first(d: dict, *keys) -> str:
    for key in keys:
        text = _s(d.get(key))
        if text:
            return text
    return ""


def _int(value, default: int) -> int:
    try:
        return int(value) if not isinstance(value, bool) else default
    except (TypeError, ValueError, OverflowError):
        return default


def _norm(slide) -> dict:
    """One slide of the deck document with every field present, typed and cleaned."""
    s = _dict(slide)
    role = _s(s.get("role")).lower()

    tiles = []
    for t in _list(s.get("tiles")):
        t = t if isinstance(t, dict) else {"value": t}
        tiles.append({"label": _s(t.get("label")), "value": _first(t, "value", "number"),
                      "basis": _s(t.get("basis"))})

    raw_bullets = s.get("bullets")
    if isinstance(raw_bullets, str):
        raw_bullets = raw_bullets.splitlines()
    bullets = []
    for b in _list(raw_bullets):
        text = _first(b, "text", "bold") if isinstance(b, dict) else _s(b)
        if text:
            bullets.append(text)

    callout = s.get("callout")
    callout = callout if isinstance(callout, dict) else {"text": callout}
    callout = {"number": _first(callout, "number", "value"), "text": _s(callout.get("text"))}

    charts = []
    for c in _list(s.get("charts")):
        charts.append(_s(c.get("id")) if isinstance(c, dict) else _s(c))

    plan = []
    for r in _list(s.get("plan")):
        if isinstance(r, (list, tuple)):
            r = dict(zip(("action", "owner", "when", "kpi"), r))
        elif not isinstance(r, dict):
            r = {"action": r}
        row = [_s(r.get("action")), _s(r.get("owner")), _s(r.get("when")), _s(r.get("kpi"))]
        if any(row):
            plan.append(row)

    columns = []
    for side in ("left", "right"):
        col = _dict(s.get(side))
        items = []
        for it in _list(col.get("items")):
            it = it if isinstance(it, dict) else {"text": it}
            item = {"bold": _s(it.get("bold")), "text": _s(it.get("text"))}
            if item["bold"] or item["text"]:
                items.append(item)
        columns.append({"head": _s(col.get("head")), "items": items})

    raw_table = s.get("table")
    raw_table = raw_table if isinstance(raw_table, dict) else {"rows": raw_table}
    heads = []
    for c in _list(raw_table.get("columns")):
        heads.append(_first(c, "label", "name", "title", "text", "id") if isinstance(c, dict) else _s(c))
    keys = [_s(c.get("id")) or _s(c.get("name")) if isinstance(c, dict) else _s(c)
            for c in _list(raw_table.get("columns"))]
    rows = []
    for r in _list(raw_table.get("rows")):
        if isinstance(r, dict):
            cells = [_s(r.get(k)) for k in keys] if keys else [_s(v) for v in r.values()]
        else:
            cells = [_s(v) for v in _list(r)] if isinstance(r, (list, tuple)) else [_s(r)]
        if any(cells):
            rows.append(cells)
    width = max([len(heads)] + [len(r) for r in rows]) if (heads or rows) else 0
    heads = (heads + [""] * width)[:width]
    rows = [(r + [""] * width)[:width] for r in rows]

    layout = _s(s.get("layout")).lower().replace("-", "_").replace(" ", "_")
    if layout not in LAYOUTS + PLAIN_LAYOUTS:
        layout = _ROLE_LAYOUT.get(role, "")
    if not layout:
        filled = [c for c in charts if c]
        layout = ("plan" if plan else "table" if rows else "two_charts" if len(filled) > 1
                  else "chart" if filled else
                  "two_columns" if any(c["items"] or c["head"] for c in columns) else "numbers")

    source = _s(s.get("source")) if "source" in s else "auto"
    part = max(1, _int(s.get("part"), 1))
    return {
        "id": _s(s.get("id")), "group": "appendix" if _s(s.get("group")).lower() == "appendix" else "main",
        "role": role, "layout": layout, "kicker": _s(s.get("kicker")), "title": _s(s.get("title")),
        "tiles": tiles, "math": _s(s.get("math")), "bullets": bullets, "callout": callout,
        "charts": charts, "subheads": [_s(v) for v in _list(s.get("subheads"))], "strip": _s(s.get("strip")),
        "plan": plan, "columns": columns, "table": {"columns": heads, "rows": rows},
        "source": source, "notes": s.get("notes"), "plain": s.get("plain") is True, "page": _s(s.get("page")),
        "part": part, "parts": max(part, _int(s.get("parts"), 1)),
    }


# --------------------------------------------------------------------------- measuring text

# Arial's letter widths in thousandths of the font size, regular and bold, for the characters
# 0x20-0x7E and 0xA0-0xFF and for the signs slides tend to use. (The plain-letter part is the
# long-published Helvetica set, which Arial matches.) Anything else falls back to a rule.
_W_ASCII = (
    "278 278 355 556 556 889 667 191 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 "
    "556 278 278 584 584 584 556 1015 667 667 722 722 667 611 778 722 278 500 667 556 833 722 778 667 778 "
    "722 667 611 722 667 944 667 667 611 278 278 278 469 556 333 556 556 500 556 556 278 556 556 222 222 "
    "500 222 833 556 556 556 556 333 500 278 556 500 722 500 500 500 334 260 334 584",
    "278 333 474 556 556 889 722 238 333 333 389 584 278 333 278 278 556 556 556 556 556 556 556 556 556 "
    "556 333 333 584 584 584 611 975 722 722 722 722 667 611 778 722 278 556 722 611 833 722 778 667 778 "
    "722 667 611 722 667 944 667 667 611 333 278 333 584 556 333 556 611 556 611 556 333 611 611 278 278 "
    "556 278 889 611 611 611 611 389 556 333 611 556 778 556 556 500 389 280 389 584",
)
_W_LATIN1 = (
    "278 333 556 556 556 556 260 556 333 737 370 556 584 333 737 552 400 549 333 333 333 576 537 333 333 "
    "333 365 556 834 834 834 611 667 667 667 667 667 667 1000 722 667 667 667 667 278 278 278 278 722 722 "
    "778 778 778 778 778 584 778 722 722 722 722 667 667 611 556 556 556 556 556 556 889 500 556 556 556 "
    "556 278 278 278 278 556 556 556 556 556 556 556 549 611 556 556 556 556 500 556 500",
    "278 333 556 556 556 556 280 556 333 737 370 556 584 333 737 552 400 549 333 333 333 576 556 333 333 "
    "333 365 556 834 834 834 611 722 722 722 722 722 722 1000 722 667 667 667 667 278 278 278 278 722 722 "
    "778 778 778 778 778 584 778 722 722 722 722 667 667 611 556 556 556 556 556 556 889 556 556 556 556 "
    "556 278 278 278 278 611 611 611 611 611 611 611 549 611 611 611 611 611 556 611 556",
)
_W_SIGNS = {
    "\u0131": (278, 278), "\u0141": (556, 611), "\u0142": (222, 278), "\u0152": (1000, 1000),
    "\u0153": (944, 944), "\u0192": (556, 556), "\u2012": (556, 556), "\u2013": (556, 556),
    "\u2014": (1000, 1000), "\u2015": (1000, 1000), "\u2018": (222, 278), "\u2019": (222, 278),
    "\u201a": (222, 278), "\u201c": (333, 500), "\u201d": (333, 500), "\u201e": (333, 500),
    "\u2020": (556, 556), "\u2021": (556, 556), "\u2022": (350, 350), "\u2026": (1000, 1000),
    "\u2030": (1000, 1000), "\u2032": (188, 240), "\u2033": (354, 479), "\u2039": (333, 333),
    "\u203a": (333, 333), "\u2044": (167, 167), "\u20ac": (556, 556), "\u2116": (1073, 1115),
    "\u2122": (1000, 1000), "\u2190": (1000, 1000), "\u2191": (500, 500), "\u2192": (1000, 1000),
    "\u2193": (500, 500), "\u2194": (1000, 1000), "\u2195": (500, 500), "\u2202": (494, 494),
    "\u2206": (612, 612), "\u220f": (823, 823), "\u2211": (713, 713), "\u2212": (584, 584),
    "\u2215": (167, 167), "\u2219": (278, 278), "\u221a": (549, 549), "\u221e": (713, 713),
    "\u2248": (549, 549), "\u2260": (549, 549), "\u2261": (583, 583), "\u2264": (549, 549),
    "\u2265": (549, 549), "\u25a0": (604, 604), "\u25a1": (604, 604), "\u25aa": (354, 354),
    "\u25b2": (990, 990), "\u25ba": (990, 990), "\u25bc": (990, 990), "\u25c4": (990, 990),
    "\u25cb": (604, 604), "\u25cf": (604, 604), "\u2002": (500, 500), "\u2003": (1000, 1000),
    "\u2009": (200, 200), "\u200a": (83, 83),
}


def _width_tables() -> tuple[dict, dict]:
    regular, bold = {}, {}
    for start, (r, b) in ((0x20, _W_ASCII), (0xA0, _W_LATIN1)):
        for i, (wr, wb) in enumerate(zip(r.split(), b.split())):
            regular[chr(start + i)], bold[chr(start + i)] = int(wr), int(wb)
    for ch, (wr, wb) in _W_SIGNS.items():
        regular[ch], bold[ch] = wr, wb
    return regular, bold


_REGULAR, _BOLD = _width_tables()


def _odd_char(ch: str, bold: bool) -> int:
    """Width of a character Arial's table does not list; erring on the wide side."""
    table = _BOLD if bold else _REGULAR
    category = unicodedata.category(ch)
    if category in ("Mn", "Me", "Cf"):                 # accents and joiners take no room
        width = 0
    elif category == "Zs":
        width = table[" "]
    else:
        plain = unicodedata.normalize("NFD", ch)[0]    # an accented letter is as wide as its letter
        if plain != ch and plain in table:
            width = table[plain]
        elif ord(ch) >= 0x1F000:                       # picture characters
            width = 1250
        elif unicodedata.east_asian_width(ch) in ("W", "F") or category == "So":
            width = 1000
        else:
            width = 750 if bold else 720
    table[ch] = width
    return width


def _units(text: str, bold: bool) -> int:
    table = _BOLD if bold else _REGULAR
    total = 0
    for ch in text:
        width = table.get(ch)
        total += _odd_char(ch, bold) if width is None else width
    return total


def _text_w(text: str, pt: float, bold: bool) -> float:
    """Width of one unbroken line in inches."""
    return _units(text, bold) * pt / 72000.0


def _wrap(text: str, width: float, pt: float, bold: bool) -> list[str]:
    """The lines PowerPoint will break this text into, in a box 10% narrower than `width`."""
    limit = max(width, 0.0) * (1.0 - SLACK) * 72000.0 / pt
    space = _units(" ", bold)
    lines, current, used = [], "", 0
    for word in text.split(" "):
        if not word:
            continue
        size = _units(word, bold)
        if current and used + space + size <= limit:
            current, used = current + " " + word, used + space + size
            continue
        if current:
            lines.append(current)
            current, used = "", 0
        if size > limit and len(word) > 1:             # a word longer than a line is broken inside
            start, run = 0, 0                          # (one pass, so a pasted 50,000-letter string is quick)
            for i, ch in enumerate(word):
                step = _units(ch, bold)
                if i > start and run + step > limit:
                    lines.append(word[start:i])
                    start, run = i, 0
                run += step
            word, size = word[start:], run
        current, used = word, size
    if current:
        lines.append(current)
    return lines


def _clip(text: str, width: float, pt: float, bold: bool, max_lines: int) -> str:
    """The longest start of `text` that fits in `max_lines` with an ellipsis after it."""
    if max_lines < 1:
        return ""
    lines = _wrap(text, width, pt, bold)
    if len(lines) <= max_lines:
        return text
    trim = " ,;:.-\u2013\u2014\u00b7(/"
    low, high = 0, len(text)
    if "  " not in text:      # what is kept ends in the first word that did not fit, at the latest
        high = min(high, sum(len(line) + 1 for line in lines[:max_lines + 1]))
    while low < high:
        mid = (low + high + 1) // 2
        if len(_wrap(text[:mid].rstrip(trim) + "\u2026", width, pt, bold)) <= max_lines:
            low = mid
        else:
            high = mid - 1
    cut = text[:low]
    gap = cut.rfind(" ")
    if low < len(text) and text[low] != " " and gap >= max(1, low - 18, int(low * 0.7)):
        whole = cut[:gap].rstrip(trim) + "\u2026"       # end on a whole word when one is close
        # ... unless that word with the ellipsis on it is wider than a line and would break in two
        if len(_wrap(whole, width, pt, bold)) <= max_lines:
            return whole
    return cut.rstrip(trim) + "\u2026"


def _max_lines(height: float, pt: float) -> int:
    return max(1, int(height * 72.0 / (pt * LINE) + 1e-6))


def _fit(text: str, width: float, height: float, sizes, own: int, bold: bool, lines: int | None = None):
    """(text as drawn, font size, 'ok' | 'small' | 'cut') for one text in one box."""
    for i, pt in enumerate(sizes):
        if len(_wrap(text, width, pt, bold)) <= (lines or _max_lines(height, pt)):
            return text, pt, "ok" if i < own else "small"
    pt = sizes[-1]
    return _clip(text, width, pt, bold, lines or _max_lines(height, pt)), pt, "cut"


# ----------------------------------------------------------------------------------- boxes

def _r(value: float) -> float:
    return round(float(value), 4)


def _box(kind: str, name: str, field: str, rect, empty: bool) -> dict:
    x, y, w, h = rect
    return {"kind": kind, "name": name, "field": field, "x": _r(x), "y": _r(y), "w": _r(w), "h": _r(h),
            "empty": bool(empty)}


def _para(text: str, pt: float, bold: bool, color: str, **more) -> dict:
    return {"text": text, "font_pt": pt, "bold": bold, "color": color, **more}


def _set_text(box: dict, paras: list[dict], align: str = "left") -> dict:
    first = paras[0] if paras else {}
    box.update(text="\n".join(p["text"] for p in paras), font_pt=first.get("font_pt"),
               bold=bool(first.get("bold", False)), color=first.get("color", INK), align=align, paras=paras)
    return box


def _warn(box: dict, message: str) -> None:
    box.setdefault("warnings", []).append(message)


def _text_box(kind, name, field, rect, text, style, label, align="left", lines=None, owner=None) -> dict:
    """A box holding one text in one style. `owner` is the box that collects the warnings."""
    sizes, own, bold, color = style
    box = _box(kind, name, field, rect, not text)
    if not text:
        return _set_text(box, [], align) | {"font_pt": sizes[0], "bold": bold, "color": color}
    drawn, pt, state = _fit(text, rect[2], rect[3], sizes, own, bold, lines)
    _set_text(box, [_para(drawn, pt, bold, color)], align)
    if state == "cut":
        box["full"] = text
    if state != "ok":
        _warn(owner if owner is not None else box, (_msg_cut if state == "cut" else _msg_small)(label))
    return box


def _rule(name: str, x: float, y: float, w: float) -> dict:
    return _box("rule", name, "", (x, y, w, 0.0), False) | {"color": HAIRLINE, "weight_pt": 0.75}


def _flow_height(paras: list[dict], width: float) -> tuple[float, list[int]]:
    total, counts = 0.0, []
    for i, p in enumerate(paras):
        n = len(_wrap(p["text"], width - p.get("indent", 0.0), p["font_pt"], p["bold"]))
        counts.append(n)
        total += n * LINE * p["font_pt"] + (p.get("space_before_pt", 0) if i else 0)
    return total / 72.0, counts


def _flow_box(kind, name, field, rect, build, steps: int, label: str, keep: int) -> dict:
    """A box whose paragraphs follow one another (bullets, a column of items).

    `build(step)` gives the paragraphs at size step 0 (the design's), 1, ... Smaller steps are
    tried before anything is cut. Cutting first drops paragraphs past the first `keep` (the
    three bullets or items the layout is meant for), then shortens the longest paragraph a
    line at a time, and only then drops more from the end.
    """
    x, y, w, h = rect
    paras = build(0)
    box = _box(kind, name, field, rect, not paras)
    if not paras:
        return _set_text(box, [])
    for step in range(steps):
        paras = build(step)
        height, counts = _flow_height(paras, w)
        if height <= h + 1e-6:
            if step:
                _warn(box, _msg_small(label, True))
            return _set_text(box, paras)
    limits, dropped = list(counts), 0
    while paras:
        height = sum(n * LINE * p["font_pt"] + (p.get("space_before_pt", 0) if i else 0)
                     for i, (n, p) in enumerate(zip(limits, paras))) / 72.0
        if height <= h + 1e-6:
            break
        longest = max(range(len(limits)), key=lambda i: (limits[i], i))
        if len(paras) <= keep and limits[longest] > 1:
            limits[longest] -= 1
        else:
            paras, limits, counts, dropped = paras[:-1], limits[:-1], counts[:-1], dropped + 1
    full = "\n".join(p["text"] for p in build(steps - 1))
    for p, limit, n in zip(paras, limits, counts):
        if limit < n:
            p["text"] = _clip(p["text"], w - p.get("indent", 0.0), p["font_pt"], p["bold"], limit)
    _set_text(box, paras)
    box["full"] = full
    box["empty"] = not paras
    if dropped:
        _warn(box, f"{label} do not all fit: {'the last one is' if dropped == 1 else f'the last {dropped} are'} "
                   "left out of the PowerPoint file. Shorten or remove some.")
    if any(limit < n for limit, n in zip(limits, counts)):
        _warn(box, _msg_cut(label, True))
    return box


def _bullets_box(rect, items: list[str], sizes) -> dict:
    def build(step: int) -> list[dict]:
        pt = sizes[step]
        return [_para(t, pt, False, INK, bullet=_BULLET, indent=_BULLET_INDENT,
                      space_before_pt=_BULLET_GAP_PT if i else 0) for i, t in enumerate(items)]
    return _flow_box("bullets", "bullets", "bullets", rect, build, len(sizes), "The bullets", keep=3)


def _column_box(i: int, rect, items: list[dict]) -> dict:
    side = ("left", "right")[i]

    def build(step: int) -> list[dict]:
        pt, out = _ITEM_SIZES[step], []
        for item in items:
            gap = _ITEM_GAP_PT if out else 0
            if item["bold"]:
                out.append(_para(item["bold"], pt, True, INK, space_before_pt=gap))
                gap = _ITEM_LINE_GAP_PT
            if item["text"]:
                out.append(_para(item["text"], pt, False, INK, space_before_pt=gap))
        return out
    return _flow_box("column", f"column {i + 1}", f"{side}.items", rect, build, len(_ITEM_SIZES),
                     f"The items in the {side} column",
                     keep=sum(bool(it["bold"]) + bool(it["text"]) for it in items[:3]))


def _strip_box(text: str) -> dict:
    x, y, w, h = _STRIP
    box = _box("strip", "strip", "strip", _STRIP, not text) | {"fill": FILL}
    rect = (x + _STRIP_PAD, y, w - 2 * _STRIP_PAD, h)
    # The one text that is centred top to bottom: a one-line takeaway must sit in the middle
    # of its band whether PowerPoint breaks it into one line or two.
    part = _text_box("strip", "strip text", "strip", rect, text, _T_STRIP, "The strip at the bottom",
                     lines=2, owner=box) | {"part": "text", "valign": "middle"}
    box["parts"] = [part]
    return box


def _tile_boxes(n: dict) -> list[dict]:
    tiles = (n["tiles"] + [{"label": "", "value": "", "basis": ""}] * 3)[:3]
    sizes, own, bold, color = _T_TILE_NUMBER
    # One number size for the whole row: the largest that every number fits at. The design's
    # rule (54, or 44 past 8 characters) is kept, with the measured width as a second check.
    wants = []
    for t in tiles:
        tries = sizes if len(t["value"]) <= 8 else sizes[1:]
        wants.append(_fit(t["value"], _TILE_W, 0.92, tries, len(tries), bold, lines=1)[1] if t["value"] else None)
    common = min([w for w in wants if w] or [sizes[0]])
    out = []
    for i, (x, t) in enumerate(zip(_TILE_X, tiles)):
        y = _BODY[1]
        tile = _box("tile", f"tile {i + 1}", f"tiles.{i}", (x, y, _TILE_W, _TILE_H),
                    not (t["label"] or t["value"] or t["basis"]))
        which = f"big number {i + 1}"
        label = _text_box("tile", f"tile {i + 1} label", f"tiles.{i}.label", (x, y + 0.10, _TILE_W, 0.50),
                          t["label"], _T_TILE_LABEL, f"The label of {which}", owner=tile)
        number = _text_box("tile", f"tile {i + 1} number", f"tiles.{i}.value", (x, y + 0.62, _TILE_W, 0.92),
                           t["value"], ((common,), 1, bold, color), which.capitalize(), lines=1, owner=tile)
        if wants[i] == common and common < sizes[own - 1] and "full" not in number:
            _warn(tile, f"{which.capitalize()} is long, so the big numbers are shown in smaller type. "
                        "Shorten it to keep the usual size.")
        basis = _text_box("tile", f"tile {i + 1} basis", f"tiles.{i}.basis", (x, y + 1.58, _TILE_W, 0.44),
                          t["basis"], _T_TILE_BASIS, f"The note under {which}", owner=tile)
        for part, piece in (("label", label), ("number", number), ("basis", basis)):
            piece["part"] = part
        tile["parts"] = [label, number, basis]
        out.append(tile)
    extra = sum(1 for t in n["tiles"][3:] if t["label"] or t["value"] or t["basis"])
    if extra and n["part"] == 1:
        _warn(out[2], f"Only three big numbers fit on a slide; {extra} more "
                      f"{'is' if extra == 1 else 'are'} left out of the PowerPoint file.")
    return out


def _callout_box(callout: dict) -> dict:
    x, y, w, h = _CALLOUT
    box = _box("callout", "callout", "callout", _CALLOUT, not (callout["number"] or callout["text"]))
    box.update(fill=FILL, bar={"w": _CALLOUT_BAR, "color": ACCENT})
    left, width = x + 0.26, w - 0.26 - 0.16
    number = _text_box("callout", "callout number", "callout.number", (left, y + 0.14, width, 0.68),
                       callout["number"], _T_CALLOUT_NUMBER, "The callout number", lines=1, owner=box)
    text = _text_box("callout", "callout text", "callout.text", (left, y + 0.88, width, 0.50),
                     callout["text"], _T_CALLOUT_TEXT, "The callout text", owner=box)
    number["part"], text["part"] = "number", "text"
    box["parts"] = [number, text]
    return box


def _chart_box(i: int, rect, n: dict) -> dict:
    chart = n["charts"][i] if i < len(n["charts"]) else ""
    return _box("chart", f"chart {i + 1}", f"charts.{i}", rect, not chart) | {"chart": chart}


# ---------------------------------------------------------------------------------- tables

_NUMBER = re.compile(r"^[-+\u2212\u2013]?\s?[$\u20ac\u00a3\u00a5]?\s?\d[\d,.\u00a0 ]*\s?(%|[kKmMbB]n?|x|\u00d7)?$")


def _row_h(lines: int, pt: float) -> float:
    """0.45 in for one line, 0.60 for two lines of appendix type, and so on in steps of 0.05."""
    return max(_ROW_MIN, math.ceil((lines * LINE * pt / 72.0 + 0.20) * 20.0 - 1e-6) / 20.0)


def _column_widths(heads: list[str], rows: list[list[str]], width: float, pt: float) -> list[float]:
    """Share the table width by what each column holds: short columns stay narrow."""
    count = len(heads)
    wanted, least = [], []
    for j in range(count):
        gap = _CELL_GAP + 0.02
        head = _text_w(heads[j], pt, True)
        cells = [r[j] for r in rows]
        widest = max([_text_w(c, pt, False) for c in cells] + [0.0])
        word = max([_text_w(wd, pt, False) for c in cells for wd in c.split(" ")] + [0.0])
        cap = width * 0.6 if count > 1 else width
        wanted.append(min(max(head, widest) / (1.0 - SLACK) + gap, cap))
        least.append(min(max(head, min(word, 1.8)) / (1.0 - SLACK) + gap, wanted[-1]))
        wanted[-1], least[-1] = max(wanted[-1], 0.35), max(least[-1], 0.35)
    if sum(wanted) <= width:
        cols = [v * width / sum(wanted) for v in wanted]
    elif sum(least) >= width:
        cols = [v * width / sum(least) for v in least]
    else:
        spare, grow = width - sum(least), [a - b for a, b in zip(wanted, least)]
        cols = [b + spare * g / sum(grow) for b, g in zip(least, grow)]
    cols = [_r(c) for c in cols]
    cols[-1] = _r(width - sum(cols[:-1]))
    return cols


def _table_at(heads, rows, width, room, pt) -> dict:
    count = len(heads)
    cols = _column_widths(heads, rows, width, pt)
    inner = [c - _CELL_GAP for c in cols]
    head_cells = [_clip(text, inner[j], pt, True, 1) for j, text in enumerate(heads)]
    head_cut = sum(1 for a, b in zip(head_cells, heads) if a != b)
    out_rows = []
    for r in rows:
        wrapped = [len(_wrap(c, inner[j], pt, False)) for j, c in enumerate(r)]
        lines = max(1, min(_MAX_CELL_LINES, max(wrapped)))
        cells = [_clip(c, inner[j], pt, False, lines) if wrapped[j] > lines else c for j, c in enumerate(r)]
        h = _row_h(lines, pt)
        out_rows.append({"h": h, "pad_top": _r((h - lines * LINE * pt / 72.0) / 2.0), "cells": cells,
                         "cut": sum(1 for a, b in zip(cells, r) if a != b)})
    pages, start, used = [], 0, 0.0
    for i, row in enumerate(out_rows):
        if i > start and used + row["h"] > room + 1e-6:
            pages.append((start, i))
            start, used = i, 0.0
        used += row["h"]
    pages.append((start, len(out_rows)))
    align = []
    for j in range(count):
        cells = [r[j] for r in rows if r[j]]
        align.append("right" if cells and all(_NUMBER.match(c) for c in cells) else "left")
    return {"font_pt": pt, "col_w": cols, "align": align, "rows": out_rows, "pages": pages,
            "cut": head_cut + sum(r["cut"] for r in out_rows),
            "header": {"h": _HEADER_H, "pad_top": _r((_HEADER_H - LINE * pt / 72.0) / 2.0), "cells": head_cells,
                       "cut": head_cut}}


def _table_plan(n: dict) -> dict | None:
    """Columns, type size, row heights and page breaks for the whole table of a slide."""
    x, y, w = _BODY
    notes = []
    if n["layout"] == "plan":
        rows = [[str(i + 1)] + r for i, r in enumerate(n["plan"])]
        if not rows:
            return None
        pages_n = math.ceil(len(rows) / 6)
        per = math.ceil(len(rows) / pages_n)
        row_h = _PLAN_ROW_H[per]
        best = None
        for pt in _TABLE_SIZES:
            lines = max(1, int((row_h - 0.18) / (LINE * pt / 72.0) + 1e-6))
            out_rows = []
            for r in rows:
                cells = [_clip(c, _PLAN_W[j] - _CELL_GAP, pt, False, lines) for j, c in enumerate(r)]
                out_rows.append({"h": row_h, "pad_top": _PLAN_PAD, "cells": cells,
                                 "cut": sum(1 for a, b in zip(cells, r) if a != b)})
            plan = {"font_pt": pt, "col_w": list(_PLAN_W), "align": ["left"] * 5, "rows": out_rows,
                    "cut": sum(r["cut"] for r in out_rows),
                    "pages": [(i, min(i + per, len(rows))) for i in range(0, len(rows), per)],
                    "header": {"h": _HEADER_H, "pad_top": _r((_HEADER_H - LINE * pt / 72.0) / 2.0),
                               "cells": list(_PLAN_HEAD), "cut": 0}}
            if best is None or plan["cut"] < best["cut"]:
                best = plan
        best.update(field="plan", rect=(x, y, w, _TABLE_H), notes=notes, what="plan")
        if pages_n > 1:
            notes.append(f"The plan has {len(rows)} rows, more than fit on one slide, so it runs over "
                         f"{pages_n} pages. Keep it to 4 rows.")
        return best

    heads, rows = n["table"]["columns"], n["table"]["rows"]
    if not rows:
        return None
    if len(heads) > _MAX_COLS:
        notes.append(f"The table has {len(heads)} columns; only the first {_MAX_COLS} are in the PowerPoint "
                     "file. Use fewer columns.")
        heads, rows = heads[:_MAX_COLS], [r[:_MAX_COLS] for r in rows]
        rows = [r for r in rows if any(r)] or [[""] * _MAX_COLS]
    appendix = n["group"] == "appendix"
    height = _TABLE_H_APPENDIX if appendix and not n["strip"] else _TABLE_H
    best = None
    for pt in (_APPENDIX_TABLE_SIZES if appendix else _TABLE_SIZES):
        plan = _table_at(heads, rows, w, height - _HEADER_H, pt)
        if best is None or (len(plan["pages"]), plan["cut"]) < (len(best["pages"]), best["cut"]):
            best = plan
    best.update(field="table", rect=(x, y, w, height), notes=notes, what="table")
    if len(best["pages"]) > 1 and not appendix:
        notes.append(f"The table has {len(rows)} rows, more than fit on one slide, so it runs over "
                     f"{len(best['pages'])} pages. Keep it to 8 short rows, or move it to the appendix.")
    return best


def _table_boxes(n: dict) -> list[dict]:
    plan = n["_plan"] if "_plan" in n else _table_plan(n)      # _pages plans a table once for all its pages
    field = "plan" if n["layout"] == "plan" else "table"
    if plan is None:
        height = _TABLE_H_APPENDIX if n["group"] == "appendix" and field == "table" and not n["strip"] else _TABLE_H
        return [_box("table", "table", field, (_BODY[0], _BODY[1], _BODY[2], height), True)]
    part = min(n["part"], len(plan["pages"]))
    start, end = plan["pages"][part - 1]
    head = plan["header"]
    cut = sum(r["cut"] for r in plan["rows"][start:end]) + (head["cut"] if part == 1 else 0)
    rows = [{"h": r["h"], "pad_top": r["pad_top"], "cells": list(r["cells"])} for r in plan["rows"][start:end]]
    box = _box("table", "table", field, plan["rect"], False)
    box.update(font_pt=plan["font_pt"], bold=False, color=INK, header_color=GRAY, fill=WHITE,
               col_w=list(plan["col_w"]), align=list(plan["align"]),
               header={"h": head["h"], "pad_top": head["pad_top"], "cells": list(head["cells"])}, rows=rows,
               pad_right=_CELL_GAP, pad_bottom=_CELL_BOTTOM,
               table_h=_r(head["h"] + sum(r["h"] for r in rows)), first_row=start, total_rows=len(plan["rows"]))
    for note in plan["notes"] if part == 1 else ():
        _warn(box, note)
    if cut:
        _warn(box, f"The {plan['what']} has {cut} {'cell' if cut == 1 else 'cells'} with too much text, so "
                   f"{'its end is' if cut == 1 else 'their ends are'} cut off in PowerPoint. Shorten the text.")
    x, y, w, _ = plan["rect"]
    return [box, _rule("table rule", x, y + plan["header"]["h"], w)]


# --------------------------------------------------------------------------------- layouts

def _lay_numbers(n: dict) -> list[dict]:
    return _tile_boxes(n) + [
        _text_box("math", "math", "math", _MATH, n["math"], _T_MATH, "The line with the sum", lines=1),
        _bullets_box(_WIDE_BULLETS, n["bullets"], _WIDE_BULLET_SIZES),
    ]


def _lay_chart(n: dict) -> list[dict]:
    return [_chart_box(0, _CHART_WIDE, n), _callout_box(n["callout"]),
            _bullets_box(_SIDE_BULLETS, n["bullets"], _SIDE_BULLET_SIZES)]


def _lay_two_charts(n: dict) -> list[dict]:
    out = []
    for i, x in enumerate(_HALF_X):
        text = n["subheads"][i] if i < len(n["subheads"]) else ""
        out.append(_text_box("subhead", f"subhead {i + 1}", f"subheads.{i}", (x, 1.80, _HALF_W, 0.35), text,
                             _T_SUBHEAD, f"The heading above chart {i + 1}", lines=1))
    for i, x in enumerate(_HALF_X):
        out.append(_chart_box(i, (x, 2.20, _HALF_W, 3.55), n))
    return out + [_strip_box(n["strip"])]


def _lay_table(n: dict) -> list[dict]:
    out = _table_boxes(n)
    if n["group"] != "appendix" or n["strip"]:        # an appendix table uses the strip's room
        out.append(_strip_box(n["strip"]))
    return out


def _lay_plan(n: dict) -> list[dict]:
    return _table_boxes(n) + [_strip_box(n["strip"])]


def _lay_two_columns(n: dict) -> list[dict]:
    out = []
    for i, (x, side) in enumerate(zip(_HALF_X, ("left", "right"))):
        out.append(_text_box("subhead", f"subhead {i + 1}", f"{side}.head", (x, 1.80, _HALF_W, 0.40),
                             n["columns"][i]["head"], _T_COLUMN_HEAD, f"The heading of the {side} column",
                             lines=1) | {"role": "column_head"})
    for i, x in enumerate(_HALF_X):
        out.append(_column_box(i, (x, 2.30, _HALF_W, 3.45), n["columns"][i]["items"]))
    return out + [_strip_box(n["strip"])]


def _headed_chart(i: int, x: float, w: float, n: dict) -> list[dict]:
    """A chart filling the body below a one-line heading of its own."""
    text = n["subheads"][i] if i < len(n["subheads"]) else ""
    return [_text_box("subhead", f"subhead {i + 1}", f"subheads.{i}", (x, _BODY[1], w, _SUBHEAD_H), text,
                      _T_SUBHEAD, f"The heading above chart {i + 1}", lines=1),
            _chart_box(i, (x, _UNDER_SUBHEAD, w, _PLAIN_BOTTOM - _UNDER_SUBHEAD), n)]


def _lay_chart_only(n: dict) -> list[dict]:
    return _headed_chart(0, _BODY[0], _BODY[2], n)


def _lay_chart_text(n: dict) -> list[dict]:
    x, y, w, _ = _SIDE_BULLETS
    return _headed_chart(0, _CHART_WIDE[0], _CHART_WIDE[2], n) + [
        _bullets_box((x, _BODY[1], w, _PLAIN_BOTTOM - _BODY[1]), n["bullets"], _SIDE_BULLET_SIZES)]


def _lay_text(n: dict) -> list[dict]:
    return [_bullets_box((_BODY[0], _BODY[1], _BODY[2], _PLAIN_BOTTOM - _BODY[1]), n["bullets"], _WIDE_BULLET_SIZES)]


_LAY = {"numbers": _lay_numbers, "chart": _lay_chart, "two_charts": _lay_two_charts, "table": _lay_table,
        "plan": _lay_plan, "two_columns": _lay_two_columns, "chart_only": _lay_chart_only,
        "chart_text": _lay_chart_text, "text": _lay_text}


def slide_boxes(slide: dict) -> list[dict]:
    """The geometry of one slide: its boxes in inches, in drawing order.

    Pass one page from ``deck_pages`` (it carries the page label, the finished source line and
    which part of a long table to show). A slide straight from the deck document works too,
    but then the page number is empty, a source of "auto" stays empty and a long table shows
    its first part.

    Every box:  kind, name (unique on the slide), field (the slide field it shows, "" if none),
                x, y, w, h, and empty (True: nothing is drawn there; the editor may show its
                prompt in that place). A box may carry "warnings": plain sentences for the user.
    Text:       text, font_pt, bold, color, align ("left" | "right") and paras, the paragraphs
                as [{text, font_pt, bold, color, bullet?, indent?, space_before_pt?}]. Lines are
                1.2 x font_pt apart. "full" holds the whole text when "text" had to be cut.
                kicker, title, subhead, math, source, page: one paragraph.
                bullets, column: several paragraphs, one after another.
    Parts:      tile, callout and strip hold no text themselves but "parts": text boxes of their
                own with a "part" name (tile: label, number, basis; callout: number, text; strip:
                text, the only text with valign "middle"). callout and strip have "fill";
                callout has "bar" {w, color}, a band down its left edge.
    chart:      "chart" is the chart id. Its picture goes in the middle of the box, as large
                as fits, never stretched.
    table:      font_pt, col_w, align (per column), header {h, pad_top, cells}, rows [{h,
                pad_top, cells}], pad_right, pad_bottom, table_h, first_row, total_rows, color,
                header_color, fill. The line under the header is the "rule" box after it.
    rule:       a hairline from (x, y) to (x + w, y) with color and weight_pt.
    """
    return _boxes(_norm(slide))


def _boxes(n: dict) -> list[dict]:
    """The boxes of one cleaned slide (see slide_boxes)."""
    px, py, pw, ph = _PAGE
    need = min(_text_w(n["page"], _T_FOOT[0][0], False) / (1.0 - SLACK), 3.0)
    if need > pw:                                     # "A3 (2 of 3)": the box grows to the left
        grow = math.ceil((need - pw) * 20.0) / 20.0
        px, pw = px - grow, pw + grow
    sx, sy, sw, sh = _SOURCE
    source = "" if n["source"].lower() == "auto" else n["source"]
    return [
        _text_box("kicker", "kicker", "kicker", _KICKER, n["kicker"].upper(), _T_KICKER,
                  "The small label above the headline", lines=1) | {"caps": True},
        _text_box("title", "title", "title", _TITLE, n["title"], _T_TITLE, "The headline", lines=2),
        _rule("rule", *_RULE),
        *_LAY[n["layout"]](n),
        _text_box("source", "source", "source", (sx, sy, min(sw, px - 0.1 - sx), sh), source, _T_FOOT,
                  "The source line", lines=1),
        _text_box("page", "page", "", (px, py, pw, ph), n["page"], _T_FOOT, "The page number", align="right",
                  lines=1),
    ]


# ----------------------------------------------------------------------------------- pages

def _chart_index(charts) -> dict:
    """Charts by id, from a dict keyed by id, the charts document, or a plain list of specs."""
    if isinstance(charts, dict) and isinstance(charts.get("charts"), list):
        charts = charts["charts"]
    if isinstance(charts, (list, tuple)):
        return {_s(c.get("id")): c for c in charts if isinstance(c, dict) and _s(c.get("id"))}
    return {_s(k): v for k, v in _dict(charts).items() if isinstance(v, dict)}


def _chart_source(spec: dict) -> str:
    return re.sub(r"^sources?\s*:\s*", "", _first(spec, "source", "subtitle"), flags=re.I)


def _source_line(n: dict, charts: dict) -> str:
    if n["source"].lower() != "auto":
        return n["source"]
    seen = []
    for cid in n["charts"]:
        text = _chart_source(_dict(charts.get(cid)))
        if text and text not in seen:
            seen.append(text)
    return "Source: " + "; ".join(seen) if seen else ""


def _pages(deck, index: dict) -> list[tuple[dict, dict]]:
    """Every page of the deck twice over: as deck_pages hands it out, and cleaned for drawing.

    A slide is cleaned once and its table is planned once, however many pages it runs over.
    """
    slides = deck.get("slides") if isinstance(deck, dict) else deck
    slides = [s for s in _list(slides) if isinstance(s, dict)]
    ordered = ([s for s in slides if _s(s.get("group")).lower() != "appendix"]
               + [s for s in slides if _s(s.get("group")).lower() == "appendix"])
    pages, counts = [], {"main": 0, "appendix": 0}
    for slide in ordered:
        n = _norm(slide)
        if n["page"]:                                  # already a page: keep it as it is
            counts[n["group"]] += n["part"] == 1
            pages.append((dict(slide), n))
            continue
        counts[n["group"]] += 1
        number = ("A" if n["group"] == "appendix" else "") + str(counts[n["group"]])
        plan = _table_plan(n) if n["layout"] in ("table", "plan") else None
        parts = len(plan["pages"]) if plan else 1
        source = _source_line(n, index)
        for part in range(1, parts + 1):
            label = number if parts == 1 else f"{number} ({part} of {parts})"
            page = dict(slide)
            page.update(number=number, part=part, parts=parts, source=source, page=label)
            pages.append((page, dict(n, part=part, parts=parts, source=source, page=label, _plan=plan)))
    return pages


def deck_pages(deck: dict, charts: dict | None = None) -> list[dict]:
    """The deck as the pages that are exported, in order: main slides, then the appendix.

    Each page is a copy of its slide with these keys filled in: "number" ("3", "A2"), "page"
    (the label printed on the slide: the number, or "A3 (2 of 3)" when a long table runs over
    several pages), "part" and "parts", and "source" (the finished source line; "auto" is
    worked out from the slide's charts). Pages that already carry "page" are passed through.
    """
    return [page for page, _ in _pages(deck, _chart_index(charts))]


def check_fit(deck: dict, charts: dict) -> list[dict]:
    """What would not fit in PowerPoint: [{"slide", "box", "text"}, ...], empty when all is well.

    "slide" is the slide id, "box" the kind of box, "text" a plain sentence for the user; "page"
    (the page label) and "name" (the box's name in slide_boxes) are there as well.
    """
    out = []
    for _, n in _pages(deck, _chart_index(charts)):
        for box in _boxes(n):
            for message in box.get("warnings", ()):
                out.append({"slide": n["id"], "page": n["page"], "box": box["kind"], "name": box["name"],
                            "text": message})
    return out


def export_filename(case_name: str, when: datetime.datetime) -> str:
    """"<case name>_<yyyymmdd_hhmm>.pptx", with characters a file name cannot hold replaced."""
    name = re.sub(r'[\\/:*?"<>|]+', "-", _s(case_name)).strip(" .-")[:80].strip(" .-") or "deck"
    stamp = when.strftime("%Y%m%d_%H%M") if isinstance(when, datetime.datetime) else "export"
    return f"{name}_{stamp}.pptx"


# ----------------------------------------------------------------------------------- notes

_NOTE_HEADS = ("SAY", "NUMBERS", "ASSUMPTIONS", "IF ASKED")
_NOTE_KEYS = {"say": 0, "numbers": 1, "assumptions": 2, "if_asked": 3, "if asked": 3, "ifasked": 3, "asked": 3}
_NOTE_HEAD = re.compile(r"^(say|numbers|assumptions|if[ _]asked)\s*(?::\s*(.*))?$", re.I)


def _note_lines(value) -> list[str]:
    if isinstance(value, str):
        return [t for t in (_s(line) for line in value.splitlines()) if t]
    if isinstance(value, dict):                        # question, one-line answer, backup page
        parts = [_first(value, "q", "question"), _first(value, "a", "answer", "text"),
                 _first(value, "page", "backup")]
        parts = [p for p in parts if p]
        return [" \u2192 ".join(parts)] if parts else []
    if isinstance(value, (list, tuple)):
        return [line for item in value for line in _note_lines(item)]
    text = _s(value)
    return [text] if text else []


def _notes(n: dict, charts: dict) -> list[tuple[str, bool]]:
    """Speaker notes as (line, is a heading) pairs, or [] when the slide has no notes."""
    blocks: list[list[str]] = [[], [], [], []]
    raw = n["notes"]
    if n["plain"]:
        return [(line, False) for line in _note_lines(raw)]
    if isinstance(raw, dict):
        for key, value in raw.items():
            where = _NOTE_KEYS.get(_s(key).lower().replace("-", "_"), 0)
            blocks[where].extend(_note_lines(value))
    else:
        where = 0
        for line in _note_lines(raw):
            head = _NOTE_HEAD.match(line)
            if head:
                where = _NOTE_KEYS[head.group(1).lower().replace(" ", "_")]
                line = _s(head.group(2))
            if line:
                blocks[where].append(line)
    if not any(blocks):
        return []
    if not blocks[1]:                                  # what the slide's charts measure and are built on
        for cid in n["charts"]:
            spec = _dict(charts.get(cid))
            for line in (_s(spec.get("subtitle")), _s(spec.get("source"))):
                if line and line not in blocks[1]:
                    blocks[1].append(line)
    out: list[tuple[str, bool]] = []
    for head, lines in zip(_NOTE_HEADS, blocks):
        if lines:
            if out:
                out.append(("", False))
            out.append((head, True))
            out.extend((line, False) for line in lines)
    return out


# --------------------------------------------------------------------------------- drawing

def _emu(inches: float) -> int:
    return int(round(inches * EMU_PER_INCH))


def _emu_rect(box: dict) -> tuple[int, int, int, int]:
    left, top = _emu(box["x"]), _emu(box["y"])
    return left, top, _emu(box["x"] + box["w"]) - left, _emu(box["y"] + box["h"]) - top


def _rgb(color: str) -> RGBColor:
    return RGBColor.from_string(color.lstrip("#").upper())


def _set_font(font: Font, pt: float, bold: bool, color: str) -> None:
    font.name = FONT
    font.size = Pt(pt)
    font.bold = bool(bold)
    font.color.rgb = _rgb(color)


def _write_para(paragraph, para: dict, align: str, first: bool) -> None:
    paragraph.alignment = PP_ALIGN.RIGHT if align == "right" else PP_ALIGN.LEFT
    if not first and para.get("space_before_pt"):
        paragraph.space_before = Pt(para["space_before_pt"])
    if para.get("bullet"):
        props = paragraph._p.get_or_add_pPr()
        indent = _emu(para.get("indent", _BULLET_INDENT))
        props.set("marL", str(indent))
        props.set("indent", str(-indent))
        etree.SubElement(props, qn("a:buFont")).set("typeface", FONT)
        etree.SubElement(props, qn("a:buChar")).set("char", para["bullet"])
    if para["text"]:
        run = paragraph.add_run()
        run.text = para["text"]
        _set_font(run.font, para["font_pt"], para["bold"], para["color"])
    # The paragraph mark carries the same type, so an empty line (or an empty table cell)
    # is as tall as its text would be and no taller.
    _set_font(Font(paragraph._p.get_or_add_endParaRPr()), para["font_pt"], para["bold"], para["color"])


def _draw_text(shapes, target: dict) -> None:
    if not target.get("paras"):
        return
    shape = shapes.add_textbox(*_emu_rect(target))
    shape.name = target["name"]
    frame = shape.text_frame
    frame.word_wrap = True
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.margin_left = frame.margin_right = frame.margin_top = frame.margin_bottom = 0
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE if target.get("valign") == "middle" else MSO_ANCHOR.TOP
    for i, para in enumerate(target["paras"]):
        paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        _write_para(paragraph, para, target.get("align", "left"), i == 0)


def _plain(shape) -> None:
    """Drop the theme's line, fill, shadow and font from a drawn shape."""
    style = shape._element.find(qn("p:style"))
    if style is not None:
        shape._element.remove(style)


def _draw_rect(shapes, name: str, x: float, y: float, w: float, h: float, color: str) -> None:
    shape = shapes.add_shape(MSO_SHAPE.RECTANGLE, *_emu_rect({"x": x, "y": y, "w": w, "h": h}))
    shape.name = name
    _plain(shape)
    shape.fill.solid()
    shape.fill.fore_color.rgb = _rgb(color)
    shape.line.fill.background()


def _draw_rule(shapes, box: dict) -> None:
    y = _emu(box["y"])
    line = shapes.add_connector(MSO_CONNECTOR.STRAIGHT, _emu(box["x"]), y, _emu(box["x"] + box["w"]), y)
    line.name = box["name"]
    _plain(line)
    line.line.color.rgb = _rgb(box["color"])
    line.line.width = Pt(box["weight_pt"])


def _image_size(blob) -> tuple[int, int] | None:
    """Pixel size of a picture, or None when the bytes are not a picture that can be read."""
    if not isinstance(blob, (bytes, bytearray)) or not blob:
        return None
    try:
        with Image.open(io.BytesIO(bytes(blob))) as image:
            image.load()
            width, height = image.size
    except Exception:                                  # any unreadable picture is a missing picture
        return None
    return (width, height) if width > 0 and height > 0 else None


def _draw_chart(shapes, box: dict, charts: dict, images: dict) -> None:
    """The chart's picture, as large as its slot allows, centred, never stretched."""
    blob = images.get(box["chart"])
    headline = _first(_dict(charts.get(box["chart"])), "headline", "title")    # a bare chart spec has "title"
    size = _image_size(blob)
    if size is not None:
        left, top, slot_w, slot_h = _emu_rect(box)
        px_w, px_h = size
        if px_w * slot_h >= px_h * slot_w:             # wider than the slot: full width
            width, height = slot_w, int(round(slot_w * px_h / px_w))
        else:                                          # taller: full height, width follows
            width = int(slot_h * px_w / px_h)
            height = int(round(width * px_h / px_w))
        try:
            picture = shapes.add_picture(io.BytesIO(bytes(blob)), left + (slot_w - width) // 2,
                                         top + (slot_h - height) // 2, width=Emu(max(width, 1)))
        except Exception:                              # a kind of picture PowerPoint files cannot hold
            picture = None
        if picture is not None:
            if abs(picture.height - height) > 1:       # uneven dots per inch: keep the pixel shape
                picture.height = Emu(max(height, 1))
            picture.name = box["name"]
            picture._element.nvPicPr.cNvPr.set("descr", headline or "Chart")
            return
    # No usable picture: say so in the slot instead of leaving a hole.
    x, y, w, h = box["x"], box["y"], box["w"], box["h"]
    _draw_rect(shapes, box["name"] + " missing", x, y, w, h, FILL)
    inner = w - 0.6
    paras = [_para("Chart not shown", 14, True, GRAY)]
    if headline:
        paras.append(_para(_clip(headline, inner, 12, False, 3), 12, False, GRAY, space_before_pt=4))
    paras.append(_para("Its picture did not come through. Export the deck again.", 12, False, GRAY,
                       space_before_pt=4))
    height, _ = _flow_height(paras, inner)
    _draw_text(shapes, {"name": box["name"] + " missing text", "x": x + 0.3, "y": y + max(0.2, (h - height) / 2.0),
                        "w": inner, "h": min(height, h - 0.4), "paras": paras})


def _draw_table(shapes, box: dict) -> None:
    """A native, editable table: no banding, every cell filled and coloured, margins set."""
    head, rows, cols = box["header"], box["rows"], box["col_w"]
    left, top = _emu(box["x"]), _emu(box["y"])
    edges, at = [left], box["x"]
    for width in cols:
        at += width
        edges.append(_emu(at))
    edges[-1] = _emu(box["x"] + box["w"])
    heights = [_emu(head["h"])] + [_emu(r["h"]) for r in rows]
    frame = shapes.add_table(len(heights), len(cols), left, top, edges[-1] - left, sum(heights))
    frame.name = box["name"]
    table = frame.table
    table.first_row = True
    table.horz_banding = table.vert_banding = table.first_col = table.last_row = table.last_col = False
    style = table._tbl.tblPr.find(qn("a:tableStyleId"))
    if style is not None:
        style.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"       # "No Style, No Grid"
    for j in range(len(cols)):
        table.columns[j].width = Emu(edges[j + 1] - edges[j])
    for i, height in enumerate(heights):
        table.rows[i].height = Emu(height)
    lines = [(head["cells"], head["pad_top"], True, box["header_color"])]
    lines += [(r["cells"], r["pad_top"], False, box["color"]) for r in rows]
    for i, (cells, pad_top, bold, color) in enumerate(lines):
        for j in range(len(cols)):
            cell = table.cell(i, j)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb(box["fill"])
            cell.margin_left = Emu(0)
            cell.margin_right = Emu(_emu(box["pad_right"]) if j < len(cols) - 1 else 0)
            cell.margin_top = Emu(_emu(pad_top))
            cell.margin_bottom = Emu(_emu(box["pad_bottom"]))
            cell.vertical_anchor = MSO_ANCHOR.TOP
            text = cells[j] if j < len(cells) else ""
            _write_para(cell.text_frame.paragraphs[0], _para(text, box["font_pt"], bold, color),
                        box["align"][j], True)
    frame.height = Emu(sum(heights))


def _draw_box(shapes, box: dict, charts: dict, images: dict) -> None:
    if box["empty"]:
        return
    kind = box["kind"]
    if kind == "rule":
        _draw_rule(shapes, box)
    elif kind == "chart":
        _draw_chart(shapes, box, charts, images)
    elif kind == "table":
        _draw_table(shapes, box)
    else:
        if box.get("fill"):
            _draw_rect(shapes, box["name"], box["x"], box["y"], box["w"], box["h"], box["fill"])
        if box.get("bar"):
            _draw_rect(shapes, box["name"] + " bar", box["x"], box["y"], box["bar"]["w"], box["h"],
                       box["bar"]["color"])
        for target in box.get("parts", (box,)):
            if not target.get("empty"):
                _draw_text(shapes, target)


def _draw_notes(slide, lines: list[tuple[str, bool]]) -> None:
    frame = slide.notes_slide.notes_text_frame
    if frame is None:
        return
    for i, (text, heading) in enumerate(lines):
        paragraph = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
        if text:
            run = paragraph.add_run()
            run.text = text
            _set_font(run.font, _NOTES_PT, heading, INK)


def _list_notes_master(prs) -> None:
    """Name the notes master in presentation.xml, which python-pptx 1.0.2 leaves out.

    PowerPoint does not mind, but without it macOS Quick Look (the Finder preview) hangs on
    any file that has speaker notes.
    """
    root = prs.part._element
    masters = root.find(qn("p:sldMasterIdLst"))
    if masters is None or root.find(qn("p:notesMasterIdLst")) is not None:
        return
    for rel in prs.part.rels.values():
        if rel.reltype == RT.NOTES_MASTER:
            listing = etree.Element(qn("p:notesMasterIdLst"))
            etree.SubElement(listing, qn("p:notesMasterId")).set(qn("r:id"), rel.rId)
            masters.addnext(listing)
            return


def _new_presentation():
    """An empty 13.333 x 7.5 in file whose layouts and theme suit slides added later by hand."""
    prs = Presentation()
    scale = SLIDE_W_EMU / prs.slide_width
    prs.slide_width, prs.slide_height = Emu(SLIDE_W_EMU), Emu(SLIDE_H_EMU)
    size = prs.part._element.find(qn("p:sldSz"))
    if size is not None:
        size.attrib.pop("type", None)                  # the template says "screen4x3"
    # The template's placeholders sit where a 4:3 slide wants them; widen them with the slide.
    for holder in [prs.slide_master, *prs.slide_layouts]:
        for xfrm in holder._element.iter(qn("a:xfrm")):
            off, ext = xfrm.find(qn("a:off")), xfrm.find(qn("a:ext"))
            if off is not None and ext is not None:
                off.set("x", str(int(round(int(off.get("x")) * scale))))
                ext.set("cx", str(int(round(int(ext.get("cx")) * scale))))
    # Two leftovers of the template, both only cosmetic, so a failure here never stops an export:
    # its theme font (text typed in later by hand should start as Arial too) and its preview
    # picture, a blank 4:3 slide that file browsers would show for this deck.
    try:
        theme = prs.slide_master.part.part_related_by(RT.THEME)
        theme._blob = theme.blob.replace(b'<a:latin typeface="Calibri"', b'<a:latin typeface="Arial"')
        package = prs.part.package
        for rel in list(package._rels.values()):
            if rel.reltype == RT.THUMBNAIL:
                package.drop_rel(rel.rId)
    except Exception:
        pass
    return prs


def _image_index(images) -> dict:
    """Pictures by chart id as bytes; a data URL or base64 text is decoded on the way in."""
    out = {}
    for key, value in _dict(images).items():
        if isinstance(value, str):
            try:
                value = base64.b64decode(value.split(",", 1)[1] if value.startswith("data:") else value)
            except (binascii.Error, ValueError, IndexError):
                continue
        if isinstance(value, (bytes, bytearray)):
            out[_s(key)] = bytes(value)
    return out


_NOT_VERIFIED = ("The PowerPoint file was written but did not open again cleanly, so it was not handed over. "
                 "Try the export once more; if it fails again, present from the browser or print to PDF.")


def build_pptx(deck: dict, charts: dict[str, dict], images: dict[str, bytes], *, case_name: str,
               when: datetime.datetime, author: str = "Auger") -> bytes:
    """The deck as the bytes of a .pptx file, reopened once to make sure it is sound.

    deck: the deck document (main slides and appendix slides in "slides"). charts: chart specs
    by id; only "headline", "subtitle" and "source" are read. images: PNG bytes by chart id; a
    chart without a usable picture gets a plain "Chart not shown" panel. Raises ExportError
    only if the finished file cannot be opened again.
    """
    index, pictures = _chart_index(charts), _image_index(images)
    prs = _new_presentation()
    blank = prs.slide_layouts[6]                       # "Blank": no placeholders reach the slide
    pages = _pages(deck, index)
    for _, n in pages:
        slide = prs.slides.add_slide(blank)
        for box in _boxes(n):                          # the same boxes slide_boxes gives for this page
            _draw_box(slide.shapes, box, index, pictures)
        notes = _notes(n, index) if n["part"] == 1 else []
        if notes:
            _draw_notes(slide, notes)
    _list_notes_master(prs)

    who = _s(author)[:255] or "Auger"
    props = prs.core_properties
    props.title = (_s(_dict(deck).get("title")) or _s(case_name) or "Deck")[:255]
    props.subject = _s(case_name)[:255]
    props.author = who
    props.last_modified_by = who
    props.comments = ""
    props.keywords = ""
    props.revision = 1
    if isinstance(when, datetime.datetime):
        try:
            stamp = when.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            stamp = when.replace(tzinfo=None)
        props.created = props.modified = stamp

    buffer = io.BytesIO()
    prs.save(buffer)
    data = buffer.getvalue()
    try:
        again = Presentation(io.BytesIO(data))
        sound = (len(again.slides) == len(pages) and again.slide_width == SLIDE_W_EMU
                 and again.slide_height == SLIDE_H_EMU)
        for slide in again.slides:
            len(slide.shapes)
    except Exception as exc:
        raise ExportError(_NOT_VERIFIED) from exc
    if not sound:
        raise ExportError(_NOT_VERIFIED)
    return data
