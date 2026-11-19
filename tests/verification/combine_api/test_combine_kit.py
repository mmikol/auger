"""Shared pieces for the tests of combining tables and getting data out (join suggestions and
previews, tables that do not exist yet, the SQL console, exports), plus tests of the pieces.

    practice                 fixture: the practice case as the import leaves it (tests/fixtures/practice.py),
                             in this test's own data folder. It is imported once per test run and
                             copied for every test, so a test may change it freely.
    SHIPMENTS, LANES         the rows of the practice files as dicts, read with Python's csv module
    TRUTH                    truth.json of the practice case
    clean(text)              what the import's "remove extra spaces" step leaves of a value
    ids(case)                {table name: node id}
    base(case)               "/api/cases/<id>"
    ok(response)             the JSON of a 200 answer
    refused(response, status=400)   the "message hint" text of an error answer, checked for plain words
    plain(text)              asserts the text holds none of the words the user must never read
    page(case, nid, limit=None)     (columns, rows) of a built table as the API encodes them: the
                             visible columns and [rid, value, ...] per row, read straight from the table
"""

from __future__ import annotations

import csv
import json
import re
import shutil
from pathlib import Path

import pytest

from app import cases, engine
from app.case import Case
from app.config import settings
from app.sqlutil import ORD, RID, cells, qi

SAMPLE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
TRUTH = json.loads((SAMPLE / "truth.json").read_text(encoding="utf-8"))
BANNED = (
    "null", "tuple", "cardinality", "predicate", "p-value", "significant", "standard deviation", "standard error",
    "outlier", "regex", "simpson", "blend",
)  # fmt: skip
LANE_KEY = [{"left": "origin_dc", "right": "origin_dc"}, {"left": "dest_region", "right": "dest_region"}]
CARRIER_KEY = [{"left": "carrier", "right": "Carrier Name"}]

_kept: dict[str, Path] = {}  # the practice case of this test run, made on first use


def read_csv(name: str) -> list[dict]:
    with open(SAMPLE / name, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


SHIPMENTS, LANES = read_csv("shipments.csv"), read_csv("lanes.csv")


def clean(text: str) -> str:
    return " ".join(text.split())


def _import_practice(folder: Path) -> Path:
    """The practice EDA (tests/fixtures/practice.py) in a data folder of its own, every table built;
    returns the case folder."""
    from tests.fixtures.practice import make_practice_case

    before, settings.DATA_DIR = settings.DATA_DIR, folder
    try:
        case = make_practice_case()
        assert all(status["status"] == "ok" for status in engine.statuses(case).values())
        return case.dir
    finally:
        cases.close_all()
        settings.DATA_DIR = before


@pytest.fixture
def practice(tmp_path_factory: pytest.TempPathFactory, data_dir: Path) -> Case:
    if "practice" not in _kept:
        _kept["practice"] = _import_practice(tmp_path_factory.mktemp("combine_practice") / "data")
    source = _kept["practice"]
    shutil.copytree(source, data_dir / "cases" / source.name)
    return cases.get(source.name)


def ids(case: Case) -> dict[str, str]:
    return {node["name"]: nid for nid, node in case.recipe["nodes"].items()}


def base(case: Case) -> str:
    return f"/api/cases/{case.id}"


def ok(response) -> dict:
    assert response.status_code == 200, response.text[:600]
    return response.json()


def plain(text: str) -> str:
    assert text and not any(re.search(rf"\b{re.escape(word)}\b", text.lower()) for word in BANNED), text
    return text


def refused(response, status: int = 400) -> str:
    assert response.status_code == status, response.text[:600]
    error = response.json()["error"]
    return plain(f'{error["message"]} {error.get("hint") or ""}'.strip())


def page(case: Case, nid: str, limit: int | None = None) -> tuple[list[dict], list[list]]:
    visible = engine.columns(case, nid)
    names = "".join(f", {qi(column['name'])}" for column in visible)
    cut = f" LIMIT {limit}" if limit is not None else ""
    return visible, cells(case.query(f"SELECT {RID}{names} FROM {engine.ensure(case, nid)} ORDER BY {ORD}{cut}")[1])


# ---------------------------------------------------------------- the pieces themselves


def test_the_practice_case_holds_the_four_tables_of_the_files(practice):
    statuses = engine.statuses(practice)
    rows = {node["name"]: statuses[nid]["rows"] for nid, node in practice.recipe["nodes"].items()}
    assert rows == {"shipments": len(SHIPMENTS), "lanes": len(LANES), "carriers": 4, "dc_daily": 224}
    assert len(SHIPMENTS) == TRUTH["files"]["shipments.csv"]["rows_in_file"] == 24070
    traps = " ".join(TRUTH["traps"])
    for planted in ("'Reno, NV' vs 'Reno NV'", "listed twice (join fan-out)", "'Local Courier Co' is not in the carrier master"):
        assert planted in traps


def test_every_test_gets_its_own_copy_of_the_practice_case(practice, client):
    lanes = ids(practice)["lanes"]
    assert ok(client.delete(f"{base(practice)}/nodes/{lanes}"))["removed"] == [lanes]
    assert "lanes" not in ids(practice) and (_kept["practice"] / "recipe.json").read_text().count('"lanes"') >= 1


def test_page_reads_a_table_the_way_the_api_encodes_it(practice):
    columns, rows = page(practice, ids(practice)["lanes"], 2)
    assert [column["name"] for column in columns] == ["origin_dc", "dest_region", "std_transit_days", "cost_per_kg_usd"]
    assert rows == [["2", "Reno, NV", "US West", 2, 1.1], ["3", "Reno, NV", "US Central", 3, 1.25]]


def test_plain_refuses_the_words_users_must_not_read():
    assert plain("7 rows have no match.") == "7 rows have no match."
    with pytest.raises(AssertionError):
        plain("The value is NULL.")
