"""Fixtures of the Explore tests: tables built once per module, on their own data folders."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterator

import pytest

from app.case import Case
from tests.helpers import add_step, add_table
from tests.verification.explore import reference

SAMPLE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
DATES = {"to": "date", "formats": ["%Y-%m-%d", "%m/%d/%Y"]}


@pytest.fixture(scope="module")
def book(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Case, str, list[dict]]]:
    """(case, node id, rows) of the generated table of `reference.generate`."""
    case = Case.create(tmp_path_factory.mktemp("numbers") / "cases" / "c_numbers1", "Numbers")
    rows = reference.generate()
    nid = add_table(case, "orders", reference.HEADER, reference.as_cells(rows), types=reference.TYPES)
    yield case, nid, rows
    case.close()


@pytest.fixture(scope="module")
def practice(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Case, str]]:
    """The practice EDA's shipments, with the traps of truth.json cleaned by recipe steps: exact
    copies, stale "In Transit" copies, label variants and the mixed date formats."""
    case = Case.create(tmp_path_factory.mktemp("practice") / "cases" / "c_practice", "Late deliveries")
    with open(SAMPLE / "shipments.csv", newline="") as handle:
        header, *rows = list(csv.reader(handle))
    numbers = {"units": {"to": "int"}, "weight": {"to": "decimal"}, "freight_cost": {"to": "decimal", "clean": True}}
    dates = {name: DATES for name in ("ship_date", "promised_date", "delivered_date")}
    nid = add_table(case, "shipments", header, rows, types={**dates, **numbers})
    add_step(case, nid, "dedupe", keys=None, keep="first")
    add_step(case, nid, "dedupe", keys=["shipment_id"], keep="last")
    add_step(case, nid, "text", cols=["carrier", "status"], fn="trim")
    typos = {"Summit parcel": "Summit Parcel", "KESTREL LOGISTICS": "Kestrel Logistics", "Kestrel Logisitcs": "Kestrel Logistics"}
    add_step(case, nid, "map_values", col="carrier", map=typos)
    add_step(case, nid, "map_values", col="status", map={"DELIVERED": "Delivered", "delivered": "Delivered"})
    yield case, nid
    case.close()
