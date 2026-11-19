"""Apple Numbers files (.numbers) through the HTTP API: POST C/files, GET C/nodes/{nid}/rows,
GET C/files/{fid}/raw and POST C/nodes/{nid}/layout show what was written into the file.

Every file here is written by numbers-parser itself, the library the app reads them with; no file
saved by the Numbers app is part of these tests. numbers-parser cannot write formulas, so a formula
cell is not covered either."""

from __future__ import annotations

import datetime as dt
import time
import warnings
from pathlib import Path
from typing import Any

import pytest
from numbers_parser import Document

from app import cases
from app.sqlutil import qi
from tests.verification.ingest_api.test_ingest_kit import drop, families, layout, new_case, node_named, plain

ORDERS = [
    ["Order", "Customer ", "Amount", "Shipped", "Took", "Paid", "Note"],
    ["A1", "ACME Corp  ", 1234.5, dt.datetime(2026, 3, 15), dt.timedelta(hours=1, minutes=30), True, "rush"],
    ["A2", "beta LLC", 99.0, dt.datetime(2026, 3, 16, 14, 30), dt.timedelta(minutes=45), False, None],
    ["A3", None, 0.3, None, None, None, None],
    [None, None, None, None, None, None, None],  # a blank row inside the table
    ["A5", "  Gamma GmbH", -12.0, dt.datetime(2025, 12, 31), dt.timedelta(hours=26), True, "Line one\nLine two"],
]
RATES = [["Lane", "Rate"], ["North", 1.5], ["South", 2.25], ["West", 3.0]]
STOCK = [["Item", "Units"], ["bolt", 40.0], ["nut", 12.0]]


def fill(table: Any, rows: list[list[Any]]) -> None:
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            if value is not None:
                table.write(r, c, value)


def save(doc: Document, folder: Path, name: str = "book.numbers", **how: Any) -> tuple[str, bytes]:
    path = folder / name
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        doc.save(str(path), **how)
    return name, path.read_bytes()


def book(folder: Path) -> tuple[str, bytes]:
    """Two sheets with content and one without: "Orders" holds the tables "Lines" and "Rates",
    "Stock" holds one table, "Later" holds an empty one."""
    doc = Document(num_rows=1, num_cols=1)
    sheet = doc.sheets[0]
    sheet.name = "Orders"
    lines = sheet.tables[0]
    lines.name = "Lines"
    fill(lines, ORDERS)
    for row in (1, 2, 3, 5):
        lines.set_cell_formatting(row, 2, "currency", currency_code="EUR", decimal_places=2)
    fill(sheet.add_table("Rates"), RATES)
    doc.add_sheet("Stock", "Counted")
    fill(doc.sheets[1].tables[0], STOCK)
    doc.add_sheet("Later", "Nothing yet")
    return save(doc, folder)


def shown(client, cid: str, nid: str) -> tuple[list[str], list[list]]:
    """What the table shows: its column names and its rows without the row identity."""
    response = client.get(f"/api/cases/{cid}/nodes/{nid}/rows?limit=1000")
    assert response.status_code == 200, response.text[:300]
    body = response.json()
    return [column["name"] for column in body["columns"]], [row[1:] for row in body["rows"]]


def test_every_table_of_every_sheet_arrives_with_the_values_that_were_written(client, tmp_path):
    cid = new_case(client)
    answer = drop(client, cid, book(tmp_path))
    assert answer["failed"] == []
    names = [answer["recipe"]["nodes"][nid]["name"] for nid in answer["added"]]
    assert names == ["book Orders - Lines", "book Orders - Rates", "book Stock"]  # the empty table is skipped
    listed = [(sheet["index"], sheet["name"], sheet["rows"], sheet["cols"]) for sheet in answer["files"]["f1"]["sheets"]]
    assert listed == [(0, "Orders - Lines", 5, 7), (1, "Orders - Rates", 4, 2), (2, "Stock", 3, 2), (3, "Later", 0, 0)]
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    assert {nid: state["nodes"][nid]["status"] for nid in answer["added"]} == {nid: "ok" for nid in answer["added"]}
    lines, rates, stock = answer["added"]

    columns, rows = shown(client, cid, lines)
    assert columns == ["Order", "Customer", "Amount", "Shipped", "Took", "Paid", "Note"]  # the header row, names tidied
    assert rows == [
        ["A1", "ACME Corp", 1234.5, "2026-03-15 00:00:00", "1:30:00", True, "rush"],  # capitals kept, spaces at the ends gone
        ["A2", "beta LLC", 99.0, "2026-03-16 14:30:00", "0:45:00", False, None],
        ["A3", None, 0.3, None, None, None, None],
        ["A5", "Gamma GmbH", -12.0, "2025-12-31 00:00:00", "26:00:00", True, "Line one\nLine two"],
    ]
    kinds = families(state, lines)
    assert (kinds["Amount"], kinds["Shipped"], kinds["Paid"], kinds["Order"]) == ("decimal", "datetime", "bool", "text")

    assert shown(client, cid, rates) == (["Lane", "Rate"], [row for row in RATES[1:]])
    assert shown(client, cid, stock) == (["Item", "Units"], [["bolt", 40], ["nut", 12]])
    assert families(state, stock)["Units"] == "int"  # 40.0 in the file is the whole number 40


def test_the_import_settings_show_the_cells_as_they_are_in_the_file(client, tmp_path):
    cid = new_case(client)
    answer = drop(client, cid, book(tmp_path))
    raw = client.get(f"/api/cases/{cid}/files/f1/raw?sheet=0").json()
    assert raw["guess"]["header_row"] == 1 and raw["guess"]["first_row"] == 2
    assert raw["rows"] == [
        [1, "Order", "Customer ", "Amount", "Shipped", "Took", "Paid", "Note"],
        [2, "A1", "ACME Corp  ", "1234.5", "2026-03-15", "1:30:00", "TRUE", "rush"],  # the currency amount as its number
        [3, "A2", "beta LLC", "99", "2026-03-16 14:30:00", "0:45:00", "FALSE", None],
        [4, "A3", None, "0.3", None, None, None, None],
        [6, "A5", "  Gamma GmbH", "-12", "2025-12-31", "26:00:00", "TRUE", "Line one\nLine two"],  # row 5 was blank
    ]
    empty = client.get(f"/api/cases/{cid}/files/f1/raw?sheet=3")
    assert empty.status_code == 400 and "no cells with content" in plain(empty.json()["error"]["message"])

    # another table of the file for the same node, as for another sheet of a workbook
    moved = layout(client, cid, answer["added"][2], sheet=1)
    assert moved["recipe"]["nodes"][answer["added"][2]]["params"]["sheet"] == 1
    assert shown(client, cid, answer["added"][2]) == (["Lane", "Rate"], RATES[1:])
    # ... and a header row chosen by hand
    lower = layout(client, cid, answer["added"][1], header_row=2)
    assert lower["recipe"]["nodes"][answer["added"][1]]["params"]["first_row"] == 3
    assert shown(client, cid, answer["added"][1])[1] == [["South", 2.25], ["West", 3]]


def test_a_title_above_the_header_and_merged_header_cells_are_read_as_in_a_workbook(client, tmp_path):
    doc = Document(num_rows=1, num_cols=1)
    table = doc.sheets[0].tables[0]
    fill(
        table,
        [
            ["Freight report, March 2026"],
            [None],
            ["Lane", "Cost", None, "Share"],
            [None, "Plan", "Actual", None],
            ["North", 100.0, 120.5, 0.25],
            ["South", 80.0, 75.0, 0.75],
        ],
    )
    table.merge_cells("B3:C3")
    table.set_cell_formatting(4, 3, "percentage", decimal_places=0)
    cid = new_case(client)
    answer = drop(client, cid, save(doc, tmp_path, "report.numbers"))
    assert answer["failed"] == [] and len(answer["added"]) == 1
    nid = answer["added"][0]
    assert answer["recipe"]["nodes"][nid]["name"] == "report"  # one table: named after the file alone
    assert answer["files"]["f1"]["sheets"][0]["titles"] == ["Freight report, March 2026"]
    columns, rows = shown(client, cid, nid)
    assert columns == ["Lane", "Cost - Plan", "Cost - Actual", "Share"]  # the merged cell repeats across
    assert rows == [["North", 100, 120.5, 0.25], ["South", 80, 75, 0.75]]  # a percentage as its value


def test_the_same_file_again_and_a_table_whose_data_is_gone_are_read_again(client, tmp_path):
    cid = new_case(client)
    file = book(tmp_path)
    first = drop(client, cid, file)
    before = {nid: shown(client, cid, nid) for nid in first["added"]}
    case = cases.get(cid)
    listed = "SELECT table_name FROM duckdb_tables() WHERE schema_name = 'x' AND starts_with(table_name, 'raw_') ORDER BY 1"
    assert [row[0] for row in case.query(listed)[1]] == ["raw_f1_0", "raw_f1_1", "raw_f1_2"]

    # the database is thrown away: the tables come back from the copy of the file kept with the case
    cases.close_all()
    (case.dir / "db.duckdb").unlink()
    assert {nid: shown(client, cid, nid) for nid in first["added"]} == before
    assert [row[0] for row in cases.get(cid).query(listed)[1]] == ["raw_f1_0", "raw_f1_1", "raw_f1_2"]
    for name in ("raw_f1_0", "raw_f1_1", "raw_f1_2"):
        cases.get(cid).query(f"DROP TABLE x.{qi(name)}")
    assert client.get(f"/api/cases/{cid}/files/f1/raw?sheet=1").json()["rows"][1] == [2, "North", "1.5"]

    # the same file a second time is a second file with tables of its own, as for a workbook
    second = drop(client, cid, file)
    assert second["failed"] == [] and list(second["files"]) == ["f1", "f2"]
    names = [second["recipe"]["nodes"][nid]["name"] for nid in second["added"]]
    assert names == ["book Orders - Lines_2", "book Orders - Rates_2", "book Stock_2"]
    assert [shown(client, cid, nid) for nid in second["added"]] == list(before.values())

    undone = client.post(f"/api/cases/{cid}/undo").json()
    assert undone["label"] == "Added book.numbers" and len(undone["recipe"]["nodes"]) == 3


def test_twenty_thousand_rows_are_read_in_a_few_seconds(client, tmp_path, record_property):
    count = 20_000
    start = dt.datetime(2026, 1, 1)
    doc = Document(num_rows=1, num_cols=1)
    table = doc.sheets[0].tables[0]
    fill(table, [["id", "name", "amount", "day", "note", "open"]])
    for r in range(1, count + 1):
        for c, value in enumerate((r, f"Name {r}", r * 1.25, start + dt.timedelta(days=r % 300), "x" if r % 7 else None, r % 2 == 0)):
            if value is not None:
                table.write(r, c, value)
    file = save(doc, tmp_path, "big.numbers")
    cid = new_case(client)
    began = time.perf_counter()
    answer = drop(client, cid, file)
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    seconds = time.perf_counter() - began
    record_property("seconds_to_read_20000_rows", round(seconds, 2))
    print(f"\n20,000 rows of a Numbers file ({len(file[1]):,} bytes): added and built in {seconds:.2f} s")
    (nid,) = answer["added"]
    assert state["nodes"][nid]["status"] == "ok" and state["nodes"][nid]["rows"] == count
    # "id" holds number cells: the file declares them, so the name does not make them text (G08, agent infer)
    assert families(state, nid) == {"id": "int", "name": "text", "amount": "decimal", "day": "date", "note": "text", "open": "bool"}
    case = cases.get(cid)
    total = case.query(f"SELECT count(*), sum(amount), min(day), max(day), count(note), count(*) FILTER (WHERE open) FROM {node_table(case, nid)}")
    assert total[1] == [(count, 1.25 * count * (count + 1) / 2, dt.date(2026, 1, 1), dt.date(2026, 10, 27), count - count // 7, count // 2)]
    last = client.get(f"/api/cases/{cid}/nodes/{nid}/rows?offset={count - 1}&limit=5").json()["rows"]
    assert [row[1:] for row in last] == [[count, f"Name {count}", 25000, "2026-07-20", "x", True]]
    assert seconds < 30


def node_table(case, nid: str) -> str:
    from app import engine

    return engine.ensure(case, nid)


def test_a_file_with_empty_tables_only_is_refused_as_empty(client, tmp_path):
    doc = Document()
    doc.add_sheet("More", "Also empty")
    cid = new_case(client)
    answer = drop(client, cid, save(doc, tmp_path, "blank.numbers"))
    assert answer["added"] == [] and answer["files"] == {}
    assert answer["failed"] == [{"name": "blank.numbers", "message": '"blank.numbers" is empty: there are no cells with content in it.'}]


@pytest.mark.parametrize(
    "content",
    [b"a,b\n1,2\n3,4\n", b"PK\x03\x04 not a zip at all", b"\x89PNG\r\n\x1a\n" + bytes(200), b""],
    ids=["csv", "broken-zip", "picture", "nothing"],
)
def test_another_file_called_numbers_is_refused_in_plain_words(client, content):
    cid = new_case(client)
    answer = drop(client, cid, ("renamed.numbers", content))
    assert answer["added"] == [] and answer["files"] == {} and len(answer["failed"]) == 1
    message = answer["failed"][0]["message"]
    assert message.startswith('"renamed.numbers" is ') and "Traceback" not in message and "Error" not in message
    if content.startswith((b"a,b", b"PK")):
        assert message.startswith('"renamed.numbers" is not a readable Numbers file.')


def test_a_damaged_and_a_locked_file_are_refused_and_the_good_file_next_to_them_is_added(client, tmp_path):
    name, good = book(tmp_path)
    cut = good[: len(good) // 2]  # a download that stopped half way
    spot = good.index(b"Index/Document.iwa") + 60
    spoiled = good[:spot] + bytes(byte ^ 0xFF for byte in good[spot : spot + 40]) + good[spot + 40 :]  # all parts there, one unreadable
    doc = Document()
    doc.sheets[0].tables[0].write(0, 0, "secret")
    _, locked = save(doc, tmp_path, "locked.numbers", password="open sesame")
    cid = new_case(client)
    answer = drop(client, cid, ("cut.numbers", cut), ("spoiled.numbers", spoiled), ("locked.numbers", locked), (name, good), ("book", good))
    failed = {failure["name"]: failure["message"] for failure in answer["failed"]}
    assert set(failed) == {"cut.numbers", "spoiled.numbers", "locked.numbers"}
    assert failed["cut.numbers"].startswith('"cut.numbers" is not a readable Numbers file.')
    assert failed["spoiled.numbers"].startswith('"spoiled.numbers" could not be opened as a Numbers file.')
    assert failed["locked.numbers"] == '"locked.numbers" is protected with a password. Save a copy without the password.'
    assert len(answer["added"]) == 6 and list(answer["files"]) == ["f4", "f5"]  # also under a name without the ending
    assert shown(client, cid, answer["added"][4]) == (["Lane", "Rate"], RATES[1:])
