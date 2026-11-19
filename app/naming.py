"""The names of aggregation columns across versions (SPEC 31).

Since 2026-11-18 a Group by or a Pivot table names a new number in SQL / pandas style (sum_units, mean_late,
count: app/measures.py NAMING 2). Before, it used words ("Total units", "Average late", "Rows"). Those names are
data: later steps, formulas and code name them. So a recipe saved before the change keeps them:

    pin_old_names(recipe) -> bool   when the recipe has no "naming" key (saved before), every table whose column
                                    names are worked out when it is built (a Group by with "for every column"
                                    numbers, a Pivot table with more than one number; also the form such a table was
                                    made from when it became Python code) gets `"naming": 1` in its params, and the
                                    recipe gets "naming": NAMING. True when anything changed.

A Group by keeps the name of each of its listed numbers in its params anyway (nodes._clean_group); the pin covers
the names that are not stored. app/case.py calls this when a recipe is opened, undone to or redone to; a table
edited later keeps its pin (nodes.update_node), new tables are named the new way. Nothing else changes: the same
rows and values, under the same names.
"""

from __future__ import annotations

from typing import Any

from app.measures import NAMING

KEY = "naming"


def _named_when_built(kind: Any, params: Any) -> bool:
    """True for a table whose column names come from measures.part_name when it is built."""
    if not isinstance(params, dict):
        return False
    if kind == "group":
        return bool(params.get("each"))
    if kind == "pivot":
        return bool(params.get("more"))
    return False


def pin_old_names(recipe: Any) -> bool:
    """Pin NAMING 1 on the tables of a recipe saved before SPEC 31 (see the module docstring)."""
    if not isinstance(recipe, dict) or recipe.get(KEY) is not None or not isinstance(recipe.get("nodes"), dict):
        return False
    for node in recipe["nodes"].values():
        if not isinstance(node, dict):
            continue
        made = node.get("from") if node.get("kind") == "python" else node  # a table turned into code keeps its form in "from"
        if isinstance(made, dict) and _named_when_built(made.get("kind"), made.get("params")) and KEY not in made["params"]:
            made["params"][KEY] = 1
    recipe[KEY] = NAMING
    return True
