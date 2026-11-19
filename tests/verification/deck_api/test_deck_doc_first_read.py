"""GET C/docs/deck before the deck was ever looked at: the five-slide skeleton, so a pin made from
Explore can name the Answer, Driver and Size slides (.build/defects-explore-view-2.md, 1)."""

from __future__ import annotations

from app import cases, deck
from tests.helpers import add_table


def test_the_deck_document_names_its_five_slides_before_the_deck_exists(client):
    cid = client.post("/api/cases", json={"name": "Fresh"}).json()["case"]["id"]
    case = cases.get(cid)
    updated, rev = case.meta["updated"], case.rev
    doc = client.get(f"/api/cases/{cid}/docs/deck").json()
    assert doc == deck.new_deck("Fresh")
    assert [(slide["id"], slide["role"], slide["layout"]) for slide in doc["slides"]] == [
        ("sl1", "answer", "numbers"), ("sl2", "driver", "chart"), ("sl3", "size", "numbers"), ("sl4", "plan", "plan"), ("sl5", "risks", "two_columns"),
    ]  # fmt: skip
    assert doc["seq"] == {"slide": 5}
    # a read is a read: nothing is written, the case is not marked as changed
    assert case.get_doc("deck") == {}
    assert case.meta["updated"] == updated and case.rev == rev
    assert client.get(f"/api/cases/{cid}/docs/deck").json() == doc  # the same every time


def test_the_other_documents_still_start_empty(client):
    cid = client.post("/api/cases", json={"name": "Fresh"}).json()["case"]["id"]
    for name in ("notes", "charts", "ui"):
        assert client.get(f"/api/cases/{cid}/docs/{name}").json() == {}
    assert client.get(f"/api/cases/{cid}/docs/secrets").status_code == 404


def test_the_first_look_and_the_first_pin_start_from_the_same_slides(client):
    cid = client.post("/api/cases", json={"name": "Fresh"}).json()["case"]["id"]
    nid = add_table(cases.get(cid), "shipments", ["id", "carrier"], [[f"S{i}", "Kestrel" if i % 3 else "Osprey"] for i in range(60)])
    before = client.get(f"/api/cases/{cid}/docs/deck").json()
    pinned = client.post(f"/api/cases/{cid}/pin", json={"chart": {"type": "bar", "node": nid, "x": {"col": "carrier"}}, "slide": "sl2"})
    assert pinned.status_code == 200 and pinned.json()["slide"] == "sl2"  # the id read from the document is the Driver slide
    after = client.get(f"/api/cases/{cid}/docs/deck").json()
    assert [slide["id"] for slide in after["slides"]] == [slide["id"] for slide in before["slides"]]
    assert after["slides"][1]["charts"] == ["ch1"] and after["title"] == "Fresh"
    assert client.get(f"/api/cases/{cid}/deck/view").json()["deck"] == after


def test_a_saved_deck_is_returned_exactly_as_saved(client):
    cid = client.post("/api/cases", json={"name": "Fresh"}).json()["case"]["id"]
    assert client.put(f"/api/cases/{cid}/docs/deck", json={"title": "My readout"}).status_code == 200
    assert client.get(f"/api/cases/{cid}/docs/deck").json() == {"title": "My readout"}  # what was saved, nothing added
    made = client.get(f"/api/cases/{cid}/deck/view").json()["deck"]  # the first look adds the slides and keeps the title
    assert made["title"] == "My readout" and len(made["slides"]) == 5 and client.get(f"/api/cases/{cid}/docs/deck").json() == made
    mine = {"seq": {"slide": 7}, "title": "Short", "slides": [deck.blank_slide("sl7", "answer")]}
    assert client.put(f"/api/cases/{cid}/docs/deck", json=mine).status_code == 200
    assert client.get(f"/api/cases/{cid}/docs/deck").json() == mine
    assert client.put(f"/api/cases/{cid}/docs/deck", json={"title": "Emptied", "slides": []}).status_code == 200
    assert client.get(f"/api/cases/{cid}/docs/deck").json() == {"title": "Emptied", "slides": []}  # an emptied deck stays empty
