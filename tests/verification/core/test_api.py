"""The HTTP API of the core (SPEC 3.1 and 4): the state object, what each call adds to it, the shape
of errors, the local-only checks, hand edits, deletes with dependents, documents, and the page."""

import io
import logging
import sys
import types
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

import app.api as api
import app.main as main
from app import __version__, cases, engine
from app.sqlutil import json_response
from tests.helpers import add_table

SHIPMENTS = [
    ["S1", "Kestrel", "5", "2026-03-09"],
    ["S2", "Kestrel", "7", "2026-03-10"],
    ["S3", "Summit", "1", "2026-03-16"],
    ["S4", "Summit", "2", "2026-03-17"],
    ["S5", "Ghost", "3", None],
]
STATE_KEYS = {"case", "recipe", "nodes", "files", "history", "rev"}
STATUS_KEYS = {"status", "rows", "columns", "hash", "error", "skipped_steps", "sentences", "sentence"}
ON = [{"left": "carrier", "right": "Carrier Name"}]


@pytest.fixture
def cid(client) -> str:
    return client.post("/api/cases", json={"name": "Late deliveries"}).json()["case"]["id"]


@pytest.fixture
def base(cid) -> str:
    return f"/api/cases/{cid}"


@pytest.fixture
def shipments(cid) -> str:
    return add_table(cases.get(cid), "shipments", ["id", "carrier", "units", "ship_date"], SHIPMENTS, types={"units": "int", "ship_date": "date"})


@pytest.fixture
def carriers(cid) -> str:
    return add_table(cases.get(cid), "carriers", ["Carrier Name", "mode"], [["Kestrel", "LTL"], ["Summit", "Parcel"]])


def ok(response) -> dict:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/json"
    return response.json()


def state_of(response) -> dict:
    """The body of a call that answers with the state (plus whatever the call adds to it)."""
    body = ok(response)
    assert STATE_KEYS <= set(body)
    return body


def refused(response, status: int = 400, code: str = "bad_request") -> dict:
    """The error of a refused call, checked against the shape of SPEC 3.1."""
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/json"
    body = response.json()
    assert list(body) == ["error"] and {"message", "hint", "code"} <= set(body["error"])
    assert body["error"]["code"] == code and isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert "Traceback" not in response.text and "duckdb" not in response.text.lower()
    return body["error"]


def cells(client, base, nid, *columns) -> list[list]:
    """The node's rows as the API shows them: the sample of a preview that changes nothing."""
    seen = ok(client.post(f"{base}/nodes/{nid}/steps/preview", json={"op": "keep_columns", "params": {"cols": list(columns)}}))
    assert seen["ok"], seen
    return [row[1:] for row in seen["sample"]]


# ---------------------------------------------------------------- health and the list of EDAs


def test_health(client):
    assert ok(client.get("/api/health")) == {"ok": True, "version": __version__}


def test_cases_are_created_listed_renamed_and_deleted(client):
    first = ok(client.post("/api/cases", json={"name": "  First   case "}))["case"]
    assert set(first) == {"id", "name", "updated"} and first["name"] == "First case" and first["id"].startswith("c_") and len(first["id"]) == 10
    second = ok(client.post("/api/cases"))["case"]  # no name given
    assert second["name"] == "Untitled EDA"
    add_table(cases.get(first["id"]), "t", ["a"], [["1"], ["2"]])
    ok(client.get(f"/api/cases/{first['id']}/state"))  # looking at a case records how big it is
    listed = ok(client.get("/api/cases"))["cases"]
    assert [entry["id"] for entry in listed] == [first["id"], second["id"]]  # the one changed last comes first
    assert listed[0] == {"id": first["id"], "name": "First case", "updated": listed[0]["updated"], "tables": 1, "rows": 2}
    assert ok(client.patch(f"/api/cases/{second['id']}", json={"name": "Second"}))["case"]["name"] == "Second"
    assert "Give the EDA a name" in refused(client.patch(f"/api/cases/{second['id']}", json={"name": " "}))["message"]
    assert ok(client.delete(f"/api/cases/{first['id']}")) == {"ok": True}
    assert [entry["name"] for entry in ok(client.get("/api/cases"))["cases"]] == ["Second"]
    refused(client.get(f"/api/cases/{first['id']}/state"), 404, "not_found")
    refused(client.delete(f"/api/cases/{first['id']}"), 404, "not_found")


def test_a_case_is_duplicated_exported_and_imported(client, base, cid, shipments):
    ok(client.put(f"{base}/docs/notes", json={"text": "check Summit"}))
    copy = ok(client.post(f"{base}/duplicate"))["case"]
    assert copy["name"] == "Late deliveries copy" and copy["id"] != cid
    copied = state_of(client.get(f"/api/cases/{copy['id']}/state"))
    assert copied["recipe"] == cases.get(cid).recipe and copied["nodes"][shipments]["rows"] == 5  # with its data
    packed = client.get(f"{base}/export.zip")
    assert packed.status_code == 200 and packed.headers["content-type"] == "application/zip"
    assert packed.headers["content-disposition"] == "attachment; filename*=utf-8''Late%20deliveries.auger.zip"
    names = set(zipfile.ZipFile(io.BytesIO(packed.content)).namelist())
    assert {"case.json", "recipe.json", "history.json", "files.json", "docs/notes.json"} <= names and "db.duckdb" not in names
    imported = ok(client.post("/api/cases/import", files={"file": ("case.zip", packed.content, "application/zip")}))["case"]
    assert imported["id"] not in (cid, copy["id"]) and imported["name"] == "Late deliveries"
    assert state_of(client.get(f"/api/cases/{imported['id']}/state"))["recipe"] == cases.get(cid).recipe
    assert ok(client.get(f"/api/cases/{imported['id']}/docs/notes")) == {"text": "check Summit"}
    assert "not an Auger EDA" in refused(client.post("/api/cases/import", files={"file": ("x.zip", b"not a zip", "application/zip")}))["message"]
    assert "Pick the zip file" in refused(client.post("/api/cases/import"))["message"]


# ---------------------------------------------------------------- the state object


def test_state_has_the_documented_shape(client, base, cid, shipments):
    state = ok(client.get(f"{base}/state"))
    assert set(state) == STATE_KEYS
    assert set(state["case"]) == {"id", "name", "updated"} and state["case"]["id"] == cid and state["case"]["name"] == "Late deliveries"
    assert state["recipe"] == cases.get(cid).recipe and state["recipe"]["schema"] == 1 and state["recipe"]["seq"] == {"node": 1, "step": 1}
    node = state["recipe"]["nodes"][shipments]
    assert set(node) == {"id", "name", "kind", "inputs", "params", "steps", "pos", "note"}
    assert set(node["steps"][0]) == {"id", "op", "params", "auto", "enabled"} and node["steps"][0]["auto"] is True
    status = state["nodes"][shipments]
    assert set(state["nodes"]) == {shipments} and set(status) == STATUS_KEYS
    assert (status["status"], status["rows"], status["error"], status["skipped_steps"]) == ("ok", 5, None, [])
    assert status["hash"] == engine.hashes(cases.get(cid))[shipments]
    assert status["columns"] == [
        {"name": "id", "type": "VARCHAR", "family": "text"},
        {"name": "carrier", "type": "VARCHAR", "family": "text"},
        {"name": "units", "type": "BIGINT", "family": "int"},
        {"name": "ship_date", "type": "DATE", "family": "date"},
    ]
    entry = state["files"]["f1"]
    assert set(state["files"]) == {"f1"} and {"id", "name", "size", "sheets"} <= set(entry)
    assert (entry["id"], entry["name"]) == ("f1", "shipments.csv") and entry["sheets"] == [{"index": 0, "name": "Sheet1", "rows": 6, "cols": 4}]
    assert state["history"] == {
        "can_undo": True,
        "undo_label": "shipments: Cast type: units to integer, ship_date to date",
        "can_redo": False,
        "redo_label": None,
    }
    assert type(state["rev"]) is int
    assert ok(client.get(f"{base}/state?wait=1")) == state


def test_every_change_answers_with_the_new_state_and_a_higher_rev(client, base, shipments, carriers):
    revs = [ok(client.get(f"{base}/state"))["rev"]]

    def changed(response) -> dict:
        body = state_of(response)
        revs.append(body["rev"])
        return body

    joined = changed(client.post(f"{base}/nodes", json={"kind": "join", "inputs": [shipments, carriers], "params": {"on": ON}}))
    nid = joined["id"]
    assert joined["recipe"]["nodes"][nid]["name"] == "shipments_carriers" and joined["nodes"][nid]["rows"] == 5
    assert joined["history"]["undo_label"] == "Added table shipments_carriers"
    renamed = changed(client.patch(f"{base}/nodes/{nid}", json={"name": "matched", "pos": {"x": 10, "y": 20}}))
    assert renamed["recipe"]["nodes"][nid]["name"] == "matched" and renamed["recipe"]["nodes"][nid]["pos"] == {"x": 10, "y": 20}
    assert renamed["history"]["undo_label"] == "Renamed table shipments_carriers to matched"
    noted = changed(client.patch(f"{base}/nodes/{nid}", json={"note": "left join", "pos": None}))
    assert noted["recipe"]["nodes"][nid]["note"] == "left join" and noted["history"] == renamed["history"]  # not an undo step
    copy = changed(client.post(f"{base}/nodes/{nid}/duplicate"))
    assert copy["recipe"]["nodes"][copy["id"]]["name"] == "matched_copy" and copy["nodes"][copy["id"]]["rows"] == 5
    step = changed(client.post(f"{base}/nodes/{nid}/steps", json={"op": "filter", "params": {"where": {"col": "mode", "op": "=", "value": "LTL"}}}))
    sid = step["step_id"]
    assert step["nodes"][nid]["rows"] == 2 and step["history"]["undo_label"] == 'matched: Filter: mode = "LTL"'
    first = changed(client.post(f"{base}/nodes/{nid}/steps", json={"op": "sort", "params": {"by": [{"col": "units", "dir": "desc"}]}, "at": 0}))
    assert [s["id"] for s in first["recipe"]["nodes"][nid]["steps"]] == [first["step_id"], sid]
    off = changed(client.patch(f"{base}/nodes/{nid}/steps/{sid}", json={"enabled": False}))
    assert off["nodes"][nid]["rows"] == 5 and off["recipe"]["nodes"][nid]["steps"][1]["enabled"] is False
    edited = changed(client.patch(f"{base}/nodes/{nid}/steps/{sid}", json={"enabled": True, "params": {"where": {"col": "mode", "op": "=", "value": "Parcel"}}}))
    assert edited["nodes"][nid]["rows"] == 2 and cells(client, base, nid, "id") == [["S4"], ["S3"]]
    moved = changed(client.post(f"{base}/nodes/{nid}/steps/reorder", json={"order": [sid, first["step_id"]]}))
    assert [s["id"] for s in moved["recipe"]["nodes"][nid]["steps"]] == [sid, first["step_id"]]
    removed = changed(client.delete(f"{base}/nodes/{nid}/steps/{sid}"))
    assert removed["nodes"][nid]["rows"] == 5 and len(removed["recipe"]["nodes"][nid]["steps"]) == 1
    gone = changed(client.delete(f"{base}/nodes/{copy['id']}"))
    assert copy["id"] not in gone["recipe"]["nodes"] and copy["id"] not in gone["nodes"] and gone["removed"] == [copy["id"]]
    assert revs == sorted(set(revs)) and len(revs) == 12  # every answer is newer than the one before


def test_undo_redo_and_the_change_history(client, base, shipments):
    state_of(client.post(f"{base}/nodes/{shipments}/steps", json={"op": "filter", "params": {"where": {"col": "units", "op": ">", "value": 2}}}))
    undone = state_of(client.post(f"{base}/undo"))
    assert undone["label"] == "shipments: Filter: units > 2" and undone["nodes"][shipments]["rows"] == 5
    assert undone["history"]["can_redo"] and undone["history"]["redo_label"] == undone["label"]
    redone = state_of(client.post(f"{base}/redo"))
    assert redone["label"] == undone["label"] and redone["nodes"][shipments]["rows"] == 3 and not redone["history"]["can_redo"]
    assert state_of(client.post(f"{base}/redo"))["label"] is None  # nothing to redo is not an error
    log = ok(client.get(f"{base}/log"))["log"]
    assert all(set(entry) == {"ts", "label"} for entry in log)
    assert [entry["label"] for entry in log] == [
        "Added table shipments",
        "shipments: Cast type: units to integer, ship_date to date",
        "shipments: Filter: units > 2",
        "Undid: shipments: Filter: units > 2",
        "Redid: shipments: Filter: units > 2",
    ]


def test_tables_that_are_not_built_in_time_are_pending_until_asked_for(client, base, shipments, carriers, monkeypatch):
    monkeypatch.setattr(api, "MUTATION_BUDGET_S", 0)
    added = state_of(client.post(f"{base}/nodes", json={"kind": "join", "inputs": [shipments, carriers], "params": {"on": ON}}))
    nid = added["id"]
    assert added["nodes"][nid] == {"status": "pending", "rows": None, "columns": None, "hash": added["nodes"][nid]["hash"], "error": None, "skipped_steps": [], "sentences": {}, "sentence": added["nodes"][nid]["sentence"]}
    assert added["nodes"][nid]["sentence"] == "Left join carriers on carrier = Carrier Name"  # where the table comes from (SPEC 22.4)
    assert added["nodes"][shipments]["status"] == "ok"  # checking the join had built its inputs
    assert state_of(client.get(f"{base}/state"))["nodes"][nid]["status"] == "pending"
    waited = state_of(client.get(f"{base}/state?wait=1"))
    assert waited["nodes"][nid]["status"] == "ok" and waited["nodes"][nid]["rows"] == 5
    assert state_of(client.get(f"{base}/state"))["nodes"] == waited["nodes"]


# ---------------------------------------------------------------- tables


def test_a_new_table_can_be_named_and_a_wrong_one_is_refused_whole(client, base, cid, shipments, carriers):
    named = state_of(client.post(f"{base}/nodes", json={"kind": "group", "inputs": [shipments], "params": {"by": ["carrier"], "aggs": [{"agg": "count"}]}, "name": "per carrier"}))
    assert named["recipe"]["nodes"][named["id"]]["name"] == "per carrier"
    before = cases.get(cid).recipe
    for body, words in [
        ({"kind": "join", "inputs": [shipments, carriers], "params": {"on": [{"left": "nope", "right": "mode"}]}}, 'The column "nope" no longer exists in shipments.'),
        ({"kind": "join", "inputs": [shipments], "params": {"on": ON}}, "exactly two tables"),
        ({"kind": "sql", "params": {"sql": "select * from nowhere"}}, 'there is no table called "nowhere"'),
        ({"kind": "sql", "params": {"sql": "drop table shipments"}}, "must be one SELECT statement"),
        ({"kind": "wild", "inputs": [], "params": {}}, '"wild" is not a kind of table'),
        ({"kind": "group", "inputs": [shipments], "params": {"aggs": [{"agg": "count"}]}, "name": "x" * 61}, "too long"),
        ({}, "is not a kind of table"),
    ]:
        assert words in refused(client.post(f"{base}/nodes", json=body))["message"]
    assert cases.get(cid).recipe is before
    assert 'already a table called "carriers"' in refused(client.patch(f"{base}/nodes/{shipments}", json={"name": "carriers"}))["message"]
    assert "can change its name" in refused(client.patch(f"{base}/nodes/{shipments}", json={"kind": "sql"}))["message"]
    refused(client.patch(f"{base}/nodes/n99", json={"name": "x"}), 404, "not_found")
    refused(client.post(f"{base}/nodes/n99/duplicate"), 404, "not_found")


def test_deleting_a_table_that_others_are_built_from_needs_cascade(client, base, cid, shipments, carriers):
    joined = state_of(client.post(f"{base}/nodes", json={"kind": "join", "inputs": [shipments, carriers], "params": {"on": ON}}))["id"]
    summary = state_of(client.post(f"{base}/nodes", json={"kind": "group", "inputs": [joined], "params": {"by": ["mode"], "aggs": [{"agg": "count"}]}}))["id"]
    before = cases.get(cid).recipe
    error = refused(client.delete(f"{base}/nodes/{shipments}"), 409, "has_dependents")
    assert error == {
        "message": '"shipments" is used to build shipments_carriers, shipments_carriers_by_mode.',
        "hint": "Delete those tables too, or change them first.",
        "code": "has_dependents",
        "dependents": [joined, summary],
    }
    assert refused(client.delete(f"{base}/nodes/{shipments}?cascade=0"), 409, "has_dependents")["dependents"] == [joined, summary]
    assert cases.get(cid).recipe is before
    gone = state_of(client.delete(f"{base}/nodes/{shipments}?cascade=1"))
    assert gone["removed"] == [shipments, joined, summary] and set(gone["recipe"]["nodes"]) == {carriers} and set(gone["nodes"]) == {carriers}
    assert gone["history"]["undo_label"] == "Deleted table shipments and 2 tables built from it"
    assert set(state_of(client.post(f"{base}/undo"))["nodes"]) == {shipments, carriers, joined, summary}
    refused(client.delete(f"{base}/nodes/n99"), 404, "not_found")


# ---------------------------------------------------------------- steps


def test_a_step_that_cannot_work_is_refused_and_nothing_is_saved(client, base, cid, shipments):
    before = cases.get(cid).recipe
    for body, words in [
        ({"op": "filter", "params": {"where": {"col": "nope", "op": "=", "value": 1}}}, 'The column "nope" no longer exists in shipments.'),
        ({"op": "formula", "params": {"name": "x", "expr": "units +"}}, 'The formula "units +" does not work'),
        ({"op": "formula", "params": {"name": "x", "expr": "unit * 2"}}, 'there is no column called "unit"'),
        ({"op": "formula", "params": {"name": "x", "expr": "1); drop table x.meta; --"}}, "The formula"),
        ({"op": "wobble", "params": {}}, '"wobble" is not a step Auger knows.'),
        ({"op": "sort", "params": {"by": [{"col": "units"}]}, "at": 7}, "That position is not in the list of steps."),
        ({"op": "sort", "params": "by units"}, "The settings of the step cannot be read."),
        ({"op": "sort", "params": {}}, "Pick a column to sort by."),
        ({}, "is not a step Auger knows"),
    ]:
        assert words in refused(client.post(f"{base}/nodes/{shipments}/steps", json=body))["message"]
    sid = cases.get(cid).recipe["nodes"][shipments]["steps"][0]["id"]
    assert "can change its params" in refused(client.patch(f"{base}/nodes/{shipments}/steps/{sid}", json={"enabled": "no"}))["message"]
    assert "must list every step" in refused(client.post(f"{base}/nodes/{shipments}/steps/reorder", json={"order": []}))["message"]
    refused(client.patch(f"{base}/nodes/{shipments}/steps/s99", json={"enabled": False}), 404, "not_found")
    refused(client.delete(f"{base}/nodes/{shipments}/steps/s99"), 404, "not_found")
    refused(client.post(f"{base}/nodes/n99/steps", json={"op": "sort", "params": {"by": [{"col": "units"}]}}), 404, "not_found")
    assert cases.get(cid).recipe is before


def test_preview_and_effects_save_nothing(client, base, cid, shipments):
    before = cases.get(cid).recipe
    seen = ok(client.post(f"{base}/nodes/{shipments}/steps/preview", json={"op": "filter", "params": {"where": {"col": "carrier", "op": "=", "value": "Kestrel"}}}))
    assert set(seen) == {"ok", "rows_before", "rows_after", "columns", "sample", "changed", "examples"}
    assert (seen["ok"], seen["rows_before"], seen["rows_after"]) == (True, 5, 2) and [c["name"] for c in seen["columns"]] == ["id", "carrier", "units", "ship_date"]
    assert seen["sample"] == [["2", "S1", "Kestrel", 5, "2026-03-09"], ["3", "S2", "Kestrel", 7, "2026-03-10"]]  # rid, then the cells
    bad = ok(client.post(f"{base}/nodes/{shipments}/steps/preview", json={"op": "formula", "params": {"name": "x", "expr": "nope + 1"}}))
    assert bad["ok"] is False and 'there is no column called "nope"' in bad["error"] and bad["sample"] == []
    refused(client.post(f"{base}/nodes/n99/steps/preview", json={"op": "sort", "params": {}}), 404, "not_found")
    sid = state_of(client.post(f"{base}/nodes/{shipments}/steps", json={"op": "filter", "params": {"where": {"col": "units", "op": ">", "value": 2}}}))["step_id"]
    saved = cases.get(cid).recipe
    effects = ok(client.get(f"{base}/nodes/{shipments}/steps/effects"))
    assert list(effects) == ["effects"] and effects["effects"][sid] == {"rows_before": 5, "rows_after": 3, "sentence": "Filter: units > 2"}
    assert set(effects["effects"]) == {step["id"] for step in saved["nodes"][shipments]["steps"]}
    assert cases.get(cid).recipe is saved and saved is not before
    refused(client.get(f"{base}/nodes/n99/steps/effects"), 404, "not_found")


def test_values_travel_as_the_documented_json(client, base, cid):
    query = (
        "select 9007199254740993 as big, 42 as small, 0.5 as share, CAST('nan' AS DOUBLE) as broken, true as flag, "
        "DATE '2026-03-09' as day, TIMESTAMP '2026-03-09 14:30:00.25' as seen, NULL as nothing, 'a \"quoted\" \\ back\nline' as words"
    )
    nid = state_of(client.post(f"{base}/nodes", json={"kind": "sql", "params": {"sql": query}}))["id"]
    assert cells(client, base, nid, "big", "small", "share", "broken", "flag", "day", "seen", "nothing", "words") == [
        ["9007199254740993", 42, 0.5, None, True, "2026-03-09", "2026-03-09 14:30:00.25", None, 'a "quoted" \\ back\nline']  # the fraction of a second is kept (B11)
    ]


# ---------------------------------------------------------------- hand edits and deleted rows


def test_edits_are_read_as_the_kind_of_their_column(client, base, cid):
    rows = [["a", "1", "1.5", "yes", "2026-01-05", "2026-01-05 08:00:00"], ["b", "2", "2.5", "no", "2026-01-06", "2026-01-06 09:30:00"], ["c", "3", "3.5", "yes", "2026-01-07", None]]
    kinds = {"units": "int", "price": "decimal", "paid": "bool", "day": "date", "seen": "datetime"}
    nid = add_table(cases.get(cid), "orders", ["name", "units", "price", "paid", "day", "seen"], rows, types=kinds)
    typed = [
        {"rid": "2", "col": "units", "value": "1,234"},
        {"rid": "3", "col": "units", "value": "(5)"},
        {"rid": "2", "col": "price", "value": "$12.50"},
        {"rid": "3", "col": "price", "value": "45%"},
        {"rid": "2", "col": "paid", "value": "N"},
        {"rid": "3", "col": "paid", "value": "TRUE"},
        {"rid": "2", "col": "day", "value": "3/15/26"},
        {"rid": "3", "col": "day", "value": "15-Mar-2026"},
        {"rid": "2", "col": "seen", "value": "2026-03-15T14:30"},
        {"rid": "3", "col": "seen", "value": "3/16/2026"},
        {"rid": "2", "col": "name", "value": "  it's \"quoted\" \\ kept  "},
        {"rid": "3", "col": "name", "value": ""},
        {"rid": "4", "col": "units", "value": None},
        {"rid": "99", "col": "units", "value": "7"},
    ]
    saved = state_of(client.post(f"{base}/nodes/{nid}/edits", json={"edits": typed}))
    assert saved["applied"] == 13  # every edit but the one for a row that is not there
    step = saved["recipe"]["nodes"][nid]["steps"][-1]
    assert step["id"] == saved["step_id"] and step["op"] == "edit_cells" and saved["history"]["undo_label"] == "orders: Edit 14 cells"
    assert [edit["value"] for edit in step["params"]["edits"][:10]] == [1234, -5, 12.5, 0.45, False, True, "2026-03-15", "2026-03-15", "2026-03-15 14:30:00", "2026-03-16 00:00:00"]
    assert cells(client, base, nid, "name", "units", "price", "paid", "day", "seen") == [
        ['  it\'s "quoted" \\ kept  ', 1234, 12.5, False, "2026-03-15", "2026-03-15 14:30:00"],
        [None, -5, 0.45, True, "2026-03-15", "2026-03-16 00:00:00"],
        ["c", None, 3.5, True, "2026-01-07", None],
    ]
    again = state_of(client.post(f"{base}/nodes/{nid}/edits", json={"edits": [{"rid": "4", "col": "units", "value": "8"}]}))
    assert again["step_id"] == saved["step_id"] and len(again["recipe"]["nodes"][nid]["steps"]) == 2  # joined the edits before it
    assert cells(client, base, nid, "units") == [[1234], [-5], [8]]


@pytest.mark.parametrize(
    "col, value, message",
    [
        ("units", "abc", 'Column "units" holds whole numbers; "abc" is not one. Cast it to Text to type that.'),
        ("units", "1.5", 'Column "units" holds whole numbers; "1.5" is not one. Cast it to Text to type that.'),
        ("ship_date", "soon", 'Column "ship_date" holds dates; "soon" is not one. Cast it to Text to type that.'),
        ("ship_date", "3/15/1826", 'Column "ship_date" holds dates; "3/15/1826" is not one. Cast it to Text to type that.'),
        ("nope", "1", 'The column "nope" no longer exists in shipments.'),
    ],
)
def test_an_edit_that_does_not_fit_its_column_is_refused(client, base, cid, shipments, col, value, message):
    before = cases.get(cid).recipe
    good = {"rid": "2", "col": "carrier", "value": "Kestrel Logistics"}
    error = refused(client.post(f"{base}/nodes/{shipments}/edits", json={"edits": [good, {"rid": "3", "col": col, "value": value}]}))
    assert error["message"] == message
    assert cases.get(cid).recipe is before  # not even the edit that was fine


def test_edits_and_deletes_that_cannot_be_read_are_refused(client, base, cid, shipments):
    before = cases.get(cid).recipe
    for body in ({}, {"edits": []}, {"edits": "x"}, {"edits": [5]}, {"edits": [{"col": "units", "value": "1"}]}, {"edits": [{"rid": "2", "col": "units", "value": [1]}]}):
        refused(client.post(f"{base}/nodes/{shipments}/edits", json=body))
    for body in ({}, {"rids": []}, {"rids": "2"}, {"rids": [{"rid": 2}]}):
        assert "Pick the rows to delete" in refused(client.post(f"{base}/nodes/{shipments}/delete-rows", json=body))["message"]
    refused(client.post(f"{base}/nodes/n99/edits", json={"edits": [{"rid": "2", "col": "units", "value": "1"}]}), 404, "not_found")
    refused(client.post(f"{base}/nodes/n99/delete-rows", json={"rids": ["2"]}), 404, "not_found")
    assert cases.get(cid).recipe is before


def test_rows_are_deleted_by_identity_and_deletions_are_kept_together(client, base, shipments):
    first = state_of(client.post(f"{base}/nodes/{shipments}/delete-rows", json={"rids": ["3", 6]}))
    assert first["nodes"][shipments]["rows"] == 3 and first["history"]["undo_label"] == "shipments: Delete 2 rows"
    second = state_of(client.post(f"{base}/nodes/{shipments}/delete-rows", json={"rids": ["2", "3"]}))
    assert second["step_id"] == first["step_id"] and second["nodes"][shipments]["rows"] == 2
    steps_now = second["recipe"]["nodes"][shipments]["steps"]
    assert len(steps_now) == 2 and steps_now[-1]["params"] == {"rids": ["3", "6", "2"]}
    assert cells(client, base, shipments, "id") == [["S3"], ["S4"]]


def test_a_table_with_a_broken_step_cannot_be_edited_by_hand(client, base, cid, shipments):
    state_of(client.post(f"{base}/nodes/{shipments}/steps", json={"op": "filter", "params": {"where": {"col": "units", "op": ">", "value": 1}}}))
    broken = state_of(client.post(f"{base}/nodes/{shipments}/steps", json={"op": "drop_columns", "params": {"cols": ["units"]}, "at": 1}))
    status = broken["nodes"][shipments]
    assert status["status"] == "error" and status["rows"] == 5 and status["error"]["step_id"] == broken["recipe"]["nodes"][shipments]["steps"][2]["id"]
    error = refused(client.post(f"{base}/nodes/{shipments}/edits", json={"edits": [{"rid": "2", "col": "carrier", "value": "x"}]}))
    assert error["message"] == "shipments fails, so it cannot be edited by hand."
    assert error["hint"] == "Fix or remove the failing step first."
    refused(client.post(f"{base}/nodes/{shipments}/delete-rows", json={"rids": ["2"]}))


# ---------------------------------------------------------------- documents


def test_documents_are_saved_and_read_back(client, base):
    assert ok(client.get(f"{base}/docs/notes")) == {}
    rev = ok(client.get(f"{base}/state"))["rev"]
    for name, doc in (("notes", {"text": "ask about Summit"}), ("charts", {"seq": {"chart": 1}, "charts": {"ch1": {}}}), ("deck", {"slides": []}), ("ui", {"tab": "grid"})):
        assert ok(client.put(f"{base}/docs/{name}", json=doc)) == doc and ok(client.get(f"{base}/docs/{name}")) == doc
    state = ok(client.get(f"{base}/state"))
    assert state["rev"] == rev and state["history"]["can_undo"] is False  # documents are not part of the recipe
    assert refused(client.get(f"{base}/docs/secrets"), 404, "not_found")["message"] == 'There is no document called "secrets".'
    refused(client.put(f"{base}/docs/..%2Fcase", json={}), 404, "not_found")
    refused(client.put(f"{base}/docs/notes", json=["a", "list"]))
    assert ok(client.get(f"{base}/docs/notes")) == {"text": "ask about Summit"}


# ---------------------------------------------------------------- errors


def test_unknown_addresses_and_unreadable_requests_answer_in_the_error_shape(client, base):
    assert refused(client.get("/api/nope"), 404, "not_found") == {"message": "That address does not exist.", "hint": None, "code": "not_found"}
    refused(client.get("/api"), 404, "not_found")
    refused(client.get("/api/cases/c_missing0/state"), 404, "not_found")
    assert refused(client.get("/api/cases/not-an-id/state"), 404, "not_found")["hint"] == "Go back to the list of EDAs."
    refused(client.post("/api/cases/c_missing0/undo"), 404, "not_found")
    unreadable = client.post(f"{base}/nodes", content=b'{"kind": ', headers={"Content-Type": "application/json"})
    assert refused(unreadable)["message"] == "That request cannot be read."
    refused(client.post(f"{base}/nodes", json=["not", "an", "object"]))
    refused(client.post(f"{base}/nodes"))
    refused(client.get(f"{base}/state?wait=maybe"))


def test_an_unexpected_failure_is_a_500_with_a_reference_and_no_details(client, base, monkeypatch, caplog):
    def explode(*args, **kwargs):
        raise RuntimeError("secret details: /Users/someone/data")

    monkeypatch.setattr(engine, "statuses", explode)
    with caplog.at_level(logging.ERROR, logger="auger"):
        response = client.get(f"{base}/state")
    assert response.status_code == 500 and response.headers["content-type"] == "application/json"
    error = response.json()["error"]
    assert set(error) == {"message", "hint", "code", "ref"} and error["code"] == "internal"
    assert error["message"] == "Something went wrong on our side. Your work is safe."
    assert len(error["ref"]) == 8 and "secret" not in response.text and "Traceback" not in response.text
    logged = [record for record in caplog.records if error["ref"] in record.getMessage()]
    assert len(logged) == 1 and logged[0].exc_info and "secret details" in str(logged[0].exc_info[1])  # the log has the rest


# ---------------------------------------------------------------- the local-only checks


@pytest.mark.parametrize("host", ["localhost", "localhost:8321", "LocalHost:8321", "127.0.0.1", "127.0.0.1:9000", "[::1]", "[::1]:8321"])
def test_requests_addressed_to_this_computer_are_answered(client, host):
    assert ok(client.get("/api/health", headers={"Host": host}))["ok"] is True
    assert ok(client.post("/api/cases", json={"name": "x"}, headers={"Host": host}))["case"]["name"] == "x"


@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:8321", "localhost.evil.example", "127.0.0.1.evil.example:8321", "192.168.1.20:8321", "0.0.0.0:8321", "[::2]:8321", "notlocalhost", "auger.local"],
)
def test_requests_addressed_elsewhere_are_refused(client, cid, host):
    for response in (
        client.get("/api/health", headers={"Host": host}),
        client.get("/", headers={"Host": host}),
        client.get(f"/api/cases/{cid}/state", headers={"Host": host}),
        client.post("/api/cases", json={"name": "x"}, headers={"Host": host}),
    ):
        error = refused(response, 403, "forbidden")
        assert error["message"] == "Auger only answers requests made to this computer."
    assert len(ok(client.get("/api/cases"))["cases"]) == 1  # nothing was created


def test_changes_need_the_auger_header_and_reading_does_not(client, cid, base):
    plain = TestClient(main.app, base_url="http://localhost")
    assert ok(plain.get("/api/health"))["ok"] is True and ok(plain.get(f"{base}/state"))["case"]["id"] == cid
    assert plain.head("/").status_code == 200
    for response in (
        plain.post("/api/cases", json={"name": "x"}),
        plain.patch(base, json={"name": "x"}),
        plain.delete(base),
        plain.put(f"{base}/docs/notes", json={"text": "x"}),
        plain.post(f"{base}/undo"),
        plain.post("/api/cases", json={"name": "x"}, headers={"X-Auger": "true"}),
        plain.post("/api/cases", content=b"name=x", headers={"Content-Type": "application/x-www-form-urlencoded"}),  # what a form elsewhere can send
        plain.options(f"{base}/state", headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "POST"}),
    ):
        assert refused(response, 403, "forbidden")["message"] == "That request did not come from the Auger page."
    assert [entry["name"] for entry in ok(plain.get("/api/cases"))["cases"]] == ["Late deliveries"] and ok(plain.get(f"{base}/docs/notes")) == {}
    assert ok(plain.post("/api/cases", json={"name": "y"}, headers={"x-auger": "1"}))["case"]["name"] == "y"


def test_no_cors_headers_are_ever_sent(client, base):
    asking = {"Origin": "http://evil.example", "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-auger"}
    for response in (
        client.get("/api/health", headers=asking),
        client.get(f"{base}/state", headers=asking),
        client.post("/api/cases", json={"name": "x"}, headers=asking),
        client.options(f"{base}/state", headers=asking),
        client.get("/api/nope", headers=asking),
        client.get("/", headers=asking),
    ):
        assert not [name for name in response.headers if name.lower().startswith("access-control-")]


# ---------------------------------------------------------------- the page and the optional routers


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A client for an app whose static folder is a temporary one."""
    folder = tmp_path / "static"
    folder.mkdir()
    monkeypatch.setattr(main, "STATIC_DIR", folder)
    return folder, TestClient(main.create_app(), base_url="http://localhost", headers={"X-Auger": "1"})


def test_without_a_page_a_placeholder_is_served_instead_of_a_crash(site):
    _, client = site
    for path in ("/", "/cases/c_12345678"):
        response = client.get(path)
        assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
        assert "Auger is running" in response.text and response.headers["cache-control"] == "no-cache"
    refused(client.get("/index.html"), 404, "not_found")  # asked for by name, a file that is not there is missing
    assert ok(client.get("/api/health"))["ok"] is True


def test_the_page_and_its_files_are_served_uncached(site):
    folder, client = site
    (folder / "index.html").write_text("<!doctype html><title>Auger</title>the page")
    (folder / "js").mkdir()
    (folder / "js" / "app.js").write_text("export const answer = 42;")
    for path in ("/", "/index.html", "/cases/c_12345678", "/cases/c_12345678/tables/n1"):
        response = client.get(path)  # every address of the app gets the page
        assert response.status_code == 200 and response.text.endswith("the page") and response.headers["cache-control"] == "no-cache"
    script = client.get("/js/app.js")
    assert script.status_code == 200 and "answer = 42" in script.text and script.headers["cache-control"] == "no-cache"
    assert "javascript" in script.headers["content-type"]
    refused(client.get("/js/missing.js"), 404, "not_found")  # a file that is not there is not the page
    refused(client.get("/api/missing"), 404, "not_found")
    assert client.get("/../app/main.py").status_code in (200, 404) and "create_app" not in client.get("/../app/main.py").text
    assert client.get("/%2e%2e/%2e%2e/pytest.ini").status_code == 404


def test_routers_written_later_are_picked_up_when_they_exist(monkeypatch):
    router = APIRouter(prefix="/api")
    router.add_api_route("/later", lambda: json_response({"later": True}))
    monkeypatch.setitem(sys.modules, "app.api.exports", types.SimpleNamespace(router=router))
    client = TestClient(main.create_app(), base_url="http://localhost")
    assert ok(client.get("/api/later")) == {"later": True} and ok(client.get("/api/health"))["ok"] is True
    refused(TestClient(main.app, base_url="http://localhost").get("/api/later"), 404, "not_found")  # an app made without it


def test_a_router_that_exists_but_cannot_load_is_an_error_not_a_silent_gap(monkeypatch):
    def broken(name, *args, **kwargs):
        if name == "app.api.files":
            raise ModuleNotFoundError("No module named 'calamine'", name="calamine")
        return real(name, *args, **kwargs)

    real = main.importlib.import_module
    monkeypatch.setattr(main.importlib, "import_module", broken)
    with pytest.raises(ModuleNotFoundError):
        main.create_app()


# ---------------------------------------------------------------- several requests at once


def test_changes_made_at_the_same_time_all_land(client, base, cid, shipments):
    def add(n: int) -> int:
        own = TestClient(main.app, base_url="http://localhost", headers={"X-Auger": "1"})
        body = {"op": "formula", "params": {"name": f"extra_{n}", "expr": f"units + {n}"}}
        return own.post(f"{base}/nodes/{shipments}/steps", json=body).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(add, range(8)))
    assert codes == [200] * 8
    state = ok(client.get(f"{base}/state?wait=1"))
    names = {column["name"] for column in state["nodes"][shipments]["columns"]}
    assert {f"extra_{n}" for n in range(8)} <= names and state["nodes"][shipments]["status"] == "ok"
    ids = [step["id"] for step in state["recipe"]["nodes"][shipments]["steps"]]
    assert len(ids) == len(set(ids)) == 9 and len(cases.get(cid).log()) == 10
