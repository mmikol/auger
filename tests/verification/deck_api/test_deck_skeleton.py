"""The deck document: the five-slide skeleton of SPEC 10, made on first read, and what counts as
a slide that says something."""

from __future__ import annotations

import copy

from app import cases, deck, pptx_export
from tests.verification.deck_api.test_deck_kit import banned_in, reopen

FIELDS = {
    "id", "group", "role", "layout", "kicker", "title", "edited", "tiles", "math", "bullets", "callout", "charts",
    "subheads", "strip", "plan", "left", "right", "table", "source", "notes",
}  # fmt: skip


def test_new_deck_is_the_five_slide_skeleton():
    made = deck.new_deck("Late deliveries")
    assert made["title"] == "Late deliveries" and made["seq"] == {"slide": 5}
    slides = made["slides"]
    assert [s["id"] for s in slides] == ["sl1", "sl2", "sl3", "sl4", "sl5"]
    assert [(s["role"], s["layout"]) for s in slides] == [
        ("answer", "numbers"), ("driver", "chart"), ("size", "numbers"), ("plan", "plan"), ("risks", "two_columns"),
    ]  # fmt: skip
    for slide in slides:
        assert set(slide) == FIELDS
        assert slide["group"] == "main" and slide["edited"] is False and slide["source"] == "auto"
        assert slide["title"] == slide["kicker"] == slide["math"] == slide["strip"] == slide["notes"] == ""
        assert slide["bullets"] == slide["charts"] == slide["subheads"] == []
        assert slide["callout"] == {"number": "", "text": ""} and slide["table"] == {"columns": [], "rows": []}
        assert slide["layout"] in pptx_export.LAYOUTS
        assert not deck.is_filled(slide)  # prompts only
    assert [row["label"] for row in slides[3]["plan"]] == ["Stop it now", "Fix the cause", "Keep it fixed"]
    assert all(row["action"] == row["owner"] == row["when"] == row["kpi"] == "" for row in slides[3]["plan"])
    assert slides[4]["left"] == {"head": "Risks", "items": []} and slides[4]["right"] == {"head": "Next steps", "items": []}
    assert deck.new_deck() is not deck.new_deck() and deck.new_deck()["slides"][0]["tiles"] is not deck.new_deck()["slides"][2]["tiles"]


def test_the_deck_is_created_on_first_read(case, client):
    assert case.get_doc("deck") == {}
    assert client.get(f"/api/cases/{case.id}/docs/deck").json() == deck.new_deck("Test case")  # readable before it exists
    assert case.get_doc("deck") == {}  # and that read saved nothing
    view = client.get(f"/api/cases/{case.id}/deck/view")
    assert view.status_code == 200, view.text
    made = view.json()["deck"]
    assert made == deck.new_deck("Test case")
    assert client.get(f"/api/cases/{case.id}/docs/deck").json() == made  # saved
    rev = cases.get(case.id).rev
    again = client.get(f"/api/cases/{case.id}/deck/view").json()["deck"]
    assert again == made and cases.get(case.id).rev == rev  # reading never moves the revision


def test_an_edited_deck_is_left_alone(case, client):
    mine = deck.new_deck("Mine")
    mine["slides"] = mine["slides"][:2]
    mine["slides"][0]["title"] = "Fix Kestrel out of Reno: it explains 81% of the drop"
    assert client.put(f"/api/cases/{case.id}/docs/deck", json=mine).status_code == 200
    assert client.get(f"/api/cases/{case.id}/deck/view").json()["deck"] == mine
    assert deck.get_deck(case) == mine


def test_a_document_without_slides_gets_the_skeleton_and_keeps_its_title(case):
    case.put_doc("deck", {"title": "Kept title", "theme": "x"})
    made = deck.get_deck(case)
    assert made["title"] == "Kept title" and made["theme"] == "x" and len(made["slides"]) == 5


def test_what_counts_as_filled():
    base = deck.new_deck()["slides"]
    assert not any(deck.is_filled(slide) for slide in base)
    answer, driver, size, plan, risks = (copy.deepcopy(slide) for slide in base)
    assert not deck.is_filled({**answer, "kicker": "ANSWER", "tiles": [{"label": "The move", "value": "", "basis": ""}]})
    assert deck.is_filled({**answer, "tiles": [{"label": "", "value": "87%", "basis": ""}]})
    assert deck.is_filled({**answer, "title": "x"}) and deck.is_filled({**answer, "bullets": ["one"]})
    assert not deck.is_filled({**answer, "bullets": ["", "  "]})
    assert deck.is_filled({**driver, "charts": ["ch1"]}) and deck.is_filled({**driver, "callout": {"number": "41 pts", "text": ""}})
    assert deck.is_filled({**size, "math": "1 x 2"}) and deck.is_filled({**size, "strip": "takeaway"})
    plan["plan"][1]["owner"] = "Carrier manager"
    assert deck.is_filled(plan)
    risks["right"]["items"] = [{"bold": "", "text": "Call Kestrel"}]
    assert deck.is_filled(risks)
    assert deck.is_filled({**answer, "table": {"columns": ["a"], "rows": [["1"]]}})
    assert not deck.is_filled({**answer, "table": {"columns": ["a"], "rows": [[""], []]}})
    for odd in ({}, {"tiles": None, "plan": "x", "left": 3, "table": None, "bullets": 7, "callout": None, "charts": {}}):
        assert not deck.is_filled(odd)


def test_a_new_case_views_checks_and_exports_without_a_table(case, client):
    view = client.get(f"/api/cases/{case.id}/deck/view").json()
    assert set(view) == {"deck", "appendix", "pages", "boxes", "check", "charts", "status", "notes"}
    assert [page["id"] for page in view["appendix"]] == ["A1", "A2", "A3", "A4", "A5", "A6"]
    assert all(page["empty"] and page["hint"] and page["number"] is None for page in view["appendix"])
    assert [(p["id"], p["label"], p["group"]) for p in view["pages"]] == [(f"sl{i}", str(i), "main") for i in range(1, 6)]
    assert set(view["boxes"]) == {"sl1", "sl2", "sl3", "sl4", "sl5", "A1", "A2", "A3", "A4", "A5", "A6"}
    assert view["status"] == {f"sl{i}": "empty" for i in range(1, 6)} and view["charts"] == {}
    assert [item["kind"] for item in view["check"]["items"]] == ["empty"] * 5 + ["assumptions"]
    assert client.get(f"/api/cases/{case.id}/deck/check").json() == view["check"]
    assert client.get(f"/api/cases/{case.id}/deck/auto").json() == {"slides": view["appendix"]}
    assert not banned_in(view)
    made = client.post(f"/api/cases/{case.id}/deck/export.pptx", json={"images": {}})
    assert made.status_code == 200, made.text
    assert len(reopen(made.content).slides) == 0  # prompts are not exported
