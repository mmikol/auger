"""Several requests change the same case at once: every one lands whole or not at all."""

from __future__ import annotations

import threading

import pytest

from app import cases, steps
from app.errors import NotFound
from tests.helpers import add_table


def _together(calls):
    """Run the calls at the same moment, each in a thread; returns what each gave."""
    gate, results = threading.Barrier(len(calls)), [None] * len(calls)

    def run(position, call):
        gate.wait()
        results[position] = call()

    threads = [threading.Thread(target=run, args=(position, call)) for position, call in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    return results


def test_changes_made_at_once_all_land(client):
    cid = client.post("/api/cases", json={"name": "Busy"}).json()["case"]["id"]
    case = cases.get(cid)
    nid = add_table(case, "t", ["a"], [["1"], ["2"]])
    depth = len(case._undo)

    def add(n):
        body = {"op": "formula", "params": {"name": f"c{n}", "expr": str(n)}}
        return lambda: client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json=body).status_code

    def note(n):
        return lambda: client.put(f"/api/cases/{cid}/docs/notes", json={"n": n}).status_code

    answers = _together([*(add(n) for n in range(24)), *(note(n) for n in range(8))])
    assert answers == [200] * 32
    names = [step["params"]["name"] for step in case.recipe["nodes"][nid]["steps"]]
    assert sorted(names) == sorted(f"c{n}" for n in range(24))
    assert len(case._undo) == depth + 24 and len({step["id"] for step in case.recipe["nodes"][nid]["steps"]}) == 24
    cases.close_all()
    again = cases.get(cid)
    assert again.recipe == case.recipe and len(again._undo) == depth + 24
    assert again.get_doc("notes")["n"] in range(8)
    assert len(client.get(f"/api/cases/{cid}/state?wait=1").json()["nodes"][nid]["columns"]) == 25


def test_of_two_changes_against_the_same_revision_one_lands(client):
    cid = client.post("/api/cases", json={"name": "Two windows"}).json()["case"]["id"]
    case = cases.get(cid)
    nid = add_table(case, "t", ["a"], [["1"], ["2"]])
    for round_ in range(15):
        rev = str(case.rev)

        def add(n):
            body = {"op": "formula", "params": {"name": f"r{round_}_{n}", "expr": "1"}}
            return lambda: client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json=body, headers={"X-Rev": rev}).status_code

        assert sorted(_together([add(0), add(1), add(2)])) == [200, 409, 409]
    assert len(case.recipe["nodes"][nid]["steps"]) == 15


def test_a_change_that_arrives_after_its_case_was_deleted_writes_nothing(case):
    nid = add_table(case, "t", ["a"], [["1"]])
    folder = case.dir
    cases.delete(case.id)
    with pytest.raises(NotFound):
        steps.add_step(case, nid, "formula", {"name": "b", "expr": "1"})
    with pytest.raises(NotFound):
        case.put_doc("notes", {"text": "late"})
    assert not folder.exists()
