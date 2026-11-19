"""Backend gaps of the Data view over HTTP: the state carries every step's sentence, the effects
carry the cells a step changed, a change to a step is previewed where it stands, and the columns
of a table can be asked for at any position - before the first step and at a step that fails."""

from __future__ import annotations

import pytest

from app import cases, engine, profile, steps
from tests.helpers import add_step, add_table
from tests.verification.rows_api.test_rows_kit import ask, get, post, refused

HEADER = ["id", "carrier", "units", "delivered_date", "promised_date"]
ROWS = [
    ["S1", "KESTREL", "10", "2026-03-04", "2026-03-02"],
    ["S2", "Kestrel ", "5", "2026-03-01", "2026-03-02"],
    ["S3", "kestrel", "", "2026-03-09", "2026-03-09"],
    ["S4", "Summit", "n/a", "", "2026-03-05"],
    ["S5", "KESTREL", "7", "2026-03-08", "2026-03-03"],
]
LATE = {"sql": '"delivered_date" > "promised_date"'}


@pytest.fixture
def made(client) -> dict:
    case = cases.create("Gaps")
    nid = add_table(case, "shipments", HEADER, ROWS, {"units": "int", "delivered_date": "date", "promised_date": "date"})
    return {"case": case, "id": case.id, "nid": nid, "typed": case.recipe["nodes"][nid]["steps"][0]["id"]}


def test_every_state_carries_the_sentence_of_every_step(client, made) -> None:
    cid, nid = made["id"], made["nid"]
    added = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "filter", "params": {"where": LATE}}).json()
    sid = added["step_id"]
    sentence = "Filter: delivered_date > promised_date"
    assert added["nodes"][nid]["sentences"][sid] == sentence
    assert sentence in str(added["history"])
    state = get(client, cid, "state")
    assert state["nodes"][nid]["sentences"] == {
        made["typed"]: "Cast type: units to integer, delivered_date to date, promised_date to date",
        sid: sentence,
    }
    assert [step["id"] for step in state["recipe"]["nodes"][nid]["steps"]] == list(state["nodes"][nid]["sentences"])
    log = get(client, cid, "log")["log"]
    assert any(entry["label"] == f"shipments: {sentence}" for entry in log)
    undone = client.post(f"/api/cases/{cid}/undo").json()
    assert list(undone["nodes"][nid]["sentences"]) == [made["typed"]]


def test_effects_carry_cells_and_sentences(client, made) -> None:
    cid, nid = made["id"], made["nid"]
    tidy = add_step(made["case"], nid, "text", cols=["carrier"], fn="trim")
    same = add_step(made["case"], nid, "replace", find="kestrel", **{"with": "Kestrel"}, cols=["carrier"])
    kept = add_step(made["case"], nid, "filter", where=LATE)
    effects = get(client, cid, f"nodes/{nid}/steps/effects")["effects"]
    assert effects[made["typed"]]["cells"] == 1  # "n/a" is no whole number
    assert effects[tidy] == {"rows_before": 5, "rows_after": 5, "sentence": "Trim carrier", "cells": 1}
    assert effects[same]["cells"] == 3  # KESTREL twice and kestrel; "Kestrel" reads the same before and after
    assert effects[kept] == {"rows_before": 5, "rows_after": 2, "sentence": "Filter: delivered_date > promised_date"}


def test_a_preview_with_step_id_previews_the_change_in_place(client, made) -> None:
    cid, nid = made["id"], made["nid"]
    same = add_step(made["case"], nid, "replace", find="KESTREL", **{"with": "Kestrel"}, cols=["carrier"], case_sensitive=True)
    add_step(made["case"], nid, "filter", where=LATE)
    params = {"find": "kestrel", "with": "Kestrel", "cols": ["carrier"]}
    plain = post(client, cid, f"nodes/{nid}/steps/preview", {"op": "replace", "params": params})
    assert (plain["rows_before"], plain["changed"]) == (2, 0)  # without step_id: a new step at the end, as before
    for body in ({"op": "replace", "params": params, "step_id": same}, {"params": params, "step_id": same}):
        found = post(client, cid, f"nodes/{nid}/steps/preview", body)
        assert found["ok"] and (found["rows_before"], found["rows_after"], found["changed"]) == (5, 5, 3)
        assert {example["before"] for example in found["examples"]} == {"KESTREL", "kestrel"}
    gone = client.post(f"/api/cases/{cid}/nodes/{nid}/steps/preview", json={"params": params, "step_id": "s999"})
    assert gone.status_code == 404 and "no longer exists" in gone.json()["error"]["message"]


def test_columns_at_a_position(client, made) -> None:
    cid, nid, case = made["id"], made["nid"], made["case"]
    double = add_step(case, nid, "formula", name="double", expr="units * 2")
    used = add_step(case, nid, "filter", where={"col": "double", "op": ">", "value": 10})
    last = add_step(case, nid, "drop_columns", cols=["carrier"])
    now = get(client, cid, f"nodes/{nid}/columns")
    assert [column["name"] for column in now["columns"]] == ["id", "units", "delivered_date", "promised_date", "double"]
    assert (now["rows"], now["stopped_at"]) == (2, None)
    start = get(client, cid, f"nodes/{nid}/columns", at="start")
    assert [(column["name"], column["family"]) for column in start["columns"]] == [(name, "text") for name in HEADER]
    assert (start["rows"], start["stopped_at"]) == (5, None)
    after = get(client, cid, f"nodes/{nid}/columns", at=double)
    assert [column["name"] for column in after["columns"]] == [*HEADER, "double"] and after["stopped_at"] is None
    steps.update_step(case, nid, double, enabled=False)
    for at in (used, last):
        stopped = get(client, cid, f"nodes/{nid}/columns", at=at)
        assert [column["name"] for column in stopped["columns"]] == HEADER
        assert (stopped["rows"], stopped["stopped_at"]) == (5, used)
    assert "no longer exists" in refused(ask(client, cid, f"nodes/{nid}/columns", at="s999"), 404)


def test_start_and_a_failing_step_work_wherever_at_is_taken(client, made) -> None:
    cid, nid, case = made["id"], made["nid"], made["case"]
    double = add_step(case, nid, "formula", name="double", expr="units * 2")
    used = add_step(case, nid, "filter", where={"col": "double", "op": ">", "value": 10})
    rows = get(client, cid, f"nodes/{nid}/rows", at="start")
    assert [column["name"] for column in rows["columns"]] == HEADER
    assert [line[1:] for line in rows["rows"]] == ROWS
    profile = get(client, cid, f"nodes/{nid}/profile", at="start")
    assert profile["rows"] == 5 and [column["family"] for column in profile["columns"]] == ["text"] * 5
    steps.update_step(case, nid, double, enabled=False)
    stopped = get(client, cid, f"nodes/{nid}/rows", at=used)
    assert [column["name"] for column in stopped["columns"]] == HEADER and stopped["total"] == 5
    assert get(client, cid, f"nodes/{nid}/profile", at=used)["rows"] == 5
    assert get(client, cid, f"nodes/{nid}/values", at="start", col="carrier")["distinct"] == 4


def test_round_split_points_for_a_number_column(client, made) -> None:
    cid, nid, case = made["id"], made["nid"], made["case"]
    wide = add_table(case, "weights", ["kg"], [[str(number * 37 % 1000)] for number in range(400)], {"kg": "int"})
    found = get(client, cid, f"nodes/{wide}/bins", col="KG")
    with case.db() as cur:
        assert found == {"col": "kg", "edges": profile.bins(cur, engine.ensure(case, wide), "kg", 5)}
    assert found["edges"] == sorted(set(found["edges"])) and 3 <= len(found["edges"]) <= 5
    assert all(edge % 50 == 0 for edge in found["edges"])  # round numbers, not 197 and 403
    assert len(get(client, cid, f"nodes/{wide}/bins", col="kg", n=3)["edges"]) < len(found["edges"])
    assert "is not a number, so it cannot be cut into ranges" in refused(ask(client, cid, f"nodes/{nid}/bins", col="carrier"))
    assert 'The column "nope" no longer exists in shipments.' in refused(ask(client, cid, f"nodes/{nid}/bins", col="nope"))
    assert "Pick a column." in refused(ask(client, cid, f"nodes/{nid}/bins"))
    for wrong in ("many", "1", "51", "2.5"):
        assert "whole number from 2 to 50" in refused(ask(client, cid, f"nodes/{wide}/bins", col="kg", n=wrong))
    catalog = client.get("/api/catalog").json()
    group = next(entry for entry in catalog["nodes"] if entry["kind"] == "group")
    assert group["fields"][0]["bands"] == "nodes/{nid}/bins"


def test_a_summary_with_a_share_and_a_stack_with_a_mapping_over_http(client, made) -> None:
    cid, nid, case = made["id"], made["nid"], made["case"]
    late = {"col": "delivered_date", "op": ">", "value": "2026-03-03"}
    body = {"kind": "group", "inputs": [nid], "params": {"by": [{"col": "carrier"}], "aggs": [{"kind": "share", "where": late}]}}
    added = client.post(f"/api/cases/{cid}/nodes", json=body).json()
    summary = added["id"]
    assert added["recipe"]["nodes"][summary]["params"]["aggs"] == [
        {"name": "share where delivered_date > 2026-03-03", "kind": "share", "where": late, "format": "percent"}
    ]
    rows = get(client, cid, f"nodes/{summary}/rows")["rows"]
    assert sorted(line[1:] for line in rows) == [["KESTREL", 1.0], ["Kestrel ", 0.0], ["Summit", 0.0], ["kestrel", 1.0]]
    unknown = client.post(f"/api/cases/{cid}/nodes", json={**body, "params": {"by": [], "aggs": [{"kind": "p90"}]}})
    assert "a total, an average" in refused(unknown) and "% of rows where" in refused(unknown)
    other = add_table(case, "returns", ["ref", "hauler"], [["R1", "Osprey"]])
    stack = {"kind": "append", "inputs": [nid, other], "params": {"mapping": {"carrier": {other: "hauler"}, "id": {other: "ref"}}}}
    stacked = client.post(f"/api/cases/{cid}/nodes", json=stack).json()
    assert stacked["recipe"]["nodes"][stacked["id"]]["params"] == {"by": "name", "mapping": stack["params"]["mapping"], "columns": "all", "label": True}
    page = get(client, cid, f"nodes/{stacked['id']}/rows")
    assert [column["name"] for column in page["columns"]] == [*HEADER, "source_table"]
    assert page["rows"][-1][1:] == ["R1", "Osprey", None, None, None, "returns"]


def test_the_table_before_its_first_step_can_be_read_after_a_cell_was_typed_by_hand(client, made) -> None:
    cid, nid = made["id"], made["nid"]
    first = get(client, cid, f"nodes/{nid}/rows")["rows"][0][0]
    post(client, cid, f"nodes/{nid}/edits", {"edits": [{"rid": first, "col": "carrier", "value": "Kestrel Logistics"}]})
    assert get(client, cid, f"nodes/{nid}/rows")["rows"][0][2] == "Kestrel Logistics"
    start = get(client, cid, f"nodes/{nid}/rows", at="start")
    assert [line[1:] for line in start["rows"]] == ROWS and not start["edited"]
