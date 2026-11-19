"""The plain deck the Deck page reads: GET C/deck/view?plain=1, POST C/deck/boxes and POST
C/deck/export.pptx with "plain". The slides come out as they were typed: no appendix, no check,
no notes or source lines written by the app, and no deck document written by a read."""

from __future__ import annotations

from pptx.enum.shapes import MSO_SHAPE_TYPE

from app import pptx_export
from tests.verification.deck_api.test_deck_check import chart, small_table
from tests.verification.deck_api.test_deck_kit import pin, png, reopen, slide_texts


def slide(sid: str, layout: str, **fields) -> dict:
    return {"id": sid, "plain": True, "group": "main", "layout": layout, "title": "", "bullets": [], "charts": [], "subheads": [],
            "strip": "", "notes": "", "kicker": "", "source": "", **fields}  # fmt: skip


def kinds(boxes: list[dict]) -> list[str]:
    return [box["kind"] for box in boxes if not box["empty"]]


def box_named(boxes: list[dict], name: str) -> dict:
    return next(box for box in boxes if box["name"] == name)


def inside(inner: dict, outer: dict) -> bool:
    return (inner["x"] >= outer["x"] and inner["y"] >= outer["y"] and inner["x"] + inner["w"] <= outer["x"] + outer["w"] + 1e-6
            and inner["y"] + inner["h"] <= outer["y"] + outer["h"] + 1e-6)  # fmt: skip


def overlap(a: dict, b: dict) -> bool:
    return a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]


PAGE = {"x": 0.0, "y": 0.0, "w": pptx_export.SLIDE_W, "h": pptx_export.SLIDE_H}


def test_a_case_without_a_deck_is_read_without_writing_one(case, client):
    answer = client.get(f"/api/cases/{case.id}/deck/view", params={"plain": 1})
    assert answer.status_code == 200
    assert answer.json() == {"deck": {}, "pages": [], "boxes": {}}
    assert case.get_doc("deck") == {}
    posted = client.post(f"/api/cases/{case.id}/deck/boxes", json={"slide": slide("sl1", "text", title="First"), "plain": True})
    assert posted.status_code == 200
    assert box_named(posted.json()["boxes"], "page")["text"] == "1"
    assert case.get_doc("deck") == {}


def test_the_plain_view_holds_only_what_was_typed(case, client):
    node = small_table(case)
    one, two = pin(client, case, chart(node, []), "tray"), pin(client, case, chart(node, []), "tray")
    slides = [
        slide("sl1", "chart_only", title="Late by carrier", charts=[one], subheads=["Late rate by carrier"]),
        slide("sl2", "two_charts", title="Side by side", charts=[one, two], subheads=["Left", "Right"], strip="One line"),
        slide("sl3", "chart_text", title="Chart and words", charts=[two], subheads=["Right"], bullets=["First", "Second"]),
        slide("sl4", "text", title="Words", bullets=["Only text"], notes="say this"),
        slide("sl5", "chart_only"),
    ]
    case.put_doc("deck", {"seq": {"slide": 5}, "slides": slides})
    view = client.get(f"/api/cases/{case.id}/deck/view", params={"plain": 1}).json()
    assert set(view) == {"deck", "pages", "boxes"}
    assert view["pages"] == [{"id": f"sl{i}", "slide": f"sl{i}", "number": str(i), "label": str(i)} for i in range(1, 6)]
    assert kinds(view["boxes"]["sl1"]) == ["title", "rule", "subhead", "chart", "page"]
    assert kinds(view["boxes"]["sl2"]) == ["title", "rule", "subhead", "subhead", "chart", "chart", "strip", "page"]
    assert kinds(view["boxes"]["sl3"]) == ["title", "rule", "subhead", "chart", "bullets", "page"]
    assert kinds(view["boxes"]["sl4"]) == ["title", "rule", "bullets", "page"]
    assert kinds(view["boxes"]["sl5"]) == ["rule", "page"]
    for boxes in view["boxes"].values():
        assert not box_named(boxes, "source")["text"] and not box_named(boxes, "kicker")["text"]
        drawn = [box for box in boxes if box["kind"] in ("title", "subhead", "chart", "bullets", "strip")]
        assert all(inside(box, PAGE) for box in drawn)
        assert not any(overlap(a, b) for i, a in enumerate(drawn) for b in drawn[i + 1 :])
    # one chart takes the width of the slide; beside text it leaves the text its column
    assert box_named(view["boxes"]["sl1"], "chart 1")["w"] > 12 and box_named(view["boxes"]["sl3"], "chart 1")["w"] == 8.0
    assert box_named(view["boxes"]["sl3"], "bullets")["text"] == "First\nSecond"
    assert box_named(view["boxes"]["sl1"], "subhead 1")["text"] == "Late rate by carrier"


def test_boxes_of_a_slide_being_typed_keep_its_number(case, client):
    case.put_doc("deck", {"slides": [slide("sl1", "text", title="One"), slide("sl2", "text", title="Two")]})
    edited = slide("sl2", "text", title="Two, longer", bullets=["a", "b"])
    answer = client.post(f"/api/cases/{case.id}/deck/boxes", json={"slide": edited, "plain": True}).json()
    assert set(answer) == {"boxes", "warnings"} and answer["warnings"] == []
    assert box_named(answer["boxes"], "page")["text"] == "2"
    assert box_named(answer["boxes"], "title")["text"] == "Two, longer"
    long = slide("sl2", "text", title="word " * 80)
    warned = client.post(f"/api/cases/{case.id}/deck/boxes", json={"slide": long, "plain": True}).json()
    assert [w["box"] for w in warned["warnings"]] == ["title"]
    assert client.post(f"/api/cases/{case.id}/deck/boxes", json={"slide": "x", "plain": True}).status_code == 400


def test_the_plain_export_reopens_with_titles_text_pictures_and_typed_notes(case, client):
    node = small_table(case)
    one, two = pin(client, case, chart(node, []), "tray"), pin(client, case, chart(node, []), "tray")
    case.put_doc("deck", {"slides": [
        slide("sl1", "chart_only", title="Late by carrier", charts=[one], subheads=["Late rate by carrier"], notes="first line\nsecond line"),
        slide("sl2", "chart_only"),
        slide("sl3", "two_charts", title="Side by side", charts=[one, two], subheads=["Left", "Right"]),
        slide("sl4", "text", title="Words", bullets=["Only text", "More text"]),
    ]})  # fmt: skip
    answer = client.post(f"/api/cases/{case.id}/deck/export.pptx", json={"images": {one: png(), two: png(568, 341)}, "plain": True, "stamp": "20261117_1830"})
    assert answer.status_code == 200, answer.text
    assert "20261117_1830.pptx" in answer.headers["content-disposition"] and answer.headers["x-deck-missing"] == ""
    made = reopen(answer.content)
    pages = list(made.slides)
    assert [slide_texts(p)[0] for p in pages] == ["Late by carrier", "Side by side", "Words"]  # the empty slide is left out
    pictures = [[s for s in p.shapes if s.shape_type == MSO_SHAPE_TYPE.PICTURE] for p in pages]
    assert [len(found) for found in pictures] == [1, 2, 0]
    assert slide_texts(pages[0]) == ["Late by carrier", "Late rate by carrier", "1"]
    assert slide_texts(pages[1]) == ["Side by side", "Left", "Right", "2"]
    assert slide_texts(pages[2]) == ["Words", "Only text\nMore text", "3"]
    assert pages[0].notes_slide.notes_text_frame.text == "first line\nsecond line"
    assert not pages[1].has_notes_slide and not pages[2].has_notes_slide


def test_a_chart_without_a_picture_goes_out_as_its_numbers(case, client):
    node = small_table(case)
    one = pin(client, case, chart(node, []), "tray")
    case.put_doc("deck", {"slides": [slide("sl1", "chart_only", title="Late by carrier", charts=[one, "gone"])]})
    answer = client.post(f"/api/cases/{case.id}/deck/export.pptx", json={"plain": True})
    assert answer.status_code == 200 and answer.headers["x-deck-missing"] == one
    (page,) = reopen(answer.content).slides
    texts = slide_texts(page)
    assert texts[0] == "Late by carrier" and {"Alpha", "Beta", "Tiny Co"} <= set(texts)


def test_the_earlier_view_and_export_are_as_they_were(case, client):
    view = client.get(f"/api/cases/{case.id}/deck/view").json()
    assert {"deck", "appendix", "pages", "boxes", "check", "charts", "status", "notes"} <= set(view)
    assert len(view["deck"]["slides"]) == 5
