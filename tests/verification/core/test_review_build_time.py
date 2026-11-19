"""A build that runs out of time holds the case lock: the time must be bounded as a whole, not
per try of the search for the longest run of steps that works."""

from __future__ import annotations

import time

from app import engine, nodes
from tests.helpers import add_step, add_table, status


def test_a_join_that_explodes_gives_up_within_twice_the_limit(case, monkeypatch):
    rows = [["k", str(n)] for n in range(30000)]
    left = add_table(case, "l", ["key", "a"], rows)
    right = add_table(case, "r", ["key", "b"], rows)
    engine.statuses(case)
    joined = nodes.add_node(case, "join", [left, right], {"how": "inner", "on": [{"left": "key", "right": "key"}]})
    steps_added = 0
    recipe = case.recipe  # the steps are put into the recipe without building the table each time
    draft = {**recipe, "nodes": {**recipe["nodes"], joined: {**recipe["nodes"][joined], "steps": [
        {"id": f"s{90 + n}", "op": "formula", "params": {"name": f"c{n}", "expr": "1"}, "auto": False, "enabled": True} for n in range(15)
    ]}}}
    case.commit("fifteen steps", lambda target: target["nodes"].update(draft["nodes"]))
    case.memo.pop("engine", None)
    monkeypatch.setattr(engine, "BUILD_LIMIT_S", 1.0)
    started = time.monotonic()
    found = status(case, joined)
    took = time.monotonic() - started
    assert found["status"] == "error" and "took longer than" in found["error"]["message"] and "(AUGER_BUILD_SECONDS)" in found["error"]["message"]
    assert took < 3.5, f"the case was held for {took:.1f} s: one limit per try"
    started = time.monotonic()
    assert status(case, joined)["status"] == "error"
    assert time.monotonic() - started < 0.5, "a build that ran out of time is not tried again by every look at it"


def test_a_step_that_breaks_on_the_data_still_leaves_the_table_before_it(case):
    nid = add_table(case, "t", ["a"], [["1"], ["0"], ["x"]])
    add_step(case, nid, "formula", name="b", expr="1")
    add_step(case, nid, "formula", name="c", expr="CAST(a AS INTEGER)")
    add_step(case, nid, "formula", name="d", expr="2")
    found = status(case, nid)
    assert found["status"] == "error" and found["rows"] == 3
    assert [column["name"] for column in found["columns"]] == ["a", "b"]
    assert len(found["skipped_steps"]) == 1


def test_a_time_limit_holds_for_every_statement_of_its_block(case):
    """A stop that falls between two statements is lost on the next one: the limit must go on
    stopping until the block ends, and stop nothing once it has."""
    import duckdb
    import pytest

    from app.sqlutil import time_limit
    from tests.helpers import SLOW_SQL

    with case.db() as cur:
        started = time.monotonic()
        with pytest.raises(duckdb.InterruptException):
            with time_limit(cur, 0.2) as out_of_time:
                cur.execute("SELECT 1").fetchall()
                time.sleep(0.4)  # the time runs out here, while nothing runs
                cur.execute(SLOW_SQL).fetchall()
        assert out_of_time.is_set() and time.monotonic() - started < 3
        assert cur.execute("SELECT 42").fetchone() == (42,), "the cursor works again at once"
        with time_limit(cur, 5) as out_of_time:
            cur.execute("SELECT 1").fetchall()
        assert not out_of_time.is_set()
