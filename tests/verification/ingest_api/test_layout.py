"""POST C/nodes/{nid}/layout (SPEC 14): another sheet, header row, first row or last row for a
table read from a file. The column names are read again, the automatic steps are made again, the
steps the user added or edited stay, and what uses renamed columns follows - in one undoable step."""

from __future__ import annotations

import pytest

from app import cases
from tests.helpers import add_table
from tests.verification.ingest_api.test_ingest_kit import (
    csv_text,
    drop,
    families,
    layout,
    new_case,
    refused,
    rows_of,
    workbook,
)

STOCK = [
    ["Weekly stock report", None, None, None],
    ["place", "item", "qty", "price"],
    ["site", "sku", "units", "cost"],
    ["Reno", "00123", 5, "$1,200.50"],
    ["Dallas", "00456", 7, "$80.00"],
    ["Memphis", "00789", 9, "$15.25"],
    ["Reno", "00999", 1, "$2.00"],
]
STOCK_ROWS = [("Reno", "00123", 5, 1200.5), ("Dallas", "00456", 7, 80.0), ("Memphis", "00789", 9, 15.25), ("Reno", "00999", 1, 2.0)]
LABEL = "stock: Changed the import settings"


def stock_case(client) -> tuple[str, dict]:
    cid = new_case(client)
    return cid, drop(client, cid, ("stock.xlsx", workbook({"Stock": STOCK})))


def steps_of(state: dict, nid: str) -> list[tuple[str, bool]]:
    return [(step["op"], step["auto"]) for step in state["recipe"]["nodes"][nid]["steps"]]


def post(client, cid: str, path: str, body: dict) -> dict:
    response = client.post(f"/api/cases/{cid}/{path}", json=body)
    assert response.status_code == 200, response.text[:300]
    return response.json()


# ---------------------------------------------------------------- the header row


def test_the_reader_takes_two_rows_of_names_and_the_user_picks_one(client):
    cid, dropped = stock_case(client)
    guessed = dropped["recipe"]["nodes"]["n1"]
    assert guessed["params"]["header_row"] == 2 and guessed["params"]["first_row"] == 4
    assert guessed["params"]["columns"] == ["place - site", "item - sku", "qty - units", "price - cost"]

    changed = layout(client, cid, "n1", header_row=3)
    node = changed["recipe"]["nodes"]["n1"]
    assert node["params"] == {
        "file_id": "f1", "sheet": 0, "header_row": 3, "first_row": 4, "last_row": None, "columns": ["site", "sku", "units", "cost"],
    }  # fmt: skip
    assert families(changed, "n1") == {"site": "text", "sku": "text", "units": "int", "cost": "decimal"}
    assert rows_of(cases.get(cid), "n1") == STOCK_ROWS
    assert steps_of(changed, "n1") == [("set_types", True)]
    assert node["steps"][0]["params"] == {
        # every cost cell writes "$": one currency, so the spec names it (SPEC 30, G13)
        "columns": {"sku": {"to": "text", "id": True}, "units": {"to": "int"}, "cost": {"to": "decimal", "clean": True, "currency": "$"}}
    }
    assert node["steps"][0]["id"] != guessed["steps"][0]["id"]  # made again, not edited
    assert changed["history"]["undo_label"] == LABEL and changed["notes"] == []


def test_a_change_of_layout_is_one_undoable_step(client):
    cid, dropped = stock_case(client)
    changed = layout(client, cid, "n1", header_row=3)
    undone = client.post(f"/api/cases/{cid}/undo").json()
    assert undone["label"] == LABEL
    assert undone["recipe"]["nodes"] == dropped["recipe"]["nodes"]
    assert undone["nodes"]["n1"]["hash"] == dropped["nodes"]["n1"]["hash"]
    redone = client.post(f"/api/cases/{cid}/redo").json()
    assert redone["recipe"]["nodes"] == changed["recipe"]["nodes"]
    assert rows_of(cases.get(cid), "n1") == STOCK_ROWS
    assert [entry["label"] for entry in cases.get(cid).log()] == ["Added stock.xlsx", LABEL, f"Undid: {LABEL}", f"Redid: {LABEL}"]


def test_going_back_to_the_row_the_reader_found_brings_its_names_and_rows_back(client):
    cid, dropped = stock_case(client)
    layout(client, cid, "n1", header_row=3)
    back = layout(client, cid, "n1", header_row=2)
    assert back["recipe"]["nodes"]["n1"]["params"] == dropped["recipe"]["nodes"]["n1"]["params"]  # the names take two rows: data from row 4
    assert back["nodes"]["n1"]["hash"] != ""
    assert rows_of(cases.get(cid), "n1") == STOCK_ROWS


def test_the_header_row_of_the_practice_carriers(client):
    cid = new_case(client)
    dropped = drop(client, cid, "carriers.xlsx")
    original = rows_of(cases.get(cid), "n1")
    moved = layout(client, cid, "n1", header_row=5)
    params = moved["recipe"]["nodes"]["n1"]["params"]
    assert (params["header_row"], params["first_row"]) == (5, 6)
    assert params["columns"] == ["KES", "Kestrel Logistics", "Spot / overflow", "0.93", "12.5"]  # the cells of row 5
    assert moved["nodes"]["n1"]["rows"] == 3
    back = layout(client, cid, "n1", header_row=4)
    assert back["recipe"]["nodes"]["n1"]["params"] == dropped["recipe"]["nodes"]["n1"]["params"]
    assert rows_of(cases.get(cid), "n1") == original
    assert steps_of(back, "n1") == [("set_types", True)]


def test_no_header_row_names_the_columns_by_their_letters(client):
    cid, _ = stock_case(client)
    plain_rows = layout(client, cid, "n1", header_row=None)
    node = plain_rows["recipe"]["nodes"]["n1"]
    assert node["params"]["header_row"] is None and node["params"]["first_row"] == 2  # the rows of names are data now
    assert node["params"]["columns"] == ["Column A", "Column B", "Column C", "Column D"]
    table = rows_of(cases.get(cid), "n1")
    assert table[0] == ("place", "item", "qty", "price") and table[1] == ("site", "sku", "units", "cost") and len(table) == 6
    assert set(families(plain_rows, "n1").values()) == {"text"}
    assert any("Column C stays text" in note for note in plain_rows["notes"])


def test_a_cell_without_a_name_gets_the_letter_its_column_has_in_the_file(client):
    cid = new_case(client)
    rows = [["site", None, None, "units", None], ["Reno", None, None, 5, "ok"], ["Dallas", None, None, 7, None], ["Memphis", None, None, 9, "late"]]
    dropped = drop(client, cid, ("gaps.xlsx", workbook({"Data": rows})))
    assert dropped["recipe"]["nodes"]["n1"]["params"]["columns"] == ["site", "units", "Column E"]  # what the reader does
    lower = layout(client, cid, "n1", header_row=3)
    assert lower["recipe"]["nodes"]["n1"]["params"]["columns"] == ["Dallas", "7", "Column E"]  # columns B and C are empty in the file
    assert lower["recipe"]["nodes"]["n1"]["params"]["first_row"] == 4
    assert rows_of(cases.get(cid), "n1") == [("Memphis", 9, "late")]
    none = layout(client, cid, "n1", header_row=None)
    assert none["recipe"]["nodes"]["n1"]["params"]["columns"] == ["Column A", "Column D", "Column E"]


# ---------------------------------------------------------------- the first and the last row


def test_first_and_last_row_and_the_totals_row(client):
    cid = new_case(client)
    dropped = drop(client, cid, "dc_daily.csv")
    assert steps_of(dropped, "n1") == [("delete_rows", True), ("set_types", True)]
    columns = dropped["recipe"]["nodes"]["n1"]["params"]["columns"]

    cut = layout(client, cid, "n1", last_row=100)
    assert cut["nodes"]["n1"]["rows"] == 99 and cut["recipe"]["nodes"]["n1"]["params"]["last_row"] == 100
    assert steps_of(cut, "n1") == [("set_types", True)]  # the totals row is not among the rows any more
    assert cut["recipe"]["nodes"]["n1"]["params"]["columns"] == columns

    whole = layout(client, cid, "n1", last_row=None)
    assert whole["nodes"]["n1"]["rows"] == 224 and steps_of(whole, "n1") == [("delete_rows", True), ("set_types", True)]
    assert "dc_daily: totals row 226 (TOTAL) removed" in whole["notes"]

    later = layout(client, cid, "n1", first_row=10, last_row=226)
    assert later["nodes"]["n1"]["rows"] == 216
    assert later["recipe"]["nodes"]["n1"]["params"]["header_row"] == 1
    assert rows_of(cases.get(cid), "n1")[0][0] == "Reno NV"


def test_when_only_the_rows_change_the_columns_keep_the_names_the_user_gave_them(client):
    cid = new_case(client)
    dropped = drop(client, cid, "lanes.csv")
    params = {**dropped["recipe"]["nodes"]["n1"]["params"], "columns": ["from", "to", "days", "rate"]}
    renamed = client.patch(f"/api/cases/{cid}/nodes/n1", json={"params": params})
    assert renamed.status_code == 200
    cut = layout(client, cid, "n1", last_row=10)
    assert cut["recipe"]["nodes"]["n1"]["params"]["columns"] == ["from", "to", "days", "rate"]
    assert families(cut, "n1") == {"from": "text", "to": "text", "days": "int", "rate": "decimal"}
    assert cut["nodes"]["n1"]["rows"] == 9


# ---------------------------------------------------------------- the user's own steps


def test_steps_the_user_added_or_edited_stay_and_follow_the_new_names(client):
    cid = new_case(client)
    sites = csv_text([["site", "region"], ["Reno", "West"], ["Dallas", "South"], ["Memphis", "South"]])
    drop(client, cid, ("stock.xlsx", workbook({"Stock": STOCK})), ("sites.csv", sites))
    layout(client, cid, "n1", header_row=3)
    post(client, cid, "nodes/n1/steps", {"op": "filter", "params": {"where": {"col": "units", "op": ">", "value": 1}, "mode": "keep"}})
    post(client, cid, "nodes/n1/steps", {"op": "formula", "params": {"name": "value", "expr": "units * cost"}})
    join = {"kind": "join", "inputs": ["n1", "n2"], "params": {"how": "left", "on": [{"left": "site", "right": "site"}], "match": "exact", "take": None}}
    joined = post(client, cid, "nodes", join)
    jid = joined["id"]
    before = post(client, cid, f"nodes/{jid}/steps", {"op": "sort", "params": {"by": [{"col": "units", "dir": "desc"}]}})
    typed = before["recipe"]["nodes"]["n1"]["steps"][0]
    assert typed["op"] == "set_types" and typed["auto"] is True
    as_number = {**typed["params"]["columns"], "sku": {"to": "int"}}
    edited = client.patch(f"/api/cases/{cid}/nodes/n1/steps/{typed['id']}", json={"params": {"columns": as_number}}).json()
    assert steps_of(edited, "n1") == [("set_types", False), ("filter", False), ("formula", False)]  # an edited step is the user's
    assert rows_of(cases.get(cid), jid)[0] == ("Memphis", 789, 9, 15.25, 137.25, "South")

    changed = layout(client, cid, "n1", header_row=2)
    node = changed["recipe"]["nodes"]["n1"]
    assert steps_of(changed, "n1") == [("set_types", True), ("set_types", False), ("filter", False), ("formula", False)]
    fresh, kept, keep_rows, formula = node["steps"]
    assert fresh["params"]["columns"]["item - sku"] == {"to": "text", "id": True}
    assert kept["id"] == typed["id"] and kept["params"]["columns"]["item - sku"] == {"to": "int"}  # the user's choice still wins
    assert set(kept["params"]["columns"]) == {"item - sku", "qty - units", "price - cost"}
    assert keep_rows["params"]["where"] == {"col": "qty - units", "op": ">", "value": 1}
    assert formula["params"] == {"name": "value", "expr": "units * cost"}  # typed by hand: never rewritten ...
    status = changed["nodes"]["n1"]
    assert status["status"] == "error" and status["error"]["step_id"] == formula["id"]
    assert status["error"]["message"] == (
        'There is no column called "units" any more: it was renamed to "qty - units". Use that instead.'
    )  # ... but it says what to write
    joined_now = changed["recipe"]["nodes"][jid]
    assert joined_now["params"]["on"] == [{"left": "place - site", "right": "site"}]
    assert joined_now["steps"][0]["params"] == {"by": [{"col": "qty - units", "dir": "desc"}]}
    assert changed["nodes"][jid]["status"] == "ok"
    assert rows_of(cases.get(cid), jid)[0] == ("Memphis", 789, 9, 15.25, "South")

    undone = client.post(f"/api/cases/{cid}/undo").json()
    assert undone["recipe"]["nodes"] == edited["recipe"]["nodes"]


def test_rows_deleted_by_hand_stay_deleted(client):
    """Rows the user deletes join the delete_rows step in front of them (app.steps) - also the
    automatic one that removes the totals row, which is the user's step from then on. Making the
    automatic steps again leaves it alone and adds no second deletion of the totals row."""
    cid = new_case(client)
    body = [["North", "10", "1.5"], ["South", "20", "2.5"], ["East", "30", "3.0"], ["West", "40", "4.0"]]
    dropped = drop(client, cid, ("t.csv", csv_text([["region", "units", "cost"], *body, ["Total", "100", "11.0"]])))
    assert steps_of(dropped, "n1") == [("delete_rows", True), ("set_types", True)]
    typed = dropped["recipe"]["nodes"]["n1"]["steps"][1]["id"]
    assert client.delete(f"/api/cases/{cid}/nodes/n1/steps/{typed}").status_code == 200
    by_hand = post(client, cid, "nodes/n1/delete-rows", {"rids": ["3"]})
    assert [step["params"] for step in by_hand["recipe"]["nodes"]["n1"]["steps"]] == [{"rids": ["6", "3"]}]
    assert steps_of(by_hand, "n1") == [("delete_rows", False)]  # no longer something done automatically
    kept = by_hand["recipe"]["nodes"]["n1"]["steps"][0]

    cut = layout(client, cid, "n1", last_row=5)  # the totals row is outside the rows now
    assert steps_of(cut, "n1") == [("set_types", True), ("delete_rows", False)]
    assert cut["recipe"]["nodes"]["n1"]["steps"][1] == kept
    assert rows_of(cases.get(cid), "n1") == [("North", 10, 1.5), ("East", 30, 3.0), ("West", 40, 4.0)]

    whole = layout(client, cid, "n1", last_row=None)
    assert steps_of(whole, "n1") == [("set_types", True), ("delete_rows", False)]  # the user's step still removes the totals row
    assert whole["recipe"]["nodes"]["n1"]["steps"][1] == kept
    assert rows_of(cases.get(cid), "n1") == [("North", 10, 1.5), ("East", 30, 3.0), ("West", 40, 4.0)]

    off = client.patch(f"/api/cases/{cid}/nodes/n1/steps/{kept['id']}", json={"enabled": False})
    assert off.status_code == 200
    again = layout(client, cid, "n1", last_row=5)
    again = layout(client, cid, "n1", last_row=None)  # switched off by the user: the layout does not delete behind their back
    assert steps_of(again, "n1") == [("set_types", True), ("delete_rows", False)]
    assert rows_of(cases.get(cid), "n1")[-1] == ("Total", 100, 11.0) and len(rows_of(cases.get(cid), "n1")) == 5


def test_an_automatic_step_the_user_removed_is_made_again_with_the_new_layout(client):
    cid, dropped = stock_case(client)
    typed = dropped["recipe"]["nodes"]["n1"]["steps"][0]["id"]
    removed = client.delete(f"/api/cases/{cid}/nodes/n1/steps/{typed}").json()
    assert removed["recipe"]["nodes"]["n1"]["steps"] == []
    changed = layout(client, cid, "n1", header_row=3)
    assert steps_of(changed, "n1") == [("set_types", True)]


# ---------------------------------------------------------------- another sheet


def test_another_sheet_and_a_hidden_one(client):
    cid = new_case(client)
    book = workbook(
        {
            "Sales": [["region", "units"], ["North", 10], ["South", 20]],
            "Costs": [["Costs by region", None], ["region", "cost"], ["North", 1.5], ["South", 2.25], ["East", 3.0]],
            "Secret": [["code", "price"], ["X1", 9.5], ["X2", 7.25]],
        },
        hidden=("Secret",),
    )
    dropped = drop(client, cid, ("book.xlsx", book))
    assert [node["name"] for node in dropped["recipe"]["nodes"].values()] == ["book Sales", "book Costs"]

    costs = layout(client, cid, "n1", sheet=1)
    assert costs["recipe"]["nodes"]["n1"]["params"] == {
        "file_id": "f1", "sheet": 1, "header_row": 2, "first_row": 3, "last_row": None, "columns": ["region", "cost"],
    }  # fmt: skip
    assert rows_of(cases.get(cid), "n1") == [("North", 1.5), ("South", 2.25), ("East", 3.0)]
    assert costs["recipe"]["nodes"]["n1"]["name"] == "book Sales"  # the table keeps its name

    secret = layout(client, cid, "n1", sheet=2)
    assert rows_of(cases.get(cid), "n1") == [("X1", 9.5), ("X2", 7.25)]
    listed = secret["files"]["f1"]["sheets"][2]
    assert (listed["name"], listed["hidden"], listed["rows"], listed["table"]) == ("Secret", True, 3, "x.raw_f1_2")
    assert secret["nodes"]["n2"]["status"] == "ok" and rows_of(cases.get(cid), "n2") == [("North", 1.5), ("South", 2.25), ("East", 3.0)]

    back = layout(client, cid, "n1", sheet=0)
    assert back["recipe"]["nodes"]["n1"]["params"] == dropped["recipe"]["nodes"]["n1"]["params"]
    assert rows_of(cases.get(cid), "n1") == [("North", 10), ("South", 20)]

    both = layout(client, cid, "n1", sheet=1, header_row=3)  # a sheet and a row of it in one go
    assert both["recipe"]["nodes"]["n1"]["params"]["columns"] == ["North", "1.5"]


# ---------------------------------------------------------------- nothing to do, and what is refused


def test_settings_that_change_nothing_are_no_undo_step(client):
    cid, dropped = stock_case(client)
    for same in ({}, {"header_row": 2}, {"sheet": 0, "header_row": 2, "first_row": 4, "last_row": None}):
        answer = layout(client, cid, "n1", **same)
        assert answer["rev"] == dropped["rev"] and answer["history"] == dropped["history"] and answer["notes"] == []
        assert answer["recipe"] == dropped["recipe"]


def test_a_table_made_from_rows_in_memory_can_move_its_header_row_too(client, case):
    add_table(case, "made", ["Report", ""], [["site", "units"], ["Reno", "5"], ["Dallas", "7"]], types=None)
    changed = layout(client, case.id, "n1", header_row=2)
    assert changed["recipe"]["nodes"]["n1"]["params"]["columns"] == ["site", "units"]
    assert rows_of(case, "n1") == [("Reno", 5), ("Dallas", 7)]
    assert steps_of(changed, "n1") == [("set_types", True)]


REFUSED = [
    ({"bogus": 1}, "The import settings are the sheet, the header row, the first row, the last row and the encoding."),
    ({"header_row": 0}, "The header row must be a row number, 1 or higher."),
    ({"header_row": "3"}, "The header row must be a row number, 1 or higher."),
    ({"header_row": True}, "The header row must be a row number, 1 or higher."),
    ({"first_row": "x"}, "The first row must be a row number, 1 or higher."),
    ({"last_row": 1.5}, "The last row must be a row number, 1 or higher."),
    ({"last_row": 1}, "The last row comes before the first row."),
    ({"header_row": 99}, "Row 99 has no cells with content, so it cannot hold the column names."),
    ({"sheet": 7}, '"stock.xlsx" has no sheet number 7.'),
    ({"sheet": "Stock"}, '"stock.xlsx" has no sheet number Stock.'),
]


@pytest.mark.parametrize("changes, message", REFUSED, ids=[str(index) for index in range(len(REFUSED))])
def test_settings_that_cannot_work_are_refused_and_change_nothing(client, changes, message):
    cid, dropped = stock_case(client)
    assert refused(client.post(f"/api/cases/{cid}/nodes/n1/layout", json=changes)) == message
    state = client.get(f"/api/cases/{cid}/state").json()
    assert state["recipe"] == dropped["recipe"] and state["history"] == dropped["history"]


def test_a_hidden_sheet_asked_for_with_settings_that_cannot_work_changes_nothing(client):
    cid = new_case(client)
    book = workbook({"Data": [["k", "v"], ["a", 1], ["b", 2]], "Secret": [["code", "price"], ["X1", 9.5], ["X2", 7.25]]}, hidden=("Secret",))
    dropped = drop(client, cid, ("book.xlsx", book))
    assert refused(client.post(f"/api/cases/{cid}/nodes/n1/layout", json={"sheet": 1, "last_row": 1})) == "The last row comes before the first row."
    state = client.get(f"/api/cases/{cid}/state").json()
    assert state["files"] == dropped["files"] and state["rev"] == dropped["rev"] and state["recipe"] == dropped["recipe"]


def test_only_a_table_read_from_a_file_has_import_settings(client):
    cid, _ = stock_case(client)
    made = post(client, cid, "nodes", {"kind": "sql", "inputs": [], "params": {"sql": "select * from stock"}})
    message = refused(client.post(f"/api/cases/{cid}/nodes/{made['id']}/layout", json={"header_row": 1}))
    assert message == '"sql_1" is not read from a file, so it has no import settings.'
    refused(client.post(f"/api/cases/{cid}/nodes/n99/layout", json={"header_row": 1}), 404)
    assert refused(client.post(f"/api/cases/{cid}/nodes/n1/layout", json=[1])) == "That request cannot be read."


def test_a_window_that_is_out_of_date_cannot_change_the_layout(client):
    cid, dropped = stock_case(client)
    layout(client, cid, "n1", header_row=3)
    late = client.post(f"/api/cases/{cid}/nodes/n1/layout", json={"header_row": None}, headers={"X-Rev": str(dropped["rev"])})
    assert late.status_code == 409 and late.json()["error"]["code"] == "stale"
    assert client.get(f"/api/cases/{cid}/state").json()["recipe"]["nodes"]["n1"]["params"]["header_row"] == 3


# ---------------------------------------------------------------- how the automatic steps are made again


def test_an_automatic_step_that_was_switched_off_stays_off(client):
    cid, dropped = stock_case(client)
    typed = dropped["recipe"]["nodes"]["n1"]["steps"][0]["id"]
    off = client.patch(f"/api/cases/{cid}/nodes/n1/steps/{typed}", json={"enabled": False}).json()
    assert off["recipe"]["nodes"]["n1"]["steps"][0]["auto"] is True  # switching is not editing
    changed = layout(client, cid, "n1", header_row=3)
    step = changed["recipe"]["nodes"]["n1"]["steps"][0]
    assert (step["op"], step["auto"], step["enabled"]) == ("set_types", True, False) and step["id"] != typed
    assert rows_of(cases.get(cid), "n1")[0] == ("Reno", "00123", "5", "$1,200.50")  # still the file's own text


def step(sid: str, op: str, auto: bool, params: dict | None = None, enabled: bool = True) -> dict:
    return {"id": sid, "op": op, "params": params or {}, "auto": auto, "enabled": enabled}


def test_new_automatic_steps_take_the_places_of_the_old_ones():
    from app.ingest import _replace_auto

    order = lambda steps: [found["id"] for found in steps]  # noqa: E731
    old = [step("s1", "delete_rows", True, {"rids": ["9"]}), step("s2", "filter", False), step("s3", "set_types", True)]
    fresh = [step("s7", "set_types", True), step("s8", "text", True)]
    assert order(_replace_auto(old, fresh)) == ["s2", "s7", "s8"]  # the totals step has no successor; tidy follows the types

    old = [step("s3", "set_types", True), step("s4", "sort", False)]
    fresh = [step("s7", "delete_rows", True, {"rids": ["9"]}), step("s8", "set_types", True), step("s9", "text", True)]
    assert order(_replace_auto(old, fresh)) == ["s7", "s8", "s9", "s4"]

    old = [step("s1", "formula", False), step("s2", "rename", False)]
    assert order(_replace_auto(old, fresh)) == ["s7", "s8", "s9", "s1", "s2"]  # what is done unasked comes first
    assert order(_replace_auto(old, [])) == ["s1", "s2"]

    joined = [step("s1", "delete_rows", False, {"rids": ["9", "4", "5"]}, enabled=False), step("s2", "set_types", True)]
    again = _replace_auto(joined, [step("s7", "delete_rows", True, {"rids": ["9"]}), step("s8", "set_types", True)])
    assert order(again) == ["s1", "s8"] and again[0] == joined[0]  # rows the user's step names are not deleted a second time
    moved = _replace_auto(joined, [step("s7", "delete_rows", True, {"rids": ["12"]}), step("s8", "set_types", True)])
    assert order(moved) == ["s7", "s1", "s8"] and moved[1] == joined[0]  # another totals row is removed as usual


def test_cells_edited_by_hand_keep_their_values_under_the_new_names(client):
    cid, _ = stock_case(client)
    edits = [{"rid": "4", "col": "place - site", "value": "RENO"}, {"rid": "6", "col": "qty - units", "value": "90"}]
    assert post(client, cid, "nodes/n1/edits", {"edits": edits})["applied"] == 2
    post(client, cid, "nodes/n1/delete-rows", {"rids": ["7"]})
    changed = layout(client, cid, "n1", header_row=3)
    assert steps_of(changed, "n1") == [("set_types", True), ("edit_cells", False), ("delete_rows", False)]
    assert changed["recipe"]["nodes"]["n1"]["steps"][1]["params"]["edits"] == [
        {"rid": "4", "col": "site", "value": "RENO"},
        {"rid": "6", "col": "units", "value": 90},
    ]
    assert rows_of(cases.get(cid), "n1") == [("RENO", "00123", 5, 1200.5), ("Dallas", "00456", 7, 80.0), ("Memphis", "00789", 90, 15.25)]
    later = layout(client, cid, "n1", first_row=5)  # the edited row 4 is not among the rows any more: its edit simply does not apply
    assert later["nodes"]["n1"]["status"] == "ok"
    assert rows_of(cases.get(cid), "n1") == [("Dallas", "00456", 7, 80.0), ("Memphis", "00789", 90, 15.25)]
