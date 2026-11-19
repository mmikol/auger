"""The practice EDA, dropped through POST C/files: four files become four tables with the right
names, types and automatic steps, and every cell agrees with an independent reading of the files
(Python's csv module, python-calamine)."""

from __future__ import annotations

import csv
import hashlib
from datetime import date, datetime

import pytest
from python_calamine import CalamineWorkbook

from app import engine
from app.sqlutil import ORD, RID, qi
from tests.verification.ingest_api.test_ingest_kit import PRACTICE, SAMPLE, TRUTH, families, keep_practice, node_named, use

SHEET_KEYS = {"index", "name", "rows", "cols", "hidden", "guess", "titles", "footnotes", "totals_rid", "receipt"}


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    return keep_practice(tmp_path_factory)


@pytest.fixture
def practice(kept, monkeypatch):
    return use(kept, monkeypatch)


def csv_rows(name: str) -> list[dict]:
    with open(SAMPLE / name, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def a_date(text: str) -> date | None:
    """A date of the practice files: 2026-02-02, or 2/2/2026 as the Reno rows write it."""
    if not text.strip():
        return None
    return datetime.strptime(text, "%Y-%m-%d" if "-" in text else "%m/%d/%Y").date()


def money(text: str) -> float | None:
    """$1,234.50 as a number; N/A and an empty cell as nothing."""
    return None if text.strip() in ("", "N/A") else float(text.replace("$", "").replace(",", ""))


def by_rid(kept, name: str) -> dict[int, dict]:
    """The table as {row number in the file: {column: value}}."""
    case = kept.case
    names, rows = case.query(f"SELECT * FROM {engine.ensure(case, kept.nid(name))} ORDER BY {qi(ORD)}")
    return {int(row[names.index(RID)]): dict(zip(names, row)) for row in rows}


def test_four_files_become_four_tables_in_one_undoable_step(practice):
    answer = practice.answer
    assert answer["failed"] == []
    assert [answer["recipe"]["nodes"][nid]["name"] for nid in answer["added"]] == ["shipments", "lanes", "carriers", "dc_daily"]
    assert len(answer["recipe"]["nodes"]) == 4
    rows = {answer["recipe"]["nodes"][nid]["name"]: answer["nodes"][nid]["rows"] for nid in answer["added"]}
    assert rows == {"shipments": TRUTH["files"]["shipments.csv"]["rows_in_file"], "lanes": 21, "carriers": 4, "dc_daily": 224}
    assert all(answer["nodes"][nid]["status"] == "ok" for nid in answer["added"])
    history = answer["history"]
    assert history["can_undo"] and history["undo_label"] == "Added shipments.csv, lanes.csv, carriers.xlsx, dc_daily.csv"
    assert [entry["label"] for entry in practice.case.log()] == [history["undo_label"]]


def test_every_table_reads_its_own_file_with_the_layout_the_reader_found(practice):
    answer = practice.answer
    for number, (name, header) in enumerate(zip(("shipments", "lanes", "carriers", "dc_daily"), (1, 1, 4, 1)), start=1):
        nid, node = node_named(answer, name)
        assert node["kind"] == "source" and node["inputs"] == [] and node["pos"] is None
        params = node["params"]
        assert (params["file_id"], params["sheet"], params["header_row"], params["first_row"], params["last_row"]) == (
            f"f{number}", 0, header, header + 1, None,
        )  # fmt: skip
        assert params["columns"] == answer["files"][f"f{number}"]["sheets"][0]["guess"]["columns"]


def test_column_types(practice):
    answer = practice.answer
    assert families(answer, practice.nid("shipments")) == {
        "shipment_id": "text", "order_id": "text", "ship_date": "date", "promised_date": "date", "delivered_date": "date",
        "origin_dc": "text", "dest_region": "text", "carrier": "text", "service_level": "text", "product_family": "text",
        "units": "int", "weight": "decimal", "weight_uom": "text", "freight_cost": "decimal", "status": "text",
    }  # fmt: skip
    assert families(answer, practice.nid("lanes")) == {
        "origin_dc": "text", "dest_region": "text", "std_transit_days": "int", "cost_per_kg_usd": "decimal",
    }  # fmt: skip
    assert families(answer, practice.nid("carriers")) == {
        "Carrier Code": "text", "Carrier Name": "text", "Contract Type": "text", "On-Time Target": "decimal",
        "Penalty per Late Shipment": "decimal",
    }  # fmt: skip
    assert families(answer, practice.nid("dc_daily")) == {
        "dc": "text", "date": "date", "planned_capacity": "int", "capacity_uom": "text", "units_shipped": "int",
    }  # fmt: skip


def test_what_was_done_unasked_is_a_visible_automatic_step(practice):
    nodes = practice.answer["recipe"]["nodes"]
    steps = {node["name"]: node["steps"] for node in nodes.values()}
    assert [step["op"] for step in steps["shipments"]] == ["set_types", "text"]
    assert [step["op"] for step in steps["lanes"]] == ["set_types"]
    assert [step["op"] for step in steps["carriers"]] == ["set_types"]
    assert [step["op"] for step in steps["dc_daily"]] == ["delete_rows", "set_types"]
    every = [step for found in steps.values() for step in found]
    assert all(step["auto"] is True and step["enabled"] is True for step in every)
    assert len({step["id"] for step in every}) == len(every)
    assert steps["shipments"][1]["params"] == {"cols": ["carrier", "status"], "fn": "clean"}


def test_the_header_of_carriers_is_found_on_row_4(practice):
    answer = practice.answer
    _, node = node_named(answer, "carriers")
    assert node["params"]["header_row"] == 4 and node["params"]["first_row"] == 5
    assert node["params"]["columns"] == ["Carrier Code", "Carrier Name", "Contract Type", "On-Time Target", "Penalty per Late Shipment"]
    sheet = answer["files"]["f3"]["sheets"][0]
    assert sheet["titles"][0] == "Carrier master - exported 2026-04-02"
    assert sheet["titles"][1].startswith("Source: Transportation Procurement.")
    note = next(note for note in answer["notes"] if "header row" in note)
    assert note.startswith("carriers.xlsx: header row 4;") and "Carrier master - exported 2026-04-02" in note
    book = CalamineWorkbook.from_path(str(SAMPLE / "carriers.xlsx")).get_sheet_by_name("Carriers").to_python()
    table = by_rid(practice, "carriers")
    assert sorted(table) == [5, 6, 7, 8]
    for rid, expected in zip(sorted(table), book[4:]):
        got = table[rid]
        assert [got[name] for name in node["params"]["columns"]] == expected


def test_the_total_row_of_dc_daily_is_removed_by_an_automatic_step(practice):
    answer = practice.answer
    _, node = node_named(answer, "dc_daily")
    first = node["steps"][0]
    assert (first["op"], first["params"], first["auto"]) == ("delete_rows", {"rids": ["226"]}, True)
    assert answer["files"]["f4"]["sheets"][0]["totals_rid"] == 226
    assert "dc_daily.csv: totals row 226 (TOTAL) removed" in answer["notes"]
    source = csv_rows("dc_daily.csv")
    assert source[-1]["dc"] == "TOTAL"
    table = by_rid(practice, "dc_daily")
    assert len(table) == len(source) - 1 == 224
    assert "TOTAL" not in {row["dc"] for row in table.values()}
    for number, expected in enumerate(source[:-1], start=2):
        got = table[number]
        assert got["dc"] == expected["dc"] and got["capacity_uom"] == expected["capacity_uom"]
        assert got["date"] == a_date(expected["date"])
        assert got["planned_capacity"] == int(expected["planned_capacity"]) and got["units_shipped"] == int(expected["units_shipped"])
    assert sum(row["units_shipped"] for row in table.values()) == int(source[-1]["units_shipped"]) == 200174


def test_the_notes_sheet_is_not_a_table_and_is_mentioned(practice):
    answer = practice.answer
    from_workbook = [node["name"] for node in answer["recipe"]["nodes"].values() if node["params"]["file_id"] == "f3"]
    assert from_workbook == ["carriers"]
    listed = answer["files"]["f3"]["sheets"]
    assert [(sheet["index"], sheet["name"], sheet["hidden"]) for sheet in listed] == [(0, "Carriers", False), (1, "Notes", False)]
    lines = [row[0] for row in CalamineWorkbook.from_path(str(SAMPLE / "carriers.xlsx")).get_sheet_by_name("Notes").to_python()]
    assert len(lines) == 3
    note = next(note for note in answer["notes"] if '"Notes"' in note)
    assert note.startswith('carriers.xlsx: text sheet "Notes" skipped: ')
    assert all(line in note for line in lines)
    assert listed[0]["footnotes"] == [f"Notes: {line}" for line in lines]  # shown with the table's titles and footnotes


def test_shipments_cell_by_cell(practice):
    source = csv_rows("shipments.csv")
    table = by_rid(practice, "shipments")
    assert len(table) == len(source) == 24070
    tidy = lambda text: " ".join(text.split())  # noqa: E731
    for number, expected in enumerate(source, start=2):
        got = table[number]
        for name in ("shipment_id", "order_id", "origin_dc", "dest_region", "service_level", "product_family", "weight_uom"):
            assert got[name] == expected[name], (number, name)
        for name in ("carrier", "status"):
            assert got[name] == tidy(expected[name]), (number, name)
        for name in ("ship_date", "promised_date", "delivered_date"):
            assert got[name] == a_date(expected[name]), (number, name)
        assert got["units"] == int(expected["units"]), number
        assert got["weight"] == float(expected["weight"]), number
        assert got["freight_cost"] == money(expected["freight_cost"]), number


def test_freight_costs_that_say_n_a_are_blank_and_counted(practice):
    answer = practice.answer
    source = csv_rows("shipments.csv")
    said_na = [number for number, row in enumerate(source, start=2) if row["freight_cost"] == "N/A"]
    assert len(said_na) == 58
    table = by_rid(practice, "shipments")
    assert [number for number, row in table.items() if row["freight_cost"] is None] == said_na
    total = sum(row["freight_cost"] for row in table.values() if row["freight_cost"] is not None)
    assert total == pytest.approx(sum(money(row["freight_cost"]) or 0 for row in source), rel=1e-12)
    _, node = node_named(answer, "shipments")
    spec = node["steps"][0]["params"]["columns"]["freight_cost"]
    assert spec["to"] == "decimal" and spec["clean"] is True and spec["blanks"] == ["N/A"]
    note = next(note for note in answer["notes"] if "freight_cost" in note)
    assert note.startswith("shipments.csv: ") and "58" in note and '"N/A"' in note and "blank" in note


def test_ids_stay_text(practice):
    _, node = node_named(practice.answer, "shipments")
    types = node["steps"][0]["params"]["columns"]
    assert types["shipment_id"] == {"to": "text", "id": True} and types["order_id"] == {"to": "text", "id": True}
    table = by_rid(practice, "shipments")
    assert table[2]["order_id"] == "ORD-0950000" and table[2]["shipment_id"] == "SH500001"


def test_both_date_formats_of_shipments_are_read(practice):
    source = csv_rows("shipments.csv")
    slashed = sum("/" in row["ship_date"] for row in source)
    dashed = sum("-" in row["ship_date"] for row in source)
    assert slashed > 1000 and dashed > 1000 and slashed + dashed == len(source)
    _, node = node_named(practice.answer, "shipments")
    for name in ("ship_date", "promised_date", "delivered_date"):
        spec = node["steps"][0]["params"]["columns"][name]
        assert spec["to"] == "date" and set(spec["formats"]) == {"%Y-%m-%d", "%m/%d/%Y"}
    table = by_rid(practice, "shipments")
    assert all(row["ship_date"] is not None and row["promised_date"] is not None for row in table.values())
    blank_delivered = sum(row["delivered_date"] is None for row in table.values())
    assert blank_delivered == sum(not row["delivered_date"].strip() for row in source) > 0
    days = {row["ship_date"] for row in table.values()}
    assert min(days) == date.fromisoformat(TRUTH["period"]["start"]) and max(days) == date.fromisoformat(TRUTH["period"]["end"])


def test_lanes_cell_by_cell(practice):
    source = csv_rows("lanes.csv")
    table = by_rid(practice, "lanes")
    assert len(table) == len(source) == 21
    assert table[2]["origin_dc"] == "Reno, NV"  # the comma inside the quotes stays in the cell
    for number, expected in enumerate(source, start=2):
        got = table[number]
        assert (got["origin_dc"], got["dest_region"]) == (expected["origin_dc"], expected["dest_region"])
        assert got["std_transit_days"] == int(expected["std_transit_days"])
        assert got["cost_per_kg_usd"] == float(expected["cost_per_kg_usd"])


def test_the_registry_keeps_what_the_reader_found_and_the_originals_are_untouched(practice):
    answer = practice.answer
    assert list(answer["files"]) == ["f1", "f2", "f3", "f4"]
    for (fid, entry), name in zip(answer["files"].items(), PRACTICE):
        original = (SAMPLE / name).read_bytes()
        assert (entry["id"], entry["name"], entry["size"]) == (fid, name, len(original))
        assert entry["sha256"] == hashlib.sha256(original).hexdigest()
        assert set(entry) == {"id", "name", "size", "sha256", "sheets"}
        for sheet in entry["sheets"]:
            assert SHEET_KEYS <= set(sheet)
        stored = practice.case.dir / "files" / f"{fid}_{name}"
        assert stored.read_bytes() == original
    assert sorted(path.name for path in (practice.case.dir / "files").iterdir()) == sorted(
        f"f{number}_{name}" for number, name in enumerate(PRACTICE, start=1)
    )
    receipt = answer["files"]["f4"]["sheets"][0]["receipt"]
    assert (receipt["rows_in_file"], receipt["header_rows"], receipt["data_rows"], receipt["totals_rows"]) == (226, 1, 224, 1)
    assert "planned_capacity: sum " in receipt["sentence"]


def test_the_planted_answer_can_be_worked_out_from_the_tables_as_they_arrive(practice):
    """The cleaning a solver does, written by hand in SQL on the table as the drop left it: the
    numbers of truth.json come out."""
    case = practice.case
    shipments = engine.ensure(case, practice.nid("shipments"))
    clean = f"""
        WITH latest AS (
            SELECT *, row_number() OVER (PARTITION BY shipment_id ORDER BY {qi(ORD)} DESC) AS copy FROM {shipments}
        ), kept AS (
            SELECT * FROM latest WHERE copy = 1
        ), delivered AS (
            SELECT *, delivered_date > promised_date AS late, ship_date >= DATE '{TRUTH["period"]["change_date"]}' AS after
            FROM kept WHERE lower(status) = 'delivered'
        )
        SELECT (SELECT count(*) FROM kept), count(*), avg(late::INT), avg(late::INT) FILTER (WHERE NOT after),
               avg(late::INT) FILTER (WHERE after),
               count(*) FILTER (WHERE after AND origin_dc = 'Reno NV' AND lower(carrier) LIKE 'kestrel%')
        FROM delivered
    """
    shipped, delivered, overall, before, after, segment = case.query(clean)[1][0]
    assert shipped == TRUTH["files"]["shipments.csv"]["true_shipments"]
    assert delivered == TRUTH["delivered_shipments"]
    assert round(overall, 4) == TRUTH["late_rate"]["overall"]
    assert round(before, 4) == TRUTH["late_rate"]["before"]
    assert round(after, 4) == TRUTH["late_rate"]["after"]
    assert segment == TRUTH["planted_segment"]["delivered_after"]
