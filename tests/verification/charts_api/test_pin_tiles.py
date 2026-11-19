"""POST C/pin with number tiles (.build/defects-explore-view-2.md, 3): a slide that shows numbers
(Answer, Size) takes the tiles, the line of arithmetic and the Size it request; the chart waits in
the tray. Everything the request could do before, it still does."""

from __future__ import annotations

import copy

from fastapi.testclient import TestClient

from app import deck as deck_module
from app.case import Case
from tests.verification.charts_api.test_pins import bar, shipments, slide_of

TILES = [
    {"label": "Late shipments avoided", "value": "about 548", "basis": "Kestrel from Reno NV at the rate before Mar 9"},
    {"label": "A week", "value": "183"},
    {"value": "$2,283 a week", "basis": "at $12.50 a late shipment"},
]
MATH = "548 late shipments x $12.50 = $6,849 in 21 days"
SIZING = {"node": "n1", "measure": {"kind": "agg", "agg": "count"}, "path": [], "benchmark": "rest", "unit_cost": 12.5}


def post(client: TestClient, case: Case, body: dict, status: int = 200) -> dict:
    answer = client.post(f"/api/cases/{case.id}/pin", json=body)
    assert answer.status_code == status, answer.text
    return answer.json()


def stored_deck(client: TestClient, case: Case) -> dict:
    return client.get(f"/api/cases/{case.id}/docs/deck").json()


def test_a_numbers_slide_takes_the_tiles_and_the_chart_waits_in_the_tray(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    out = post(client, case, {"chart": bar(nid), "slide": "sl3", "tiles": TILES, "math": MATH, "sizing": SIZING})
    assert out["tiles"] is True and out["slide"] == "sl3" and out["chart"]["id"] == "ch1"
    size = slide_of(out["deck"], "sl3")
    assert size["tiles"] == [
        {"label": "Late shipments avoided", "value": "about 548", "basis": "Kestrel from Reno NV at the rate before Mar 9"},
        {"label": "A week", "value": "183", "basis": ""},
        {"label": "", "value": "$2,283 a week", "basis": "at $12.50 a late shipment"},
    ]
    assert size["math"] == MATH and size["sizing"] == SIZING
    assert size["title"] == out["chart"]["headline"] and size["edited"] is False
    assert size["charts"] == [] and len(out["deck"]["slides"]) == 5  # no slide was added, the chart is on none
    assert all(slide["charts"] == [] for slide in out["deck"]["slides"])
    assert stored_deck(client, case) == out["deck"]
    assert [chart["id"] for chart in client.get(f"/api/cases/{case.id}/docs/charts").json()["charts"]] == ["ch1"]
    assert deck_module.is_filled(size)
    assert deck_module._size_request(out["deck"], {}) == SIZING  # the appendix reads the sizing from the slide


def test_tiles_fill_the_empty_places_and_never_replace_a_number(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    deck = deck_module.new_deck("Mine")
    answer = slide_of(deck, "sl1")
    answer.update(title="Fix Kestrel out of Reno", edited=True, math="typed by hand")
    answer["tiles"][1] = {"label": "Mine", "value": "47%", "basis": "typed"}
    client.put(f"/api/cases/{case.id}/docs/deck", json=deck)
    out = post(client, case, {"chart": bar(nid), "slide": "sl1", "tiles": TILES[:2], "math": MATH})
    took = slide_of(out["deck"], "sl1")
    assert out["tiles"] is True
    assert [tile["value"] for tile in took["tiles"]] == ["about 548", "47%", "183"]
    assert took["title"] == "Fix Kestrel out of Reno" and took["math"] == "typed by hand" and "sizing" not in took
    # no room for two more: the pin does what it did before tiles existed (a new slide after it)
    before = copy.deepcopy(took)
    full = post(client, case, {"chart": bar(nid), "slide": "sl1", "tiles": TILES[:2], "math": MATH, "sizing": SIZING})
    assert full["tiles"] is False and full["slide"] == "sl6"
    assert [slide["id"] for slide in full["deck"]["slides"]][:2] == ["sl1", "sl6"]
    assert slide_of(full["deck"], "sl6")["charts"] == ["ch2"] and slide_of(full["deck"], "sl1") == before


def test_a_slide_with_fewer_than_three_tiles_grows_to_three(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    deck = deck_module.new_deck("Mine")
    slide_of(deck, "sl3")["tiles"] = [{"label": "a", "value": "1", "basis": ""}]
    client.put(f"/api/cases/{case.id}/docs/deck", json=deck)
    out = post(client, case, {"chart": bar(nid), "slide": "sl3", "tiles": TILES[:2]})
    assert out["tiles"] is True and [tile["value"] for tile in slide_of(out["deck"], "sl3")["tiles"]] == ["1", "about 548", "183"]
    again = post(client, case, {"chart": bar(nid), "slide": "sl3", "tiles": TILES[:1]})
    assert again["tiles"] is False and again["slide"] == "sl6"


def test_tiles_for_a_slide_that_shows_no_numbers_are_left_out(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    for target, where in (("sl2", "sl2"), ("tray", None), ("appendix", "sl6"), ("new:custom", "sl7"), (None, None)):
        body = {"chart": bar(nid), "tiles": TILES, "math": MATH, "sizing": SIZING}
        out = post(client, case, body if target is None else {**body, "slide": target})
        assert out["tiles"] is False and out["slide"] == where, target
    deck = stored_deck(client, case)
    assert all(not any(tile["value"] for tile in slide["tiles"]) and slide["math"] == "" and "sizing" not in slide for slide in deck["slides"])
    assert slide_of(deck, "sl2")["charts"] == ["ch1"]


def test_a_pin_without_tiles_answers_as_before_plus_the_new_key(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    out = post(client, case, {"chart": bar(nid), "slide": "sl3"})  # a numbers slide has no chart slot: a new slide after it
    assert set(out) == {"chart", "deck", "slide", "tiles"} and out["tiles"] is False and out["slide"] == "sl6"
    assert [slide["id"] for slide in out["deck"]["slides"]] == ["sl1", "sl2", "sl3", "sl6", "sl4", "sl5"]
    empty = post(client, case, {"chart": bar(nid), "slide": "sl1", "tiles": [], "math": MATH})
    assert empty["tiles"] is False and slide_of(empty["deck"], "sl1")["math"] == ""


def test_tiles_that_cannot_be_read_are_refused_and_nothing_is_stored(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    bad = [
        ({"tiles": "548"}, "The numbers for the slide cannot be read."),
        ({"tiles": [{"label": "no value"}]}, "The numbers for the slide cannot be read."),
        ({"tiles": [{"value": "  "}]}, "The numbers for the slide cannot be read."),
        ({"tiles": ["548"]}, "The numbers for the slide cannot be read."),
        ({"tiles": [{"value": str(n)} for n in range(4)]}, "A slide shows 3 numbers at most."),
        ({"tiles": TILES, "math": ["a"]}, "The line of arithmetic under the numbers cannot be read."),
        ({"tiles": TILES, "sizing": "rest"}, "The Size it request behind the numbers cannot be read."),
    ]
    for extra, message in bad:
        refused = post(client, case, {"chart": bar(nid), "slide": "sl3", **extra}, status=400)
        assert refused["error"]["message"] == message, extra
    assert client.get(f"/api/cases/{case.id}/docs/charts").json() == {} and case.get_doc("deck") == {}
    assert post(client, case, {"chart": bar(nid, x={"col": "courier"}), "slide": "sl3", "tiles": TILES}, status=400)
    assert case.get_doc("deck") == {}  # a chart that cannot be drawn brings no numbers either


def test_numbers_typed_as_numbers_are_kept_as_text(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    out = post(client, case, {"chart": bar(nid), "slide": "sl3", "tiles": [{"value": 548, "label": None, "basis": 12.5, "tone": "bad"}]})
    assert slide_of(out["deck"], "sl3")["tiles"][0] == {"value": "548", "label": "", "basis": "12.5", "tone": "bad"}
