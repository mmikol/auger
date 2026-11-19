#!/usr/bin/env python3
"""A second practice case of another shape: "Purchase costs" - what one unit costs to buy.

    python tests/fixtures/generate_costs.py OUT_DIR [--seed 20260302]

writes OUT_DIR/purchases.csv, suppliers.csv, PROMPT.txt and truth.json (the planted facts, worked
out from the clean rows before the traps are written into the files). Tests call
`write(folder, seed)` and get the truth back. Only the standard library is used.

The story: the cost per unit looks flat across the whole company, and that is the trap. From
2026-03-02 a new contract makes Volta Components about 30% dearer at the Monterrey plant only. At
the same time every plant buys relatively more of the cheap part families, which pulls the
company-wide cost per unit down by about as much. Like for like - the same part families - the
cost per unit is up, and all of the rise is Volta at Monterrey.

Traps in the files:
  * purchases.csv ends with a TOTAL row;
  * the Gdansk plant books its amounts in EUR (column currency), everyone else in USD
    (the prompt gives the rate: 1 EUR = 1.10 USD);
  * the Gdansk rows write dates as 02.03.2026, the others as 2026-03-02;
  * suppliers.csv lists Volta Components twice (old and new payment terms): joined as it is, every
    Volta purchase is counted twice.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from datetime import date, timedelta
from pathlib import Path

SEED = 20260302
START = date(2026, 1, 5)  # a Monday
WEEKS = 16
CONTRACT = date(2026, 3, 2)  # first day of the new Volta contract (start of week 9)
PER_WEEK = 1250
EUR_USD = 1.10
RISE = 1.30  # Volta at Monterrey from the contract date
PLANTED = ("Volta Components", "Monterrey")

PLANTS = {"Monterrey": 0.30, "Gdansk": 0.22, "Chattanooga": 0.28, "Penang": 0.20}
SUPPLIERS = {  # supplier: (country, payment terms, price level)
    "Volta Components": ("Mexico", "Net 45", 1.00),
    "Harlow Industrial": ("United States", "Net 30", 1.03),
    "Brightwell Parts": ("United Kingdom", "Net 60", 0.98),
    "Osei & Tan Supply": ("Malaysia", "Net 30", 0.96),
    "Nordhavn Metall": ("Poland", "Net 45", 1.02),
}
SHARE_AT = {  # which suppliers a plant buys from, as weights in the order of SUPPLIERS
    "Monterrey": (0.40, 0.25, 0.10, 0.10, 0.15),
    "Gdansk": (0.10, 0.10, 0.25, 0.10, 0.45),
    "Chattanooga": (0.15, 0.45, 0.20, 0.10, 0.10),
    "Penang": (0.10, 0.10, 0.15, 0.55, 0.10),
}
FAMILIES = {  # part family: (unit price in USD, share of orders before, share of orders after)
    "Fasteners": (2.00, 0.300, 0.312),
    "Housings": (9.00, 0.300, 0.303),
    "Motors": (40.00, 0.250, 0.242),
    "Controllers": (75.00, 0.150, 0.143),
}
HEADER = ["po_id", "order_date", "plant", "supplier", "part_family", "units", "amount", "currency"]


def _pick(rng: random.Random, weights: dict | tuple, names: list | None = None) -> str:
    names = list(weights) if names is None else names
    return rng.choices(names, list(weights.values()) if isinstance(weights, dict) else list(weights))[0]


def purchases(seed: int = SEED) -> list[dict]:
    """The true purchases, one per row: dates as dates, amounts in USD."""
    rng = random.Random(seed)
    out = []
    for week in range(WEEKS):
        for _ in range(PER_WEEK):
            day = START + timedelta(days=week * 7 + rng.choices(range(7), (5, 5, 5, 5, 5, 1, 1))[0])
            after = day >= CONTRACT
            plant = _pick(rng, PLANTS)
            supplier = _pick(rng, SHARE_AT[plant], list(SUPPLIERS))
            family = rng.choices(list(FAMILIES), [shares[2 if after else 1] for shares in FAMILIES.values()])[0]
            units = rng.randint(20, 400)
            price = FAMILIES[family][0] * SUPPLIERS[supplier][2] * rng.lognormvariate(0.0, 0.06)
            if after and (supplier, plant) == PLANTED:
                price *= RISE
            out.append({"po_id": f"PO{len(out) + 100001}", "order_date": day, "plant": plant, "supplier": supplier,
                        "part_family": family, "units": units, "amount_usd": round(units * price, 2)})  # fmt: skip
    return out


def cost_per_unit(rows: list[dict]) -> float:
    return sum(row["amount_usd"] for row in rows) / sum(row["units"] for row in rows)


def truth(rows: list[dict], seed: int) -> dict:
    before = [row for row in rows if row["order_date"] < CONTRACT]
    after = [row for row in rows if row["order_date"] >= CONTRACT]

    def planted(row: dict) -> bool:
        return (row["supplier"], row["plant"]) == PLANTED

    here_before, here_after = [row for row in before if planted(row)], [row for row in after if planted(row)]
    units_after = sum(row["units"] for row in here_after)
    excess = sum(row["amount_usd"] for row in here_after) * (1 - 1 / RISE)  # what the new contract adds to the same purchases
    weeks_after = WEEKS - (CONTRACT - START).days // 7
    families = {name: {"before": round(cost_per_unit([row for row in before if row["part_family"] == name]), 4),
                       "after": round(cost_per_unit([row for row in after if row["part_family"] == name]), 4)} for name in FAMILIES}  # fmt: skip
    return {
        "seed": seed,
        "period": {"start": START.isoformat(), "end": (START + timedelta(days=WEEKS * 7 - 1)).isoformat(), "contract_date": CONTRACT.isoformat()},
        "purchases": len(rows),
        "eur_usd": EUR_USD,
        "cost_per_unit": {"overall": round(cost_per_unit(rows), 4), "before": round(cost_per_unit(before), 4), "after": round(cost_per_unit(after), 4)},
        "cost_per_unit_by_family": families,
        "planted_segment": {
            "supplier": PLANTED[0], "plant": PLANTED[1], "from": CONTRACT.isoformat(),
            "purchases_after": len(here_after), "units_after": units_after,
            "cost_per_unit_before": round(cost_per_unit(here_before), 4), "cost_per_unit_after": round(cost_per_unit(here_after), 4),
            "rest_cost_per_unit_after": round(cost_per_unit([row for row in after if not planted(row)]), 4),
            "contract_rise": RISE - 1, "excess_cost_after_usd": round(excess, 2), "weeks_after": weeks_after,
            "excess_cost_per_week_usd": round(excess / weeks_after, 2),
        },  # fmt: skip
        "traps": [
            "purchases: a TOTAL row at the bottom",
            "purchases: Gdansk amounts are in EUR (currency column), the rest in USD; 1 EUR = 1.10 USD",
            "purchases: Gdansk dates are written dd.mm.yyyy, the rest yyyy-mm-dd",
            "suppliers: Volta Components is listed twice (join fan-out doubles its purchases)",
            "the company-wide cost per unit is flat: the mix moved to cheaper part families while Volta at Monterrey rose",
        ],
    }


def write(folder: Path, seed: int = SEED) -> dict:
    """Write the files of the case into `folder`; returns the truth (also saved as truth.json)."""
    folder.mkdir(parents=True, exist_ok=True)
    rows = purchases(seed)
    with open(folder / "purchases.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        booked_units, booked_amount = 0, 0.0
        for row in rows:
            euro = row["plant"] == "Gdansk"
            amount = round(row["amount_usd"] / EUR_USD, 2) if euro else row["amount_usd"]
            day = row["order_date"].strftime("%d.%m.%Y") if euro else row["order_date"].isoformat()
            writer.writerow([row["po_id"], day, row["plant"], row["supplier"], row["part_family"], row["units"], f"{amount:.2f}", "EUR" if euro else "USD"])
            booked_units, booked_amount = booked_units + row["units"], booked_amount + amount
        writer.writerow(["TOTAL", "", "", "", "", booked_units, f"{booked_amount:.2f}", ""])
    with open(folder / "suppliers.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["supplier", "country", "payment_terms", "valid_from"])
        for name, (country, terms, _) in SUPPLIERS.items():
            writer.writerow([name, country, terms, START.isoformat()])
            if name == PLANTED[0]:
                writer.writerow([name, country, "Net 30", CONTRACT.isoformat()])
    (folder / "PROMPT.txt").write_text(
        "CASE: Purchase costs\n\nThe CFO says the cost per unit we buy has not moved all year, yet the Monterrey plant manager\n"
        "complains that parts got dearer in March. Who is right, where, and what is it costing us?\n\n"
        "Files: purchases.csv (one row per purchase order line, Jan 5 - Apr 26 2026; amount is in the\n"
        "currency of the row), suppliers.csv (supplier master). Use 1 EUR = 1.10 USD.\n",
        encoding="utf-8",
    )
    found = truth(rows, seed)
    (folder / "truth.json").write_text(json.dumps(found, indent=2) + "\n", encoding="utf-8")
    return found


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--seed", type=int, default=SEED)
    args = parser.parse_args()
    print(json.dumps(write(args.out_dir, args.seed)["planted_segment"], indent=2))
