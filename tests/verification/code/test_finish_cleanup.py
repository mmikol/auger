"""Fixes made while closing the clean-up wave (agent finish, 2026-11-18; SPEC 42). Made-up tables of their own: a
Dutch / Polish calendar of deliveries, a Swedish orchard. Every expected value is worked out here by hand.

- pandas Cast type of two columns whose month names are of two languages: each column reads its own names (one
  `in_english` helper took the last column's names for every column before).
- the read check of script.py that runs out of DuckDB memory says so and names AUGER_MEMORY.
- a pivot limited to typed yes / no values reads them in any language of app/locale_words.py.
"""

from __future__ import annotations

import duckdb

from app import cases, codegen, dims, ops_reshape, pyrun

CALENDAR = (
    "nr;nl;pl\n"
    "1;3 maart 2026;3 marca 2026\n"
    "2;17 oktober 2026;17 października 2026\n"
    "3;1 januari 2026;1 stycznia 2026\n"
    "4;28 februari 2026;28 lutego 2026\n"
    "5;9 december 2026;9 grudnia 2026\n"
    "6;30 juni 2026;30 czerwca 2026\n"
)
DAYS = ["2026-03-03", "2026-10-17", "2026-01-01", "2026-02-28", "2026-12-09", "2026-06-30"]  # the same day in each column


def test_two_columns_of_month_names_in_two_languages_each_read_their_own(client):
    cid = client.post("/api/cases", json={"name": "Kalender"}).json()["case"]["id"]
    nid = client.post(f"/api/cases/{cid}/files", files={"files": ("kalender.csv", CALENDAR.encode(), "text/csv")}).json()["added"][0]
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    cast = next(step for step in state["recipe"]["nodes"][nid]["steps"] if step["op"] == "set_types")
    spec = cast["params"]["columns"]
    assert spec["nl"]["to"] == "date" and spec["pl"]["to"] == "date", spec  # both read as dates by the import
    listing = client.get(f"/api/cases/{cid}/nodes/{nid}/code", params={"lang": "pandas"}).json()
    entry = next(item for item in listing["steps"] if item["id"] == cast["id"])
    assert entry["how"] == "pandas" and entry["code"].count("def in_english(") == 1, entry["code"]
    ran = client.post(f"/api/cases/{cid}/nodes/{nid}/code/run", json={"code": entry["code"], "step_id": cast["id"], "limit": 50}).json()
    assert ran["ok"], ran.get("error")
    names = [column["name"] for column in ran["columns"]]
    at = lambda row, name: row[names.index(name) + len(row) - len(names)]  # noqa: E731  a row starts with its id
    got = [(at(row, "nl"), at(row, "pl")) for row in ran["rows"]]
    assert got == [(day, day) for day in DAYS]
    app_rows = client.get(f"/api/cases/{cid}/nodes/{nid}/rows", params={"limit": 50}).json()
    assert [column["name"] for column in app_rows["columns"]] == names
    assert [(at(row, "nl"), at(row, "pl")) for row in app_rows["rows"]] == got  # the engine agrees


def test_a_read_check_without_memory_names_auger_memory(client, monkeypatch):
    cid = client.post("/api/cases", json={"name": "Fruktträdgård"}).json()["case"]["id"]
    body = "träd,sort,kg\nT1,Aroma,12\nT2,Ingrid Marie,8\n".encode()
    nid = client.post(f"/api/cases/{cid}/files", files={"files": ("trad.csv", body, "text/csv")}).json()["added"][0]

    def no_memory(*_args, **_kwargs):
        raise duckdb.OutOfMemoryException("Out of Memory Error: failed to allocate data of size 64.0 MiB (1.0 GiB/1.0 GiB used)")

    monkeypatch.setattr(pyrun, "answer", no_memory)  # the comparison after the reading code ran
    code = codegen.node_code(cases.get(cid), nid)["base"]["code"]
    assert "cannot repeat" not in code, code
    assert "Auger could not check this reading of trad.csv" in code and "(AUGER_MEMORY)" in code, code


def test_a_pivot_limited_to_yes_no_values_reads_them_in_any_language():
    dim = {"col": "rijp"}
    typed = ["ja", "Nein", "oui", "1", "nee", dims.BLANK_LABEL, "sí", "false"]
    # ja / oui / 1 / sí are yes; Nein / nee / false are no; "(blank)" is the blank value; repeats are kept once
    assert ops_reshape.only_values(dim, "bool", typed) == [True, False, None]
