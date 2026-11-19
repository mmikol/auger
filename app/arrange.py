"""Free positions and node names (agent drag, 2026-11-18; SPEC 39).

Positions. In the Horizontal layout of Flow and of Map the person can drag the nodes of a table's graph anywhere.
Where they put them is kept in the recipe, beside the table, one map per view:

    recipe["nodes"][nid]["positions"] = {"flow": {key: {"x": int, "y": int}}, "map": {...}}

A key is the id of a node of the graph the page draws (flow-layout.js `pipeline`): "start", "end", a step id of
the table, "in:<n>" (the n-th table it reads) or "out:<table id>:<n>" (a table that reads it, as its n-th input).
Each change is ONE undo step (undo puts the places back with the recipe); the places are no part of the table's
hash (engine._hash reads kind, params and steps' op and params only), so moving a node never builds anything.
An empty map is the automatic layout ("Auto arrange").

Names. A step (a view too) can carry the person's own name, `step["name"]`: white space tidied, 1 to
NAME_TABLE_CHARS characters (the setting that bounds a table's or a step's name); none = the formal name of its
operation. Renaming is ONE undo step and builds nothing. script.py and script.sql use it (`identifier`).

    set_positions(case, nid, view, positions, moved=None)   replace the view's places (none: automatic)
    rename_step(case, nid, sid, name)                       the step's own name; "" or None takes it off
    identifier(name, taken, avoid=())                       a name as a Python / SQL identifier, unique in `taken`
    named_entries(entries, steps, taken)                    script.py: "<name> (<formal>)" comments, `def <name>(df)`
    sql_name(step, table) / sql_comment(step, body)         script.sql: the query "<table>: <name>", a comment line
"""

from __future__ import annotations

import builtins
import keyword
import math
import re
import unicodedata
from typing import Any

from app import steps
from app.case import Case
from app.config import limit_said, limits
from app.errors import UserError
from app.nodes import get_node

VIEWS = ("flow", "map")
VIEW_WORDS = {"flow": "Flow", "map": "Map"}
_KEY = re.compile(r"^(start|end|in:\d{1,6}|out:[^:\s]{1,64}:\d{1,6})$")


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _coordinate(value: Any, key: str, axis: str) -> int:
    far = limits.CANVAS_PX
    if type(value) not in (int, float) or not math.isfinite(value):
        raise UserError(f"The place of {key} needs a number for {axis}.")
    if abs(value) > far:
        raise UserError(f"A node can be placed at most {limit_said('CANVAS_PX')} from the start of the canvas.")
    return int(round(value))


def _clean_positions(node: dict, recipe: dict, positions: Any) -> dict[str, dict[str, int]]:
    """The places as stored: a key for a node of this table's graph, whole px; anything else refused by name."""
    if positions is None:
        return {}
    if not isinstance(positions, dict):
        raise UserError('"positions" is an object: {node id: {"x", "y"}}.')
    step_ids = {step["id"] for step in node["steps"]}
    out: dict[str, dict[str, int]] = {}
    for key, place in positions.items():
        if not isinstance(key, str) or not (key in step_ids or _KEY.match(key)):
            raise UserError(f'"{key}" is not a node of this table.')
        if key.startswith("out:") and key.split(":")[1] not in recipe["nodes"]:
            raise UserError(f'"{key}" is not a node of this table.')
        if not isinstance(place, dict) or set(place) - {"x", "y"}:
            raise UserError(f'The place of {key} is {{"x", "y"}}.')
        out[key] = {"x": _coordinate(place.get("x"), key, "x"), "y": _coordinate(place.get("y"), key, "y")}
    return out


def set_positions(case: Case, nid: str, view: Any, positions: Any, moved: Any = None) -> None:
    """Replace where the nodes of `view` stand ({} or None: the automatic layout). `moved`: the keys the person moved
    (for the label of the undo step only). One undo step; nothing is built."""
    if view not in VIEWS:
        raise UserError(f'"view" is one of {", ".join(VIEWS)}.')
    with case.lock:
        node = get_node(case.recipe, nid)
        places = _clean_positions(node, case.recipe, positions)
        before = ((node.get("positions") or {}).get(view)) or {}
        if moved is not None and (not isinstance(moved, list) or not all(isinstance(key, str) for key in moved)):
            raise UserError('"moved" is a list of node ids.')
        count = len({key for key in (moved or []) if key in places}) or sum(1 for key, place in places.items() if before.get(key) != place)

        def mutate(recipe: dict) -> None:
            target = recipe["nodes"][nid]
            kept = dict(target.get("positions") or {})
            if places:
                kept[view] = places
            else:
                kept.pop(view, None)
            if kept:
                target["positions"] = kept
            else:
                target.pop("positions", None)

        where = VIEW_WORDS[view]
        label = f"{node['name']}: Auto arrange ({where})" if not places else f"{node['name']}: Moved {_count(max(count, 1), 'node')} ({where})"
        case.commit(label, mutate)


def _tidy_name(name: Any) -> str:
    if name is None:
        return ""
    if not isinstance(name, str):
        raise UserError("A node's name is text.")
    text = " ".join("".join(" " if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") else c for c in name).split())
    if len(text) > limits.NAME_TABLE_CHARS:
        raise UserError(f"That name is too long. Keep it under {limit_said('NAME_TABLE_CHARS')}.")
    return text


def rename_step(case: Case, nid: str, sid: str, name: Any) -> None:
    """Give a step (or a view) the person's own name; "" or None goes back to the formal name. One undo step."""
    text = _tidy_name(name)
    with case.lock:
        node = get_node(case.recipe, nid)
        step = steps.get_step(node, sid)
        number = node["steps"].index(step) + 1
        was = step.get("name") or ""
        if text == was:
            return

        def mutate(recipe: dict) -> None:
            target = steps.get_step(recipe["nodes"][nid], sid)
            if text:
                target["name"] = text
            else:
                target.pop("name", None)

        said = f'Renamed step {number} to "{text}"' if text else f'Took the name "{was}" off step {number}'
        case.commit(f"{node['name']}: {said}", mutate)


_SCRIPT_WORDS = frozenset(dir(builtins)) | {"df", "node", "sql", "frame", "pd", "np", "pa", "os", "sys", "duckdb", "result", "left", "right", "tables", "input"}


def identifier(name: str, taken: set[str], avoid: Any = ()) -> str:
    """`name` as an identifier both Python and (quoted or not) SQL read: letters of any script, digits and "_", not
    starting with a digit, no keyword, no builtin, nothing in `avoid` or `taken`; then added to `taken`."""
    text = unicodedata.normalize("NFKC", str(name))
    base = re.sub(r"\W+", "_", text).strip("_").lower() or "step"
    if base[0].isdigit():
        base = f"step_{base}"
    if keyword.iskeyword(base) or keyword.issoftkeyword(base) or base in _SCRIPT_WORDS or base in set(avoid):
        base = f"{base}_step"
    out, number = base, 2
    while out in taken or not out.isidentifier() or out in set(avoid):
        out, number = f"{base}_{number}", number + 1
    taken.add(out)
    return out


_DEF_NODE = re.compile(r"^def node\(", re.MULTILINE)
_helpers: set[str] = set()


def _script_names() -> set[str]:
    """Every name script.py defines at its top besides the blocks (the reader of app/pyread.py, sql(), guard ...)."""
    if not _helpers:
        import ast

        from app import codegen, codegen_pandas_script

        for text in (codegen_pandas_script.reader_text(), codegen._prelude()):
            for item in ast.parse(text).body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    _helpers.add(item.name)
                elif isinstance(item, (ast.Assign, ast.AnnAssign)):
                    for target in item.targets if isinstance(item, ast.Assign) else [item.target]:
                        _helpers.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
                elif isinstance(item, (ast.Import, ast.ImportFrom)):
                    _helpers.update((alias.asname or alias.name).split(".")[0] for alias in item.names)
        _helpers.update({"FILES", "COLUMNS_MAX", "guard", "guard_memory"})
    return _helpers


def named_entries(entries: list[dict], listed: list[dict], taken: set[str]) -> list[dict]:
    """script.py: the entries of a table's steps with the person's names: the block's comment reads
    "<name> (<formal name>)" and its function is named after it (`fn`, `def <fn>(df)`), unique in `taken`."""
    own = {step["id"]: step.get("name") for step in listed if step.get("name")}
    if not own:
        return entries
    out = []
    for entry in entries:
        name = own.get(entry["id"])
        if name and _DEF_NODE.search(entry["code"]):
            fn = identifier(name, taken, _script_names())
            entry = {**entry, "label": f"{name} ({entry['label']})", "code": _DEF_NODE.sub(f"def {fn}(", entry["code"], count=1), "fn": fn}
        elif name:
            entry = {**entry, "label": f"{name} ({entry['label']})"}
        out.append(entry)
    return out


def sql_name(step: dict, table: str) -> str | None:
    """script.sql: the name of a named step's query, "<table>: <identifier>" (the caller makes it unique), or None
    for a step without a name."""
    name = step.get("name")
    if not name:
        return None
    return f"{table}: {identifier(name, set())}"


def sql_comment(step: dict, body: str) -> str:
    """script.sql: a named step's query starts with a comment line that carries its name."""
    name = step.get("name")
    return f"-- {' '.join(str(name).split())}\n{body}" if name else body
