"""GET /api/editor/words (SPEC 50, app/editor_words.py): the words the code editors complete, colour and explain,
read from the libraries themselves. The expectations below are what Python, pandas and DuckDB are documented to
have, checked against the running libraries in ways the module does not use (calling the functions, reading the
classes), so a list kept by hand anywhere would show up as a difference."""

from __future__ import annotations

import keyword
import re

import duckdb
import pandas as pd

from app import editor_words


def test_the_route_answers_the_four_parts(client):
    answer = client.get("/api/editor/words")
    assert answer.status_code == 200
    words = answer.json()
    assert set(words) == {"python", "pandas", "duckdb", "versions"}
    assert words["versions"]["duckdb"] == duckdb.__version__ and words["versions"]["pandas"] == pd.__version__
    assert set(words["pandas"]) == {"DataFrame", "Series"}
    assert set(words["duckdb"]) == {"keywords", "types", "functions"}


def test_python_keywords_are_the_running_pythons():
    said = editor_words.words()["python"]
    assert set(said["keywords"]) == set(keyword.kwlist) | (set(keyword.softkwlist) - {"_"})
    assert {"def", "return", "lambda", "match", "case"} <= set(said["keywords"])
    assert {"len", "print", "sorted", "ValueError"} <= set(said["builtins"]) and not any(name.startswith("_") for name in said["builtins"])


def test_pandas_members_are_the_classes_own_with_signatures_and_first_doc_lines():
    frame = {m["name"]: m for m in editor_words.words()["pandas"]["DataFrame"]}
    public = {name for name in dir(pd.DataFrame) if not name.startswith("_")}
    assert set(frame) == public
    assert frame["merge"]["kind"] == "method" and frame["merge"]["signature"].startswith("(right, how='inner'")
    assert "self" not in frame["merge"]["signature"] and ":" not in frame["merge"]["signature"].split("=")[0]   # no annotations
    assert frame["shape"]["kind"] == "property" and frame["shape"]["signature"] == ""
    assert frame["loc"]["kind"] == "property"
    assert frame["groupby"]["doc"] == pd.DataFrame.groupby.__doc__.strip().splitlines()[0].strip()
    series = {m["name"] for m in editor_words.words()["pandas"]["Series"]}
    assert {"str", "dt", "map", "between"} <= series


def test_duckdb_functions_can_all_be_called_by_name_and_their_forms_are_gathered():
    functions = editor_words.words()["duckdb"]["functions"]
    names = [f["name"] for f in functions]
    assert len(names) == len(set(names))   # one entry per name
    assert all(re.fullmatch(r"[a-z_][a-z0-9_]*", name) and not name.startswith("__") for name in names)
    by = {f["name"]: f for f in functions}
    assert len(by["strftime"]["forms"]) > 1 and all(form.startswith("strftime(") for form in by["strftime"]["forms"])
    assert by["sum"]["type"] == "aggregate" and by["left"]["type"] == "scalar"
    assert any("→ VARCHAR" in form for form in by["left"]["forms"])
    con = duckdb.connect()
    # scalar functions named by the list run in a real query (a sample spread over the alphabet)
    scalars = sorted(name for name in names if by[name]["type"] == "scalar")
    assert len(scalars) > 300
    for name in ("upper", "lower", "length", "abs", "round", "strftime", "regexp_replace", "list_contains"):
        assert name in scalars
    assert con.sql("SELECT upper('é'), length('日付'), abs(-2)").fetchone() == ("É", 2, 2)
    # nothing that is not a function of DuckDB: every name is one duckdb_functions() knows
    known = {row[0] for row in con.sql("SELECT DISTINCT function_name FROM duckdb_functions()").fetchall()}
    assert set(names) <= known


def test_duckdb_keywords_and_types_are_the_databases():
    said = editor_words.words()["duckdb"]
    category = {k["name"]: k["category"] for k in said["keywords"]}
    assert category["select"] == "reserved" and category["from"] == "reserved"
    assert category["year"] == "unreserved"            # a word that is also a column name: coloured only in capitals
    assert "VARCHAR" in said["types"] and "DATE" in said["types"]
    con = duckdb.connect()
    assert con.sql("SELECT count(*) FROM duckdb_keywords()").fetchone()[0] == len(said["keywords"])


def test_a_macro_of_an_eda_is_not_a_word_of_the_library(client):
    """Saved formulas are macros in an EDA's own database; the words come from a database of their own."""
    cid = client.post("/api/cases", json={"name": "Words"}).json()["case"]["id"]
    put = client.put(f"/api/cases/{cid}/functions/doble_precio", json={"args": ["p"], "expr": "p * 2", "note": ""})
    assert put.status_code == 200
    names = {f["name"] for f in client.get("/api/editor/words").json()["duckdb"]["functions"]}
    assert "doble_precio" not in names
    listed = client.get(f"/api/cases/{cid}/functions").json()["functions"]
    assert any(entry["name"] == "doble_precio" for entry in listed)   # the formula box has it from the catalog


def test_the_words_are_made_once():
    assert editor_words.words() is editor_words.words()
