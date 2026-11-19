"""POST C/paste: cells copied in a spreadsheet become a table, and the text is kept under files/
so the case can be rebuilt from it."""

from __future__ import annotations

from datetime import date

import pytest

from app import cases
from tests.verification.ingest_api.test_ingest_kit import families, new_case, paste, refused, rows_of

CELLS = "order\tcarrier\tunits\tship date\tzip\nA-1\tKestrel \t5\t2026-03-09\t02134\nA-2\tSummit\t7\t2026-03-10\t00501\n"


def stored(cid: str) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted((cases.get(cid).dir / "files").iterdir())}


def test_pasted_cells_become_a_typed_table_in_one_undoable_step(client):
    cid = new_case(client)
    answer = paste(client, cid, CELLS)
    assert answer["failed"] == [] and answer["added"] == ["n1"]
    node = answer["recipe"]["nodes"]["n1"]
    assert node["name"] == "pasted" and node["kind"] == "source"
    assert node["params"] == {
        "file_id": "f1", "sheet": 0, "header_row": 1, "first_row": 2, "last_row": None,
        "columns": ["order", "carrier", "units", "ship date", "zip"],
    }  # fmt: skip
    assert families(answer, "n1") == {"order": "text", "carrier": "text", "units": "int", "ship date": "date", "zip": "text"}
    assert [(step["op"], step["auto"]) for step in node["steps"]] == [("set_types", True), ("text", True)]
    assert rows_of(cases.get(cid), "n1") == [
        ("A-1", "Kestrel", 5, date(2026, 3, 9), "02134"),
        ("A-2", "Summit", 7, date(2026, 3, 10), "00501"),
    ]
    assert answer["history"]["undo_label"] == "Added pasted cells"
    undone = client.post(f"/api/cases/{cid}/undo").json()
    assert undone["recipe"]["nodes"] == {} and undone["label"] == "Added pasted cells"


def test_the_pasted_text_is_kept_like_an_uploaded_file(client):
    cid = new_case(client)
    answer = paste(client, cid, CELLS)
    entry = answer["files"]["f1"]
    assert entry["name"] == "pasted cells" and entry["pasted"] is True and entry["size"] == len(CELLS.encode())
    assert stored(cid) == {"f1_pasted_cells": CELLS.encode()}
    sheet = entry["sheets"][0]
    assert (sheet["index"], sheet["rows"], sheet["cols"], sheet["hidden"]) == (0, 3, 5, False)
    assert sheet["receipt"]["data_rows"] == 2 and sheet["receipt"]["header_rows"] == 1


def test_a_paste_can_be_named_and_later_pastes_get_names_of_their_own(client):
    cid = new_case(client)
    first = paste(client, cid, "a\tb\n1\t2\n3\t4\n", name="  March   targets ")
    assert first["recipe"]["nodes"]["n1"]["name"] == "March targets" and first["files"]["f1"]["name"] == "March targets"
    assert first["history"]["undo_label"] == "Added March targets"
    second = paste(client, cid, "a\tb\n1\t2\n3\t4\n")
    third = paste(client, cid, "a\tb\n5\t6\n7\t8\n")
    again = paste(client, cid, "a\tb\n5\t6\n7\t8\n", name="march TARGETS")
    names = [node["name"] for node in again["recipe"]["nodes"].values()]
    assert names == ["March targets", "pasted", "pasted_2", "march TARGETS_2"]
    assert second["added"] == ["n2"] and third["added"] == ["n3"]
    assert sorted(stored(cid)) == ["f1_March_targets", "f2_pasted_cells", "f3_pasted_cells", "f4_march_TARGETS"]


def test_cells_copied_as_csv_and_cells_with_line_breaks(client):
    cid = new_case(client)
    as_csv = paste(client, cid, "site,units,cost\nReno,5,1.5\nDallas,7,2.25\n")
    assert rows_of(cases.get(cid), as_csv["added"][0]) == [("Reno", 5, 1.5), ("Dallas", 7, 2.25)]
    windows = paste(client, cid, 'name\tnote\r\n"Ann"\t"line one\nline two"\r\nBob\tplain\r\n')
    assert rows_of(cases.get(cid), windows["added"][0]) == [("Ann", "line one\nline two"), ("Bob", "plain")]


def test_a_column_of_values_is_a_table(client):
    cid = new_case(client)
    answer = paste(client, cid, "units\n1\n2\n3\n")
    assert rows_of(cases.get(cid), answer["added"][0]) == [(1,), (2,), (3,)]


def test_half_a_character_pair_and_a_nul_do_not_break_a_paste(client):
    cid = new_case(client)
    raw = b'{"text": "a\\tb\\n\\ud83d\\t1\\nx\\u0000y\\t2\\n"}'
    response = client.post(f"/api/cases/{cid}/paste", content=raw, headers={"Content-Type": "application/json"})
    assert response.status_code == 200, response.text[:300]
    assert rows_of(cases.get(cid), response.json()["added"][0]) == [("?", 1), ("xy", 2)]
    assert stored(cid)["f1_pasted_cells"].decode("utf-8") == "a\tb\n?\t1\nx\x00y\t2\n"  # what is kept can be read again


REFUSED = [
    ({"text": ""}, "There is nothing to paste."),
    ({"text": " \n\t "}, "There is nothing to paste."),
    ({}, "There is nothing to paste."),
    ({"text": 5}, "There is nothing to paste."),
    ({"text": "Kestrel"}, "What you pasted is a single cell, not a table."),
    (
        {"text": "Customer complaints about late deliveries roughly doubled in March.\nThe VP of Logistics asks what changed."},
        "What you pasted is text, not a table, so there was nothing to add.",
    ),
    ({"text": "a\tb\n1\t2\n", "name": "n" * 61}, "That table name is too long. Keep it under 60 characters (AUGER_NAME_TABLE_CHARS)."),
    ({"text": "a\tb\n1\t2\n", "name": "__mine"}, 'A table name cannot start with "__".'),
    ({"text": "a\tb\n1\t2\n", "name": 7}, "Give the table a name."),
]


@pytest.mark.parametrize("body, message", REFUSED, ids=[str(index) for index in range(len(REFUSED))])
def test_a_paste_that_gives_no_table_is_refused_and_leaves_nothing_behind(client, body, message):
    cid = new_case(client)
    assert refused(client.post(f"/api/cases/{cid}/paste", json=body)) == message
    state = client.get(f"/api/cases/{cid}/state").json()
    assert state["recipe"]["nodes"] == {} and state["files"] == {} and not state["history"]["can_undo"]
    assert stored(cid) == {}


def test_a_paste_larger_than_the_limit(client, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 1)
    cid = new_case(client)
    text = "id\ttext\n" + "".join(f"{number}\t{'x' * 100}\n" for number in range(11000))
    message = refused(client.post(f"/api/cases/{cid}/paste", json={"text": text}))
    assert message == "What you pasted is over 1 MB (AUGER_MAX_UPLOAD_MB)."
    assert stored(cid) == {}


def test_paste_into_a_case_that_does_not_exist(client):
    refused(client.post("/api/cases/c_nosuchid/paste", json={"text": CELLS}), 404)
    assert refused(client.post(f"/api/cases/{new_case(client)}/paste", json=["not", "an", "object"])) == "That request cannot be read."
