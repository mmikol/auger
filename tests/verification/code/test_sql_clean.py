"""SQL cells and script.sql name no hidden or internal column (SPEC 35.8, agent sqlclean).

What a user's SQL sees as `input` is the table's own columns, in order; the engine keeps row
identities and order around the query by itself. The SQL Auger writes for a step or a table never
names __rid / __ord or any other internal name, and still gives the engine's rows. SQL saved the old
way (it names __rid / __ord) still builds. script.sql reads a workbook from a Parquet copy that the
route gives with it in a .zip.

The tables are made up here: a Swedish ferry log (the seven families of the catalog's complete forms,
under Swedish names), a Japanese stock list and a Portuguese workbook; every expected row is worked out
by hand from the rows below.
"""

from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path

import duckdb
import pytest

from app import cases, catalog, codegen, codegen_sql, engine, nodes, sqlcarry, sqlplain, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, client, rids, table  # noqa: F401
from tests.verification.code.test_code_kit import nid, same, snapshot  # noqa: F401 - nid: the table of the complete forms
from tests.verification.core.test_catalog import tables  # noqa: F401 - a complete form for every kind of table
from tests.verification.code.test_code_steps import EVERY
from tests.verification.core.test_catalog import HEADER

# the ferry log: the seven families of the complete forms (text, text, whole, decimal, yes / no, date, moment)
FERRY_HEAD = ["linje", "anm", "resande", "pris", "sen", "dag", "avgang"]
FERRY_TYPES = {"resande": "int", "pris": "decimal", "sen": "bool", "dag": "date", "avgang": "datetime"}
FERRY = [
    ["Vaxholm", "kö, regn", "120", "45.5", "ja", "2026-06-01", "2026-06-01 07:15:00"],
    ["Sandhamn", None, "80", "70", "nej", "2026-06-01", "2026-06-01 08:00:00"],
    ["Vaxholm", "kö, regn", "120", "45.5", "ja", "2026-06-01", "2026-06-01 07:15:00"],
    ["Möja", "dimma", None, "62.25", None, "2026-06-02", None],
    ["sandhamn", "  ", "95", "70", "nej", "2026-06-02", "2026-06-02 08:00:00"],
    [None, "", "0", "0", "ja", "2026-06-03", "2026-06-03 23:59:59"],
    ["Grinda", "{\"a\": {\"b\": 2}, \"c\": [5, 6]}", "33", "38.75", "nej", "2026-06-03", "2026-06-03 12:30:00"],
    ["Åland", "it's", "250", "199", "ja", "2026-06-04", "2026-06-04 18:45:00"],
]
TO_FERRY = dict(zip(HEADER, FERRY_HEAD))  # the catalog's complete forms name the columns of tests/verification/core/test_catalog.py

# a Japanese stock list for the rules of `input`
STOCK = [["品目", "倉庫", "数量"], ["りんご", "東", "5"], ["みかん", "西", "3"], ["りんご", "西", "7"], ["ぶどう", "東", "3"], ["みかん", "東", "1"]]


@pytest.fixture
def ferry(case) -> str:
    return add_table(case, "färjor", FERRY_HEAD, FERRY, types=FERRY_TYPES)


@pytest.fixture
def stock(case) -> str:
    return add_table(case, "在庫", STOCK[0], STOCK[1:], types={"数量": "int"})


def visible(case, nid: str) -> list[tuple]:
    return table(case, nid)


# ---------------------------------------------------------------- no internal name, and the engine's rows


def _ferry_form(op: str, form: dict) -> dict:
    return catalog.moved(catalog.step(op), form, [TO_FERRY])


@pytest.mark.parametrize("op, form, name", EVERY, ids=[name for _, _, name in EVERY])
def test_the_sql_of_every_step_names_no_internal_column_and_gives_the_engines_table(case, ferry, op, form, name):
    try:
        sid = add_step(case, ferry, op, **_ferry_form(op, form))
    except UserError:
        pytest.skip("a formula typed by hand in this form names the columns of the catalog's table")
    if engine.node_status(case, ferry)["status"] != "ok":
        pytest.skip("the engine itself refuses this form on this table")
    before = snapshot(case, ferry)
    entry = codegen.step_code(case, ferry, sid, "sql")
    assert entry["how"] == "sql" and entry["error"] is None, entry
    assert "__" not in entry["code"] and not sqlplain.internal(entry["code"]), entry["code"]
    was = steps.get_step(case.recipe["nodes"][ferry], sid)
    codegen_sql.edit_step(case, ferry, sid, entry["code"] + "-- saved by the test\n")
    assert steps.get_step(case.recipe["nodes"][ferry], sid)["op"] == "sql"
    assert engine.node_status(case, ferry)["status"] == "ok", engine.node_status(case, ferry)["error"]
    after = snapshot(case, ferry)
    if sqlplain.drawn(was):  # drawn from the place, not the identity: the same columns, as many rows
        assert after[0] == before[0] and len(after[1]) == len(before[1])
    else:
        same(before, after, f"{name}\n{entry['code']}")  # cells, order and identities
    codegen.reset_step(case, ferry, sid)
    same(before, snapshot(case, ferry), f"{name}: reset")


def test_the_sql_of_every_kind_of_table_and_its_script_name_no_internal_column(case, tables):  # noqa: F811
    from app import codegen_sql_script

    for kind, (inputs, form) in tables.items():
        if kind == "python":
            continue
        made = nodes.add_node(case, kind, inputs, form)
        listing = codegen.node_code(case, made, "sql")
        for entry in (listing["base"], *listing["steps"]):
            assert "__" not in entry["code"] and not sqlplain.internal(entry["code"]), (kind, entry["code"])
        text, copies = codegen_sql_script.bundle(case, made)
        code_lines = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
        assert "__" not in code_lines, (kind, text)
        assert all(file.endswith(".parquet") for file, *_ in copies)


# ---------------------------------------------------------------- what `input` is, and the rules around a query


def run(case, nid: str, query: str) -> str:
    return add_step(case, nid, "sql", sql=query)


def test_input_holds_only_the_tables_own_columns_in_order(case, stock):
    run(case, stock, "SELECT * FROM input")
    assert [c["name"] for c in engine.columns(case, stock)] == ["品目", "倉庫", "数量"]
    assert visible(case, stock) == [tuple(row[:2]) + (int(row[2]),) for row in STOCK[1:]]
    assert rids(case, stock) == ["2", "3", "4", "5", "6"]  # the file's row numbers, kept


def test_a_query_without_order_by_keeps_the_input_order_even_after_a_window(case, stock):
    run(case, stock, 'SELECT *, sum("数量") OVER (PARTITION BY "品目") AS "計" FROM input')
    # りんご 5 + 7 = 12, みかん 3 + 1 = 4, ぶどう 3: the rows as they came in
    assert visible(case, stock) == [("りんご", "東", 5, 12), ("みかん", "西", 3, 4), ("りんご", "西", 7, 12), ("ぶどう", "東", 3, 3), ("みかん", "東", 1, 4)]
    assert rids(case, stock) == ["2", "3", "4", "5", "6"]


def test_a_query_with_order_by_keeps_its_own_order_and_ties_stay_in_input_order(case, stock):
    run(case, stock, 'SELECT * FROM input ORDER BY "数量"')
    # 1, then the two 3s in the order they came (みかん 西 before ぶどう 東), then 5, 7
    assert visible(case, stock) == [("みかん", "東", 1), ("みかん", "西", 3), ("ぶどう", "東", 3), ("りんご", "東", 5), ("りんご", "西", 7)]
    assert rids(case, stock) == ["6", "3", "5", "2", "4"]


def test_a_filter_keeps_identities_so_a_later_cell_edit_still_applies(case, stock):
    run(case, stock, 'SELECT * FROM input WHERE "倉庫" = \'東\'')
    add_step(case, stock, "edit_cells", edits=[{"rid": "5", "col": "数量", "value": "30"}])  # ぶどう, row 5 of the file
    assert visible(case, stock) == [("りんご", "東", 5), ("ぶどう", "東", 30), ("みかん", "東", 1)]


def test_rows_from_no_input_row_get_new_identities_counted_on_from_the_highest_plus_n(case, stock):
    add_step(case, stock, "add_rows", rows=[["もも", "北", "2"]])  # its identity: +1
    assert rids(case, stock)[-1] == "+1"
    run(case, stock, "SELECT * FROM input UNION ALL SELECT 'なし', '南', 0")
    assert rids(case, stock) == ["2", "3", "4", "5", "6", "+1", "+2"]  # input's rows first, in order; the new one after
    other = add_table(case, "倉庫一覧", STOCK[0], STOCK[1:], types={"数量": "int"})
    run(case, other, 'SELECT "品目", sum("数量") AS "計" FROM input GROUP BY "品目" ORDER BY "計" DESC')
    assert visible(case, other) == [("りんご", 12), ("みかん", 4), ("ぶどう", 3)] and rids(case, other) == ["+1", "+2", "+3"]


def test_a_row_made_twice_keeps_its_identity_once(case, stock):
    run(case, stock, "SELECT * REPLACE (unnest([\"数量\", \"数量\" * 10]) AS \"数量\") FROM input WHERE \"品目\" = 'ぶどう'")
    assert visible(case, stock) == [("ぶどう", "東", 3), ("ぶどう", "東", 30)] and rids(case, stock) == ["5", "+1"]


def test_a_join_with_rows_of_its_own_keeps_the_first_tables_identities(case, stock):
    run(case, stock, "SELECT i.*, t.total FROM input i LEFT JOIN (SELECT sum(\"数量\") AS total FROM input) t ON true")
    assert [row[-1] for row in visible(case, stock)] == [19] * 5 and rids(case, stock) == ["2", "3", "4", "5", "6"]


def test_sql_that_names_the_hidden_columns_still_runs_the_old_way(case, stock):
    run(case, stock, "SELECT * FROM input WHERE __rid <> '3' ORDER BY __ord DESC")
    assert rids(case, stock) == ["6", "5", "4", "2"] and [c["name"] for c in engine.columns(case, stock)] == ["品目", "倉庫", "数量"]
    assert sqlcarry.legacy("SELECT * FROM input ORDER BY __ord") and not sqlcarry.legacy("SELECT '__ord' AS x FROM input -- __rid")


def test_a_recipe_saved_with_the_old_sql_still_builds(case, stock, data_dir):
    """A recipe written before this change: an SQL step and an SQL table as Auger wrote them then."""
    filter_old = '-- From Filter: 数量 > 2\nSELECT *\nFROM input\nWHERE coalesce("数量" > 2, FALSE)\nORDER BY __ord\n'
    sort_old = '-- From Sort: by 数量 desc\nSELECT * REPLACE (row_number() OVER (ORDER BY "数量" DESC NULLS LAST, __ord) AS "__ord")\nFROM input\nORDER BY __ord\n'
    old_table = nodes.add_node(case, "sql", [stock], {"sql": 'SELECT *\nFROM "在庫"\nWHERE "数量" < 5\nORDER BY __ord DESC\n'})  # an SQL table as Auger wrote one then
    path = case.dir / "recipe.json"
    case_id = case.id
    recipe = json.loads(path.read_text(encoding="utf-8"))
    recipe["nodes"][stock]["steps"] += [
        {"id": "s90", "op": "sql", "params": {"sql": filter_old}, "auto": False, "enabled": True, "from": {"op": "filter", "params": {"where": {"col": "数量", "op": ">", "value": 2}}}},
        {"id": "s91", "op": "sql", "params": {"sql": sort_old}, "auto": False, "enabled": True},
    ]
    path.write_text(json.dumps(recipe, ensure_ascii=False), encoding="utf-8")
    cases.close_all()
    again = cases.get(case_id)
    assert engine.node_status(again, stock)["status"] == "ok", engine.node_status(again, stock)["error"]
    # more than 2: りんご 5, みかん 3, りんご 7, ぶどう 3; then 7, 5, the two 3s in their order
    assert visible(again, stock) == [("りんご", "西", 7), ("りんご", "東", 5), ("みかん", "西", 3), ("ぶどう", "東", 3)]
    assert rids(again, stock) == ["4", "2", "3", "5"]
    # the old SQL table reads 在庫 as it is now (after the two old steps): under 5, the two 3s, the later one first
    assert visible(again, old_table) == [("ぶどう", "東", 3), ("みかん", "西", 3)] and rids(again, old_table) == ["5", "3"]
    codegen.reset_step(again, stock, "s90")  # the form it was made from comes back
    assert steps.get_step(again.recipe["nodes"][stock], "s90")["op"] == "filter"
    assert rids(again, stock) == ["4", "2", "3", "5"]


def test_rows_named_by_a_step_are_named_by_their_place_where_the_step_reads_them(case, stock):
    add_step(case, stock, "sort", by=[{"col": "数量", "dir": "desc"}])  # 7 (4), 5 (2), 3 (3), 3 (5), 1 (6): places differ from the file's rows
    gone = add_step(case, stock, "delete_rows", rids=["3", "6"])
    edit = add_step(case, stock, "edit_cells", edits=[{"rid": "2", "col": "数量", "value": "50"}, {"rid": "5", "col": "倉庫", "value": None}, {"rid": "5", "col": "数量", "value": "x"}])
    before = snapshot(case, stock)
    deleted = codegen.step_code(case, stock, gone, "sql")["code"]
    assert "NOT IN (3, 5)" in deleted and "__" not in deleted  # みかん 西 and みかん 東 stand 3rd and 5th after the sort
    edited = codegen.step_code(case, stock, edit, "sql")["code"]
    assert "WHEN 2 THEN coalesce(TRY_CAST('50' AS BIGINT)" in edited and "WHEN 3 THEN NULL" in edited  # after the delete: 7, 5, 3 (ぶどう)
    for sid in (gone, edit):
        codegen_sql.edit_step(case, stock, sid, codegen.step_code(case, stock, sid, "sql")["code"] + "-- saved\n")
    same(before, snapshot(case, stock), "delete and edit saved as SQL")
    assert visible(case, stock) == [("りんご", "西", 7), ("りんご", "東", 50), ("ぶどう", None, 3)]  # "x" does not fit: the cell stays


def test_a_dry_run_names_the_line_of_the_users_query(case, stock):
    answer = codegen_sql.dry_run(case, stock, "SELECT *\nFROM input\nWHERE nope = 1")
    assert answer["ok"] is False and answer["line"] == 3 and "nope" in answer["error"]
    fine = codegen_sql.dry_run(case, stock, "SELECT \"品目\"\nFROM input\nWHERE \"数量\" > 4")
    assert fine["ok"] and [row[1] for row in fine["rows"]] == ["りんご", "りんご"] and [row[0] for row in fine["rows"]] == ["2", "4"]


# ---------------------------------------------------------------- script.sql offline, with a workbook


def _workbook() -> bytes:
    import xlsxwriter

    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    sheet = book.add_worksheet("Preços")
    for r, row in enumerate([["produto", "preço"], ["pera", 1.25], ["figo", 3.5], ["uva", 2.0]]):
        for c, value in enumerate(row):
            sheet.write(r, c, value)
    book.close()
    return out.getvalue()


SALES = "produto;quantidade\npera;4\nfigo;2\nuva;10\npera;1\n"


def _offline(text: str, folder: Path) -> list[tuple]:
    here = os.getcwd()
    os.chdir(folder)
    try:
        con = duckdb.connect(config={"threads": 1, "memory_limit": "1GB", "autoinstall_known_extensions": False, "autoload_known_extensions": False})
        statements = con.extract_statements(text)
        for statement in statements[:-1]:
            con.execute(statement.query)
        return con.execute(statements[-1].query).fetchall()
    finally:
        os.chdir(here)


def test_script_sql_reads_a_workbook_from_a_parquet_copy_in_a_zip(client, tmp_path):  # noqa: F811
    cid = client.post("/api/cases", json={"name": "Feira"}).json()["case"]["id"]
    body = client.post(f"/api/cases/{cid}/files", files=[("files", ("vendas.csv", SALES.encode())), ("files", ("precos.xlsx", _workbook()))]).json()
    state = client.get(f"/api/cases/{cid}/state", params={"wait": 1}).json()
    by_name = {node["name"]: nid for nid, node in state["recipe"]["nodes"].items()}
    sales, prices = by_name["vendas"], next(nid for name, nid in by_name.items() if name != "vendas")
    joined = client.post(f"/api/cases/{cid}/nodes", json={"kind": "join", "inputs": [sales, prices], "params": {"on": [{"left": "produto", "right": "produto"}], "how": "left"}}).json()["id"]
    step = client.post(f"/api/cases/{cid}/nodes/{joined}/steps", json={"op": "formula", "params": {"name": "total", "expr": "quantidade * \"preço\""}})
    assert step.status_code == 200, step.text[:300]
    client.get(f"/api/cases/{cid}/state", params={"wait": 1})
    response = client.get(f"/api/cases/{cid}/nodes/{joined}/script.sql")
    assert response.status_code == 200 and response.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        names = bundle.namelist()
        assert "script.sql" in names and [name for name in names if name.endswith(".parquet")], names
        bundle.extractall(tmp_path)
    text = (tmp_path / "script.sql").read_text(encoding="utf-8")
    assert "read_parquet(" in text and "read_csv('vendas.csv'" in text
    assert "__" not in "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--"))
    (tmp_path / "vendas.csv").write_text(SALES, encoding="utf-8")
    got = _offline(text, tmp_path)
    # pera 4 x 1.25 = 5, figo 2 x 3.5 = 7, uva 10 x 2 = 20, pera 1 x 1.25 = 1.25: in the order of the sales
    assert [(row[0], row[1], float(row[-1])) for row in got] == [("pera", 4, 5.0), ("figo", 2, 7.0), ("uva", 10, 20.0), ("pera", 1, 1.25)]
    alone = client.get(f"/api/cases/{cid}/nodes/{joined}/script.sql", params={"format": "sql"})
    assert alone.headers["content-type"].startswith("application/sql") and alone.text == text
    plain = client.get(f"/api/cases/{cid}/nodes/{sales}/script.sql")  # a CSV only: the script alone
    assert plain.headers["content-type"].startswith("application/sql") and "read_parquet" not in plain.text


def test_long_whole_numbers_keep_every_digit_through_the_parquet_copy(client, tmp_path):  # noqa: F811
    cid = client.post("/api/cases", json={"name": "Grandes"}).json()["case"]["id"]
    body = client.post(f"/api/cases/{cid}/files", files=[("files", ("precos.xlsx", _workbook()))]).json()
    nid = body["added"][0]
    client.get(f"/api/cases/{cid}/state", params={"wait": 1})
    big = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "formula", "params": {"name": "grande", "expr": "CAST(170141183460469231731687303715884105727 AS HUGEINT)"}})
    assert big.status_code == 200, big.text[:300]
    made = client.post(f"/api/cases/{cid}/nodes", json={"kind": "python", "inputs": [nid], "params": {"code": "def node(df):\n    return df\n"}})  # a Python table: read from its copy
    assert made.status_code == 200, made.text[:300]
    nid = made.json()["id"]
    client.get(f"/api/cases/{cid}/state", params={"wait": 1})
    response = client.get(f"/api/cases/{cid}/nodes/{nid}/script.sql")
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        bundle.extractall(tmp_path)
    got = _offline((tmp_path / "script.sql").read_text(encoding="utf-8"), tmp_path)
    assert [row[-1] for row in got] == [170141183460469231731687303715884105727] * 3
