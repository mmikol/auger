"""GET C/deck/auto on the practice case after a small scripted analysis (SPEC 10, design 2.9):
the shipments cleaned by recipe steps, a carrier table joined on, the planted answer pinned to the
Driver slide, two assumptions, an open question and a sizing. Every number on the six pages is
set against the same number worked out in plain Python from the csv file.
"""

from __future__ import annotations

import re
import statistics
from collections import defaultdict

import pytest

from app import cases, deck, explore_size, pptx_export
from app.config import settings
from tests.verification.deck_api.test_deck_kit import (
    KNOWN_CARRIERS, LATE_RATE, PATH, PLANTED, SHIPMENTS, TRUTH, UNIT_COST, banned_in, driver_chart, explore_request,
    keep_case, on_path, pin, practice_case, rate,
)  # fmt: skip

HERE = [row for row in SHIPMENTS if on_path(row)]
REST = [row for row in SHIPMENTS if not on_path(row)]
GAP = rate(HERE) - rate(REST)


def points(text: str) -> list[float]:
    """Every "12.3 points" / "12.3%" of a sentence, as numbers."""
    return [float(found.replace(",", "")) for found in re.findall(r"([-+]?\d[\d,]*\.?\d*)\s*(?:points?|%)", text)]


def make() -> dict:
    made = practice_case()
    case = made["case"]
    made["chart"] = pin(None, case, {**driver_chart(made["joined"]), "headline": "Kestrel out of Reno is late 47% of the time, 41 points above the rest"},
                        "sl2", explore_request(made["joined"]))  # fmt: skip
    case.put_doc("notes", {
        "assumptions": [
            {"id": "a1", "text": "Cost of one late shipment", "value": UNIT_COST, "unit": "money", "source": "prompt"},
            {"id": "a2", "text": "Cancelled shipments are left out", "value": None, "unit": "", "source": "data"},
            {"id": "a3", "text": "Cartons per pallet", "value": 40, "unit": "cartons", "source": "estimate"},
        ],
        "questions": "Did Kestrel change its Reno linehaul on Mar 9?\n- Is the penalty really per shipment?\n\n",
    })  # fmt: skip
    doc = deck.get_deck(case)
    doc["slides"][2]["sizing"] = {"node": made["joined"], "measure": LATE_RATE, "scope": None, "path": PATH, "benchmark": "rest",
                                  "unit_cost": UNIT_COST, "unit_name": "late shipment"}  # fmt: skip
    case.put_doc("deck", doc)
    return made


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    return keep_case(tmp_path_factory, make)


@pytest.fixture
def auto(kept, monkeypatch, client):
    folder, case_id, made = kept
    monkeypatch.setattr(settings, "DATA_DIR", folder)
    answer = client.get(f"/api/cases/{case_id}/deck/auto")
    assert answer.status_code == 200, answer.text
    return {page["id"]: page for page in answer.json()["slides"]}, cases.get(case_id), made


def rows_of(page: dict) -> list[list[str]]:
    return page["table"]["rows"]


def test_six_pages_in_the_slide_shape(auto):
    pages, _, _ = auto
    assert list(pages) == ["A1", "A2", "A3", "A4", "A5", "A6"]
    shape = set(deck.blank_slide("x"))
    for key, page in pages.items():
        assert shape <= set(page), key
        assert page["group"] == "appendix" and page["layout"] == "table" and page["title"] == deck.QUESTIONS[key]
        assert page["empty"] is False and page["number"] == key and page["hint"] == ""
        assert rows_of(page) and all(len(row) == len(page["table"]["columns"]) for row in rows_of(page))
    assert not banned_in(list(pages.values()))


def test_a1_the_four_checks_against_plain_python(auto):
    pages, _, _ = auto
    page = pages["A1"]
    checks = {row[0]: row for row in rows_of(page)}
    assert list(checks) == ["Bigger than the normal wobble?", "The same story every week?", "Enough rows?", "More than one bad week?"]
    assert [row[2] for row in rows_of(page)] == ["Passes"] * 4
    assert page["strip"] == "Looks real: 4 of 4 checks pass." and page["verdict"] == "Looks real" and page["passed"] == 4
    # the kicker names what was tested, with both levels
    assert "Kestrel Logistics → Reno NV" in page["kicker"]
    assert points(page["kicker"]) == [round(rate(HERE) * 100, 1), round(rate(REST) * 100, 1)]
    assert round(rate(HERE), 4) == PLANTED["late_rate_after"]

    # 1: the gap against the usual week-to-week movement everywhere else
    weeks = defaultdict(list)
    for row in REST:
        weeks[row["week"]].append(row)
    series = [rate(weeks[week]) for week in sorted(weeks)]
    wobble = statistics.median(abs(b - a) for a, b in zip(series, series[1:]))
    said = checks["Bigger than the normal wobble?"][1]
    assert points(said)[:2] == [round(GAP * 100, 1), round(wobble * 100, 1)]
    assert float(re.search(r"([\d.,]+) times", said).group(1).replace(",", "")) == pytest.approx(GAP / wobble, abs=0.06)
    assert "well outside" in said

    # 2: worse in every week since the step
    assert checks["The same story every week?"][1].startswith(f"Worse in {PLANTED['weeks_after']} of {PLANTED['weeks_after']} weeks")

    # 3: rows on both sides and the margin luck alone gives
    counted, others = sum(r["counted"] for r in HERE), sum(r["counted"] for r in REST)
    said = checks["Enough rows?"][1]
    assert said.startswith(f"{counted:,} rows vs {others:,} elsewhere.")
    assert counted == PLANTED["delivered_after"] and counted + others == TRUTH["delivered_shipments"]
    p = rate(HERE)
    assert points(said) == [round(1.96 * (p * (1 - p) / counted) ** 0.5 * 100, 1), round(GAP * 100, 1)]

    # 4: the gap without the week that adds most to it
    mine = defaultdict(list)
    for row in HERE:
        mine[row["week"]].append(row)
    left = {}
    for week in mine:
        left[week] = rate([r for r in HERE if r["week"] != week]) - rate([r for r in REST if r["week"] != week])
    worst = min(left, key=lambda week: left[week] / GAP)
    said = checks["More than one bad week?"][1]
    assert f"Without {worst.strftime('%b')} {worst.day}, {worst.year} " in said
    assert points(said) == [round(left[worst] * 100, 1), round(GAP * 100, 1), round(left[worst] / GAP * 100, 1)]
    assert page["notes"].startswith("SAY\nLooks real. Solid: 1,334 rows vs 22,159")


def test_a2_assumptions_with_the_size_flexed(auto):
    pages, case, made = auto
    page = pages["A2"]
    assert page["table"]["columns"] == ["Assumption", "Value", "Comes from", "If it is wrong"]
    cost, left_out, cartons = rows_of(page)
    assert cost[:3] == ["Cost of one late shipment", "$12.50", "The prompt"]
    sizing = deck.get_deck(case)["slides"][2]["sizing"]
    base = explore_size.size(case, sizing)["money"]["per_week"]
    low = explore_size.size(case, {**sizing, "unit_cost": UNIT_COST * 0.8})["money"]["per_week"]
    assert low == pytest.approx(base * 0.8, rel=1e-9)
    assert round(base, 2) == PLANTED["excess_penalty_per_week_usd"]  # three weeks since the step: a weekly figure
    money = [float(found.replace(",", "")) for found in re.findall(r"\$([\d,]+(?:\.\d+)?)", cost[3])]
    assert money == [10.0, round(base * 0.8), 15.0, round(base * 1.2), round(base)]
    assert "a week" in cost[3]
    assert left_out == ["Cancelled shipments are left out", "", "The data", ""]
    assert cartons[:3] == ["Cartons per pallet", "40 cartons", "My estimate"] and "32 cartons to 48 cartons" in cartons[3]


def test_a3_every_step_with_its_effect(auto):
    pages, case, made = auto
    page = pages["A3"]
    assert page["table"]["columns"] == ["What I found", "Where", "Rows", "What I did", "Effect"]
    body = rows_of(page)
    files = TRUTH["files"]["shipments.csv"]
    steps = len(case.recipe["nodes"][made["shipments"]]["steps"]) + len(case.recipe["nodes"][made["carriers"]]["steps"])
    assert len(body) == steps + 1  # every step of both tables, then the join itself
    by_table = defaultdict(list)
    for row in body:
        by_table[row[1]].append(row)
    assert list(by_table) == ["shipments", "shipments with carriers"]  # inputs first; "carrier info" has no step
    types, copies, stale, trim, spelled, status = by_table["shipments"]
    assert copies[0] == "Repeated rows" and copies[2] == str(files["exact_duplicate_rows"])
    assert copies[3] == "Deduplicate on all columns, keep first: 36 rows dropped."
    assert copies[4] == f"{files['rows_in_file']:,} rows became {files['rows_in_file'] - 36:,}: 0.1% removed."
    assert stale[2] == str(files["stale_in_transit_copies"]) and "Deduplicate on shipment_id, keep last" in stale[3]
    assert stale[4].startswith(f"24,034 rows became {files['true_shipments']:,}")
    assert trim[0] == "Stray spaces or mixed capitals" and trim[2] == "" and trim[4] == "The table keeps its 24,016 rows."
    assert spelled[0] == "One value spelled several ways" and '"Kestrel Logisitcs"' in spelled[3]
    joined = by_table["shipments with carriers"][0]
    assert joined[0] == "Facts spread over two tables" and joined[4] == "The table has 24,016 rows."


def test_a4_every_column_explore_scored(auto):
    pages, _, _ = auto
    page = pages["A4"]
    assert page["table"]["columns"] == ["What I checked", "Largest gap", "Why it is not the story"]
    body = {row[0]: row for row in rows_of(page)}
    assert {"carrier", "origin_dc", "service_level", "dest_region", "product_family", "week of ship_date"} <= set(body)
    kestrel = [r for r in SHIPMENTS if r["carrier"] == PLANTED["carrier"]]
    others = [r for r in SHIPMENTS if r["carrier"] != PLANTED["carrier"]]
    assert body["carrier"][1].startswith("Kestrel Logistics: ")
    assert points(body["carrier"][1]) == [round(rate(kestrel) * 100, 1), round(rate(others) * 100, 1), round((rate(kestrel) - rate(others)) * 100, 1)]
    assert body["carrier"][2] == body["origin_dc"][2] == "Part of the story: the driver is one of its values."
    assert body["week of ship_date"][2] == "Part of the story: the driver's gap has a start date."
    for name in ("service_level", "dest_region", "product_family"):
        why = body[name][2]
        assert why.startswith(("A real gap, but smaller than the driver's 40.", "Could be noise", "Too small", "Too few")), why
    assert body["status"][1] == "Not broken down" and "Late rate" in body["status"][2]


def test_a5_the_measure_in_words_with_rows_and_join(auto):
    pages, _, _ = auto
    page = pages["A5"]
    assert page["table"]["columns"] == ["Number", "How it is worked out", "Rows it covers", "Joins behind it"]
    (row,) = rows_of(page)
    assert row[0] == "Late rate"
    assert row[1] == 'Rows where status = "Delivered" AND delivered_date > promised_date divided by rows where status = "Delivered".'
    assert row[2].startswith(f'"shipments with carriers": {len(SHIPMENTS):,} rows.')
    matched = sum(r["carrier"] in KNOWN_CARRIERS for r in SHIPMENTS)
    assert 0 < matched < len(SHIPMENTS)
    share = f"{matched / len(SHIPMENTS) * 100:.1f}%"
    assert row[3] == f'{share} of the rows of "shipments" found a match in "carrier info" ({matched:,} of {len(SHIPMENTS):,}).'


def test_a6_open_questions_and_thin_segments(auto):
    pages, _, _ = auto
    body = rows_of(pages["A6"])
    assert body[:2] == [["Open question", "Did Kestrel change its Reno linehaul on Mar 9?"], ["Open question", "Is the penalty really per shipment?"]]
    assert all(kind in ("Open question", "Left as it is", "Thin data") for kind, _ in body)


def test_a_check_left_as_it_is_is_listed(kept, monkeypatch, client):
    folder, case_id, made = kept
    monkeypatch.setattr(settings, "DATA_DIR", folder)
    found = client.get(f"/api/cases/{case_id}/nodes/{made['joined']}/checks").json()["checks"]
    if not found:
        pytest.skip("the joined table has no issue to leave as it is")
    check = found[0]
    case = cases.get(case_id)
    before = case.get_doc("ui")
    try:
        assert client.post(f"/api/cases/{case_id}/nodes/{made['joined']}/checks/{check['id']}/dismiss").status_code == 200
        body = rows_of({p["id"]: p for p in client.get(f"/api/cases/{case_id}/deck/auto").json()["slides"]}["A6"])
        assert ["Left as it is", f"shipments with carriers: {' '.join(check['says'].split())}"] in body
    finally:
        case.put_doc("ui", before)


def test_long_tables_continue_and_every_box_is_inside_the_slide(kept, monkeypatch, client):
    folder, case_id, _ = kept
    monkeypatch.setattr(settings, "DATA_DIR", folder)
    view = client.get(f"/api/cases/{case_id}/deck/view").json()
    labels = {page["id"]: page["label"] for page in view["pages"]}
    assert [page["id"] for page in view["pages"]][:6] == ["sl1", "sl2", "sl3", "sl4", "sl5", "A1"]
    parts = [page for page in view["pages"] if page["slide"] == "A4"]
    assert len(parts) >= 2 and [page["label"] for page in parts] == [f"A4 ({i} of {len(parts)})" for i in range(1, len(parts) + 1)]
    assert [page["id"] for page in parts] == ["A4"] + [f"A4.{i}" for i in range(2, len(parts) + 1)]
    seen = 0
    for page in parts:  # the pages of the long table carry on where the one before stopped
        table = next(box for box in view["boxes"][page["id"]] if box["kind"] == "table")
        assert table["first_row"] == seen and table["total_rows"] == len(view["appendix"][3]["table"]["rows"])
        seen += len(table["rows"])
    assert seen == len(view["appendix"][3]["table"]["rows"])
    assert set(view["boxes"]) == set(labels)
    for page_id, boxes in view["boxes"].items():
        for box in boxes:
            assert box["x"] >= 0 and box["y"] >= 0 and box["w"] >= 0 and box["h"] >= 0, (page_id, box["name"])
            assert box["x"] + box["w"] <= 13.3334 and box["y"] + box.get("table_h", box["h"]) <= 7.5001, (page_id, box["name"])
            for part in box.get("parts", []):
                assert part["x"] >= box["x"] - 1e-6 and part["x"] + part["w"] <= box["x"] + box["w"] + 1e-6, (page_id, part["name"])
    assert not pptx_export.check_fit({"slides": view["appendix"]}, {})  # nothing the app wrote is cut off


def test_the_appendix_is_remembered_until_something_changes(kept, monkeypatch, client):
    folder, case_id, _ = kept
    monkeypatch.setattr(settings, "DATA_DIR", folder)
    case = cases.get(case_id)
    first = deck.auto_appendix(case)
    assert case.memo["deck_appendix"][1] == first and deck.auto_appendix(case) == first
    first[0]["title"] = "changed by the caller"  # a copy: the remembered pages stay as they were
    assert deck.auto_appendix(case)[0]["title"] == "Is it noise?"
    notes = case.get_doc("notes")
    try:
        case.put_doc("notes", {**notes, "questions": "What about returns?"})
        assert deck.auto_appendix(case)[5]["table"]["rows"][0] == ["Open question", "What about returns?"]
    finally:
        case.put_doc("notes", notes)
