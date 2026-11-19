"""The practice EDA worked out again from its csv files with nothing but the standard library:
no database, no code of the app. What the tests compare the app's answers with.
"""

from __future__ import annotations

import csv
from datetime import date, datetime
from pathlib import Path

FOLDER = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "late_deliveries"
STEP = date(2026, 3, 9)
CARRIERS = {
    "blueline express": "BlueLine Express", "ironwood freight": "Ironwood Freight", "kestrel logistics": "Kestrel Logistics",
    "kestrel logisitcs": "Kestrel Logistics", "local courier co": "Local Courier Co", "summit parcel": "Summit Parcel",
}  # fmt: skip


def day(text: str) -> date | None:
    """A date written 2026-03-09 or 3/9/2026; None for an empty cell."""
    text = text.strip()
    if not text:
        return None
    return datetime.strptime(text, "%m/%d/%Y" if "/" in text else "%Y-%m-%d").date()


def read(name: str) -> list[dict[str, str]]:
    with open(FOLDER / name, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def typed(row: dict[str, str]) -> dict:
    """The dates of a row as dates; whether it was delivered and whether it was late."""
    out = dict(row)
    for name in ("ship_date", "promised_date", "delivered_date"):
        out[name] = day(row[name])
    out["delivered"] = out["delivered_date"] is not None
    out["late"] = out["delivered"] and out["delivered_date"] > out["promised_date"]
    return out


def as_it_arrives() -> list[dict]:
    """The shipments as the file holds them: only the spaces around a label are gone."""
    return [typed({**row, "carrier": row["carrier"].strip(), "status": row["status"].strip()}) for row in read("shipments.csv")]


def cleaned() -> list[dict]:
    """The true shipments: exact copies dropped, the last row kept for a shipment listed twice,
    one spelling for each carrier and status."""
    seen, once = set(), []
    for row in read("shipments.csv"):
        key = tuple(row.values())
        if key not in seen:
            seen.add(key)
            once.append(row)
    last = {row["shipment_id"]: row for row in once}
    out = []
    for row in last.values():
        fixed = {**row, "carrier": CARRIERS[row["carrier"].strip().lower()], "status": row["status"].strip().capitalize()}
        fixed["status"] = "In Transit" if fixed["status"] == "In transit" else fixed["status"]
        out.append(typed(fixed))
    return out


def rate(rows: list[dict]) -> tuple[float, int, int]:
    """(share of delivered shipments that were late, delivered, late)."""
    delivered = [row for row in rows if row["delivered"]]
    late = sum(row["late"] for row in delivered)
    return late / len(delivered), len(delivered), late


def by(rows: list[dict], column: str) -> dict[str, tuple[float, int, int]]:
    return {key: rate([row for row in rows if row[column] == key]) for key in sorted({row[column] for row in rows})}


def split(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """(shipped before the step, shipped since)."""
    return [row for row in rows if row["ship_date"] < STEP], [row for row in rows if row["ship_date"] >= STEP]


def sizing(rows: list[dict], carrier: str = "Kestrel Logistics", origin: str = "Reno NV", cost: float = 12.5) -> dict:
    """Closing the gap between the segment and everything else, both since the step."""
    since = split(rows)[1]
    here = [row for row in since if row["carrier"] == carrier and row["origin_dc"] == origin]
    rest = [row for row in since if not (row["carrier"] == carrier and row["origin_dc"] == origin)]
    level, volume, _ = rate(here)
    target = rate(rest)[0]
    days = (max(row["ship_date"] for row in since) - STEP).days + 1
    gain = (level - target) * volume
    return {"level": level, "target": target, "volume": volume, "days": days, "gain": gain, "per_week": gain * 7 / days,
            "money_per_week": gain * 7 / days * cost}  # fmt: skip
