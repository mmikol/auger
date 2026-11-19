"""app.readers on the practice case (tests/fixtures/late_deliveries, traps in truth.json), on pasted
cells, and on a large generated file.

Every number is cross-checked against Python's csv module or truth.json, never against the reader.
"""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path

import pytest

from app import readers
from tests.verification.ingest import make_fixtures as fx

CASE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
TRUTH = json.loads((CASE / "truth.json").read_text())


@pytest.fixture()
def cur():
    con = fx.connect()
    yield con.cursor()
    con.close()


def by_csv(name: str) -> list[list]:
    with open(CASE / name, newline="", encoding="utf-8") as handle:
        return [[cell or None for cell in row] for row in csv.reader(handle)]


# ---------------------------------------------------------------- the practice case


def test_shipments_every_cell_as_written(cur):
    (sheet,) = readers.load_file(cur, CASE / "shipments.csv", "shipments.csv", lambda index: "x_shipments")
    expected = by_csv("shipments.csv")
    assert [row[1:] for row in fx.table_rows(cur, "x_shipments")] == expected
    assert sheet["receipt"]["data_rows"] == TRUTH["files"]["shipments.csv"]["rows_in_file"] == len(expected) - 1
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": expected[0]}
    assert sheet["receipt"]["sentence"] == (
        "24,071 rows = 1 header + 24,070 data."
    )
    assert (sheet["titles"], sheet["footnotes"], sheet["totals_rid"], sheet["warnings"]) == ([], [], None, [])
    assert (sheet["receipt"]["encoding"], sheet["receipt"]["delimiter"]) == ("UTF-8", ",")
    # the traps stay in the text for the later steps to find: both date layouts, money as text, ids as text
    count = lambda where: cur.execute(f"SELECT count(*) FROM x_shipments WHERE {where}").fetchone()[0]  # noqa: E731
    assert count("regexp_full_match(c3, '[0-9]{1,2}/[0-9]{1,2}/[0-9]{4}')") == sum("/" in row[2] for row in expected[1:]) > 0
    assert count("regexp_full_match(c3, '[0-9]{4}-[0-9]{2}-[0-9]{2}')") == sum("-" in row[2] for row in expected[1:]) > 0
    assert count("c14 = 'N/A'") == sum(row[13] == "N/A" for row in expected[1:]) > 0
    assert count("starts_with(c14, '$')") == sum((row[13] or "").startswith("$") for row in expected[1:]) > 20_000
    assert count("c1 = 'SH507332' AND c11 = '4000'") == 1  # the fat-finger row of truth.json
    assert count("c15 = 'delivered '") > 0  # trailing spaces are not touched while reading


def test_carriers_header_on_row_4_titles_captured_and_the_notes_sheet(cur):
    sheets = readers.load_file(cur, CASE / "carriers.xlsx", "carriers.xlsx", lambda index: f"x_carriers_{index}")
    assert [(sheet["index"], sheet["name"], sheet["hidden"]) for sheet in sheets] == [(0, "Carriers", False), (1, "Notes", False)]
    carriers, notes = sheets
    assert carriers["guess"] == {
        "header_row": 4, "first_row": 5, "last_row": None,
        "columns": ["Carrier Code", "Carrier Name", "Contract Type", "On-Time Target", "Penalty per Late Shipment"],
    }  # fmt: skip
    assert carriers["titles"] == [
        "Carrier master - exported 2026-04-02",
        "Source: Transportation Procurement. Penalty = credit owed to the customer per late shipment.",
    ]
    assert carriers["receipt"]["sentence"] == (
        "8 rows = 2 title + 1 header + 4 data + 1 blank."
    )
    rows = fx.table_rows(cur, "x_carriers_0")
    assert [row[0] for row in rows] == [1, 2, 4, 5, 6, 7, 8]
    in_master = sorted(name for name in TRUTH["carrier_share_of_delivered"]["before"] if name != "Local Courier Co")
    assert sorted(row[2] for row in rows[3:]) == in_master  # the orphan carrier of truth.json is not in the master
    assert all(0.5 < float(row[4]) < 1 for row in rows[3:])  # the percent format is lost: a share arrives, not "95%"
    penalty = TRUTH["planted_segment"]["penalty_per_late_shipment"]
    assert {row[5] for row in rows[3:]} == {format(penalty, "g")}  # 12.5, the currency format is lost too
    assert notes["guess"] == {"header_row": None, "first_row": 1, "last_row": None, "columns": ["Column A"]}
    assert notes["rows"] == 3 and "No header row." in notes["receipt"]["sentence"]


def test_dc_daily_total_row_detected_and_checked_against_the_rows(cur):
    (sheet,) = readers.load_file(cur, CASE / "dc_daily.csv", "dc_daily.csv", lambda index: "x_dc_daily")
    rows = by_csv("dc_daily.csv")
    assert rows[-1][0] == "TOTAL" and sheet["totals_rid"] == len(rows) == 226
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": rows[0]}
    receipt = sheet["receipt"]
    assert (receipt["data_rows"], receipt["totals_rows"]) == (len(rows) - 2, 1)
    shipped = sum(int(row[4]) for row in rows[1:-1])
    planned = sum(int(row[2]) for row in rows[1:-1])
    assert shipped == int(rows[-1][4]) and planned != int(rows[-1][2])  # the planted cartons trap
    assert receipt["sentence"] == (
        "226 rows = 1 header + 224 data + 1 totals. Totals row 226 = sum of units_shipped. "
        f"planned_capacity: sum {planned:,}, totals row {int(rows[-1][2]):,}."
    )


def test_lanes_quoted_places_stay_one_cell(cur):
    (sheet,) = readers.load_file(cur, CASE / "lanes.csv", "lanes.csv", lambda index: "x_lanes")
    expected = by_csv("lanes.csv")
    assert [row[1:] for row in fx.table_rows(cur, "x_lanes")] == expected
    assert expected[1][0] == "Reno, NV" and sheet["cols"] == 4 and sheet["receipt"]["data_rows"] == 21
    assert sheet["totals_rid"] is None


# ---------------------------------------------------------------- pasted cells


def test_cells_pasted_from_a_spreadsheet(cur):
    text = 'order id\tsite\tnote\tunits\r\nA1\tReno, NV\t"two\nlines"\t5\r\nA2\tDallas\t"said ""hi"""\t1,234\r\n'
    sheet = readers.load_text(cur, text, "pasted_1")
    assert (sheet["index"], sheet["name"], sheet["hidden"], sheet["table"]) == (0, "Pasted data", False, "pasted_1")
    assert fx.table_rows(cur, "pasted_1") == [
        [1, "order id", "site", "note", "units"],
        [2, "A1", "Reno, NV", "two\nlines", "5"],
        [3, "A2", "Dallas", 'said "hi"', "1,234"],
    ]
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": ["order id", "site", "note", "units"]}
    assert (sheet["receipt"]["delimiter"], sheet["receipt"]["encoding"]) == ("\t", None)
    assert sheet["receipt"]["sentence"] == "3 rows = 1 header + 2 data."


def test_pasted_csv_text_and_a_pasted_single_column(cur):
    sheet = readers.load_text(cur, "id,site,units\n1,Reno,5\n2,Dallas,6\n", "pasted_2")
    assert sheet["receipt"]["delimiter"] == "," and sheet["guess"]["columns"] == ["id", "site", "units"]
    # one column of amounts or names with commas in them stays one column
    sheet = readers.load_text(cur, "amount\n1,234\n2,345\n12,100\n", "pasted_3")
    assert fx.table_rows(cur, "pasted_3") == [[1, "amount"], [2, "1,234"], [3, "2,345"], [4, "12,100"]]
    assert sheet["receipt"]["delimiter"] is None and sheet["guess"]["columns"] == ["amount"]
    sheet = readers.load_text(cur, "Smith, John\nDoe, Jane", "pasted_4")
    assert fx.table_rows(cur, "pasted_4") == [[1, "Smith, John"], [2, "Doe, Jane"]]


def test_pasting_very_little(cur):
    one = readers.load_text(cur, "42", "pasted_5")
    assert fx.table_rows(cur, "pasted_5") == [[1, "42"]] and one["guess"]["header_row"] is None
    assert one["receipt"]["sentence"] == "1 row = 1 data. No header row."
    row = readers.load_text(cur, "Reno\t5\t1.5", "pasted_6")
    assert fx.table_rows(cur, "pasted_6") == [[1, "Reno", "5", "1.5"]] and row["rows"] == 1
    assert row["guess"] == {"header_row": None, "first_row": 1, "last_row": None, "columns": ["Column A", "Column B", "Column C"]}
    names = readers.load_text(cur, "site\tunits\tcost", "pasted_6")  # names only: a header without data yet
    assert names["guess"]["header_row"] == 1 and names["receipt"]["data_rows"] == 0
    for nothing in ("", "\n\n", " \t \n"):
        empty = readers.load_text(cur, nothing, "pasted_7")
        assert (empty["table"], empty["rows"]) == (None, 0)
        assert empty["receipt"]["sentence"] == "No cells with content."


# ---------------------------------------------------------------- size


def test_a_hundred_thousand_rows_load_in_a_moment_and_nothing_is_lost(cur, tmp_path):
    path = fx.big(tmp_path, 100_000)
    started = time.perf_counter()
    (sheet,) = readers.load_file(cur, path, path.name, lambda index: "x_big")
    seconds = time.perf_counter() - started
    assert sheet["rows"] == 100_001 and sheet["receipt"]["data_rows"] == 100_000 and sheet["cols"] == 10
    units, cost, first, last, distinct = cur.execute(
        "SELECT sum(CAST(c6 AS BIGINT)), sum(CAST(replace(replace(c8, '$', ''), ',', '') AS DOUBLE)), min(\"__rid\"), "
        "max(\"__rid\"), count(DISTINCT \"__rid\") FROM x_big WHERE \"__rid\" > 1"
    ).fetchone()
    assert units == sum(number % 40 + 1 for number in range(1, 100_001))
    assert cost == pytest.approx(sum(number % 3000 + 1000.5 for number in range(1, 100_001)))
    assert (first, last, distinct) == (2, 100_001, 100_000)
    assert seconds < 5, f"loading 100,000 rows took {seconds:.1f} s"


# ---------------------------------------------------------------- the guess as a source table uses it


def source_select(sheet: dict) -> str:
    """The SELECT a source table runs over a raw table with the guess as its settings (SPEC 3.4), written out by hand."""
    guess = sheet["guess"]
    cells = [f'c{number} AS "{name.replace(chr(34), chr(34) * 2)}"' for number, name in enumerate(guess["columns"], start=1) if name is not None]
    rows = [f'"__rid" >= {guess["first_row"]}']
    if guess["last_row"] is not None:
        rows.append(f'"__rid" <= {guess["last_row"]}')
    if guess["header_row"] is not None:
        rows.append(f'"__rid" <> {guess["header_row"]}')
    return f'SELECT {", ".join(cells)}, "__rid" FROM {sheet["table"]} WHERE {" AND ".join(rows)}'


def test_the_guesses_of_the_practice_case_give_the_tables_a_user_expects(cur, tmp_path):
    loaded = {}
    for name in ("shipments.csv", "lanes.csv", "dc_daily.csv", "carriers.xlsx"):
        for sheet in readers.load_file(cur, CASE / name, name, lambda index, name=name: f"x_{name.split('.')[0]}_{index}"):
            loaded[sheet["name"]] = sheet
    expected = {"shipments": 24070, "lanes": 21, "dc_daily": 225, "Carriers": 4, "Notes": 3}  # dc_daily: the totals row is still in
    for name, rows in expected.items():
        sheet = loaded[name]
        result = cur.execute(source_select(sheet))
        assert len(result.fetchall()) == rows == sheet["receipt"]["data_rows"] + sheet["receipt"]["totals_rows"]
        assert [column[0] for column in result.description][:-1] == [name for name in sheet["guess"]["columns"] if name is not None]
    daily = loaded["dc_daily"]
    without_total = cur.execute(f'{source_select(daily)} AND "__rid" <> {daily["totals_rid"]}').fetchall()
    assert len(without_total) == 224 and all(row[0] != "TOTAL" for row in without_total)
    carriers = cur.execute(source_select(loaded["Carriers"]) + ' ORDER BY "__rid"').fetchall()
    assert [row[0] for row in carriers] == ["KES", "SUM", "BLE", "IRN"]
    # the same for a sheet with a two-row header, a footnote and titles
    report = readers.load_file(cur, fx.workbook(tmp_path), "trouble.xlsx", lambda index: f"x_trouble_{index}")[0]
    assert [row[0] for row in cur.execute(source_select(report) + ' ORDER BY "__rid"').fetchall()] == ["KES", "SUM", "BLE"]
