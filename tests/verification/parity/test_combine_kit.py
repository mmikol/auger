"""Shared pieces for the tests of combining tables (joins with all their options, Replace from
table, Stack, lists, blank tables, splitting in two), with every expected row worked out in plain
Python - two loops over the rows, never SQL.

    ORDERS, RATES            the two tables as lists of dicts (ORDERS: 40 rows, RATES: 26 rows)
    tables                   fixture: both as built tables -> (orders id, rates id)
    matches(conds, loose)    [(i, j)] index pairs of ORDERS x RATES for which every condition holds,
                             conds being [(left column, op, right column)]; "=" compares keys as text
                             and a blank key matches nothing
    joined(how, conds, one="all", loose=False) -> [(i | None, j | None)] in the order the join table has
    rows_of(found, take)     those index pairs as the rows of the join table (ORDERS columns, then `take`)
    key(value, loose)        the text a join compares, None for a blank
"""

from __future__ import annotations

import re
from datetime import date, timedelta

import pytest

from tests.helpers import add_table

ORDER_COLUMNS = ["id", "cust", "day", "amt"]
RATE_COLUMNS = ["cust", "from", "to", "rate", "tag"]
_CUSTS = ["acme", "Bolt", "cora", "dune", None, "  ", "Acme", "bolt co"]


def _order(i: int) -> dict:
    return {
        "id": f"O{i}",
        "cust": _CUSTS[(i * 5 + i // 7) % len(_CUSTS)],
        "day": None if i % 11 == 0 else date(2026, 1, 1) + timedelta(days=(i * 13) % 90),
        "amt": None if i % 9 == 0 else (i * 17) % 50,
    }


def _rate(j: int) -> dict:
    start = date(2026, 1, 1) + timedelta(days=(j * 7) % 80)
    return {
        "cust": ["acme", "Bolt", "cora", "ACME", None, "zed", "bolt  co"][j % 7],
        "from": start,
        "to": start + timedelta(days=10 + j % 9),
        "rate": round(1 + j * 0.25, 2),
        "tag": f"T{j}",
    }


ORDERS = [_order(i) for i in range(1, 41)]
RATES = [_rate(j) for j in range(1, 27)]


def _cell(value) -> str | None:
    return None if value is None else value.isoformat() if isinstance(value, date) else str(value)


@pytest.fixture
def tables(case) -> tuple[str, str]:
    orders = add_table(
        case, "orders", ORDER_COLUMNS, [[_cell(row[name]) for name in ORDER_COLUMNS] for row in ORDERS],
        types={"day": "date", "amt": "int"},
    )  # fmt: skip
    rates = add_table(
        case, "rates", RATE_COLUMNS, [[_cell(row[name]) for name in RATE_COLUMNS] for row in RATES],
        types={"from": "date", "to": "date", "rate": "decimal"},
    )  # fmt: skip
    return orders, rates


def key(value, loose: bool = False) -> str | None:
    if value is None or not str(value).strip():
        return None
    return re.sub(r"[\s,.-]+", "", str(value).lower()) if loose else str(value)


def _holds(left, op: str, right, loose: bool) -> bool:
    if op == "=":
        a, b = key(left, loose), key(right, loose)
        return a is not None and a == b
    if left is None or right is None:
        return False
    return {"<": left < right, "<=": left <= right, ">": left > right, ">=": left >= right}[op]


def matches(conds: list[tuple[str, str, str]], loose: bool = False) -> list[tuple[int, int]]:
    found = []
    for i, order in enumerate(ORDERS):
        for j, rate in enumerate(RATES):
            if all(_holds(order[a], op, rate[b], loose) for a, op, b in conds):
                found.append((i, j))
    return found


def joined(how: str, conds: list[tuple[str, str, str]], one: str = "all", loose: bool = False) -> list[tuple]:
    if how == "cross":
        return [(i, j) for i in range(len(ORDERS)) for j in range(len(RATES))]
    found = matches(conds, loose)
    by_left: dict[int, list[int]] = {}
    for i, j in found:
        by_left.setdefault(i, []).append(j)
    if how == "left_only":
        return [(i, None) for i in range(len(ORDERS)) if i not in by_left]
    if how == "left_match":
        return [(i, None) for i in range(len(ORDERS)) if i in by_left]
    matched_right = {j for _, j in found}  # a right row that matches some left row is never a row of its own
    if one != "all":
        by_left = {i: [min(js) if one == "first" else max(js)] for i, js in by_left.items()}
    pairs = [(i, j) for i in sorted(by_left) for j in by_left[i]]
    left_alone = [(i, None) for i in range(len(ORDERS)) if i not in by_left]
    right_alone = [(None, j) for j in range(len(RATES)) if j not in matched_right]
    if how == "inner":
        return pairs
    if how == "left":
        return sorted(pairs + left_alone, key=lambda pair: (pair[0], -1 if pair[1] is None else pair[1]))
    if how == "right":
        return sorted(pairs + right_alone, key=lambda pair: (pair[1], -1 if pair[0] is None else pair[0]))
    if how == "full":
        return sorted(pairs + left_alone, key=lambda pair: (pair[0], -1 if pair[1] is None else pair[1])) + right_alone
    raise AssertionError(how)


def rows_of(found: list[tuple], take: list[str]) -> list[tuple]:
    rows = []
    for i, j in found:
        left = [None] * len(ORDER_COLUMNS) if i is None else [ORDERS[i][name] for name in ORDER_COLUMNS]
        right = [None] * len(take) if j is None else [RATES[j][name] for name in take]
        rows.append((*left, *right))
    return rows
