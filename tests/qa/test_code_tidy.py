"""A scan of the generated code of every step and every kind of table (SPEC 46, agent codetidy).

On a made-up table (tests/verification/code/test_code_kit.py: blanks of every kind, accents, quotes, JSON),
every form of the catalog and the wider settings of the parity tests:

- the pandas cell starts with `def node(...)`, its origin comment and the operation: no line of helpers
  before the operation (N = 0; a helper follows the function, at the top level of the cell);
- every helper written after it is called (by the operation or by another helper that is), and each once;
- no SQL string, no `sql(`, no duckdb in a pandas cell;
- the SQL cell holds no internal name (two underscores in front).

That each of these cells still runs and gives the engine's rows is what the parity tests check:
tests/verification/code/test_code_steps.py, test_code_tables.py, test_code_tidy.py."""

from __future__ import annotations

import ast
import re

import pytest

from app import catalog, codegen, codegen_tidy, nodes, sqlplain
from app.errors import UserError
from tests.helpers import add_step, add_table
from tests.verification.code.test_code_kit import nid  # noqa: F401
from tests.verification.code.test_code_steps import EVERY
from tests.verification.code.test_code_tables import MORE as TABLES_MORE
from tests.verification.core.test_catalog import tables  # noqa: F401

HELPERS_BEFORE = 0  # lines of helpers a pandas cell may have before its operation
KINDS = [kind for kind in nodes.KINDS if kind not in ("python", "source", "sql")]  # code of the user's own, a file: not generated here
SQL_TEXT = re.compile(r"^\s*(?:SELECT|WITH)\b.*\bFROM\b", re.I | re.S)  # a text in the code that is an SQL statement


def tidy(code: str, what: str) -> None:
    """The rules of the top of this file for one pandas cell."""
    tree = ast.parse(code)
    assert isinstance(tree.body[0], ast.FunctionDef) and tree.body[0].name == "node", (what, code)
    assert code.split("\n", 2)[1].lstrip().startswith("# "), (what, code)  # the origin comment comes first
    assert codegen_tidy.helper_lines(code) <= HELPERS_BEFORE, (what, code)
    defined = [item.name for item in tree.body[1:] if isinstance(item, ast.FunctionDef)]
    assert len(defined) == len(set(defined)), (what, defined)
    texts = {item.name: ast.get_source_segment(code, item) for item in tree.body[1:] if isinstance(item, ast.FunctionDef)}
    called, todo = set(), [ast.get_source_segment(code, tree.body[0])]
    while todo:  # what node calls, and what that calls
        for name in codegen_tidy._free(todo.pop()) & set(texts) - called:
            called.add(name)
            todo.append(texts[name])
    assert set(defined) <= called, (what, set(defined) - called, code)
    texts = [node.value for node in ast.walk(tree) if isinstance(node, ast.Constant) and isinstance(node.value, str)]
    assert "sql(" not in code and "duckdb" not in code and not any(SQL_TEXT.match(text) for text in texts), (what, code)


def plain_sql(code: str, what: str) -> None:
    assert "__" not in code and not sqlplain.internal(code), (what, code)


@pytest.mark.parametrize("op, form, name", EVERY, ids=[name for _, _, name in EVERY])
def test_the_code_of_every_step(case, nid, op, form, name):
    sid = add_step(case, nid, op, **form)
    entry = codegen.step_code(case, nid, sid)
    assert entry["how"] == "pandas", (name, entry)
    tidy(entry["code"], name)
    plain_sql(codegen.step_code(case, nid, sid, "sql")["code"], name)


@pytest.mark.parametrize("kind", KINDS)
def test_the_code_of_every_kind_of_table(case, tables, kind):
    inputs, form = tables[kind]
    made = nodes.add_node(case, kind, inputs, form)
    entry = codegen.node_code(case, made)["base"]
    assert entry["how"] == "pandas", (kind, entry)
    tidy(entry["code"], kind)
    plain_sql(codegen.node_code(case, made, "sql")["base"]["code"], kind)


@pytest.mark.parametrize("kind, count, form", TABLES_MORE, ids=[f"{kind}-{number}" for number, (kind, _, _) in enumerate(TABLES_MORE)])
def test_the_code_of_the_wider_settings_of_the_tables(case, nid, kind, count, form):
    if kind == "sql":
        pytest.skip("an SQL table is the user's own SQL")
    other = add_table(case, "prices", ["label", "price"], [["a", "10"], ["B", "20"], [None, "5"]], types={"price": "decimal"})
    try:
        made = nodes.add_node(case, kind, [nid, other, nid][:count], form)
    except UserError:
        pytest.skip("the engine refuses these settings here")
    entry = codegen.node_code(case, made)["base"]
    tidy(entry["code"], f"{kind} {form}")
    plain_sql(codegen.node_code(case, made, "sql")["base"]["code"], f"{kind} {form}")


def test_every_kind_is_scanned():
    assert set(KINDS) | {"python", "source", "sql"} == {entry["kind"] for entry in catalog.NODES}
