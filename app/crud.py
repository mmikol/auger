"""Several things at once, and the copies that were missing (agent crud, SPEC 38). Every function here
is ONE undo step, whatever the number of things it touches; a list of one does what the single
route does, with the same label.

TABLES
    delete_nodes(case, ids, cascade=False) -> [ids removed]
        The tables and, with `cascade`, the tables built from them that were not picked. Without
        `cascade` such tables refuse the call (409 "has_dependents", `dependents`: their ids).
    duplicate_nodes(case, ids) -> [new ids], in the order given
        Each table with its steps and checks as "<name>_copy". A copy of a table that reads another
        picked table reads that one's copy, at the copy of the same step.
STEPS (a node of the graph: an operation, a view, a Python or SQL cell)
    delete_steps(case, nid, step_ids)
        A table made from the rows at a removed step now starts at the nearest step above it that stays.
    duplicate_steps(case, nid, step_ids) -> {"copied", "step_ids", "report"}
        Copies of the steps, in table order, right after the last of them; each keeps its settings
        and whether it is on. A copy that does not work where it lands is left out and named in
        "report" (as POST .../steps/copy); nothing is saved when none fits.
NAMED VALUES, SAVED FORMULAS, SAVED STEPS, CHECKS
    duplicate_values(case, names) -> [new names]      delete_values(case, names)
    duplicate_functions(case, names) -> [new names]   delete_functions(case, names)     rename_function(case, old, new)
    duplicate_saved(case, names) -> [new names]       delete_saved(case, names)         rename_saved(case, old, new)
    duplicate_checks(case, nid, ids) -> [new ids]     delete_checks(case, nid, ids)
    A copy is "<name>_copy" ("<name> copy" for saved steps), then _copy_2 ...; a copied check goes after the last check.
    A value or a formula that something outside the picked ones still uses refuses the delete, naming where.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from app import copies, engine, functions, nodes, steps, user_checks, values
from app.case import Case
from app.config import limit_said
from app.errors import NotFound, UserError
from app.nodes import START, get_node
from app.sqlutil import listing, norm


def _picked(items: Any, what: str) -> list[str]:
    """Distinct names or ids, in the order given; a request that names none is refused."""
    if not isinstance(items, list) or not items or not all(isinstance(item, str) for item in items):
        raise UserError(f"Pick the {what}.")
    return list(dict.fromkeys(items))


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


# ---------------------------------------------------------------- tables


def delete_nodes(case: Case, ids: Any, cascade: bool = False) -> list[str]:
    picked = _picked(ids, "tables")
    if len(picked) == 1:
        return nodes.delete_node(case, picked[0], cascade)
    with case.lock:
        recipe = case.recipe
        for nid in picked:
            get_node(recipe, nid)
        outside: list[str] = []
        for nid in picked:
            outside += [other for other in nodes.dependents(recipe, nid) if other not in picked and other not in outside]
        if outside and not cascade:
            names = [recipe["nodes"][other]["name"] for other in outside]
            raise UserError(
                f"{listing(names)} {'is' if len(names) == 1 else 'are'} built from these tables.",
                "Delete those tables too, or change them first.",
                code="has_dependents",
                status=409,
                dependents=outside,
            )
        doomed = [nid for nid in recipe["nodes"] if nid in picked or nid in outside]

        def mutate(draft: dict) -> None:
            for nid in doomed:
                del draft["nodes"][nid]
            nodes.relink_queries(draft)

        more = f" and {_count(len(outside), 'table')} built from them" if outside else ""
        case.commit(f"Deleted {_count(len(picked), 'table')}{more}", mutate)
        return doomed


def duplicate_nodes(case: Case, ids: Any) -> list[str]:
    picked = _picked(ids, "tables")
    if len(picked) == 1:
        return [nodes.duplicate_node(case, picked[0])]
    with case.lock:
        for nid in picked:
            get_node(case.recipe, nid)

        def mutate(recipe: dict) -> list[str]:
            made: dict[str, str] = {}
            moved_steps: dict[tuple[str, str], str] = {}
            for nid in picked:
                clone = copy.deepcopy(recipe["nodes"][nid])
                new_id = case.next_id(recipe, "node")
                for step in clone["steps"]:
                    moved_steps[(nid, step["id"])] = step["id"] = case.next_id(recipe, "step")
                pos = clone.get("pos")
                name = nodes.unique_table_name(recipe, f"{clone['name']}_copy")
                clone.update(id=new_id, name=name, pos={"x": pos["x"] + 40, "y": pos["y"] + 40} if pos else None)
                recipe["nodes"][new_id] = clone
                made[nid] = new_id
            for new_id in made.values():  # a copy reads the copies of the picked tables it read
                clone = recipe["nodes"][new_id]
                if clone.get("at"):
                    clone["at"] = [
                        moved_steps.get((source, spot), spot) if source in made and spot not in (None, START) else spot
                        for source, spot in zip(clone["inputs"], clone["at"])
                    ]
                clone["inputs"] = [made.get(source, source) for source in clone["inputs"]]
            nodes.relink_queries(recipe)  # an SQL table reads the tables its query names
            return [made[nid] for nid in picked]

        return case.commit(f"Duplicated {_count(len(picked), 'table')}", mutate)


# ---------------------------------------------------------------- steps


def delete_steps(case: Case, nid: str, step_ids: Any) -> None:
    picked = _picked(step_ids, "nodes")
    if len(picked) == 1:
        return steps.delete_step(case, nid, picked[0])
    with case.lock:
        node = get_node(case.recipe, nid)
        doomed = [steps.get_step(node, sid) for sid in picked]
        renamed = any(step["op"] == "rename" for step in doomed)
        gone = {step["id"] for step in doomed}

        def mutate(recipe: dict) -> None:
            listed = recipe["nodes"][nid]["steps"]
            landing, above = {}, START
            for step in listed:  # where a table made at a removed step now starts: the nearest step above that stays
                if step["id"] in gone:
                    landing[step["id"]] = above
                else:
                    above = step["id"]
            recipe["nodes"][nid]["steps"] = [step for step in listed if step["id"] not in gone]
            for other in recipe["nodes"].values():
                if other.get("at"):
                    other["at"] = [landing.get(spot, spot) if source == nid else spot for source, spot in zip(other["inputs"], other["at"])]
            if renamed:
                engine.follow_renames(case, recipe, nid)

        case.commit(f"{node['name']}: Removed {_count(len(doomed), 'step')}", mutate)


def duplicate_steps(case: Case, nid: str, step_ids: Any) -> dict:
    picked = _picked(step_ids, "nodes")
    if len(picked) > copies.STEPS_MAX:
        raise UserError(f"At most {limit_said('SAVED_STEPS', copies.STEPS_MAX)} at once.")
    with case.lock:
        node = get_node(case.recipe, nid)
        order = [step["id"] for step in node["steps"]]
        originals = sorted((steps.get_step(node, sid) for sid in picked), key=lambda step: order.index(step["id"]))

        def mutate(recipe: dict) -> dict:
            listed = recipe["nodes"][nid]["steps"]
            place = max(order.index(step["id"]) for step in originals) + 1
            counters, report = dict(recipe.get("seq", {})), []
            for original in originals:
                step = {**copy.deepcopy(original), "id": case.next_id(recipe, "step"), "auto": False}
                line = {"from": original["id"], "op": step["op"], "sentence": steps.describe(step), "ok": False, "step_id": None, "error": None}
                listed.insert(place, step)
                try:
                    if step["op"] == steps.VIEW:
                        step["params"] = steps.view_params(step["params"])
                    elif step.get("enabled", True):
                        engine.check_step(case, recipe, nid, step["id"])
                except UserError as exc:
                    listed.remove(step)
                    line["error"] = exc.sentence()
                else:
                    place += 1
                    line.update(ok=True, step_id=step["id"])
                report.append(line)
            made = [line["step_id"] for line in report if line["ok"]]
            if not made:
                recipe["seq"] = counters
            elif any(line["ok"] and line["op"] == "rename" for line in report):
                engine.follow_renames(case, recipe, nid)
            return {"copied": len(made), "step_ids": made, "report": report}

        tried = mutate(copy.deepcopy(case.recipe))
        if not tried["copied"]:
            return tried
        one = originals[0] if len(originals) == 1 else None
        what = f"the step - {steps.describe(one)}" if one else _count(tried["copied"], "step")
        return case.commit(f"{node['name']}: Duplicated {what}", mutate)


# ---------------------------------------------------------------- names


def _copy_name(base: str, taken: Any, joiner: str = "_", limit: int | None = None) -> str:
    """"<base>_copy", then "<base>_copy_2" ... not among `taken` (ignoring case), kept within `limit` characters."""
    known = {norm(name) for name in taken}
    word = f"{joiner}copy"
    number = 1
    while True:
        tail = word if number == 1 else f"{word}{joiner}{number}"
        candidate = (base[: limit - len(tail)] if limit else base) + tail
        if norm(candidate) not in known:
            return candidate
        number += 1


# ---------------------------------------------------------------- named values


def duplicate_values(case: Case, names: Any) -> list[str]:
    """Each value as "<name>_copy" (then _copy_2 ...); returns the new names, in the order given."""
    picked = _picked(names, "values")
    with case.lock:
        held = case.recipe.get("values") or {}
        missing = [name for name in picked if name not in held]
        if missing:
            raise NotFound(f'There is no value called "{missing[0]}".')
        made: list[str] = []
        for name in picked:
            made.append(values.check_name(_copy_name(name, [*held, *made], limit=values.NAME_MAX)))

        def mutate(recipe: dict) -> None:
            for name, new in zip(picked, made):
                recipe["values"][new] = copy.deepcopy(recipe["values"][name])

        what = f"the value {picked[0]} as {made[0]}" if len(picked) == 1 else _count(len(picked), "value")
        case.commit(f"Duplicated {what}", mutate)
        return made


def _used_by_others(where: list[str], picked: list[str]) -> list[str]:
    return [place for place in where if place not in {f"the formula {name}" for name in picked}]


def delete_values(case: Case, names: Any) -> None:
    picked = _picked(names, "values")
    if len(picked) == 1:
        return values.delete_value(case, picked[0])
    with case.lock:
        held = case.recipe.get("values") or {}
        missing = [name for name in picked if name not in held]
        if missing:
            raise NotFound(f'There is no value called "{missing[0]}".')
        busy = {name: list(dict.fromkeys(place["table"] for place in values.used(case.recipe, name))) for name in picked}
        busy = {name: where for name, where in busy.items() if where}
        if busy:
            name, where = next(iter(busy.items()))
            raise UserError(f'"{name}" is used in {listing(where, 3)}.', "Take it out there first.")

        def mutate(recipe: dict) -> None:
            for name in picked:
                del recipe["values"][name]
            if not recipe["values"]:
                del recipe["values"]

        case.commit(f"Removed {_count(len(picked), 'value')}", mutate)


# ---------------------------------------------------------------- saved formulas


def duplicate_functions(case: Case, names: Any) -> list[str]:
    """Each saved formula as "<name>_copy" (then _copy_2 ...); returns the new names, in the order given."""
    picked = _picked(names, "saved formulas")
    with case.lock:
        held = case.recipe.get("functions") or {}
        missing = [name for name in picked if name not in held]
        if missing:
            raise NotFound(f'There is no saved formula called "{missing[0]}".')
        made: list[str] = []
        for name in picked:
            made.append(functions.check_name(_copy_name(name, [*held, *made], limit=functions.NAME_MAX)))

        def mutate(recipe: dict) -> None:
            for name, new in zip(picked, made):
                recipe["functions"][new] = copy.deepcopy(recipe["functions"][name])
            with case.db() as cur:
                for new in made:
                    if functions._builtin(cur, new):
                        raise UserError(f'"{new}" is already the name of a function.', "Rename the formula first.")
                functions.sync(case, cur, recipe)

        what = f"the formula {picked[0]} as {made[0]}" if len(picked) == 1 else _count(len(picked), "formula")
        try:
            case.commit(f"Duplicated {what}", mutate)
        except BaseException:
            case.memo.pop(functions._MEMO, None)  # the database may hold what was tried
            raise
        return made


def delete_functions(case: Case, names: Any) -> None:
    picked = _picked(names, "saved formulas")
    if len(picked) == 1:
        return functions.delete_function(case, picked[0])
    with case.lock:
        held = case.recipe.get("functions") or {}
        missing = [name for name in picked if name not in held]
        if missing:
            raise NotFound(f'There is no saved formula called "{missing[0]}".')
        for name in picked:
            callers = _used_by_others(functions.users(case.recipe, name), picked)
            if callers:
                raise UserError(f'"{name}" is used in {listing(callers, 3)}.', "Take it out there first.")

        def mutate(recipe: dict) -> None:
            for name in picked:
                del recipe["functions"][name]
            if not recipe["functions"]:
                del recipe["functions"]

        case.commit(f"Removed {_count(len(picked), 'formula')}", mutate)


def _calls_moved(text: str, old: str, new: str) -> str:
    """SQL with every call of `old` (outside quotes, any case) calling `new`."""
    call = re.compile(rf"(?<![\w.]){re.escape(old)}(?=\s*\()", re.IGNORECASE)
    return "".join(call.sub(new, piece) if bare else piece for bare, piece in values._outside_quotes(text))


def rename_function(case: Case, old: Any, new: Any) -> str:
    """A saved formula under another name; every formula, step, table and check that calls it calls the new name."""
    new = functions.check_name(new)
    with case.lock:
        held = case.recipe.get("functions") or {}
        if not isinstance(old, str) or old not in held:
            raise NotFound(f'There is no saved formula called "{old}".')
        if new == old:
            return new
        if norm(new) in {norm(name) for name in held if name != old}:
            raise UserError(f'There is already a saved formula called "{new}".', "Pick another name.")

        def text(found: str, sql: bool) -> str:
            return _calls_moved(found, old, new) if sql else found

        def same(name: str) -> dict:
            return {"named": name}

        def mutate(recipe: dict) -> None:
            recipe["functions"] = {(new if name == old else name): entry for name, entry in recipe["functions"].items()}
            for entry in recipe["functions"].values():
                entry["expr"] = _calls_moved(entry["expr"], old, new)
            for node in recipe["nodes"].values():
                node["params"] = values._walk(node["params"], text, same)
                for step in node["steps"]:
                    step["params"] = values._walk(step["params"], text, same)
                if node.get("checks"):
                    node["checks"] = [values._walk(check, text, same) for check in node["checks"]]
            with case.db() as cur:
                if functions._builtin(cur, new):
                    raise UserError(f'"{new}" is already the name of a function.', "Pick another name.")
                functions.sync(case, cur, recipe, strict=new)

        try:
            case.commit(f"Renamed the formula {old} to {new}", mutate)
        except BaseException:
            case.memo.pop(functions._MEMO, None)  # the database may hold what was tried
            raise
        return new


# ---------------------------------------------------------------- saved steps


def duplicate_saved(case: Case, names: Any) -> list[str]:
    """Each run of saved steps as "<name> copy" (then "copy 2" ...); returns the new names, in the order given."""
    picked = _picked(names, "saved steps")
    with case.lock:
        held = case.recipe.get("saved_steps") or {}
        missing = [name for name in picked if name not in held]
        if missing:
            raise NotFound(f'There are no saved steps called "{missing[0]}".')
        made: list[str] = []
        for name in picked:
            made.append(copies.check_name(_copy_name(name, [*held, *made], joiner=" ", limit=copies.NAME_MAX)))

        def mutate(recipe: dict) -> None:
            for name, new in zip(picked, made):
                recipe["saved_steps"][new] = copy.deepcopy(recipe["saved_steps"][name])

        what = f"the saved steps {picked[0]} as {made[0]}" if len(picked) == 1 else _count(len(picked), "saved steps", "saved steps")
        case.commit(f"Duplicated {what}", mutate)
        return made


def rename_saved(case: Case, old: Any, new: Any) -> str:
    new = copies.check_name(new)
    with case.lock:
        held = case.recipe.get("saved_steps") or {}
        if not isinstance(old, str) or old not in held:
            raise NotFound(f'There are no saved steps called "{old}".')
        if new == old:
            return new
        if new in held:
            raise UserError(f'There are already saved steps called "{new}".', "Pick another name.")

        def mutate(recipe: dict) -> None:
            recipe["saved_steps"] = {(new if key == old else key): entry for key, entry in recipe["saved_steps"].items()}

        case.commit(f"Renamed the saved steps {old} to {new}", mutate)
        return new


def delete_saved(case: Case, names: Any) -> None:
    picked = _picked(names, "saved steps")
    if len(picked) == 1:
        return copies.delete_saved(case, picked[0])
    with case.lock:
        held = case.recipe.get("saved_steps") or {}
        missing = [name for name in picked if name not in held]
        if missing:
            raise NotFound(f'There are no saved steps called "{missing[0]}".')

        def mutate(recipe: dict) -> None:
            for name in picked:
                del recipe["saved_steps"][name]
            if not recipe["saved_steps"]:
                del recipe["saved_steps"]

        case.commit(f"Removed {_count(len(picked), 'saved steps', 'saved steps')}", mutate)


# ---------------------------------------------------------------- checks set on a table


def duplicate_checks(case: Case, nid: str, ids: Any) -> list[str]:
    """Each check of the table once more, right after the last check; returns the new ids, in the order given."""
    picked = _picked(ids, "checks")
    with case.lock:
        node = get_node(case.recipe, nid)
        originals = [user_checks.get_check(node, check_id) for check_id in picked]
        if len(node.get("checks") or []) + len(picked) > user_checks.CHECKS_MAX:
            raise UserError(f"A table holds at most {limit_said('CHECKS_MAX', user_checks.CHECKS_MAX)}.")

        def mutate(recipe: dict) -> list[str]:
            counters = recipe.setdefault("seq", {})
            made = []
            for original in originals:
                counters["check"] = int(counters.get("check", 0)) + 1
                made.append(f"k{counters['check']}")
                recipe["nodes"][nid]["checks"].append({**copy.deepcopy(original), "id": made[-1]})
            return made

        what = f"the check - {user_checks.describe(originals[0])}" if len(originals) == 1 else _count(len(originals), "check")
        return case.commit(f"{node['name']}: Duplicated {what}", mutate)


def delete_checks(case: Case, nid: str, ids: Any) -> None:
    picked = _picked(ids, "checks")
    if len(picked) == 1:
        return user_checks.delete_check(case, nid, picked[0])
    with case.lock:
        node = get_node(case.recipe, nid)
        for check_id in picked:
            user_checks.get_check(node, check_id)

        def mutate(recipe: dict) -> None:
            target = recipe["nodes"][nid]
            target["checks"] = [check for check in target["checks"] if check["id"] not in picked]
            if not target["checks"]:
                del target["checks"]

        case.commit(f"{node['name']}: Removed {_count(len(picked), 'check')}", mutate)

