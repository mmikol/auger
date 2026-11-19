"""Pins over HTTP (SPEC 10 and 14): `POST C/pin`, `GET C/charts/status`, `POST C/charts/{id}/refresh`,
`DELETE C/charts/{id}` and `POST C/charts/data`, on a small table whose numbers are known by heart."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import nodes
from app.case import Case
from tests.helpers import add_step, add_table

LATE = {"kind": "share", "where": {"col": "late", "op": "=", "value": True}, "name": "Late rate"}
#            carrier        rows  late
CARRIERS = [("Kestrel O'Hare", 40, 20), ("Blue Heron", 60, 6), ("Summit", 50, 5)]


def shipments(case: Case) -> str:
    """150 rows: Kestrel late 20 of 40 (50%), Blue Heron 6 of 60 (10%), Summit 5 of 50 (10%);
    the rest is late 11 of 110 (10%), so Kestrel is 40 points above it."""
    rows = []
    for carrier, count, late in CARRIERS:
        for i in range(count):
            rows.append([f"{carrier[:1]}{i:03d}", carrier, "true" if i < late else "false", f"2026-03-{1 + i % 28:02d}", str(10 + i)])
    return add_table(case, "shipments", ["id", "carrier", "late", "day", "cost"], rows, types={"late": "bool", "day": "date", "cost": "int"})


def bar(nid: str, **more: object) -> dict:
    return {"type": "bar", "node": nid, "measure": LATE, "x": {"col": "carrier"}, "title": "Late rate by carrier",
            "reference": {"kind": "overall"}, **more}  # fmt: skip


def pin(client: TestClient, case: Case, chart: dict, slide: str | None = None, status: int = 200) -> dict:
    body = {"chart": chart, "explore": {"node": chart.get("node"), "measure": chart.get("measure")}}
    answer = client.post(f"/api/cases/{case.id}/pin", json=body if slide is None else {**body, "slide": slide})
    assert answer.status_code == status, answer.text
    return answer.json()


def facts(found: list[dict]) -> dict:
    return {fact["key"]: fact["text"] for fact in found}


def slide_of(deck: dict, slide_id: str) -> dict:
    return next(slide for slide in deck["slides"] if slide["id"] == slide_id)


# ---------------------------------------------------------------- what a pin stores


def test_a_pin_stores_the_chart_with_headline_facts_and_fingerprint(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    out = pin(client, case, bar(nid, highlight=["Kestrel O'Hare"]), "sl2")
    chart = out["chart"]
    assert chart["id"] == "ch1" and out["slide"] == "sl2"
    assert chart["headline"] == "Kestrel O'Hare has a late rate of 50%, 40 points above the rest"
    assert facts(chart["facts"]) == {"top": "Kestrel O'Hare", "value": "50%", "rest": "10%", "gap": "+40 points"}
    assert [fact["value"] for fact in chart["facts"]][:2] == ["Kestrel O'Hare", 0.5]
    assert chart["source"] == "shipments, 150 rows, Mar 1 - Mar 28 2026"
    assert chart["explore"] == {"node": nid, "measure": LATE}
    assert chart["look"] == {"highlight": ["Kestrel O'Hare"], "top": 7, "labels": "auto", "note": "", "order": "value"}
    assert chart["type"] == "bar" and chart["title"] == "Late rate by carrier" and chart["pinned_at"]
    data = client.post(f"/api/cases/{case.id}/charts/data", json={"spec": bar(nid)}).json()
    assert chart["fingerprint"] == data["fingerprint"] and len(chart["fingerprint"]) == 16
    stored = client.get(f"/api/cases/{case.id}/docs/charts").json()
    assert stored == {"seq": 1, "charts": [chart]}
    assert client.get(f"/api/cases/{case.id}/docs/deck").json() == out["deck"]


def test_a_chart_that_cannot_be_drawn_is_not_pinned(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    refused = pin(client, case, bar(nid, x={"col": "courier"}), "sl2", status=400)
    assert '"courier"' in refused["error"]["message"] and "shipments" in refused["error"]["message"]
    assert client.get(f"/api/cases/{case.id}/docs/charts").json() == {}
    assert case.get_doc("deck") == {}  # nothing stored (GET C/docs/deck answers the skeleton a deck starts from)
    assert pin(client, case, bar(nid), "sl9", status=404)["error"]["message"] == 'There is no slide "sl9" in the deck.'
    assert "is not a kind of slide" in pin(client, case, bar(nid), "new:intro", status=400)["error"]["message"]
    assert pin(client, case, {"type": "bar"}, status=404)["error"]["message"] == "That table no longer exists."
    assert client.post(f"/api/cases/{case.id}/pin", json={"chart": "bar"}).status_code == 400
    assert client.get(f"/api/cases/{case.id}/docs/charts").json() == {}


# ---------------------------------------------------------------- where a pin goes


def test_an_empty_slot_is_filled_and_an_unedited_title_takes_the_headline(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    out = pin(client, case, bar(nid), "sl2")
    deck = out["deck"]
    assert [slide["id"] for slide in deck["slides"]] == ["sl1", "sl2", "sl3", "sl4", "sl5"]
    assert [slide["role"] for slide in deck["slides"]] == ["answer", "driver", "size", "plan", "risks"]
    driver = slide_of(deck, "sl2")
    assert driver["charts"] == ["ch1"] and driver["title"] == out["chart"]["headline"] and driver["edited"] is False


def test_a_taken_slot_adds_a_slide_right_after_and_overwrites_nothing(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    first = pin(client, case, bar(nid), "sl2")
    second = pin(client, case, bar(nid, x={"col": "day", "grain": "week"}, type="column"), "sl2")
    deck = second["deck"]
    assert second["chart"]["id"] == "ch2" and second["slide"] == "sl6"
    assert [slide["id"] for slide in deck["slides"]] == ["sl1", "sl2", "sl6", "sl3", "sl4", "sl5"]
    assert slide_of(deck, "sl2") == slide_of(first["deck"], "sl2")
    added = slide_of(deck, "sl6")
    assert (added["role"], added["layout"], added["group"], added["charts"]) == ("custom", "chart", "main", ["ch2"])
    assert added["title"] == second["chart"]["headline"] and added["edited"] is False
    third = pin(client, case, bar(nid), "sl1")  # a slide of big numbers has no chart slot at all
    assert third["slide"] == "sl7"
    assert [slide["id"] for slide in third["deck"]["slides"]] == ["sl1", "sl7", "sl2", "sl6", "sl3", "sl4", "sl5"]
    assert slide_of(third["deck"], "sl1")["charts"] == [] and slide_of(third["deck"], "sl1")["title"] == ""


def test_a_title_somebody_typed_is_kept(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    deck = pin(client, case, bar(nid), "tray")["deck"]
    slide_of(deck, "sl2").update(title="My own words", edited=True)
    client.put(f"/api/cases/{case.id}/docs/deck", json=deck)
    out = pin(client, case, bar(nid), "sl2")
    driver = slide_of(out["deck"], "sl2")
    assert driver["charts"] == ["ch2"] and driver["title"] == "My own words" and driver["edited"] is True


def test_the_second_slot_of_two_charts_brings_a_subhead_not_a_title(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    deck = pin(client, case, bar(nid), "tray")["deck"]
    slide_of(deck, "sl2")["layout"] = "two_charts"
    client.put(f"/api/cases/{case.id}/docs/deck", json=deck)
    first = pin(client, case, bar(nid), "sl2")
    second = pin(client, case, bar(nid, measure={"kind": "agg", "agg": "count"}), "sl2")
    driver = slide_of(second["deck"], "sl2")
    assert driver["charts"] == ["ch2", "ch3"] and second["slide"] == "sl2"
    assert driver["title"] == first["chart"]["headline"]
    assert driver["subheads"] == ["", second["chart"]["headline"]]
    assert second["chart"]["headline"] == "Blue Heron accounts for 40% of rows (60 of 150)"
    third = pin(client, case, bar(nid), "sl2")
    assert third["slide"] == "sl6" and slide_of(third["deck"], "sl2") == driver


def test_the_tray_a_new_slide_and_the_appendix(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    tray = pin(client, case, bar(nid), "tray")
    assert tray["slide"] is None and all(slide["charts"] == [] for slide in tray["deck"]["slides"])
    assert pin(client, case, bar(nid))["slide"] is None  # no target: the tray
    back = pin(client, case, bar(nid), "appendix")
    assert back["slide"] == "sl6" and back["deck"]["slides"][-1]["group"] == "appendix"
    new = pin(client, case, bar(nid), "new:size")
    assert new["slide"] == "sl7"
    assert [slide["id"] for slide in new["deck"]["slides"]] == ["sl1", "sl2", "sl3", "sl4", "sl5", "sl7", "sl6"]
    added = slide_of(new["deck"], "sl7")
    assert (added["role"], added["group"], added["charts"], added["title"]) == ("size", "main", ["ch4"], new["chart"]["headline"])
    after = pin(client, case, bar(nid), "sl6")  # a taken slot in the appendix: the new slide is appendix too
    assert after["deck"]["slides"][-1]["id"] == "sl8" and after["deck"]["slides"][-1]["group"] == "appendix"
    assert [chart["id"] for chart in client.get(f"/api/cases/{case.id}/docs/charts").json()["charts"]] == ["ch1", "ch2", "ch3", "ch4", "ch5"]


def test_a_deck_that_counts_per_kind_keeps_counting_that_way(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    deck = pin(client, case, bar(nid), "tray")["deck"]
    deck["seq"] = {"slide": 9}
    client.put(f"/api/cases/{case.id}/docs/deck", json=deck)
    out = pin(client, case, bar(nid), "appendix")
    assert out["slide"] == "sl10" and out["deck"]["seq"] == {"slide": 10}


# ---------------------------------------------------------------- status, refresh, delete


def test_status_is_ok_until_the_numbers_move(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    pinned = pin(client, case, bar(nid), "sl2")["chart"]
    status = client.get(f"/api/cases/{case.id}/charts/status", headers={"X-Lane": "explore"}).json()["charts"]
    assert status["ch1"]["status"] == "ok" and status["ch1"]["message"] == "" and status["ch1"]["redrawn"] is False
    assert status["ch1"]["was"] == status["ch1"]["now"] == pinned["facts"]

    # a cleaning step: ten of Kestrel's late rows go, so it is late 10 of 30
    add_step(case, nid, "filter", mode="remove", where={"all": [{"col": "carrier", "op": "starts_with", "value": "Kestrel"}, {"col": "cost", "op": "<", "value": 20}]})
    found = client.get(f"/api/cases/{case.id}/charts/status").json()["charts"]["ch1"]
    assert found["status"] == "numbers_changed" and found["redrawn"] is True
    assert found["message"] == "Numbers changed: says 50%, now 33%."
    assert facts(found["was"]) == {"top": "Kestrel O'Hare", "value": "50%", "rest": "10%", "gap": "+40 points"}
    assert facts(found["now"]) == {"top": "Kestrel O'Hare", "value": "33%", "rest": "10%", "gap": "+23.3 points"}
    assert found["headline"] == "Kestrel O'Hare has a late rate of 33%, 23.3 points above the rest"
    assert found["fingerprint"] != pinned["fingerprint"]


def test_status_says_story_changed_when_another_segment_is_on_top(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    pin(client, case, bar(nid), "sl2")
    add_step(case, nid, "filter", mode="remove", where={"all": [{"col": "carrier", "op": "starts_with", "value": "Kestrel"}, {"col": "late", "op": "=", "value": True}]})
    found = client.get(f"/api/cases/{case.id}/charts/status").json()["charts"]["ch1"]
    assert found["status"] == "story_changed"
    assert found["message"] == "Story changed: this was about Kestrel O'Hare, and Blue Heron is now on top."
    assert facts(found["now"])["top"] == "Blue Heron"


def test_status_says_story_changed_when_a_gap_changes_sign(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    pin(client, case, bar(nid, highlight=["Summit"]), "sl2")  # Summit: 10% against 26% for the rest
    # Summit keeps its 5 late rows and 5 others: 50% on 10 rows, too few to be "on top"
    add_step(case, nid, "filter", mode="remove", where={"all": [{"col": "carrier", "op": "=", "value": "Summit"}, {"col": "cost", "op": ">=", "value": 20}]})
    found = client.get(f"/api/cases/{case.id}/charts/status").json()["charts"]["ch1"]
    assert facts(found["was"]) == {"segment": "Summit", "top": "Kestrel O'Hare", "value": "10%", "rest": "26%", "gap": "-16 points"}
    assert facts(found["now"]) == {"segment": "Summit", "top": "Kestrel O'Hare", "value": "50%", "rest": "26%", "gap": "+24 points"}
    assert found["status"] == "story_changed" and found["message"] == "Story changed: says -16 points, now +24 points."


def test_status_says_broken_when_a_column_or_the_table_is_gone(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    pin(client, case, bar(nid), "sl2")
    pin(client, case, {"type": "hist", "node": nid, "x": {"col": "cost"}}, "tray")
    step = add_step(case, nid, "drop_columns", cols=["carrier"])
    status = client.get(f"/api/cases/{case.id}/charts/status").json()["charts"]
    assert status["ch1"]["status"] == "broken" and status["ch1"]["now"] == [] and status["ch1"]["was"]
    assert '"carrier"' in status["ch1"]["message"] and "shipments" in status["ch1"]["message"]
    assert status["ch2"]["status"] == "ok"
    refused = client.post(f"/api/cases/{case.id}/charts/ch1/refresh")
    assert refused.status_code == 400 and '"carrier"' in refused.json()["error"]["message"]
    client.delete(f"/api/cases/{case.id}/nodes/{nid}/steps/{step}")
    nodes.delete_node(case, nid)
    status = client.get(f"/api/cases/{case.id}/charts/status").json()["charts"]
    assert [status[key]["status"] for key in ("ch1", "ch2")] == ["broken", "broken"]
    assert status["ch1"]["message"] == "That table no longer exists."


def test_refresh_takes_todays_numbers_and_rewrites_an_unedited_headline(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    pin(client, case, bar(nid), "sl2")
    pin(client, case, bar(nid), "tray")
    doc = client.get(f"/api/cases/{case.id}/docs/charts").json()
    doc["charts"][1]["headline"] = "Kestrel is the problem"  # the user's own words on the second pin
    client.put(f"/api/cases/{case.id}/docs/charts", json=doc)
    add_step(case, nid, "filter", mode="remove", where={"all": [{"col": "carrier", "op": "starts_with", "value": "Kestrel"}, {"col": "cost", "op": "<", "value": 20}]})

    out = client.post(f"/api/cases/{case.id}/charts/ch1/refresh").json()
    new = "Kestrel O'Hare has a late rate of 33%, 23.3 points above the rest"
    assert out["chart"]["headline"] == new and facts(out["chart"]["facts"])["value"] == "33%"
    assert out["chart"]["source"] == "shipments, 140 rows, Mar 1 - Mar 28 2026"
    assert slide_of(out["deck"], "sl2")["title"] == new
    kept = client.post(f"/api/cases/{case.id}/charts/ch2/refresh").json()["chart"]
    assert kept["headline"] == "Kestrel is the problem" and kept["headline_auto"] == new
    assert facts(kept["facts"])["value"] == "33%" and kept["fingerprint"] == out["chart"]["fingerprint"]
    status = client.get(f"/api/cases/{case.id}/charts/status").json()["charts"]
    assert [status[key]["status"] for key in ("ch1", "ch2")] == ["ok", "ok"]
    assert client.get(f"/api/cases/{case.id}/docs/charts").json()["charts"] == [out["chart"], kept]
    assert client.post(f"/api/cases/{case.id}/charts/ch9/refresh").status_code == 404


def test_delete_removes_the_pin_from_its_slides_and_ids_are_not_reused(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    pin(client, case, bar(nid), "sl2")
    pin(client, case, bar(nid), "sl2")
    out = client.delete(f"/api/cases/{case.id}/charts/ch1").json()
    assert [chart["id"] for chart in out["charts"]["charts"]] == ["ch2"]
    driver = slide_of(out["deck"], "sl2")
    assert driver["charts"] == [] and driver["title"] == ""
    assert slide_of(out["deck"], "sl6")["charts"] == ["ch2"]
    assert client.get(f"/api/cases/{case.id}/docs/deck").json() == out["deck"]
    gone = client.delete(f"/api/cases/{case.id}/charts/ch1")
    assert gone.status_code == 404 and gone.json()["error"]["message"] == 'There is no chart "ch1" in this EDA.'
    client.delete(f"/api/cases/{case.id}/charts/ch2")
    assert pin(client, case, bar(nid), "sl2")["chart"]["id"] == "ch3"


# ---------------------------------------------------------------- fingerprints


def test_fingerprints_are_stable_and_follow_the_data(client: TestClient, case: Case) -> None:
    nid = shipments(case)
    specs = [
        bar(nid),
        bar(nid, type="line", x={"col": "day", "grain": "week"}, series={"col": "carrier"}),
        bar(nid, type="heatmap", series={"col": "late"}),
        {"type": "hist", "node": nid, "x": {"col": "cost"}},
        {"type": "number", "node": nid, "measure": LATE},
        bar(nid, type="dumbbell", compare={"kind": "split", "col": "day", "at": "2026-03-15"}),
    ]

    def prints() -> list[str]:
        return [client.post(f"/api/cases/{case.id}/charts/data", json={"spec": spec}).json()["fingerprint"] for spec in specs]

    first = prints()
    assert prints() == first and len(set(first)) == len(first)
    add_step(case, nid, "filter", mode="remove", where={"col": "id", "op": "=", "value": "K000"})
    changed = prints()
    assert all(new != old for new, old in zip(changed, first))
    case.undo()
    assert prints() == first


@pytest.mark.parametrize("lane", [None, "explore"])
def test_chart_data_takes_a_lane(client: TestClient, case: Case, lane: str | None) -> None:
    nid = shipments(case)
    answer = client.post(f"/api/cases/{case.id}/charts/data", json={"spec": bar(nid)}, headers={"X-Lane": lane} if lane else {})
    assert answer.status_code == 200 and [row["label"] for row in answer.json()["rows"]] == ["Kestrel O'Hare", "Blue Heron", "Summit"]
    assert client.post(f"/api/cases/{case.id}/charts/data", json={"spec": bar(nid)}, headers={"X-Lane": "charts"}).status_code == 400
