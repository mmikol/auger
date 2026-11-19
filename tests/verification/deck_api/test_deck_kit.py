"""Shared helpers for the tests of the deck endpoints, plus tests of the helpers themselves.

    practice_case()        the practice case's shipments cleaned by recipe steps (two de-duplications,
                           trimmed and corrected labels), a small carrier table joined on, a chart of
                           the planted answer pinned to the Driver slide, notes and a sizing
    SHIPMENTS              the same rows cleaned in plain Python: the independent side of every number
    rate(rows)             late / delivered of a list of such rows
    pin(client, case, chart, slide)   POST C/pin when app.api.charts answers, else the documents by hand
    png(width, height)     a PNG data URL
    words(value)           every text inside a JSON value, for the banned-word check
    reopen(data)           a .pptx file's bytes as a python-pptx Presentation
"""

from __future__ import annotations

import base64
import csv
import io
import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from pptx import Presentation

from app import cases, deck, nodes
from app.case import Case
from app.config import settings
from tests.helpers import add_step, add_table

SAMPLE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
TRUTH = json.loads((SAMPLE / "truth.json").read_text(encoding="utf-8"))
PLANTED = TRUTH["planted_segment"]
STEP = TRUTH["period"]["change_date"]
BANNED = (
    "null", "tuple", "cardinality", "predicate", "p-value", "significant", "standard deviation", "standard error",
    "outlier", "regex", "simpson", "blend",
)  # fmt: skip
TYPOS = {"Summit parcel": "Summit Parcel", "KESTREL LOGISTICS": "Kestrel Logistics", "Kestrel Logisitcs": "Kestrel Logistics"}
STATUSES = {"DELIVERED": "Delivered", "delivered": "Delivered"}
KNOWN_CARRIERS = ("BlueLine Express", "Ironwood Freight", "Kestrel Logistics", "Summit Parcel")  # Local Courier Co is missing

DELIVERED = {"col": "status", "op": "=", "value": "Delivered"}
LATE_RATE = {
    "kind": "ratio",
    "name": "Late rate",
    "num": {"agg": "count", "where": {"all": [DELIVERED, {"sql": "delivered_date > promised_date"}]}},
    "den": {"agg": "count", "where": DELIVERED},
}
KESTREL = {"col": "carrier", "op": "=", "value": PLANTED["carrier"]}
RENO = {"col": "origin_dc", "op": "=", "value": PLANTED["origin_dc"]}
SINCE = {"col": "ship_date", "op": ">=", "value": STEP}
PATH = [KESTREL, RENO, SINCE]
UNIT_COST = PLANTED["penalty_per_late_shipment"]


def _day(text: str) -> date | None:
    for pattern in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text.strip(), pattern).date()
        except ValueError:
            continue
    return None


def read_shipments() -> tuple[list[str], list[list[str]]]:
    with open(SAMPLE / "shipments.csv", newline="", encoding="utf-8") as handle:
        header, *lines = list(csv.reader(handle))
    return header, lines


def clean_shipments() -> list[dict]:
    """The practice shipments as the recipe of `practice_case` leaves them, worked out without it."""
    header, lines = read_shipments()
    seen, once = set(), []
    for line in lines:  # identical rows: keep the first
        if tuple(line) not in seen:
            seen.add(tuple(line))
            once.append(dict(zip(header, line)))
    last = {row["shipment_id"]: row for row in once}  # same shipment_id: keep the last
    out = []
    for row in last.values():
        carrier, status = row["carrier"].strip(), row["status"].strip()
        row = {**row, "carrier": TYPOS.get(carrier, carrier), "status": STATUSES.get(status, status)}
        row["ship"], row["promised"], row["delivered"] = (_day(row[name]) for name in ("ship_date", "promised_date", "delivered_date"))
        row["counted"] = row["status"] == "Delivered"
        row["late"] = row["counted"] and row["delivered"] is not None and row["promised"] is not None and row["delivered"] > row["promised"]
        row["week"] = row["ship"] - timedelta(days=row["ship"].weekday()) if row["ship"] else None
        out.append(row)
    return out


SHIPMENTS = clean_shipments()


def on_path(row: dict) -> bool:
    return row["carrier"] == PLANTED["carrier"] and row["origin_dc"] == PLANTED["origin_dc"] and row["ship"] is not None and row["ship"] >= date.fromisoformat(STEP)


def rate(found: list[dict]) -> float:
    counted = [row for row in found if row["counted"]]
    return sum(row["late"] for row in counted) / len(counted)


def practice_case() -> dict:
    """Build the scripted analysis. Returns {"case", "shipments", "carriers", "joined"} (node ids)."""
    case = cases.create("Late deliveries")
    header, lines = read_shipments()
    dates = {"to": "date", "formats": ["%Y-%m-%d", "%m/%d/%Y"]}
    types = {"units": {"to": "int"}, "ship_date": dates, "promised_date": dates, "delivered_date": dates}
    shipments = add_table(case, "shipments", header, lines, types=types)
    add_step(case, shipments, "dedupe", keys=None, keep="first")
    add_step(case, shipments, "dedupe", keys=["shipment_id"], keep="last")
    add_step(case, shipments, "text", cols=["carrier", "status"], fn="trim")
    add_step(case, shipments, "map_values", col="carrier", map=TYPOS)
    add_step(case, shipments, "map_values", col="status", map=STATUSES)
    carriers = add_table(case, "carrier info", ["Carrier Name", "mode"], [[name, "road"] for name in KNOWN_CARRIERS])
    params = {"how": "left", "on": [{"left": "carrier", "right": "Carrier Name"}], "match": "exact", "take": None}
    joined = nodes.add_node(case, "join", [shipments, carriers], params, "shipments with carriers")
    return {"case": case, "shipments": shipments, "carriers": carriers, "joined": joined}


def explore_request(node: str, path: list | None = None) -> dict:
    return {"node": node, "measure": LATE_RATE, "scope": None, "path": PATH if path is None else path, "dims": None,
            "compare": None, "time": {"col": "ship_date", "grain": "week"}, "extra_measures": []}  # fmt: skip


def driver_chart(node: str) -> dict:
    return {"type": "bar", "title": "Late rate by carrier", "subtitle": "Late rate by carrier, delivered shipments", "node": node,
            "measure": LATE_RATE, "x": {"col": "carrier"}, "series": None, "filter": None, "sort": "value_desc", "top": 10,
            "highlight": [PLANTED["carrier"]], "reference": None, "labels": "auto", "compare": None, "note": ""}  # fmt: skip


def pin(client, case: Case, chart: dict, slide: str, explore: dict | None = None) -> str:
    """Pin a chart to a slide: through POST C/pin when the charts routes are there and take it,
    otherwise by writing the charts and deck documents the way a pin leaves them. -> chart id."""
    body = {"chart": chart, "explore": explore, "slide": slide}
    answer = client.post(f"/api/cases/{case.id}/pin", json=body) if client is not None else None
    if answer is not None and answer.status_code == 200:
        return answer.json()["chart"]["id"]
    doc = case.get_doc("charts")
    listed = [c for c in doc.get("charts") or []]
    cid = f"ch{len(listed) + 1}"
    stored = {**chart, "id": cid, "headline": chart.get("headline") or chart["title"], "facts": chart.get("facts") or [], "fingerprint": "", "explore": explore}
    case.put_doc("charts", {"seq": {"chart": len(listed) + 1}, "charts": [*listed, stored]})
    made = deck.get_deck(case)
    for target in made["slides"]:
        if target["id"] == slide:
            target["charts"] = [*target["charts"], cid]
            target["title"] = target["title"] or stored["headline"]
    case.put_doc("deck", made)
    return cid


def png(width: int = 768, height: int = 461) -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (40, 90, 160)).save(buffer, "PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def words(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [text for item in value.values() for text in words(item)]
    if isinstance(value, list):
        return [text for item in value for text in words(item)]
    return []


def banned_in(value: Any) -> list[str]:
    """The texts of a JSON value that hold a word the user must never read."""
    return [text for text in words(value) if any(word in text.lower() for word in BANNED)]


def reopen(data: bytes):
    return Presentation(io.BytesIO(data))


def slide_texts(slide) -> list[str]:
    out = []
    for shape in slide.shapes:
        if shape.has_text_frame and shape.text_frame.text.strip():
            out.append(shape.text_frame.text.strip())
        if getattr(shape, "has_table", False) and shape.has_table:
            out.extend(cell.text for row in shape.table.rows for cell in row.cells if cell.text)
    return out


def keep_case(tmp_path_factory, make) -> tuple[Path, str, dict]:
    """Build a case once per module in a data folder of its own: (folder, case id, what make() returned)."""
    folder = tmp_path_factory.mktemp("deck") / "data"
    before = settings.DATA_DIR
    settings.DATA_DIR = folder
    try:
        made = make()
        return folder, made.pop("case").id, made
    finally:
        cases.close_all()
        settings.DATA_DIR = before


# ----------------------------------------------------------------- the helpers themselves


def test_the_cleaned_rows_are_the_true_shipments():
    assert len(SHIPMENTS) == TRUTH["files"]["shipments.csv"]["true_shipments"]
    assert sum(row["counted"] for row in SHIPMENTS) == TRUTH["delivered_shipments"]
    assert round(rate(SHIPMENTS), 4) == TRUTH["late_rate"]["overall"]
    here = [row for row in SHIPMENTS if on_path(row)]
    assert sum(row["counted"] for row in here) == PLANTED["delivered_after"]
    assert round(rate(here), 4) == PLANTED["late_rate_after"]


def test_png_is_a_png_and_banned_words_are_found():
    blob = base64.b64decode(png(10, 6).split(",", 1)[1])
    assert blob.startswith(b"\x89PNG") and Image.open(io.BytesIO(blob)).size == (10, 6)
    assert banned_in({"a": ["fine", {"b": "a NULL value"}]}) == ["a NULL value"]


@pytest.mark.parametrize("text, day", [("2026-03-09", date(2026, 3, 9)), ("3/9/2026", date(2026, 3, 9)), ("soon", None)])
def test_day_reads_both_date_shapes(text, day):
    assert _day(text) == day
