"""POST C/deck/export.pptx (SPEC 10): the round trip reopened with python-pptx, pictures that are
missing or cannot be used, and POST C/deck/boxes for a slide being edited."""

from __future__ import annotations

import base64
from urllib.parse import unquote

import pytest
from pptx.enum.shapes import MSO_SHAPE_TYPE

from app import cases, deck
from tests.verification.deck_api.test_deck_check import GOOD, chart, ready_deck, small_table
from tests.verification.deck_api.test_deck_kit import banned_in, pin, png, reopen, slide_texts

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def title_of(slide) -> str:
    return next((shape.text_frame.text for shape in slide.shapes if shape.name == "title"), "")


def notes_of(slide) -> str:
    return slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""


def kinds_of(slide) -> set:
    return {shape.shape_type for shape in slide.shapes}


def export(client, case, images=None, **more):
    answer = client.post(f"/api/cases/{case.id}/deck/export.pptx", json={"images": images or {}, **more})
    assert answer.status_code == 200, answer.text
    assert answer.headers["content-type"] == PPTX
    return answer, reopen(answer.content)


@pytest.fixture
def built(case, client):
    """A ready deck on a small table: a chart on the Driver slide, a second one pinned to an
    appendix slide, assumptions and an open question."""
    node = small_table(case)
    ready_deck(case)
    first = pin(client, case, {**chart(node, ["Beta"]), "source": "shipments, 312 rows"}, "sl2")
    doc = case.get_doc("deck")
    doc["slides"][1].update(title=GOOD, notes="Open with the Reno story.")
    backup = deck.blank_slide("sl6", "custom", "chart", "appendix")
    doc["slides"].append(backup)
    doc["seq"] = {"slide": 6}
    case.put_doc("deck", doc)
    second = pin(None, case, {**chart(node, []), "title": "Late rate by carrier, all month", "source": "shipments, 312 rows"}, "sl6")
    case.put_doc("notes", {**case.get_doc("notes"), "questions": "Why Beta?"})
    return case, node, first, second


def test_round_trip(built, client):
    case, node, first, second = built
    answer, prs = export(client, case, {first: png(), second: png(1136, 682)}, stamp="20260316_0915")
    assert answer.headers["content-disposition"].startswith('attachment; filename="Test case_20260316_0915.pptx"')
    assert answer.headers["x-deck-missing"] == ""
    assert (prs.slide_width, prs.slide_height) == (12192000, 6858000)
    assert prs.core_properties.title == "Ready" and prs.core_properties.author == "Auger"
    view = client.get(f"/api/cases/{case.id}/deck/view").json()
    slides = list(prs.slides)
    assert len(slides) == len(view["pages"])  # what the view shows is what is exported
    doc = case.get_doc("deck")
    auto = [page for page in view["appendix"] if not page["empty"]]
    assert [page["id"] for page in auto] == ["A1", "A2", "A3", "A4", "A5", "A6"]
    wanted = [s["title"] for s in doc["slides"][:5]] + [page["title"] for page in auto] + ["Late rate by carrier, all month"]
    assert [title_of(slide) for slide in slides] == wanted
    labels = [next(shape.text_frame.text for shape in slide.shapes if shape.name == "page") for slide in slides]
    assert labels == ["1", "2", "3", "4", "5", "A1", "A2", "A3", "A4", "A5", "A6", "A7"] == [page["label"] for page in view["pages"]]
    # the pictures, placed inside their slots and never stretched
    for slide, (x, y, w, h) in ((slides[1], (0.6, 1.8, 8.0, 4.8)), (slides[-1], (0.6, 1.8, 8.0, 4.8))):
        (picture,) = [shape for shape in slide.shapes if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
        assert picture.left >= x * 914400 - 2 and picture.top >= y * 914400 - 2
        assert picture.left + picture.width <= (x + w) * 914400 + 2 and picture.top + picture.height <= (y + h) * 914400 + 2
        assert picture.width / picture.height == pytest.approx(5 / 3, rel=0.01)
    # speaker notes: the user's own line first, then what the app adds
    notes = notes_of(slides[1])
    assert notes.startswith("Open with the Reno story.") or notes.startswith("SAY\nOpen with the Reno story.")
    assert "IF ASKED" in notes and "What was wrong with the data, and what did I do? → page A3" in notes and "Is it noise? → page A1" in notes
    assert "NUMBERS" in notes and "shipments, 312 rows" in notes
    assert notes_of(slides[0]).startswith("SAY\nFix Beta: it explains 58% of late shipments")
    assert "ASSUMPTIONS\nVolume stays the same" in notes_of(slides[0]) and "How is each number defined? → page A5" in notes_of(slides[0])
    assert "What did I assume? → page A2" in notes_of(slides[2])
    # the plan and the appendix are native tables
    assert MSO_SHAPE_TYPE.TABLE in kinds_of(slides[3]) and all(MSO_SHAPE_TYPE.TABLE in kinds_of(slide) for slide in slides[5:11])
    assert "Why Beta?" in slide_texts(slides[10])
    texts = [text for slide in slides for text in slide_texts(slide)] + [notes_of(slide) for slide in slides]
    assert not banned_in(texts)
    assert case.get_doc("deck") == doc  # an export changes nothing


def test_pages_with_nothing_to_show_are_left_out_and_the_rest_renumbered(built, client):
    case, _, first, second = built
    charts = case.get_doc("charts")
    charts["charts"][0]["highlight"] = []  # nothing set against the rest: no noise check to run
    charts["charts"][0].update(explore=None, look={})
    case.put_doc("charts", charts)
    view = client.get(f"/api/cases/{case.id}/deck/view").json()
    numbers = {page["id"]: (page["empty"], page["number"]) for page in view["appendix"]}
    assert numbers["A1"] == (True, None) and "highlights no group" in view["appendix"][0]["hint"]
    assert [numbers[key] for key in ("A2", "A3", "A4", "A5", "A6")] == [(False, f"A{i}") for i in range(1, 6)]
    assert [(p["slide"], p["label"]) for p in view["pages"][5:]] == [("A2", "A1"), ("A3", "A2"), ("A4", "A3"), ("A5", "A4"), ("A6", "A5"), ("sl6", "A6")]
    assert "A1" in view["boxes"]  # the editor can still show the empty page with its hint
    _, prs = export(client, case, {first: png(), second: png()})
    slides = list(prs.slides)
    assert [title_of(slide) for slide in slides[5:7]] == ["What did I assume?", "What was wrong with the data, and what did I do?"]
    assert "Is it noise?" not in notes_of(slides[1]) and "What else did I check? → page A3" in notes_of(slides[1])


def test_every_exported_box_is_inside_the_slide(built, client):
    case, _, first, second = built
    _, prs = export(client, case, {first: png(), second: png()})
    for number, slide in enumerate(prs.slides, 1):
        for shape in slide.shapes:
            assert shape.left >= 0 and shape.top >= 0, (number, shape.name)
            assert shape.left + shape.width <= prs.slide_width + 1 and shape.top + shape.height <= prs.slide_height + 1, (number, shape.name)


@pytest.mark.parametrize("live", [True, False])
def test_a_missing_picture_becomes_the_charts_table(built, client, monkeypatch, live):
    case, node, first, second = built
    if not live:
        monkeypatch.setattr(deck, "_charts_fn", lambda *names: None)
    answer, prs = export(client, case, {second: png()})
    assert answer.headers["x-deck-missing"] == first
    slides = list(prs.slides)
    driver = slides[1]
    assert title_of(driver) == GOOD and notes_of(driver)  # the slide keeps its headline and its notes
    assert MSO_SHAPE_TYPE.PICTURE not in kinds_of(driver) and "Chart not shown" not in slide_texts(driver)
    (frame,) = [shape for shape in driver.shapes if shape.shape_type == MSO_SHAPE_TYPE.TABLE]
    cells = [[cell.text for cell in row.cells] for row in frame.table.rows]
    assert cells[0] == ["carrier", "Late rate", "Rows"]
    assert [row[0] for row in cells[1:]] == ["Tiny Co", "Beta", "Alpha"] and [row[2] for row in cells[1:]] == ["12", "100", "200"]
    assert [float(row[1].rstrip("%")) for row in cells[1:]] == [75.0, 40.0, 10.0]
    assert "41 pts above the rest" in slide_texts(driver)  # the callout moves to the strip
    assert any(text.startswith("Source: shipments") for text in slide_texts(driver))
    assert MSO_SHAPE_TYPE.PICTURE in kinds_of(slides[-1])  # the other chart still has its picture
    assert len(slides) == len(list(export(client, case, {first: png(), second: png()})[1].slides))


def test_a_chart_whose_numbers_cannot_be_read_is_a_plain_panel(built, client):
    case, node, first, second = built
    charts = case.get_doc("charts")
    for stored in charts["charts"]:
        stored["x"] = {"col": "no such column"}
    case.put_doc("charts", charts)
    answer, prs = export(client, case, {})
    assert sorted(answer.headers["x-deck-missing"].split(",")) == sorted([first, second])
    driver = list(prs.slides)[1]
    assert "Chart not shown" in " ".join(slide_texts(driver)) and title_of(driver) == GOOD


@pytest.mark.parametrize(
    "bad",
    [
        "data:image/png;base64,not base64 at all!!",
        "data:image/png;base64," + base64.b64encode(b"GIF89a" + b"0" * 64).decode(),
        "data:image/jpeg;base64," + png().split(",", 1)[1],
        "data:text/html;base64," + base64.b64encode(b"<script>alert(1)</script>").decode(),
        png().split(",", 1)[1],
        "",
        None,
        17,
        ["data:image/png;base64,AAAA"],
        {"url": png()},
    ],
)
def test_a_picture_that_cannot_be_used_counts_as_missing(built, client, bad):
    case, _, first, second = built
    answer, prs = export(client, case, {first: bad, second: png(), "ch404": png(), "": png()})
    assert answer.headers["x-deck-missing"] == first
    assert MSO_SHAPE_TYPE.PICTURE not in kinds_of(list(prs.slides)[1])
    assert MSO_SHAPE_TYPE.PICTURE in kinds_of(list(prs.slides)[-1])


def test_size_limits(built, client, monkeypatch):
    case, _, first, second = built
    good, refused = deck.decode_images({first: png(), second: png(1200, 800)})
    assert set(good) == {first, second} and refused == []
    monkeypatch.setattr(deck, "MAX_IMAGE_BYTES", len(good[first]) + 10)
    monkeypatch.setattr(deck, "MAX_IMAGES_BYTES", len(good[first]) + 20)
    assert deck.decode_images({first: png(), second: png(1200, 800)})[1] == [second]  # one picture too large
    assert deck.decode_images({first: png(), second: png()})[1] == [second]  # all of them together too large
    monkeypatch.setattr(deck, "MAX_IMAGES", 1)
    answer = client.post(f"/api/cases/{case.id}/deck/export.pptx", json={"images": {first: png(), second: png()}})
    assert answer.status_code == 400 and answer.json()["error"]["message"] == "That is 2 chart pictures; an export takes at most 1."
    for body in ({"images": "data:image/png;base64,AAAA"}, {"images": [png()]}):
        answer = client.post(f"/api/cases/{case.id}/deck/export.pptx", json=body)
        assert answer.status_code == 400 and answer.json()["error"]["message"] == "The chart pictures cannot be read."
    assert client.post(f"/api/cases/{case.id}/deck/export.pptx").status_code == 200  # no body: every chart as its table


def test_two_charts_with_one_picture_missing(built, client):
    case, node, first, second = built
    doc = case.get_doc("deck")
    doc["slides"][1].update(layout="two_charts", charts=[first, second], subheads=["Where", "When"], strip="Beta is the story")
    case.put_doc("deck", doc)
    whole = list(export(client, case, {first: png(), second: png()})[1].slides)
    assert len([s for s in whole[1].shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]) == 2
    answer, prs = export(client, case, {first: png()})
    slides = list(prs.slides)
    assert len(slides) == len(whole) + 1 and answer.headers["x-deck-missing"] == second
    assert title_of(slides[1]) == GOOD and len([s for s in slides[1].shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE]) == 1
    assert title_of(slides[2]) == "Late rate by carrier, all month" and MSO_SHAPE_TYPE.TABLE in kinds_of(slides[2])
    assert not notes_of(slides[2])  # the notes are not said twice


def test_the_file_name_carries_the_case_name_and_the_clock(client):
    case = cases.create('Späte Lieferungen: "Q1" / 北区')
    doc = deck.get_deck(case)
    doc["slides"][0]["title"] = "Late deliveries cost about $2,283 a week"
    case.put_doc("deck", doc)
    answer = client.post(f"/api/cases/{case.id}/deck/export.pptx", json={"stamp": "20261117_1405"})
    assert answer.status_code == 200
    header = answer.headers["content-disposition"]
    assert unquote(header.split("filename*=UTF-8''", 1)[1]) == "Späte Lieferungen- -Q1- - 北区_20261117_1405.pptx"
    assert header.split('filename="', 1)[1].split('"', 1)[0].isascii()
    assert [title_of(slide) for slide in reopen(answer.content).slides] == ["Late deliveries cost about $2,283 a week"]
    unstamped = client.post(f"/api/cases/{case.id}/deck/export.pptx", json={"stamp": "../../etc/passwd"})
    assert unstamped.status_code == 200 and "passwd" not in unstamped.headers["content-disposition"]


def test_boxes_of_a_slide_being_edited(built, client):
    case, _, first, _ = built
    doc = case.get_doc("deck")
    edited = {**doc["slides"][1], "title": "A new headline with 1 number", "callout": {"number": "41 points above everyone else in the network", "text": ""}}
    answer = client.post(f"/api/cases/{case.id}/deck/boxes", json={"slide": edited})
    assert answer.status_code == 200, answer.text
    found = answer.json()
    assert set(found) == {"boxes", "warnings", "parts"} and found["parts"] == 1
    by_name = {box["name"]: box for box in found["boxes"]}
    assert by_name["title"]["text"] == "A new headline with 1 number" and by_name["page"]["text"] == "2"
    assert by_name["source"]["text"] == "Source: shipments, 312 rows"
    assert [w["box"] for w in found["warnings"]] == ["callout"] and not banned_in(found["warnings"])
    assert case.get_doc("deck") == doc  # nothing is saved
    # a slide that is not in the deck yet, and a long table read part by part
    table = {"columns": ["#", "What"], "rows": [[str(i), f"Row {i}"] for i in range(30)]}
    fresh = {**deck.blank_slide("sl9", "custom", "table"), "title": "Thirty rows", "table": table}
    first_part = client.post(f"/api/cases/{case.id}/deck/boxes", json={"slide": fresh}).json()
    assert first_part["parts"] > 1
    last_part = client.post(f"/api/cases/{case.id}/deck/boxes", json={"slide": {**fresh, "part": first_part["parts"]}}).json()
    rows = lambda found: next(box for box in found["boxes"] if box["kind"] == "table")  # noqa: E731
    assert rows(first_part)["first_row"] == 0 and rows(last_part)["first_row"] + len(rows(last_part)["rows"]) == 30
    for body in ({}, {"slide": None}, {"slide": "sl2"}, {"slide": [1]}):
        refused = client.post(f"/api/cases/{case.id}/deck/boxes", json=body)
        assert refused.status_code == 400 and refused.json()["error"]["message"] == "That slide cannot be read."
    odd = client.post(f"/api/cases/{case.id}/deck/boxes", json={"slide": {"id": 7, "tiles": "x", "plan": 3, "table": "t", "part": "two"}})
    assert odd.status_code == 200


def test_unknown_case_is_a_plain_404(client):
    for method, path in (("get", "deck/view"), ("get", "deck/auto"), ("get", "deck/check")):
        answer = getattr(client, method)(f"/api/cases/c_nothere1/{path}")
        assert answer.status_code == 404 and not banned_in(answer.json())
    assert client.post("/api/cases/c_nothere1/deck/export.pptx", json={}).status_code == 404
