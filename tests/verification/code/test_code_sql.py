"""SQL for every step (.build/code-contract.md 3, SPEC 35): the generated SQL of a step gives what the engine gives.

Each step is added the ordinary way and the table is recorded. Then the step's generated SQL is put in
its place (it becomes an SQL step, op "sql", run by the engine) and the table must be the same: column
names and types, row identities, order, every cell. Then the form step is brought back and the table
must be the same again. On the awkward table of the Python tests, on the same table without rows, and
with columns whose names hold spaces, quotes and an accent (the forms of test_code_steps.py)."""

from __future__ import annotations

import re

import pytest

from app import catalog, codegen, codegen_sql, engine, sqlplain
from app.errors import UserError
from tests.helpers import add_step
from tests.verification.code.test_code_kit import WILD, empty, nid, same, snapshot  # noqa: F401
from tests.verification.code.test_code_steps import EVERY

SQL_EVERY = [(op, form, name) for op, form, name in EVERY if op != "sql"]


def swap(case, nid: str, sid: str, what: str) -> None:
    """Put the generated SQL of a step in its place, compare, bring the form back, compare."""
    before = snapshot(case, nid)
    was = dict(next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid))
    entry = codegen.step_code(case, nid, sid, "sql")
    assert entry["how"] == "sql" and entry["lang"] == "sql" and entry["error"] is None and entry["runs"], (what, entry)
    assert entry["code"].startswith("-- From ") and "sql(" not in entry["code"].split("\n", 1)[0], entry["code"]
    assert re.search(r"\bFROM input\b", entry["code"]) and "__" not in entry["code"], entry["code"]  # no hidden or internal name (agent sqlclean, SPEC 35.8)
    assert not entry["edited"] and not entry["can_reset"]
    codegen_sql.edit_step(case, nid, sid, entry["code"] + "-- tried by the test\n")
    now = next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid)
    assert now["op"] == "sql" and now["from"] == {"op": was["op"], "params": was["params"]}
    assert engine.node_status(case, nid)["status"] == "ok", engine.node_status(case, nid)["error"]
    if sqlplain.drawn(was):  # drawn from each row's place, not its identity (SPEC 35.8): the same columns and as many rows
        after = snapshot(case, nid)
        assert after[0] == before[0] and len(after[1]) == len(before[1]), (what, entry["code"])
        assert len({row[0] for row in after[1]}) == len(after[1])  # every row keeps an identity of its own
    else:
        same(before, snapshot(case, nid), f"{what}\n{entry['code']}")
    shown = codegen.step_code(case, nid, sid, "pandas")  # a step written in SQL stays SQL whatever the switch says
    assert (shown["how"], shown["lang"], shown["edited"], shown["can_reset"]) == ("user_sql", "sql", True, True)
    codegen.reset_step(case, nid, sid)
    back = next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid)
    assert back["op"] == was["op"] and back["params"] == was["params"] and "from" not in back
    same(before, snapshot(case, nid), f"{what}: after the form came back")


@pytest.mark.parametrize("op, form, name", SQL_EVERY, ids=[name for _, _, name in SQL_EVERY])
def test_the_generated_sql_of_a_step_gives_the_engines_table(case, nid, op, form, name):
    sid = add_step(case, nid, op, **form)
    assert engine.node_status(case, nid)["status"] == "ok"
    swap(case, nid, sid, name)


@pytest.mark.parametrize("op, form, name", SQL_EVERY, ids=[name for _, _, name in SQL_EVERY])
def test_the_same_on_a_table_without_rows(case, nid, op, form, name):
    empty(case, nid)
    try:
        sid = add_step(case, nid, op, **form)
    except UserError:
        pytest.skip("the engine itself refuses this step on an empty table")
    swap(case, nid, sid, f"{name}, no rows")


@pytest.mark.parametrize("op, form, name", SQL_EVERY, ids=[name for _, _, name in SQL_EVERY])
def test_the_same_with_spaces_quotes_and_accents_in_the_column_names(case, nid, op, form, name):
    add_step(case, nid, "rename", map=WILD)
    moved = catalog.moved(catalog.step(op), form, [WILD])
    try:
        sid = add_step(case, nid, op, **moved)
    except UserError:
        pytest.skip("a formula typed by hand in this form names the columns the plain way")
    swap(case, nid, sid, f"{name}, wild names")


def test_a_view_in_sql_is_a_comment_and_a_select(case, nid):
    sid = add_step(case, nid, "view", type="chart", title="Units per label")
    entry = codegen.step_code(case, nid, sid, "sql")
    assert entry["how"] == "view" and entry["lang"] == "sql" and not entry["edited"]
    assert entry["code"] == "-- Units per label: shows the table as it is here and changes nothing\nSELECT *\nFROM input\n"
    with pytest.raises(UserError, match="no code to change"):
        codegen_sql.edit_step(case, nid, sid, "SELECT * FROM input")


def test_the_generated_sql_is_written_on_several_lines(case, nid):
    sid = add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 4})
    code = codegen.step_code(case, nid, sid, "sql")["code"]
    assert code == '-- From Filter: units > 4\nSELECT *\nFROM input\nWHERE coalesce("units" > 4, FALSE)\n'
    gone = add_step(case, nid, "drop_columns", cols=["note", "seen"])
    assert codegen.step_code(case, nid, gone, "sql")["code"].splitlines()[1] == 'SELECT * EXCLUDE ("note", "seen")'


def test_a_step_goes_from_the_form_to_sql_to_pandas_and_back_to_the_form(case, nid):
    sid = add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 4})
    before = snapshot(case, nid)
    form = dict(next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid))
    codegen_sql.edit_step(case, nid, sid, "-- more than 4\nSELECT *\nFROM input\nWHERE units > 4\nORDER BY __ord")
    assert codegen.step_code(case, nid, sid, "pandas")["lang"] == "sql"
    codegen.edit_step(case, nid, sid, "def node(df):\n    # now in pandas\n    return df[df[\"units\"] > 4]\n")
    step = next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid)
    assert step["op"] == "python" and step["from"] == {"op": "filter", "params": form["params"]}  # the form is handed on
    codegen_sql.edit_step(case, nid, sid, "SELECT *\nFROM input\nWHERE units > 4\nORDER BY __ord")
    step = next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid)
    assert step["op"] == "sql" and step["from"] == {"op": "filter", "params": form["params"]}
    codegen.reset_step(case, nid, sid)
    back = next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid)
    assert (back["op"], back["params"], "from" in back) == ("filter", form["params"], False)
    same(before, snapshot(case, nid), "after SQL, pandas, SQL and reset")


def test_an_sql_step_written_from_the_start_has_no_form_to_go_back_to(case, nid):
    sid = add_step(case, nid, "sql", sql="SELECT *\nFROM input\nWHERE units > 4\nORDER BY __ord")
    entry = codegen.step_code(case, nid, sid, "sql")
    assert (entry["how"], entry["edited"], entry["can_reset"], entry["sentence"]) == ("user_sql", True, False, "SQL")
    with pytest.raises(UserError, match="Written as code"):
        codegen.reset_step(case, nid, sid)
    codegen.edit_step(case, nid, sid, "def node(df):\n    return df\n")  # into pandas: the SQL step is what reset brings back
    codegen.reset_step(case, nid, sid)
    assert next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid)["op"] == "sql"


def test_sql_that_reads_another_table_or_changes_data_is_refused(case, nid):
    sid = add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 4})
    for query, words in (
        ("SELECT * FROM stock", "reads only input"),
        ("UPDATE input SET units = 1", "one SELECT statement"),
        ("SELECT * FROM input; SELECT 1", "one SELECT statement"),
        ("SELECT * FROM read_csv('x.csv')", "only read the tables"),
        ("", "Write the SQL"),
    ):
        with pytest.raises(UserError, match=words):
            codegen_sql.edit_step(case, nid, sid, query)
    with pytest.raises(UserError) as caught:
        codegen_sql.edit_step(case, nid, sid, "SELECT *\nFROM input\nWHERE nothing_here > 1")
    assert caught.value.code == "sql_error" and caught.value.extra["line"] == 3
    assert caught.value.message.startswith("The SQL did not run. Line 3: ") and "nothing_here" in caught.value.message
    assert next(step for step in case.recipe["nodes"][nid]["steps"] if step["id"] == sid)["op"] == "filter"
