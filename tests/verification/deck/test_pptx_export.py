"""PowerPoint export (app/pptx_export.py) against docs/SPEC.md section 10 and
docs/design/deck-and-story.md sections 2.3, 2.4, 2.7 and 2.9.

Every check opens the written file again with python-pptx and looks at what is really in it.
The deck is the worst-case fixture from tools/demo_deck.py (longest strings, every layout, a
full plan table, appendix tables that run over pages, a missing picture, empty fields, one
slide that is too full on purpose, unicode and quotes); the pictures are made here.
"""
from __future__ import annotations

import base64
import datetime
import importlib.util
import io
import random
import re
import sys
import time
import zipfile
from pathlib import Path

import pytest
from PIL import Image, ImageFont
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.ns import qn

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import pptx_export as px  # noqa: E402

EMU = 914400
WHEN = datetime.datetime(2026, 11, 16, 19, 30)
CASE = "Late deliveries"
FORBIDDEN = ("p-value", "significant", "standard error", "null", "simpson", "blend")
ARIAL = [("/System/Library/Fonts/Supplemental/Arial.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
         ("/Library/Fonts/Arial.ttf", "/Library/Fonts/Arial Bold.ttf"),
         ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"),
         ("/usr/share/fonts/truetype/msttcorefonts/Arial.ttf", "/usr/share/fonts/truetype/msttcorefonts/Arial_Bold.ttf")]


def _demo():
    spec = importlib.util.spec_from_file_location("auger_demo_deck", ROOT / "tools" / "demo_deck.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def png(width: int, height: int, color=(42, 120, 214)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (width, height), color).save(out, "PNG")
    return out.getvalue()


# The pictures: two in the slots' own 5:3 shape, one square, one very wide; ch3 has none.
PICTURES = {"ch1": (600, 360), "ch2": (500, 300), "ch4": (300, 300), "ch5": (800, 200)}


@pytest.fixture(scope="module")
def fixture():
    deck, charts, _ = _demo().worst_case()
    return deck, charts, {cid: png(*size) for cid, size in PICTURES.items()}


@pytest.fixture(scope="module")
def data(fixture) -> bytes:
    deck, charts, images = fixture
    return px.build_pptx(deck, charts, images, case_name=CASE, when=WHEN)


@pytest.fixture(scope="module")
def prs(data):
    return Presentation(io.BytesIO(data))


@pytest.fixture(scope="module")
def pages(fixture):
    deck, charts, _ = fixture
    return px.deck_pages(deck, charts)


def build(slides, charts=None, images=None, **more) -> bytes:
    return px.build_pptx({"title": "T", "slides": slides}, charts or {}, images or {},
                         case_name=more.pop("case_name", CASE), when=more.pop("when", WHEN), **more)


def reopen(data: bytes):
    return Presentation(io.BytesIO(data))


def shape_named(slide, name):
    found = [s for s in slide.shapes if s.name == name]
    return found[0] if found else None


def text_of(slide, name) -> str:
    shape = shape_named(slide, name)
    return shape.text_frame.text if shape is not None else ""


def flat(boxes) -> dict:
    """Every box and every part of a box by name."""
    out = {}
    for box in boxes:
        out[box["name"]] = box
        for part in box.get("parts", ()):
            out[part["name"]] = part
    return out


def box_for(shape_name: str, named: dict) -> dict:
    hits = [n for n in named if shape_name == n or shape_name.startswith(n + " ")]
    assert hits, f"shape {shape_name!r} belongs to no box"
    return named[max(hits, key=len)]


def emu_rect(box) -> tuple[int, int, int, int]:
    return (round(box["x"] * EMU), round(box["y"] * EMU), round((box["x"] + box["w"]) * EMU),
            round((box["y"] + box["h"]) * EMU))


def runs_of(slide):
    """(shape name, run) for every run of text on a slide, table cells included."""
    for shape in slide.shapes:
        if shape.has_text_frame:
            for paragraph in shape.text_frame.paragraphs:
                for run in paragraph.runs:
                    yield shape.name, run
        if getattr(shape, "has_table", False) and shape.has_table:
            for row in shape.table.rows:
                for cell in row.cells:
                    for paragraph in cell.text_frame.paragraphs:
                        for run in paragraph.runs:
                            yield shape.name, run


# ------------------------------------------------------------------ the file as a whole

def test_slide_size_is_13_333_by_7_5_inches_in_emu(prs, data):
    assert (prs.slide_width, prs.slide_height) == (12192000, 6858000)
    xml = zipfile.ZipFile(io.BytesIO(data)).read("ppt/presentation.xml").decode()
    assert '<p:sldSz cx="12192000" cy="6858000"/>' in xml       # and no leftover type="screen4x3"


def test_slide_count_and_order(prs, pages, fixture):
    deck = fixture[0]
    labels = [text_of(slide, "page") for slide in prs.slides]
    assert labels == ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11",
                      "A1", "A2", "A3 (1 of 2)", "A3 (2 of 2)", "A4", "A5", "A6"]
    assert len(prs.slides) == len(pages) == 18
    assert [p["page"] for p in pages] == labels
    # the headlines come out in document order, the continuation page repeating its question
    wanted = [px.slide_boxes(p)[1]["text"] for p in pages]
    assert [text_of(slide, "title") for slide in prs.slides] == wanted
    assert wanted[0].startswith("Fix Kestrel Logistics out of Reno")
    assert wanted[13] == wanted[14] == "What was wrong with the data, and what did I do?"
    assert [p.get("id", "") for p in pages[:10]] == [s["id"] for s in deck["slides"][:10]]


def test_main_slides_come_before_the_appendix_whatever_the_input_order():
    slides = [{"id": "A1", "group": "appendix", "title": "Backup"}, {"id": "s1", "group": "main", "title": "One"},
              {"id": "x", "group": "appendix", "title": "More backup"}, {"id": "s2", "title": "Two"}]
    out = reopen(build(slides))
    assert [(text_of(s, "page"), text_of(s, "title")) for s in out.slides] == [
        ("1", "One"), ("2", "Two"), ("A1", "Backup"), ("A2", "More backup")]


def test_no_placeholders_and_blank_layout(prs):
    for slide in prs.slides:
        assert slide.slide_layout.name == "Blank"
        assert not [s.name for s in slide.shapes if s.is_placeholder]
        assert len(slide.placeholders) == 0


def test_every_shape_is_inside_the_slide_and_inside_its_box(prs, pages):
    seen = 0
    for slide, page in zip(prs.slides, pages):
        named = flat(px.slide_boxes(page))
        names = [s.name for s in slide.shapes]
        assert len(names) == len(set(names)), names
        for shape in slide.shapes:
            left, top, right, bottom = shape.left, shape.top, shape.left + shape.width, shape.top + shape.height
            assert 0 <= left <= right <= prs.slide_width and 0 <= top <= bottom <= prs.slide_height, shape.name
            box = box_for(shape.name, named)
            assert not box["empty"], shape.name
            x0, y0, x1, y1 = emu_rect(box)
            assert x0 <= left and right <= x1 and y0 <= top and bottom <= y1, (page["page"], shape.name)
            seen += 1
    assert seen > 150


def test_boxes_stay_inside_the_slide_margins(pages):
    for page in pages:
        for box in flat(px.slide_boxes(page)).values():
            # 12.74: the design's half-width boxes are 6.82 + 5.92, a hundredth past the 12.73 margin
            assert 0.6 - 1e-9 <= box["x"] and box["x"] + box["w"] <= 12.74 + 1e-9, (page["page"], box["name"])
            assert 0.2 - 1e-9 <= box["y"] and box["y"] + box["h"] <= 7.15 + 1e-9, (page["page"], box["name"])


def test_arial_size_and_colour_on_every_run(prs, pages):
    count = 0
    for slide, page in zip(prs.slides, pages):
        named = flat(px.slide_boxes(page))
        for name, run in runs_of(slide):
            assert run.font.name == "Arial", (page["page"], name)
            assert run.font.size is not None and run.font.bold is not None, (page["page"], name)
            assert isinstance(run.font.color.rgb, RGBColor), (page["page"], name)
            assert 10 <= run.font.size.pt <= 54
            box = named.get(name)
            if box is not None and box.get("paras"):
                assert run.font.size.pt in {p["font_pt"] for p in box["paras"]}, (page["page"], name)
            count += 1
    assert count > 300


def test_text_boxes_wrap_do_not_resize_and_have_no_insets(prs):
    count = 0
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.shape_type != MSO_SHAPE_TYPE.TEXT_BOX:
                continue
            frame = shape.text_frame
            assert frame.word_wrap is True, shape.name
            assert frame.auto_size == MSO_AUTO_SIZE.NONE, shape.name
            assert (frame.margin_left, frame.margin_right, frame.margin_top, frame.margin_bottom) == (0, 0, 0, 0)
            # top-anchored everywhere; only the takeaway strip centres its text in its band
            assert frame.vertical_anchor == (MSO_ANCHOR.MIDDLE if shape.name == "strip text" else MSO_ANCHOR.TOP)
            assert frame.text.strip(), shape.name                # an empty field is not drawn at all
            count += 1
    assert count > 80


def test_headline_sizes(prs):
    sizes = {text_of(s, "page"): shape_named(s, "title").text_frame.paragraphs[0].runs[0].font.size.pt
             for s in prs.slides if shape_named(s, "title") is not None}
    assert sizes["2"] == 28                      # 84 characters: two lines at 28 pt
    assert sizes["1"] == 24                      # 129 characters: three lines at 28 pt, two at the 24 pt floor
    assert sizes["9"] == 24                      # too long even then: cut at 24 pt
    assert text_of(prs.slides[8], "title").endswith("\u2026")
    assert all(shape_named(s, "title").text_frame.paragraphs[0].runs[0].font.bold for s in prs.slides
               if shape_named(s, "title") is not None)


def test_hairline_under_every_headline(prs):
    for slide in prs.slides:
        rule = shape_named(slide, "rule")
        assert rule is not None and rule.shape_type == MSO_SHAPE_TYPE.LINE
        assert (rule.left, rule.top, rule.width, rule.height) == (round(0.6 * EMU), round(1.58 * EMU),
                                                                 round(12.73 * EMU) - round(0.6 * EMU), 0)
        assert str(rule.line.color.rgb) == "D9DCE1"
        assert rule._element.find(qn("p:style")) is None          # nothing inherited from the theme


def test_source_line_and_page_number(prs):
    for slide in prs.slides:
        assert text_of(slide, "page")                             # a page number on every slide
        page = shape_named(slide, "page")
        assert page.left + page.width == round(12.73 * EMU)       # right edge fixed, text right-aligned
        assert page.text_frame.paragraphs[0].alignment == PP_ALIGN.RIGHT
    by_page = {text_of(s, "page"): text_of(s, "source") for s in prs.slides}
    assert by_page["2"] == "Source: shipments_carriers, 22,600 rows, Feb 2 - Mar 29 2026"     # "auto"
    assert by_page["3"] == ("Source: Late rate by carrier, Reno lanes, Mar 9 - Mar 29; "
                            "shipments_carriers, 22,600 rows, Feb 2 - Mar 29 2026")           # subtitle, then source
    assert by_page["8"].count("Source:") == 1 and "invoices, 9,114 rows" in by_page["8"]
    assert by_page["1"].startswith("Source: shipments_carriers (shipments_q1.xlsx)")          # typed by hand
    assert by_page["A2"] == "" and by_page["10"] == ""            # no source: nothing is drawn
    assert by_page["A3 (1 of 2)"] == by_page["A3 (2 of 2)"] == ""


def test_core_properties(prs):
    props = prs.core_properties
    assert props.title == "Late deliveries"
    assert props.author == "Auger" and props.last_modified_by == "Auger"
    assert props.subject == CASE
    assert props.comments == "" and "python-pptx" not in (props.comments or "")
    stamp = WHEN.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    assert props.created == stamp and props.modified == stamp


def test_core_properties_follow_the_arguments():
    out = reopen(px.build_pptx({"slides": [{}]}, {}, {}, case_name="Port delays", author="M. Mikol",
                               when=datetime.datetime(2026, 1, 2, 3, 4, tzinfo=datetime.timezone.utc)))
    props = out.core_properties
    assert (props.title, props.author, props.last_modified_by) == ("Port delays", "M. Mikol", "M. Mikol")
    assert props.created == datetime.datetime(2026, 1, 2, 3, 4)
    long = reopen(px.build_pptx({"title": "x" * 400}, {}, {}, case_name="c", when=WHEN, author="a" * 400))
    assert len(long.core_properties.title) == 255 and len(long.core_properties.author) == 255


def test_layouts_and_theme_suit_a_wide_slide(prs, data):
    for holder in [prs.slide_master, *prs.slide_layouts]:
        for shape in holder.shapes:
            assert shape.left >= 0 and shape.left + shape.width <= prs.slide_width, (holder.name, shape.name)
    package = zipfile.ZipFile(io.BytesIO(data))
    theme = package.read("ppt/theme/theme1.xml").decode()
    assert '<a:latin typeface="Arial"' in theme and "Calibri" not in theme
    # the template's preview picture (a blank 4:3 slide) does not travel with the deck
    assert not [n for n in package.namelist() if "thumbnail" in n]
    assert "thumbnail" not in package.read("_rels/.rels").decode()


# ------------------------------------------------------------------------------- layouts

def boxes_by_name(slide: dict) -> dict:
    return flat(px.slide_boxes(slide))


def rect(box) -> tuple:
    return (box["x"], box["y"], box["w"], box["h"])


def test_geometry_of_what_every_slide_has():
    named = boxes_by_name({"kicker": "k", "title": "t", "source": "s", "page": "1"})
    assert rect(named["kicker"]) == (0.6, 0.20, 12.13, 0.22)
    assert rect(named["title"]) == (0.6, 0.45, 12.13, 1.05)
    assert rect(named["rule"]) == (0.6, 1.58, 12.13, 0.0)
    assert rect(named["source"]) == (0.6, 6.85, 11.2, 0.30)
    assert rect(named["page"]) == (12.13, 6.85, 0.6, 0.30) and named["page"]["align"] == "right"
    assert named["kicker"]["text"] == "K" and named["kicker"]["font_pt"] == 10
    assert (named["source"]["font_pt"], named["page"]["font_pt"]) == (10, 10)


def test_geometry_of_each_layout():
    numbers = boxes_by_name({"layout": "numbers"})
    assert [rect(numbers[f"tile {i}"]) for i in (1, 2, 3)] == [(0.6, 1.8, 3.84, 2.1), (4.74, 1.8, 3.84, 2.1),
                                                               (8.88, 1.8, 3.84, 2.1)]
    assert rect(numbers["math"]) == (0.6, 4.05, 12.13, 0.40)
    assert rect(numbers["bullets"]) == (0.6, 4.60, 12.13, 2.00)
    assert "strip" not in numbers

    chart = boxes_by_name({"layout": "chart"})
    assert rect(chart["chart 1"]) == (0.6, 1.80, 8.0, 4.80)
    assert rect(chart["callout"]) == (8.9, 1.80, 3.83, 1.50) and chart["callout"]["bar"]["w"] == 0.06
    assert rect(chart["bullets"]) == (8.9, 3.55, 3.83, 3.05)

    two = boxes_by_name({"layout": "two_charts"})
    assert [rect(two[f"subhead {i}"]) for i in (1, 2)] == [(0.6, 1.80, 5.92, 0.35), (6.82, 1.80, 5.92, 0.35)]
    assert [rect(two[f"chart {i}"]) for i in (1, 2)] == [(0.6, 2.20, 5.92, 3.55), (6.82, 2.20, 5.92, 3.55)]
    assert rect(two["strip"]) == (0.6, 5.95, 12.13, 0.65)

    table = boxes_by_name({"layout": "table"})
    assert rect(table["table"]) == (0.6, 1.80, 12.13, 4.00) and rect(table["strip"]) == (0.6, 5.95, 12.13, 0.65)
    appendix = boxes_by_name({"layout": "table", "group": "appendix"})
    assert rect(appendix["table"]) == (0.6, 1.80, 12.13, 4.80) and "strip" not in appendix

    plan = boxes_by_name({"layout": "plan"})
    assert rect(plan["table"]) == (0.6, 1.80, 12.13, 4.00) and plan["table"]["field"] == "plan"

    columns = boxes_by_name({"layout": "two_columns"})
    assert [rect(columns[f"subhead {i}"]) for i in (1, 2)] == [(0.6, 1.80, 5.92, 0.40), (6.82, 1.80, 5.92, 0.40)]
    assert [rect(columns[f"column {i}"]) for i in (1, 2)] == [(0.6, 2.30, 5.92, 3.45), (6.82, 2.30, 5.92, 3.45)]
    assert rect(columns["strip"]) == (0.6, 5.95, 12.13, 0.65)


def test_every_chart_slot_is_five_by_three():
    for layout in ("chart", "two_charts"):
        for box in px.slide_boxes({"layout": layout}):
            if box["kind"] == "chart":
                assert abs(box["w"] / box["h"] - 5 / 3) < 0.002


def test_box_kinds_and_keys(pages):
    kinds = {"kicker", "title", "chart", "callout", "bullets", "tile", "math", "table", "strip", "source", "page",
             "subhead", "column", "rule"}
    seen = set()
    for page in pages:
        for box in px.slide_boxes(page):
            assert box["kind"] in kinds
            assert {"kind", "name", "field", "x", "y", "w", "h", "empty"} <= set(box)
            seen.add(box["kind"])
            for target in box.get("parts", [box] if "paras" in box else []):
                assert {"text", "font_pt", "bold", "color", "align", "paras"} <= set(target)
                assert target["text"] == "\n".join(p["text"] for p in target["paras"])
                assert target["empty"] == (target["text"] == "")
    assert seen == kinds


def test_type_sizes_follow_the_design(pages):
    by_page = {p["page"]: flat(px.slide_boxes(p)) for p in pages}
    one, two, five, six = by_page["1"], by_page["2"], by_page["5"], by_page["6"]
    assert [one[f"tile {i} number"]["font_pt"] for i in (1, 2, 3)] == [44, 44, 44]    # "94% -> 87%" is 9 characters
    assert (one["tile 1 label"]["font_pt"], one["tile 1 basis"]["font_pt"]) == (14, 12)
    assert one["bullets"]["font_pt"] == 18 and two["bullets"]["font_pt"] == 16
    assert two["callout number"]["font_pt"] == 40 and two["callout number"]["color"] == "#2A78D6"
    assert by_page["3"]["subhead 1"]["font_pt"] == 14 and six["subhead 1"]["font_pt"] == 16
    assert five["table"]["font_pt"] == 14 and by_page["A3 (1 of 2)"]["table"]["font_pt"] in (11, 12)
    assert boxes_by_name({"tiles": [{"value": "61%"}, {"value": "$1.2M"}]})["tile 1 number"]["font_pt"] == 54
    assert all(not px.slide_boxes(p)[i].get("warnings") for p in pages[:8] for i in range(len(px.slide_boxes(p))))


def test_empty_fields_draw_nothing_and_nothing_moves(prs, pages):
    only_headline, nothing = prs.slides[9], prs.slides[10]
    assert sorted(s.name for s in only_headline.shapes) == ["page", "rule", "title"]
    assert sorted(s.name for s in nothing.shapes) == ["page", "rule"]
    full = {"layout": "chart", "kicker": "k", "title": "t", "charts": ["c"], "callout": {"number": "1", "text": "x"},
            "bullets": ["a", "b", "c"], "source": "s", "page": "1"}
    bare = {"layout": "chart", "bullets": ["a"], "page": "1"}
    a, b = boxes_by_name(full), boxes_by_name(bare)
    assert {n: rect(v) for n, v in a.items()} == {n: rect(v) for n, v in b.items()}
    assert [n for n, v in b.items() if not v["empty"]] == ["rule", "bullets", "page"]
    out = reopen(build([bare]))
    assert sorted(s.name for s in out.slides[0].shapes) == ["bullets", "page", "rule"]
    assert shape_named(out.slides[0], "bullets").top == round(3.55 * EMU)


def test_bullets_are_real_bullets_in_one_text_box(prs):
    shape = shape_named(prs.slides[1], "bullets")
    paragraphs = shape.text_frame.paragraphs
    assert [p.text for p in paragraphs] == [
        "Where: Kestrel out of Reno runs 47% late vs 6% elsewhere (2,570 shipments).",
        "When: since March 9, 9 of 10 weeks are worse than the typical week before.",
        "Not: region, product family and weekday all show gaps under 2 points."]
    for i, paragraph in enumerate(paragraphs):
        props = paragraph._p.pPr
        assert props.get("marL") == str(round(0.22 * EMU)) and props.get("indent") == str(-round(0.22 * EMU))
        assert props.find(qn("a:buChar")).get("char") == "\u2022"
        assert props.find(qn("a:buFont")).get("typeface") == "Arial"
        assert (paragraph.space_before.pt if paragraph.space_before else 0) == (6 if i else 0)


def test_callout_and_strip_have_their_fill_and_accent(prs):
    driver = prs.slides[1]
    assert str(shape_named(driver, "callout").fill.fore_color.rgb) == "F2F4F7"
    bar = shape_named(driver, "callout bar")
    assert str(bar.fill.fore_color.rgb) == "2A78D6" and bar.width == round(8.96 * EMU) - round(8.9 * EMU)
    assert bar.left == shape_named(driver, "callout").left and bar.height == shape_named(driver, "callout").height
    assert text_of(driver, "callout number") == "41 points"
    strip = shape_named(prs.slides[2], "strip")
    assert str(strip.fill.fore_color.rgb) == "F2F4F7" and strip._element.find(qn("p:style")) is None
    assert text_of(prs.slides[2], "strip text").startswith("Takeaway: one carrier on one origin")
    assert shape_named(prs.slides[7], "strip") is None            # an empty strip is not drawn


def test_two_columns_bold_line_then_plain_line(prs):
    left = shape_named(prs.slides[5], "column 1")
    lines = [(p.text, p.runs[0].font.bold) for p in left.text_frame.paragraphs]
    assert len(lines) == 6 and [bold for _, bold in lines] == [True, False] * 3
    assert lines[0][0] == "The backup carriers may not have room for 12 more lanes"
    assert lines[1][0].startswith("How I\u2019d check: ask both for committed weekly loads")
    assert (text_of(prs.slides[5], "subhead 1"), text_of(prs.slides[5], "subhead 2")) == ("Risks", "Next steps")


# -------------------------------------------------------------------------------- tables

def table_of(slide):
    shape = shape_named(slide, "table")
    assert shape is not None and shape.has_table
    return shape, shape.table


def cells_of(table) -> list[list[str]]:
    return [[cell.text_frame.text for cell in row.cells] for row in table.rows]


def test_plan_table_is_native_unbanded_and_filled(prs, fixture):
    slide = prs.slides[4]
    shape, table = table_of(slide)
    assert table.horz_banding is False and table.vert_banding is False and table.first_row is True
    plan = fixture[0]["slides"][4]["plan"]
    assert cells_of(table) == [["#", "Action", "Owner", "When", "KPI"]] + [
        [str(i + 1), r["action"], r["owner"], r["when"], r["kpi"]] for i, r in enumerate(plan)]
    assert [round(c.width / EMU, 2) for c in table.columns] == [0.45, 4.90, 2.10, 1.50, 3.18]
    assert [round(r.height / EMU, 2) for r in table.rows] == [0.40, 0.90, 0.90, 0.90, 0.90]
    assert (shape.left, shape.top, shape.width) == (round(0.6 * EMU), round(1.8 * EMU),
                                                    round(12.73 * EMU) - round(0.6 * EMU))
    assert shape.height == sum(r.height for r in table.rows) <= round(4.0 * EMU)
    for i, row in enumerate(table.rows):
        for j, cell in enumerate(row.cells):
            assert cell.fill.type is not None and str(cell.fill.fore_color.rgb) == "FFFFFF"
            assert cell.vertical_anchor == MSO_ANCHOR.TOP and cell.margin_left == 0
            assert cell.margin_right == (0 if j == 4 else round(0.20 * EMU))
            for paragraph in cell.text_frame.paragraphs:
                end = paragraph._p.find(qn("a:endParaRPr"))        # so an empty cell is no taller than its row
                assert end is not None and end.get("sz") == "1400"
                for run in paragraph.runs:
                    assert (run.font.name, run.font.size.pt, run.font.bold) == ("Arial", 14, i == 0)
                    assert str(run.font.color.rgb) == ("5F6672" if i == 0 else "1A1A1A")


def test_one_hairline_under_the_table_header(prs):
    for index in (4, 6, 11, 12, 13, 14, 15, 16):
        slide = prs.slides[index]
        shape, table = table_of(slide)
        lines = [s for s in slide.shapes if s.shape_type == MSO_SHAPE_TYPE.LINE and s.name != "rule"]
        assert [s.name for s in lines] == ["table rule"]
        rule = lines[0]
        assert (rule.left, rule.width, rule.height) == (shape.left, shape.width, 0)
        assert rule.top == shape.top + table.rows[0].height
        assert str(rule.line.color.rgb) == "D9DCE1"
    assert not [s for s in prs.slides[0].shapes if s.name == "table rule"]


def test_main_table_one_line_rows_and_number_columns(prs, pages):
    shape, table = table_of(prs.slides[6])
    rows = cells_of(table)
    assert rows[0] == ["Lane", "Shipments", "Late", "Late rate", "Share of late", "Typical delay"]
    assert rows[1] == ["Reno \u2192 Sacramento", "412", "221", "54%", "18%", "2 days"] and len(rows) == 9
    assert [round(r.height / EMU, 2) for r in table.rows] == [0.40] + [0.45] * 8
    assert shape.height == round(4.0 * EMU)                       # header 0.40 + 8 rows x 0.45 fills the box
    box = flat(px.slide_boxes(pages[6]))["table"]
    assert box["align"] == ["left", "right", "right", "right", "right", "left"]
    left, right = PP_ALIGN.LEFT, PP_ALIGN.RIGHT
    assert [c.text_frame.paragraphs[0].alignment for c in table.rows[2].cells] == [left, right, right, right,
                                                                                  right, left]
    assert abs(sum(box["col_w"]) - 12.13) < 1e-6 and sum(c.width for c in table.columns) == shape.width


def test_long_appendix_table_continues_on_a_second_page(prs, fixture, pages):
    source = fixture[0]["slides"][13]
    assert source["id"] == "A3" and len(source["table"]["rows"]) == 9
    first, second = cells_of(table_of(prs.slides[13])[1]), cells_of(table_of(prs.slides[14])[1])
    assert first[0] == second[0] == source["table"]["columns"]              # the header is repeated
    assert first[1:] + second[1:] == source["table"]["rows"]                # every row once, in order, uncut
    assert len(first) > 1 and len(second) > 1
    assert (pages[13]["part"], pages[13]["parts"], pages[14]["part"], pages[14]["number"]) == (1, 2, 2, "A3")
    for index in (13, 14):
        shape, table = table_of(prs.slides[index])
        assert shape.top + shape.height <= round(6.6 * EMU)                 # inside the 4.80 in appendix box
        assert all(round(r.height / EMU, 2) in (0.40, 0.45, 0.60, 0.80, 1.00) for r in table.rows)
    wide = shape_named(prs.slides[13], "page")
    assert wide.width > round(0.6 * EMU) and wide.left >= round(11.9 * EMU)  # the label box grew to the left


def test_table_rows_are_tall_enough_for_their_text(pages):
    """Cell budgets stop rows growing: lines x 1.2 x size, plus the cell margins, fit the row."""
    for page in pages:
        for box in px.slide_boxes(page):
            if box["kind"] != "table" or box["empty"]:
                continue
            assert box["table_h"] <= box["h"] + 1e-6
            for row in [box["header"]] + box["rows"]:
                for j, text in enumerate(row["cells"]):
                    inner = box["col_w"][j] - box["pad_right"]
                    lines = len(px._wrap(text, inner, box["font_pt"], row is box["header"]))
                    need = lines * 1.2 * box["font_pt"] / 72 + row["pad_top"] + box["pad_bottom"]
                    assert need <= row["h"] + 1e-6, (page["page"], text)


def test_many_rows_and_columns_never_overflow_the_page():
    table = {"columns": [f"Column {i}" for i in range(12)],
             "rows": [[f"row {r} cell {c} " + "word " * (r % 5) for c in range(12)] for r in range(40)]}
    slide = {"id": "t", "layout": "table", "title": "Big", "table": table}
    out = reopen(build([slide]))
    assert len(out.slides) > 1
    labels = [text_of(s, "page") for s in out.slides]
    assert labels[0] == f"1 (1 of {len(labels)})" and labels[-1] == f"1 ({len(labels)} of {len(labels)})"
    total = 0
    for s in out.slides:
        shape, tbl = table_of(s)
        assert len(tbl.columns) == 8 and shape.top + shape.height <= round(5.8 * EMU)
        total += len(tbl.rows) - 1
    assert total == 40
    notes = [w["text"] for w in px.check_fit({"slides": [slide]}, {})]
    assert any("12 columns" in t for t in notes) and any("more than fit on one slide" in t for t in notes)


def test_plan_rows_by_count():
    def heights(n):
        slide = {"layout": "plan", "plan": [{"action": f"Action {i}", "owner": "Owner", "when": "By May", "kpi": "x"}
                                            for i in range(n)]}
        out = reopen(build([slide]))
        return [[round(r.height / EMU, 2) for r in table_of(s)[1].rows][1:] for s in out.slides]
    assert heights(1) == [[1.20]] and heights(3) == [[1.20] * 3] and heights(4) == [[0.90] * 4]
    assert heights(6) == [[0.60] * 6]
    assert heights(7) == [[0.90] * 4, [0.90] * 3]                # more than six rows run over two pages
    ghost = {"layout": "plan", "plan": [{"action": "", "owner": "", "when": "", "kpi": ""}] * 3}
    assert shape_named(reopen(build([ghost])).slides[0], "table") is None    # unfilled rows are not exported


def test_unicode_and_quotes_survive(prs):
    rows = cells_of(table_of(prs.slides[16])[1])
    assert rows[3][0] == "Cost of late (\u7269\u6d41\u30b3\u30b9\u30c8)"
    assert rows[4] == ["Z\u00fcrich & S\u00f8n \u201cna\u00efve\u201d caf\u00e9 \U0001F69A", "\u20ac1.250,00 \u2265 \u00a5150", "n/a",
                       "Quotes: \"straight\", 'single', \u2018curly\u2019 <tag> & ampersand"]
    assert "\u201cThe step is far outside the normal week-to-week wobble" in text_of(prs.slides[11], "strip text")
    assert text_of(prs.slides[0], "tile 1 number") == "94% \u2192 87%"


def test_odd_values_are_cleaned_not_fatal():
    slide = {"layout": "numbers", "title": "Tabs\tand\nnew lines " + chr(0) + chr(11) + "and" + chr(0xD800) + " odd marks",
             "kicker": 2026, "tiles": [{"label": None, "value": 61, "basis": 0.5}], "math": 12.0,
             "bullets": "first\nsecond", "source": chr(0xFEFF) + "Source: x"}
    out = reopen(build([slide]))
    s = out.slides[0]
    assert text_of(s, "title") == "Tabs and new lines and odd marks"
    assert (text_of(s, "kicker"), text_of(s, "tile 1 number"), text_of(s, "tile 1 basis")) == ("2026", "61", "0.5")
    assert text_of(s, "math") == "12" and text_of(s, "source") == "Source: x"
    assert [p.text for p in shape_named(s, "bullets").text_frame.paragraphs] == ["first", "second"]


# ------------------------------------------------------------------------------ pictures

def test_pictures_keep_their_shape_and_sit_in_the_middle(prs, pages):
    seen = {}
    for slide, page in zip(prs.slides, pages):
        named = flat(px.slide_boxes(page))
        for shape in slide.shapes:
            if shape.shape_type != MSO_SHAPE_TYPE.PICTURE:
                continue
            box = named[shape.name]
            px_w, px_h = PICTURES[box["chart"]]
            assert abs((shape.width / shape.height) / (px_w / px_h) - 1) < 0.01, box["chart"]
            x0, y0, x1, y1 = emu_rect(box)
            assert x0 <= shape.left and shape.left + shape.width <= x1
            assert y0 <= shape.top and shape.top + shape.height <= y1
            assert abs((shape.left - x0) - (x1 - shape.left - shape.width)) <= 1      # centred left to right
            assert abs((shape.top - y0) - (y1 - shape.top - shape.height)) <= 1       # and top to bottom
            assert shape.width == x1 - x0 or abs(shape.height - (y1 - y0)) <= 1        # as large as fits
            assert (shape.crop_left, shape.crop_right, shape.crop_top, shape.crop_bottom) == (0, 0, 0, 0)
            seen[box["chart"]] = (shape.width == x1 - x0, abs(shape.height - (y1 - y0)) <= 1)
    assert set(seen) == set(PICTURES)
    assert seen["ch4"] == (False, True)        # square: full height, narrower than the slot
    assert seen["ch5"] == (True, False)        # very wide: full width, shorter than the slot
    assert seen["ch1"] == (True, True)         # a 5:3 picture fills the 8.0 x 4.8 slot exactly
    assert seen["ch2"][1]                      # and the 5.92 x 3.55 slot to its full height


def test_picture_carries_the_chart_headline_as_its_description(prs):
    picture = shape_named(prs.slides[1], "chart 1")
    assert picture._element.nvPicPr.cNvPr.get("descr") == (
        "Kestrel out of Reno is late 47% of the time, 41 points above the rest")


def test_missing_picture_gets_a_plain_panel_not_a_hole(prs):
    slide = prs.slides[2]
    assert shape_named(slide, "chart 1").shape_type == MSO_SHAPE_TYPE.PICTURE
    assert shape_named(slide, "chart 2") is None
    assert shape_named(slide, "chart 2 missing") is not None
    words = text_of(slide, "chart 2 missing text")
    assert "Chart not shown" in words and "stepped up in the week of March 9" in words
    assert "Export the deck again" in words


def test_pictures_as_data_urls_and_broken_pictures():
    good = png(50, 30)
    images = {"a": "data:image/png;base64," + base64.b64encode(good).decode(), "b": b"not a picture at all",
              "c": good[:40], "d": None, "e": 12, "f": "data:image/png;base64,@@@"}
    slides = [{"layout": "two_charts", "charts": [x, y]} for x, y in (("a", "b"), ("c", "d"), ("e", "f"))]
    out = reopen(build(slides, images=images))
    kinds = [[(s.name, s.shape_type == MSO_SHAPE_TYPE.PICTURE) for s in slide.shapes if s.name.startswith("chart")]
             for slide in out.slides]
    assert kinds[0][0] == ("chart 1", True)
    assert [n for n, _ in kinds[0][1:]] == ["chart 2 missing", "chart 2 missing text"]
    assert all(not is_picture for _, is_picture in kinds[1] + kinds[2])
    assert len(kinds[1]) == len(kinds[2]) == 4


# --------------------------------------------------------------------------------- notes

def notes_of(slide) -> list[str]:
    return [p.text for p in slide.notes_slide.notes_text_frame.paragraphs]


def test_speaker_notes_blocks(prs):
    assert notes_of(prs.slides[0]) == [
        "SAY",
        "On-time delivery fell seven points in March, and one carrier on one origin explains most of it. "
        "Fixing Kestrel out of Reno is worth about $1.2M a year.",
        "",
        "NUMBERS",
        "On-time 93.8% \u2192 86.9%: delivered on or before the promised date \u00f7 all delivered shipments.",
        "22,600 shipments, Feb 2 \u2013 Mar 29 2026, cancelled orders excluded.",
        "",
        "ASSUMPTIONS",
        "A late shipment costs $950 (my estimate from the penalty clause).",
        "No seasonal swing: eight weeks scaled to a year.",
        "",
        "IF ASKED",
        "Is it noise? \u2192 No: 9 of 10 weeks since are worse than the typical week before \u2192 A1",
        "What did you assume? \u2192 Seven things, two of them numbers \u2192 A2",
    ]
    # written as one text with headings; NUMBERS is filled in from what the slide's chart measures
    assert notes_of(prs.slides[1]) == [
        "SAY",
        "Almost half of Kestrel's Reno shipments arrive late. No other carrier is close.",
        "",
        "NUMBERS",
        "Late rate by carrier, delivered shipments, Mar 9 - Mar 29",
        "shipments_carriers, 22,600 rows, Feb 2 - Mar 29 2026",
        "",
        "ASSUMPTIONS",
        "Blank delivery dates are treated as still in transit.",
        "",
        "IF ASKED",
        "Could it be the lanes, not the carrier? \u2192 Other carriers on the same lanes run 6% \u2192 A4",
    ]
    assert notes_of(prs.slides[11])[:2] == ["SAY", "The fourth check matters most if somebody points at the storm "
                                                   "in the week of March 16."]
    for slide in (prs.slides[0], prs.slides[1], prs.slides[11]):
        for paragraph in slide.notes_slide.notes_text_frame.paragraphs:
            for run in paragraph.runs:
                assert (run.font.name, run.font.size.pt) == ("Arial", 12)
                assert run.font.bold == (run.text in ("SAY", "NUMBERS", "ASSUMPTIONS", "IF ASKED"))


def test_slides_without_notes_have_no_notes_page(prs):
    with_notes = [i for i, slide in enumerate(prs.slides) if slide.has_notes_slide]
    assert with_notes == [0, 1, 11]


def test_notes_master_is_listed_so_quick_look_can_open_the_file(data):
    """python-pptx 1.0.2 leaves p:notesMasterIdLst out; macOS Quick Look hangs on such a file."""
    package = zipfile.ZipFile(io.BytesIO(data))
    xml = package.read("ppt/presentation.xml").decode()
    listed = re.search(r'<p:notesMasterIdLst><p:notesMasterId r:id="(rId\d+)"/></p:notesMasterIdLst>', xml)
    assert listed and xml.index("</p:sldMasterIdLst>") < listed.start() < xml.index("<p:sldIdLst>")
    rels = package.read("ppt/_rels/presentation.xml.rels").decode()
    assert re.search(rf'Id="{listed.group(1)}"[^>]*notesMasters/notesMaster1\.xml|notesMasters/notesMaster1\.xml"[^>]*'
                     rf'Id="{listed.group(1)}"', rels)
    plain = zipfile.ZipFile(io.BytesIO(build([{"title": "No notes"}]))).read("ppt/presentation.xml").decode()
    assert "notesMasterIdLst" not in plain


def test_notes_in_other_shapes():
    slides = [{"notes": "Just one plain sentence."},
              {"notes": ["First line.", "Second line."]},
              {"notes": "Say: hello\nNumbers changed a lot\nIf asked: why? \u2192 because"},
              {"notes": {"numbers": "61.3% of 4,310", "weird": "kept under say"}},
              {"notes": "   "}, {"notes": None}, {"notes": 7}]
    out = reopen(build(slides))
    assert notes_of(out.slides[0]) == ["SAY", "Just one plain sentence."]
    assert notes_of(out.slides[1]) == ["SAY", "First line.", "Second line."]
    assert notes_of(out.slides[2]) == ["SAY", "hello", "Numbers changed a lot", "", "IF ASKED", "why? \u2192 because"]
    assert notes_of(out.slides[3]) == ["SAY", "kept under say", "", "NUMBERS", "61.3% of 4,310"]
    assert [s.has_notes_slide for s in out.slides] == [True, True, True, True, False, False, True]
    assert notes_of(out.slides[6]) == ["SAY", "7"]


# --------------------------------------------------------------------------- fit and words

def test_check_fit_reports_what_is_too_long(fixture):
    deck, charts, _ = fixture
    found = px.check_fit(deck, charts)
    assert found and all({"slide", "box", "text"} <= set(item) for item in found)
    assert {item["slide"] for item in found} == {"sl9"}                    # only the slide that is too full
    assert {item["box"] for item in found} == {"kicker", "title", "tile", "math", "bullets", "source"}
    by_box = {}
    for item in found:
        by_box.setdefault(item["name"], []).append(item["text"])
    assert by_box["title"] == ["The headline is too long for its space, so the end is cut off in PowerPoint. "
                               "Shorten it."]
    assert any("Only three big numbers fit" in t for t in by_box["tile 3"])
    assert any("shown in smaller type" in t for t in by_box["tile 1"])
    assert by_box["bullets"] == ["The bullets do not all fit: the last 5 are left out of the PowerPoint file. "
                                 "Shorten or remove some."]
    assert all(item["page"] == "9" for item in found)


def test_a_deck_that_fits_reports_nothing(fixture):
    deck, charts, _ = fixture
    fine = {"slides": [s for s in deck["slides"] if s.get("id") != "sl9"]}
    assert px.check_fit(fine, charts) == []
    assert px.check_fit({}, {}) == [] and px.check_fit(None, None) == []


def test_text_that_is_too_long_is_cut_with_an_ellipsis_inside_its_box(prs, pages):
    slide, named = prs.slides[8], flat(px.slide_boxes(pages[8]))
    for name in ("kicker", "title", "math", "source", "tile 1 label", "tile 1 basis", "tile 3 number"):
        assert text_of(slide, name).endswith("\u2026"), name
        assert named[name]["full"].startswith(text_of(slide, name)[:-1].rstrip()), name
    assert text_of(slide, "tile 1 number") == "about $1,178,000 a year"     # made smaller rather than cut
    assert named["tile 1 number"]["font_pt"] == named["tile 2 number"]["font_pt"] == 20
    assert len(shape_named(slide, "bullets").text_frame.paragraphs) == 3    # the first three, whole
    assert shape_named(slide, "tile 4") is None


def test_ten_percent_slack():
    """A line counts as full at 90% of its box, so text that fits here fits in PowerPoint."""
    width_in = 11.2                                              # the source line: one line of 10 pt
    def source(share):
        n = int(width_in * share * 72 / (0.556 * 10))            # "n" is 0.556 of the font size wide in Arial
        return px.slide_boxes({"source": "n" * n})[-2]
    assert "warnings" not in source(0.89) and source(0.89)["text"] == source(0.89)["paras"][0]["text"]
    assert source(0.93)["text"].endswith("\u2026") and "warnings" in source(0.93)


def _arial():
    for regular, bold in ARIAL:
        if Path(regular).exists() and Path(bold).exists():
            return regular, bold
    return None


@pytest.mark.skipif(_arial() is None, reason="needs the Arial font files of the machine")
def test_letter_widths_match_arial():
    regular, bold = _arial()
    sample = ("The quick brown fox jumps over 1,234,567 lazy dogs: 94% \u2192 87% (\u22127 points) \u00d7 $950 = \u20ac1.2M; "
              "\u201cKestrel\u2019s\u201d Z\u00fcrich & S\u00f8n \u2013 caf\u00e9 \u2264 \u2265 \u2026 \u2022 ABCDEFGHIJKLMNOPQRSTUVWXYZ @#/\\|~")
    for path, is_bold in ((regular, False), (bold, True)):
        font = ImageFont.truetype(path, 2048, layout_engine=ImageFont.Layout.BASIC)
        real = font.getlength(sample) / 2048 * 20 / 72            # inches at 20 pt
        assert abs(px._text_w(sample, 20, is_bold) / real - 1) < 0.002
        for ch in sample:
            assert abs(px._text_w(ch, 100, is_bold) - font.getlength(ch) / 2048 * 100 / 72) < 0.002, ch


@pytest.mark.skipif(_arial() is None, reason="needs the Arial font files of the machine")
def test_every_text_fits_its_box_by_the_real_font(pages):
    """Break every text with Arial's real widths at the full box width: it must fit the box."""
    fonts = {False: ImageFont.truetype(_arial()[0], 200, layout_engine=ImageFont.Layout.BASIC),
             True: ImageFont.truetype(_arial()[1], 200, layout_engine=ImageFont.Layout.BASIC)}

    def lines(text, width_in, pt, bold):
        limit, count, used = width_in * 72 / pt * 200, 1, 0.0
        space = fonts[bold].getlength(" ")
        for word in text.split(" "):
            size = fonts[bold].getlength(word)
            if used and used + space + size > limit:
                count, used = count + 1, size
            else:
                used = used + (space if used else 0) + size
        return count

    checked = 0
    for page in pages:
        for box in px.slide_boxes(page):
            for target in box.get("parts", [box] if box.get("paras") else []):
                if target["empty"]:
                    continue
                height = sum(lines(p["text"], target["w"] - p.get("indent", 0), p["font_pt"], p["bold"])
                             * 1.2 * p["font_pt"] + (p.get("space_before_pt", 0) if i else 0)
                             for i, p in enumerate(target["paras"])) / 72
                assert height <= target["h"] + 1e-6, (page["page"], target["name"])
                checked += 1
    assert checked > 100


def test_words_for_the_user_are_plain(fixture, prs):
    deck, charts, _ = fixture
    crowded = {"slides": [{"id": "x", "layout": "two_columns", "title": "t " * 200,
                           "left": {"head": "h " * 80, "items": [{"bold": "b " * 300, "text": "t " * 900}] * 5},
                           "right": {"head": "", "items": [{"bold": "", "text": "word " * 2000}]}, "strip": "s " * 400},
                          {"id": "y", "layout": "chart", "callout": {"number": "9" * 60, "text": "c " * 200},
                           "bullets": ["b " * 400] * 9},
                          {"id": "z", "layout": "two_charts", "subheads": ["s " * 100, "s " * 100]},
                          {"id": "p", "layout": "plan", "plan": [{"action": "a " * 400, "kpi": "k " * 300}] * 9},
                          {"id": "t", "layout": "table", "table": {"columns": ["c " * 60] * 10,
                                                                   "rows": [["w " * 300] * 10] * 30}}]}
    said = [w["text"] for w in px.check_fit(deck, charts) + px.check_fit(crowded, {})]
    said += [px._NOT_VERIFIED, text_of(prs.slides[2], "chart 2 missing text")]
    assert len(set(said)) > 15
    for sentence in said:
        low = sentence.lower()
        assert not any(word in low for word in FORBIDDEN), sentence
        assert sentence[0].isupper() and sentence.rstrip().endswith("."), sentence
    reopen(px.build_pptx(crowded, {}, {}, case_name=CASE, when=WHEN))      # and it still builds


# ---------------------------------------------------------------------- never raising

@pytest.mark.parametrize("deck", [
    None, {}, [], "deck", 7, {"slides": None}, {"slides": []}, {"slides": {}}, {"slides": "x"},
    {"slides": [None, 5, "x", [], {}]}, {"title": None, "slides": [{}]},
    {"slides": [{"layout": layout} for layout in px.LAYOUTS]},
    {"slides": [{"layout": "nonsense", "role": role} for role in ("answer", "driver", "size", "plan", "risks", "?")]},
    {"slides": [{"group": "appendix"}, {"group": "appendix", "layout": "table", "table": {}}]},
])
def test_build_never_raises_on_empty_or_partial_decks(deck):
    out = reopen(px.build_pptx(deck, None, None, case_name="", when=WHEN))
    assert (out.slide_width, out.slide_height) == (12192000, 6858000)
    assert len(out.slides) == len(px.deck_pages(deck))
    px.check_fit(deck, None)


JUNK = [None, "", " ", "text", "a much longer text " * 30, 0, 7, -1.5, float("nan"), float("inf"), True, [], {},
        [None], ["a", None, 3, {"text": "t"}, ["nested"]], {"text": "t"}, {"number": 5, "text": None},
        {"columns": None, "rows": None}, {"columns": ["a", "b"], "rows": [["1"], ["1", "2", "3"], None, "x", {"a": 1}]},
        {"columns": [{"label": "A"}, {"name": "B"}], "rows": [{"A": 1, "B": 2}]},
        {"head": 3, "items": [None, "x", {"bold": 1}, {"text": None}, 5]}, {"items": "one"}, "auto", "A3 (2 of 3)",
        ["ch1", "", None, {"id": "ch2"}], [{"action": "a"}, None, "b", ["x", "y", "z", "w", "v"], {}],
        [{"label": "l"}, "v", 3, None, {"value": "9" * 40}], b"bytes", chr(0) + chr(0x1F69A) + chr(0xD800), 10 ** 30]
FIELDS = ["id", "group", "role", "layout", "kicker", "title", "edited", "tiles", "math", "bullets", "callout", "charts",
          "subheads", "strip", "plan", "left", "right", "table", "source", "notes", "page", "part", "parts", "number"]


def test_build_never_raises_on_any_mix_of_values():
    rng = random.Random(20261116)
    charts = {"ch1": {"headline": "H", "subtitle": "S"}, "ch2": {"source": None}, "": {}, "x": None}
    images = {"ch1": png(40, 24), "ch2": b"junk", "": png(2, 2)}
    for round_no in range(12):
        slides = []
        for _ in range(12):
            slide = {field: rng.choice(JUNK) for field in rng.sample(FIELDS, rng.randint(0, len(FIELDS)))}
            if rng.random() < 0.7:
                slide["layout"] = rng.choice(px.LAYOUTS)
            if rng.random() < 0.3:
                slide["group"] = "appendix"
            slides.append(slide)
        deck = {"title": rng.choice(JUNK), "slides": slides}
        out = reopen(px.build_pptx(deck, charts, images, case_name=rng.choice(["c", "", None, 5]), when=WHEN))
        assert len(out.slides) == len(px.deck_pages(deck, charts)) >= 12
        for slide in out.slides:
            for shape in slide.shapes:
                assert 0 <= shape.left and shape.left + shape.width <= out.slide_width, (round_no, shape.name)
                assert 0 <= shape.top and shape.top + shape.height <= out.slide_height, (round_no, shape.name)
            for name, run in runs_of(slide):
                assert run.font.name == "Arial" and run.font.size is not None
        for item in px.check_fit(deck, charts):
            assert item["text"] and not any(word in item["text"].lower() for word in FORBIDDEN)


def test_charts_may_come_as_the_document_or_a_list():
    slide = {"layout": "chart", "charts": ["ch1"], "source": "auto"}
    spec = {"id": "ch1", "headline": "H", "source": "orders, 10 rows"}
    for charts in ({"ch1": spec}, {"seq": 1, "charts": [spec]}, [spec]):
        out = reopen(build([slide], charts=charts, images={"ch1": png(50, 30)}))
        assert text_of(out.slides[0], "source") == "Source: orders, 10 rows"
    assert text_of(reopen(build([slide], charts={"ch1": {"source": "Source: typed already"}})).slides[0],
                   "source") == "Source: typed already"


def test_a_file_that_does_not_open_again_is_an_export_error(monkeypatch):
    real, calls = px.Presentation, []

    def flaky(*args):
        calls.append(args)
        if args:                                   # the second call is the reopening of the written bytes
            raise ValueError("broken zip")
        return real()
    monkeypatch.setattr(px, "Presentation", flaky)
    with pytest.raises(px.ExportError) as caught:
        build([{"title": "x"}])
    assert len(calls) == 2 and "did not open again" in str(caught.value)
    assert isinstance(caught.value.__cause__, ValueError)


def test_a_file_with_the_wrong_number_of_slides_is_an_export_error(monkeypatch):
    real = px.Presentation

    def short(*args):
        prs = real(*args)
        if args:
            monkeypatch.setattr(type(prs.slides), "__len__", lambda self: 0)
        return prs
    monkeypatch.setattr(px, "Presentation", short)
    with pytest.raises(px.ExportError):
        build([{"title": "x"}])


# --------------------------------------------------------------------- pages, file name, tool

def test_deck_pages_fill_in_number_page_parts_and_source(fixture, pages):
    deck, charts, _ = fixture
    assert [p["number"] for p in pages][-7:] == ["A1", "A2", "A3", "A3", "A4", "A5", "A6"]
    assert all({"number", "page", "part", "parts", "source"} <= set(p) for p in pages)
    assert pages[1]["source"] == "Source: shipments_carriers, 22,600 rows, Feb 2 - Mar 29 2026"
    assert deck["slides"][1]["source"] == "auto" and "page" not in deck["slides"][1]     # the input is not touched
    assert px.deck_pages(pages, charts) == pages                                        # pages pass through as they are
    assert px.deck_pages({"slides": pages}) == pages


def test_one_page_decks_keep_their_labels(fixture, pages):
    _, charts, images = fixture
    for index in (4, 14):
        out = reopen(px.build_pptx({"slides": [pages[index]]}, charts, images, case_name=CASE, when=WHEN))
        assert len(out.slides) == 1 and text_of(out.slides[0], "page") == pages[index]["page"]
    assert cells_of(table_of(reopen(px.build_pptx({"slides": [pages[14]]}, charts, images, case_name=CASE,
                                                  when=WHEN)).slides[0])[1])[1][0] == "Promised dates before the order date"


def test_raw_slide_boxes_without_page_information():
    named = boxes_by_name({"layout": "chart", "source": "auto", "charts": ["ch1"], "title": "T"})
    assert named["page"]["empty"] and named["source"]["empty"] and not named["chart 1"]["empty"]


def test_export_filename():
    assert px.export_filename("Late deliveries", WHEN) == "Late deliveries_20261116_1930.pptx"
    assert px.export_filename('Q3: "ports" / <delays>?', WHEN) == "Q3- -ports- - -delays_20261116_1930.pptx"
    assert px.export_filename("", WHEN) == px.export_filename(None, WHEN) == "deck_20261116_1930.pptx"
    assert len(px.export_filename("x" * 500, WHEN)) == 80 + len("_20261116_1930.pptx")


def test_demo_tool_writes_the_deck_and_one_file_per_page(tmp_path, capsys):
    demo = _demo()
    target = tmp_path / "out" / "demo.pptx"
    assert demo.main([str(target), "--split"]) == 0
    assert len(Presentation(str(target)).slides) == 18
    singles = sorted(tmp_path.glob("out/demo_*.pptx"))
    assert len(singles) == 18
    assert [text_of(Presentation(str(f)).slides[0], "page") for f in singles][11:15] == [
        "A1", "A2", "A3 (1 of 2)", "A3 (2 of 2)"]
    printed = capsys.readouterr().out
    assert "18 pages" in printed and "check: page 9 title" in printed
    assert demo.main([]) == 2


# ------------------------------------------------------ found by attacking the finished module

def test_a_whole_number_too_long_to_write_out_is_dropped_not_fatal():
    huge = 10 ** 5000                                # str() refuses whole numbers of more than 4,300 digits
    slide = {"id": huge, "layout": "numbers", "title": huge, "kicker": -huge, "bullets": [huge, "kept"],
             "tiles": [{"label": "l", "value": huge}], "part": huge, "notes": huge, "source": huge}
    table = {"layout": "table", "table": {"columns": ["a", huge], "rows": [[huge, "x"]]}}
    out = reopen(build([slide, table], charts={"c": {"headline": huge}}))
    first = out.slides[0]
    assert shape_named(first, "title") is None and shape_named(first, "kicker") is None
    assert text_of(first, "tile 1 label") == "l" and shape_named(first, "tile 1 number") is None
    assert [p.text for p in shape_named(first, "bullets").text_frame.paragraphs] == ["kept"]
    assert cells_of(table_of(out.slides[1])[1]) == [["a", ""], ["", "x"]]
    assert px.check_fit({"slides": [slide, table]}, {}) == []


def test_a_very_long_unbroken_string_is_measured_once_not_once_per_line(monkeypatch):
    """A pasted 20,000-letter string used to be measured again for every line it broke into."""
    word = "x" * 20_000
    measured, real = [0], px._units

    def counting(text, bold):
        measured[0] += len(text)
        return real(text, bold)
    monkeypatch.setattr(px, "_units", counting)
    lines = px._wrap(word, 5.92, 12, False)
    assert "".join(lines) == word and len(lines) > 300 and len(set(map(len, lines[:-1]))) == 1
    assert measured[0] <= 3 * len(word)
    measured[0] = 0
    cut = px._clip(word, 5.92, 12, False, 3)
    assert cut.endswith("…") and len(px._wrap(cut, 5.92, 12, False)) == 3
    assert measured[0] <= 6 * len(word)
    monkeypatch.undo()
    started = time.perf_counter()
    slides = [{"layout": layout, "title": word, "kicker": word, "source": word, "strip": word, "math": word,
               "tiles": [{"label": word, "value": word, "basis": word}], "bullets": [word] * 3,
               "callout": {"number": word, "text": word}, "subheads": [word, word],
               "plan": [{"action": word, "owner": word, "when": word, "kpi": word}] * 4,
               "left": {"head": word, "items": [{"bold": word, "text": word}] * 3},
               "table": {"columns": [word] * 3, "rows": [[word] * 3] * 4}, "notes": word}
              for layout in px.LAYOUTS]
    out = reopen(build(slides))
    assert time.perf_counter() - started < 20                    # about 1 s; it did not finish in minutes before
    for slide in out.slides:
        for shape in slide.shapes:
            assert 0 <= shape.left and shape.left + shape.width <= out.slide_width
            assert 0 <= shape.top and shape.top + shape.height <= out.slide_height


def test_cut_text_never_takes_more_lines_than_it_was_given():
    """Ending on a whole word put the ellipsis on a word as wide as its column, which then broke in two."""
    for text, width, pt, lines in [("possible a (about) shipments", 0.9, 14, 3),
                                   ("September manager $1,178,000", 0.9, 12, 3),
                                   ("September Logistics week-to-week", 0.9, 12, 3)]:
        out = px._clip(text, width, pt, False, lines)
        assert out.endswith("…") and text.startswith(out[:-1])
        assert len(px._wrap(out, width, pt, False)) <= lines, text
    assert px._clip("possible a (about) shipments", 0.9, 14, False, 3) == "possible a (about) shipm…"
    # where the whole word does fit, the cut still ends on it
    assert px._clip("Move the worst Reno lanes to the backup carriers now", 2.0, 14, False, 2) == (
        "Move the worst Reno lanes to the…")
    rng = random.Random(11)
    words = ("Wednesday, Transportation manager September shipments Kestrel Logistics week-to-week April 17 at the "
             "latest if possible by the end of the quarter 47% $1,178,000 a year (about) Reno/Sacramento").split(" ")
    for _ in range(3000):
        text = " ".join(rng.choice(words) for _ in range(rng.randint(1, 30)))
        width, pt = rng.choice([0.9, 1.1, 1.3, 1.9, 2.98, 4.7, 5.92]), rng.choice([10, 11, 12, 14, 16, 18])
        bold, lines = rng.random() < 0.3, rng.choice([1, 2, 3, 4])
        out = px._clip(text, width, pt, bold, lines)
        assert len(px._wrap(out, width, pt, bold)) <= lines, (text, width, pt, bold, lines)
        assert out == text or (out.endswith("…") and text.startswith(out[:-1]))


def test_what_is_drawn_is_what_slide_boxes_gives(fixture):
    """build_pptx and check_fit clean a slide once for all its pages; the boxes are those of slide_boxes."""
    deck, charts, _ = fixture
    index = px._chart_index(charts)
    pairs = px._pages(deck, index)
    assert [page for page, _ in pairs] == px.deck_pages(deck, charts)
    for page, cleaned in pairs + px._pages(px.deck_pages(deck, charts), index):      # fresh and ready-made pages
        assert px._boxes(cleaned) == px.slide_boxes(page)
        assert {k: v for k, v in cleaned.items() if k != "_plan"} == px._norm(page)
    first, second = ([b for b in px._boxes(cleaned) if b["kind"] == "table"][0] for _, cleaned in pairs[13:15])
    assert first["col_w"] == second["col_w"] and first["col_w"] is not second["col_w"]   # equal, not shared
    assert first["header"]["cells"] is not second["header"]["cells"]


def test_a_long_table_is_cleaned_and_planned_once_however_many_pages_it_runs_over(monkeypatch):
    """Every continuation page used to plan the whole table again: 2,000 rows took 19 s, now about 2 s."""
    rows = [[f"Finding {i} with a few more words to wrap", "shipments, Delivered", str(i * 37), "Left as it is"]
            for i in range(400)]
    deck = {"slides": [{"id": "A3", "group": "appendix", "layout": "table", "title": "Long",
                        "table": {"columns": ["What I found", "Where", "Rows", "What I did"], "rows": rows}}]}
    calls, real_plan, real_norm = {"plan": 0, "norm": 0}, px._table_plan, px._norm

    def plan(n):
        calls["plan"] += 1
        return real_plan(n)

    def norm(slide):
        calls["norm"] += 1
        return real_norm(slide)
    monkeypatch.setattr(px, "_table_plan", plan)
    monkeypatch.setattr(px, "_norm", norm)
    out = reopen(px.build_pptx(deck, {}, {}, case_name=CASE, when=WHEN))
    assert calls == {"plan": 1, "norm": 1} and len(out.slides) > 40
    assert sum(len(table_of(s)[1].rows) - 1 for s in out.slides) == 400
    labels = [text_of(s, "page") for s in out.slides]
    assert labels[0] == f"A1 (1 of {len(labels)})" and labels[-1] == f"A1 ({len(labels)} of {len(labels)})"
    assert cells_of(table_of(out.slides[-1])[1])[-1][2] == str(399 * 37)
    calls.update(plan=0, norm=0)
    px.check_fit(deck, {})
    assert calls == {"plan": 1, "norm": 1}


def test_a_bare_chart_spec_gives_its_title_as_the_headline():
    """The chart spec of SPEC 9 calls it "title"; the charts document adds "headline", which wins."""
    slides = [{"layout": "two_charts", "charts": ["a", "b"]}, {"layout": "chart", "charts": ["c"]}]
    charts = {"a": {"title": "Late rate by carrier"}, "b": {"title": "Only a title"},
              "c": {"title": "The spec's title", "headline": "The pinned headline"}}
    out = reopen(build(slides, charts=charts, images={"a": png(50, 30), "c": png(50, 30)}))
    assert shape_named(out.slides[0], "chart 1")._element.nvPicPr.cNvPr.get("descr") == "Late rate by carrier"
    assert "Only a title" in text_of(out.slides[0], "chart 2 missing text")
    assert shape_named(out.slides[1], "chart 1")._element.nvPicPr.cNvPr.get("descr") == "The pinned headline"


WORST = {"unbroken": "Pneumonoultramicroscopicsilicovolcanoconiosis" * 6,
         "words": "The backup carriers may not have room for twelve more lanes out of Reno this quarter. " * 30,
         "wide letters": "WWWWWWWW MMMMMMMM @@@@@@@@ " * 40,
         "hyphens": "week-to-week-to-week/day-by-day " * 60,
         "quotes": "\"double\" 'single' “curly” ‘curly’ <tag attr=\"x\"> & &amp; ]]> \\ % $ " * 12,
         "other scripts": "物流コストが上昇しています。" * 25,
         "pictures and marks": "\U0001F69A\U0001F4E6éä " * 40}


def real_lines(font, text: str, width_in: float, pt: float) -> int:
    """Lines by Arial's real widths at the full width; a word longer than a line breaks inside."""
    limit, count, used = width_in * 72 / pt * 200, 1, 0.0
    space = font.getlength(" ")
    for word in text.split(" "):
        size = font.getlength(word)
        if used and used + space + size > limit:
            count, used = count + 1, 0.0
        if size > limit:
            run = 0.0
            for ch in word:
                step = font.getlength(ch)
                if run and run + step > limit:
                    count, run = count + 1, 0.0
                run += step
            used = run
        else:
            used = used + (space if used else 0) + size
    return count


@pytest.mark.parametrize("name", sorted(WORST))
def test_worst_case_text_stays_inside_its_box_in_every_layout(name):
    text = WORST[name]
    deck = {"slides": [{"id": layout, "group": group, "layout": layout, "kicker": text, "title": text, "source": text,
                        "strip": text, "math": text, "tiles": [{"label": text, "value": text, "basis": text}] * 3,
                        "bullets": [text] * 3, "callout": {"number": text, "text": text}, "charts": ["ch1", "none"],
                        "subheads": [text, text], "notes": text,
                        "plan": [{"action": text, "owner": text, "when": text, "kpi": text}] * 5,
                        "left": {"head": text, "items": [{"bold": text, "text": text}] * 3},
                        "right": {"head": text, "items": [{"bold": text, "text": text}] * 3},
                        "table": {"columns": [text] * 5, "rows": [[text] * 5] * 12}}
                       for group in ("main", "appendix") for layout in px.LAYOUTS]}
    charts = {"ch1": {"headline": text, "source": text}, "none": {"headline": text}}
    out = reopen(px.build_pptx(deck, charts, {"ch1": png(600, 360)}, case_name=CASE, when=WHEN))
    pages = px.deck_pages(deck, charts)
    assert len(out.slides) == len(pages) >= 12
    latin = all(ord(c) < 0x250 or 0x2000 <= ord(c) < 0x2200 for c in text)       # what Arial itself draws
    fonts = ({bold: ImageFont.truetype(path, 200, layout_engine=ImageFont.Layout.BASIC)
              for bold, path in zip((False, True), _arial())} if latin and _arial() else None)
    shapes = 0
    for slide, page in zip(out.slides, pages):
        boxes = px.slide_boxes(page)
        named = flat(boxes)
        for shape in slide.shapes:
            left, top, right, bottom = shape.left, shape.top, shape.left + shape.width, shape.top + shape.height
            assert 0 <= left <= right <= out.slide_width and 0 <= top <= bottom <= out.slide_height, shape.name
            x0, y0, x1, y1 = emu_rect(box_for(shape.name, named))
            assert x0 <= left and right <= x1 and y0 <= top and bottom <= y1, (page["page"], shape.name)
            shapes += 1
        for box in boxes if fonts else ():
            for target in box.get("parts", [box] if box.get("paras") else []):
                height = sum(real_lines(fonts[p["bold"]], p["text"], target["w"] - p.get("indent", 0), p["font_pt"])
                             * 1.2 * p["font_pt"] + (p.get("space_before_pt", 0) if i else 0)
                             for i, p in enumerate(target["paras"])) / 72
                assert height <= target["h"] + 1e-6, (page["page"], target["name"])
            if box["kind"] == "table" and not box["empty"]:
                assert box["table_h"] <= box["h"] + 1e-6
                for row in [box["header"]] + box["rows"]:
                    for j, cell in enumerate(row["cells"]):
                        count = real_lines(fonts[row is box["header"]], cell, box["col_w"][j] - box["pad_right"],
                                           box["font_pt"])
                        need = count * 1.2 * box["font_pt"] / 72 + row["pad_top"] + box["pad_bottom"]
                        assert need <= row["h"] + 1e-6, (page["page"], cell[:30])
    assert shapes > 80
