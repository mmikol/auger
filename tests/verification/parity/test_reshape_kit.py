"""The table the reshape tests work on, as plain Python rows, and the sums worked out by hand.

    orders(case) fixture -> node id      24 rows; region and carrier with blanks, units (whole numbers) and cost
                                         (decimals) with blanks, a weight, a day, a moment, a list as text and a JSON cell
    ROWS                                 the same rows as dicts with typed values (None = blank), in table order
    groups(rows, *keys)                  {key tuple: [rows]} in the order a summary lists them (blank last)
    spread, variance, percentile, most_common, weighted, together, slope, close
"""

from __future__ import annotations

import math
from datetime import date, datetime

import pytest

from tests.helpers import add_table

HEADER = ["id", "region", "carrier", "units", "cost", "weight", "day", "seen", "tags", "doc"]
_RAW = [
    # id, region, carrier, units, cost, weight, day, seen, tags, doc
    ("1", "East", "Kestrel", 5, 10.5, 2.0, "2026-01-05", "2026-01-05 08:15:10", "a, b", '{"sku":"K1","dims":{"w":2,"h":3},"parts":["x","y"]}'),
    ("2", "East", "Summit", 3, 20.0, 1.0, "2026-01-05", "2026-01-05 08:15:40", "b", '{"sku":"S1","dims":{"w":5},"parts":[]}'),
    ("3", "East", "Kestrel", None, 7.25, 4.0, "2026-01-07", "2026-01-05 08:17:00", "", '{"sku":"K2","note.text":"dot","parts":["z"]}'),
    ("4", "West", "Kestrel", 8, None, 3.0, "2026-01-20", "2026-01-05 09:00:00", "c,,a", "not json"),
    ("5", "West", "Harbor", 8, 4.0, 0.5, "2026-02-02", "2026-01-05 11:30:00", None, None),
    ("6", "West", "Summit", 2, 16.0, 2.5, "2026-02-02", "2026-01-06 08:15:10", "a", "[1, 2, 3]"),
    ("7", "North", "Harbor", 9, 9.0, 1.5, "2026-04-11", "2026-01-06 08:15:10", "d , e", '{"sku":"H1","dims":{"w":1,"h":1,"d":9}}'),
    ("8", "North", "Harbor", 9, 11.0, 1.5, "2026-04-12", None, "e", '{"sku":null}'),
    ("9", None, "Kestrel", 1, 3.5, 6.0, None, "2026-01-07 00:00:00", "a", '{"sku":"K3","parts":["p","q","r"]}'),
    ("10", "East", None, 5, 2.0, 2.0, "2026-01-06", "2026-01-05 08:15:10", "b, a", '{"dims":{"w":7,"h":8}}'),
    ("11", "East", "Summit", 3, 20.0, 3.0, "2026-03-30", "2026-01-05 08:16:59", "f", "[]"),
    ("12", "West", "Kestrel", 4, 12.0, 0.0, "2026-01-21", "2026-01-05 09:59:59", "a", '"just text"'),
    ("13", "North", "Summit", 6, 1.0, 2.0, "2026-04-11", "2026-01-05 10:00:00", "g", '{"sku":"S9","parts":["only"]}'),
    ("14", "East", "Kestrel", 5, 30.0, 1.0, "2026-01-05", "2026-01-05 08:15:10", "a", '{"sku":"K1"}'),
    ("15", "West", "Harbor", 7, 8.0, 2.0, "2026-02-16", "2026-01-05 08:15:11", "h", '{"sku":"H2","dims":{"h":4}}'),
    ("16", None, None, None, None, 1.0, "2026-01-05", "2026-01-05 08:15:10", None, None),
    ("17", "East", "Summit", 12, 6.5, 2.0, "2026-01-12", "2026-01-05 08:15:10", "a", '{"sku":"S2"}'),
    ("18", "West", "Summit", 2, 16.0, 4.0, "2026-02-03", "2026-01-05 08:15:10", "b", '{"sku":"S3"}'),
    ("19", "North", "Kestrel", 9, 5.0, 1.0, "2026-04-18", "2026-01-05 08:15:10", "a", '{"sku":"K4"}'),
    ("20", "East", "Harbor", 1, 2.5, 1.0, "2026-01-19", "2026-01-05 08:15:10", "c", '{"sku":"H3"}'),
    ("21", "East", "Kestrel", 5, 10.5, 2.0, "2026-01-26", "2026-01-05 08:15:10", "a", '{"sku":"K5"}'),
    ("22", "West", "Kestrel", 6, 13.0, 1.0, "2026-03-02", "2026-01-05 08:15:10", "b", '{"sku":"K6"}'),
    ("23", "North", "Harbor", 3, 9.0, 2.0, "2026-04-20", "2026-01-05 08:15:10", "a", '{"sku":"H4"}'),
    ("24", "East", "Summit", 4, 20.0, 0.5, "2026-01-05", "2026-01-05 08:15:10", "b", '{"sku":"S4"}'),
]  # fmt: skip
TYPES = {"units": "int", "cost": "decimal", "weight": "decimal", "day": "date", "seen": "datetime"}


def _typed(raw: tuple) -> dict:
    row = dict(zip(HEADER, raw))
    row["day"] = date.fromisoformat(row["day"]) if row["day"] else None
    row["seen"] = datetime.fromisoformat(row["seen"]) if row["seen"] else None
    row["tags"] = row["tags"] or None  # empty text is a blank
    return row


ROWS = [_typed(raw) for raw in _RAW]


@pytest.fixture
def orders(case) -> str:
    cells = [[None if value is None else str(value) for value in raw] for raw in _RAW]
    return add_table(case, "orders", HEADER, cells, types=TYPES)


def groups(rows: list[dict], *keys) -> dict[tuple, list[dict]]:
    """{(key values): [rows]} sorted the way a summary lists its groups: by value, blanks last.
    A key is a column name or a function of the row."""
    found: dict[tuple, list[dict]] = {}
    for row in rows:
        found.setdefault(tuple(key(row) if callable(key) else row[key] for key in keys), []).append(row)
    order = sorted(found, key=lambda values: tuple((value is None, value if value is not None else 0) for value in values))
    return {values: found[values] for values in order}


def filled(rows: list[dict], name: str) -> list:
    return [row[name] for row in rows if row[name] is not None]


def variance(values: list[float]) -> float | None:
    """Of a sample: the squared distances from the average, added up, over one less than the count."""
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    return sum((value - mean) ** 2 for value in values) / (len(values) - 1)


def spread(values: list[float]) -> float | None:
    found = variance(values)
    return None if found is None else math.sqrt(found)


def percentile(values: list[float], p: float) -> float | None:
    """The value p percent of the way through the sorted values, on a straight line between neighbours."""
    if not values:
        return None
    ordered = sorted(values)
    spot = (len(ordered) - 1) * p / 100
    low = math.floor(spot)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (spot - low)


def most_common(values: list):
    """The value met most often; of several that often, the lowest."""
    if not values:
        return None
    counts = {value: values.count(value) for value in values}
    best = max(counts.values())
    return min(value for value, count in counts.items() if count == best)


def weighted(rows: list[dict], name: str, weight: str) -> float | None:
    pairs = [(row[name], row[weight]) for row in rows if row[name] is not None and row[weight] is not None]
    total = sum(w for _, w in pairs)
    return sum(value * w for value, w in pairs) / total if pairs and total else None


def _pairs(rows: list[dict], a: str, b: str) -> list[tuple[float, float]]:
    return [(row[a], row[b]) for row in rows if row[a] is not None and row[b] is not None]


def together(rows: list[dict], a: str, b: str) -> float | None:
    """How two columns move together, -1 to 1 (Pearson); blank when either never changes."""
    pairs = _pairs(rows, a, b)
    if len(pairs) < 2:
        return None
    mean_a, mean_b = sum(x for x, _ in pairs) / len(pairs), sum(y for _, y in pairs) / len(pairs)
    cross = sum((x - mean_a) * (y - mean_b) for x, y in pairs)
    spread_a, spread_b = sum((x - mean_a) ** 2 for x, _ in pairs), sum((y - mean_b) ** 2 for _, y in pairs)
    return cross / math.sqrt(spread_a * spread_b) if spread_a and spread_b else None


def slope(rows: list[dict], y: str, x: str) -> float | None:
    """How much y changes per one more of x, on the best straight line."""
    pairs = _pairs(rows, y, x)
    if len(pairs) < 2:
        return None
    mean_y, mean_x = sum(a for a, _ in pairs) / len(pairs), sum(b for _, b in pairs) / len(pairs)
    spread_x = sum((b - mean_x) ** 2 for _, b in pairs)
    return sum((a - mean_y) * (b - mean_x) for a, b in pairs) / spread_x if spread_x else None


def close(got, want) -> bool:
    if got is None or want is None:
        return got is None and want is None
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        return math.isclose(float(got), float(want), rel_tol=1e-9, abs_tol=1e-9)
    return got == want


def same(got: list, want: list) -> bool:
    """Two tables, cell by cell: numbers within rounding, everything else equal."""
    return len(got) == len(want) and all(len(a) == len(b) and all(close(x, y) for x, y in zip(a, b)) for a, b in zip(got, want))
