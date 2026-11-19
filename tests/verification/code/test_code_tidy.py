"""Generated pandas reads like code a person writes (SPEC 46, agent codetidy).

A cell shows its operation first; the helpers it calls follow it, each once and only when called, and are
short: a key of text, numbers or dates needs no helper at all. script.py writes the helpers its blocks share
once. The three table settings that had no pandas form (a Group by with subtotals and empty groups, an as-of
join on text, Explode of records as JSON) have one, equal to the engine.

Made-up tables of our own (a Portuguese harbour's catches with boat names in Greek script, Japanese
readings, Swahili market stalls); every number below is worked out by hand."""

from __future__ import annotations

import ast
import subprocess
import sys

import duckdb
import pyarrow.parquet as pq
import pytest

from app import cases, codegen, codegen_tidy, engine, nodes
from app.sqlutil import ORD, cells, qi
from tests.helpers import add_step, add_table, table
from tests.verification.code.test_code_tables import twin

CATCHES = ["lance", "barco", "especie", "kg", "dia"]
CATCH_ROWS = [
    ["1", "Αθηνά", "sardinha", "120.5", "2026-03-02"],
    ["2", "Boa Sorte", "cavala", "80", "2026-03-02"],
    ["3", "Αθηνά", "sardinha", "40", "2026-03-04"],
    ["4", "  ", "polvo", "12.25", "2026-03-05"],
    ["5", "Mar Azul", "sardinha", "7", "2026-03-07"],
]
BOATS = [["Αθηνά", "Peniche"], ["Boa Sorte", "Sines"], ["Mar Azul", "Peniche"], ["Mar Azul", "Nazaré"], ["Sem Nome", "Sines"]]


def harbour(case) -> tuple[str, str]:
    catches = add_table(case, "capturas", CATCHES, CATCH_ROWS, types={"lance": "int", "kg": "decimal", "dia": "date"})
    boats = add_table(case, "barcos", ["barco", "porto"], BOATS)
    return catches, boats


def functions(code: str) -> list[str]:
    """The names of the functions a cell defines at its top level, in order: node first."""
    return [item.name for item in ast.parse(code).body if isinstance(item, ast.FunctionDef)]


def first_statement(code: str) -> str:
    """The source of the first statement of `node` (its comment is no statement)."""
    tree = ast.parse(code)
    return ast.get_source_segment(code, tree.body[0].body[0])


# ---------------------------------------------------------------- the operation first, only the helpers it calls


def test_a_join_shows_the_merge_first_and_only_the_short_helper_it_calls(case):
    catches, boats = harbour(case)
    joined = nodes.add_node(case, "join", [catches, boats], {"on": [{"left": "barco", "right": "barco"}], "how": "left"})
    # every catch, its port beside it: Mar Azul is in two ports (two rows for catch 5), catch 4 has no boat
    assert table(case, joined, "lance", "porto") == [(1, "Peniche"), (2, "Sines"), (3, "Peniche"), (4, None), (5, "Peniche"), (5, "Nazaré")]
    entry = twin(case, joined, "join")
    code = entry["code"]
    assert functions(code) == ["node", "join_key"], code
    assert first_statement(code).startswith("l = left.assign("), code
    assert codegen_tidy.helper_lines(code) == 0
    assert len(code.splitlines()) <= 25, code  # it was 72 lines, 60 of them helpers, before (defects-finish 12)
    assert "text_of" not in code and "as_text" not in code and "sql(" not in code and "duckdb" not in code


def test_a_join_on_whole_numbers_needs_no_helper_and_a_loose_one_two(case):
    left = add_table(case, "読み", ["番号", "値"], [["1", "10.5"], ["2", "-3"], ["3", None], [None, "7"]], types={"番号": "int", "値": "decimal"})
    right = add_table(case, "名前", ["番号", "名"], [["1", "東京"], ["03", "大阪"], ["2", "京都"], [" ", "空"]], types={})
    exact = nodes.add_node(case, "join", [left, right], {"on": [{"left": "番号", "right": "番号"}], "how": "inner"})
    # 1 = "1", 2 = "2"; "03" is not "3" (exact text), the blank matches nothing
    assert table(case, exact, "番号", "名") == [(1, "東京"), (2, "京都")]
    code = twin(case, exact, "exact")["code"]
    assert functions(code) == ["node", "join_key"], code  # the text side may be blank, the number side is plain pandas
    assert 'l["番号"].astype("string[pyarrow]")' in code
    numbers = add_table(case, "数", ["番号", "倍"], [["1", "2"], ["2", "4"]], types={"番号": "int", "倍": "int"})
    plain = nodes.add_node(case, "join", [left, numbers], {"on": [{"left": "番号", "right": "番号"}], "how": "left"})
    assert functions(twin(case, plain, "numbers")["code"]) == ["node"]  # number to number: no helper at all
    loose = nodes.add_node(case, "join", [left, right], {"on": [{"left": "番号", "right": "番号"}], "how": "inner", "match": "loose"})
    assert sorted(functions(twin(case, loose, "loose")["code"])) == ["join_key", "loose", "node"]


def test_a_group_by_writes_its_keys_for_their_type_and_only_key_ids_after_it(case):
    catches, boats = harbour(case)
    joined = nodes.add_node(case, "join", [catches, boats], {"on": [{"left": "barco", "right": "barco"}], "how": "left"})
    grouped = nodes.add_node(case, "group", [joined], {"by": [{"col": "porto"}], "aggs": [{"agg": "count"}, {"agg": "sum", "col": "kg"}]})
    # Nazaré: catch 5 (7); Peniche: 1, 3, 5 (120.5 + 40 + 7); Sines: 2 (80); no port: 4 (12.25)
    assert table(case, grouped, "porto", "count", "sum_kg") == [("Nazaré", 1, 7.0), ("Peniche", 3, 167.5), ("Sines", 1, 80.0), (None, 1, 12.25)]
    code = twin(case, grouped, "group")["code"]
    assert functions(code) == ["node", "key_ids"] and first_statement(code) == "work = pd.DataFrame(index=df.index)", code
    by_day = nodes.add_node(case, "group", [catches], {"by": [{"col": "dia", "grain": "month"}, {"col": "lance"}], "aggs": [{"agg": "list", "col": "kg"}]})
    code = twin(case, by_day, "dates and numbers")["code"]
    assert functions(code) == ["node", "date_trunc", "key_ids"], code  # the month's start (the formula's helper); its text and the numbers': plain pandas
    assert 'map(repr, values.dropna())' in code  # a list of numbers written as DuckDB writes them


def test_count_values_describe_and_lookup_call_no_general_helper(case):
    catches, boats = harbour(case)
    for kind, inputs, form in [
        ("count_values", [catches], {"columns": ["especie", "dia"]}),
        ("describe", [catches], {}),
        ("lookup", [catches, boats], {"cols": ["barco"], "key": "barco", "value": "porto", "match": "exact"}),
        ("pivot", [catches], {"rows": [{"col": "dia"}], "columns": {"col": "especie"}, "value": {"agg": "sum", "col": "kg"}, "total_row": True}),
    ]:
        code = twin(case, nodes.add_node(case, kind, inputs, form), kind)["code"]
        assert "def text_of(" not in code and "def as_text(" not in code, (kind, code)
        assert codegen_tidy.helper_lines(code) == 0, (kind, code)


# ---------------------------------------------------------------- the three settings that had no pandas form


MARKET = ["banda", "siku", "saa", "bei", "imefunguliwa"]
STALLS = [
    ["Mama Neema", "Jumatatu", "2026-02-02 08:15:00", "1200", "ndiyo"],
    ["Juma", "Jumatatu", "2026-02-02 09:40:00", "800", "hapana"],
    ["Mama Neema", "Jumanne", "2026-02-03 08:05:00", "1500", "ndiyo"],
    ["", "Jumanne", "2026-02-03 17:30:00", "300", "ndiyo"],
    ["Juma", "Ijumaa", "2026-02-06 11:00:00", None, None],
]


def test_a_group_by_with_subtotals_and_empty_groups(case):
    stalls = add_table(case, "soko", MARKET, STALLS, types={"saa": "datetime", "bei": "int", "imefunguliwa": "bool"})
    made = nodes.add_node(case, "group", [stalls], {"by": [{"col": "saa", "grain": "day"}, {"col": "banda"}],
                                                   "aggs": [{"agg": "count"}, {"agg": "sum", "col": "bei"}], "subtotals": True, "gaps": True})
    rows = table(case, made, "saa_day", "banda", "count", "sum_bei")
    # 5 days (2 to 6 February, the 4th and 5th empty) x 3 stalls (Juma, Mama Neema, blank) = 15 groups; each day then
    # its total, then the grand total: 15 + 5 + 1 = 21 rows
    assert len(rows) == 21
    assert rows[:4] == [("2026-02-02", "Juma", 1, 800), ("2026-02-02", "Mama Neema", 1, 1200), ("2026-02-02", None, 0, 0), ("2026-02-02", "Total", 2, 2000)]
    assert ("2026-02-04", "Total", 0, 0) in rows and ("2026-02-06", "Juma", 1, 0) in rows  # an empty day; a sum of no price is 0
    assert rows[-1] == ("Total", None, 5, 3800)
    code = twin(case, made, "subtotals and empty groups")["code"]
    assert "NotImplementedError" not in code and functions(code)[-1] == "key_ids"
    hours = nodes.add_node(case, "group", [stalls], {"by": [{"col": "saa", "grain": "hour"}], "aggs": [{"agg": "count"}], "subtotals": True, "gaps": True})
    assert len(table(case, hours, "saa_hour")) == 25  # every hour of the day and the total
    twin(case, hours, "hours")


def test_an_as_of_join_on_text_and_on_yes_no_takes_the_first_of_equal_rows_as_duckdb_does(case):
    words = add_table(case, "maneno", ["neno"], [["kahawa"], ["Chai"], ["maji"], ["ziwa"], [None]])
    shelf = add_table(case, "rafu", ["neno", "rafu"], [["chai", "A1"], ["kahawa", "B1"], ["kahawa", "B2"], ["Asali", "C1"], [None, "D1"]])
    made = nodes.add_node(case, "join", [words, shelf], {"on": [{"left": "neno", "right": "neno", "op": "nearest_before"}], "how": "left"})
    # text compares by its characters (capitals before small letters): kahawa -> kahawa (B1, the first of two);
    # Chai -> Asali (C1, "Asali" < "Chai" < "chai"); maji -> kahawa B1; ziwa -> kahawa B1; a blank matches nothing
    assert table(case, made, "neno", "rafu") == [("kahawa", "B1"), ("Chai", "C1"), ("maji", "B1"), ("ziwa", "B1"), (None, None)]
    code = twin(case, made, "as-of on text")["code"]
    assert "NotImplementedError" not in code and functions(code) == ["node"], code
    flags = add_table(case, "bendera", ["ok", "n"], [["sim", "1"], ["não", "2"], [None, "3"]], types={"ok": "bool", "n": "int"})
    marks = add_table(case, "alama", ["ok", "alama"], [["não", "f1"], ["não", "f2"]], types={"ok": "bool"})
    yes_no = nodes.add_node(case, "join", [flags, marks], {"on": [{"left": "ok", "right": "ok", "op": "nearest_before"}], "how": "full"})
    assert table(case, yes_no, "n", "alama") == [(1, "f1"), (2, "f1"), (3, None), (None, "f2")]  # true >= false; f2 is left alone
    twin(case, yes_no, "as-of on yes / no")
    numbers = add_table(case, "namba", ["x"], [["5"], ["6"], ["1"]], types={"x": "int"})
    steps_ = add_table(case, "ngazi", ["x", "jina"], [["5", "a"], ["5", "b"], ["0", "c"]], types={"x": "int"})
    ties = nodes.add_node(case, "join", [numbers, steps_], {"on": [{"left": "x", "right": "x", "op": "nearest_before"}], "how": "left"})
    assert table(case, ties, "x", "jina") == [(5, "a"), (6, "a"), (1, "c")]  # of the two 5s the first, as the engine
    twin(case, ties, "as-of ties")


def test_explode_of_records_maps_and_lists_as_json(case):
    readings = add_table(case, "観測", ["id", "地点", "時刻", "値"], [
        ["1", "札幌", "2026-01-05 06:00:00.25", "12.5"], ["2", "那覇", "2026-01-05 06:00:00", "0.0000001"], ["3", None, None, None],
        ["4", "東京", "2026-01-06 00:00:00", "-0.5"],
    ], types={"id": "int", "時刻": "datetime", "値": "decimal"})
    add_step(case, readings, "formula", name="rec", expr="CASE WHEN id = 3 THEN NULL ELSE {'id': id, '地点': 地点, 't': 時刻, 'v': CASE WHEN id = 1 THEN 1e20 ELSE 値 END, 'd': CAST(時刻 AS DATE), 'l': [値, 1.5], 'q': CAST(id AS DECIMAL(5,2)) / 8} END")
    add_step(case, readings, "formula", name="m", expr="CASE WHEN id = 3 THEN NULL WHEN id = 4 THEN MAP {} ELSE MAP {coalesce(地点, '?'): id} END")
    add_step(case, readings, "formula", name="days", expr="[CAST(時刻 AS DATE), DATE '2026-01-01']")
    for column in ("rec", "m", "days"):
        made = nodes.add_node(case, "explode", [readings], {"col": column, "how": "json", "position": True})
        code = twin(case, made, f"explode {column}")["code"]
        assert "NotImplementedError" not in code and functions(code) == ["node", "as_json"], code
    record = table(case, nodes.add_node(case, "explode", [readings], {"col": "rec", "how": "json"}), "rec")
    # a record is no list: one row each, the record as DuckDB's to_json writes it (1e20 in full, 1e-7, 2.0 for a decimal)
    assert record[0] == ('{"id":1,"地点":"札幌","t":"2026-01-05 06:00:00.25","v":100000000000000000000.0,"d":"2026-01-05","l":[12.5,1.5],"q":0.125}',)
    assert record[1][0].startswith('{"id":2,"地点":"那覇","t":"2026-01-05 06:00:00","v":1e-7,') and record[2] == (None,)
    add_step(case, readings, "formula", name="f", expr="{'x': CAST(1.5 AS FLOAT)}")
    odd = codegen.node_code(case, nodes.add_node(case, "explode", [readings], {"col": "f", "how": "json"}))["base"]
    assert odd["how"] == "none" and "raise NotImplementedError(" in odd["code"] and "type FLOAT" in odd["code"], odd  # said, never silent


# ---------------------------------------------------------------- the layout


def test_a_helper_comes_after_the_operation_with_the_import_it_needs():
    code = codegen_tidy.cell(
        "def node(df):", "# From Somewhere", ["import re", "import math"],
        ['def first_word(text):\n    """The first word."""\n    return re.match(r"\\w+", text)[0]', "import json"],
        ['df["w"] = df["t"].map(first_word)', "return df"],
    )
    assert code == (
        'def node(df):\n    # From Somewhere\n    df["w"] = df["t"].map(first_word)\n    return df\n\n\n'
        'def first_word(text):\n    """The first word."""\n    import re\n\n    return re.match(r"\\w+", text)[0]\n'
    )  # the imports nothing in node reads go; the helper takes the one it reads
    scope = {}
    exec(code, scope)  # noqa: S102 - the cell runs on its own
    assert codegen_tidy.helper_lines(code) == 0


def test_a_helper_that_reads_what_node_makes_stays_inside_it():
    code = codegen_tidy.cell("def node(df):", "# x", [], ["def scaled(v):\n    return v * factor", "def twice(v):\n    return scaled(v) * 2"],
                             ["factor = 3", "return df.assign(y=twice(df['x']))"])
    assert functions(code) == ["node"] and codegen_tidy.helper_lines(code) == 4  # both stay: twice reads scaled
    import pandas as pd

    scope = {"pd": pd}
    exec(code, scope)  # noqa: S102
    assert scope["node"](pd.DataFrame({"x": [1, 2]}))["y"].tolist() == [6, 12]


def test_shared_writes_a_helper_once_and_leaves_a_helper_that_differs_in_its_cell():
    one = "def node(df):\n    return h(df)\n\n\ndef h(v):\n    return v\n\n\ndef reader(t):\n    return 1\n"
    two = "def node(df):\n    return h(reader(df))\n\n\ndef h(v):\n    return v\n\n\ndef reader(t):\n    return 2\n"
    block, (first, second, theirs) = codegen_tidy.shared([one, two, None])
    assert block == "def h(v):\n    return v" and theirs is None
    assert "def h(" not in first and "def reader(t):\n    return 1" in first and "def reader(t):\n    return 2" in second
    block, (kept,) = codegen_tidy.shared([one], avoid={"h"})
    assert "def h(v)" in kept and "def h(" not in block  # a name the user's code defines is not shared


# ---------------------------------------------------------------- script.py

WITHOUT_DUCKDB = "import runpy, sys\nsys.modules['duckdb'] = None\nsys.argv = ['script.py', 'out.parquet']\nrunpy.run_path('script.py', run_name='__main__')\n"
CATCH_CSV = "lance;barco;kg\n1;Αθηνά;120,5\n2;Boa Sorte;80\n3;Αθηνά;40\n4;;12,25\n5;Mar Azul;7\n"
BOAT_CSV = "barco,porto\nΑθηνά,Peniche\nBoa Sorte,Sines\nMar Azul,Peniche\nMar Azul,Nazaré\n"


def test_script_writes_shared_helpers_once_and_no_table_or_step_takes_their_names(client, tmp_path):
    cid = client.post("/api/cases", json={"name": "Porto"}).json()["case"]["id"]
    base = f"/api/cases/{cid}"
    files = [("capturas.csv", CATCH_CSV.encode()), ("barcos.csv", BOAT_CSV.encode())]
    assert client.post(f"{base}/files", files=[("files", (name, content, "text/csv")) for name, content in files]).status_code == 200
    state = client.get(f"{base}/state?wait=1").json()["recipe"]["nodes"]
    ids = {node["name"]: nid for nid, node in state.items()}

    def add(kind, inputs, params, name=None):
        made = client.post(f"{base}/nodes", json={"kind": kind, "inputs": inputs, "params": params, **({"name": name} if name else {})})
        assert made.status_code == 200, made.text[:300]
        return made.json()["id"]

    on = {"on": [{"left": "barco", "right": "barco"}], "how": "left"}
    first = add("join", [ids["capturas"], ids["barcos"]], on, name="join key")  # a table named like a helper
    second = add("join", [first, ids["barcos"]], {**on, "prefix": "b_"})
    grouped = add("group", [second], {"by": [{"col": "porto"}], "aggs": [{"agg": "count"}, {"agg": "sum", "col": "kg"}]}, name="key ids")
    step = client.post(f"{base}/nodes/{grouped}/steps", json={"op": "sort", "params": {"by": [{"col": "porto"}]}}).json()["step_id"]
    assert client.put(f"{base}/nodes/{grouped}/steps/{step}/name", json={"name": "sort key"}).status_code == 200  # a step named like one
    own = add("python", [grouped], {"code": "def node(df):\n    # mine\n    return as_text(df)\n\n\ndef as_text(df):\n    return df\n"})

    text = client.get(f"{base}/nodes/{own}/script.py").text
    tree = ast.parse(text)
    defined = [item.name for item in tree.body if isinstance(item, ast.FunctionDef)]
    for helper in ("join_key", "key_ids", "sort_key"):
        assert defined.count(helper) == 1, (helper, defined)  # once, in the block of helpers at the top
    head = text.index("# ---- helpers the blocks below call")
    assert head < text.index("def join_key(") < text.index("# ---- capturas: File")  # above the first table
    assigned = {target.id for item in tree.body if isinstance(item, ast.Assign) for target in item.targets if isinstance(target, ast.Name)}
    assert not assigned & {"join_key", "key_ids", "sort_key"}, assigned  # the tables got other names
    assert "def sort_key_step(" in text or "def sort_key_2(" in text, defined  # and so did the step
    for name, content in files:
        (tmp_path / name).write_bytes(content)
    (tmp_path / "script.py").write_text(text, encoding="utf-8")
    done = subprocess.run([sys.executable, "-I", "-c", WITHOUT_DUCKDB], cwd=tmp_path, capture_output=True, text=True, timeout=300,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})  # fmt: skip
    assert done.returncode == 0, done.stderr[-2500:]
    case = cases.get(cid)
    columns = engine.columns(case, own)
    listed = ", ".join(qi(column["name"]) for column in columns)
    expected = cells(case.query(f"SELECT {listed} FROM {engine.ensure(case, own)} ORDER BY {ORD}")[1])
    got = cells(duckdb.connect().execute(f"SELECT * FROM read_parquet('{tmp_path / 'out.parquet'}')").fetchall())
    assert got == expected and pq.read_table(tmp_path / "out.parquet").column_names == [column["name"] for column in columns]
    # Nazaré: 5 (twice over the two Mar Azul rows of the second join: 1 x 2); Peniche: 1, 3 and 5 (x 2 for 5) ...
    assert sorted(row[0] or "" for row in expected) == ["", "Nazaré", "Peniche", "Sines"]


@pytest.mark.parametrize("helper", [codegen_tidy.JOIN_KEY, codegen_tidy.LOOSE, codegen_tidy.KEY_IDS, codegen_tidy.MOMENT_TEXT, codegen_tidy.AS_JSON, codegen_tidy.ITEMS_OF])
def test_every_short_helper_is_plain_python_that_reads_only_what_a_cell_has(helper):
    compile(helper, "helper", "exec")
    assert codegen_tidy._free(helper) <= {"pd", "np", "pa", "as_json"}, codegen_tidy._free(helper)
    assert "duckdb" not in helper and "sql(" not in helper


def test_a_double_written_as_text_in_a_step_is_duckdbs_text(case):
    from tests.verification.code.test_code_steps import swap

    made = add_table(case, "測定", ["名", "値"], [["a", "0.00001"], ["b", "3"], ["c", "2.5"], ["d", None]], types={"値": "decimal"})
    add_step(case, made, "formula", name="大", expr="CASE WHEN 名 = 'd' THEN 1e20 ELSE 値 END")
    sid = add_step(case, made, "merge_columns", cols=["名", "大"], sep=" | ", name="全")
    # DuckDB writes 0.00001 as 1e-05 (Python's repr too; the step's code wrote 1e-5 before), 3 as 3.0, 1e20 as 1e+20
    assert [row[0] for row in table(case, made, "全")] == ["a | 1e-05", "b | 3.0", "c | 2.5", "d | 1e+20"]
    assert swap(case, made, sid, "merge a double") == "pandas"
    assert "def double_text(" not in codegen.step_code(case, made, sid)["code"]


def test_a_helper_whose_name_the_users_code_binds_goes_back_inside_its_node():
    import pandas as pd

    code = 'def node(df):\n    # From Somewhere\n    return df.assign(t=twice(df["x"]))\n\n\ndef twice(v):\n    """Twice."""\n    return v * 2\n\n\ndef other(v):\n    return v\n'
    tucked = codegen_tidy.tuck(code, {"twice"})
    assert functions(tucked) == ["node", "other"] and tucked.startswith("def node(df):\n    # From Somewhere\n    def twice(v):"), tucked
    scope = {"pd": pd}
    exec(tucked, scope)  # noqa: S102
    assert scope["node"](pd.DataFrame({"x": [1, 4]}))["t"].tolist() == [2, 8]
    assert codegen_tidy.tuck(code, {"nothing"}) == code
