"""Shared pieces for the tests of the operations of SPEC 15, plus tests of the pieces.

    HEADER, ROWS, TYPES      a small awkward table: ties, blanks in every column, a blank group written
                             two ways (no cell, an empty cell), a group of one row, negative numbers, a
                             date in ISO week 1 of the next year, text with accents
    DATA                     the same rows read in plain Python: [{"id", "grp", "val", "qty", "day", "due", "txt"}]
    awkward                  fixture: the table as a source in the test's case; its row identities are "2".."11"
    groups(by=None)          the rows (positions in DATA) of every group, blank cells being one group
    walk(rows, order=None)   those rows in the order a step walks them: by a column (blanks last), ties by position
    same(got, want)          asserts two columns are equal, numbers to within rounding
    quartile(values, p)      a quarter point of a list, interpolated (the usual spreadsheet way)
    shown(number)            a number as a band label writes it: at most four decimals
    new_column(case, nid, op, **params)   adds the step and gives the column it made, in display order
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any

import pytest

from tests.helpers import add_step, add_table, column, names

HEADER = ["id", "grp", "val", "qty", "day", "due", "txt"]
ROWS = [
    ["r1", "A", "10", "3", "2026-01-05", "2026-02-05", "x-1"],
    ["r2", "A", None, "5", "2026-01-03", "2026-01-02", None],
    ["r3", "B", "5", None, "2026-01-04", None, "y-2-z"],
    ["r4", "A", "10", "3", "2026-01-05", "2026-02-04", "X-3"],
    ["r5", None, "7", "1", None, "2026-01-01", "  "],
    ["r6", "B", "-2.5", "8", "2026-02-28", "2026-03-31", "q"],
    ["r7", "C", "4", "2", "2026-03-01", "2026-02-28", "é-ü"],
    ["r8", "A", "0", "0", "2026-01-01", "2027-01-01", ""],
    ["r9", "", "1", "1", "2024-12-30", "2025-12-29", "a-b"],
    ["r10", "B", "5", "12", "2026-01-04", "2026-01-04", "Y-2"],
]
TYPES = {"val": "decimal", "qty": "int", "day": "date", "due": "date"}


def _read(row: list) -> dict:
    cells = dict(zip(HEADER, row))
    return {
        "id": cells["id"],
        "grp": cells["grp"] or None,
        "val": None if cells["val"] is None else float(cells["val"]),
        "qty": None if cells["qty"] is None else int(cells["qty"]),
        "day": None if cells["day"] is None else date.fromisoformat(cells["day"]),
        "due": None if cells["due"] is None else date.fromisoformat(cells["due"]),
        "txt": cells["txt"],
    }


DATA = [_read(row) for row in ROWS]


@pytest.fixture
def awkward(case) -> str:
    return add_table(case, "awkward", HEADER, ROWS, types=TYPES)


def groups(by: str | None = None) -> list[list[int]]:
    found: dict[Any, list[int]] = {}
    for position, row in enumerate(DATA):
        found.setdefault(row[by] if by else None, []).append(position)
    return list(found.values())


def walk(rows: list[int], order: str | None = None) -> list[int]:
    if order is None:
        return list(rows)
    filled = sorted((i for i in rows if DATA[i][order] is not None), key=lambda i: (DATA[i][order], i))
    return filled + [i for i in rows if DATA[i][order] is None]


def same(got: list, want: list) -> None:
    assert len(got) == len(want), (got, want)
    for position, (a, b) in enumerate(zip(got, want)):
        if isinstance(b, float) and a is not None:
            assert float(a) == pytest.approx(b, rel=1e-9, abs=1e-9), (position, got, want)
        else:
            assert a == b and type(a) is type(b), (position, got, want)


def quartile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    at = (len(ordered) - 1) * p
    low = math.floor(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def shown(number: float) -> str:
    text = f"{number:.4f}".rstrip("0").rstrip(".")
    return "0" if text in ("-0", "") else text


def new_column(case, nid: str, op: str, **params: Any) -> list:
    before = names(case, nid)
    add_step(case, nid, op, **params)
    made = [name for name in names(case, nid) if name not in before]
    assert len(made) == 1, made
    return column(case, nid, made[0])


# ---------------------------------------------------------------- the pieces themselves


def test_the_plain_python_copy_reads_the_table_the_way_the_app_does(case, awkward):
    assert column(case, awkward, "val") == [row["val"] for row in DATA]
    assert column(case, awkward, "qty") == [row["qty"] for row in DATA]
    assert column(case, awkward, "day") == [row["day"] for row in DATA]
    assert [value or None for value in column(case, awkward, "grp")] == [row["grp"] for row in DATA]
    assert column(case, awkward, "txt") == [row["txt"] for row in DATA]


def test_the_helpers():
    assert groups("grp") == [[0, 1, 3, 7], [2, 5, 9], [4, 8], [6]] and groups() == [list(range(10))]
    assert walk([0, 1, 3, 7], "day") == [7, 1, 0, 3] and walk([4, 8], "day") == [8, 4]
    assert quartile([1, 2, 3, 4], 0.25) == 1.75 and quartile([5], 0.75) == 5
    assert [shown(x) for x in (10.0, 0.625, -2.5, 1 / 3, 0.0)] == ["10", "0.625", "-2.5", "0.3333", "0"]
    same([1, None, 2.0000000001], [1, None, 2.0])
    with pytest.raises(AssertionError):
        same([1, 2], [1, None])
