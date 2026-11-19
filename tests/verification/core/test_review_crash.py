"""The app is stopped (killed, power cut) between the two files of one change: history.json is
saved, recipe.json is not yet. When the case is opened again the change is finished, so the recipe
and its undo and redo steps agree and no step is lost."""

from __future__ import annotations

import os

import pytest

import app.case as case_module
from app import cases
from app.case import Case
from tests.helpers import add_step, add_table


class Stopped(BaseException):
    """Stands for the process ending: nothing after it runs, and no handler tidies up."""


def _stop_before_recipe(monkeypatch: pytest.MonkeyPatch) -> None:
    """From now on the app 'dies' at the moment it would put a new recipe.json in place."""
    real = os.replace

    def replace(source, target):
        if str(target).endswith("recipe.json"):
            raise Stopped()
        return real(source, target)

    monkeypatch.setattr(case_module.os, "replace", replace)


def _reopened(case: Case, monkeypatch: pytest.MonkeyPatch) -> Case:
    monkeypatch.undo()
    cases.close_all()
    return Case(case.dir)


def _table(case: Case) -> str:
    return add_table(case, "t", ["a", "b"], [["1", "x"], ["2", "y"], ["3", "z"]])


def test_a_step_cut_off_between_the_two_files_is_finished_and_keeps_the_history(case, monkeypatch):
    nid = _table(case)
    add_step(case, nid, "sort", by=[{"col": "a", "dir": "desc"}])
    add_step(case, nid, "formula", name="c", expr="1")
    case.undo()  # one step waits on the redo side
    before = case.recipe
    folder = case.dir
    _stop_before_recipe(monkeypatch)
    with pytest.raises(Stopped):
        add_step(case, nid, "formula", name="d", expr="2")
    again = _reopened(case, monkeypatch)
    ops = [step["params"].get("name") for step in again.recipe["nodes"][nid]["steps"]]
    assert ops == [None, "d"], "the step that was being saved is there"
    assert again.history_info()["can_redo"] is False
    assert again.undo() is not None
    assert again.recipe["nodes"] == before["nodes"], "one undo leads to the state before it, not to a copy of the same"
    assert again.redo() is not None
    assert [step["params"].get("name") for step in again.recipe["nodes"][nid]["steps"]] == [None, "d"]
    assert not list(folder.glob(".*.tmp")), "nothing half-written is left in the folder"


def test_an_undo_cut_off_between_the_two_files_loses_no_step(case, monkeypatch):
    nid = _table(case)
    add_step(case, nid, "sort", by=[{"col": "a", "dir": "desc"}])
    first = case.recipe
    add_step(case, nid, "formula", name="c", expr="1")
    second = case.recipe
    depth = len(case._undo)
    _stop_before_recipe(monkeypatch)
    with pytest.raises(Stopped):
        case.undo()
    again = _reopened(case, monkeypatch)
    assert again.recipe["nodes"] == first["nodes"], "the undo that was being saved is done"
    assert (len(again._undo), len(again._redo)) == (depth - 1, 1)
    assert again.redo() is not None
    assert again.recipe["nodes"] == second["nodes"]
    assert again.undo() is not None and again.undo() is not None, "the step before is still there to go back to"


def test_layout_saved_after_a_change_is_not_taken_for_a_cut_off_change(case):
    nid = _table(case)
    add_step(case, nid, "sort", by=[{"col": "a", "dir": "desc"}])
    from app import nodes

    nodes.update_node(case, nid, {"pos": {"x": 5, "y": 7}, "note": "mine"})
    saved, depth = case.recipe, len(case._undo)
    cases.close_all()
    again = Case(case.dir)
    assert again.recipe == saved and len(again._undo) == depth


def test_a_disk_that_is_full_changes_nothing(case, monkeypatch):
    nid = _table(case)
    add_step(case, nid, "sort", by=[{"col": "a", "dir": "desc"}])
    saved, on_disk = case.recipe, (case.dir / "history.json").read_bytes()
    real = case_module._staged

    def full(path, data):
        if path.name == "history.json":
            raise OSError(28, "No space left on device")
        return real(path, data)

    monkeypatch.setattr(case_module, "_staged", full)
    with pytest.raises(OSError):
        add_step(case, nid, "formula", name="c", expr="1")
    assert case.recipe is saved
    monkeypatch.undo()
    assert (case.dir / "history.json").read_bytes() == on_disk
    assert not list(case.dir.glob(".*.tmp"))
    again = Case(case.dir)
    assert again.recipe == saved


def test_a_full_disk_is_said_in_plain_words_and_nothing_changes(client, monkeypatch):
    cid = client.post("/api/cases", json={"name": "Full"}).json()["case"]["id"]
    case = cases.get(cid)
    nid = _table(case)
    saved = case.recipe
    real = case_module._staged

    def full(path, data):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(case_module, "_staged", full)
    answer = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "formula", "params": {"name": "c", "expr": "1"}})
    assert answer.status_code == 507
    error = answer.json()["error"]
    assert "disk is full" in error["message"] and "Nothing saved before is lost" in error["hint"]
    notes = client.put(f"/api/cases/{cid}/docs/notes", json={"text": "typed"})
    assert notes.status_code == 507 and "disk is full" in notes.json()["error"]["message"]
    monkeypatch.setattr(case_module, "_staged", real)
    assert case.recipe is saved
    assert client.get(f"/api/cases/{cid}/state").json()["recipe"]["nodes"][nid]["steps"] == []
    assert client.put(f"/api/cases/{cid}/docs/notes", json={"text": "typed"}).status_code == 200


def test_a_data_folder_that_cannot_be_written_is_said_in_plain_words(client, monkeypatch):
    cid = client.post("/api/cases", json={"name": "Locked"}).json()["case"]["id"]

    def refused(path, data):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(case_module, "_staged", refused)
    answer = client.put(f"/api/cases/{cid}/docs/notes", json={"text": "typed"})
    assert answer.status_code == 507
    assert "cannot write to its data folder" in answer.json()["error"]["message"]


def test_a_database_held_by_another_auger_is_not_taken_for_a_damaged_one(case, monkeypatch):
    import duckdb

    nid = _table(case)
    case.close()
    database = case.dir / "db.duckdb"
    size = database.stat().st_size

    def held(*args, **kwargs):
        raise duckdb.IOException('IO Error: Could not set lock on file "db.duckdb": Conflicting lock is held in python (PID 1)')

    monkeypatch.setattr(case_module, "connect", held)
    with pytest.raises(case_module.UserError) as refusal:
        case.cursor()
    assert "another Auger" in refusal.value.message and refusal.value.status == 409
    assert database.stat().st_size == size, "the other one's database is left alone"
    monkeypatch.undo()
    from app import engine

    assert engine.node_status(case, nid)["status"] == "ok"


def test_a_database_with_a_damaged_block_is_thrown_away_and_built_again(client):
    """db.duckdb opens (its first blocks are whole) but a block further on is damaged: the first
    read of it says so in plain words, and from then on everything is built again from the files."""
    import io
    import os

    from app import engine, ingest

    cid = client.post("/api/cases", json={"name": "Damaged"}).json()["case"]["id"]
    case = cases.get(cid)
    lines = "id,name,units\n" + "".join(f"{n},name {n % 97},{n % 13}\n" for n in range(40000))
    nid = ingest.add_files(case, [("t.csv", io.BytesIO(lines.encode()))])["added"][0]
    total = case.query(f"SELECT sum(units), count(*) FROM {engine.ensure(case, nid)}")[1][0]
    cases.close_all()
    database = cases.root() / cid / "db.duckdb"
    data = bytearray(database.read_bytes())
    for at in range(4096 * 3, len(data) - 4096, 8192):  # every other block after the headers
        data[at : at + 4096] = os.urandom(4096)
    database.write_bytes(bytes(data))

    answers = [client.get(f"/api/cases/{cid}/state?wait=1") for _ in range(2)]
    refused = [answer for answer in answers if answer.status_code != 200]
    assert answers[-1].status_code == 200 and len(refused) <= 1
    for answer in refused:
        assert answer.status_code == 503 and "Nothing is lost" in answer.json()["error"]["message"]
    case = cases.get(cid)
    for attempt in range(2):
        try:
            assert case.query(f"SELECT sum(units), count(*) FROM {engine.ensure(case, nid)}")[1][0] == total
            break
        except case_module.UserError as error:
            assert error.code == "damaged" and attempt == 0
    assert answers[-1].json()["nodes"][nid]["rows"] == 40000


def test_a_damaged_database_is_told_from_one_that_is_in_use():
    import duckdb

    from app.sqlutil import damaged

    assert damaged(duckdb.IOException("IO Error: Corrupt database file: computed checksum 1 does not match stored checksum 2 in block at location 798720"))
    assert damaged(duckdb.IOException('IO Error: Could not read enough bytes from file "/data/cases/c_1/db.duckdb": attempted to read 5 bytes'))
    assert not damaged(duckdb.IOException('IO Error: Could not read enough bytes from file "/tmp/spool.csv"'))
    assert not damaged(duckdb.ConversionException("Conversion Error: Could not convert string 'x' to INT32"))
