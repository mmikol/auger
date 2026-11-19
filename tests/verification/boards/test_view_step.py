"""The step "view": a board that shows the table where it stands and changes nothing. Adding,
changing, moving, switching and removing one builds nothing and leaves every hash alone."""

from __future__ import annotations

import pytest

from app import engine, nodes, steps
from app.errors import UserError
from tests.helpers import add_step, names, status
from tests.verification.boards.test_boards_kit import DATA, at_keep, builds, path, rows_at  # noqa: F401 - fixtures

CHART = {"type": "chart", "title": "Units by carrier", "spec": {"type": "bar", "x": {"col": "carrier"}}, "height": 240}


def cuts(case, p) -> dict:
    """The stored table behind every step of the path."""
    return {sid: engine.ensure_at(case, p.nid, sid) for sid in (engine.START, p.types, p.keep, p.off, p.double, p.sort, None)}


@pytest.mark.parametrize("position", [0, 1, 2, 3, 4, 5, None])
def test_a_view_added_anywhere_builds_nothing_and_changes_no_hash(case, path, builds, position):
    before, hash_before, tables = cuts(case, path), engine.hashes(case), status(case, path.nid)
    del builds[:]
    sid = steps.add_step(case, path.nid, "view", CHART, at=position)
    assert engine.hashes(case) == hash_before and status(case, path.nid)["hash"] == tables["hash"]
    assert cuts(case, path) == before and builds == []
    listed = case.recipe["nodes"][path.nid]["steps"]
    assert listed[len(listed) - 1 if position is None else position] == {"id": sid, "op": "view", "params": CHART, "auto": False, "enabled": True}
    place = listed.index(steps.get_step(case.recipe["nodes"][path.nid], sid))
    earlier = listed[place - 1]["id"] if place else engine.START
    assert engine.ensure_at(case, path.nid, sid) == engine.ensure_at(case, path.nid, earlier)  # the rows that flow into it
    assert builds == []


def test_changing_moving_switching_and_removing_a_view_builds_nothing(case, path, builds):
    sid = steps.add_step(case, path.nid, "view", CHART, at=2)
    before, hash_before = cuts(case, path), engine.hashes(case)
    del builds[:]
    steps.update_step(case, path.nid, sid, params={**CHART, "spec": {"type": "line", "x": {"col": "day", "grain": "month"}}})
    steps.update_step(case, path.nid, sid, enabled=False)
    steps.update_step(case, path.nid, sid, enabled=True)
    steps.reorder_steps(case, path.nid, [path.types, path.keep, path.off, path.double, path.sort, sid])
    steps.reorder_steps(case, path.nid, [sid, path.types, path.keep, path.off, path.double, path.sort])
    assert engine.ensure_at(case, path.nid, sid) == before[engine.START]
    steps.delete_step(case, path.nid, sid)
    assert engine.hashes(case) == hash_before and cuts(case, path) == before and builds == []
    assert status(case, path.nid)["status"] == "ok" and names(case, path.nid)[-1] == "double"


def test_a_view_is_no_part_of_the_plan_the_effects_or_a_later_preview(case, path):
    sid = steps.add_step(case, path.nid, "view", CHART, at=2)
    effects = engine.effects(case, path.nid)
    assert sid not in effects and set(effects) == {path.types, path.keep, path.double, path.sort}
    assert effects[path.keep] == {"rows_before": 60, "rows_after": len(at_keep(DATA)), "sentence": "Filter: units > 1"}
    found = engine.preview(case, path.nid, "filter", {"where": {"col": "units", "op": ">", "value": 3}}, step_id=path.keep)
    assert found["ok"] and found["rows_before"] == 60
    assert status(case, path.nid)["skipped_steps"] == [] and status(case, path.nid)["rows"] == len(at_keep(DATA))


def test_the_sentence_of_a_view_is_its_title(case, path):
    sid = steps.add_step(case, path.nid, "view", CHART)
    bare = steps.add_step(case, path.nid, "view", {"type": "pivot"})
    said = status(case, path.nid)["sentences"]
    assert said[sid] == "Units by carrier" and said[bare] == "Pivot table"
    assert steps.get_step(case.recipe["nodes"][path.nid], bare)["params"] == {"type": "pivot", "title": "", "spec": {}, "height": None}
    assert [steps.describe({"op": "view", "params": {"type": kind}}) for kind in steps.VIEW_TYPES] == ["Chart", "Histogram", "Pivot table", "Stats", "Table", "Checks", "Note", "Metric"]
    assert case.log()[-2]["label"] == "shipments: Units by carrier"


@pytest.mark.parametrize(
    "params",
    [
        {"type": "map"}, {}, {"type": "chart", "colour": "red"}, {"type": "chart", "spec": [1]}, {"type": "chart", "title": 5},
        {"type": "chart", "title": "x" * 201}, {"type": "chart", "height": 12}, {"type": "chart", "height": 9000},
        {"type": "chart", "height": 200.5}, {"type": "chart", "height": True},
    ],
)  # fmt: skip
def test_a_view_that_cannot_be_read_is_refused_and_nothing_is_saved(case, path, params):
    rev = case.rev
    with pytest.raises(UserError):
        steps.add_step(case, path.nid, "view", params)
    sid = steps.add_step(case, path.nid, "view", CHART)
    with pytest.raises(UserError):
        steps.update_step(case, path.nid, sid, params=params)
    assert steps.get_step(case.recipe["nodes"][path.nid], sid)["params"] == CHART and case.rev == rev + 1


def test_dragging_the_height_is_saved_without_an_undo_step_and_any_other_change_is_one(case, path):
    sid = steps.add_step(case, path.nid, "view", CHART)
    log, label = len(case.log()), case.history_info()["undo_label"]
    for height in (300, 340, 410):
        steps.update_step(case, path.nid, sid, params={**CHART, "height": height})
    assert steps.get_step(case.recipe["nodes"][path.nid], sid)["params"]["height"] == 410
    assert len(case.log()) == log and case.history_info()["undo_label"] == label  # nothing to undo three times
    steps.update_step(case, path.nid, sid, params={**CHART, "height": 410, "title": "Units"})
    assert len(case.log()) == log + 1 and case.history_info()["undo_label"] == "shipments: Changed a step - Units"
    case.undo()
    assert steps.get_step(case.recipe["nodes"][path.nid], sid)["params"] == {**CHART, "height": 410}
    case.undo()  # the board itself
    assert all(step["id"] != sid for step in case.recipe["nodes"][path.nid]["steps"])
    case.redo()
    assert steps.get_step(case.recipe["nodes"][path.nid], sid)["params"]["type"] == "chart"


def test_a_rename_before_a_view_follows_into_its_spec_and_one_after_it_does_not(case, path):
    spec = {
        "x": {"col": "carrier"}, "series": "units", "measures": [{"kind": "agg", "agg": "sum", "col": "weight"}],
        "filter": {"all": [{"col": "carrier", "op": "=", "value": "carrier"}, {"sql": "carrier = 'x'"}]},
        "rows": ["carrier", {"col": "day", "grain": "month"}], "columns": ["weight", "carrier"], "sort": [{"col": "carrier", "dir": "asc"}],
    }  # fmt: skip
    early = steps.add_step(case, path.nid, "view", {"type": "chart", "spec": spec}, at=1)
    late = steps.add_step(case, path.nid, "view", {"type": "chart", "spec": spec})
    steps.add_step(case, path.nid, "rename", {"map": {"carrier": "Carrier name"}}, at=3)
    listed = case.recipe["nodes"][path.nid]
    assert steps.get_step(listed, early)["params"]["spec"] == spec  # it sits before the rename
    assert steps.get_step(listed, late)["params"]["spec"] == {
        "x": {"col": "Carrier name"}, "series": "units", "measures": [{"kind": "agg", "agg": "sum", "col": "weight"}],
        "filter": {"all": [{"col": "Carrier name", "op": "=", "value": "carrier"}, {"sql": "carrier = 'x'"}]},
        "rows": ["Carrier name", {"col": "day", "grain": "month"}], "columns": ["weight", "Carrier name"],
        "sort": [{"col": "Carrier name", "dir": "asc"}],
    }
    case.undo()
    assert steps.get_step(case.recipe["nodes"][path.nid], late)["params"]["spec"] == spec


def test_a_copy_of_the_table_carries_its_boards(case, path):
    steps.add_step(case, path.nid, "view", CHART, at=2)
    copy = nodes.duplicate_node(case, path.nid)
    views = [step for step in case.recipe["nodes"][copy]["steps"] if step["op"] == "view"]
    assert [step["params"] for step in views] == [CHART] and status(case, copy)["rows"] == len(at_keep(DATA))


# ---------------------------------------------------------------- over HTTP


def ok(answer) -> dict:
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_a_board_is_added_changed_moved_switched_and_removed_with_the_step_routes(client, case, path, builds):
    base = f"/api/cases/{case.id}/nodes/{path.nid}"
    cuts(case, path)  # the table behind every step is there already
    del builds[:]
    state = ok(client.post(f"{base}/steps", json={"op": "view", "params": {"type": "histogram", "spec": {"col": "weight"}}, "at": 2}))
    sid = state["step_id"]
    assert [step["id"] for step in state["recipe"]["nodes"][path.nid]["steps"]] == [path.types, path.keep, sid, path.off, path.double, path.sort]
    assert state["nodes"][path.nid]["sentences"][sid] == "Histogram" and state["nodes"][path.nid]["status"] == "ok"
    state = ok(client.patch(f"{base}/steps/{sid}", json={"params": {"type": "histogram", "title": "Weights", "spec": {"col": "weight"}, "height": 180}}))
    assert state["nodes"][path.nid]["sentences"][sid] == "Weights"
    state = ok(client.patch(f"{base}/steps/{sid}", json={"enabled": False}))
    assert state["recipe"]["nodes"][path.nid]["steps"][2]["enabled"] is False
    order = [path.types, sid, path.keep, path.off, path.double, path.sort]
    state = ok(client.post(f"{base}/steps/reorder", json={"order": order}))
    assert [step["id"] for step in state["recipe"]["nodes"][path.nid]["steps"]] == order
    assert ok(client.get(f"{base}/rows", params={"at": sid, "limit": 0}))["total"] == 60  # the rows that flow into the board
    assert ok(client.get(f"{base}/columns", params={"at": sid}))["rows"] == 60
    bad = client.post(f"{base}/steps", json={"op": "view", "params": {"type": "gauge"}})
    assert bad.status_code == 400 and "not a kind of view" in bad.json()["error"]["message"]
    state = ok(client.delete(f"{base}/steps/{sid}"))
    assert all(step["op"] != "view" for step in state["recipe"]["nodes"][path.nid]["steps"])
    assert ok(client.post(f"/api/cases/{case.id}/undo", json={}))["label"] == "shipments: Removed the step - Weights"
    assert builds == []
