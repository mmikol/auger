"""Generated code gives what the engine gives, for every step of the catalog (SPEC 21).

Each step is added the ordinary way and the table is recorded. Then the step's generated code is
put in its place (it becomes a python step, run in the worker process like any Python node) and
the table must be the same: column names and types, row identities, order, every cell. Then the
form step is brought back and the table must be the same again. On an awkward table, on the same
table without rows, and with columns whose names hold spaces, quotes and an accent."""

from __future__ import annotations

import pytest

from app import catalog, codegen, engine, steps
from app.errors import UserError
from tests.helpers import add_step
from tests.verification.code.test_code_kit import WILD, empty, nid, same, snapshot  # noqa: F401
from tests.verification.core.test_catalog import STEP_FORMS

A = {"col": "label", "op": "=", "value": "a"}
UP = [{"col": "day", "dir": "asc"}]
MORE = [  # settings beyond the complete forms: what the pandas code must get right, and the wider choices of the SQL ones
    ("rename", {"map": {"label": "note", "note": "label"}}),
    ("rename", {"map": {"units": 'a "b" c', "day": "Day Of"}}),
    ("drop_columns", {"cols": ["label", "seen", "late"]}),
    ("keep_columns", {"cols": ["seen", "label"]}),
    ("reorder_columns", {"order": ["seen", "label", "units"]}),
    ("delete_rows", {"rids": ["2", "9", "no such row", "13"]}),
    ("delete_rows", {"rids": []}),
    ("dedupe", {}),
    ("dedupe", {"keep": "last"}),
    ("dedupe", {"keys": ["label"], "keep": "first"}),
    ("dedupe", {"keys": ["label", "units"], "keep": "last"}),
    ("dedupe", {"keys": ["units"], "keep": "repeats"}),
    ("dedupe", {"keys": ["note", "late"], "keep": "singles"}),
    ("dedupe", {"keys": ["day", "seen"], "keep": "first"}),
    ("dedupe", {"keys": ["weight"], "keep": "first"}),
    ("dedupe", {"keep": "repeats"}),
    ("sort", {"by": [{"col": "units", "dir": "asc"}]}),
    ("sort", {"by": [{"col": "units", "dir": "desc"}, {"col": "day", "dir": "asc"}]}),
    ("sort", {"by": [{"col": "late", "dir": "desc"}, {"col": "seen", "dir": "desc"}, {"col": "units"}]}),
    ("sort", {"by": [{"col": "day", "dir": "desc"}]}),
    ("sort", {"by": [{"col": "label", "dir": "asc"}]}),
    ("sort", {"by": [{"col": "weight", "dir": "desc"}, {"col": "label", "dir": "desc"}]}),
    ("number_rows", {}),
    ("number_rows", {"name": "units"}),
    ("number_rows", {"by": ["label"]}),
    ("filter", {"where": {"col": "label", "op": "is_blank"}, "mode": "remove"}),
    ("filter", {"where": {"any": [{"col": "units", "op": ">", "value": 5}, {"col": "note", "op": "contains", "value": "X"}]}}),
    ("filter", {"where": {"sql": "weight * 2 > units or label is null"}}),
    ("text", {"fn": "upper"}),
    ("text", {"fn": "lower", "cols": ["label"]}),
    ("text", {"fn": "title", "cols": ["note"]}),
    ("text", {"fn": "clean"}),
    ("text", {"fn": "blank"}),
    ("replace", {"find": "X", "with": "•", "mode": "contains"}),
    ("replace", {"find": "[aeiou]", "with": "", "mode": "regex", "case_sensitive": True}),
    ("fill", {"cols": ["units", "weight"], "mode": "down"}),
    ("fill", {"cols": ["label"], "mode": "common"}),
    ("fill", {"cols": ["weight"], "mode": "avg", "by": ["late"]}),
    ("formula", {"name": "ratio", "expr": "units / weight"}),
    ("formula", {"name": "label", "expr": "upper(label) || '-' || coalesce(note, '?')"}),
    ("update", {"set": [{"col": "units", "expr": "units * 10"}, {"col": "note", "expr": "NULL"}], "where": {"col": "late", "op": "=", "value": True}}),
    ("edit_cells", {"edits": [{"rid": "3", "col": "units", "value": "42"}, {"rid": "4", "col": "label", "value": None}, {"rid": "99", "col": "label", "value": "gone"}]}),
    ("add_rows", {"rows": [[None, None, None, None, None, None, None], ["z", "it's \"new\"", "1", "1", "yes", "2026-01-01", "2026-01-01 00:00:00"]]}),
    ("split", {"col": "note", "mode": "pattern", "pattern": "[,;]\\s*", "into": ["one", "two", "three"]}),
    ("merge_columns", {"cols": ["label", "units", "day"], "sep": " | ", "name": "all"}),
    ("running", {"col": "units", "fn": "sum"}),
    ("rank", {"col": "units", "ties": "dense"}),
    ("top_rows", {"order": [{"col": "units", "dir": "desc"}], "n": 3}),
    ("sample", {"how": "percent", "n": 50, "seed": 7}),
    ("random", {"how": "whole", "low": 1, "high": 6, "seed": 3, "name": "dice"}),
    ("map_values", {"col": "units", "map": {"7": "70", "": "0"}}),
    ("set_types", {"columns": {"units": "text", "day": "text", "late": "text"}}),
    ("set_types", {"columns": {"label": "int", "note": {"to": "decimal"}}}),
    ("round", {"cols": ["weight"], "fn": "round", "places": 0}),
    ("if_else", {"name": "size", "cases": [{"where": {"col": "units", "op": ">", "value": 5}, "then": "big"}], "otherwise": {"col": "label"}}),
]
EVERY = [(op, form, f"{op}-form") for op, form in STEP_FORMS.items() if op not in ("python", "sql")] + [(op, form, f"{op}-{number}") for number, (op, form) in enumerate(MORE)]  # sql: test_code_sql.py
HOW: dict[str, set[str]] = {}  # op -> how its code was written, gathered as the tests run


def test_the_forms_cover_every_step_of_the_catalog():
    assert {op for op, _, _ in EVERY} | {"python", "sql"} == set(steps.OPS) == {entry["op"] for entry in catalog.STEPS}  # python: test_code_python.py


def swap(case, nid: str, sid: str, what: str) -> str:
    """Put the generated code of a step in its place, compare, bring the form back, compare."""
    before = snapshot(case, nid)
    was = dict(next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid))
    entry = codegen.step_code(case, nid, sid)
    assert entry["how"] in ("pandas", "sql") and entry["error"] is None and entry["runs"], (what, entry)
    assert entry["code"].startswith("def node(df):\n    # ") and entry["code"].rstrip().splitlines()[-1].lstrip().startswith(("return ", '"""', "'")), entry["code"]
    compile(entry["code"], "generated", "exec")
    codegen.edit_step(case, nid, sid, entry["code"] + "# tried by the test\n")
    now = next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid)
    assert now["op"] == "python" and now["from"] == {"op": was["op"], "params": was["params"]}
    assert engine.node_status(case, nid)["status"] == "ok", engine.node_status(case, nid)["error"]
    same(before, snapshot(case, nid), f"{what} ({entry['how']})\n{entry['code']}")
    codegen.reset_step(case, nid, sid)
    back = next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid)
    assert back["op"] == was["op"] and back["params"] == was["params"] and "from" not in back
    same(before, snapshot(case, nid), f"{what}: after the form came back")
    return entry["how"]


@pytest.mark.parametrize("op, form, name", EVERY, ids=[name for _, _, name in EVERY])
def test_the_generated_code_of_a_step_gives_the_engines_table(case, nid, op, form, name):
    sid = add_step(case, nid, op, **form)
    assert engine.node_status(case, nid)["status"] == "ok"
    saved = next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid)["op"]  # tidy_names is saved as a rename
    HOW.setdefault(saved, set()).add(swap(case, nid, sid, name))


@pytest.mark.parametrize("op, form, name", EVERY, ids=[name for _, _, name in EVERY])
def test_the_same_on_a_table_without_rows(case, nid, op, form, name):
    empty(case, nid)
    try:
        sid = add_step(case, nid, op, **form)
    except UserError:
        pytest.skip("the engine itself refuses this step on an empty table")
    swap(case, nid, sid, f"{name}, no rows")


@pytest.mark.parametrize("op, form, name", EVERY, ids=[name for _, _, name in EVERY])
def test_the_same_with_spaces_quotes_and_accents_in_the_column_names(case, nid, op, form, name):
    add_step(case, nid, "rename", map=WILD)
    moved = catalog.moved(catalog.step(op), form, [WILD])
    try:
        sid = add_step(case, nid, op, **moved)
    except UserError:
        pytest.skip("a formula typed by hand in this form names the columns the plain way")
    swap(case, nid, sid, f"{name}, wild names")


def test_which_steps_are_written_as_pandas_and_which_as_sql(case, nid):
    """Run after the tests above (same file): with lang pandas (the default) every step is plain pandas (SPEC 33)."""
    ops = set(steps.OPS) - {"python", "sql", "tidy_names"}  # python is code already; tidy_names is saved as the rename it comes to
    if set(HOW) != ops:
        pytest.skip("needs the whole file to have run")
    assert {op: how for op, how in HOW.items() if how != {"pandas"}} == {}


def test_a_view_is_a_comment_and_changes_nothing(case, nid):
    sid = add_step(case, nid, "view", type="chart", title="Units per label")
    entry = codegen.step_code(case, nid, sid)
    assert entry["how"] == "view" and entry["label"] == "Chart" and not entry["edited"]
    assert entry["code"] == "def node(df):\n    # Units per label: shows the table as it is here and changes nothing\n    return df\n"
    with pytest.raises(UserError, match="no code to change"):
        codegen.edit_step(case, nid, sid, "def node(df):\n    return df.head(1)\n")
