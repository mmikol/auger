"""POST C/files beyond the tidy case: undo and redo of a drop, files that cannot be read next to
files that can, empty files, the same file twice, hidden sheets, several sheets, awkward names,
the size limit and a window that is out of date."""

from __future__ import annotations

import gzip
import hashlib

import pytest

from app import cases, ingest
from app.case import Seen, seen_rev
from app.config import settings
from app.errors import UserError
from tests.verification.ingest_api.test_ingest_kit import (
    SAMPLE,
    csv_text,
    drop,
    families,
    new_case,
    plain,
    post_files,
    refused,
    rows_of,
    workbook,
)

LANES = (SAMPLE / "lanes.csv").read_bytes()


def table_names(state: dict) -> list[str]:
    return [node["name"] for node in state["recipe"]["nodes"].values()]


def stored(cid: str) -> list[str]:
    return sorted(path.name for path in (cases.get(cid).dir / "files").iterdir())


def raw_tables(cid: str) -> list[str]:
    found = cases.get(cid).query(
        "SELECT table_name FROM duckdb_tables() WHERE schema_name = 'x' AND starts_with(table_name, 'raw_') ORDER BY 1"
    )[1]
    return [row[0] for row in found]


# ---------------------------------------------------------------- undo and redo


def test_undo_removes_the_tables_of_a_drop_and_redo_brings_them_back(client):
    cid = new_case(client)
    drop(client, cid, "lanes.csv")
    second = drop(client, cid, "dc_daily.csv", "carriers.xlsx")
    assert table_names(second) == ["lanes", "dc_daily", "carriers"]
    case = cases.get(cid)
    before = {nid: rows_of(case, nid) for nid in second["added"]}

    undone = client.post(f"/api/cases/{cid}/undo").json()
    assert undone["label"] == "Added dc_daily.csv, carriers.xlsx"
    assert table_names(undone) == ["lanes"] and list(undone["nodes"]) == list(undone["recipe"]["nodes"])
    assert list(undone["files"]) == ["f1", "f2", "f3"]  # the files stay: they are raw data, not part of the recipe
    assert undone["history"]["redo_label"] == "Added dc_daily.csv, carriers.xlsx"

    redone = client.post(f"/api/cases/{cid}/redo").json()
    assert redone["label"] == "Added dc_daily.csv, carriers.xlsx"
    assert redone["recipe"] == second["recipe"]
    assert {nid: redone["nodes"][nid]["status"] for nid in second["added"]} == {nid: "ok" for nid in second["added"]}
    assert {nid: rows_of(cases.get(cid), nid) for nid in second["added"]} == before

    client.post(f"/api/cases/{cid}/undo")
    emptied = client.post(f"/api/cases/{cid}/undo").json()
    assert emptied["label"] == "Added lanes.csv" and emptied["recipe"]["nodes"] == {} and not emptied["history"]["can_undo"]


def test_tables_added_after_an_undone_drop_get_ids_that_were_never_used(client):
    cid = new_case(client)
    first = drop(client, cid, "lanes.csv")
    client.post(f"/api/cases/{cid}/undo")
    again = drop(client, cid, "lanes.csv")
    assert first["added"] == ["n1"] and again["added"] == ["n2"]
    assert again["recipe"]["nodes"]["n2"]["params"]["file_id"] == "f2"
    assert again["recipe"]["nodes"]["n2"]["steps"][0]["id"] != first["recipe"]["nodes"]["n1"]["steps"][0]["id"]
    assert table_names(again) == ["lanes"]


def test_a_drop_leaves_the_tables_that_were_there_alone(client):
    cid = new_case(client)
    first = drop(client, cid, "lanes.csv")
    second = drop(client, cid, "dc_daily.csv")
    assert second["recipe"]["nodes"]["n1"] == first["recipe"]["nodes"]["n1"]
    assert second["nodes"]["n1"]["hash"] == first["nodes"]["n1"]["hash"]
    assert second["rev"] > first["rev"]


# ---------------------------------------------------------------- files that cannot be read


def test_a_broken_file_next_to_a_good_one(client):
    cid = new_case(client)
    answer = drop(client, cid, ("broken.xlsx", b"PK\x03\x04" + b"this is no workbook" * 40), "lanes.csv")
    assert table_names(answer) == ["lanes"] and answer["nodes"][answer["added"][0]]["rows"] == 21
    assert [failure["name"] for failure in answer["failed"]] == ["broken.xlsx"]
    assert answer["failed"][0]["message"].startswith('"broken.xlsx" could not be opened as a spreadsheet.')
    assert answer["history"]["undo_label"] == "Added lanes.csv"
    assert list(answer["files"]) == ["f2"]  # nothing is kept of a file that was not added
    assert stored(cid) == ["f2_lanes.csv"] and raw_tables(cid) == ["raw_f2_0"]


def test_half_a_workbook_is_reported_and_the_rest_of_the_drop_is_added(client):
    cid = new_case(client)
    whole = (SAMPLE / "carriers.xlsx").read_bytes()
    answer = drop(client, cid, "dc_daily.csv", ("carriers.xlsx", whole[: len(whole) // 2]), "lanes.csv")
    assert table_names(answer) == ["dc_daily", "lanes"]
    assert [failure["name"] for failure in answer["failed"]] == ["carriers.xlsx"]


def test_an_empty_file_is_reported_and_changes_nothing(client):
    cid = new_case(client)
    answer = drop(client, cid, ("empty.csv", b""))
    assert answer["added"] == [] and answer["recipe"]["nodes"] == {} and answer["files"] == {}
    assert answer["failed"] == [{"name": "empty.csv", "message": '"empty.csv" is empty: there are no cells with content in it.'}]
    assert not answer["history"]["can_undo"]
    assert stored(cid) == [] and raw_tables(cid) == []


def test_an_empty_file_next_to_a_good_one(client):
    cid = new_case(client)
    answer = drop(client, cid, ("empty.csv", b""), ("blank lines.csv", b"\n \n\t\n"), ("lanes.csv", LANES))
    assert table_names(answer) == ["lanes"]
    assert [failure["name"] for failure in answer["failed"]] == ["empty.csv", "blank lines.csv"]
    assert all("is empty" in failure["message"] for failure in answer["failed"])


NO_TABLES = [
    ("prompt.pdf", b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\n" + bytes(range(256)) * 8, "is a PDF, not a table"),
    ("photo.png", b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8, "is not a spreadsheet or a text file"),
    ("export.csv.gz", gzip.compress(LANES), "is not a spreadsheet or a text file"),
    ("program.bin", bytes(range(256)) * 40, "is not a spreadsheet or a text file"),
    ("PROMPT.txt", (SAMPLE / "PROMPT.txt").read_bytes(), "is text, not a table"),
    ("slides.pptx", b"PK\x03\x04" + bytes(range(256)) * 8, "could not be opened as a spreadsheet"),
]


@pytest.mark.parametrize("name, content, words", NO_TABLES, ids=[item[0] for item in NO_TABLES])
def test_a_file_that_holds_no_table_is_refused_in_plain_words(client, name, content, words):
    cid = new_case(client)
    answer = drop(client, cid, (name, content), ("lanes.csv", LANES))
    assert table_names(answer) == ["lanes"]
    assert [failure["name"] for failure in answer["failed"]] == [name]
    message = answer["failed"][0]["message"]
    assert message.startswith(f'"{name}" ') and words in message
    assert stored(cid) == ["f2_lanes.csv"] and raw_tables(cid) == ["raw_f2_0"]


def test_when_every_file_fails_the_answer_still_is_the_state(client):
    cid = new_case(client)
    drop(client, cid, "lanes.csv")
    answer = drop(client, cid, ("a.pdf", b"%PDF-1.4 ..."), ("b.csv", b""))
    assert answer["added"] == [] and len(answer["failed"]) == 2
    assert table_names(answer) == ["lanes"] and answer["history"]["undo_label"] == "Added lanes.csv"
    assert [entry["label"] for entry in cases.get(cid).log()] == ["Added lanes.csv"]


def test_no_file_at_all_is_refused(client):
    cid = new_case(client)
    assert refused(client.post(f"/api/cases/{cid}/files")) == "There is no file to add."
    assert refused(client.post(f"/api/cases/{cid}/files", data={"files": "not a file"})) == "That request cannot be read."


def test_a_case_that_does_not_exist(client):
    refused(post_files(client, "c_nosuchid", "lanes.csv"), 404)


def test_a_file_larger_than_the_limit_is_reported_with_the_limit(client, monkeypatch):
    monkeypatch.setattr(settings, "MAX_UPLOAD_MB", 1)
    cid = new_case(client)
    big = csv_text([["id", "text"]] + [[number, "x" * 100] for number in range(12000)])
    assert len(big) > 1024 * 1024
    answer = drop(client, cid, ("big.csv", big), ("lanes.csv", LANES))
    assert table_names(answer) == ["lanes"]
    assert answer["failed"] == [
        {
            "name": "big.csv",
            "message": '"big.csv" is over 1 MB (AUGER_MAX_UPLOAD_MB).',
        }
    ]
    assert stored(cid) == ["f1_lanes.csv"]  # nothing of the large file is left behind


# ---------------------------------------------------------------- the same file again


def test_the_same_file_twice_in_one_drop_gives_two_tables(client):
    cid = new_case(client)
    answer = drop(client, cid, "lanes.csv", "lanes.csv")
    assert answer["failed"] == [] and table_names(answer) == ["lanes", "lanes_2"]
    assert answer["history"]["undo_label"] == "Added lanes.csv"
    first, second = answer["added"]
    case = cases.get(cid)
    assert rows_of(case, first) == rows_of(case, second) and len(rows_of(case, first)) == 21
    assert [answer["recipe"]["nodes"][nid]["params"]["file_id"] for nid in answer["added"]] == ["f1", "f2"]
    assert answer["files"]["f1"]["sha256"] == answer["files"]["f2"]["sha256"] == hashlib.sha256(LANES).hexdigest()
    assert stored(cid) == ["f1_lanes.csv", "f2_lanes.csv"]


def test_the_same_file_dropped_again_later_is_a_new_table_never_an_error(client):
    cid = new_case(client)
    drop(client, cid, "lanes.csv")
    drop(client, cid, "lanes.csv")
    third = drop(client, cid, ("LANES.CSV", LANES))
    assert third["failed"] == [] and table_names(third) == ["lanes", "lanes_2", "LANES_3"]
    assert len({third["nodes"][nid]["hash"] for nid in third["nodes"]}) == 3  # each reads its own copy
    assert all(third["nodes"][nid]["rows"] == 21 for nid in third["nodes"])


# ---------------------------------------------------------------- workbooks


def test_a_hidden_sheet_is_skipped_and_mentioned(client):
    cid = new_case(client)
    book = workbook(
        {"Carriers": [["code", "name"], ["KES", "Kestrel"], ["SUM", "Summit"]], "Notes": [["key", "value"], ["a", 1], ["b", 2]]},
        hidden=("Notes",),
    )
    answer = drop(client, cid, ("carriers.xlsx", book))
    assert table_names(answer) == ["carriers"]
    assert answer["notes"] == [
        "carriers.xlsx: hidden sheet skipped: Notes"
    ]
    sheets = answer["files"]["f1"]["sheets"]
    assert [(sheet["name"], sheet["hidden"], sheet["rows"]) for sheet in sheets] == [("Carriers", False, 3), ("Notes", True, 0)]
    assert raw_tables(cid) == ["raw_f1_0"]


def test_a_workbook_with_several_tables_names_each_after_the_file_and_its_sheet(client):
    cid = new_case(client)
    book = workbook(
        {
            "Sales": [["region", "units"], ["North", 10], ["South", 20]],
            "Costs": [["region", "cost"], ["North", 1.5], ["South", 2.25]],
            "Empty": [],
        }
    )
    answer = drop(client, cid, ("book.xlsx", book))
    assert table_names(answer) == ["book Sales", "book Costs"]
    assert [answer["recipe"]["nodes"][nid]["params"]["sheet"] for nid in answer["added"]] == [0, 1]
    case = cases.get(cid)
    assert rows_of(case, answer["added"][0]) == [("North", 10), ("South", 20)]
    assert rows_of(case, answer["added"][1]) == [("North", 1.5), ("South", 2.25)]
    again = drop(client, cid, ("book.xlsx", book))
    assert table_names(again)[2:] == ["book Sales_2", "book Costs_2"]


def test_a_workbook_with_only_hidden_tables_has_them_read(client):
    cid = new_case(client)
    book = workbook({"Cover": [], "Data": [["k", "v"], ["a", 1], ["b", 2]]}, hidden=("Data",))
    answer = drop(client, cid, ("ghost.xlsx", book))
    assert table_names(answer) == ["ghost"] and answer["nodes"][answer["added"][0]]["rows"] == 2
    assert "ghost.xlsx: hidden sheets read (no table in the visible ones)" in answer["notes"]


def test_a_sheet_of_sentences_next_to_a_table_is_quoted_not_added(client):
    cid = new_case(client)
    lines = ["Units are cartons of 10 for the Reno site.", "Prices exclude tax and freight charges.", "Source: finance export of 2026-04-02."]
    book = workbook({"Data": [["site", "units"], ["Reno", 5], ["Dallas", 7]], "Read me": [[line] for line in lines]})
    answer = drop(client, cid, ("stock.xlsx", book))
    assert table_names(answer) == ["stock"]
    note = next(note for note in answer["notes"] if "Read me" in note)
    assert note.startswith('stock.xlsx: text sheet "Read me" skipped: ')
    assert all(f'"{line}"' in note for line in lines)
    assert answer["files"]["f1"]["sheets"][0]["footnotes"] == [f"Read me: {line}" for line in lines]


def test_a_one_column_list_of_values_is_a_table_not_text(client):
    cid = new_case(client)
    answer = drop(client, cid, ("sites.csv", "site\nReno NV\nDallas TX\nMemphis TN\nColumbus OH\n"))
    assert table_names(answer) == ["sites"] and answer["failed"] == []
    assert rows_of(cases.get(cid), answer["added"][0]) == [("Reno NV",), ("Dallas TX",), ("Memphis TN",), ("Columbus OH",)]


# ---------------------------------------------------------------- names


NAMES = [
    ("C:\\Users\\me\\Desktop\\Q1 report (final).csv", "Q1 report (final).csv", "Q1 report (final)", "Q1_report_(final).csv"),
    ("/home/me/données été.csv", "données été.csv", "données été", "données_été.csv"),
    ("select.csv", "select.csv", "select", "select.csv"),
    ("it's \"quoted\".csv", "it's \"quoted\".csv", "it's \"quoted\"", "it_s_quoted_.csv"),
    ("__private.csv", "__private.csv", "private", "private.csv"),
    ("in progress.tmp", "in progress.tmp", "in progress", "in_progress.tmp_"),
    ("日本語.csv", "日本語.csv", "日本語", "日本語.csv"),
    ("x" * 90 + ".csv", "x" * 90 + ".csv", "x" * 60, "x" * 90 + ".csv"),
]


@pytest.mark.parametrize("sent, shown, table, kept", NAMES, ids=[item[2][:20] for item in NAMES])
def test_awkward_file_names(client, sent, shown, table, kept):
    cid = new_case(client)
    answer = drop(client, cid, (sent, "a,b\n1,x\n2,y\n"))
    assert answer["failed"] == [] and table_names(answer) == [table]
    assert answer["files"]["f1"]["name"] == shown
    assert stored(cid) == [f"f1_{kept}"]
    assert answer["history"]["undo_label"] == f"Added {shown}"
    assert rows_of(cases.get(cid), answer["added"][0]) == [(1, "x"), (2, "y")]
    # the table can be read under its name by a query, whatever the name holds
    made = client.post(f"/api/cases/{cid}/nodes", json={"kind": "sql", "inputs": [], "params": {"sql": f'select * from "{table.replace(chr(34), chr(34) * 2)}"'}})
    assert made.status_code == 200, made.text[:300]
    assert made.json()["nodes"][made.json()["id"]]["rows"] == 2


def test_awkward_column_names(client):
    cid = new_case(client)
    header = ["select", "from", 'my "col"', "__hidden", "Select", "", "naïve café", "a,b", "  two   spaces  ", "it's"]
    answer = drop(client, cid, ("odd.csv", csv_text([header, list("abcdefghij"), list("klmnopqrst")])))
    nid = answer["added"][0]
    assert list(families(answer, nid)) == [
        "select", "from", 'my "col"', "hidden", "Select_2", "Column F", "naïve café", "a,b", "two spaces", "it's",
    ]  # fmt: skip
    assert rows_of(cases.get(cid), nid) == [tuple("abcdefghij"), tuple("klmnopqrst")]


def test_a_long_list_of_files_is_named_in_the_undo_label(client):
    cid = new_case(client)
    files = [(f"t{number}.csv", "a,b\n1,2\n") for number in range(1, 7)]
    answer = drop(client, cid, *files)
    assert len(answer["added"]) == 6
    assert answer["history"]["undo_label"] == "Added t1.csv, t2.csv, t3.csv, t4.csv and 2 more"


# ---------------------------------------------------------------- what is done unasked, on files made for it


def test_ids_with_leading_zeros_stay_text(client):
    cid = new_case(client)
    rows = [["zip", "account", "name", "qty"], ["02134", "000123", "Ann", "3"], ["00501", "004567", "Bob", "5"], ["10001", "012345", "Cy", "7"]]
    answer = drop(client, cid, ("people.csv", csv_text(rows)))
    nid = answer["added"][0]
    assert families(answer, nid) == {"zip": "text", "account": "text", "name": "text", "qty": "int"}
    assert rows_of(cases.get(cid), nid) == [("02134", "000123", "Ann", 3), ("00501", "004567", "Bob", 5), ("10001", "012345", "Cy", 7)]
    types = answer["recipe"]["nodes"][nid]["steps"][0]["params"]["columns"]
    assert types["zip"] == {"to": "text", "id": True} and types["account"] == {"to": "text", "id": True}


def test_spaces_are_tidied_by_a_visible_step_that_can_be_switched_off(client):
    cid = new_case(client)
    rows = [["site", "carrier", "units"], ["Reno ", "Kestrel  Logistics", "5"], [" Dallas", "Summit", "7"], ["Reno", "Summit ", "9"]]
    answer = drop(client, cid, ("s.csv", csv_text(rows)))
    nid = answer["added"][0]
    steps = answer["recipe"]["nodes"][nid]["steps"]
    assert [(step["op"], step["auto"]) for step in steps] == [("set_types", True), ("text", True)]
    assert steps[1]["params"] == {"cols": ["site", "carrier"], "fn": "clean"}
    assert rows_of(cases.get(cid), nid) == [("Reno", "Kestrel Logistics", 5), ("Dallas", "Summit", 7), ("Reno", "Summit", 9)]
    off = client.patch(f"/api/cases/{cid}/nodes/{nid}/steps/{steps[1]['id']}", json={"enabled": False})
    assert off.status_code == 200
    assert rows_of(cases.get(cid), nid)[0] == ("Reno ", "Kestrel  Logistics", 5)  # the file's own text is still there


def test_a_totals_row_is_removed_only_when_label_and_sums_agree(client):
    cid = new_case(client)
    body = [["North", "10", "1.5"], ["South", "20", "2.5"], ["East", "30", "3.0"]]
    agree = csv_text([["region", "units", "cost"], *body, ["Total", "60", "7.0"]])
    differ = csv_text([["region", "units", "cost"], *body, ["Total", "999", "123"]])
    answer = drop(client, cid, ("agree.csv", agree), ("differ.csv", differ))
    first, second = answer["added"]
    steps = answer["recipe"]["nodes"][first]["steps"]
    assert (steps[0]["op"], steps[0]["params"], steps[0]["auto"]) == ("delete_rows", {"rids": ["5"]}, True)
    assert "agree.csv: totals row 5 (Total) removed" in answer["notes"]
    case = cases.get(cid)
    assert rows_of(case, first) == [("North", 10, 1.5), ("South", 20, 2.5), ("East", 30, 3.0)]
    assert [step["op"] for step in answer["recipe"]["nodes"][second]["steps"]] == ["set_types"]
    assert rows_of(case, second)[-1] == ("Total", 999, 123.0)  # not confirmed by the sums: left for the user to decide


def test_a_file_with_only_a_header_row_is_an_empty_table(client):
    cid = new_case(client)
    answer = drop(client, cid, ("header only.csv", "order_id,units,ship_date\n"))
    nid = answer["added"][0]
    assert answer["nodes"][nid]["status"] == "ok" and answer["nodes"][nid]["rows"] == 0
    assert list(families(answer, nid)) == ["order_id", "units", "ship_date"]


def test_a_one_row_table(client):
    cid = new_case(client)
    answer = drop(client, cid, ("one.csv", "order_id,units,ship_date\nA-1,5,2026-03-09\n"))
    nid = answer["added"][0]
    assert answer["nodes"][nid]["rows"] == 1
    assert families(answer, nid) == {"order_id": "text", "units": "int", "ship_date": "date"}


# ---------------------------------------------------------------- a window that is out of date


def test_a_drop_from_a_window_that_is_out_of_date_adds_nothing(client):
    cid = new_case(client)
    first = drop(client, cid, "lanes.csv")
    drop(client, cid, "dc_daily.csv")
    late = post_files(client, cid, "carriers.xlsx", headers={"X-Rev": str(first["rev"])})
    assert late.status_code == 409 and late.json()["error"]["code"] == "stale"
    state = client.get(f"/api/cases/{cid}/state").json()
    assert table_names(state) == ["lanes", "dc_daily"] and list(state["files"]) == ["f1", "f2"]
    assert stored(cid) == ["f1_lanes.csv", "f2_dc_daily.csv"]
    current = post_files(client, cid, "carriers.xlsx", headers={"X-Rev": str(state["rev"])})
    assert current.status_code == 200 and table_names(current.json()) == ["lanes", "dc_daily", "carriers"]


def test_a_drop_refused_at_the_moment_it_saves_leaves_no_file_behind(case):
    """The case moved on between the request's arrival and its first write (two windows at once)."""
    token = seen_rev.set(Seen(case.id, case.rev - 1))
    try:
        with pytest.raises(UserError) as refusal:
            ingest.add_files(case, [("lanes.csv", open(SAMPLE / "lanes.csv", "rb"))])
    finally:
        seen_rev.reset(token)
    assert refusal.value.code == "stale" and plain(refusal.value.message)
    assert list((case.dir / "files").iterdir()) == [] and case.files == {} and case.recipe["nodes"] == {}


# ---------------------------------------------------------------- when something inside goes wrong


def test_a_file_the_reader_chokes_on_is_reported_and_the_others_are_added(client, monkeypatch):
    real = ingest.readers.load_file

    def chokes(cur, path, name, *args, **kwargs):
        if name == "odd.csv":
            raise RuntimeError("an error nobody thought of")
        return real(cur, path, name, *args, **kwargs)

    monkeypatch.setattr(ingest.readers, "load_file", chokes)
    cid = new_case(client)
    answer = drop(client, cid, ("odd.csv", "a,b\n1,2\n"), ("lanes.csv", LANES))
    assert table_names(answer) == ["lanes"]
    assert answer["failed"] == [
        {"name": "odd.csv", "message": '"odd.csv" could not be read. Open it, save it again as .xlsx or .csv and add that file.'}
    ]
    assert stored(cid) == ["f2_lanes.csv"] and raw_tables(cid) == ["raw_f2_0"] and list(answer["files"]) == ["f2"]


def test_a_table_that_cannot_be_built_is_reported_and_leaves_nothing_behind(client, monkeypatch):
    from app import engine
    from app.errors import UserError as Refusal

    real = engine.check_node

    def refuses(case, recipe, nid):
        if recipe["nodes"][nid]["name"] == "bad":
            raise Refusal('The table "bad" cannot be read.')
        return real(case, recipe, nid)

    monkeypatch.setattr(ingest.engine, "check_node", refuses)
    cid = new_case(client)
    answer = drop(client, cid, ("bad.csv", "a,b\n1,2\n"), ("lanes.csv", LANES), ("dc_daily.csv", (SAMPLE / "dc_daily.csv").read_bytes()))
    assert table_names(answer) == ["lanes", "dc_daily"] and answer["added"] == ["n1", "n2"]
    assert answer["failed"] == [{"name": "bad.csv", "message": 'The table "bad" cannot be read.'}]
    assert answer["history"]["undo_label"] == "Added lanes.csv, dc_daily.csv"  # only what was added
    assert list(answer["files"]) == ["f2", "f3"] and stored(cid) == ["f2_lanes.csv", "f3_dc_daily.csv"]
    assert raw_tables(cid) == ["raw_f2_0", "raw_f3_0"]

    alone = drop(client, cid, ("bad.csv", "a,b\n1,2\n"))
    assert alone["added"] == [] and len(alone["failed"]) == 1
    assert alone["history"]["undo_label"] == "Added lanes.csv, dc_daily.csv" and alone["recipe"] == answer["recipe"]


def test_an_automatic_step_that_does_not_work_is_left_out_and_mentioned(client, monkeypatch):
    real = ingest.infer.infer_types

    def confused(cur, source, columns, **more):
        found = real(cur, source, columns, **more)
        found["tidy"] = ["no such column"]
        return found

    monkeypatch.setattr(ingest.infer, "infer_types", confused)
    cid = new_case(client)
    answer = drop(client, cid, "lanes.csv")
    nid = answer["added"][0]
    assert [(step["op"], step["auto"]) for step in answer["recipe"]["nodes"][nid]["steps"]] == [("set_types", True)]
    assert answer["nodes"][nid]["status"] == "ok" and answer["nodes"][nid]["rows"] == 21
    note = next(note for note in answer["notes"] if "left out" in note)
    assert note.startswith('lanes.csv: step "') and note.endswith('" left out (fails here)')


def test_when_the_types_cannot_be_worked_out_the_table_arrives_as_text(client, monkeypatch):
    def breaks(cur, source, columns):
        raise RuntimeError("no idea")

    monkeypatch.setattr(ingest.infer, "infer_types", breaks)
    cid = new_case(client)
    answer = drop(client, cid, "dc_daily.csv")
    nid = answer["added"][0]
    assert set(families(answer, nid).values()) == {"text"} and answer["nodes"][nid]["rows"] == 224
    assert [(step["op"], step["auto"]) for step in answer["recipe"]["nodes"][nid]["steps"]] == [("delete_rows", True)]
    assert "dc_daily.csv: all columns text, types not read" in answer["notes"]


def test_a_query_that_was_waiting_for_a_table_of_that_name_reads_the_new_one(client):
    cid = new_case(client)
    drop(client, cid, "lanes.csv")
    made = client.post(f"/api/cases/{cid}/nodes", json={"kind": "sql", "inputs": [], "params": {"sql": "select count(*) as n from lanes"}}).json()
    query = made["id"]
    renamed = client.patch(f"/api/cases/{cid}/nodes/n1", json={"name": "old lanes"}).json()
    assert renamed["nodes"][query]["status"] != "ok"
    again = drop(client, cid, "lanes.csv")
    new = again["added"][0]
    assert again["recipe"]["nodes"][new]["name"] == "lanes"
    assert again["recipe"]["nodes"][query]["inputs"] == [new]
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    assert state["nodes"][query]["status"] == "ok"
    assert rows_of(cases.get(cid), query) == [(21,)]


def test_a_list_of_names_of_several_words_is_a_table_and_sentences_are_text(client):
    cid = new_case(client)
    addresses = "address\n12 Main Street Springfield IL\n500 Oak Avenue Dallas TX\n77 Pine Road Memphis TN\n9 Elm Court Reno NV\n"
    notes = "Kestrel was added as the overflow carrier for Reno.\nTargets are measured on delivered shipments only.\nLocal couriers are paid per stop.\n"
    answer = drop(client, cid, ("addresses.csv", addresses), ("notes.txt", notes))
    assert table_names(answer) == ["addresses"] and answer["nodes"][answer["added"][0]]["rows"] == 4
    assert answer["failed"] == [
        {
            "name": "notes.txt",
            "message": '"notes.txt" is text, not a table, so there was nothing to add. '
            "If it is a list of values after all, give it a second column (a number per row will do) and add it again.",
        }
    ]


def test_a_point_that_separates_thousands_is_read_so_and_the_drop_says_it(client):
    """In a German export a column of whole thousands ("1.000") was read with a decimal point, as 1:
    a factor of a thousand lost in every such column. The rest of the table settles it now."""
    cid = new_case(client)
    german = "Stadt;Umsatz;Menge;Kurs\nKöln;1.234,56;1.000;1.25\nMünchen;987,10;2.500;0.5\nZürich;10.000,00;300;12.75\n"
    answer = drop(client, cid, ("umsatz.csv", german.encode("cp1252")))
    nid = answer["added"][0]
    assert families(answer, nid) == {"Stadt": "text", "Umsatz": "decimal", "Menge": "int", "Kurs": "decimal"}
    assert rows_of(cases.get(cid), nid, "Umsatz", "Menge", "Kurs") == [(1234.56, 1000, 1.25), (987.1, 2500, 0.5), (10000.0, 300, 12.75)]
    assert [note for note in answer["notes"] if "Menge" in note] == [
        'umsatz.csv: Menge: the point is read as a thousands separator ("1.000" is 1000): Umsatz writes decimals '
        "with a comma."
    ]  # Kurs has no cell that could be thousands: nothing is said about it
    assert not any("Kurs" in note for note in answer["notes"])

    bare = drop(client, cid, ("menge.csv", "Stadt;Menge\nKöln;1.000\nBonn;2.500\nUlm;300\n".encode()))
    assert rows_of(cases.get(cid), bare["added"][0], "Menge") == [(1000,), (2500,), (300,)]  # semicolons alone say it too
    assert [note for note in bare["notes"] if "Menge" in note] == [
        'menge.csv: Menge: the point is read as a thousands separator ("1.000" is 1000): the file is separated by '
        "semicolons."
    ]

    american = "city,sales,units\nReno,\"1,234.56\",1.000\nDallas,987.10,2.500\n"
    quiet = drop(client, cid, ("sales.csv", american))
    assert rows_of(cases.get(cid), quiet["added"][0], "sales", "units") == [(1234.56, 1.0), (987.1, 2.5)]  # three decimals stay
    assert quiet["notes"] == []


def test_the_layout_dialog_keeps_the_reading_of_the_drop(client):
    """Changing the import settings makes the automatic steps again: with the file's delimiter, as the drop did."""
    cid = new_case(client)
    answer = drop(client, cid, ("menge.csv", "Bericht;\nStadt;Menge\nKöln;1.000\nBonn;2.500\nUlm;300\n".encode()))
    nid = answer["added"][0]
    response = client.post(f"/api/cases/{cid}/nodes/{nid}/layout", json={"first_row": 4})
    assert response.status_code == 200, response.text[:300]
    assert rows_of(cases.get(cid), nid, "Menge") == [(2500,), (300,)]
    assert any("thousands separator" in note for note in response.json()["notes"])


def test_the_end_of_file_mark_of_an_old_export_is_no_row(client):
    """One invisible character (Ctrl-Z) after the last line made a row of its own and turned the first column into text."""
    cid = new_case(client)
    answer = drop(client, cid, ("old.csv", b"a,b\r\n1,2\r\n3,4\r\n\x1a"))
    nid = answer["added"][0]
    assert answer["failed"] == [] and answer["notes"] == []
    assert families(answer, nid) == {"a": "int", "b": "int"} and rows_of(cases.get(cid), nid, "a", "b") == [(1, 2), (3, 4)]


def test_what_a_cut_off_upload_left_is_cleared_away_by_the_next_drop(client):
    import os
    import time

    cid = new_case(client)
    folder = cases.get(cid).dir / "files"
    old, fresh = folder / ".incoming-old.tmp", folder / ".incoming-fresh.tmp"
    old.write_bytes(b"half a file")
    fresh.write_bytes(b"another upload, still on its way")
    os.utime(old, (time.time() - 7200, time.time() - 7200))
    answer = drop(client, cid, "lanes.csv")
    assert table_names(answer) == ["lanes"]
    assert stored(cid) == [".incoming-fresh.tmp", "f1_lanes.csv"]


def test_a_file_that_cannot_be_saved_is_reported_and_the_others_are_added(case):
    class Broken:
        def read(self, size: int) -> bytes:
            raise OSError(28, "No space left on device")

    answer = ingest.add_files(case, [("big.csv", Broken()), ("lanes.csv", open(SAMPLE / "lanes.csv", "rb"))])
    assert answer["failed"] == [{"name": "big.csv", "message": '"big.csv" could not be saved on this computer. The disk may be full.'}]
    assert [node["name"] for node in case.recipe["nodes"].values()] == ["lanes"]
    assert sorted(path.name for path in (case.dir / "files").iterdir()) == ["f1_lanes.csv"]


def test_a_name_with_accents_written_as_two_characters_becomes_one_that_can_be_typed(client):
    import unicodedata

    cid = new_case(client)
    as_a_mac_writes_it = unicodedata.normalize("NFD", "données été.csv")
    assert as_a_mac_writes_it != "données été.csv"
    answer = drop(client, cid, (as_a_mac_writes_it, "a,b\n1,2\n"))
    assert table_names(answer) == ["données été"] and answer["files"]["f1"]["name"] == "données été.csv"
    made = client.post(f"/api/cases/{cid}/nodes", json={"kind": "sql", "inputs": [], "params": {"sql": 'select * from "données été"'}})
    assert made.status_code == 200, made.text[:300]
