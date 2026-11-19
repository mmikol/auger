#!/usr/bin/env python3
"""A table with nothing in it to find: 12 columns to cut by, every one drawn independently of the
two things measured (a late flag and a cost). Any "driver" a tool reports on it is a false alarm.

    python tests/fixtures/generate_noise.py OUT_DIR [--seed 1] [--rows 30000]

writes OUT_DIR/orders_noise_<seed>.csv. Tests call `write(folder, seed, rows)` and get the path.
Only the standard library is used, so the file is the same on every machine for a given seed.
"""

from __future__ import annotations

import argparse
import csv
import random
from datetime import date, timedelta
from pathlib import Path

START = date(2026, 1, 5)
DAYS = 84  # twelve whole weeks
LATE_RATE = 0.10
COLUMNS = {  # column -> how many different values it has (none of them matters)
    "region": 4, "warehouse": 6, "carrier": 5, "service": 2, "product_family": 8, "customer_tier": 3,
    "channel": 4, "packer": 25, "truck_type": 3, "dock": 12, "shift": 3, "sales_rep": 40,
}  # fmt: skip
HEADER = ["order_id", "order_date", *COLUMNS, "late", "cost"]


def rows(seed: int, count: int = 30000) -> list[list[str]]:
    """`count` orders. Volumes are uneven on purpose (some values are rare), outcomes are not."""
    rng = random.Random(seed)
    weights = {name: [rng.uniform(0.3, 3.0) for _ in range(size)] for name, size in COLUMNS.items()}
    out = []
    for number in range(count):
        day = START + timedelta(days=rng.randrange(DAYS))
        cells = [f"{name[:3].upper()}{rng.choices(range(size), weights[name])[0] + 1:02d}" for name, size in COLUMNS.items()]
        late = "yes" if rng.random() < LATE_RATE else "no"
        cost = f"{rng.lognormvariate(3.0, 0.5):.2f}"
        out.append([f"N{number + 1:06d}", day.isoformat(), *cells, late, cost])
    return out


def write(folder: Path, seed: int, count: int = 30000) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"orders_noise_{seed}.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        writer.writerows(rows(seed, count))
    return path


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out_dir", type=Path)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--rows", type=int, default=30000)
    args = parser.parse_args()
    print(write(args.out_dir, args.seed, args.rows))
