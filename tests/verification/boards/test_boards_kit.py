"""Shared pieces for the tests of the path of boards.

    HEADER, ROWS, DATA    60 shipments: three carriers and some blank ones, weights, units, a date per row
    path                  fixture: the table with a path of five steps -
                          types (auto), keep units > 1, [switched off: keep carrier Summit], double = units * 2, sort
                          -> Path(nid, types, keep, off, double, sort)
    builds                fixture: the names of the tables the engine builds from here on
    at_keep(DATA)         the rows that leave the step "keep", in plain Python
    rows_at(case, nid, sid)   the rows of the table as it leaves a step, as dicts
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import pytest

from app import engine, steps
from app.sqlutil import ORD, RID
from tests.helpers import add_step, add_table

HEADER = ["id", "carrier", "weight", "units", "day"]
_CARRIERS = ["Kestrel", "Summit", "Harbor", None]


def _row(i: int) -> list:
    carrier = _CARRIERS[(i * 7 + i // 5) % 4]
    weight = None if i % 13 == 0 else round(((i * 37) % 97) / 2 + 0.5, 1)
    day = None if i % 17 == 0 else (date(2026, 1, 1) + timedelta(days=(i * 11) % 150)).isoformat()
    return [f"S{i}", carrier, None if weight is None else str(weight), str(i % 6), day]


ROWS = [_row(i) for i in range(1, 61)]
DATA = [
    {"id": r[0], "carrier": r[1], "weight": None if r[2] is None else float(r[2]), "units": int(r[3]),
     "day": None if r[4] is None else date.fromisoformat(r[4])}
    for r in ROWS
]  # fmt: skip


@dataclass
class Path:
    nid: str
    types: str
    keep: str
    off: str
    double: str
    sort: str


@pytest.fixture
def path(case) -> Path:
    nid = add_table(case, "shipments", HEADER, ROWS, types={"weight": "decimal", "units": "int", "day": "date"})
    types = case.recipe["nodes"][nid]["steps"][0]["id"]
    keep = add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 1})
    off = add_step(case, nid, "filter", where={"col": "carrier", "op": "=", "value": "Summit"})
    steps.update_step(case, nid, off, enabled=False)
    double = add_step(case, nid, "formula", name="double", expr="units * 2")
    sort = add_step(case, nid, "sort", by=[{"col": "weight", "dir": "desc"}])
    engine.statuses(case)
    return Path(nid, types, keep, off, double, sort)


@pytest.fixture
def builds(monkeypatch) -> list[str]:
    built: list[str] = []
    real = engine._materialize

    def counting(case, cur, state, node, node_hash, inputs):
        built.append(node["name"])
        return real(case, cur, state, node, node_hash, inputs)

    monkeypatch.setattr(engine, "_materialize", counting)
    return built


def at_keep(data: list[dict]) -> list[dict]:
    return [row for row in data if row["units"] > 1]


def rows_at(case, nid: str, sid: str | None) -> list[dict]:
    names, found = case.query(f"SELECT * EXCLUDE ({RID}, {ORD}) FROM {engine.ensure_at(case, nid, sid)} ORDER BY {ORD}")
    return [dict(zip(names, row)) for row in found]


def test_the_kit_reads_the_path_the_way_the_engine_does(case, path):
    assert [row["id"] for row in rows_at(case, path.nid, path.keep)] == [row["id"] for row in at_keep(DATA)]
    assert rows_at(case, path.nid, path.off) == rows_at(case, path.nid, path.keep)  # switched off: nothing changes
    assert len(rows_at(case, path.nid, path.types)) == 60 and {row["carrier"] for row in DATA} == {"Kestrel", "Summit", "Harbor", None}
    assert sorted(row["double"] for row in rows_at(case, path.nid, None)) == sorted(row["units"] * 2 for row in at_keep(DATA))
