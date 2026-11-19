"""Shared helpers for the tests of getting files in (POST C/files, C/paste, C/nodes/{nid}/layout,
GET C/files/{fid}/raw), plus a few tests of the helpers themselves.

    SAMPLE, TRUTH                   the practice case folder and its answer key
    PRACTICE                        the four practice files in the order they are dropped
    new_case(client) -> case id
    drop(client, cid, *files) -> the JSON answer of POST C/files (asserted 200). A file is a path
                                    (sent under its own name) or (name, bytes | text)
    paste(client, cid, text, name=None) -> the JSON answer of POST C/paste (asserted 200)
    layout(client, cid, nid, **changes) -> the JSON answer of POST C/nodes/{nid}/layout (asserted 200)
    refused(response, status=400) -> the error message of a refusal, checked for plain words
    plain(text)                     asserts that a sentence shown to the user holds none of the banned words
    workbook(sheets, hidden=()) -> the bytes of an .xlsx file: {sheet name: rows}; `hidden` names
                                    the sheets to hide
    csv_text(rows) -> the rows as CSV text
    rows_of(case, nid, *columns)    the table's rows in display order (tests.helpers.table)
    node_named(state, name) -> (node id, node) of the table with this name
    families(state, nid) -> {column: family} from the state's status of the table
    Kept, keep_practice(tmp_path_factory, client_factory), use(kept, monkeypatch)
                                    the practice case dropped once for a module and reused by its tests
"""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import xlsxwriter
from fastapi.testclient import TestClient

from app import cases
from app.case import Case
from app.config import settings
from tests.helpers import table

SAMPLE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
TRUTH = json.loads((SAMPLE / "truth.json").read_text(encoding="utf-8"))
PRACTICE = ("shipments.csv", "lanes.csv", "carriers.xlsx", "dc_daily.csv")
BANNED = re.compile(  # the words of the house rule, also inside longer words (outliers, significantly)
    r"\b(null|tuple|cardinalit|predicate|p-value|significan|standard deviation|standard error|outlier|regex|simpson|blend)",
    re.IGNORECASE,
)


def plain(text: str) -> str:
    assert isinstance(text, str) and text.strip(), text
    assert not BANNED.search(text), f"a banned word in: {text}"
    return text


def new_case(client: TestClient, name: str = "Ingest test") -> str:
    response = client.post("/api/cases", json={"name": name})
    assert response.status_code == 200, response.text[:300]
    return response.json()["case"]["id"]


def _upload(item: Any) -> tuple[str, tuple[str, bytes]]:
    if isinstance(item, (str, Path)):
        path = Path(item) if Path(item).is_absolute() else SAMPLE / item
        return "files", (path.name, path.read_bytes())
    name, content = item
    return "files", (name, content.encode("utf-8") if isinstance(content, str) else content)


def post_files(client: TestClient, cid: str, *files: Any, headers: dict | None = None):
    return client.post(f"/api/cases/{cid}/files", files=[_upload(item) for item in files], headers=headers)


def drop(client: TestClient, cid: str, *files: Any) -> dict:
    response = post_files(client, cid, *files)
    assert response.status_code == 200, response.text[:400]
    body = response.json()
    for note in body["notes"]:
        plain(note)
    for failure in body["failed"]:
        plain(failure["message"])
    return body


def paste(client: TestClient, cid: str, text: str, name: str | None = None) -> dict:
    body = {"text": text} if name is None else {"text": text, "name": name}
    response = client.post(f"/api/cases/{cid}/paste", json=body)
    assert response.status_code == 200, response.text[:400]
    return response.json()


def layout(client: TestClient, cid: str, nid: str, **changes: Any) -> dict:
    response = client.post(f"/api/cases/{cid}/nodes/{nid}/layout", json=changes)
    assert response.status_code == 200, response.text[:400]
    return response.json()


def refused(response, status: int = 400) -> str:
    assert response.status_code == status, response.text[:400]
    error = response.json()["error"]
    plain(error["message"])
    if error.get("hint"):
        plain(error["hint"])
    return error["message"]


def workbook(sheets: dict[str, list[list[Any]]], hidden: tuple[str, ...] = ()) -> bytes:
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    for name, rows in sheets.items():
        sheet = book.add_worksheet(name)
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                if value is not None:
                    sheet.write(r, c, value)
        if name in hidden:
            sheet.hide()
    book.close()
    return out.getvalue()


def csv_text(rows: list[list[Any]]) -> str:
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows(rows)
    return out.getvalue()


def rows_of(case: Case, nid: str, *columns: str) -> list[tuple]:
    return table(case, nid, *columns)


def node_named(state: dict, name: str) -> tuple[str, dict]:
    found = [(nid, node) for nid, node in state["recipe"]["nodes"].items() if node["name"] == name]
    assert len(found) == 1, f"{name}: {[node['name'] for node in state['recipe']['nodes'].values()]}"
    return found[0]


def families(state: dict, nid: str) -> dict[str, str]:
    return {column["name"]: column["family"] for column in state["nodes"][nid]["columns"]}


@dataclass
class Kept:
    """A case made once for a module, in a data folder of its own."""

    folder: Path
    case_id: str
    answer: dict  # what POST C/files answered

    @property
    def case(self) -> Case:
        return cases.get(self.case_id)

    def nid(self, name: str) -> str:
        return node_named(self.answer, name)[0]


def keep_practice(tmp_path_factory) -> Kept:
    """Drop the four practice files into a new case, through the API, once."""
    from app.main import app

    folder = tmp_path_factory.mktemp("practice") / "data"
    before = settings.DATA_DIR
    settings.DATA_DIR = folder
    try:
        client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
        cid = new_case(client, "Practice")
        return Kept(folder, cid, drop(client, cid, *PRACTICE))
    finally:
        cases.close_all()
        settings.DATA_DIR = before


def use(kept: Kept, monkeypatch) -> Kept:
    """Make the kept case the one this test's client and cases.get() see."""
    monkeypatch.setattr(settings, "DATA_DIR", kept.folder)
    return kept


# ---------------------------------------------------------------- the helpers themselves


def test_a_workbook_made_here_is_read_back_with_its_hidden_sheet_marked(tmp_path):
    from python_calamine import CalamineWorkbook, SheetVisibleEnum

    path = tmp_path / "book.xlsx"
    path.write_bytes(workbook({"Data": [["a", "b"], [1, "x"]], "Secret": [["k"], ["v"]]}, hidden=("Secret",)))
    book = CalamineWorkbook.from_path(str(path))
    seen = {sheet.name: sheet.visible == SheetVisibleEnum.Visible for sheet in book.sheets_metadata}
    assert seen == {"Data": True, "Secret": False}
    assert book.get_sheet_by_name("Data").to_python() == [["a", "b"], [1.0, "x"]]


def test_plain_catches_a_banned_word_and_lets_plain_words_pass():
    import pytest

    assert plain("dc_daily.csv: removed the TOTAL row.")
    for jargon in ("The value is NULL.", "3 outliers", "significantly more", "a blended rate", ""):
        with pytest.raises(AssertionError):
            plain(jargon)
