"""Shared pieces for the tests of the code view (SPEC 21): an awkward table, and what it takes to
say that two tables are the same.

    HEADER, TYPES, NASTY       the table of tests/verification/core/test_catalog.py (so that its complete
                               form for every step and every kind of table fits) with rows that are hard:
                               blanks of every kind, ties, exact copies, mixed capitals, accents, quotes,
                               a leap day, a negative and a zero, JSON in a cell
    WILD                       {column: the same column under a name with spaces, quotes and an accent}
    nid                        fixture: that table, built
    snapshot(case, nid, at=None) -> (columns, rows)   [(name, type)...] and [[rid, cell...]...] in display order
    same(one, two)             asserts two snapshots are equal: names, types, identities, order, every cell
                               (numbers that are not whole may differ in their last bits: sums run in threads)
    empty(case, nid)           takes every row out of the table with a filter step
"""

from __future__ import annotations

import math

import pytest

from app import engine
from app.sqlutil import ORD, RID, cells, qi
from tests.helpers import add_step, add_table
from tests.verification.core.test_catalog import HEADER, TYPES

NASTY = [
    ["a", "x, y", "5", "1.5", "yes", "2026-03-09", "2026-03-09 10:00:00"],
    ["b", "p, q", "7", "2.5", "no", "2026-03-10", "2026-03-10 11:30:00"],
    ["a", None, None, None, None, None, None],
    ["A", "x, y", "5", "1.5", "yes", "2026-03-09", "2026-03-09 10:00:00"],
    ["a", "x, y", "5", "1.5", "yes", "2026-03-09", "2026-03-09 10:00:00"],
    [None, "  ", "0", "-0.5", "no", "2024-02-29", "2024-02-29 23:59:59"],
    ["  ", "", "-3", "0", None, "2026-12-31", None],
    [" b ", 'Ünï, cödé; "q"', "7", "2.5", "no", "2026-03-10", "2026-03-10 11:30:00"],
    ["é", '{"a": {"b": 1}, "c": [1, 2]}', "1000000", "1000.125", "yes", "1999-01-01", "1999-01-01 00:00:00"],
    ["B", "it's", "7", "2.50", "yes", "2026-03-10", "2026-03-10 11:30:00"],
    ["b", "p, q", "7", "2.5", "no", "2026-03-10", "2026-03-10 11:30:00"],
    ["ß", "x,y", "12", "0.1", "no", "2026-03-11", "2026-03-11 00:00:01"],
]
WILD = {name: f'{name} "new" näme' for name in HEADER}


@pytest.fixture
def nid(case) -> str:
    return add_table(case, "stock", HEADER, NASTY, types=TYPES)


def snapshot(case, nid: str, at: str | None = None) -> tuple[list[tuple[str, str]], list[list]]:
    table = engine.ensure_at(case, nid, at)
    columns = engine.columns_at(case, nid, at)
    listed = ", ".join(qi(column["name"]) for column in columns)
    rows = case.query(f"SELECT {RID}, {listed} FROM {table} ORDER BY {ORD}")[1]
    return [(column["name"], column["type"]) for column in columns], cells(rows)


def _alike(one, two) -> bool:
    if isinstance(one, float) and isinstance(two, float):
        return (math.isnan(one) and math.isnan(two)) or math.isclose(one, two, rel_tol=1e-9, abs_tol=1e-12)
    return type(one) is type(two) and one == two


def same(one: tuple, two: tuple, what: str = "") -> None:
    assert one[0] == two[0], f"{what}: columns differ\n  engine: {one[0]}\n  code:   {two[0]}"
    assert len(one[1]) == len(two[1]), f"{what}: {len(one[1])} rows from the engine, {len(two[1])} from the code"
    for place, (a, b) in enumerate(zip(one[1], two[1])):
        assert len(a) == len(b) and all(_alike(x, y) for x, y in zip(a, b)), f"{what}: row {place} differs\n  engine: {a}\n  code:   {b}"


def empty(case, nid: str) -> str:
    return add_step(case, nid, "filter", where={"sql": "1 = 0"})
