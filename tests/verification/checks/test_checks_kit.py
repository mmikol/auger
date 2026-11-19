"""Tools shared by the checks tests, and tests of those tools.

app/checks.py works on a DuckDB cursor and plain names, so these tests build their own databases
(set up like SPEC 1.4) and never open a case. A fix is a recipe step, but the steps module is not
used here: `apply_step` carries a step out by hand in SQL, following SPEC 3.5 to the letter and
refusing any field the spec does not name; `condition` does the same for the filter model of
SPEC 2.1. A check passes only when its fix, applied this way, makes the check go away.

Import from the other test files of this folder:
    from tests.verification.checks.test_checks_kit import cur, make, run, ...
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime
from typing import Any, Iterator

import duckdb
import pytest

from app import checks

CONFIG = {
    "autoinstall_known_extensions": False,
    "autoload_known_extensions": False,
    "ieee_floating_point_ops": False,
    "preserve_insertion_order": True,
    "threads": 2,
}
HIDDEN = {"__rid": "VARCHAR", "__ord": "BIGINT"}
WHITE_SPACE = " \t\n\r "
BANNED = re.compile(
    r"\b(null|tuple|cardinality|predicate|p-value|significant|standard deviation|outlier|regex)", re.IGNORECASE
)
CHECK_FIELDS = {
    "id", "kind", "level", "title", "says", "columns", "rows", "impact", "explained_by", "examples", "show", "fixes",
    "more",
}  # fmt: skip
FIX_FIELDS = {"label", "step", "assumption", "columns", "by_row", "open_form"}
KINDS = {
    "mixed_units", "exact_copies", "repeated_key", "spellings", "stray_cells", "totals_row", "far_out", "negatives",
    "blanks", "out_of_scope", "date_gaps", "partial_period", "date_order", "odd_dates", "time_zones", "lost_zeros",
    "squashed_numbers", "constant", "empty", "blank_words",
}  # fmt: skip
STEP_PARAMS = {  # SPEC 3.5: op -> (required params, optional params)
    "update": ({"set", "where"}, set()),
    "dedupe": ({"keys", "keep"}, set()),
    "map_values": ({"col", "map"}, set()),
    "delete_rows": ({"rids"}, set()),
    "edit_cells": ({"edits"}, set()),
    "filter": ({"where", "mode"}, set()),
    "drop_columns": ({"cols"}, set()),
    "text": ({"cols", "fn"}, set()),
    "formula": ({"name", "expr"}, {"after"}),
}
_INTS = {"TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT"}
_COMPARE = {"=", "!=", ">", ">=", "<", "<="}
_TEXT_OPS = {"contains", "not_contains", "starts_with", "ends_with"}


def connect(path: str = ":memory:") -> duckdb.DuckDBPyConnection:
    """A database set up the way the app sets up a case's (SPEC 1.4), on two threads."""
    con = duckdb.connect(path, config=CONFIG)
    con.execute("SET GLOBAL TimeZone = 'UTC'")
    return con


@pytest.fixture
def cur() -> Iterator[duckdb.DuckDBPyConnection]:
    con = connect()
    yield con.cursor()
    con.close()


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def text(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def family(type_name: str) -> str:
    kind = type_name.upper()
    if kind == "VARCHAR":
        return "text"
    if kind in _INTS:
        return "int"
    if kind in ("DOUBLE", "FLOAT") or kind.startswith("DECIMAL"):
        return "decimal"
    if kind == "BOOLEAN":
        return "bool"
    if kind == "DATE":
        return "date"
    return "datetime" if kind.startswith("TIMESTAMP") else "other"


def visible(cur: duckdb.DuckDBPyConnection, table: str) -> list[dict]:
    """The visible columns of a table as the checks take them: [{"name", "type"}]."""
    described = cur.execute(f"DESCRIBE {q(table)}").fetchall()
    return [{"name": row[0], "type": row[1]} for row in described if row[0] not in HIDDEN]


def make(cur: duckdb.DuckDBPyConnection, table: str, columns: dict[str, str], rows: list) -> list[dict]:
    """A typed table as the engine stores one: the visible columns, then the row number as text
    (__rid) and as a number (__ord). Returns the visible columns."""
    defs = ", ".join(f"{q(name)} {kind}" for name, kind in columns.items())
    cur.execute(f"CREATE OR REPLACE TABLE {q(table)} ({defs}, __rid VARCHAR, __ord BIGINT)")
    listed = [f"({', '.join(map(_cell_sql, row))}, '{i}', {i})" for i, row in enumerate(rows, 1)]
    for start in range(0, len(listed), 2000):  # written out as literals: binding values one by one is slow
        cur.execute(f"INSERT INTO {q(table)} VALUES {', '.join(listed[start : start + 2000])}")
    return visible(cur, table)


def _cell_sql(value: Any) -> str:
    """A Python value of a test row as SQL: None is blank, dates and times go in as ISO text."""
    if value is None:
        return "NULL"
    if isinstance(value, float) and not math.isfinite(value):
        return f"CAST('{value}' AS DOUBLE)"  # nan, inf
    if isinstance(value, (bool, int, float)):
        return str(value)
    return text(value.isoformat(sep=" ") if isinstance(value, datetime) else str(value))


def make_from(cur: duckdb.DuckDBPyConnection, table: str, select: str) -> list[dict]:
    """The same from a SELECT; the rows are numbered in the order the SELECT gives them."""
    cur.execute(
        f"CREATE OR REPLACE TABLE {q(table)} AS SELECT * EXCLUDE (__n), CAST(__n AS VARCHAR) AS __rid, "
        f"__n AS __ord FROM (SELECT *, row_number() OVER () AS __n FROM ({select}))"
    )
    return visible(cur, table)


def run(cur: duckdb.DuckDBPyConnection, table: str, **options: Any) -> dict:
    return checks.run_checks(cur, table, visible(cur, table), **options)


def find(result: dict, ident: str) -> dict | None:
    """The check with this id, or None."""
    return next((check for check in result["checks"] if check["id"] == ident), None)


def ids(result: dict, kind: str | None = None) -> list[str]:
    return [check["id"] for check in result["checks"] if kind is None or check["kind"] == kind]


def scalar(cur: duckdb.DuckDBPyConnection, sql: str) -> Any:
    return cur.execute(sql).fetchone()[0]


# ---------------------------------------------------------------- the filter model of SPEC 2.1, by hand


def _blank(ref: str, fam: str) -> str:
    return f"({ref} IS NULL OR trim({ref}, {text(WHITE_SPACE)}) = '')" if fam == "text" else f"({ref} IS NULL)"


def _literal(value: Any, fam: str) -> str:
    """A filter value as SQL. The value must have the JSON shape SPEC 1.5 gives its family."""
    if fam == "text":
        assert isinstance(value, str), f"a text column is compared with text, not {value!r}"
        return text(value)
    if fam in ("int", "decimal"):
        if isinstance(value, str):  # SPEC 1.5: a whole number too large for JavaScript travels as text
            assert re.fullmatch(r"-?\d+", value) and abs(int(value)) > 2**53 - 1, f"not a number: {value!r}"
            return value
        assert isinstance(value, (int, float)) and not isinstance(value, bool), f"not a number: {value!r}"
        assert abs(value) <= 2**53 - 1, f"too large for a JSON number: {value!r}"
        return repr(value)
    if fam == "bool":
        assert isinstance(value, bool), f"not yes/no: {value!r}"
        return "TRUE" if value else "FALSE"
    assert fam in ("date", "datetime"), f"a column of family {fam} cannot be compared"
    assert isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}( \d{2}:\d{2}:\d{2})?", value), value
    assert 1900 <= int(value[:4]) <= 2100, f"a filter cannot name the year of {value} (SPEC 1.4: 1900 to 2100)"
    assert fam == "datetime" or len(value) == 10, f"a date column is compared with a day, not {value!r}"
    return f"TIMESTAMP {text(value)}" if fam == "datetime" else f"DATE {text(value)}"


def condition(model: Any, columns: list[dict], hidden: bool = False) -> str:
    """SQL that is true on the rows a Filter of SPEC 2.1 selects (never NULL).

    `hidden` lets the filter name the row id, as a "Show rows" filter may; a filter inside a step
    may not, because a step only sees the visible columns."""
    assert isinstance(model, dict), f"not a filter: {model!r}"
    for key, joiner, empty in (("all", " AND ", "TRUE"), ("any", " OR ", "FALSE")):
        if key in model:
            assert set(model) == {key} and isinstance(model[key], list), model
            parts = [condition(part, columns, hidden) for part in model[key]]
            return f"({joiner.join(parts)})" if parts else empty
    if "not" in model:
        assert set(model) == {"not"}, model
        return f"(NOT {condition(model['not'], columns, hidden)})"
    if "sql" in model:
        assert set(model) == {"sql"} and isinstance(model["sql"], str), model
        assert "__rid" not in model["sql"] and "__ord" not in model["sql"], "free SQL must not name hidden columns"
        return f"coalesce(({model['sql']}), FALSE)"
    assert set(model) == {"col", "op", "value"}, f"a condition is col + op + value: {model!r}"
    name, op, value = model["col"], model["op"], model["value"]
    kinds = {column["name"]: column["type"] for column in columns} | (HIDDEN if hidden else {})
    assert name in kinds, f"the filter names {name!r}, which is not a column it can see"
    ref, fam = q(name), family(kinds[name])
    blank = _blank(ref, fam)
    if op in ("is_blank", "not_blank"):
        assert value is None, model
        return blank if op == "is_blank" else f"(NOT {blank})"
    if op in ("=", "!="):
        same = blank if value is None else f"({ref} IS NOT DISTINCT FROM {_literal(value, fam)})"
        return same if op == "=" else f"(NOT {same})"
    if op in ("in", "not_in"):
        assert isinstance(value, list) and value, model
        exact = [_literal(item, fam) for item in value if item is not None]
        tests = ([f"coalesce({ref} IN ({', '.join(exact)}), FALSE)"] if exact else []) + ([blank] if None in value else [])
        return f"({' OR '.join(tests)})" if op == "in" else f"(NOT ({' OR '.join(tests)}))"
    if op == "between":
        assert isinstance(value, list) and len(value) == 2, model
        low, high = (_literal(bound, fam) for bound in value)
        return f"coalesce({ref} >= {low} AND {ref} <= {high}, FALSE)"
    if op == "matches":
        assert isinstance(value, str) and value and fam == "text", model
        return f"coalesce(regexp_matches({ref}, {text(value)}), FALSE)"
    if op in _TEXT_OPS:
        assert isinstance(value, str) and value and fam == "text", model
        found = f"coalesce({op.removeprefix('not_')}(lower({ref}), {text(value.lower())}), FALSE)"
        return f"(NOT {found})" if op == "not_contains" else found
    assert op in _COMPARE, f"{op!r} is not an operator of SPEC 2.1"
    return f"coalesce({ref} {op} {_literal(value, fam)}, FALSE)"


def shown(cur: duckdb.DuckDBPyConnection, table: str, check: dict) -> int:
    """How many rows the check's "Show rows" filter selects."""
    return scalar(cur, f"SELECT count(*) FROM {q(table)} WHERE {condition(check['show'], visible(cur, table), True)}")


# ---------------------------------------------------------------- the steps of SPEC 3.5, by hand

_TEXT_FN = {
    "trim": "trim({c}, {ws})",
    "clean": "regexp_replace(trim({c}, {ws}), '[\\s\\x{{00A0}}]+', ' ', 'g')",
    "upper": "upper({c})",
    "lower": "lower({c})",
}


def _cell(value: Any, kind: str) -> str:
    """A typed cell value of an edit as SQL (JSON scalar or null, SPEC 3.5 edit_cells)."""
    return "NULL" if value is None else f"CAST({_literal(value, family(kind))} AS {kind})"


def step_sql(table: str, step: dict, columns: list[dict]) -> str:
    """SELECT <visible columns>, __rid, __ord for one step over a table, or an AssertionError when
    the step is not exactly what SPEC 3.5 defines."""
    assert set(step) == {"op", "params"}, f"a fix step is op + params: {step!r}"
    op, p = step["op"], step["params"]
    assert op in STEP_PARAMS, f"{op!r} is not a step the checks may offer"
    required, optional = STEP_PARAMS[op]
    assert required <= set(p) <= required | optional, f"{op} takes {sorted(required)}, got {sorted(p)}"
    names = [column["name"] for column in columns]
    kinds = {column["name"]: column["type"] for column in columns}
    out = {name: q(name) for name in names}
    where = ""
    if op == "update":
        assert isinstance(p["set"], list) and p["set"], p
        test = None if p["where"] is None else condition(p["where"], columns)
        for item in p["set"]:
            assert set(item) == {"col", "expr"} and item["col"] in kinds and isinstance(item["expr"], str), item
            ref = q(item["col"])
            out[item["col"]] = f"({item['expr']})" if test is None else f"CASE WHEN {test} THEN ({item['expr']}) ELSE {ref} END"
    elif op == "dedupe":
        assert p["keys"] is None or (isinstance(p["keys"], list) and p["keys"] and set(p["keys"]) <= set(names)), p
        assert p["keep"] in ("first", "last"), p
        same = ", ".join(q(name) for name in (p["keys"] or names))
        where = f" QUALIFY row_number() OVER (PARTITION BY {same} ORDER BY __ord {'ASC' if p['keep'] == 'first' else 'DESC'}) = 1"
    elif op == "map_values":
        assert p["col"] in kinds and isinstance(p["map"], dict) and p["map"], p
        ref, fam = q(p["col"]), family(kinds[p["col"]])
        whens = []
        for old, new in p["map"].items():
            assert isinstance(old, str) and isinstance(new, str), f"map_values maps text to text: {old!r} -> {new!r}"
            test = _blank(ref, fam) if not old.strip() else f"CAST({ref} AS VARCHAR) = {text(old)}"
            whens.append(f"WHEN {test} THEN {'NULL' if not new.strip() else f'CAST({text(new)} AS {kinds[p['col']]})'}")
        out[p["col"]] = f"CASE {' '.join(whens)} ELSE {ref} END"
    elif op == "delete_rows":
        assert isinstance(p["rids"], list) and p["rids"] and all(isinstance(rid, str) for rid in p["rids"]), p
        where = f" WHERE __rid NOT IN ({', '.join(text(rid) for rid in p['rids'])})"
    elif op == "edit_cells":
        assert isinstance(p["edits"], list) and p["edits"], p
        by_col: dict[str, list[str]] = {}
        for edit in p["edits"]:
            assert set(edit) == {"rid", "col", "value"} and isinstance(edit["rid"], str) and edit["col"] in kinds, edit
            by_col.setdefault(edit["col"], []).append(
                f"WHEN __rid = {text(edit['rid'])} THEN {_cell(edit['value'], kinds[edit['col']])}"
            )
        for name, whens in by_col.items():
            out[name] = f"CASE {' '.join(whens)} ELSE {q(name)} END"
    elif op == "filter":
        assert p["mode"] in ("keep", "remove"), p
        test = condition(p["where"], columns)
        where = f" WHERE {test}" if p["mode"] == "keep" else f" WHERE NOT {test}"
    elif op == "drop_columns":
        assert isinstance(p["cols"], list) and p["cols"] and set(p["cols"]) <= set(names), p
        out = {name: ref for name, ref in out.items() if name not in p["cols"]}
        assert out, "a step may not remove every column"
    elif op == "text":
        assert isinstance(p["cols"], list) and p["cols"] and p["fn"] in _TEXT_FN, p
        for name in p["cols"]:
            assert family(kinds[name]) == "text", f"{name} is not a text column"
            out[name] = _TEXT_FN[p["fn"]].format(c=q(name), ws=text(WHITE_SPACE))
    else:  # formula: a new column at the end, or a new value for the column of that name
        assert isinstance(p["name"], str) and p["name"] and not p["name"].startswith("__"), p
        assert isinstance(p["expr"], str) and p["expr"].strip() and "after" not in p, p
        same = next((name for name in names if name.casefold() == p["name"].casefold()), p["name"])
        out[same] = f"({p['expr']})"
    select = ", ".join(f"{expr} AS {q(name)}" for name, expr in out.items())
    return f"SELECT {select}, __rid, __ord FROM {q(table)}{where}"


def apply_step(cur: duckdb.DuckDBPyConnection, table: str, step: dict) -> list[dict]:
    """Carry out one step on the table, in place. Returns the new visible columns."""
    select = step_sql(table, step, visible(cur, table))
    cur.execute(f"CREATE OR REPLACE TABLE {q(table)} AS SELECT * FROM ({select}) ORDER BY __ord")
    return visible(cur, table)


def apply_fix(cur: duckdb.DuckDBPyConnection, table: str, check: dict, which: int = 0) -> None:
    apply_step(cur, table, check["fixes"][which]["step"])


# ---------------------------------------------------------------- what every check must look like


def banned(words: str) -> re.Match | None:
    """A banned word in a sentence of ours. What a cell says is quoted and is the user's own:
    a cell that reads "NULL" may be named as such."""
    return BANNED.search(re.sub(r'"[^"]*"', '""', words))


def well_formed(cur: duckdb.DuckDBPyConnection, table: str, result: dict) -> None:
    """The shape of SPEC 6 for every check of a result: fields, value types, plain words, a show
    filter that runs, fix steps that compile, red before amber before note."""
    columns = visible(cur, table)
    names = {column["name"] for column in columns}
    assert set(result) == {"grain", "checks"}
    json.dumps(result, allow_nan=False)  # plain dicts all the way down, ready for the API
    grain = result["grain"]
    assert set(grain) == {"keys", "sentence", "repeats"}
    assert grain["keys"] is None or (grain["keys"] and set(grain["keys"]) <= names)
    assert isinstance(grain["sentence"], str) and grain["sentence"] and isinstance(grain["repeats"], int)
    assert not banned(grain["sentence"])
    seen = [check["id"] for check in result["checks"]]
    assert len(seen) == len(set(seen)), f"check ids repeat: {seen}"
    order = [("red", "amber", "note").index(check["level"]) for check in result["checks"]]
    assert order == sorted(order), "red checks come first, notes last"
    for check in result["checks"]:
        ident = check["id"]
        assert set(check) == CHECK_FIELDS, ident
        assert check["kind"] in KINDS and ident.split(":")[0] == check["kind"], ident
        assert isinstance(check["rows"], int) and check["rows"] >= 0, ident
        assert set(check["columns"]) <= names, ident
        assert all(isinstance(example, str) for example in check["examples"]) and len(check["examples"]) <= 5, ident
        for words in (check["title"], check["says"]):
            assert isinstance(words, str) and words.strip() and not banned(words), f"{ident}: {words}"
        assert isinstance(check["more"], str) and not banned(check["more"]), ident
        if check["impact"] is not None:
            assert set(check["impact"]) == {"measure", "share", "text"}, ident
            assert 0 <= check["impact"]["share"] <= 1 and check["impact"]["text"], ident
            assert check["impact"]["measure"] is None or check["impact"]["measure"] in names, ident
        if check["explained_by"] is not None:
            assert set(check["explained_by"]) == {"col", "values", "text"}, ident
            assert check["explained_by"]["col"] in names and check["explained_by"]["values"], ident
            assert not banned(check["explained_by"]["text"]), ident
        if check["show"] is not None:
            shown(cur, table, check)
        for fix in check["fixes"]:
            assert set(fix) == FIX_FIELDS, ident
            assert fix["label"] and fix["assumption"] and set(fix["columns"]) <= names, ident
            assert not banned(fix["label"]) and not banned(fix["assumption"]), ident
            assert isinstance(fix["by_row"], bool) and isinstance(fix["open_form"], bool), ident
            cur.execute(f"DESCRIBE {step_sql(table, fix['step'], columns)}")


# ---------------------------------------------------------------- the tools do what the spec says


def test_blank_means_missing_or_white_space_text(cur):
    columns = make(cur, "t", {"a": "VARCHAR", "n": "BIGINT"}, [("x", 1), ("", 2), ("  ", None), (None, 4)])
    count = lambda model: scalar(cur, f"SELECT count(*) FROM t WHERE {condition(model, columns)}")  # noqa: E731
    assert count({"col": "a", "op": "is_blank", "value": None}) == 3
    assert count({"col": "a", "op": "in", "value": ["x", None]}) == 4
    assert count({"col": "a", "op": "not_in", "value": ["x"]}) == 3
    assert count({"col": "n", "op": ">", "value": 1}) == 2
    assert count({"not": {"col": "n", "op": ">", "value": 1}}) == 2
    assert count({"any": [{"col": "n", "op": "=", "value": 1}, {"sql": "n = 4"}]}) == 2


def test_a_step_filter_cannot_name_the_row_id_but_a_show_filter_can(cur):
    columns = make(cur, "t", {"a": "VARCHAR"}, [("x",), ("y",)])
    by_row = {"col": "__rid", "op": "in", "value": ["2"]}
    assert scalar(cur, f"SELECT count(*) FROM t WHERE {condition(by_row, columns, hidden=True)}") == 1
    with pytest.raises(AssertionError):
        step_sql("t", {"op": "filter", "params": {"where": by_row, "mode": "remove"}}, columns)


def test_steps_are_carried_out_as_the_spec_says(cur):
    make(cur, "t", {"k": "VARCHAR", "n": "BIGINT"}, [("a", 1), ("a", 2), ("b", 3), (" ", 4), ("b", 3)])
    apply_step(cur, "t", {"op": "dedupe", "params": {"keys": None, "keep": "first"}})
    assert cur.execute("SELECT __rid FROM t ORDER BY __ord").fetchall() == [("1",), ("2",), ("3",), ("4",)]
    apply_step(cur, "t", {"op": "dedupe", "params": {"keys": ["k"], "keep": "last"}})
    assert cur.execute("SELECT k, n FROM t ORDER BY __ord").fetchall() == [("a", 2), ("b", 3), (" ", 4)]
    apply_step(cur, "t", {"op": "map_values", "params": {"col": "k", "map": {"": "none", "a": ""}}})
    assert cur.execute("SELECT k FROM t ORDER BY __ord").fetchall() == [(None,), ("b",), ("none",)]
    swap = [{"col": "n", "expr": "n * 10"}, {"col": "k", "expr": "CAST(n AS VARCHAR)"}]  # both read the old row
    apply_step(cur, "t", {"op": "update", "params": {"set": swap, "where": {"col": "n", "op": ">=", "value": 3}}})
    assert cur.execute("SELECT k, n FROM t ORDER BY __ord").fetchall() == [(None, 2), ("3", 30), ("4", 40)]
    apply_step(cur, "t", {"op": "edit_cells", "params": {"edits": [{"rid": "2", "col": "n", "value": 7}]}})
    apply_step(cur, "t", {"op": "delete_rows", "params": {"rids": ["4"]}})
    apply_step(cur, "t", {"op": "formula", "params": {"name": "K", "expr": "coalesce(k, 'z')"}})
    assert cur.execute("SELECT k, n FROM t ORDER BY __ord").fetchall() == [("z", 7), ("3", 30)]
    assert apply_step(cur, "t", {"op": "drop_columns", "params": {"cols": ["n"]}}) == [{"name": "k", "type": "VARCHAR"}]


def test_a_step_with_a_field_the_spec_does_not_name_is_refused(cur):
    columns = make(cur, "t", {"a": "VARCHAR"}, [("x",)])
    with pytest.raises(AssertionError):
        step_sql("t", {"op": "dedupe", "params": {"keys": None, "keep": "first", "by": "a"}}, columns)
    with pytest.raises(AssertionError):
        step_sql("t", {"op": "filter", "params": {"where": {"col": "a", "op": "is", "value": "x"}, "mode": "keep"}}, columns)
    with pytest.raises(AssertionError):
        step_sql("t", {"op": "filter", "params": {"where": {"col": "a", "op": "=", "value": 5}, "mode": "keep"}}, columns)
