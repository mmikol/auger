"""GET C/deck/check (SPEC 10): each item of the readout check, triggered by a deck built for it."""

from __future__ import annotations

import pytest

from app import deck
from tests.helpers import add_step, add_table
from tests.verification.deck_api.test_deck_kit import banned_in, pin

GOOD = "Kestrel out of Reno is late 47% of the time, 41 points above the rest"
LATE = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": "yes"}}


def small_table(case) -> str:
    """312 shipments of three carriers; "Tiny Co" has 12 of them."""
    body = []
    for carrier, n, late in (("Alpha", 200, 20), ("Beta", 100, 40), ("Tiny Co", 12, 9)):
        body += [[carrier, "yes" if i < late else "no", f"2026-03-{1 + i % 28:02d}"] for i in range(n)]
    return add_table(case, "shipments", ["carrier", "late", "ship_date"], body, types={"ship_date": {"to": "date"}})


def chart(node: str, highlight: list[str]) -> dict:
    return {"type": "bar", "title": "Late rate by carrier", "node": node, "measure": LATE, "x": {"col": "carrier"}, "series": None,
            "filter": None, "sort": "value_desc", "top": 10, "highlight": highlight, "reference": None, "labels": "auto",
            "compare": None, "note": ""}  # fmt: skip


def ready_deck(case, chart_id: str | None = None) -> dict:
    """A deck with nothing to fix: five filled slides, each headline a sentence with a number."""
    doc = deck.new_deck("Ready")
    answer, driver, size, plan, risks = doc["slides"]
    answer.update(title="Fix Beta: it explains 58% of late shipments and costs about $12k a year",
                  tiles=[{"label": "Late rate", "value": "22%", "basis": "312 shipments"}], source="Source: shipments, 312 rows")
    driver.update(title=GOOD, callout={"number": "41 pts", "text": "above the rest"}, bullets=["Where: Beta", "When: all month", "Not: weekday"],
                  source="Source: shipments, 312 rows", charts=[chart_id] if chart_id else [])
    size.update(title="Bringing Beta up to the rest is worth about $12k a year", math="30 x $400 = $12k", source="Source: shipments, 312 rows")
    plan.update(title="Three actions recover about $12k a year")
    for row, action in zip(plan["plan"], ("Move Reno volume", "Renegotiate the contract", "Weekly scorecard")):
        row.update(action=action, owner="Carrier manager", when="Apr 30", kpi="Late rate 40% → 10%")
    risks.update(title="Two risks could halve the size", strip="Biggest assumption: volume stays the same")
    risks["left"]["items"] = [{"bold": "Mix", "text": "Check by lane"}]
    risks["right"]["items"] = [{"bold": "Call Beta", "text": "this week"}]
    case.put_doc("deck", doc)
    case.put_doc("notes", {"assumptions": [{"id": "a1", "text": "Volume stays the same", "value": None, "unit": "", "source": "estimate"}]})
    return doc


def check(client, case) -> list[dict]:
    answer = client.get(f"/api/cases/{case.id}/deck/check")
    assert answer.status_code == 200, answer.text
    items = answer.json()["items"]
    assert not banned_in(items)
    for item in items:
        assert set(item) == {"level", "slide", "kind", "text"} and item["level"] in ("fix", "note") and item["text"]
    assert [item["level"] for item in items] == sorted((item["level"] for item in items), key=lambda level: level != "fix")
    return items


def kinds(items: list[dict]) -> list[tuple[str, str | None, str]]:
    return [(item["kind"], item["slide"], item["level"]) for item in items]


def change(case, slide: int, **fields) -> None:
    doc = case.get_doc("deck")
    doc["slides"][slide].update(fields)
    case.put_doc("deck", doc)


def test_a_ready_deck_has_nothing_to_report(case, client):
    ready_deck(case)
    assert check(client, case) == []


def test_empty_slides_and_missing_headlines(case, client):
    ready_deck(case)
    doc = case.get_doc("deck")
    doc["slides"][0] = deck.new_deck()["slides"][0]
    doc["slides"][1]["title"] = "  "
    case.put_doc("deck", doc)
    items = check(client, case)
    assert kinds(items) == [("empty", "sl1", "fix"), ("headline_empty", "sl2", "fix")]
    assert items[0]["text"] == "Slide 1 (Answer): empty"
    assert items[1]["text"].startswith("Slide 2 (Driver): no headline")


@pytest.mark.parametrize(
    "title, kind, level",
    [
        ("Late rate by carrier", "headline_label", "fix"),
        ("Carrier performance:", "headline_label", "fix"),
        ("On-time delivery by origin and carrier since March", "headline_label", "fix"),
        ("Kestrel out of Reno is late far more often than everyone else", "headline_number", "fix"),
        ("Late rate rose from 6.6% to 12.4% in March, and almost all of the rise is Kestrel Logistics shipping out of the Reno NV distribution centre", "headline_long", "fix"),
    ],
)
def test_headline_rules(case, client, title, kind, level):
    ready_deck(case)
    change(case, 1, title=title)
    assert kinds(check(client, case)) == [(kind, "sl2", level)]


@pytest.mark.parametrize("title", [GOOD, "Kestrel is late twice as often as the rest", "Half of all late shipments leave Reno on Kestrel trucks"])
def test_a_sentence_with_a_number_passes(case, client, title):
    ready_deck(case)
    change(case, 1, title=title)
    assert check(client, case) == []


def test_a_plan_or_risks_headline_without_a_number_is_only_a_note(case, client):
    ready_deck(case)
    change(case, 3, title="These actions bring Beta back to the level of the others")
    change(case, 4, title="The risks are about mix and about the contract")
    assert kinds(check(client, case)) == [("headline_number", "sl4", "note"), ("headline_number", "sl5", "note")]


def test_more_than_three_bullets_and_items(case, client):
    ready_deck(case)
    change(case, 1, bullets=["one", "two", "three", "four", ""])
    doc = case.get_doc("deck")
    doc["slides"][4]["left"]["items"] = [{"bold": f"Risk {i}", "text": ""} for i in range(4)]
    case.put_doc("deck", doc)
    items = check(client, case)
    assert kinds(items) == [("bullets", "sl2", "fix"), ("items", "sl5", "note")]
    assert items[0]["text"] == "Slide 2 (Driver): 4 bullets, limit 3"
    assert items[1]["text"] == "Slide 5 (Risks and next steps): 4 risks, limit 3"


def test_no_source(case, client):
    ready_deck(case)
    change(case, 0, source="auto")  # tiles with numbers, no chart to take a source from
    change(case, 2, source="")
    assert kinds(check(client, case)) == [("source", "sl1", "note")]  # the Size slide shows no tile, table or chart


def test_plan_rows_missing_owner_date_or_kpi(case, client):
    ready_deck(case)
    doc = case.get_doc("deck")
    doc["slides"][3]["plan"][0].update(owner="")
    doc["slides"][3]["plan"][1].update(owner="", when=" ", kpi="")
    doc["slides"][3]["plan"][2].update(action="", owner="", when="", kpi="")  # an empty row is not a row
    case.put_doc("deck", doc)
    items = check(client, case)
    assert kinds(items) == [("plan_row", "sl4", "fix")] * 2
    assert items[0]["text"] == 'Slide 4 (Plan): plan row 1 ("Stop it now") has no owner.'
    assert items[1]["text"] == 'Slide 4 (Plan): plan row 2 ("Fix the cause") has no owner, date or KPI.'


def test_more_than_five_main_slides_and_no_assumptions(case, client):
    doc = ready_deck(case)
    extra = deck.blank_slide("sl6", "custom", "chart")
    extra.update(title="Weekday explains less than 1 point of the gap", bullets=["Checked"])
    doc["slides"].append(extra)
    doc["seq"]["slide"] = 6
    case.put_doc("deck", doc)
    case.put_doc("notes", {"assumptions": [{"id": "a1", "text": " ", "value": 3}]})
    items = check(client, case)
    assert kinds(items) == [("too_many", None, "note"), ("assumptions", None, "note")]
    assert items[0]["text"] == "6 main slides, aim for 5"


def test_an_appendix_slide_does_not_count_as_a_main_slide(case, client):
    doc = ready_deck(case)
    extra = deck.blank_slide("sl6", "custom", "chart", "appendix")
    extra.update(title="Backup", bullets=["Checked"])
    doc["slides"].append(extra)
    case.put_doc("deck", doc)
    assert check(client, case) == []


@pytest.mark.parametrize("live", [True, False])
def test_a_highlighted_segment_under_30_rows(case, client, monkeypatch, live):
    node = small_table(case)
    ready_deck(case)
    if not live:  # as when app.charts cannot be asked: the rows are counted here
        monkeypatch.setattr(deck, "_charts_fn", lambda *names: None)
    cid = pin(client if live else None, case, {**chart(node, ["Tiny Co"]), "source": "shipments, 312 rows"}, "sl2")
    change(case, 1, title=GOOD, source="Source: shipments")
    items = [item for item in check(client, case) if item["kind"] == "thin_highlight"]
    assert kinds(items) == [("thin_highlight", "sl2", "fix")]
    assert items[0]["text"] == "Slide 2 (Driver): Tiny Co stands on only 12 rows (under 30)"
    # a segment with enough rows is fine
    charts = case.get_doc("charts")
    next(c for c in charts["charts"] if c["id"] == cid)["highlight"] = ["Beta"]
    case.put_doc("charts", charts)
    assert [item for item in check(client, case) if item["kind"] == "thin_highlight"] == []


@pytest.mark.parametrize(
    "state, kind, said",
    [
        ({"status": "numbers_changed", "was": [{"key": "value", "text": "61%", "value": 0.61}], "now": [{"key": "value", "text": "58%", "value": 0.58}], "message": ""},
         "numbers_changed", "Slide 2 (Driver): chart numbers changed since pinned. Says 61%, now 58%."),
        ({"status": "story_changed", "was": [], "now": [], "message": "Story changed: this was about Beta, and Alpha is now on top."},
         "story_changed", "Slide 2 (Driver): chart story changed since pinned. Story changed: this was about Beta, and Alpha is now on top."),
        ({"status": "broken", "was": [], "now": [], "message": 'The column "late" no longer exists in shipments.'},
         "chart_broken", 'Slide 2 (Driver): chart cannot be drawn. The column "late" no longer exists in shipments.'),
    ],
)  # fmt: skip
def test_numbers_changed_story_changed_and_broken(case, client, monkeypatch, state, kind, said):
    node = small_table(case)
    ready_deck(case)
    cid = pin(None, case, {**chart(node, []), "source": "shipments, 312 rows"}, "sl2")
    change(case, 1, title=GOOD)
    monkeypatch.setattr(deck, "chart_status", lambda case, charts, lane=None: {cid: state})
    items = check(client, case)
    assert kinds(items) == [(kind, "sl2", "fix")]
    assert items[0]["text"] == said


def test_numbers_changed_for_real_after_a_fix(case, client):
    """Pinned through POST C/pin, then the data is cleaned further: the slide says so."""
    node = small_table(case)
    ready_deck(case)
    answer = client.post(f"/api/cases/{case.id}/pin", json={"chart": chart(node, ["Beta"]), "explore": None, "slide": "sl2"})
    if answer.status_code != 200:
        pytest.skip("POST C/pin is not there yet")
    assert kinds(check(client, case)) == []
    add_step(case, node, "filter", where={"col": "ship_date", "op": ">=", "value": "2026-03-08"})
    items = check(client, case)
    assert [item["kind"] for item in items] == ["numbers_changed"] and items[0]["slide"] == "sl2"
    assert "now" in items[0]["text"]
    view = client.get(f"/api/cases/{case.id}/deck/view").json()
    assert view["charts"][answer.json()["chart"]["id"]]["status"] == "numbers_changed"
    assert view["check"]["items"] == items


def test_a_chart_that_is_no_longer_pinned_and_a_table_that_is_gone(case, client, monkeypatch):
    node = small_table(case)
    ready_deck(case)
    change(case, 1, charts=["ch9"])
    assert kinds(check(client, case)) == [("chart_gone", "sl2", "fix")]
    monkeypatch.setattr(deck, "_charts_fn", lambda *names: None)
    cid = pin(None, case, {**chart("n77", []), "source": "s"}, "sl2")
    change(case, 1, charts=[cid])
    items = check(client, case)
    assert kinds(items) == [("chart_broken", "sl2", "fix")]
    assert items[0]["text"] == "Slide 2 (Driver): chart cannot be drawn. The table behind this chart no longer exists."
    assert node in case.recipe["nodes"]


def test_text_that_does_not_fit_is_a_note(case, client):
    ready_deck(case)
    change(case, 1, callout={"number": "41 points above everyone else in the network", "text": "x"})
    items = check(client, case)
    assert kinds(items) == [("fit", "sl2", "note")]
    assert items[0]["text"].startswith("Slide 2 (Driver): ")


def test_an_item_about_a_big_number_names_its_slide(case, client):
    """The Answer and the Size slide both have a "big number 3": the item says which one it means."""
    ready_deck(case)
    long = [{"label": "", "value": "", "basis": ""}] * 2 + [{"label": "Late rate", "value": "47% against 6.2%", "basis": ""}]
    change(case, 0, tiles=long)
    change(case, 2, tiles=long)
    items = check(client, case)
    assert kinds(items) == [("fit", "sl1", "note"), ("fit", "sl3", "note")]
    assert [item["text"] for item in items] == [
        f"Slide {n} ({role}): big number 3 is long, so the big numbers are shown in smaller type. Shorten it to keep the usual size."
        for n, role in ((1, "Answer"), (3, "Size"))
    ]
