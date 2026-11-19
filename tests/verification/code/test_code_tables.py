"""Generated code gives what the engine gives, for every kind of table of the catalog (SPEC 21).

Each table is made the ordinary way; its generated code is then run as a Python table over the same
inputs (in the worker process) and the two tables must be the same: column names and types, row
identities, order, every cell. On awkward inputs, on an input without rows, on an input read at a
step, and with column names that hold spaces, quotes and an accent."""

from __future__ import annotations

import pytest

from app import catalog, codegen, engine, nodes
from app.errors import UserError
from tests.helpers import add_step, add_table
from tests.verification.code.test_code_kit import WILD, empty, nid, same, snapshot  # noqa: F401
from tests.verification.core.test_catalog import tables  # noqa: F401 - a complete form for every kind of table

KINDS = [kind for kind in nodes.KINDS if kind not in ("python", "source")]  # source: test_code_files.py
ARGUMENTS = {0: "def node():", 1: "def node(df):", 2: "def node(left, right):"}


def twin(case, made: str, what: str) -> dict:
    """Run the generated code of a table as a Python table over the same inputs and compare."""
    node = case.recipe["nodes"][made]
    entry = codegen.node_code(case, made)["base"]
    assert entry["error"] is None and entry["runs"] and entry["how"] in ("pandas", "user_sql"), (what, entry)  # code phase: pandas, an SQL table stays SQL
    assert entry["code"].startswith(ARGUMENTS.get(len(node["inputs"]), "def node(*tables):") + "\n    # "), entry["code"]
    inputs = [{"table": source, "at": spot} if spot else source for source, spot in zip(node["inputs"], node.get("at") or [None] * len(node["inputs"]))]
    copy = nodes.add_node(case, "python", inputs, {"code": entry["code"]})
    assert engine.node_status(case, copy)["status"] == "ok"
    same(snapshot(case, made), snapshot(case, copy), f"{what} ({entry['how']})\n{entry['code']}")
    return entry


def test_every_kind_of_table_is_tried():
    assert set(KINDS) | {"python", "source"} == set(nodes.KINDS) == {entry["kind"] for entry in catalog.NODES}


PANDAS_KINDS = [kind for kind in KINDS if kind != "sql"]  # an SQL table stays SQL in both languages (test_code_sql_tables.py)


@pytest.mark.parametrize("kind", PANDAS_KINDS)
def test_the_generated_code_of_a_table_gives_the_engines_table(case, tables, kind):
    inputs, form = tables[kind]
    entry = twin(case, nodes.add_node(case, kind, inputs, form), kind)
    assert entry["how"] == ("user_sql" if kind == "sql" else "pandas") and entry["label"] == catalog.node(kind)["label"]


@pytest.mark.parametrize("kind", PANDAS_KINDS)
def test_the_same_when_the_first_table_has_no_rows(case, nid, tables, kind):
    inputs, form = tables[kind]
    empty(case, nid)
    try:
        made = nodes.add_node(case, kind, inputs, form)
    except UserError:
        pytest.skip("the engine itself refuses this table without rows")
    twin(case, made, f"{kind}, no rows")


@pytest.mark.parametrize("kind", [kind for kind in PANDAS_KINDS if kind not in ("sequence", "blank")])
def test_the_same_with_spaces_quotes_and_accents_in_the_column_names(case, nid, tables, kind):
    inputs, form = tables[kind]
    add_step(case, nid, "rename", map=WILD)
    moved = catalog.moved(catalog.node(kind), form, [WILD, {}], inputs)
    try:
        made = nodes.add_node(case, kind, inputs, moved)
    except UserError:
        pytest.skip("SQL typed by hand in this form names the columns the plain way")
    twin(case, made, f"{kind}, wild names")


@pytest.mark.parametrize("kind", [kind for kind in KINDS if kind not in ("sequence", "blank", "sql")])
def test_the_same_for_a_table_made_from_the_rows_at_a_step(case, nid, tables, kind):
    inputs, form = tables[kind]
    first = add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 0})
    add_step(case, nid, "drop_columns", cols=["weight"])  # a later step: the table reads its input before it
    made = nodes.add_node(case, kind, [{"table": inputs[0], "at": first}, *inputs[1:]], form)
    twin(case, made, f"{kind}, at a step")


IS_B = {"col": "label", "op": "=", "value": "b"}
MORE = [
    ("join", 2, {"on": [{"left": "label", "right": "label"}], "how": "inner", "match": "loose", "take": ["price"]}),
    ("join", 2, {"on": [{"left": "label", "right": "label"}], "how": "full"}),
    ("join", 2, {"on": [{"left": "label", "right": "label"}], "how": "left_only"}),
    ("join", 2, {"on": [{"left": "label", "right": "label"}], "how": "right", "one": "first"}),
    ("join", 2, {"on": [{"left": "label", "right": "label"}], "how": "left_match"}),
    ("join", 2, {"how": "cross"}),
    ("join", 2, {"on": [{"left": "units", "right": "price", "op": "<="}], "how": "left", "one": "last", "prefix": "p_"}),
    ("append", 2, {"by": "position", "columns": "shared", "label": False}),
    ("append", 2, {"by": "name", "columns": "first"}),
    ("append", 3, {"by": "name"}),
    ("group", 1, {"by": [], "aggs": [{"agg": "count"}, {"agg": "sum", "col": "units"}, {"agg": "avg", "col": "weight"}]}),
    ("group", 1, {"by": [{"col": "label"}, {"col": "day", "grain": "month"}], "aggs": [{"agg": "median", "col": "units"}, {"kind": "share", "where": IS_B}], "subtotals": True}),
    ("group", 1, {"by": [{"col": "late"}], "aggs": [{"agg": "list", "col": "label"}, {"agg": "count_distinct", "col": "note"}, {"agg": "max", "col": "seen"}], "gaps": True}),
    ("pivot", 1, {"rows": [{"col": "label"}], "columns": {"col": "late"}, "value": {"agg": "sum", "col": "units"}, "show": "row", "total_row": True, "total_col": True}),
    ("pivot", 1, {"rows": [], "columns": {"col": "day", "grain": "year"}, "value": {"agg": "count"}}),
    ("unpivot", 1, {"columns": ["label", "units", "day"], "names_to": "what", "values_to": "is"}),
    ("describe", 1, {}),
    ("relate", 1, {}),
    ("count_values", 1, {"columns": ["label", "late"]}),
    ("transpose", 1, {}),
    ("explode", 1, {"col": "note", "by": ","}),
    ("explode", 1, {"col": "note", "how": "json", "position": True}),
    ("sql", 0, {"sql": "select s.label, p.price, count(*) as n -- how many, by label\nfrom stock s left join prices p on s.label = p.label\nwhere s.note is distinct from 'it''s' /* a \"quoted\" note */\ngroup by all order by 1 nulls last, 2"}),
    ("sequence", 0, {"what": "dates", "from": "2026-01-29", "to": "2026-03-02", "step": 1, "unit": "week", "name": "week of"}),
    ("lookup", 2, {"cols": ["label", "note"], "key": "label", "value": "price", "match": "loose"}),
    ("blank", 0, {"columns": ['a "b"', "ç d"]}),
]


@pytest.mark.parametrize("kind, count, form", MORE, ids=[f"{kind}-{number}" for number, (kind, _, _) in enumerate(MORE)])
def test_the_wider_settings_of_the_tables(case, nid, kind, count, form):
    if kind == "sql":
        pytest.skip("an SQL table stays SQL in both languages (test_code_sql_tables.py)")
    other = add_table(case, "prices", ["label", "price"], [["a", "10"], ["B", "20"], ["b", "21"], [None, "5"], [" a", "7"], ["zz", None]], types={"price": "decimal"})
    twin(case, nodes.add_node(case, kind, [nid, other, nid][:count], form), f"{kind} {form}")
