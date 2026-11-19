"""GET C/nodes/{nid}/export: the files are read back (CSV with Python's csv module, Excel with
python-calamine and by looking into the workbook's XML) and compared cell by cell with the table
and with the original practice file. Visible columns only, display order, the filter's rows, real
numbers and dates in Excel, text that stays text, and plain words for what Excel cannot hold."""

from __future__ import annotations

import csv
import io
import json
import os
import re
import threading
import time
import zipfile
from datetime import date, datetime
from urllib.parse import unquote

import pytest
from python_calamine import CalamineWorkbook

from app import exports
from app.config import settings
from tests.helpers import Background, add_step, add_table, rids, table
from tests.verification.combine_api.test_combine_kit import (
    LANES,
    SHIPMENTS,
    base,
    ids,
    practice,  # noqa: F401 - fixture
    refused,
)

BOM = b"\xef\xbb\xbf"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def download(client, case, nid, fmt="csv", **query):
    query = {key: json.dumps(value) if isinstance(value, (dict, list)) else value for key, value in query.items()}
    response = client.get(f"{base(case)}/nodes/{nid}/export", params={"format": fmt, **query})
    assert response.status_code == 200, response.text[:400]
    return response


def csv_rows(content: bytes) -> list[list[str]]:
    assert content.startswith(BOM) and not content[3:].startswith(BOM)
    return list(csv.reader(io.StringIO(content[3:].decode("utf-8"), newline="")))


def xlsx_rows(content: bytes, tmp_path) -> list[list]:
    path = tmp_path / "read_back.xlsx"
    path.write_bytes(content)
    return CalamineWorkbook.from_path(str(path)).get_sheet_by_index(0).to_python()


def xml(content: bytes, name: str) -> str:
    return zipfile.ZipFile(io.BytesIO(content)).read(name).decode("utf-8")


def in_csv(text: str, value) -> bool:
    """Is `text` how the CSV must write the table's value?"""
    if value is None:
        return text == ""
    if isinstance(value, bool):
        return text == ("true" if value else "false")
    if isinstance(value, float):
        return text != "" and float(text) == value
    if isinstance(value, datetime):
        return text == value.isoformat(sep=" ")
    return text == (value.isoformat() if isinstance(value, date) else str(value))


def in_xlsx(cell, value) -> bool:
    """Is `cell` (as calamine reads it) the Excel value of the table's value?"""
    if value is None or value == "":
        return cell == ""
    if isinstance(value, bool) or isinstance(value, (date, datetime, str)):
        return type(cell) is type(value) and cell == value
    return isinstance(cell, float) and cell == pytest.approx(float(value), rel=1e-14)


def leftovers() -> list[str]:
    folder = settings.DATA_DIR / "tmp" / "exports"
    return sorted(item.name for item in folder.iterdir()) if folder.is_dir() else []


# ---------------------------------------------------------------- the practice case, both formats


def test_csv_is_the_table_cell_by_cell_with_a_byte_order_mark(client, practice):
    nid = ids(practice)["shipments"]
    response = download(client, practice, nid, "csv")
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert re.fullmatch(r'attachment; filename="shipments_\d{8}_\d{4}\.csv"', response.headers["content-disposition"])
    header, *rows = csv_rows(response.content)
    assert header == list(SHIPMENTS[0]) and "__rid" not in header and "__ord" not in header
    expected = table(practice, nid)
    assert len(rows) == len(expected) == 24070
    assert all(len(row) == 15 and all(in_csv(text, value) for text, value in zip(row, wanted)) for row, wanted in zip(rows, expected))
    # against the file it came from: the same shipments in the same order, the same units
    assert [row[0] for row in rows] == [row["shipment_id"] for row in SHIPMENTS]
    assert sum(int(row[10]) for row in rows) == sum(int(row["units"]) for row in SHIPMENTS) == 202708
    assert rows[0][2:5] == ["2026-02-02", "2026-02-04", "2026-02-04"]  # 2/2/2026 in the file: a real date now
    assert response.content.endswith(b"Delivered\n") and response.content.count(b"\n") == 24071  # one line per row, no more
    assert leftovers() == []


def test_xlsx_holds_real_numbers_and_dates_under_a_bold_frozen_header(client, practice, tmp_path):
    nid = ids(practice)["shipments"]
    response = download(client, practice, nid, "xlsx")
    assert response.headers["content-type"] == XLSX
    assert re.fullmatch(r'attachment; filename="shipments_\d{8}_\d{4}\.xlsx"', response.headers["content-disposition"])
    header, *rows = xlsx_rows(response.content, tmp_path)
    expected = table(practice, nid)
    assert header == list(SHIPMENTS[0]) and len(rows) == len(expected) == 24070
    assert all(all(in_xlsx(cell, value) for cell, value in zip(row, wanted)) for row, wanted in zip(rows, expected))
    first = rows[0]
    assert first[0] == "SH500001" and first[2] == date(2026, 2, 2) and first[10] == 1.0 and first[11] == 0.48 and first[13] == 5.0
    assert sum(row[10] for row in rows) == 202708

    sheet = xml(response.content, "xl/worksheets/sheet1.xml")
    assert '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>' in sheet
    assert '<c r="A1" s="1" t="inlineStr">' in sheet  # the header cells carry the first style ...
    styles = xml(response.content, "xl/styles.xml")
    assert re.search(r'<cellXfs count="\d+"><xf [^>]*/><xf [^>]*fontId="1"', styles) and "<b/>" in styles  # ... which is bold
    widths = [  # columns of one width share an entry
        float(width) for first, last, width in re.findall(r'<col min="(\d+)" max="(\d+)" width="([\d.]+)"', sheet)
        for _ in range(int(first), int(last) + 1)
    ]  # fmt: skip
    assert len(widths) == 15 and all(8 <= width <= 61 for width in widths)
    assert widths[1] > widths[10]  # order_id (ORD-0950000) needs more room than units
    assert 'name="shipments"' in xml(response.content, "xl/workbook.xml")
    assert "<f>" not in sheet and leftovers() == []


# ---------------------------------------------------------------- awkward values, read back


@pytest.fixture
def odd(case):
    """A small table with every kind of value that could go wrong on the way out."""
    rows = [
        ["plain", "5", "1.5", "yes", "2026-03-09", "2026-03-09 14:30:00"],
        ['comma, "quote" and\nnew line', "-7", "0.1", "no", "1900-01-01", "1999-12-31 23:59:59"],
        ["=1+1", "0", "0.0000001", None, "2100-12-31", None],
        ["00123", None, None, "yes", None, None],
        ["  spaces  ", "999999999999999", "123456789.125", "no", "2024-02-29", "2026-03-09 00:00:00"],
        ["é ü 日本 🦆", "1", "-2.5", None, None, None],
        [None, "1", "2", None, None, None],
        ["@SUM(A1)", "1", "3", None, None, None],
    ]
    kinds = {"n": "int", "x": "decimal", "ok": "bool", "day": "date", "at": "datetime"}
    nid = add_table(case, "odd values", ["text", "n", "x", "ok", "day", "at"], rows, types=kinds)
    add_step(case, nid, "formula", name="big", expr="1234567890123456789 + n")
    add_step(case, nid, "formula", name="old", expr="CASE WHEN n = 5 THEN DATE '1850-06-01' WHEN n = -7 THEN DATE 'infinity' ELSE day END")
    add_step(case, nid, "formula", name="ratio", expr="CASE WHEN n = 5 THEN CAST('inf' AS DOUBLE) WHEN n = -7 THEN CAST('nan' AS DOUBLE) ELSE x END")
    add_step(case, nid, "formula", name="list", expr="[n, 2]")
    add_step(case, nid, "formula", name='a, "b" c', expr="upper(text)")
    return case, nid


def test_awkward_values_survive_the_csv(client, odd):
    case, nid = odd
    header, *rows = csv_rows(download(client, case, nid, "csv").content)
    assert header == ["text", "n", "x", "ok", "day", "at", "big", "old", "ratio", "list", 'a, "b" c']
    assert [row[0] for row in rows] == ["plain", 'comma, "quote" and\nnew line', "=1+1", "00123", "  spaces  ", "é ü 日本 🦆", "", "@SUM(A1)"]
    assert [row[1] for row in rows] == ["5", "-7", "0", "", "999999999999999", "1", "1", "1"]
    assert [float(row[2]) if row[2] else None for row in rows] == [1.5, 0.1, 1e-7, None, 123456789.125, -2.5, 2.0, 3.0]
    assert [row[3] for row in rows] == ["true", "false", "", "true", "false", "", "", ""]
    assert [row[4] for row in rows] == ["2026-03-09", "1900-01-01", "2100-12-31", "", "2024-02-29", "", "", ""]
    assert [row[5] for row in rows[:2]] == ["2026-03-09 14:30:00", "1999-12-31 23:59:59"]
    numbers = [5, -7, 0, None, 999999999999999, 1, 1, 1]
    assert [row[6] for row in rows] == ["" if n is None else str(1234567890123456789 + n) for n in numbers]  # every digit
    assert [row[7] for row in rows[:3]] == ["1850-06-01", "", "2100-12-31"]  # a date without end is blank, as on screen
    assert [row[8] for row in rows[:3]] == ["", "", "1e-07"]  # so are numbers that are not finite
    assert [row[9] for row in rows[:2]] == ["[5, 2]", "[-7, 2]"]
    assert rows[1][10] == 'COMMA, "QUOTE" AND\nNEW LINE'


def test_awkward_values_survive_the_workbook(client, odd, tmp_path):
    case, nid = odd
    content = download(client, case, nid, "xlsx").content
    header, *rows = xlsx_rows(content, tmp_path)
    assert header == ["text", "n", "x", "ok", "day", "at", "big", "old", "ratio", "list", 'a, "b" c']
    # text is text, whatever it looks like
    assert [row[0] for row in rows] == ["plain", 'comma, "quote" and\nnew line', "=1+1", "00123", "  spaces  ", "é ü 日本 🦆", "", "@SUM(A1)"]
    assert "<f>" not in xml(content, "xl/worksheets/sheet1.xml")
    # numbers, yes/no and dates are the real thing
    assert [row[1] for row in rows] == [5.0, -7.0, 0.0, "", 999999999999999.0, 1.0, 1.0, 1.0]
    assert [row[2] for row in rows] == [1.5, 0.1, 1e-7, "", 123456789.125, -2.5, 2.0, 3.0]
    assert [row[3] for row in rows] == [True, False, "", True, False, "", "", ""]
    assert [row[4] for row in rows] == [date(2026, 3, 9), date(1900, 1, 1), date(2100, 12, 31), "", date(2024, 2, 29), "", "", ""]
    assert [row[5] for row in rows[:2]] == [datetime(2026, 3, 9, 14, 30), datetime(1999, 12, 31, 23, 59, 59)]
    # what Excel would change is kept as text: 19 digits, a date before 1900
    assert [row[6] for row in rows[:3]] == ["1234567890123456794", "1234567890123456782", "1234567890123456789"]
    assert [row[7] for row in rows[:3]] == ["1850-06-01", "", date(2100, 12, 31)]
    assert [row[8] for row in rows[:3]] == ["", "", 1e-7]
    assert [row[9] for row in rows[:2]] == ["[5, 2]", "[-7, 2]"]
    assert 'name="odd values"' in xml(content, "xl/workbook.xml")


def test_rows_come_in_display_order_after_a_sort(client, practice):
    nid = ids(practice)["lanes"]
    add_step(practice, nid, "sort", by=[{"col": "cost_per_kg_usd", "dir": "desc"}, {"col": "origin_dc", "dir": "asc"}])
    header, *rows = csv_rows(download(client, practice, nid).content)
    assert header == list(LANES[0])
    ordered = sorted(LANES, key=lambda lane: (-float(lane["cost_per_kg_usd"]), lane["origin_dc"].lower()))  # a stable sort, as the step's
    assert [(row[0], row[1], float(row[3])) for row in rows] == [
        (lane["origin_dc"], lane["dest_region"], float(lane["cost_per_kg_usd"])) for lane in ordered
    ]


# ---------------------------------------------------------------- filter, step, names, stamp


def test_a_filter_keeps_its_rows_in_both_formats(client, practice, tmp_path):
    nid = ids(practice)["lanes"]
    reno = {"col": "origin_dc", "op": "=", "value": "Reno, NV"}
    header, *rows = csv_rows(download(client, practice, nid, "csv", filter=reno).content)
    wanted = [[lane["origin_dc"], lane["dest_region"]] for lane in LANES if lane["origin_dc"] == "Reno, NV"]
    assert header == list(LANES[0]) and [row[:2] for row in rows] == wanted and len(wanted) == 5
    assert len(xlsx_rows(download(client, practice, nid, "xlsx", filter=reno).content, tmp_path)) == 1 + 5
    by_row = {"col": "__rid", "op": "in", "value": ["3", "22"]}  # the hidden row id, as the "show rows" of a check sends it
    assert [row[:2] for row in csv_rows(download(client, practice, nid, filter=by_row).content)[1:]] == [["Reno, NV", "US Central"], ["Dallas TX", "Mexico"]]
    nothing = {"col": "origin_dc", "op": "=", "value": "Nowhere"}
    assert download(client, practice, nid, filter=nothing).content == BOM + b"origin_dc,dest_region,std_transit_days,cost_per_kg_usd\n"
    assert xlsx_rows(download(client, practice, nid, "xlsx", filter=nothing).content, tmp_path) == [list(LANES[0])]


def test_a_long_filter_travels_in_a_post(client, practice):
    nid = ids(practice)["shipments"]
    wanted = rids(practice, nid)[::5]  # 4,814 row ids: too long for an address
    response = client.post(f"{base(practice)}/nodes/{nid}/export", json={"format": "csv", "filter": {"col": "__rid", "op": "in", "value": wanted}})
    assert response.status_code == 200 and response.headers["content-disposition"].endswith('.csv"')
    assert [row[0] for row in csv_rows(response.content)[1:]] == [row["shipment_id"] for row in SHIPMENTS[::5]]
    assert client.post(f"{base(practice)}/nodes/{nid}/export", json={}).content.startswith(BOM)  # csv unless it says otherwise


def test_the_table_as_it_was_after_a_step(client, practice):
    nid = ids(practice)["lanes"]
    sid = add_step(practice, nid, "filter", where={"col": "dest_region", "op": "=", "value": "Canada"}, mode="keep")
    first = practice.recipe["nodes"][nid]["steps"][0]["id"]
    assert len(csv_rows(download(client, practice, nid).content)) == 1 + 4
    assert len(csv_rows(download(client, practice, nid, at=first).content)) == 1 + 21
    assert len(csv_rows(download(client, practice, nid, at=sid).content)) == 1 + 4
    assert refused(client.get(f"{base(practice)}/nodes/{nid}/export", params={"at": "s999"}), 404)


def test_the_file_is_named_after_the_table_and_the_minute(client, case):
    awkward = add_table(case, 'Q1 "sales": a/b <x>|y?*', ["a"], [["1"]])
    name = download(client, case, awkward, stamp="20260102_0304").headers["content-disposition"]
    assert name == "attachment; filename*=utf-8''" + "Q1%20_sales_%20a_b%20_x_y__20260102_0304.csv"
    foreign = add_table(case, "größe 表", ["a"], [["1"]])
    name = download(client, case, foreign, "xlsx", stamp="20261231_2359").headers["content-disposition"]
    assert unquote(name.split("utf-8''")[1]) == "größe 表_20261231_2359.xlsx"
    for stamp in ("../../etc", "20260102_030", "2026-01-02 03:04", ""):  # anything else: the server's own clock
        name = download(client, case, foreign, stamp=stamp).headers["content-disposition"]
        assert re.fullmatch(r"größe 表_\d{8}_\d{4}\.csv", unquote(name.split("utf-8''")[1]))
    now = datetime.now()
    name = unquote(download(client, case, foreign).headers["content-disposition"].split("utf-8''")[1])
    assert abs((datetime.strptime(name[-17:-4], "%Y%m%d_%H%M") - now).total_seconds()) < 120


def test_sheet_names_follow_excels_rules(client, case, tmp_path):
    long = add_table(case, "a table name that is much longer than a sheet allows", ["a"], [["1"]])
    assert 'name="a table name that is much longe"' in xml(download(client, case, long, "xlsx").content, "xl/workbook.xml")
    marks = add_table(case, "'in/out' [2026]: *?", ["a"], [["1"]])
    assert """name="in_out' _2026__ __\"""" in xml(download(client, case, marks, "xlsx").content, "xl/workbook.xml")
    history = add_table(case, "History", ["a"], [["1"]])
    assert 'name="History_"' in xml(download(client, case, history, "xlsx").content, "xl/workbook.xml")
    assert xlsx_rows(download(client, case, history, "xlsx").content, tmp_path) == [["a"], ["1"]]


def test_tables_with_no_rows_and_one_row(client, case, tmp_path):
    none = add_table(case, "none", ["k", "v, w"], [])
    assert download(client, case, none).content == BOM + b'k,"v, w"\n'
    assert xlsx_rows(download(client, case, none, "xlsx").content, tmp_path) == [["k", "v, w"]]
    one = add_table(case, "one", ["k", "v"], [["a", "1"]], types={"v": "int"})
    assert download(client, case, one).content == BOM + b"k,v\na,1\n"
    assert xlsx_rows(download(client, case, one, "xlsx").content, tmp_path) == [["k", "v"], ["a", 1.0]]


def test_a_blank_cell_of_a_one_column_table_does_not_leave_an_empty_line(client, case, tmp_path):
    nid = add_table(case, "single", ["only"], [["a"], [None], [""], ["7"], [None]])
    content = download(client, case, nid).content
    assert content == BOM + b'only\na\n""\n""\n7\n""\n'  # a reader that skips empty lines still sees five rows
    assert csv_rows(content) == [["only"], ["a"], [""], [""], ["7"], [""]]
    numbers = add_table(case, "numbers", ["n"], [["1"], [None], ["3"]], types={"n": "int"})
    assert download(client, case, numbers).content == BOM + b'n\n1\n""\n3\n'
    assert xlsx_rows(download(client, case, numbers, "xlsx").content, tmp_path) == [["n"], [1.0], [""], [3.0]]


# ---------------------------------------------------------------- what Excel cannot hold, and other refusals


def test_more_rows_than_a_sheet_holds_is_refused_with_the_way_out(client, practice, monkeypatch, tmp_path):
    assert exports.EXCEL_ROWS == 1_048_576 and exports.EXCEL_CELL == 32_767
    monkeypatch.setattr(exports, "EXCEL_ROWS", 6)  # a sheet of 5 rows under its header
    nid = ids(practice)["lanes"]
    response = client.get(f"{base(practice)}/nodes/{nid}/export", params={"format": "xlsx"})
    assert refused(response) == "lanes has 21 rows, and an Excel sheet holds at most 5 under its header. Save it as CSV instead, or filter it down first."
    assert response.json()["error"]["code"] == "excel_limit"
    dallas = json.dumps({"col": "origin_dc", "op": "!=", "value": "Dallas TX"})
    response = client.get(f"{base(practice)}/nodes/{nid}/export", params={"format": "xlsx", "filter": dallas})
    assert refused(response).startswith("The filter keeps 16 rows of lanes, and an Excel sheet holds at most 5 under its header.")
    exactly = {"col": "origin_dc", "op": "=", "value": "Dallas TX"}
    assert len(xlsx_rows(download(client, practice, nid, "xlsx", filter=exactly).content, tmp_path)) == 6  # 5 rows fit
    assert len(csv_rows(download(client, practice, nid, "csv").content)) == 22  # and CSV takes them all
    assert leftovers() == []


def test_a_cell_too_long_for_excel_is_refused_and_csv_keeps_it_whole(client, case):
    essay = "word " * 8000  # 40,000 characters
    nid = add_table(case, "notes", ["id", "note"], [["1", "short"], ["2", essay]])
    add_step(case, nid, "formula", name="copy", expr="note || '!'")
    response = client.get(f"{base(case)}/nodes/{nid}/export", params={"format": "xlsx"})
    assert refused(response) == (
        'The column "note" has a cell of 40,000 characters, and an Excel cell holds at most 32,767. '
        "Save it as CSV instead, or filter it down first."
    )
    assert response.json()["error"]["code"] == "excel_limit" and leftovers() == []
    short = {"col": "id", "op": "=", "value": "1"}
    assert download(client, case, nid, "xlsx", filter=short).status_code == 200
    assert csv_rows(download(client, case, nid).content)[2] == ["2", essay, essay + "!"]


def test_excel_counts_an_emoji_twice_and_so_does_the_check(client, case, tmp_path):
    duck = chr(0x1F986)
    fits, too_long = duck * 16383 + "x", duck * 16384  # 32,767 and 32,768 characters as Excel counts them
    nid = add_table(case, duck * 20, ["id", "note"], [["1", fits], ["2", "x" * 32767], ["3", too_long]])
    response = client.get(f"{base(case)}/nodes/{nid}/export", params={"format": "xlsx"})
    assert refused(response).startswith('The column "note" has a cell of 32,768 characters, and an Excel cell holds at most 32,767.')
    content = download(client, case, nid, "xlsx", filter={"col": "id", "op": "!=", "value": "3"}).content
    assert [row[1] for row in xlsx_rows(content, tmp_path)[1:]] == [fits, "x" * 32767]  # nothing was cut
    assert f'name="{duck * 15}"' in xml(content, "xl/workbook.xml")  # 31 characters at most, counted the same way
    assert csv_rows(download(client, case, nid).content)[3] == ["3", too_long]


def test_a_cell_the_workbook_would_cut_is_never_cut_without_a_word(client, case, monkeypatch):
    nid = add_table(case, "notes", ["id", "note"], [["1", "fine"], ["2", "y" * 33000]])
    monkeypatch.setattr(exports, "EXCEL_CELL", 40_000)  # as if the check before writing had missed it
    response = client.get(f"{base(case)}/nodes/{nid}/export", params={"format": "xlsx"})
    assert refused(response) == 'Excel cannot hold the cell in row 2 of the column "note". Save it as CSV instead, or filter it down first.'
    assert response.json()["error"]["code"] == "excel_limit" and leftovers() == []


def test_what_cannot_be_saved_is_an_ordinary_error(client, practice):
    nid, root = ids(practice)["lanes"], base(practice)
    assert refused(client.get(f"{root}/nodes/{nid}/export", params={"format": "pdf"})) == '"pdf" is not a format a table can be saved in. Use csv or xlsx.'
    assert refused(client.post(f"{root}/nodes/{nid}/export", json={"format": ["csv"]})).endswith("Use csv or xlsx.")
    assert client.get(f"{root}/nodes/{nid}/export", params={"format": " XLSX "}).headers["content-disposition"].endswith('.xlsx"')
    assert refused(client.get(f"{root}/nodes/n99/export"), 404) == "That table no longer exists."
    gone = {"col": "origin", "op": "=", "value": "x"}
    assert refused(client.get(f"{root}/nodes/{nid}/export", params={"filter": json.dumps(gone)})).startswith('The column "origin" no longer exists in lanes.')
    assert refused(client.get(f"{root}/nodes/{nid}/export", params={"filter": "{not json"})) == "The filter in the address cannot be read."
    wrong = {"sql": "cast(origin_dc as integer) > 1"}
    for fmt in ("csv", "xlsx"):
        said = refused(client.get(f"{root}/nodes/{nid}/export", params={"format": fmt, "filter": json.dumps(wrong)}))
        assert said.startswith('The filter does not work: the value "Reno, NV" cannot be read as')
    broken = client.post(f"{root}/nodes", json={"kind": "sql", "params": {"sql": "select * from lanes"}}).json()["id"]
    practice.commit("break it", lambda recipe: recipe["nodes"][broken]["params"].update(sql="select nope from lanes"))
    assert "nope" in refused(client.get(f"{root}/nodes/{broken}/export"))
    assert leftovers() == []


def test_what_an_unfinished_export_left_behind_is_removed_after_an_hour(client, practice):
    folder = settings.DATA_DIR / "tmp" / "exports"
    folder.mkdir(parents=True)
    (folder / "old.xlsx").write_bytes(b"half a file")
    (folder / "old parts").mkdir()
    (folder / "old parts" / "sheet.xml").write_bytes(b"<x/>")
    (folder / "fresh.csv").write_bytes(b"being written right now")
    for stale in (folder / "old.xlsx", folder / "old parts"):
        os.utime(stale, (time.time() - 2 * 3600, time.time() - 2 * 3600))
    download(client, practice, ids(practice)["lanes"])
    assert leftovers() == ["fresh.csv"]


# ---------------------------------------------------------------- a long Excel export does not hold the case


def test_the_case_answers_and_may_change_while_a_workbook_is_being_written(client, case, monkeypatch, tmp_path):
    nid = add_table(case, "many", ["n", "label"], [[str(n), f"row {n}"] for n in range(300)], types={"n": "int"})
    table(case, nid)  # built before the clock starts
    writing, real = threading.Event(), exports._shown_length

    def slowly(text, family):
        writing.set()
        time.sleep(0.004)  # 600 cells: more than two seconds of writing
        return real(text, family)

    monkeypatch.setattr(exports, "_shown_length", slowly)
    older = Background(lambda: download(client, case, nid, "xlsx"))
    assert writing.wait(5)
    waits = []
    for _ in range(5):
        started = time.monotonic()
        assert case.query("SELECT 42")[1] == [(42,)]
        waits.append(time.monotonic() - started)
        time.sleep(0.05)
    assert older.is_alive() and max(waits) < 0.5  # asked in the middle of the export, answered at once
    add_step(case, nid, "filter", where={"col": "n", "op": "<", "value": 5}, mode="keep")  # the table changes ...
    case.close()  # ... and the database is put away, as when other cases are opened meanwhile
    assert older.is_alive()
    rows = xlsx_rows(older.done().result.content, tmp_path)
    assert rows[0] == ["n", "label"] and rows[1:] == [[float(n), f"row {n}"] for n in range(300)]  # the table as it was
    assert len(table(case, nid)) == 5 and leftovers() == []
