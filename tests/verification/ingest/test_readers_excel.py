"""app.readers on spreadsheets (SPEC 6, design "Ingest": Excel, merged cells, blank rows / columns).

One table per visible sheet, true row numbers, cells as canonical text, merged header cells
repeated across, hidden and empty sheets, sheets with more than one block.
"""

from __future__ import annotations

import datetime as dt
import shutil

import pytest

from app import readers
from app.errors import UserError
from tests.verification.ingest import make_fixtures as fx


@pytest.fixture()
def cur():
    con = fx.connect()
    yield con.cursor()
    con.close()


@pytest.fixture()
def book(cur, tmp_path):
    """The trouble workbook, loaded: {sheet name: its entry}."""
    sheets = readers.load_file(cur, fx.workbook(tmp_path), "trouble.xlsx", lambda index: f"raw_f1_{index}")
    assert [(sheet["index"], sheet["name"]) for sheet in sheets] == [
        (0, "Report"), (1, "Hidden"), (2, "Empty"), (3, "Blocks"), (4, "Side"), (5, "Plain"),
    ]  # fmt: skip
    return {sheet["name"]: sheet for sheet in sheets}


def test_a_report_sheet_titles_merged_two_row_header_formats_and_footnote(cur, book):
    sheet = book["Report"]
    assert sheet["table"] == "raw_f1_0" and (sheet["rows"], sheet["cols"]) == (8, 6) and sheet["hidden"] is False
    assert fx.table_rows(cur, "raw_f1_0") == [
        [1, "Carrier scorecard", None, None, None, None, None],
        [2, "Period: March 2026", None, None, None, None, None],
        [4, "Carrier", "Volume", None, "Service", None, None],  # merged cells are left as read in the table
        [5, None, "Shipments", "Spend", "On time", "First day", "Last scan"],
        [6, "KES", "1200", "15400.5", "0.945", "2026-03-01", "2026-03-31 14:30:00"],
        [7, "SUM", "800", "9100", "0.981", "2026-03-02", "2026-03-30"],  # midnight reads as a date
        [8, "BLE", "455", "6020.25", "0.9", "2026-03-03", "2026-03-29 23:59:59"],
        [10, "* On time = delivered by the promised date", None, None, None, None, None],
    ]
    assert sheet["guess"] == {
        "header_row": 5, "first_row": 6, "last_row": 8,
        "columns": ["Carrier", "Volume - Shipments", "Volume - Spend", "Service - On time", "Service - First day", "Service - Last scan"],
    }  # fmt: skip
    assert sheet["titles"] == ["Carrier scorecard", "Period: March 2026"]
    assert sheet["footnotes"] == ["* On time = delivered by the promised date"]
    assert sheet["totals_rid"] is None and sheet["warnings"] == []
    receipt = sheet["receipt"]
    assert receipt["sentence"] == (
        "10 rows = 2 title + 2 header + 3 data + 1 footnote + 2 blank."
    )
    assert (receipt["encoding"], receipt["delimiter"], receipt["blank_cols_dropped"]) == (None, None, 0)
    assert fx.parts_add_up(receipt)
    assert readers.detect_layout(cur, "raw_f1_0") == sheet["guess"]  # the merged ranges travel with the table


def test_a_hidden_sheet_is_listed_but_not_loaded_unless_asked(cur, book, tmp_path):
    sheet = book["Hidden"]
    assert sheet["hidden"] is True and sheet["table"] is None and (sheet["rows"], sheet["cols"]) == (0, 0)
    assert sheet["receipt"]["sentence"] == "Hidden sheet, not loaded."
    assert cur.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'raw_f1_1'").fetchone()[0] == 0
    sheets = readers.load_file(cur, tmp_path / "trouble.xlsx", "trouble.xlsx", lambda index: f"raw_f2_{index}", include_hidden=True)
    hidden = sheets[1]
    assert hidden["hidden"] is True and hidden["table"] == "raw_f2_1"
    assert fx.table_rows(cur, "raw_f2_1") == [[1, "secret", "value"], [2, "x", "1"]]
    assert hidden["guess"]["columns"] == ["secret", "value"]
    assert hidden["receipt"]["sentence"] == "2 rows = 1 header + 1 data."


def test_an_empty_sheet_gives_no_table(cur, book):
    sheet = book["Empty"]
    assert (sheet["table"], sheet["rows"], sheet["cols"], sheet["hidden"]) == (None, 0, 0, False)
    assert sheet["receipt"]["sentence"] == "No cells with content."


def test_a_sheet_with_two_blocks_gives_a_table_for_each(cur, book):
    sheet = book["Blocks"]
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": 5, "columns": ["order_id", "site", "units", "cost"]}
    assert sheet["warnings"] == [
        "2 blocks of rows: this table is rows 1 to 5; table of its own: rows 9 to 12."
    ]
    (block,) = sheet["blocks"]
    assert block["number"] == 2 and block["guess"]["header_row"] == 9 and block["guess"]["last_row"] == 12
    receipt = sheet["receipt"]
    assert (receipt["rows_in_file"], receipt["data_rows"], receipt["other_rows"], receipt["blank_rows_dropped"]) == (12, 4, 4, 3)
    assert fx.parts_add_up(receipt)
    assert [row[0] for row in fx.table_rows(cur, sheet["table"])] == [1, 2, 3, 4, 5, 9, 10, 11, 12]


def test_two_tables_side_by_side_give_a_table_each(cur, book):
    sheet = book["Side"]
    assert sheet["guess"]["columns"] == ["order_id", "site", "units", "cost", None, None]
    assert sheet["warnings"] == [
        "Blocks side by side: this table is columns A to D; table of its own: columns F to G."
    ]
    (block,) = sheet["blocks"]
    assert block["guess"]["columns"][:4] == [None] * 4 and None not in block["guess"]["columns"][4:]
    assert sheet["cols"] == 6 and sheet["receipt"]["blank_cols_dropped"] == 1
    assert readers.detect_layout(cur, sheet["table"]) == sheet["guess"]


def test_cells_become_canonical_text(cur, book):
    sheet = book["Plain"]
    rows = fx.table_rows(cur, sheet["table"])
    assert rows[:5] == [[number, *row] for number, row in enumerate(fx.ORDERS, start=1)]  # text stays as typed: 30.50
    assert rows[5] == [6, "TRUE", None, "0.3", "1000000000000000"]  # yes/no, an error cell, 15 digits, no exponent
    assert sheet["guess"]["columns"] == fx.ORDERS[0] and sheet["totals_rid"] is None
    for value, text in (
        (1200.0, "1200"), (-0.0, "0"), (12.5, "12.5"), (1e-7, "0.0000001"), (123456789012345678.0, "123456789012346000"),
        (float("nan"), ""), (True, "TRUE"), (False, "FALSE"), (7, "7"), (None, ""), ("a\r\nb\rc", "a\nb\nc"),
        (dt.date(2026, 3, 15), "2026-03-15"), (dt.datetime(2026, 3, 15, 0, 0), "2026-03-15"),
        (dt.datetime(2026, 3, 15, 14, 30), "2026-03-15 14:30:00"),
        (dt.datetime(2026, 3, 15, 23, 59, 59, 999_999), "2026-03-16"),  # a rounding crumb of the day number
        (dt.time(14, 30), "14:30:00"), (dt.timedelta(hours=30, minutes=5), "30:05:00"), (dt.timedelta(minutes=-90), "-1:30:00"),
    ):  # fmt: skip
        assert readers._cell_text(value) == text, value


def test_a_spacer_column_inside_one_table_does_not_split_it(cur, tmp_path):
    import xlsxwriter

    path = tmp_path / "spacer.xlsx"
    with xlsxwriter.Workbook(path) as out:
        sheet = out.add_worksheet("Data")
        for offset, row in enumerate(fx.ORDERS):
            sheet.write_row(offset, 1, row[:2])  # columns B, C
            sheet.write_row(offset, 4, row[2:])  # columns E, F; D stays empty
    (entry,) = readers.load_file(cur, path, "spacer.xlsx", lambda index: "raw_spacer")
    assert entry["guess"]["columns"] == fx.ORDERS[0] and entry["warnings"] == []
    assert (entry["cols"], entry["receipt"]["blank_cols_dropped"]) == (4, 1)


def test_a_merged_cell_in_a_one_row_header_repeats_across(cur, tmp_path):
    import xlsxwriter

    path = tmp_path / "merged.xlsx"
    with xlsxwriter.Workbook(path) as out:
        sheet = out.add_worksheet("Data")
        sheet.write("A1", "Site")
        sheet.merge_range("B1:C1", "Units")
        sheet.write("D1", "")
        for offset in range(3):
            sheet.write_row(offset + 1, 0, [f"S{offset}", offset, offset * 2, offset * 3])
    (entry,) = readers.load_file(cur, path, "merged.xlsx", lambda index: "raw_merged")
    assert entry["guess"]["columns"] == ["Site", "Units", "Units_2", "Column D"]
    assert readers.detect_layout(cur, "raw_merged") == entry["guess"]


def test_row_numbers_are_the_sheets_own(cur, tmp_path):
    import xlsxwriter

    path = tmp_path / "offset.xlsx"
    with xlsxwriter.Workbook(path) as out:
        sheet = out.add_worksheet("Data")
        sheet.write_row("C7", ["id", "units"])
        for offset in range(2000):
            sheet.write_row(7 + offset, 2, [f"A{offset}", offset])
    (entry,) = readers.load_file(cur, path, "offset.xlsx", lambda index: "raw_offset")
    rows = fx.table_rows(cur, "raw_offset")
    assert rows[0] == [7, "id", "units"] and rows[-1] == [2007, "A1999", "1999"] and len(rows) == 2001
    assert entry["guess"] == {"header_row": 7, "first_row": 8, "last_row": None, "columns": ["id", "units"]}
    assert entry["receipt"]["sentence"] == "2,007 rows = 1 header + 2,000 data + 6 blank."
    # no header: the columns are named by the letters they have in the sheet
    with xlsxwriter.Workbook(path) as out:
        sheet = out.add_worksheet("Data")
        for offset in range(5):
            sheet.write_row(offset + 2, 2, [offset, offset * 1.5])
    (entry,) = readers.load_file(cur, path, "offset.xlsx", lambda index: "raw_offset")
    assert entry["guess"] == {"header_row": None, "first_row": 3, "last_row": None, "columns": ["Column C", "Column D"]}


def test_the_kind_of_file_is_told_by_its_content_not_its_name(cur, tmp_path):
    renamed = tmp_path / "upload.csv"
    shutil.copy(fx.workbook(tmp_path), renamed)
    sheets = readers.load_file(cur, renamed, "upload.csv", lambda index: f"raw_a_{index}")
    assert len(sheets) == 6 and sheets[5]["guess"]["columns"] == fx.ORDERS[0]
    fake = tmp_path / "export.xls"  # a tab-separated text with a spreadsheet's name
    fake.write_text("id\tsite\tunits\n1\tReno\t5\n2\tDallas\t6\n")
    (sheet,) = readers.load_file(cur, fake, "export.xls", lambda index: "raw_fake")
    assert sheet["receipt"]["delimiter"] == "\t" and sheet["guess"]["columns"] == ["id", "site", "units"]


def test_an_opendocument_sheet(cur, tmp_path):
    (sheet,) = readers.load_file(cur, fx.ods(tmp_path), "stock.ods", lambda index: "raw_ods")
    assert sheet["name"] == "Stock"
    assert fx.table_rows(cur, "raw_ods") == [[1, "id", "units", "day"], [2, "A1", "5", "2026-03-01"], [3, "A2", "7.25", "2026-03-02"]]
    assert sheet["guess"]["columns"] == ["id", "units", "day"]


def test_a_file_that_is_not_a_spreadsheet_after_all_is_a_plain_error(cur, tmp_path):
    path = tmp_path / "broken.xlsx"
    path.write_bytes(b"PK\x03\x04 this is not a workbook")
    with pytest.raises(UserError) as caught:
        readers.load_file(cur, path, "Q3 numbers.xlsx", lambda index: "raw_broken")
    assert caught.value.message == '"Q3 numbers.xlsx" could not be opened as a spreadsheet.'
    assert caught.value.hint == "Save it again as .xlsx or .csv."


def test_one_sheet_that_cannot_be_read_does_not_cost_the_others(cur, tmp_path, monkeypatch):
    real = readers._spool_sheet
    calls = []

    def flaky(sheet, spool):
        calls.append(spool)
        if len(calls) == 1:
            raise ValueError("boom")
        return real(sheet, spool)

    monkeypatch.setattr(readers, "_spool_sheet", flaky)
    sheets = readers.load_file(cur, fx.workbook(tmp_path), "trouble.xlsx", lambda index: f"raw_f3_{index}")
    assert sheets[0]["table"] is None and sheets[0]["detail"] == "ValueError: boom"
    assert sheets[0]["error"] == 'The sheet "Report" could not be read. Copy it into a new workbook and add that one.'
    assert sheets[0]["receipt"]["sentence"] == sheets[0]["error"]
    assert sheets[5]["table"] == "raw_f3_5" and sheets[5]["rows"] == 6
    assert "error" not in sheets[5]


def test_loading_into_a_case_database_inside_a_transaction(tmp_path):
    import duckdb

    con = duckdb.connect(str(tmp_path / "case.duckdb"), config={"autoinstall_known_extensions": False, "autoload_known_extensions": False, "threads": 2})
    cur = con.cursor()
    cur.execute("CREATE SCHEMA x")
    cur.execute("BEGIN")
    sheets = readers.load_file(cur, fx.workbook(tmp_path), "trouble.xlsx", lambda index: f"x.raw_f1_{index}")
    (text,) = readers.load_file(cur, fx.blank_parts(tmp_path), "blank_parts.csv", lambda index: "x.raw_f2_0")
    cur.execute("COMMIT")
    other = con.cursor()  # what a later request sees
    for sheet in [*sheets, text]:
        if sheet["table"]:
            assert readers.detect_layout(other, sheet["table"]) == sheet["guess"]
    assert sheets[0]["guess"]["columns"][1] == "Volume - Shipments" and text["guess"]["columns"] == ["id", "name", "units"]
    cur.execute("BEGIN")
    readers.load_file(cur, fx.titled(tmp_path), "titled.csv", lambda index: "x.raw_f3_0")
    cur.execute("ROLLBACK")
    tables = [row[0] for row in other.execute("SELECT table_name FROM duckdb_tables() ORDER BY 1").fetchall()]
    assert tables == ["raw_f1_0", "raw_f1_3", "raw_f1_4", "raw_f1_5", "raw_f2_0"]  # nothing left behind, no helper tables
    con.close()


def test_sheet_names_and_cells_with_awkward_characters(cur, tmp_path):
    import xlsxwriter

    names = ["Été 'Q1' \"x\" select", "100% & more; drop", "日本 data"]
    long = "long text " * 3000
    path = tmp_path / "names.xlsx"
    with xlsxwriter.Workbook(path) as out:
        for name in names:
            sheet = out.add_worksheet(name)
            sheet.write_row(0, 0, ["id", 'we"ird \'name', "note"])
            sheet.write_row(1, 0, ["00123", "line one\nline two", long])
            sheet.write_string(2, 0, "=1+1")  # text that looks like a formula
            sheet.write_row(2, 1, ['say "hi", twice', "🚚 😀"])
            sheet.write_string(3, 0, "123456789012345678")
            sheet.write_row(3, 1, ["", " padded "])
    sheets = readers.load_file(cur, path, "names.xlsx", lambda index: f'"raw {index}"')
    assert [sheet["name"] for sheet in sheets] == names
    for sheet in sheets:
        assert fx.table_rows(cur, sheet["table"]) == [
            [1, "id", 'we"ird \'name', "note"],
            [2, "00123", "line one\nline two", long],
            [3, "=1+1", 'say "hi", twice', "🚚 😀"],
            [4, "123456789012345678", None, " padded "],
        ]
        assert sheet["guess"]["columns"] == ["id", 'we"ird \'name', "note"]


_STRAY_CHILD = r"""
import json, sys, time
from pathlib import Path
import xlsxwriter
from app import readers
from tests.verification.ingest import make_fixtures as fx
path = Path(sys.argv[1]) / "stray.xlsx"
with xlsxwriter.Workbook(path) as out:
    sheet = out.add_worksheet("Data")
    for offset, row in enumerate(fx.ORDERS):
        sheet.write_row(offset, 0, row)
    sheet.write("XFD2", "oops")  # the last column a sheet can have
    sheet.write("A3000", "end of file")
con = fx.connect()
started = time.perf_counter()
(entry,) = readers.load_file(con.cursor(), path, "stray.xlsx", lambda index: "raw_stray")
print(json.dumps({"seconds": time.perf_counter() - started, "entry": entry}, default=str))
"""


def test_a_stray_cell_far_to_the_right_or_far_down_does_not_blow_up_the_table(tmp_path):
    """Read in a process of its own (agent memory, wave 16): python-calamine holds the sheet's whole used range, here
    16,384 x 3,000 cells, about 1.6 GB while it reads, which would stay counted in the peak of the test process that
    runs the whole suite (.build/defects-memory.md 2)."""
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    env = {**os.environ, "PYTHONPATH": str(root)}
    done = subprocess.run([sys.executable, "-c", _STRAY_CHILD, str(tmp_path)], cwd=root, env=env, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-1500:]
    said = json.loads(done.stdout.strip().splitlines()[-1])
    entry = said["entry"]
    assert said["seconds"] < 10
    assert entry["cols"] == 5 and entry["guess"]["columns"] == [*fx.ORDERS[0], None]
    assert entry["warnings"] == [
        "Blocks side by side: this table is columns A to D; left out: column XFD."
    ]
    assert entry["footnotes"] == ["end of file"] and entry["guess"]["last_row"] == 5
    receipt = entry["receipt"]
    assert (receipt["rows_in_file"], receipt["blank_rows_dropped"], receipt["blank_cols_dropped"]) == (3000, 2994, 16379)
    assert fx.parts_add_up(receipt)


def test_a_sheet_of_spaces_only_gives_no_table(cur, tmp_path):
    import xlsxwriter

    path = tmp_path / "spaces.xlsx"
    with xlsxwriter.Workbook(path) as out:
        sheet = out.add_worksheet("Blank")
        sheet.write_row(0, 0, [" ", "", "\u00a0"])
        sheet.write_row(3, 1, ["  \n "])
    (entry,) = readers.load_file(cur, path, "spaces.xlsx", lambda index: "raw_spaces")
    assert (entry["table"], entry["rows"], entry["cols"]) == (None, 0, 0)
    assert cur.execute("SELECT count(*) FROM duckdb_tables()").fetchone()[0] == 0


def test_old_excel_files_and_locked_files_are_told_apart_in_plain_words(cur, tmp_path, monkeypatch):
    old = tmp_path / "legacy.xls"
    old.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 600)  # the first bytes of the old Excel format, then nothing
    assert readers._is_workbook(old) is True
    with pytest.raises(UserError) as caught:
        readers.load_file(cur, old, "legacy.xls", lambda index: "raw_old")
    assert caught.value.message == '"legacy.xls" could not be opened as a spreadsheet.'

    def locked(path):
        raise readers.PasswordError("encrypted")

    monkeypatch.setattr(readers.CalamineWorkbook, "from_path", staticmethod(locked))
    with pytest.raises(UserError) as caught:
        readers.load_file(cur, old, "budget.xlsx", lambda index: "raw_locked")
    assert caught.value.message == '"budget.xlsx" is protected with a password.'
    assert caught.value.hint == "Save a copy without the password."
    assert cur.execute("SELECT count(*) FROM duckdb_tables()").fetchone()[0] == 0
