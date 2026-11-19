#!/usr/bin/env python3
"""Build the test fixture "Late deliveries" - messy logistics files with a planted root cause.

A test fixture only (the app ships no sample data). Deterministic (fixed seed). Writes four data
files, the case prompt and truth.json (the planted facts the validation tests check) into
tests/fixtures/late_deliveries/ (next to this file).

    .venv/bin/python tests/fixtures/generate.py

The story: the late-delivery rate roughly doubles from the week of 2026-03-09.
Planted cause: Reno NV ran over capacity, the overflow went to one carrier
(Kestrel Logistics), and that carrier's Reno shipments started arriving late.
Everything else is noise, a red herring, or a data trap.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import random
from pathlib import Path

import xlsxwriter

SEED = 20260316
OUT = Path(__file__).parent / "late_deliveries"
START = dt.date(2026, 2, 2)  # a Monday
WEEKS = 8
CHANGE = dt.date(2026, 3, 9)  # first day of the "after" period
END = START + dt.timedelta(days=WEEKS * 7 - 1)
EXPORTED = END + dt.timedelta(days=4)  # the day the file was pulled; later deliveries are unknown
PER_WEEK = 3000
PENALTY = 12.50  # $ credit paid per late shipment (carriers.xlsx)

DCS = {"Reno NV": 0.30, "Memphis TN": 0.30, "Columbus OH": 0.22, "Dallas TX": 0.18}
REGIONS = {"US West": 0.30, "US Central": 0.22, "US East": 0.30, "Canada": 0.10, "Mexico": 0.08}
CARRIERS = {
    "Kestrel Logistics": "KES",
    "Summit Parcel": "SUM",
    "BlueLine Express": "BLE",
    "Ironwood Freight": "IRN",
}
ORPHAN_CARRIER = "Local Courier Co"  # in shipments, missing from the carrier master
MIX = {  # carrier mix by DC, before the change
    "Reno NV": {"Summit Parcel": 0.55, "Kestrel Logistics": 0.20, "BlueLine Express": 0.25},
    "Memphis TN": {"Summit Parcel": 0.35, "Kestrel Logistics": 0.12, "BlueLine Express": 0.25,
                   "Ironwood Freight": 0.26, ORPHAN_CARRIER: 0.02},
    "Columbus OH": {"Summit Parcel": 0.40, "Kestrel Logistics": 0.10, "BlueLine Express": 0.30,
                    "Ironwood Freight": 0.20},
    "Dallas TX": {"Summit Parcel": 0.30, "Kestrel Logistics": 0.15, "BlueLine Express": 0.25,
                  "Ironwood Freight": 0.28, ORPHAN_CARRIER: 0.02},
}
RENO_MIX_AFTER = {"Summit Parcel": 0.27, "Kestrel Logistics": 0.55, "BlueLine Express": 0.18}
CARRIER_ADJ = {"Summit Parcel": -0.010, "BlueLine Express": 0.0, "Ironwood Freight": 0.010,
               "Kestrel Logistics": 0.015, ORPHAN_CARRIER: 0.020}
SERVICE = {"Ground": (0.70, 0.070), "Express": (0.30, 0.035)}  # share, base late probability
CROSS_BORDER_ADJ = 0.03
PLANTED_LATE_P = 0.50  # Kestrel out of Reno, on or after CHANGE
FAMILIES = {"Phone": 0.40, "Tablet": 0.20, "Laptop": 0.15, "Accessories": 0.25}
TRANSIT = {  # standard Ground transit days by lane
    ("Reno NV", "US West"): 2, ("Reno NV", "US Central"): 3, ("Reno NV", "US East"): 5,
    ("Reno NV", "Canada"): 4, ("Reno NV", "Mexico"): 5,
    ("Memphis TN", "US West"): 4, ("Memphis TN", "US Central"): 2, ("Memphis TN", "US East"): 3,
    ("Memphis TN", "Canada"): 5, ("Memphis TN", "Mexico"): 4,
    ("Columbus OH", "US West"): 5, ("Columbus OH", "US Central"): 2, ("Columbus OH", "US East"): 2,
    ("Columbus OH", "Canada"): 3, ("Columbus OH", "Mexico"): 6,
    ("Dallas TX", "US West"): 3, ("Dallas TX", "US Central"): 2, ("Dallas TX", "US East"): 4,
    ("Dallas TX", "Canada"): 6, ("Dallas TX", "Mexico"): 3,
}
COST_PER_KG = {"US West": 1.10, "US Central": 1.25, "US East": 1.40, "Canada": 2.10, "Mexico": 2.35}


def pick(rng: random.Random, weights: dict):
    return rng.choices(list(weights), weights=list(weights.values()), k=1)[0]


def us_date(d: dt.date) -> str:
    return f"{d.month}/{d.day}/{d.year}"


def build() -> dict:
    rng = random.Random(SEED)
    OUT.mkdir(parents=True, exist_ok=True)
    clean = []  # ground-truth records, before any mess is applied
    sid = 500000
    for day in range(WEEKS * 7):
        ship = START + dt.timedelta(days=day)
        n = round(PER_WEEK / 7 * (0.55 if ship.weekday() >= 5 else 1.18))
        for _ in range(n):
            sid += 1
            dc = pick(rng, DCS)
            region = pick(rng, REGIONS)
            after = ship >= CHANGE
            carrier = pick(rng, RENO_MIX_AFTER if (dc == "Reno NV" and after) else MIX[dc])
            service = pick(rng, {k: v[0] for k, v in SERVICE.items()})
            std = TRANSIT[(dc, region)]
            promised = ship + dt.timedelta(days=max(1, std - 2) if service == "Express" else std)
            p = SERVICE[service][1] + CARRIER_ADJ[carrier]
            if region in ("Canada", "Mexico"):
                p += CROSS_BORDER_ADJ
            planted = carrier == "Kestrel Logistics" and dc == "Reno NV" and after
            if planted:
                p = PLANTED_LATE_P
            late = rng.random() < p
            delay = rng.randint(2, 6) if (late and planted) else rng.randint(1, 4) if late else rng.choice([0, 0, 0, -1])
            delivered = promised + dt.timedelta(days=delay)
            if delivered < ship:
                delivered = ship
            status = "Delivered"
            if rng.random() < 0.015:
                status, delivered = "Cancelled", None
            elif delivered > EXPORTED:
                status, delivered = "In Transit", None
            units = rng.choice([1, 1, 1, 2, 2, 3, 4, 5, 6, 8, 10, 12, 20, 40])
            family = pick(rng, FAMILIES)
            weight_kg = round(units * {"Phone": 0.45, "Tablet": 0.9, "Laptop": 2.6, "Accessories": 0.2}[family]
                              * rng.uniform(0.9, 1.15) + 0.3, 2)
            cost = round(4.5 + weight_kg * COST_PER_KG[region] * (1.6 if service == "Express" else 1.0)
                         * rng.uniform(0.92, 1.1), 2)
            clean.append(dict(
                shipment_id=f"SH{sid}", order_id=f"ORD-{700000 + sid // 2:07d}", ship_date=ship,
                promised_date=promised, delivered_date=delivered, origin_dc=dc, dest_region=region,
                carrier=carrier, service_level=service, product_family=family, units=units,
                weight_kg=weight_kg, freight_cost=cost, status=status,
                late=(status == "Delivered" and delivered > promised), planted=planted, after=after))

    # ---- shipments.csv: the same records with the mess applied -----------------------------
    variants = {
        "Kestrel Logistics": (["Kestrel Logistics", "KESTREL LOGISTICS", "Kestrel Logistics ", "Kestrel Logisitcs"],
                              [0.90, 0.05, 0.03, 0.02]),
        "Summit Parcel": (["Summit Parcel", "Summit parcel"], [0.97, 0.03]),
    }
    rows = []
    for r in clean:
        fmt = us_date if r["origin_dc"] == "Reno NV" else dt.date.isoformat  # Reno exports m/d/yyyy
        names, w = variants.get(r["carrier"], ([r["carrier"]], [1]))
        st = r["status"]
        if st == "Delivered":
            st = rng.choices(["Delivered", "DELIVERED", "delivered "], weights=[0.96, 0.02, 0.02])[0]
        lb = r["origin_dc"] == "Columbus OH"  # Columbus reports weight in pounds
        cost = "N/A" if rng.random() < 0.003 else f"${r['freight_cost']:,.2f}"
        rows.append([
            r["shipment_id"], r["order_id"], fmt(r["ship_date"]), fmt(r["promised_date"]),
            fmt(r["delivered_date"]) if r["delivered_date"] else "", r["origin_dc"], r["dest_region"],
            rng.choices(names, weights=w)[0], r["service_level"], r["product_family"], r["units"],
            round(r["weight_kg"] * 2.20462, 2) if lb else r["weight_kg"], "lb" if lb else "kg", cost, st])
    typo_row = rng.randrange(len(rows)); rows[typo_row][10] = 4000  # a fat-finger outlier
    neg_rows = rng.sample(range(len(rows)), 5)
    for i in neg_rows:
        rows[i][10] = -abs(rows[i][10])  # negative units (returns keyed as shipments)
    exact_dupes = [list(rows[i]) for i in rng.sample(range(len(rows)), 36)]  # a double export
    delivered_idx = [i for i, r in enumerate(clean) if r["status"] == "Delivered"]
    stale = []
    for i in rng.sample(delivered_idx, 18):  # an older "In Transit" copy of a delivered shipment
        old = list(rows[i]); old[4] = ""; old[14] = "In Transit"; stale.append((i, old))
    out_rows = list(rows)
    for i, old in sorted(stale, reverse=True):
        out_rows.insert(i, old)  # the stale copy comes first; the delivered copy is the latest
    out_rows += exact_dupes
    header = ["shipment_id", "order_id", "ship_date", "promised_date", "delivered_date", "origin_dc",
              "dest_region", "carrier", "service_level", "product_family", "units", "weight",
              "weight_uom", "freight_cost", "status"]
    with open(OUT / "shipments.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(header); w.writerows(out_rows)

    # ---- lanes.csv: label mismatch for Reno + one duplicated lane ---------------------------
    with open(OUT / "lanes.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["origin_dc", "dest_region", "std_transit_days", "cost_per_kg_usd"])
        for (dc, region), days in TRANSIT.items():
            w.writerow(["Reno, NV" if dc == "Reno NV" else dc, region, days, COST_PER_KG[region]])
            if (dc, region) == ("Memphis TN", "US East"):
                w.writerow([dc, region, days, 1.55])  # same lane listed twice with another rate

    # ---- carriers.xlsx: title rows above the header, a notes sheet --------------------------
    wb = xlsxwriter.Workbook(str(OUT / "carriers.xlsx"))
    ws = wb.add_worksheet("Carriers")
    bold, pct, money = wb.add_format({"bold": True}), wb.add_format({"num_format": "0%"}), wb.add_format({"num_format": "$#,##0.00"})
    ws.write(0, 0, "Carrier master - exported 2026-04-02", bold)
    ws.write(1, 0, "Source: Transportation Procurement. Penalty = credit owed to the customer per late shipment.")
    for c, h in enumerate(["Carrier Code", "Carrier Name", "Contract Type", "On-Time Target", "Penalty per Late Shipment"]):
        ws.write(3, c, h, bold)
    master = [("KES", "Kestrel Logistics", "Spot / overflow", 0.93), ("SUM", "Summit Parcel", "Primary", 0.96),
              ("BLE", "BlueLine Express", "Primary", 0.95), ("IRN", "Ironwood Freight", "Regional", 0.94)]
    for i, (code, name, contract, target) in enumerate(master):
        ws.write(4 + i, 0, code); ws.write(4 + i, 1, name); ws.write(4 + i, 2, contract)
        ws.write(4 + i, 3, target, pct); ws.write(4 + i, 4, PENALTY, money)
    ws.set_column(0, 4, 26)
    notes = wb.add_worksheet("Notes")
    for i, line in enumerate(["Kestrel was added as the overflow carrier for Reno on 2026-03-09.",
                              "Targets are measured on delivered shipments only (cancelled orders excluded).",
                              "Local couriers are paid per stop and are not in this master."]):
        notes.write(i, 0, line)
    wb.close()

    # ---- dc_daily.csv: mixed capacity units + a totals row ----------------------------------
    shipped: dict = {}
    for r in clean:
        if r["status"] != "Cancelled":
            shipped[(r["origin_dc"], r["ship_date"])] = shipped.get((r["origin_dc"], r["ship_date"]), 0) + r["units"]
    plan = {"Reno NV": 5600, "Memphis TN": 7400, "Columbus OH": 5600, "Dallas TX": 4700}
    tot_plan = tot_ship = 0
    with open(OUT / "dc_daily.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["dc", "date", "planned_capacity", "capacity_uom", "units_shipped"])
        for day in range(WEEKS * 7):
            d = START + dt.timedelta(days=day)
            for dc, cap in plan.items():
                cap_d = round(cap * (0.5 if d.weekday() >= 5 else 1.0))
                u = shipped.get((dc, d), 0)
                if dc == "Reno NV" and d >= CHANGE:
                    u = round(u * 1.22)  # demand surge: Reno runs over its planned capacity
                tot_plan += cap_d; tot_ship += u
                if dc == "Columbus OH":
                    w.writerow([dc, d.isoformat(), cap_d // 10, "cartons (10 units)", u])
                else:
                    w.writerow([dc, d.isoformat(), cap_d, "units", u])
        w.writerow(["TOTAL", "", tot_plan, "", tot_ship])

    (OUT / "PROMPT.txt").write_text(
        "CASE: Late deliveries\n\n"
        "Customer complaints about late deliveries roughly doubled in March. The VP of Logistics asks:\n"
        "what changed, where, and what is it costing us? Recommend what to do this week.\n\n"
        "Files: shipments.csv (one row per shipment, Feb 2 - Mar 29 2026), carriers.xlsx (carrier master\n"
        "with the penalty we credit per late shipment), lanes.csv (standard transit days and cost per kg),\n"
        "dc_daily.csv (planned capacity and units shipped per DC per day).\n\n"
        "A shipment is late when delivered_date is after promised_date. Count delivered shipments only.\n",
        encoding="utf-8")

    # ---- truth.json: what a correct analysis finds ------------------------------------------
    deliv = [r for r in clean if r["status"] == "Delivered"]

    def rate(rs):
        return sum(r["late"] for r in rs) / len(rs) if rs else None

    before = [r for r in deliv if not r["after"]]
    after = [r for r in deliv if r["after"]]
    seg_after = [r for r in after if r["planted"]]
    rest_after = [r for r in after if not r["planted"]]
    kes_reno_before = [r for r in before if r["carrier"] == "Kestrel Logistics" and r["origin_dc"] == "Reno NV"]
    excess = sum(r["late"] for r in seg_after) - rate(rest_after) * len(seg_after)

    def by(rs, key):
        groups: dict = {}
        for r in rs:
            groups.setdefault(r[key], []).append(r)
        return {k: {"n": len(v), "late_rate": round(rate(v), 4)} for k, v in sorted(groups.items())}

    truth = {
        "seed": SEED,
        "period": {"start": START.isoformat(), "end": END.isoformat(), "change_date": CHANGE.isoformat(),
                   "exported": EXPORTED.isoformat()},
        "files": {"shipments.csv": {"rows_in_file": len(out_rows), "true_shipments": len(clean),
                                    "exact_duplicate_rows": len(exact_dupes), "stale_in_transit_copies": len(stale),
                                    "fat_finger_units_row_shipment_id": rows[typo_row][0],
                                    "negative_units_rows": len(neg_rows)}},
        "delivered_shipments": len(deliv),
        "late_rate": {"overall": round(rate(deliv), 4), "before": round(rate(before), 4), "after": round(rate(after), 4)},
        "planted_segment": {
            "carrier": "Kestrel Logistics", "origin_dc": "Reno NV", "from": CHANGE.isoformat(),
            "delivered_after": len(seg_after), "late_rate_after": round(rate(seg_after), 4),
            "late_rate_before": round(rate(kes_reno_before), 4),
            "rest_late_rate_after": round(rate(rest_after), 4),
            "excess_late_shipments_after": round(excess, 1),
            "weeks_after": 3, "penalty_per_late_shipment": PENALTY,
            "excess_penalty_per_week_usd": round(excess * PENALTY / 3, 2),
        },
        "carrier_share_of_delivered": {
            "before": {k: round(v["n"] / len(before), 4) for k, v in by(before, "carrier").items()},
            "after": {k: round(v["n"] / len(after), 4) for k, v in by(after, "carrier").items()},
        },
        "late_rate_by_carrier": {"before": by(before, "carrier"), "after": by(after, "carrier")},
        "late_rate_by_dc": {"before": by(before, "origin_dc"), "after": by(after, "origin_dc")},
        "late_rate_by_service": {"before": by(before, "service_level"), "after": by(after, "service_level")},
        "traps": [
            "shipments: 36 exact duplicate rows; 18 shipments also have a stale 'In Transit' copy (keep the last)",
            "shipments: carrier label variants (case, trailing space, the typo 'Kestrel Logisitcs')",
            "shipments: status label variants ('DELIVERED', 'delivered '); Cancelled rows are out of scope",
            "shipments: Reno rows use m/d/yyyy dates, the rest use yyyy-mm-dd",
            "shipments: weight is in lb for Columbus OH and kg elsewhere (weight_uom)",
            "shipments: freight_cost is text ('$1,234.50', a few 'N/A'); one units value of 4000; 5 negative units",
            "shipments: 'Local Courier Co' is not in the carrier master (orphan key)",
            "lanes: 'Reno, NV' vs 'Reno NV'; the Memphis TN -> US East lane is listed twice (join fan-out)",
            "carriers.xlsx: two title rows and a blank row above the header; a Notes sheet",
            "dc_daily: Columbus capacity is in cartons of 10 units; a TOTAL row at the bottom",
        ],
    }
    (OUT / "truth.json").write_text(json.dumps(truth, indent=2) + "\n", encoding="utf-8")
    return truth


if __name__ == "__main__":
    t = build()
    print(json.dumps({k: t[k] for k in ("delivered_shipments", "late_rate", "planted_segment")}, indent=2))
