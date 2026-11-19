"""Checks the user sets on a table (SPEC 19.1). Nothing is checked unless the user added it.

A check is kept on the table in the recipe, `node["checks"] = [{"id", "kind", ...}]`. It is no
part of the table's hash - adding or changing one builds nothing - and it never stops a table
from being built: it is read, when asked for, on the table as it stands after its last step.

Kinds (`catalog.CHECKS` holds their labels and fields):

    key         {"cols": [names]}                  no blank in any of them and no two rows with the same values
    no_repeats  {"cols": [names]}                  no two rows with the same values (rows with a blank are not looked at)
    no_blanks   {"cols": [names]}                  no blank in any of them
    one_of      {"col", "values": [...]}           every filled value is one of these
    between     {"col", "min"?, "max"?}            every filled value is from min to max (numbers, dates)
    row_count   {"min"?, "max"?}                   the table has from min to max rows
    formula     {"where": Filter}                  the condition holds for every row (a blank answer fails)

Named values (app/values.py) can stand in any setting. Public API:

    add_check(case, nid, check) -> id;  update_check(case, nid, check_id, check);  delete_check(case, nid, check_id)
        each one undo step; a check that cannot be read on the table (a column that is not there,
        a condition that does not work) is refused
    results(case, nid, lane=None) -> {"rows", "passed", "failed", "checks": [result...]}
        result = {"id", "kind", "label", "status": "pass" | "fail" | "error", "failing": rows that fail (None
                  for row_count), "filter": the Filter of those rows (None when there are none, or for
                  row_count), "filter_cut"?: true, "error"?: why it could not be read}
        "filter_cut" marks a filter of repeated values that names only the first REPEATS of them.
    describe(check) -> the check in a few plain words
"""

from __future__ import annotations

from typing import Any

import duckdb

from app import catalog, engine, values
from app.case import Case
from app.config import limit_said, limits
from app.errors import NotFound, UserError
from app.filters import compile_filter, describe_filter
from app.nodes import get_node
from app.sqlutil import blank_sql, cell, db_error, find_column, listing, missing_column, qi, say, time_limit

KINDS = tuple(entry["kind"] for entry in catalog.CHECKS)
LABELS = {entry["kind"]: entry["label"] for entry in catalog.CHECKS}
_KEYS = {entry["kind"]: tuple(field["name"] for field in entry["fields"]) for entry in catalog.CHECKS}
CHECKS_MAX = limits.CHECKS_MAX  # checks on one table (AUGER_CHECKS_MAX)
REPEATS = 200  # repeated values a ready filter names
READ_LIMIT_S = limits.READ_SECONDS  # AUGER_READ_SECONDS


# ---------------------------------------------------------------- the shape of a check


def _names(check: dict) -> list[str]:
    cols = check.get("cols")
    if not isinstance(cols, list) or not cols or not all(isinstance(name, str) for name in cols):
        raise UserError("Pick the columns to check.")
    return cols


def _whole(check: dict, key: str) -> int | None:
    number = check.get(key)
    if number is None or number == "":
        return None
    if isinstance(number, float) and number.is_integer():
        number = int(number)
    if type(number) is not int or number < 0:
        raise UserError("The number of rows is a whole number from 0 up.")
    return number


def _shape(check: dict) -> None:
    """UserError when a check, with its named values written in, does not hold what its kind needs."""
    kind = check.get("kind")
    if kind in ("key", "no_repeats", "no_blanks"):
        _names(check)
    elif kind == "one_of":
        if not isinstance(check.get("col"), str):
            raise UserError("Pick the column to check.")
        if not isinstance(check.get("values"), list) or not check["values"]:
            raise UserError("List the values the column may hold.")
    elif kind == "between":
        if not isinstance(check.get("col"), str):
            raise UserError("Pick the column to check.")
        if all(check.get(key) in (None, "") for key in ("min", "max")):
            raise UserError("Type the lowest value, the highest, or both.")
        low, high = check.get("min"), check.get("max")
        numbers = all(isinstance(side, (int, float)) and not isinstance(side, bool) for side in (low, high))
        if (numbers or all(isinstance(side, str) and side for side in (low, high))) and low > high:
            raise UserError("The lowest value cannot be more than the highest.")
    elif kind == "row_count":
        low, high = _whole(check, "min"), _whole(check, "max")
        if low is None and high is None:
            raise UserError("Type the fewest rows, the most, or both.")
        if low is not None and high is not None and low > high:
            raise UserError("The fewest rows cannot be more than the most.")
    elif kind == "formula":
        if not isinstance(check.get("where"), dict):
            raise UserError("Add the condition that has to hold for every row.")
    else:
        raise UserError(f'"{kind}" is not a kind of check. Use one of: {", ".join(KINDS)}.')


def _kept(check: Any) -> dict:
    """What is stored of a check: its kind and the settings of that kind, nothing else."""
    if not isinstance(check, dict):
        raise UserError("The check cannot be read.")
    kind = check.get("kind")
    if kind not in KINDS:
        raise UserError(f'"{kind}" is not a kind of check. Use one of: {", ".join(KINDS)}.')
    if kind == "formula" and "where" not in check and isinstance(check.get("expr"), str):
        check = {**check, "where": {"sql": check["expr"]}}  # a typed condition is a Filter too
    return {"kind": kind, **{key: check[key] for key in _KEYS[kind] if check.get(key) not in (None, "")}}


def _range(subject: str, low: Any, high: Any) -> str:
    """"x 1 to 10", "x >= 1", "x <= 10" (a subject of "" gives the range alone)."""
    lead = f"{subject} " if subject else ""
    if low not in (None, "") and high not in (None, ""):
        return f"{lead}{say(low)} to {say(high)}"
    return f"{lead}>= {say(low)}" if low not in (None, "") else f"{lead}<= {say(high)}"


def describe(check: dict) -> str:
    """A check by its formal name and settings (SPEC 31): 'Primary key: order_id', 'Not null: a, b',
    'Accepted values: status in ("open", "shut")', 'Between: units 1 to 10', 'Row count: >= 100'."""
    try:
        kind = check.get("kind")
        label = LABELS[kind]
        if kind in ("key", "no_repeats", "no_blanks"):
            return f"{label}: {', '.join(check['cols'])}"
        if kind == "one_of":
            return f"{label}: {check['col']} in ({listing([say(item) for item in check['values']], 6)})"
        if kind == "between":
            return f"{label}: {_range(check['col'], check.get('min'), check.get('max'))}"
        if kind == "row_count":
            return f"{label}: {_range('', check.get('min'), check.get('max'))}"
        if kind == "formula":
            return f"{label}: {describe_filter(check['where'])}"
    except (KeyError, TypeError, AttributeError, UserError):
        pass
    return LABELS.get(check.get("kind"), "A check that cannot be read")


# ---------------------------------------------------------------- reading a check


def _column(columns: list[dict], name: Any, table: str) -> dict:
    column = find_column(columns, name)
    if column is None:
        raise missing_column(name, table)
    return column


def _any(parts: list[dict]) -> dict | None:
    return None if not parts else parts[0] if len(parts) == 1 else {"any": parts}


def _count(cur: duckdb.DuckDBPyConnection, table: str, condition: str) -> int:
    return cur.execute(f"SELECT count(*) FROM {table} WHERE {condition}").fetchone()[0]


def _repeats(cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict], blanks_fail: bool) -> tuple[int, dict | None, bool]:
    """(rows that fail, their Filter, whether the filter was cut) for a key or a no-repeats check."""
    refs = [qi(column["name"]) for column in columns]
    blank = "(" + " OR ".join(blank_sql(ref, column["family"]) for ref, column in zip(refs, columns)) + ")"
    marked = f"SELECT {', '.join(refs)}, {blank} AS __b, count(*) OVER (PARTITION BY {blank}, {', '.join(refs)}) AS __n FROM {table}"
    blanks, repeated = cur.execute(
        f"SELECT count(*) FILTER (WHERE __b), count(*) FILTER (WHERE NOT __b AND __n > 1) FROM ({marked})"
    ).fetchone()
    parts: list[dict] = []
    if blanks_fail and blanks:
        parts += [{"col": column["name"], "op": "is_blank"} for column in columns]
    cut = False
    if repeated:
        found = cur.execute(f"SELECT DISTINCT {', '.join(refs)} FROM ({marked}) WHERE NOT __b AND __n > 1 ORDER BY ALL LIMIT {REPEATS + 1}").fetchall()
        cut, found = len(found) > REPEATS, found[:REPEATS]
        if len(columns) == 1:
            parts.append({"col": columns[0]["name"], "op": "in", "value": [cell(row[0]) for row in found]})
        else:
            names = [column["name"] for column in columns]
            parts += [{"all": [{"col": name, "op": "=", "value": cell(item)} for name, item in zip(names, row)]} for row in found]
    return (blanks if blanks_fail else 0) + repeated, _any(parts), cut


def _failing(check: dict, columns: list[dict], table: str) -> dict | None:
    """The Filter of the rows that fail a check that is judged row by row."""
    kind = check["kind"]
    if kind == "no_blanks":
        return _any([{"col": _column(columns, name, table)["name"], "op": "is_blank"} for name in _names(check)])
    if kind == "one_of":
        name = _column(columns, check["col"], table)["name"]  # a blank is not a value: only filled cells are judged
        return {"all": [{"col": name, "op": "not_blank"}, {"col": name, "op": "not_in", "value": check["values"]}]}
    if kind == "between":
        column = _column(columns, check["col"], table)
        if column["family"] not in ("int", "decimal", "date", "datetime"):  # text would be compared letter by letter
            raise UserError(f'"{column["name"]}" is not a number or date column.', "Use Accepted values for text.")
        name = column["name"]
        sides = [(key, op) for key, op in (("min", "<"), ("max", ">")) if check.get(key) not in (None, "")]
        return _any([{"col": name, "op": op, "value": check[key]} for key, op in sides])
    return {"not": check["where"]}


def _judge(cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict], name: str, rows: int, check: dict) -> dict:
    """{"status", "failing", "filter"} of one check with its named values written in."""
    values.refuse_missing(check)
    _shape(check)
    kind = check["kind"]
    if kind == "row_count":
        low, high = _whole(check, "min"), _whole(check, "max")
        fits = (low is None or rows >= low) and (high is None or rows <= high)
        return {"status": "pass" if fits else "fail", "failing": None, "filter": None}
    if kind in ("key", "no_repeats"):
        failing, model, cut = _repeats(cur, table, [_column(columns, col, name) for col in _names(check)], kind == "key")
        found = {"status": "fail" if failing else "pass", "failing": failing, "filter": model}
        return {**found, "filter_cut": True} if cut else found
    model = _failing(check, columns, name)
    failing = _count(cur, table, compile_filter(model, columns, name))
    return {"status": "fail" if failing else "pass", "failing": failing, "filter": model if failing else None}


def _read(case: Case, cur: duckdb.DuckDBPyConnection, nid: str, checks: list[dict], at: str | None = None) -> dict:
    """The results of some checks of a table, read on `cur` from the table as it ends, or as it
    leaves the step `at` (a step id, or "start")."""
    node = get_node(case.recipe, nid)
    table, there = engine.ensure_at(case, nid, at), engine.at_step(case, nid, at)
    columns, rows, known = there["columns"], there["rows"], case.recipe.get("values")
    found = []
    for check in checks:
        result = {"id": check.get("id"), "kind": check.get("kind"), "label": describe(check)}
        try:
            with time_limit(cur, READ_LIMIT_S):
                result.update(_judge(cur, table, columns, node["name"], rows, values.fill(check, known)))
        except UserError as exc:
            result.update(status="error", failing=None, filter=None, error=exc.sentence())
        except duckdb.Error as exc:
            result.update(status="error", failing=None, filter=None, error=db_error(exc, f'The check "{result["label"]}"').sentence())
        found.append(result)
    return {
        "rows": rows,
        "passed": sum(result["status"] == "pass" for result in found),
        "failed": sum(result["status"] != "pass" for result in found),
        "checks": found,
    }


def results(case: Case, nid: str, lane: str | None = None, at: str | None = None) -> dict:
    """Every check of a table, read now on the table as it stands after its last step (see the
    module docstring), or with `at` as it leaves that step: a check on a column that is not
    there yet at that step answers "error" with the reason. A table without checks is not even
    built. With a lane, a newer call on it stops this one."""
    with case.db(lane) as cur:
        checks = get_node(case.recipe, nid).get("checks") or []
        if not checks:
            return {"rows": None, "passed": 0, "failed": 0, "checks": []}
        return _read(case, cur, nid, checks, at)


# ---------------------------------------------------------------- operations on the recipe


def _refuse_unreadable(case: Case, nid: str, check: dict) -> None:
    """UserError when a check cannot be read on the table as it is now."""
    with case.db() as cur:
        result = _read(case, cur, nid, [check])["checks"][0]
    if result["status"] == "error":
        raise UserError(result["error"])


def get_check(node: dict, check_id: Any) -> dict:
    check = next((check for check in node.get("checks") or [] if check["id"] == check_id), None)
    if check is None:
        raise NotFound("That check no longer exists.")
    return check


def add_check(case: Case, nid: str, check: Any) -> str:
    """Add a check to a table and return its id. One undo step; nothing is built."""
    check = _kept(check)
    with case.lock:
        node = get_node(case.recipe, nid)
        if len(node.get("checks") or []) >= CHECKS_MAX:
            raise UserError(f"A table holds at most {limit_said('CHECKS_MAX', CHECKS_MAX)}.")
        _refuse_unreadable(case, nid, check)

        def mutate(recipe: dict) -> str:
            counters = recipe.setdefault("seq", {})
            counters["check"] = int(counters.get("check", 0)) + 1
            check_id = f"k{counters['check']}"
            recipe["nodes"][nid].setdefault("checks", []).append({"id": check_id, **check})
            return check_id

        return case.commit(f"{node['name']}: Added the check - {describe(check)}", mutate)


def update_check(case: Case, nid: str, check_id: str, check: Any) -> None:
    """Replace the settings of a check. One undo step."""
    check = _kept(check)
    with case.lock:
        node = get_node(case.recipe, nid)
        get_check(node, check_id)
        _refuse_unreadable(case, nid, check)

        def mutate(recipe: dict) -> None:
            listed = recipe["nodes"][nid]["checks"]
            listed[listed.index(get_check(recipe["nodes"][nid], check_id))] = {"id": check_id, **check}

        case.commit(f"{node['name']}: Changed the check - {describe(check)}", mutate)


def delete_check(case: Case, nid: str, check_id: str) -> None:
    with case.lock:
        node = get_node(case.recipe, nid)
        check = get_check(node, check_id)

        def mutate(recipe: dict) -> None:
            target = recipe["nodes"][nid]
            target["checks"] = [other for other in target["checks"] if other["id"] != check_id]
            if not target["checks"]:
                del target["checks"]

        case.commit(f"{node['name']}: Removed the check - {describe(check)}", mutate)
