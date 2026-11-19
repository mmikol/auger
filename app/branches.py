"""Branch (agent page, SPEC 47; the owner, 2026-11-18 22:55, said "yes" to a plain Branch on every node).

A branch is a table of the kind `branch` (app/nodes.py, app/ops_combine.py) that reads another table as it leaves one of
its nodes: `at` = that step's id, START for the table as read, none for the whole table (End). It is made through
POST C/nodes like any table (named "<source>_branch", then _branch_2 ...; ONE undo step); the engine rebuilds it when a
step up to `at` changes and never for a later one. This module adds what deleting a step that tables read at needs, and
how a code cell names a table read at a step.

    made_at(recipe, nid, step_ids) -> [table ids]   the tables that read table `nid` at one of these steps, recipe order
    delete_steps_with_tables(case, nid, step_ids) -> [table ids removed]
        The steps, every table read at one of them and every table built from those, as ONE undo step. (Deleting the
        steps alone - DELETE .../steps/{sid}, POST .../steps/delete - hangs such tables on the nearest step above that
        stays.)
    at_reference(recipe, nid, spot) -> str
        The name script.sql gives the query that holds table `nid` as it leaves `spot` (a step id or START): "<table>:
        start", "<table>: step 3", "<table>: <the step's own name>", the table's own name for its last step; a step that
        is off or a view leaves the rows as the step before it.
"""

from __future__ import annotations

from typing import Any

from app import arrange, engine, nodes, steps
from app.case import Case
from app.errors import UserError
from app.nodes import START, get_node


def _ids(items: Any) -> list[str]:
    if not isinstance(items, list) or not items or not all(isinstance(item, str) for item in items):
        raise UserError("Pick the nodes.")
    return list(dict.fromkeys(items))


def made_at(recipe: dict, nid: str, step_ids: list[str]) -> list[str]:
    wanted = set(step_ids)
    out = []
    for other, node in recipe["nodes"].items():
        if other == nid or not node.get("at"):
            continue
        if any(source == nid and spot in wanted for source, spot in zip(node["inputs"], node["at"])):
            out.append(other)
    return out


def delete_steps_with_tables(case: Case, nid: str, step_ids: Any) -> list[str]:
    picked = _ids(step_ids)
    with case.lock:
        recipe = case.recipe
        node = get_node(recipe, nid)
        doomed = [steps.get_step(node, sid) for sid in picked]
        made = made_at(recipe, nid, picked)
        built: list[str] = []
        for other in made:
            built += [more for more in nodes.dependents(recipe, other) if more not in made and more not in built and more != nid]
        gone = [other for other in recipe["nodes"] if other in made or other in built]
        renamed = any(step["op"] == "rename" for step in doomed)
        ids = {step["id"] for step in doomed}

        def mutate(draft: dict) -> list[str]:
            listed = draft["nodes"][nid]["steps"]
            draft["nodes"][nid]["steps"] = [step for step in listed if step["id"] not in ids]
            for other in gone:
                del draft["nodes"][other]
            nodes.relink_queries(draft)
            if renamed:
                engine.follow_renames(case, draft, nid)
            return gone

        what = f"step {_place(node, doomed[0])}" if len(doomed) == 1 else f"{len(doomed):,} steps"
        tables = f"{len(gone):,} {'table' if len(gone) == 1 else 'tables'}"
        return case.commit(f"{node['name']}: Removed {what} and {tables}", mutate)


def _place(node: dict, step: dict) -> int:
    return node["steps"].index(step) + 1


def at_reference(recipe: dict, nid: str, spot: str | None) -> str:
    node = recipe["nodes"][nid]
    name = node["name"]
    listed = node["steps"]
    index = next((i for i, step in enumerate(listed) if step["id"] == spot), None)
    while index is not None and (listed[index].get("enabled") is False or listed[index]["op"] == steps.VIEW):
        index = index - 1 if index > 0 else None   # off, or a view: the rows as the step before leaves them
    if index is None:
        return f"{name}: start" if listed else name
    runs = [i for i, step in enumerate(listed) if step.get("enabled") is not False and step["op"] != steps.VIEW]
    if index == runs[-1]:
        return name   # the last step that runs: its query is the table itself
    return arrange.sql_name(listed[index], name) or f"{name}: step {index + 1}"


__all__ = ["START", "at_reference", "delete_steps_with_tables", "made_at"]
