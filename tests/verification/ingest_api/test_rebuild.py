"""A case always rebuilds from its originals (SPEC 14): after db.duckdb was deleted or damaged and
after an export and import, every table is the same as before, row for row. And files can be read
under any memory setting."""

from __future__ import annotations

import io
import zipfile

import pytest

from app import cases, engine, ingest
from app.config import settings
from app.sqlutil import ORD, qi
from tests.helpers import add_table
from tests.verification.ingest_api.test_ingest_kit import PRACTICE, SAMPLE, drop, layout, new_case, paste, workbook


def everything(cid: str) -> dict[str, tuple]:
    """Every table of the case, hidden columns included: {table name: (column names, rows)}."""
    case = cases.get(cid)
    found = {}
    for nid, node in case.recipe["nodes"].items():
        found[node["name"]] = case.query(f"SELECT * FROM {engine.ensure(case, nid)} ORDER BY {qi(ORD)}")
    return found


def raw_tables(cid: str) -> list[str]:
    listed = "SELECT table_name FROM duckdb_tables() WHERE schema_name = 'x' AND starts_with(table_name, 'raw_') ORDER BY 1"
    return [row[0] for row in cases.get(cid).query(listed)[1]]


def a_full_case(client) -> tuple[str, dict]:
    """The practice files, a workbook read from its hidden sheet, pasted cells and a table built from two others."""
    cid = new_case(client)
    drop(client, cid, *PRACTICE)
    book = workbook({"Data": [["k", "v"], ["a", 1], ["b", 2]], "Secret": [["code", "price"], ["X1", 9.5], ["X2", 7.25]]}, hidden=("Secret",))
    added = drop(client, cid, ("book.xlsx", book))
    layout(client, cid, added["added"][0], sheet=1)
    paste(client, cid, "site\tregion\nReno NV\tWest\nDallas TX\tSouth\n", name="regions")
    shipments = next(nid for nid, node in added["recipe"]["nodes"].items() if node["name"] == "shipments")
    carriers = next(nid for nid, node in added["recipe"]["nodes"].items() if node["name"] == "carriers")
    join = {"how": "left", "on": [{"left": "carrier", "right": "Carrier Name"}], "match": "loose", "take": None}
    made = client.post(f"/api/cases/{cid}/nodes", json={"kind": "join", "inputs": [shipments, carriers], "params": join})
    assert made.status_code == 200, made.text[:300]
    return cid, client.get(f"/api/cases/{cid}/state?wait=1").json()


def test_deleting_the_database_and_reopening_the_case_gives_identical_tables(client):
    cid, state = a_full_case(client)
    before = everything(cid)
    assert set(before) == {"shipments", "lanes", "carriers", "dc_daily", "book", "regions", "shipments_carriers"}
    assert len(before["shipments"][1]) == 24070 and len(before["shipments_carriers"][1]) == 24070
    folder = cases.get(cid).dir
    cases.close_all()
    for name in ("db.duckdb", "db.duckdb.wal"):
        (folder / name).unlink(missing_ok=True)
    assert not (folder / "db.duckdb").exists()

    again = client.get(f"/api/cases/{cid}/state?wait=1").json()
    assert again["recipe"] == state["recipe"] and again["files"] == state["files"]
    assert {nid: status["status"] for nid, status in again["nodes"].items()} == {nid: "ok" for nid in state["nodes"]}
    assert {nid: status["hash"] for nid, status in again["nodes"].items()} == {nid: status["hash"] for nid, status in state["nodes"].items()}
    assert {nid: status["rows"] for nid, status in again["nodes"].items()} == {nid: status["rows"] for nid, status in state["nodes"].items()}
    assert everything(cid) == before
    assert raw_tables(cid) == ["raw_f1_0", "raw_f2_0", "raw_f3_0", "raw_f3_1", "raw_f4_0", "raw_f5_0", "raw_f5_1", "raw_f6_0"]


def test_a_damaged_database_is_replaced_and_the_tables_come_back(client):
    cid = new_case(client)
    drop(client, cid, "lanes.csv", "carriers.xlsx")
    before = everything(cid)
    folder = cases.get(cid).dir
    cases.close_all()
    (folder / "db.duckdb").write_bytes(b"this is not a database" * 100)
    (folder / "db.duckdb.wal").unlink(missing_ok=True)
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    assert all(status["status"] == "ok" for status in state["nodes"].values())
    assert everything(cid) == before


def test_export_then_import_keeps_the_tables(client):
    cid, state = a_full_case(client)
    before = everything(cid)
    exported = client.get(f"/api/cases/{cid}/export.zip")
    assert exported.status_code == 200
    packed = zipfile.ZipFile(io.BytesIO(exported.content)).namelist()
    assert "db.duckdb" not in packed and not any(name.endswith(".tmp") for name in packed)
    originals = sorted(name for name in packed if name.startswith("files/"))
    assert originals == [
        "files/f1_shipments.csv", "files/f2_lanes.csv", "files/f3_carriers.xlsx", "files/f4_dc_daily.csv", "files/f5_book.xlsx",
        "files/f6_regions",
    ]  # fmt: skip

    answer = client.post("/api/cases/import", files={"file": ("practice.auger.zip", exported.content)})
    assert answer.status_code == 200, answer.text[:300]
    copy = answer.json()["case"]["id"]
    assert copy != cid
    assert not (cases.get(copy).dir / "db.duckdb").exists() or raw_tables(copy) == []  # nothing but the originals came along
    imported = client.get(f"/api/cases/{copy}/state?wait=1").json()
    assert imported["recipe"] == state["recipe"] and imported["files"] == state["files"]
    assert {nid: (status["status"], status["rows"], status["hash"]) for nid, status in imported["nodes"].items()} == {
        nid: (status["status"], status["rows"], status["hash"]) for nid, status in state["nodes"].items()
    }
    assert everything(copy) == before
    for name in PRACTICE:
        number = PRACTICE.index(name) + 1
        assert (cases.get(copy).dir / "files" / f"f{number}_{name}").read_bytes() == (SAMPLE / name).read_bytes()
    more = drop(client, copy, "lanes.csv")  # the imported case goes on counting where the original stopped
    assert more["recipe"]["nodes"][more["added"][0]]["params"]["file_id"] == "f7"
    assert more["recipe"]["nodes"][more["added"][0]]["name"] == "lanes_2"


def test_a_raw_table_that_is_missing_is_read_again_on_demand(client):
    cid = new_case(client)
    drop(client, cid, "carriers.xlsx", "lanes.csv")
    case = cases.get(cid)
    for name in raw_tables(cid):
        case.query(f"DROP TABLE x.{qi(name)}")
    assert ingest.ensure_raw(case, "f2", 0) == "x.raw_f2_0"
    assert raw_tables(cid) == ["raw_f2_0"]  # only the file that was asked for
    assert ingest.ensure_raw(case, "f1", 1) == "x.raw_f1_1"
    assert raw_tables(cid) == ["raw_f1_0", "raw_f1_1", "raw_f2_0"]  # a workbook comes back whole
    assert case.query("SELECT count(*) FROM x.raw_f2_0")[1] == [(22,)]


def test_when_the_original_is_gone_too_the_table_says_so_in_plain_words(client):
    cid = new_case(client)
    drop(client, cid, "lanes.csv")
    case = cases.get(cid)
    case.query("DROP TABLE x.raw_f1_0")
    (case.dir / "files" / "f1_lanes.csv").unlink()
    case.memo.clear()
    case.query("DELETE FROM x.meta")
    for (name,) in case.query("SELECT table_name FROM duckdb_tables() WHERE schema_name = 'x' AND starts_with(table_name, 'm_')")[1]:
        case.query(f"DROP TABLE x.{qi(name)}")
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    status = state["nodes"]["n1"]
    assert status["status"] == "error" and status["rows"] is None
    assert status["error"]["message"] == 'The data of "lanes.csv" is not loaded. Add the file to the EDA again.'


def test_rows_registered_without_a_file_have_nothing_to_be_read_again_from(case):
    nid = add_table(case, "made", ["a"], [["1"], ["2"]])
    assert ingest.ensure_raw(case, "f1", 0) == "x.raw_f1_0"
    case.query("DROP TABLE x.raw_f1_0")
    with pytest.raises(Exception) as refusal:
        ingest.ensure_raw(case, "f1", 0)
    assert refusal.value.message == 'The data of "made.csv" is not loaded.' and refusal.value.hint == "Add the file to the EDA again."
    assert case.recipe["nodes"][nid]["params"]["file_id"] == "f1"


@pytest.mark.parametrize("memory", ["400MB", "1GB", "1.5 GiB"])
def test_files_are_read_within_a_small_memory_setting(client, monkeypatch, memory):
    """A read books what the file needs, not a fixed gigabyte: the limit is never lifted to get a file in."""
    monkeypatch.setattr(settings, "MEMORY", memory)
    cid = new_case(client)
    case = cases.get(cid)
    limit = case.query("SELECT current_setting('memory_limit')")[1][0][0]
    answer = drop(client, cid, "shipments.csv", "carriers.xlsx")
    assert answer["failed"] == [] and answer["nodes"]["n1"]["rows"] == 24070
    pasted = paste(client, cid, "a\tb\n1\t2\n")
    assert pasted["nodes"][pasted["added"][0]]["rows"] == 1
    assert case.query("SELECT current_setting('memory_limit')")[1][0][0] == limit


def test_a_workbook_read_from_a_visible_and_a_hidden_sheet_is_read_again_once(client, monkeypatch):
    cid = new_case(client)
    book = workbook(
        {"Data": [["k", "v"], ["a", 1], ["b", 2]], "More": [["m", "n"], ["c", 3], ["d", 4]], "Secret": [["code", "price"], ["X1", 9.5]]},
        hidden=("Secret",),
    )
    added = drop(client, cid, ("book.xlsx", book))
    layout(client, cid, added["added"][1], sheet=2)  # the second table now reads the hidden sheet
    before = everything(cid)
    folder = cases.get(cid).dir
    cases.close_all()
    (folder / "db.duckdb").unlink()
    (folder / "db.duckdb.wal").unlink(missing_ok=True)
    real, reads = ingest.readers.load_file, []

    def counted(cur, path, name, *args, **kwargs):
        reads.append(name)
        return real(cur, path, name, *args, **kwargs)

    monkeypatch.setattr(ingest.readers, "load_file", counted)
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    assert all(status["status"] == "ok" for status in state["nodes"].values())
    assert everything(cid) == before
    assert reads == ["book.xlsx"]
    assert raw_tables(cid) == ["raw_f1_0", "raw_f1_1", "raw_f1_2"]
