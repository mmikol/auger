"""Named values of a case (SPEC 19.2): a number, a text, a date, a list or a column under a name,
used in as many steps and tables as needed and changed in one place.

    recipe["values"] = {name: {"kind": "number" | "text" | "date" | "list" | "column", "value": ...}}

How a value is used:

    in free SQL (a formula, the new value of an update, a typed condition, a SQL table):  {name}
        it stands for the value written as SQL: 0.2, 'EU', DATE '2026-01-31', ('a', 'b'), "column"
    in any other field of a step or a table:   the text "{name}" on its own, or {"named": name}
        it stands for the value itself (a filter compares with it, a column picker takes the column)

The recipe keeps the name. The engine reads every table through `node_of` / `filled`, which give
a copy with the values written in, and hashes that copy: a table is rebuilt when a value it uses
changes and never for another one. A recipe without values is handed back untouched.

Public API:

    KINDS, KIND_LABELS
    check(kind, value) -> the value as stored            UserError when it does not read as that kind
    set_value(case, name, kind, value, new_name=None)    add or change one (one undo step); `new_name`
                                                         renames it and every {name} that says it
    delete_value(case, name)                             refused while a step or a table uses it
    listing(recipe) -> [{"name", "kind", "value", "used": [{"node", "table", "step" | None}]}]
    fill(params, values) -> params                       a copy with the values written in (never raises)
    filled(recipe, node) -> node;  node_of(recipe, nid) -> node;  filled_step(recipe, step) -> step
    missing(params) -> name | None                       a value that is asked for and not there (after `fill`)
    refuse_missing(params)                               UserError naming it
    names_in(params) -> {name}                           every value the params ask for
    as_sql(entry) -> str                                 one value written as SQL
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Any, Callable, Iterator

from app.case import Case
from app.config import limit_said, limits
from app.errors import NotFound, UserError
from app.sqlutil import lit, qi

KINDS = ("number", "text", "date", "list", "column")
KIND_LABELS = {"number": "Number", "text": "Text", "date": "Date", "list": "List", "column": "Column"}
NAME_MAX = limits.NAME_VALUE_CHARS  # AUGER_NAME_VALUE_CHARS
LIST_MAX = limits.VALUE_LIST_MAX  # AUGER_VALUE_LIST_MAX
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_REF = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_WHOLE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_BY_HAND = ("edit_cells", "delete_rows", "view")  # steps that hold no values: typed cells, picked rows, a board's own settings
_SQL_KEYS: frozenset[str] | None = None


def _sql_keys() -> frozenset[str]:
    """The keys under which a step or a table keeps SQL typed by the user: the catalog's fields
    of kind expr / sql, and "expr" / "sql" wherever they stand (an update's sets, a typed condition)."""
    global _SQL_KEYS
    if _SQL_KEYS is None:
        from app import catalog  # the catalog is read late: nothing here is needed to import it

        found = {field["name"] for entry in (*catalog.STEPS, *catalog.NODES) for field in entry["fields"] if field["kind"] in ("expr", "sql")}
        _SQL_KEYS = frozenset({"expr", "sql", *found})
    return _SQL_KEYS


# ---------------------------------------------------------------- one value


def check_name(name: Any) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name.strip()) or len(name.strip()) > NAME_MAX:
        raise UserError(
            "Name: letters, digits and _, not starting with a digit.",
            f"At most {limit_said('NAME_VALUE_CHARS', NAME_MAX)}.",
        )
    return name.strip()


def _scalar(item: Any) -> bool:
    return item is None or isinstance(item, (str, bool)) or (isinstance(item, (int, float)) and math.isfinite(item))


def check(kind: Any, value: Any) -> Any:
    """The value as it is stored, read as its kind."""
    if kind not in KINDS:
        raise UserError(f'"{kind}" is not a kind of value. Use one of: {", ".join(KINDS)}.')
    if kind == "number":
        if isinstance(value, str):
            text = value.strip().replace(",", "")
            try:
                value = int(text)
            except ValueError:
                try:
                    value = float(text)
                except ValueError:
                    raise UserError(f'"{value}" is not a number.') from None
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise UserError("Type a number.")
        return value
    if kind == "text":
        if not isinstance(value, str):
            raise UserError("Type a text.")
        return value
    if kind == "date":
        try:
            return date.fromisoformat(value.strip()).isoformat()
        except (ValueError, AttributeError):
            raise UserError(f'"{value}" is not a date.', "Write it as 2026-03-15.") from None
    if kind == "list":
        if not isinstance(value, list) or not all(_scalar(item) for item in value):
            raise UserError("A list holds texts and numbers.")
        if len(value) > LIST_MAX:
            raise UserError(f"A list holds at most {limit_said('VALUE_LIST_MAX', LIST_MAX)}.")
        return value
    if not isinstance(value, str) or not value.strip():
        raise UserError("Pick a column.")
    return value


def as_sql(entry: dict) -> str:
    """One value written as SQL."""
    kind, value = entry.get("kind"), entry.get("value")
    if kind == "column":
        return qi(value)
    if kind == "date":
        return f"DATE {lit(value)}"
    if kind == "list":
        return "(" + (", ".join(lit(item) for item in value) or "NULL") + ")"
    return lit(value)


# ---------------------------------------------------------------- writing values in


def _outside_quotes(text: str) -> Iterator[tuple[bool, str]]:
    """The text in pieces: (True, a piece outside quotes) and (False, a quoted text or name as typed)."""
    start, place, size = 0, 0, len(text)
    while place < size:
        mark = text[place]
        if mark not in "'\"":
            place += 1
            continue
        end = place + 1
        while end < size:
            if text[end] == mark:
                if end + 1 < size and text[end + 1] == mark:  # a doubled quote stands for the quote itself
                    end += 2
                    continue
                break
            end += 1
        if start < place:
            yield True, text[start:place]
        yield False, text[place : end + 1]
        start = place = end + 1
    if start < size:
        yield True, text[start:]


def _in_sql(text: str, change: Callable[[re.Match], str]) -> str:
    """`text` with every {name} outside quotes run through `change`."""
    if "{" not in text:
        return text
    return "".join(_REF.sub(change, piece) if bare else piece for bare, piece in _outside_quotes(text))


def _walk(value: Any, text: Callable[[str, bool], Any], named: Callable[[str], Any], sql: bool = False) -> Any:
    """A copy of some params with every text run through `text(text, it is SQL)` and every
    {"named": name} through `named`. What neither changes is the very same object."""
    if isinstance(value, str):
        return text(value, sql)
    if isinstance(value, list):
        items = [_walk(item, text, named, sql) for item in value]
        return value if all(new is old for new, old in zip(items, value)) else items
    if isinstance(value, dict):
        pairs = list(value.items())  # read without asking for a key: the params stay as untouched as they were
        if len(pairs) == 1 and pairs[0][0] == "named" and isinstance(pairs[0][1], str):
            return named(pairs[0][1])
        keys = _sql_keys()
        items = {key: _walk(item, text, named, key in keys) for key, item in pairs}
        return value if all(new is old for new, (_, old) in zip(items.values(), pairs)) else items
    return value


def fill(params: Any, values: dict | None) -> Any:
    """A copy of the params of a step or a table with the values written in. A name that is not
    a value is left as it stands (`missing` finds it); params that use none are handed back as
    they are, the same object."""
    if not values or not isinstance(values, dict):
        return params

    def text(found: str, sql: bool) -> Any:
        if sql:
            return _in_sql(found, lambda match: as_sql(values[match[1]]) if match[1] in values else match[0])
        whole = _WHOLE.fullmatch(found)
        return values[whole[1]]["value"] if whole and whole[1] in values else found

    def named(name: str) -> Any:
        return values[name]["value"] if name in values else {"named": name}

    return _walk(params, text, named)


def names_in(params: Any, values: dict | None = None) -> set[str]:
    """Every value the params ask for. With `values`, a text that is "{name}" on its own counts
    when it names one of them; without, only what can be nothing else: {name} in SQL and {"named"}."""
    found: set[str] = set()

    def text(seen: str, sql: bool) -> str:
        if sql:
            _in_sql(seen, lambda match: found.add(match[1]) or match[0])
        elif values:
            whole = _WHOLE.fullmatch(seen)
            if whole and whole[1] in values:
                found.add(whole[1])
        return seen

    def named(name: str) -> Any:
        found.add(name)
        return None

    _walk(params, text, named)
    return found


def missing(params: Any) -> str | None:
    """The name of a value that the params ask for and that was not there to be written in."""
    left = names_in(params)
    return min(left) if left else None


def refuse_missing(params: Any) -> None:
    name = missing(params)
    if name is not None:
        raise UserError(f'There is no value called "{name}".', "Add it under Values, or change the name between { }.")


def filled_step(recipe: dict, step: dict) -> dict:
    """A step with the values of the recipe written into its params."""
    values = recipe.get("values")
    if not values or step.get("op") in _BY_HAND or not isinstance(step.get("params"), dict):
        return step
    params = fill(step["params"], values)
    return step if params is step["params"] else {**step, "params": params}


def filled(recipe: dict, node: dict | None) -> dict | None:
    """A table of the recipe with the values written into its settings and its steps: what the
    engine hashes, plans and builds. The table itself when it uses none."""
    values = recipe.get("values")
    if not values or not node:
        return node
    params = fill(node.get("params"), values)
    listed = [filled_step(recipe, step) for step in node.get("steps", [])]
    same = params is node.get("params") and all(new is old for new, old in zip(listed, node.get("steps", [])))
    return node if same else {**node, "params": params, "steps": listed}


def node_of(recipe: dict, nid: str) -> dict:
    return filled(recipe, recipe["nodes"][nid])


# ---------------------------------------------------------------- the values of a case


def _owners(recipe: dict) -> Iterator[tuple[str, dict, dict | None, Any]]:
    """(table id, table, step or None, params) for everything in a recipe that can use a value."""
    for nid, node in recipe.get("nodes", {}).items():
        yield nid, node, None, node.get("params")
        for step in node.get("steps", []):
            if step.get("op") not in _BY_HAND:
                yield nid, node, step, step.get("params")
        for check in node.get("checks", []):
            yield nid, node, None, check
    for name, entry in (recipe.get("functions") or {}).items():
        yield "", {"name": f"the formula {name}"}, None, {"expr": entry.get("expr")}


def used(recipe: dict, name: str) -> list[dict]:
    """Where a value is used: [{"node", "table", "step": id | None}], once per place."""
    values = recipe.get("values") or {name: {}}
    places = []
    for nid, node, step, params in _owners(recipe):
        if name in names_in(params, values):
            place = {"node": nid or None, "table": node["name"], "step": step["id"] if step else None}
            if place not in places:
                places.append(place)
    return places


def listing(recipe: dict) -> list[dict]:
    """The values of a case with where each is used, in the order they were added."""
    return [{"name": name, **entry, "used": used(recipe, name)} for name, entry in (recipe.get("values") or {}).items()]


def _renamed(recipe: dict, old: str, new: str) -> None:
    """Every place that says {old} says {new}."""

    def text(found: str, sql: bool) -> str:
        if sql:
            return _in_sql(found, lambda match: f"{{{new}}}" if match[1] == old else match[0])
        return f"{{{new}}}" if found == f"{{{old}}}" else found

    def named(name: str) -> dict:
        return {"named": new if name == old else name}

    for nid, node, step, params in _owners(recipe):
        if not nid:
            continue
        if step is not None:
            step["params"] = _walk(params, text, named)
        elif params is node.get("params"):
            node["params"] = _walk(params, text, named)
        else:
            node["checks"] = [_walk(check, text, named) for check in node["checks"]]
    for entry in (recipe.get("functions") or {}).values():
        entry["expr"] = text(entry["expr"], True)


def set_value(case: Case, name: Any, kind: Any, value: Any, new_name: Any = None) -> str:
    """Add a value or change it; returns its name. With `new_name` it is renamed, and every step,
    table, check and saved formula that says {name} says the new name. One undo step."""
    name, value = check_name(name), check(kind, value)
    to = name if new_name is None else check_name(new_name)

    def mutate(recipe: dict) -> None:
        values = recipe.setdefault("values", {})
        if to != name:
            if name not in values:
                raise NotFound(f'There is no value called "{name}".')
            if to in values:
                raise UserError(f'There is already a value called "{to}".', "Pick another name.")
            recipe["values"] = values = {(to if key == name else key): entry for key, entry in values.items()}
            _renamed(recipe, name, to)
        values[to] = {"kind": kind, "value": value}

    with case.lock:
        there = name in (case.recipe.get("values") or {})
        what = "Renamed the value" if to != name else "Changed the value" if there else "Added the value"
        case.commit(f"{what} {to}", mutate)
    return to


def delete_value(case: Case, name: Any) -> None:
    """Remove a value. Refused while something uses it, naming where."""
    with case.lock:
        if not isinstance(name, str) or name not in (case.recipe.get("values") or {}):
            raise NotFound(f'There is no value called "{name}".')
        places = used(case.recipe, name)
        if places:
            tables = list(dict.fromkeys(place["table"] for place in places))
            more = f" and {len(tables) - 3} more" if len(tables) > 3 else ""
            raise UserError(f'"{name}" is used in {", ".join(tables[:3])}{more}.', "Take it out there first.")

        def mutate(recipe: dict) -> None:
            del recipe["values"][name]
            if not recipe["values"]:
                del recipe["values"]

        case.commit(f"Removed the value {name}", mutate)
