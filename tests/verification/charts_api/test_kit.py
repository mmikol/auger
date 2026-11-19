"""The table the chart tests draw from, and a brute-force reference for its numbers.

Nothing below imports the app's chart code: every figure is worked out row by row in plain Python.
The table and three of its columns carry names that need quoting everywhere (quotes, an apostrophe,
a keyword), so every chart query is exercised on them.
"""

from __future__ import annotations

import random
import statistics
from collections import defaultdict
from datetime import date, timedelta
from typing import Any, Callable, Iterator

import pytest

from app.case import Case
from tests.helpers import add_table

TABLE = 'ship "ments" o\'k'
REGION, CHANNEL, COST = 'Region "A"', "select", "cost $ (o'k)"
HEADER = ["id", REGION, "product", CHANNEL, "day", "units", COST, "late"]
TYPES = {"day": "date", "units": "int", COST: "decimal", "late": "bool"}
FIRST_DAY = date(2026, 1, 5)  # a Monday
DAYS = 90
REGIONS = ["north", "south", "east", "west", "O'Brien \"Q\"", "ünïcode", "tiny"]
CHANNELS = ["web", "store", "phone"]
PRODUCTS = [f"P{i:02d}" for i in range(40)]
LATE = {"kind": "share", "where": {"col": "late", "op": "=", "value": True}, "name": "Late rate"}
ROWS = {"kind": "agg", "agg": "count"}
TOTAL_COST = {"kind": "agg", "agg": "sum", "col": COST}
SPLIT_DAY = FIRST_DAY + timedelta(days=45)  # both sides of a split here are 45 days long
SPLIT = {"kind": "split", "col": "day", "at": SPLIT_DAY.isoformat()}


def generate(n: int = 3000, seed: int = 11) -> list[dict]:
    """Rows with structure: lateness depends on the region and steps up for "north" after the
    split day; blanks sit in the region, the cost and the late flag."""
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        region = rng.choices(REGIONS + [None], weights=[30, 24, 18, 14, 6, 4, 0.5, 3.5])[0]
        day = FIRST_DAY + timedelta(days=rng.randrange(DAYS))
        chance = 0.08 + (0.15 if region == "north" else 0.0) + (0.25 if region == "north" and day >= SPLIT_DAY else 0.0)
        rows.append({
            "id": f"R{i:05d}",
            REGION: region,
            "product": PRODUCTS[min(int(rng.expovariate(0.12)), len(PRODUCTS) - 1)],
            CHANNEL: rng.choice(CHANNELS),
            "day": day,
            "units": rng.randint(1, 40),
            COST: None if rng.random() < 0.05 else round(rng.lognormvariate(3.0, 0.8), 2),
            "late": None if rng.random() < 0.03 else rng.random() < chance,
        })  # fmt: skip
    return rows


def as_cells(rows: list[dict]) -> list[list]:
    def text(value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, bool):
            return "true" if value else "false"
        return value.isoformat() if isinstance(value, date) else str(value)

    return [[text(row[name]) for name in HEADER] for row in rows]


@pytest.fixture(scope="module")
def book(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Case, str, list[dict]]]:
    """(case, node id, rows) of the generated table, built once per test module."""
    case = Case.create(tmp_path_factory.mktemp("charts") / "cases" / "c_charts01", "Charts")
    rows = generate()
    nid = add_table(case, TABLE, HEADER, as_cells(rows), types=TYPES)
    yield case, nid, rows
    case.close()


# ---------------------------------------------------------------- the reference


def late_rate(rows: list[dict]) -> float | None:
    return sum(1 for row in rows if row["late"] is True) / len(rows) if rows else None


def total_cost(rows: list[dict]) -> float:
    return sum(row[COST] for row in rows if row[COST] is not None)


def median_cost(rows: list[dict]) -> float | None:
    found = [row[COST] for row in rows if row[COST] is not None]
    return statistics.median(found) if found else None


def grouped(rows: list[dict], key: Callable[[dict], Any]) -> dict[Any, list[dict]]:
    out: dict[Any, list[dict]] = defaultdict(list)
    for row in rows:
        out[key(row)].append(row)
    return dict(out)


def week(row: dict) -> str:
    return (row["day"] - timedelta(days=row["day"].weekday())).isoformat()


def near(found: Any, expected: Any, tolerance: float = 1e-9) -> bool:
    if found is None or expected is None:
        return found is None and expected is None
    return abs(found - expected) <= tolerance * max(1.0, abs(expected))


def test_the_generated_table_has_what_the_chart_tests_rely_on() -> None:
    rows = generate()
    by_region = grouped(rows, lambda row: row[REGION])
    assert set(by_region) == {*REGIONS, None}
    assert len(by_region["tiny"]) < 30 <= len(by_region[None])  # one thin segment, blanks that are not
    assert len(grouped(rows, lambda row: row["product"])) > 12  # more products than any chart shows
    rates = {region: late_rate(found) for region, found in by_region.items() if len(found) >= 30}
    assert max(rates, key=rates.get) == "north"
    assert any(row[COST] is None for row in rows) and any(row["late"] is None for row in rows)


def test_the_table_reads_back_as_generated(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    from tests.helpers import table

    found = table(case, nid, "id", REGION, "day", "units", COST, "late")
    assert len(found) == len(rows)
    for got, row in zip(found[:200], rows):
        assert got[:4] == (row["id"], row[REGION], row["day"], row["units"])
        assert near(got[4], row[COST]) and got[5] == row["late"]
