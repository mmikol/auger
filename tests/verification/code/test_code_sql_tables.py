"""SQL for every kind of table (.build/code-contract.md 3, SPEC 35): a table's generated SQL, saved as an
SQL table (kind "sql"), gives the engine's table, and reset brings the form back with its inputs.

The SQL names its inputs by their table names, as an SQL table reads them, and names no hidden column
(agent sqlclean, SPEC 35.8): the SQL table gives the cells and the order the form gives, its rows
numbered as an SQL table numbers them. Forms: the
complete form of every kind (tests/verification/core/test_catalog.py) and the wider settings of
test_code_tables.py, on the awkward table of the code tests and a made-up price list."""

from __future__ import annotations

import pytest

from app import catalog, codegen, codegen_sql, engine, nodes
from app.errors import UserError
from tests.helpers import add_step, add_table
from tests.verification.code.test_code_kit import WILD, empty, nid, same, snapshot  # noqa: F401
from tests.verification.code.test_code_tables import MORE
from tests.verification.core.test_catalog import tables  # noqa: F401 - a complete form for every kind of table

KINDS = [kind for kind in nodes.KINDS if kind not in ("python", "source", "sql")]  # source: test_code_sql_script.py


def turn(case, made: str, what: str) -> dict:
    """Save the generated SQL of a table as its own SQL, compare, reset, compare."""
    before, node = snapshot(case, made), case.recipe["nodes"][made]
    was = {"kind": node["kind"], "params": node["params"], "inputs": list(node["inputs"])}
    entry = codegen.node_code(case, made, "sql")["base"]
    assert entry["error"] is None and entry["runs"] and entry["how"] == "sql" and entry["lang"] == "sql", (what, entry)
    assert entry["code"].startswith("-- ") and "__" not in entry["code"] and "x.m_" not in entry["code"], entry["code"]  # no hidden or internal name (agent sqlclean)
    for source in node["inputs"]:  # the inputs by their names
        assert f'"{case.recipe["nodes"][source]["name"]}"' in entry["code"], entry["code"]
    codegen_sql.edit_table(case, made, entry["code"] + "-- tried by the test\n")
    now = case.recipe["nodes"][made]
    assert now["kind"] == "sql" and {key: now["from"][key] for key in ("kind", "params", "inputs")} == was
    assert set(now["inputs"]) == set(was["inputs"])  # an SQL table names each table it reads once
    assert engine.node_status(case, made)["status"] == "ok", engine.node_status(case, made)["error"]
    after = snapshot(case, made)  # an SQL table numbers its rows (SPEC 35.8): the same cells in the same order
    same((before[0], [row[1:] for row in before[1]]), (after[0], [row[1:] for row in after[1]]), f"{what}\n{entry['code']}")
    assert len({row[0] for row in after[1]}) == len(after[1])
    shown = codegen.node_code(case, made, "pandas")["base"]  # an SQL table stays SQL whatever the switch says
    assert (shown["how"], shown["lang"], shown["edited"], shown["can_reset"], shown["label"]) == ("user_sql", "sql", True, True, "SQL table")
    codegen_sql.reset_table(case, made)
    back = case.recipe["nodes"][made]
    assert {"kind": back["kind"], "params": back["params"], "inputs": back["inputs"]} == was and "from" not in back
    same(before, snapshot(case, made), f"{what}: after the form came back")
    return entry


def test_every_kind_of_table_is_tried():
    assert set(KINDS) | {"python", "source", "sql"} == set(nodes.KINDS)


@pytest.mark.parametrize("kind", KINDS)
def test_the_generated_sql_of_a_table_gives_the_engines_table(case, tables, kind):
    inputs, form = tables[kind]
    entry = turn(case, nodes.add_node(case, kind, inputs, form), kind)
    assert entry["label"] == catalog.node(kind)["label"]


@pytest.mark.parametrize("kind", KINDS)
def test_the_same_when_the_first_table_has_no_rows(case, nid, tables, kind):
    inputs, form = tables[kind]
    empty(case, nid)
    try:
        made = nodes.add_node(case, kind, inputs, form)
    except UserError:
        pytest.skip("the engine itself refuses this table without rows")
    turn(case, made, f"{kind}, no rows")


@pytest.mark.parametrize("kind", [kind for kind in KINDS if kind not in ("sequence", "blank")])
def test_the_same_with_spaces_quotes_and_accents_in_the_column_names(case, nid, tables, kind):
    inputs, form = tables[kind]
    add_step(case, nid, "rename", map=WILD)
    moved = catalog.moved(catalog.node(kind), form, [WILD, {}], inputs)
    try:
        made = nodes.add_node(case, kind, inputs, moved)
    except UserError:
        pytest.skip("SQL typed by hand in this form names the columns the plain way")
    turn(case, made, f"{kind}, wild names")


WIDER = [(kind, count, form) for kind, count, form in MORE if kind != "sql"]


@pytest.mark.parametrize("kind, count, form", WIDER, ids=[f"{kind}-{number}" for number, (kind, _, _) in enumerate(WIDER)])
def test_the_wider_settings_of_the_tables(case, nid, kind, count, form):
    other = add_table(case, "prices", ["label", "price"], [["a", "10"], ["B", "20"], ["b", "21"], [None, "5"], [" a", "7"], ["zz", None]], types={"price": "decimal"})
    turn(case, nodes.add_node(case, kind, [nid, other, nid][:count], form), f"{kind} {form}")


def test_a_table_that_reads_an_input_at_a_step_shows_it_and_is_not_turned_into_sql(case, nid, tables):
    first = add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 0})
    add_step(case, nid, "drop_columns", cols=["weight"])
    inputs, form = tables["group"]
    made = nodes.add_node(case, "group", [{"table": inputs[0], "at": first}], form)
    code = codegen.node_code(case, made, "sql")["base"]["code"]
    # named as script.sql names the query holding "stock" after that step (agent page, SPEC 47.1); no sentence about it
    place = [step["id"] for step in case.recipe["nodes"][inputs[0]]["steps"]].index(first) + 1
    assert f'"stock: step {place}"' in code and "is read as it leaves" not in code
    with pytest.raises(UserError, match="reads whole tables"):
        codegen_sql.edit_table(case, made, code + "-- changed\n")
    assert case.recipe["nodes"][made]["kind"] == "group"


def test_a_python_table_made_from_a_form_and_then_written_in_sql_resets_to_the_form(case, nid, tables):
    inputs, form = tables["group"]
    made = nodes.add_node(case, "group", inputs, form)
    before = snapshot(case, made)
    from app import codetables

    codetables.edit_table(case, made, codegen.node_code(case, made, "pandas")["base"]["code"] + "# pandas\n")
    assert case.recipe["nodes"][made]["kind"] == "python"
    codegen_sql.edit_table(case, made, codegen.node_code(case, made, "sql")["base"]["code"] if False else "SELECT * FROM stock")
    assert case.recipe["nodes"][made]["kind"] == "sql" and case.recipe["nodes"][made]["from"]["kind"] == "group"
    codetables.reset_table(case, made)
    assert case.recipe["nodes"][made]["kind"] == "group"
    same(before, snapshot(case, made), "group after pandas, SQL and reset")
