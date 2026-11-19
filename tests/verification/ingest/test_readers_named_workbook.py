"""app.readers on a file whose name promises a spreadsheet (.xlsx .xlsm .xlsb .xls .ods) and whose
bytes are something else: a web page and anything that is not text are refused in plain words, a
text without columns too, and a text table is read with a warning that says so."""

from __future__ import annotations

import random
import re

import pytest

from app import cases, readers
from app.errors import UserError
from tests.verification.ingest import make_fixtures as fx

BANNED = re.compile(r"\b(null|tuple|cardinality|predicate|p-value|significant|standard deviation|outlier|regex|schema|query|binary|html|utf)\b", re.I)
WARNING = "plain text in a spreadsheet's name: read as a text file."
PAGE = b"<!DOCTYPE html>\n<html><head><title>Sign in</title></head>\n<body><p>Please sign in</p></body></html>\n"
SHEET_2003 = b'<?xml version="1.0"?>\n<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet/></Workbook>\n'
TABLE = b"id,units\nS1,5\nS2,7\n"


@pytest.fixture()
def cur():
    con = fx.connect()
    yield con.cursor()
    con.close()


def load(cur, tmp_path, data: bytes, name: str):
    path = tmp_path / "upload"
    path.write_bytes(data)
    return readers.load_file(cur, path, name, lambda index: f"raw_n_{index}")


def refused(cur, tmp_path, data: bytes, name: str) -> UserError:
    with pytest.raises(UserError) as caught:
        load(cur, tmp_path, data, name)
    error = caught.value
    assert error.message.startswith(f'"{name}" ') and error.hint
    assert not BANNED.search(error.sentence()), error.sentence()
    assert cur.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name LIKE 'raw_n%'").fetchone()[0] == 0  # nothing was loaded
    return error


def random_bytes(seed: int, size: int = 4000) -> bytes:
    return random.Random(seed).randbytes(size)


@pytest.mark.parametrize("name", ["report.xlsx", "report.XLSX", "report.xls", "report.xlsm", "report.xlsb", "report.ods"])
def test_a_web_page_under_a_spreadsheet_name_is_refused(cur, tmp_path, name):
    error = refused(cur, tmp_path, PAGE, name)
    assert error.message == f'"{name}" is named like a spreadsheet, but it holds a web page.'
    assert error.hint == "Download it again, or save it as .xlsx or .csv."


@pytest.mark.parametrize(
    "data",
    [
        PAGE,
        b"\xef\xbb\xbf" + PAGE,  # with a byte order mark
        b"\r\n\r\n  \t" + PAGE,  # blank lines first
        b"<html><table><tr><td>id</td><td>units</td></tr></table></html>",  # a table as a web page, as some systems export ".xls"
        SHEET_2003,
        PAGE.decode().encode("utf-16"),
        b"<",
    ],
)
def test_every_kind_of_markup_is_refused_as_a_web_page(cur, tmp_path, data):
    assert refused(cur, tmp_path, data, "export.xls").message.endswith("holds a web page.")


@pytest.mark.parametrize("seed", range(8))
def test_random_bytes_under_a_spreadsheet_name_are_refused(cur, tmp_path, seed):
    error = refused(cur, tmp_path, random_bytes(seed), "report.xlsx")
    assert error.message == '"report.xlsx" is named like a spreadsheet, but it is not one.'
    assert error.hint == "Cut off or damaged: download it again."


@pytest.mark.parametrize(
    "data",
    [
        b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4,  # a picture
        b"%PDF-1.7\n" + random_bytes(1, 600),
        b"id,units\nS1,5\n" + b"\x00" * 3 + b"S2,7\n",  # text with NUL bytes in it is not a text file
        bytes([1, 2, 3, 4, 5, 6, 7, 8]) * 20,
        b"\x1f\x8b\x08\x00" + random_bytes(2, 300),  # a gzip
    ],
)
def test_content_that_is_not_text_is_refused(cur, tmp_path, data):
    assert refused(cur, tmp_path, data, "report.xlsx").message.endswith("but it is not one.")


@pytest.mark.parametrize("data", [b"File not found\n", b"Your session has expired. Please sign in again.\nError 403\n", b"shipments\n1\n2\n3\n"])
def test_text_without_columns_is_refused(cur, tmp_path, data):
    error = refused(cur, tmp_path, data, "report.xlsx")
    assert error.message == '"report.xlsx" holds plain text, not a table.'
    assert error.hint == "Save it as .xlsx or .csv."


@pytest.mark.parametrize(
    "data, delimiter",
    [
        (TABLE, ","),
        (b"id\tunits\r\nS1\t5\r\nS2\t7\r\n", "\t"),  # the tab-separated ".xls" of many web systems
        (b"id;units\nS1;5\nS2;7\n", ";"),
        (b"\xef\xbb\xbf" + TABLE, ","),
        (TABLE.decode().encode("utf-16"), ","),  # UTF-16 text has NUL bytes and is still text
        ("id,ort\nS1,Köln\nS2,Zürich\n".encode("cp1252"), ","),
    ],
)
def test_a_text_table_under_a_spreadsheet_name_is_read_and_says_so(cur, tmp_path, data, delimiter):
    (sheet,) = load(cur, tmp_path, data, "export.xls")
    assert sheet["warnings"][0] == WARNING and not BANNED.search(WARNING)
    assert (sheet["rows"], sheet["cols"], sheet["receipt"]["delimiter"], sheet["name"]) == (3, 2, delimiter, "export")
    assert sheet["guess"]["columns"][0] == "id" and [row[1] for row in fx.table_rows(cur, sheet["table"])] == ["id", "S1", "S2"]


@pytest.mark.parametrize("name", ["report.csv", "report.txt", "report.tsv", "report", "report.xlsx.csv", "report.dat"])
def test_other_names_are_read_as_before_without_the_warning(cur, tmp_path, name):
    (sheet,) = load(cur, tmp_path, TABLE, name)
    assert sheet["rows"] == 3 and WARNING not in sheet["warnings"]
    (page,) = load(cur, tmp_path, PAGE, name)  # a text file may hold anything: it is shown as it is
    assert page["rows"] == 3 and page["cols"] == 1
    (listing,) = load(cur, tmp_path, b"shipments\n1\n2\n3\n", name)
    assert (listing["rows"], listing["cols"]) == (4, 1)


def test_a_real_workbook_and_an_empty_file_are_untouched_by_the_check(cur, tmp_path):
    sheets = readers.load_file(cur, fx.workbook(tmp_path), "trouble.xlsx", lambda index: f"raw_w_{index}")
    assert any(sheet["table"] for sheet in sheets) and all(WARNING not in sheet["warnings"] for sheet in sheets)
    (empty,) = load(cur, tmp_path, b"", "empty.xlsx")
    assert empty["table"] is None and empty["warnings"] == []
    with pytest.raises(UserError) as caught:  # the first bytes of a real workbook: still the workbook's own refusal
        load(cur, tmp_path, fx.workbook(tmp_path).read_bytes()[:3000], "report.xlsx")
    assert caught.value.message == '"report.xlsx" could not be opened as a spreadsheet.'


def test_dropped_on_a_case_the_refusal_and_the_warning_reach_the_user(client, tmp_path):
    cid = client.post("/api/cases", json={"name": "Named like a spreadsheet"}).json()["case"]["id"]
    files = [
        ("files", ("page.xlsx", PAGE, "application/octet-stream")),
        ("files", ("noise.xlsx", random_bytes(3), "application/octet-stream")),
        ("files", ("renamed.xlsx", TABLE, "application/octet-stream")),
    ]
    answer = client.post(f"/api/cases/{cid}/files", files=files)
    assert answer.status_code == 200
    body = answer.json()
    assert [(failure["name"], failure["message"].split(". ")[0]) for failure in body["failed"]] == [
        ("page.xlsx", '"page.xlsx" is named like a spreadsheet, but it holds a web page'),
        ("noise.xlsx", '"noise.xlsx" is named like a spreadsheet, but it is not one'),
    ]
    assert [body["recipe"]["nodes"][nid]["name"] for nid in body["added"]] == ["renamed"]
    assert any(note.endswith(WARNING) for note in body["notes"]), body["notes"]
    assert body["nodes"][body["added"][0]]["rows"] == 2
    assert len(cases.get(cid).recipe["nodes"]) == 1
