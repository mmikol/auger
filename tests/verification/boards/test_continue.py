"""A table made from the rows at a step ("Continue with this table"): an input named as
{"table", "at"}. It is rebuilt when a step up to there changes and never for a later one; column
renames reach it only when they happen before that step; a join may start in the middle of a path."""

from __future__ import annotations

import math
from collections import Counter

import pytest

from app import engine, nodes, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, names, status, table
from tests.verification.boards.test_boards_kit import DATA, at_keep, builds, path  # noqa: F401 - fixtures

KEPT = at_keep(DATA)
COUNT = {"by": ["carrier"], "aggs": [{"agg": "count"}]}


def counts(found: list[dict]) -> list[tuple]:
    tally = Counter(row["carrier"] for row in found)
    return [(carrier, tally[carrier]) for carrier in ("Harbor", "Kestrel", "Summit", None) if tally[carrier]]


def test_a_table_made_at_a_step_holds_the_rows_as_they_leave_it(case, path):
    start = nodes.add_node(case, "group", [{"table": path.nid, "at": "start"}], COUNT)
    middle = nodes.add_node(case, "group", [{"table": path.nid, "at": path.keep}], COUNT)
    off = nodes.add_node(case, "group", [{"table": path.nid, "at": path.off}], COUNT)
    end = nodes.add_node(case, "group", [path.nid], COUNT)
    assert table(case, start) == counts(DATA) and table(case, middle) == counts(KEPT) != counts(DATA)
    assert table(case, off) == table(case, end) == counts(KEPT)
    made = case.recipe["nodes"]
    assert made[middle]["inputs"] == [path.nid] and made[middle]["at"] == [path.keep] and made[start]["at"] == ["start"]
    assert "at" not in made[end]
    hashes = engine.hashes(case)
    assert hashes[off] == hashes[middle] and len({hashes[middle], hashes[end], hashes[start]}) == 3  # a step that is off changes nothing
    assert nodes.dependents(case.recipe, path.nid) == [start, middle, off, end]


def test_it_is_rebuilt_when_a_step_up_to_there_changes_and_not_for_a_later_one(case, path, builds):
    middle = nodes.add_node(case, "group", [{"table": path.nid, "at": path.keep}], COUNT)
    engine.statuses(case)
    before, was = engine.hashes(case)[middle], table(case, middle)
    del builds[:]
    steps.update_step(case, path.nid, path.double, params={"name": "double", "expr": "units * 3"})  # a later step
    add_step(case, path.nid, "filter", where={"col": "carrier", "op": "=", "value": "Summit"})  # one more at the end
    steps.update_step(case, path.nid, path.off, enabled=True)  # and the one right behind it
    engine.statuses(case)
    assert engine.hashes(case)[middle] == before and table(case, middle) == was and builds == ["shipments"]
    del builds[:]
    steps.update_step(case, path.nid, path.keep, params={"where": {"col": "units", "op": ">", "value": 3}})  # the step itself
    engine.statuses(case)
    assert "shipments_by_carrier" in builds and engine.hashes(case)[middle] != before
    assert table(case, middle) == counts([row for row in DATA if row["units"] > 3])
    steps.add_step(case, path.nid, "filter", {"where": {"col": "weight", "op": ">", "value": 20}}, at=1)  # a new one before it
    assert table(case, middle) == counts([row for row in DATA if row["units"] > 3 and row["weight"] is not None and row["weight"] > 20])
    steps.update_step(case, path.nid, path.keep, enabled=False)  # switched off: the rows before it
    assert table(case, middle) == counts([row for row in DATA if row["weight"] is not None and row["weight"] > 20])
    for _ in range(3):
        case.undo()
    assert table(case, middle) == was


def test_continue_with_the_table_of_a_pivot_board(client, case, path):
    """What the page does: a pivot board at a step, its preview, and "Continue with this table"."""
    base = f"/api/cases/{case.id}/nodes"
    spec = {"rows": ["carrier"], "across": "units", "values": [{"agg": "sum", "col": "weight"}], "total_col": True}
    board = client.post(f"{base}/{path.nid}/steps", json={"op": "view", "params": {"type": "pivot", "spec": spec}, "at": 2}).json()["step_id"]
    shown = client.post(f"{base}/{path.nid}/pivot", json={"spec": spec, "at": board}).json()
    answer = client.post(base, json={**shown["table"], "inputs": [{"table": path.nid, "at": board}]})
    assert answer.status_code == 200, answer.text
    state = answer.json()
    made = state["recipe"]["nodes"][state["id"]]
    assert (made["kind"], made["inputs"], made["at"], made["name"]) == ("pivot", [path.nid], [board], "shipments_pivot")
    assert state["nodes"][state["id"]]["status"] == "ok"
    page = client.get(f"{base}/{state['id']}/rows").json()
    assert page["columns"] == shown["columns"] and [row[1:] for row in page["rows"]] == [row[1:] for row in shown["rows"]]
    assert page["total"] == shown["count"] == 4
    # the board is removed: the table now starts at the step before it, with the same rows
    state = client.delete(f"{base}/{path.nid}/steps/{board}").json()
    assert state["recipe"]["nodes"][made["id"]]["at"] == [path.keep] and state["nodes"][made["id"]]["status"] == "ok"
    assert [row[1:] for row in client.get(f"{base}/{made['id']}/rows").json()["rows"]] == [row[1:] for row in shown["rows"]]
    assert client.post(f"/api/cases/{case.id}/undo", json={}).json()["recipe"]["nodes"][made["id"]]["at"] == [board]


def test_describe_and_other_kinds_take_a_step_too_and_new_settings_keep_it(client, case, path):
    base = f"/api/cases/{case.id}/nodes"
    state = client.post(base, json={"kind": "describe", "inputs": [{"table": path.nid, "at": path.keep}], "params": {}}).json()
    described = state["id"]
    assert [row[0] for row in table(case, described)] == ["id", "carrier", "weight", "units", "day"]  # no "double" yet
    assert table(case, described, "filled")[0] == (len(KEPT),)
    state = client.patch(f"{base}/{described}", json={"params": {"columns": ["units"]}}).json()  # new settings: the same step
    assert state["recipe"]["nodes"][described]["at"] == [path.keep] and table(case, described, "filled") == [(len(KEPT),)]
    state = client.patch(f"{base}/{described}", json={"inputs": [{"table": path.nid, "at": "start"}]}).json()
    assert state["recipe"]["nodes"][described]["at"] == ["start"] and table(case, described, "filled") == [(60,)]
    state = client.patch(f"{base}/{described}", json={"inputs": [path.nid]}).json()  # the whole table again
    assert "at" not in state["recipe"]["nodes"][described]
    copy = nodes.duplicate_node(case, nodes.add_node(case, "count_values", [{"table": path.nid, "at": path.types}], {"columns": ["carrier"]}))
    assert case.recipe["nodes"][copy]["at"] == [path.types] and sum(row[1] for row in table(case, copy)) == 60


def test_a_step_that_is_not_there_is_refused_and_one_that_went_missing_is_said(client, case, path):
    base = f"/api/cases/{case.id}/nodes"
    for inputs in ([{"table": path.nid, "at": "s999"}], [{"table": path.nid, "at": 3}], [{"table": path.nid, "step": path.keep}]):
        answer = client.post(base, json={"kind": "group", "inputs": inputs, "params": COUNT})
        assert answer.status_code == 400, inputs
    assert "no longer in shipments" in client.post(base, json={"kind": "group", "inputs": [{"table": path.nid, "at": "s999"}], "params": COUNT}).json()["error"]["message"]
    with pytest.raises(UserError, match="SQL reads whole tables"):
        nodes.add_node(case, "sql", [{"table": path.nid, "at": path.keep}], {"sql": "SELECT * FROM shipments"})
    assert len(case.recipe["nodes"]) == 1
    middle = nodes.add_node(case, "group", [{"table": path.nid, "at": path.keep}], COUNT)

    def lose(recipe: dict) -> None:  # a recipe written by hand, or by an older build
        recipe["nodes"][middle]["at"] = ["s999"]

    case.commit("lost", lose)
    found = status(case, middle)
    assert found["status"] == "error" and found["rows"] is None
    assert found["error"]["message"] == "shipments_by_carrier was made from a step of shipments that is no longer there. Make it again from shipments."
    assert engine.statuses(case)[path.nid]["status"] == "ok"


def test_deleting_the_step_moves_the_table_to_the_step_before_it(case, path):
    first = nodes.add_node(case, "group", [{"table": path.nid, "at": path.types}], COUNT)
    middle = nodes.add_node(case, "group", [{"table": path.nid, "at": path.keep}], COUNT)
    steps.delete_step(case, path.nid, path.keep)
    assert case.recipe["nodes"][middle]["at"] == [path.types] and table(case, middle) == counts(DATA)
    steps.delete_step(case, path.nid, path.types)
    assert case.recipe["nodes"][middle]["at"] == ["start"] == case.recipe["nodes"][first]["at"]
    assert status(case, middle)["status"] == "ok" and sum(row[1] for row in table(case, middle)) == 60
    case.undo()
    case.undo()
    assert case.recipe["nodes"][middle]["at"] == [path.keep] and table(case, middle) == counts(KEPT)
    steps.reorder_steps(case, path.nid, [path.types, path.off, path.double, path.sort, path.keep])  # moved to the end: it follows
    assert table(case, middle) == counts(KEPT) and case.recipe["nodes"][middle]["at"] == [path.keep]


def test_a_rename_reaches_the_table_only_when_it_happens_before_its_step(case, path):
    spec = {"rows": ["carrier"], "columns": {"col": "units"}, "value": {"agg": "sum", "col": "weight"}}
    middle = nodes.add_node(case, "pivot", [{"table": path.nid, "at": path.keep}], spec)
    whole = nodes.add_node(case, "pivot", [path.nid], spec)
    was = table(case, middle)
    after = steps.add_step(case, path.nid, "rename", {"map": {"carrier": "Carrier name", "weight": "kg"}})  # after the step
    made = case.recipe["nodes"]
    assert made[middle]["params"]["rows"] == [{"col": "carrier"}] and made[middle]["params"]["value"]["col"] == "weight"
    assert made[whole]["params"]["rows"] == [{"col": "Carrier name"}] and made[whole]["params"]["value"]["col"] == "kg"
    assert status(case, middle)["status"] == status(case, whole)["status"] == "ok" and table(case, middle) == was
    assert names(case, middle)[0] == "carrier" and names(case, whole)[0] == "Carrier name"
    steps.delete_step(case, path.nid, after)
    assert case.recipe["nodes"][whole]["params"]["rows"] == [{"col": "carrier"}]
    before = steps.add_step(case, path.nid, "rename", {"map": {"carrier": "Carrier name"}}, at=1)  # before the step
    made = case.recipe["nodes"]
    assert made[middle]["params"]["rows"] == [{"col": "Carrier name"}] == made[whole]["params"]["rows"]
    assert status(case, middle)["status"] == "ok" and table(case, middle) == was and names(case, middle)[0] == "Carrier name"
    steps.update_step(case, path.nid, before, enabled=False)
    assert case.recipe["nodes"][middle]["params"]["rows"] == [{"col": "carrier"}] and status(case, middle)["status"] == "ok"
    steps.update_step(case, path.nid, before, enabled=True)
    assert case.recipe["nodes"][middle]["params"]["rows"] == [{"col": "Carrier name"}] and table(case, middle) == was


def test_a_table_made_at_a_rename_step_follows_when_that_step_is_removed(case, path):
    rename = steps.add_step(case, path.nid, "rename", {"map": {"carrier": "Carrier name"}}, at=2)
    at_it = nodes.add_node(case, "group", [{"table": path.nid, "at": rename}], {"by": ["Carrier name"], "aggs": [{"agg": "count"}]})
    was = table(case, at_it)
    steps.delete_step(case, path.nid, rename)
    made = case.recipe["nodes"][at_it]
    assert made["at"] == [path.keep] and made["params"]["by"] == [{"col": "carrier"}]
    assert status(case, at_it)["status"] == "ok" and table(case, at_it) == was == counts(KEPT)


# ---------------------------------------------------------------- a join in the middle of a path


RATES = [["Kestrel", "1.5"], ["Summit", "2"], ["Harbor", "3"]]


def test_a_join_can_start_from_a_step_in_the_middle_of_a_path(client, case, path, builds):
    rates = add_table(case, "rates", ["carrier", "rate"], RATES, types={"rate": "decimal"})
    body = {"kind": "join", "inputs": [{"table": path.nid, "at": path.keep}, rates], "params": {"on": [{"left": "carrier", "right": "carrier"}], "how": "left"}}
    answer = client.post(f"/api/cases/{case.id}/nodes", json=body)
    assert answer.status_code == 200, answer.text
    joined = answer.json()["id"]
    made = case.recipe["nodes"][joined]
    assert (made["inputs"], made["at"], made["name"]) == ([path.nid, rates], [path.keep, None], "shipments_rates")
    assert names(case, joined) == ["id", "carrier", "weight", "units", "day", "rate"]  # the columns at that step: no "double"
    rate = dict((name, float(value)) for name, value in RATES)
    assert sorted(table(case, joined, "id", "rate"), key=lambda row: int(row[0][1:])) == [(row["id"], rate.get(row["carrier"])) for row in KEPT]
    found = status(case, joined)
    assert found["status"] == "ok" and found["rows"] == len(KEPT) and "grew" not in found
    engine.statuses(case)
    del builds[:]
    steps.update_step(case, path.nid, path.sort, params={"by": [{"col": "weight", "dir": "asc"}]})  # behind the join's step
    engine.statuses(case)
    assert builds == ["shipments"]
    twice = add_table(case, "more_rates", ["carrier", "rate"], [*RATES, ["Kestrel", "9"]])
    nodes.update_node(case, joined, {"inputs": [{"table": path.nid, "at": path.keep}, twice]})
    grown = engine.statuses(case)[joined]
    assert grown["grew"] is True and grown["rows"] == len(KEPT) + sum(row["carrier"] == "Kestrel" for row in KEPT)
    assert status(case, joined)["grew"] is True  # measured against the rows at the step, not the whole table
    both = nodes.add_node(case, "join", [{"table": path.nid, "at": path.types}, {"table": path.nid, "at": path.keep}],
                          {"on": [{"left": "id", "right": "id"}], "how": "inner", "take": ["units"]})  # fmt: skip
    assert case.recipe["nodes"][both]["at"] == [path.types, path.keep] and status(case, both)["rows"] == len(KEPT)
    assert math.isclose(sum(row[0] for row in table(case, both, "units (shipments)")), sum(row["units"] for row in KEPT))
