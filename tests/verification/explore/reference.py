"""An independent, brute-force reference for the Explore tests.

Nothing here imports the app's Explore or stats code: every figure is worked out row by row from
the formulas of docs/design/root-cause-analytics.md, so a response can be checked number by number.
A row is a dict of typed Python values; a measure is a function row -> (a, b) or None when the row
is left out (b is None for a sum or count).
"""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from typing import Any, Callable

Row = dict[str, Any]
Parts = Callable[[Row], "tuple[float, float | None] | None"]

HEADER = ["id", "region", "tier", "flag", "size", "weight", "cost", "units", "day", "status", "late"]
TYPES = {"flag": "bool", "size": "int", "weight": "decimal", "cost": "decimal", "units": "int", "day": "date", "late": "bool"}
FIRST_DAY = date(2026, 1, 5)  # a Monday; 70 days = 10 whole weeks
REGIONS = ["north", "south", "east", "west", "O'Brien \"Q\""]
TIERS = ["gold", "silver", "bronze"]


def generate(n: int = 3000, seed: int = 7) -> list[Row]:
    """Rows with planted structure: cost and lateness depend on region and tier, and blanks sit in
    dimensions and in measure parts."""
    rng = random.Random(seed)
    rows = []
    for i in range(n):
        region = rng.choices(REGIONS + [None, "  "], weights=[30, 25, 20, 15, 6, 3, 1])[0]  # two kinds of blank
        tier = rng.choices(TIERS, weights=[2, 3, 5])[0]
        flag = rng.choices([True, False, None], weights=[45, 50, 5])[0]
        delivered = rng.random() < 0.9
        bad = (0.25 if region == "north" else 0.08) + (0.10 if tier == "gold" else 0.0)
        cost = None if rng.random() < 0.04 else round(rng.uniform(5, 60) + (25 if region == "south" else 0), 2)
        rows.append(
            {
                "id": f"R{i:05d}",
                "region": region,
                "tier": tier,
                "flag": flag,
                "size": rng.randint(1, 6),
                "weight": None if rng.random() < 0.05 else round(rng.uniform(0.5, 40), 1),
                "cost": cost,
                "units": None if rng.random() < 0.03 else rng.choice([0, 1, 1, 2, 3, 5, 8]),
                "day": FIRST_DAY + timedelta(days=rng.randrange(70)),
                "status": "Delivered" if delivered else "Cancelled",
                "late": (rng.random() < bad) if delivered else None,
            }
        )
    return rows


def as_cells(rows: list[Row]) -> list[list[str | None]]:
    """The rows as the text cells of an uploaded file."""

    def text(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, bool):
            return "yes" if value else "no"
        return value.isoformat() if isinstance(value, date) else str(value)

    return [[text(row[name]) for name in HEADER] for row in rows]


# ---------------------------------------------------------------- the formulas, row by row


def kept(rows: list[Row], parts: Parts) -> list[tuple[float, float | None]]:
    return [found for found in map(parts, rows) if found is not None]


def value(pairs: list[tuple[float, float | None]], family: str) -> float | None:
    """sum(a) / sum(b) for a rate, sum(a) for a sum; a rate with nothing underneath gives None."""
    top = math.fsum(a for a, _ in pairs)
    if family == "sum":
        return top
    bottom = math.fsum(b for _, b in pairs)
    return top / bottom if bottom else None


def per_row(pairs: list[tuple[float, float | None]]) -> list[tuple[float, float]]:
    """A sum's hidden companion rate: b = 1 on every row."""
    return [(a, 1.0 if b is None else b) for a, b in pairs]


def rate(pairs: list[tuple[float, float]]) -> float | None:
    bottom = math.fsum(b for _, b in pairs)
    return math.fsum(a for a, _ in pairs) / bottom if bottom else None


def variance(pairs: list[tuple[float, float]]) -> float | None:
    """V = n/(n-1) x sum((a - r b)^2) / (sum b)^2 (design 2.1)."""
    n, r = len(pairs), rate(pairs)
    bottom = math.fsum(b for _, b in pairs)
    if n < 2 or r is None:
        return None
    return n / (n - 1) * math.fsum((a - r * b) ** 2 for a, b in pairs) / bottom**2


def _wide(gap: float, se: float) -> float:
    """How many uncertainties wide a gap is. With no spread at all a gap of 0 is 0 wide and any
    other gap is beyond measure (1e9)."""
    if se > 0:
        return min(abs(gap) / se, 1e9)
    return 0.0 if gap == 0 else 1e9


def is_percent(pairs: list[tuple[float, float | None]]) -> bool:
    """Both parts are 0 or 1 on every row, the top never above the bottom (a "% of rows" measure;
    a count is one too, through its per-row companion)."""
    return bool(pairs) and all(a in (0.0, 1.0) and b in (0.0, 1.0) and a <= b for a, b in per_row(pairs))


def gap(seg: list[tuple[float, float | None]], rest: list[tuple[float, float | None]]) -> dict:
    """A segment against everything else (design 2.4), worked out on the per-row form."""
    s, r = per_row(seg), per_row(rest)
    whole = s + r
    weight = math.fsum(b for _, b in s)
    out: dict[str, Any] = {"n": len(s), "n_rest": len(r), "value": rate(s), "rest_value": rate(r), "overall": rate(whole)}
    out["share"] = weight / math.fsum(b for _, b in whole) if whole and math.fsum(b for _, b in whole) else None
    top = math.fsum(a for a, _ in whole)
    out["top_share"] = math.fsum(a for a, _ in s) / top if top else None
    out["gap"] = out["se"] = out["z"] = out["z_luck"] = out["impact"] = None
    out["score"] = 0.0
    if out["value"] is None or out["rest_value"] is None:
        return out
    out["gap"] = out["value"] - out["rest_value"]
    out["impact"] = out["gap"] * weight
    v_s, v_r = variance(s), variance(r)
    if v_s is None or v_r is None:
        return out
    out["se"] = math.sqrt(v_s + v_r)
    out["z"] = _wide(out["gap"], out["se"])
    # evidence 1 of a noise label is the more cautious of two readings (stats.py, "departs from the
    # design"): the gap is also measured against the spread luck alone would give, with both sides
    # sharing the spread of every row around the overall value
    overall = rate(whole)
    shared = math.fsum((a - overall * b) ** 2 for a, b in whole) / (len(whole) - 1)
    sides = len(s) / math.fsum(b for _, b in s) ** 2 + len(r) / math.fsum(b for _, b in r) ** 2
    out["z_luck"] = min(out["z"], _wide(out["gap"], math.sqrt(shared * sides)))
    conservative = max(0.0, abs(out["gap"]) - 2 * out["se"])
    out["score"] = out["share"] * (1 - out["share"]) * conservative
    return out


def eligible(seg: list, rest: list, found: dict, percent: bool) -> bool:
    """May be shown as a standout: 30 rows a side, for a % 5 hits and 5 misses a side, a gap of at
    least 10% of the overall value (of what is missing, for a % above 80%)."""
    if found["gap"] is None or found["overall"] is None or min(found["n"], found["n_rest"]) < 30:
        return False
    if percent:
        for side in (per_row(seg), per_row(rest)):
            hits = math.fsum(a for a, _ in side)
            if min(hits, math.fsum(b for _, b in side) - hits) < 5:
                return False
    base = abs(found["overall"])
    if percent and found["overall"] > 0.8:
        base = abs(1 - found["overall"])
    return found["gap"] != 0 and abs(found["gap"]) >= 0.10 * base


def spread(segments: list[list], whole: list) -> float:
    """sqrt(sum of w x max(0, (r_seg - R)^2 - V_seg)) (design 2.4)."""
    total = per_row(whole)
    overall, volume = rate(total), math.fsum(b for _, b in total)
    if overall is None or not volume:
        return 0.0
    acc = 0.0
    for seg in segments:
        rows = per_row(seg)
        r, v = rate(rows), variance(rows)
        if r is None or v is None:
            continue
        acc += math.fsum(b for _, b in rows) / volume * max(0.0, (r - overall) ** 2 - v)
    return math.sqrt(acc)


def week(day: date) -> date:
    return day - timedelta(days=day.weekday())


def same_side(seg_rows: list[Row], here_rows: list[Row], parts: Parts, overall_gap: float, period: Callable[[date], date]) -> tuple[int, int]:
    """(k, T'): periods with 20 kept rows on each side, and in how many the segment sits on the
    side of the overall gap (design 2.8)."""
    seg_ids = {id(row) for row in seg_rows}
    k = usable = 0
    for t in sorted({period(row["day"]) for row in here_rows if row["day"] is not None}):
        inside = [row for row in here_rows if row["day"] is not None and period(row["day"]) == t]
        s = per_row(kept([row for row in inside if id(row) in seg_ids], parts))
        r = per_row(kept([row for row in inside if id(row) not in seg_ids], parts))
        if len(s) < 20 or len(r) < 20 or rate(s) is None or rate(r) is None:
            continue
        usable += 1
        if (rate(s) > rate(r)) == (overall_gap > 0) and rate(s) != rate(r):
            k += 1
    return k, usable


def band(x: float | None, edges: list[float]) -> str | None:
    """The label of the range a number falls in ("< e0", "e0 to e1", ..., ">= ek")."""
    if x is None:
        return None

    def show(edge: float) -> str:
        return str(int(edge)) if float(edge).is_integer() else repr(float(edge))

    if x < edges[0]:
        return f"< {show(edges[0])}"
    for low, high in zip(edges, edges[1:]):
        if x < high:
            return f"{show(low)} to {show(high)}"
    return f">= {show(edges[-1])}"
