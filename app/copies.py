"""Steps taken from one place to another (SPEC 19.5, 19.4): copy steps of a table into another
table (or another place of the same one), and keep a run of steps under a name to apply it to
other tables with other columns.

    copy_steps(case, nid, source, step_ids, at=None, dry=False) -> {"copied", "step_ids", "report"}
        The steps `step_ids` of the table `source`, in that order, put into the table `nid` at the
        position `at` (0 = first; default the end). Each is checked where it lands, on the table
        as the steps before it leave it: one that does not fit is left out and the next is tried.
        "report" has one line per step: {"from": its id in the source, "op", "sentence", "ok",
        "step_id": its new id | None, "error": why it does not fit | None}. Everything that was
        copied is one undo step; nothing is saved when nothing fits, or with `dry`.

    save_steps(case, name, nid, step_ids) -> name
        The steps kept in the case under a name (recipe["saved_steps"][name] = {"steps": [{"op",
        "params"}], "columns": [name...], "table": where they came from}). "columns" are the columns
        the steps need that they do not make themselves: the slots to fill when they are applied.
        A copy: changing the saved steps later changes no table. One undo step.
    delete_saved(case, name)
    saved(recipe) -> [{"name", "table", "columns", "steps": [{"op", "sentence"}]}]
    apply_saved(case, nid, name, mapping=None, at=None, dry=False) -> as `copy_steps`
        `mapping` = {column the steps were written for: column of this table}; a column that is
        not mapped keeps its name. The names move wherever the catalog knows them, and in typed SQL
        where they stand as a name ("units" or units). "from" in the report is the step's position.
"""

from __future__ import annotations

import copy
import re
from typing import Any

import orjson

from app import catalog, engine, steps, values
from app.case import NAME_MAX, Case
from app.config import limit_said, limits
from app.errors import NotFound, UserError
from app.nodes import START, get_node
from app.sqlutil import norm, qi

STEPS_MAX = limits.SAVED_STEPS  # steps copied or saved at once (AUGER_SAVED_STEPS)
_WORD = re.compile(r"(?<![\w.{])([A-Za-z_][A-Za-z0-9_]*)(?!\s*\()")
_SQL_WORDS = frozenset(
    "all and any as asc between by case cast current_date date day desc distinct else end false filter following for from hour in "
    "interval is lambda like minute month not null nulls or order over partition preceding range row rows second then timestamp "
    "true unbounded week when year".split()
)  # words that are SQL where they stand, also when a column has that name


# ---------------------------------------------------------------- column names inside steps


def _sql_renamed(text: str, known: dict[str, str]) -> str:
    """Typed SQL with the column names in `known` ({norm(old): new}) moved, where they stand as
    a name: between double quotes, or as a bare word that is not a call and not a word of SQL."""

    def bare(match: re.Match) -> str:
        word = match[1]
        return qi(known[norm(word)]) if norm(word) in known and word.lower() not in _SQL_WORDS else word

    pieces = []
    for outside, piece in values._outside_quotes(text):
        if outside:
            pieces.append(_WORD.sub(bare, piece))
        elif piece.startswith('"') and norm(piece[1:-1].replace('""', '"')) in known:
            pieces.append(qi(known[norm(piece[1:-1].replace('""', '"'))]))
        else:
            pieces.append(piece)
    return "".join(pieces)


def renamed(op: str, params: dict, mapping: dict[str, str]) -> dict:
    """The params of a step with its column names moved by `mapping`, typed SQL included."""
    if not mapping:
        return params
    if op == steps.VIEW:
        return catalog.moved_view(params, mapping)
    if op not in steps.OPS:
        return params
    moved = catalog.moved(catalog.step(op), params, [mapping])
    known = {norm(old): new for old, new in mapping.items()}
    return values._walk(moved, lambda text, sql: _sql_renamed(text, known) if sql else text, lambda name: {"named": name})


def _needs(listed: list[dict], names: list[str]) -> list[str]:
    """Of these column names, the ones that the steps name."""
    probe = "\x00"
    return [name for name in names if any(renamed(step["op"], step["params"], {name: probe}) != step["params"] for step in listed)]


# ---------------------------------------------------------------- putting steps into a table


def _position(node: dict, at: Any) -> int:
    count = len(node["steps"])
    if at is not None and (type(at) is not int or not 0 <= at <= count):
        raise UserError("That position is not in the list of steps.")
    return count if at is None else at


def _put(case: Case, nid: str, items: list[dict], at: Any, label: str, dry: bool) -> dict:
    """Insert `items` ({"from", "op", "params"}) into a table, each checked where it lands. The
    first # of `label` becomes "3 steps" in the change log."""

    def mutate(recipe: dict) -> dict:
        listed = recipe["nodes"][nid]["steps"]
        place, counters, report = _position(recipe["nodes"][nid], at), dict(recipe.get("seq", {})), []
        for item in items:
            op, params = item["op"], copy.deepcopy(item["params"])
            line = {"from": item["from"], "op": op, "sentence": steps.describe({"op": op, "params": params}), "ok": False, "step_id": None, "error": None}
            sid = case.next_id(recipe, "step")
            step = {"id": sid, "op": op, "params": params, "auto": False, "enabled": True}
            listed.insert(place, step)
            try:
                if op == steps.VIEW:
                    step["params"] = steps.view_params(params)
                elif op not in steps.OPS:
                    raise UserError(f'"{op}" is not a step Auger knows.')
                else:
                    engine.check_step(case, recipe, nid, sid)
            except UserError as exc:
                listed.remove(step)
                line["error"] = exc.sentence()
            else:
                place += 1
                line.update(ok=True, step_id=sid)
            report.append(line)
        made = [line["step_id"] for line in report if line["ok"]]
        if not made:
            recipe["seq"] = counters  # nothing landed: the recipe is as it was
        elif any(line["ok"] and line["op"] == "rename" for line in report):
            engine.follow_renames(case, recipe, nid)
        return {"copied": len(made), "step_ids": made, "report": report}

    with case.lock:
        node = get_node(case.recipe, nid)
        _position(node, at)
        tried = mutate(orjson.loads(orjson.dumps(case.recipe)))
        if dry or not tried["copied"]:
            return {**tried, "step_ids": []} if dry else tried
        count = tried["copied"]
        return case.commit(f"{node['name']}: {label.replace('#', f'{count} step' if count == 1 else f'{count} steps', 1)}", mutate)


def _picked(node: dict, step_ids: Any) -> list[dict]:
    if not isinstance(step_ids, list) or not step_ids or not all(isinstance(sid, str) for sid in step_ids):
        raise UserError("Pick the steps.")
    if len(step_ids) > STEPS_MAX:
        raise UserError(f"At most {limit_said('SAVED_STEPS', STEPS_MAX)} at once.")
    return [steps.get_step(node, sid) for sid in dict.fromkeys(step_ids)]


def copy_steps(case: Case, nid: str, source: Any, step_ids: Any, at: Any = None, dry: bool = False) -> dict:
    """Copy steps of the table `source` into the table `nid` (see the module docstring)."""
    with case.lock:
        origin = get_node(case.recipe, source)
        items = [{"from": step["id"], "op": step["op"], "params": step["params"]} for step in _picked(origin, step_ids)]
        return _put(case, nid, items, at, "Copied # from " + origin["name"], bool(dry))


# ---------------------------------------------------------------- steps kept under a name


def check_name(name: Any) -> str:
    text = " ".join(name.split()) if isinstance(name, str) else ""
    if not text:
        raise UserError("Give the saved steps a name.")
    if len(text) > NAME_MAX:
        raise UserError(f"That name is too long. Keep it under {NAME_MAX} characters.")
    return text


def save_steps(case: Case, name: Any, nid: str, step_ids: Any) -> str:
    """Keep steps of a table in the case under a name; returns the name. A name that is taken is
    replaced."""
    name = check_name(name)
    with case.lock:
        node = get_node(case.recipe, nid)
        picked = _picked(node, step_ids)
        order = [step["id"] for step in node["steps"]]
        first = min(order.index(step["id"]) for step in picked)
        try:
            before = [column["name"] for column in engine.columns_at(case, nid, order[first - 1] if first else START)]
        except UserError:
            before = []
        entry = {
            "steps": [{"op": step["op"], "params": step["params"]} for step in picked],
            "columns": _needs(picked, before),
            "table": node["name"],
        }

        def mutate(recipe: dict) -> None:
            recipe.setdefault("saved_steps", {})[name] = entry

        there = name in (case.recipe.get("saved_steps") or {})
        case.commit(f"{'Changed' if there else 'Saved'} the steps {name}", mutate)
    return name


def _entry(recipe: dict, name: Any) -> dict:
    entry = (recipe.get("saved_steps") or {}).get(name) if isinstance(name, str) else None
    if entry is None:
        raise NotFound(f'There are no saved steps called "{name}".')
    return entry


def delete_saved(case: Case, name: Any) -> None:
    with case.lock:
        _entry(case.recipe, name)

        def mutate(recipe: dict) -> None:
            del recipe["saved_steps"][name]
            if not recipe["saved_steps"]:
                del recipe["saved_steps"]

        case.commit(f"Removed the saved steps {name}", mutate)


def saved(recipe: dict) -> list[dict]:
    """The saved steps of a case, each step with its sentence."""
    return [
        {
            "name": name,
            "table": entry.get("table"),
            "columns": list(entry.get("columns") or []),
            "steps": [{"op": step["op"], "sentence": steps.describe(step)} for step in entry["steps"]],
        }
        for name, entry in (recipe.get("saved_steps") or {}).items()
    ]


def apply_saved(case: Case, nid: str, name: Any, mapping: Any = None, at: Any = None, dry: bool = False) -> dict:
    """Put saved steps into a table, their columns renamed by `mapping` (see the module docstring)."""
    if mapping is not None and (not isinstance(mapping, dict) or not all(isinstance(new, str) and new.strip() for new in mapping.values())):
        raise UserError("Pick a column of this table for each column the steps need.")
    mapping = {old: new for old, new in (mapping or {}).items() if norm(old) != norm(new)}
    with case.lock:
        entry = _entry(case.recipe, name)
        items = [
            {"from": position, "op": step["op"], "params": renamed(step["op"], step["params"], mapping)}
            for position, step in enumerate(entry["steps"])
        ]
        return _put(case, nid, items, at, "Applied # saved as " + name, bool(dry))
