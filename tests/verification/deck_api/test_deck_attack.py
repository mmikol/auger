"""Regression tests from attacking the deck endpoints: periods without rows, measures that are
not rates, names and values full of quotes, documents that are not what they should be."""

from __future__ import annotations

import random
import re
import statistics

import pytest

from app import cases, deck
from tests.helpers import SLOW_SQL, Background, add_step, add_table, wait_for_lane
from tests.verification.deck_api.test_deck_kit import banned_in, pin, png, reopen


def auto(client, case) -> dict:
    answer = client.get(f"/api/cases/{case.id}/deck/auto")
    assert answer.status_code == 200, answer.text
    assert not banned_in(answer.json())
    return {page["id"]: page for page in answer.json()["slides"]}


def costs(case, days_of_k: tuple[int, ...]) -> tuple[str, list[list[str]]]:
    """3,000 rows over 40 days; carrier K ships only on `days_of_k` and costs 10 more."""
    random.seed(3)
    body = []
    for i in range(3000):
        k = i % 5 == 0
        day = days_of_k[i % len(days_of_k)] if k else i % 40
        cost = round(random.gauss(30 if k else 20, 5), 2)
        body.append(["K" if k else random.choice("ABC"), f"{cost}", f"2026-{1 + day // 28:02d}-{1 + day % 28:02d}"])
    return add_table(case, "costs", ["carrier", "cost", "day"], body, types={"cost": {"to": "decimal"}, "day": {"to": "date"}}), body


def chart(node: str, measure: dict) -> dict:
    return {"type": "bar", "title": "Cost by carrier", "node": node, "measure": measure, "x": {"col": "carrier"}, "highlight": ["K"]}


def test_a_period_without_rows_of_the_driver_is_not_a_period_to_set_aside(case, client):
    """K ships on two days only. The days in between hold none of its rows: setting one of them
    aside changes nothing, and they must not make "not just one bad day" look checked."""
    node, _ = costs(case, (3, 31))
    pin(None, case, {**chart(node, {"kind": "agg", "agg": "avg", "col": "cost"}), "explore": {
        "node": node, "measure": {"kind": "agg", "agg": "avg", "col": "cost"}, "scope": None,
        "path": [{"col": "carrier", "op": "=", "value": "K"}], "time": {"col": "day", "grain": "day"}}}, "sl2")  # fmt: skip
    last = auto(client, case)["A1"]["table"]["rows"][3]
    assert last[0] == "More than one bad day?" and last[2] == "Not checked"
    assert last[1] == "Fewer than 3 days."


@pytest.mark.parametrize("agg, unit", [("avg", ""), ("sum", " per row")])
def test_an_average_and_a_total_against_plain_python(case, client, agg, unit):
    node, body = costs(case, (3, 10, 17, 24, 31, 38))
    pin(None, case, chart(node, {"kind": "agg", "agg": agg, "col": "cost"}), "sl2")
    pages = auto(client, case)
    mine = [float(row[1]) for row in body if row[0] == "K"]
    rest = [float(row[1]) for row in body if row[0] != "K"]
    here, there = statistics.mean(mine), statistics.mean(rest)
    assert pages["A1"]["kicker"].endswith(f"{here:.2f}{unit} vs {there:.2f}{unit} elsewhere")
    checks = pages["A1"]["table"]["rows"]
    assert checks[2][1] == "600 rows vs 2,400 elsewhere."
    # the gap without the day that adds most to it
    by_day = {}
    for row in body:
        by_day.setdefault(row[2], []).append(row)
    left = {}
    for day in {row[2] for row in body if row[0] == "K"}:
        a = [float(r[1]) for r in body if r[0] == "K" and r[2] != day]
        b = [float(r[1]) for r in body if r[0] != "K" and r[2] != day]
        left[day] = statistics.mean(a) - statistics.mean(b)
    worst = min(left, key=lambda day: left[day] / (here - there))
    said = [float(found) for found in re.findall(r"([-+]\d+\.?\d*)", checks[3][1])]
    assert said[:2] == [pytest.approx(left[worst], abs=0.006), pytest.approx(here - there, abs=0.006)]
    assert checks[3][2] == "Passes"
    top = pages["A4"]["table"]["rows"][0]
    assert top[0] == "carrier" and top[1] == f"K: {here:.2f}{unit} vs {there:.2f}{unit} elsewhere (+{here - there:.2f}{unit})"


def test_a_count_of_rows_has_nothing_to_test(case, client):
    node, _ = costs(case, (3, 31))
    pin(None, case, chart(node, {"kind": "agg", "agg": "count"}), "sl2")
    pages = auto(client, case)
    assert pages["A1"]["empty"] and pages["A1"]["hint"].startswith("The Driver chart counts rows")
    assert pages["A4"]["empty"] and "counts rows" in pages["A4"]["hint"]
    assert pages["A5"]["table"]["rows"][0][:2] == ["Rows", "The number of rows."]


def test_a_measure_explore_cannot_break_down_says_so_plainly(case, client):
    node, _ = costs(case, (3, 31))
    pin(None, case, chart(node, {"kind": "agg", "agg": "median", "col": "cost"}), "sl2")
    pages = auto(client, case)
    assert pages["A1"]["empty"] and pages["A1"]["hint"].startswith("Explore cannot break down Median cost")
    assert pages["A4"]["empty"] and pages["A5"]["table"]["rows"][0][0] == "Median cost"
    assert client.get(f"/api/cases/{case.id}/deck/view").status_code == 200


def test_names_and_values_full_of_quotes(case, client):
    table, column, flag = 'ship "ments" select', "car'rier \"x\" 名前", "late?"
    names = ["O'Brien & \"Sons\"", "select * from x; --", "名前 ✓", "", "100%"]
    random.seed(7)
    body = [[names[i % 5], "yes" if random.random() < (0.5 if i % 5 == 0 else 0.1) else "no", f"2026-0{1 + i % 3}-{1 + (i * 7) % 28:02d}"] for i in range(1500)]
    node = add_table(case, table, [column, flag, "from"], body, types={"from": {"to": "date"}})
    add_step(case, node, "text", cols=[column], fn="trim")
    measure = {"kind": "share", "name": 'Late "rate"', "where": {"col": flag, "op": "=", "value": "yes"}}
    cid = pin(client, case, {"type": "bar", "title": "t", "node": node, "measure": measure, "x": {"col": column}, "series": None,
                             "filter": None, "highlight": [names[0]], "sort": "value_desc", "top": 10}, "sl2")  # fmt: skip
    pages = auto(client, case)
    mine = [row for row in body if row[0] == names[0]]
    rest = [row for row in body if row[0] != names[0]]
    here, there = (sum(row[1] == "yes" for row in rows) / len(rows) for rows in (mine, rest))
    assert pages["A1"]["kicker"] == f'{names[0]}: Late "rate" {here * 100:.1f}% vs {there * 100:.1f}% elsewhere'
    assert pages["A3"]["table"]["rows"][-1][1] == table and column in pages["A3"]["table"]["rows"][-1][3]
    assert pages["A4"]["table"]["rows"][0][0] == column
    # the chart's table stands in for a missing picture, with the same odd names
    for images in ({}, {cid: png()}):
        made = client.post(f"/api/cases/{case.id}/deck/export.pptx", json={"images": images})
        assert made.status_code == 200 and len(reopen(made.content).slides) >= 5
    slide = reopen(made.content).slides[0]
    assert any(shape.shape_type == 13 for shape in slide.shapes)  # a picture


ODD_DECKS = [
    {"slides": [None, 3, "x", {}, {"id": None, "charts": [None, 3, {"id": "ch1"}, {"x": 1}], "tiles": "x", "plan": [None, 3, ["a", "b"]],
                                    "left": [], "right": "r", "table": [[1, 2], [3]], "bullets": {"a": 1}, "callout": "big",
                                    "notes": {"say": ["hi"], "if_asked": [{"q": "why", "a": "so", "page": "A1"}]}, "title": 12345,
                                    "group": 5, "role": 9, "layout": None, "source": None, "sizing": "x"}]},
    {"slides": [], "title": None, "seq": 3},
    {"slides": [{"id": "a", "title": "x" * 5000, "bullets": ["y" * 3000] * 40, "table": {"columns": ["c"] * 40, "rows": [["v"] * 40] * 300}}]},
    {"slides": [{"id": "sl1", "title": "dup"}, {"id": "sl1", "title": "dup 2", "group": "appendix"}]},
]  # fmt: skip
ODD_CHARTS = [
    {"charts": "x"},
    {"charts": [None, {"id": "ch1"}, {"id": "ch1", "node": "n9", "measure": "m", "x": 3, "highlight": "h", "facts": "f", "explore": [1]}, {"id": 5}]},
]
ODD_NOTES = [
    {"assumptions": "x", "questions": 5},
    {"assumptions": [None, {"text": None}, {"text": "a", "value": "12", "unit": 5, "source": 7}, {"text": "b", "value": 1e308, "unit": "money", "source": "prompt"}],
     "questions": [{"text": "q1"}, "q2", None]},
]  # fmt: skip


@pytest.mark.parametrize("doc", ODD_DECKS)
@pytest.mark.parametrize("charts", ODD_CHARTS)
@pytest.mark.parametrize("notes", ODD_NOTES)
def test_documents_that_are_not_what_they_should_be_never_stop_the_deck(case, client, doc, charts, notes):
    case.put_doc("deck", doc)
    case.put_doc("charts", charts)
    case.put_doc("notes", notes)
    case.put_doc("ui", {"dismissed": {"n1": "x", "n2": [1, None]}})
    for path in ("deck/view", "deck/auto", "deck/check"):
        answer = client.get(f"/api/cases/{case.id}/{path}")
        assert answer.status_code == 200, (path, answer.text)
        assert not banned_in(answer.json())
    made = client.post(f"/api/cases/{case.id}/deck/export.pptx", json={"images": {"ch1": png()}})
    assert made.status_code == 200, made.text
    reopen(made.content)
    for slide in doc["slides"] or [{}]:
        boxes = client.post(f"/api/cases/{case.id}/deck/boxes", json={"slide": slide})
        assert boxes.status_code == (200 if isinstance(slide, dict) else 400), boxes.text


def test_notes_kept_as_blocks_are_exported_as_they_are(case, client):
    doc = deck.new_deck("x")
    doc["slides"][0].update(title="Late deliveries cost 12 a week", notes={"say": ["Open with the cost."], "if_asked": [{"q": "Why?", "a": "Kestrel", "page": "A1"}]})
    case.put_doc("deck", doc)
    notes = reopen(client.post(f"/api/cases/{case.id}/deck/export.pptx", json={}).content).slides[0].notes_slide.notes_text_frame.text
    assert notes == "SAY\nOpen with the cost.\n\nIF ASKED\nWhy? → Kestrel → A1"


def test_empty_and_one_row_tables(case, client):
    measure = {"kind": "share", "where": {"col": "late", "op": "=", "value": "yes"}}
    empty = add_table(case, "empty", ["carrier", "late", "d"], [])
    one = add_table(case, "one", ["carrier", "late", "d"], [["A", "yes", "2026-01-01"]], types={"d": {"to": "date"}})
    for node in (empty, one):
        case.put_doc("charts", {})
        case.put_doc("deck", deck.new_deck("x"))
        pin(None, case, {"type": "bar", "title": "One table", "node": node, "measure": measure, "x": {"col": "carrier"}, "highlight": ["A"]}, "sl2")
        pages = auto(client, case)
        assert pages["A1"]["empty"] and pages["A1"]["hint"]
        assert client.get(f"/api/cases/{case.id}/deck/view").status_code == 200
        assert client.post(f"/api/cases/{case.id}/deck/export.pptx", json={}).status_code == 200


def test_a_newer_view_on_the_lane_stops_the_older_one_and_nothing_half_done_is_remembered(case, client, monkeypatch):
    node, _ = costs(case, (3, 10, 17, 24, 31, 38))
    pin(None, case, chart(node, {"kind": "agg", "agg": "avg", "col": "cost"}), "sl2")
    real, calls = deck._lineage, []

    def slow_once(case, charts):
        calls.append(1)
        if len(calls) == 1:  # the older request hangs in the middle of the appendix
            case.query(SLOW_SQL, lane="explore")
        return real(case, charts)

    monkeypatch.setattr(deck, "_lineage", slow_once)
    path = f"/api/cases/{case.id}/deck/view"
    older = Background(lambda: client.get(path, headers={"X-Lane": "explore"}))
    wait_for_lane(cases.get(case.id), "explore")
    newer = client.get(path, headers={"X-Lane": "explore"})
    assert newer.status_code == 200, newer.text
    assert older.done().result.status_code == 499
    assert older.seconds < 8
    pages = {page["id"]: page for page in newer.json()["appendix"]}
    assert not pages["A1"]["empty"] and not pages["A4"]["empty"]
    assert client.get(f"/api/cases/{case.id}/deck/auto").json()["slides"] == newer.json()["appendix"]
