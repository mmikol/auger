"""Switching a rename step off and on again leads back to the recipe there was, also when the
table does not work while the step is off (a typed formula further on names the new name) and
the tables built from it cannot be read meanwhile."""

from __future__ import annotations

from app import engine, nodes, steps
from tests.helpers import add_step, add_table, table


def _built(case):
    return {nid: (engine.node_status(case, nid)["status"], table(case, nid)) for nid in case.recipe["nodes"]}


def test_a_rename_switched_off_and_on_leaves_what_is_built_from_it_as_it_was(case):
    source = add_table(case, "t", ["a", "b"], [["x", "1"], ["y", "2"], ["x", "3"]], types={"b": "int"})
    rename = add_step(case, source, "rename", map={"a": "a1"})
    add_step(case, source, "formula", name="c", expr='upper("a1")')  # typed by hand: never rewritten
    add_step(case, source, "sort", by=[{"col": "a1"}])
    summary = nodes.add_node(case, "group", [source], {"by": ["c", "a1"], "aggs": [{"agg": "sum", "col": "b", "name": "total"}]})
    add_step(case, summary, "filter", where={"col": "a1", "op": "not_blank"})
    again = nodes.add_node(case, "group", [summary], {"by": ["a1"], "aggs": [{"agg": "count", "name": "n"}]})
    add_step(case, again, "sort", by=[{"col": "a1", "dir": "desc"}])
    recipe, built = case.recipe["nodes"], _built(case)
    assert all(status == "ok" for status, _ in built.values())

    steps.update_step(case, source, rename, enabled=False)
    assert engine.node_status(case, source)["status"] == "error"  # the formula names a1
    assert engine.node_status(case, summary)["status"] in ("error", "blocked")
    steps.update_step(case, source, rename, enabled=True)

    def plain(found):  # the notes left next to typed SQL are not part of what a table is
        return {nid: {**node, "steps": [{k: v for k, v in step.items() if k != "renamed"} for step in node["steps"]]} for nid, node in found.items()}

    assert plain(case.recipe["nodes"]) == plain(recipe)
    assert _built(case) == built
