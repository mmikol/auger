"""The SQL side of the code routes (.build/code-contract.md 1-3, SPEC 35), through HTTP: `lang`, the SQL step
(save, run, reset, undo, errors with their line), an SQL table made from a form and back, script.sql.

A made-up harvest log of an orchard co-operative in Portuguese (accents, a blank, a decimal comma read as a
number) and a price list; every expected number is worked out here from the rows."""

from __future__ import annotations

from decimal import Decimal

import duckdb
import pytest

from tests.helpers import client  # noqa: F401

HARVEST = (
    "pomar;variedade;kg;colheita\n"
    "Quinta São João;Rocha;120,5;2026-08-01\n"
    "Quinta São João;Gala;80;2026-08-03\n"
    "Herdade Évora;Rocha;200;2026-08-02\n"
    "Herdade Évora;;15,25;2026-08-04\n"
    "Vale Açor;Gala;60;2026-08-05\n"
    "Vale Açor;Fuji;99,75;2026-08-06\n"
)
PRICES = "variedade,preco\nRocha,1.10\nGala,0.95\nFuji,1.40\n"
ROWS = [line.split(";") for line in HARVEST.strip().split("\n")[1:]]


def kg(text: str) -> Decimal:
    return Decimal(text.replace(",", "."))


@pytest.fixture
def eda(client):  # noqa: F811
    cid = client.post("/api/cases", json={"name": "Colheita"}).json()["case"]["id"]
    body = client.post(f"/api/cases/{cid}/files", files=[("files", ("colheita.csv", HARVEST.encode())), ("files", ("precos.csv", PRICES.encode()))]).json()
    harvest, prices = body["added"]
    client.get(f"/api/cases/{cid}/state", params={"wait": 1})
    return client, cid, harvest, prices


def c(cid: str, nid: str, rest: str = "") -> str:
    return f"/api/cases/{cid}/nodes/{nid}{rest}"


def rows(client, cid: str, nid: str) -> tuple[list[str], list[list]]:  # noqa: F811
    page = client.get(c(cid, nid, "/rows"), params={"offset": 0, "limit": 1000}).json()
    return [column["name"] for column in page["columns"]], page["rows"]


def add(client, cid, nid, op, params):  # noqa: F811
    response = client.post(c(cid, nid, "/steps"), json={"op": op, "params": params})
    assert response.status_code == 200, response.text[:400]
    return response.json()["step_id"]


def test_lang_picks_the_language_of_every_cell_and_refuses_others(eda):
    client, cid, harvest, _ = eda
    sid = add(client, cid, harvest, "filter", {"where": {"col": "kg", "op": ">", "value": 70}})
    pandas = client.get(c(cid, harvest, "/code")).json()
    sql = client.get(c(cid, harvest, "/code"), params={"lang": "sql"}).json()
    assert pandas["lang"] == "pandas" and sql["lang"] == "sql"
    step = next(entry for entry in sql["steps"] if entry["id"] == sid)
    assert step["lang"] == "sql" and step["how"] == "sql" and step["code"].startswith("-- From Filter: ") and "FROM input" in step["code"]
    assert sql["base"]["lang"] == "sql" and "read_csv('colheita.csv'" in sql["base"]["code"]  # the file's table, read with DuckDB's reader
    alone = client.get(c(cid, harvest, f"/steps/{sid}/code"), params={"lang": "sql"}).json()
    assert alone["code"] == step["code"]
    for bad in ("python", "SQL", "r"):
        response = client.get(c(cid, harvest, "/code"), params={"lang": bad})
        assert response.status_code == 400 and '"pandas" or "sql"' in response.json()["error"]["message"]


def test_a_step_saved_in_sql_runs_in_the_engine_and_resets_and_undoes(eda):
    client, cid, harvest, _ = eda
    sid = add(client, cid, harvest, "filter", {"where": {"col": "kg", "op": ">", "value": 70}})
    names, before = rows(client, cid, harvest)
    assert [row[names.index("pomar") + 1] for row in before] == [r[0] for r in ROWS if kg(r[2]) > 70]
    query = "-- the big harvests of Rocha\nSELECT *\nFROM input\nWHERE variedade = 'Rocha'\nORDER BY kg DESC"
    answer = client.put(c(cid, harvest, f"/steps/{sid}/code"), json={"code": query, "lang": "sql"})
    assert answer.status_code == 200, answer.text[:400]
    entry = answer.json()["code"]
    assert (entry["op"], entry["lang"], entry["how"], entry["edited"], entry["can_reset"]) == ("sql", "sql", "user_sql", True, True)
    assert entry["sentence"] == "SQL: the big harvests of Rocha" and entry["label"] == "SQL"
    names, now = rows(client, cid, harvest)
    rocha = sorted((r for r in ROWS if r[1] == "Rocha" and kg(r[2]) > 70), key=lambda r: -kg(r[2]))
    assert [(row[names.index("pomar") + 1], Decimal(str(row[names.index("kg") + 1]))) for row in now] == [(r[0], kg(r[2])) for r in rocha]
    assert [row[0] for row in now] == [str(ROWS.index(r) + 2) for r in rocha]  # the rows keep their identity: the file's row number
    pandas_view = client.get(c(cid, harvest, f"/steps/{sid}/code")).json()  # the switch on pandas: the cell stays SQL
    assert (pandas_view["lang"], pandas_view["code"]) == ("sql", query)
    reset = client.post(c(cid, harvest, f"/steps/{sid}/code/reset"), params={"lang": "sql"})
    assert reset.status_code == 200 and reset.json()["code"]["op"] == "filter" and reset.json()["code"]["lang"] == "sql"
    assert rows(client, cid, harvest)[1] == before
    assert client.post(f"/api/cases/{cid}/undo").status_code == 200  # undo the reset: the SQL step is back
    assert client.get(c(cid, harvest, f"/steps/{sid}/code")).json()["op"] == "sql"
    assert client.post(f"/api/cases/{cid}/undo").status_code == 200  # undo the save: the filter is back
    assert client.get(c(cid, harvest, f"/steps/{sid}/code")).json()["op"] == "filter"


def test_errors_of_sql_say_the_line_and_nothing_is_saved(eda):
    client, cid, harvest, prices = eda
    sid = add(client, cid, harvest, "filter", {"where": {"col": "kg", "op": ">", "value": 70}})
    wrong = client.put(c(cid, harvest, f"/steps/{sid}/code"), json={"code": "SELECT *\nFROM input\nWHERE peso > 3", "lang": "sql"})
    assert wrong.status_code == 400
    error = wrong.json()["error"]
    assert error["code"] == "sql_error" and error["line"] == 3 and error["message"].startswith("The SQL did not run. Line 3: ")
    assert "peso" in error["message"] and "\n" not in error["message"]
    other = client.put(c(cid, harvest, f"/steps/{sid}/code"), json={"code": "SELECT * FROM precos", "lang": "sql"})
    assert other.status_code == 400 and "reads only input" in other.json()["error"]["message"]
    two = client.put(c(cid, harvest, f"/steps/{sid}/code"), json={"code": "DELETE FROM input", "lang": "sql"})
    assert two.status_code == 400
    assert client.get(c(cid, harvest, f"/steps/{sid}/code")).json()["op"] == "filter"


def test_a_dry_run_in_sql_saves_nothing(eda):
    client, cid, harvest, _ = eda
    sid = add(client, cid, harvest, "filter", {"where": {"col": "kg", "op": ">", "value": 70}})
    ran = client.post(c(cid, harvest, "/code/run"), json={"code": "SELECT pomar, sum(kg) AS total\nFROM input\nGROUP BY pomar\nORDER BY total DESC", "lang": "sql", "step_id": sid})
    answer = ran.json()
    assert answer["ok"] and [column["name"] for column in answer["columns"]] == ["pomar", "total"]
    totals: dict[str, Decimal] = {}
    for r in ROWS:
        totals[r[0]] = totals.get(r[0], Decimal(0)) + kg(r[2])
    want = sorted(totals.items(), key=lambda item: -item[1])
    assert [(row[1], Decimal(str(row[2]))) for row in answer["rows"]] == want and answer["total"] == 3
    assert [row[0] for row in answer["rows"]] == ["+1", "+2", "+3"]  # rows from no row of input: new identities, "+n" (SPEC 35.8)
    bad = client.post(c(cid, harvest, "/code/run"), json={"code": "SELECT *\nFROM input\nWHERE x = 1", "lang": "sql"}).json()
    assert bad == {"ok": False, "error": bad["error"], "line": 3, "printed": []} and bad["error"].startswith("The SQL did not run. Line 3:")
    assert client.get(c(cid, harvest, f"/steps/{sid}/code")).json()["op"] == "filter"


def test_an_sql_step_from_the_add_menu_and_its_length_limit(eda, monkeypatch):
    client, cid, harvest, _ = eda
    sid = add(client, cid, harvest, "sql", {"sql": "SELECT *\nFROM input\nORDER BY __ord\n"})
    names, after = rows(client, cid, harvest)
    assert len(after) == len(ROWS) and [row[0] for row in after] == [str(n) for n in range(2, len(ROWS) + 2)]  # identities kept: the file's row numbers
    from app.config import limits

    monkeypatch.setattr(limits, "CODE_CHARS", 20)
    long = client.post(c(cid, harvest, "/steps"), json={"op": "sql", "params": {"sql": "SELECT * FROM input WHERE kg > 1"}})
    assert long.status_code == 400 and "AUGER_CODE_CHARS" in long.json()["error"]["message"]
    assert client.get(c(cid, harvest, f"/steps/{sid}/code")).json()["edited"]


def test_a_join_turned_into_an_sql_table_and_back(eda):
    client, cid, harvest, prices = eda
    made = client.post(f"/api/cases/{cid}/nodes", json={"kind": "join", "inputs": [harvest, prices], "params": {"on": [{"left": "variedade", "right": "variedade"}], "how": "left"}}).json()["id"]
    client.get(f"/api/cases/{cid}/state", params={"wait": 1})
    names, before = rows(client, cid, made)
    base = client.get(c(cid, made, "/code"), params={"lang": "sql"}).json()["base"]
    assert base["how"] == "sql" and '"colheita"' in base["code"] and '"precos"' in base["code"]
    assert "__" not in base["code"]  # no hidden name (agent sqlclean, SPEC 35.8)
    head, order = base["code"].rstrip().rsplit("ORDER BY ", 1)  # its rows in the join's order, by place: turned the other way round
    changed = head + "ORDER BY " + ", ".join(key.replace(" NULLS LAST", "") + " DESC NULLS LAST" for key in order.split(", "))
    answer = client.put(c(cid, made, "/code"), json={"code": changed, "lang": "sql"})
    assert answer.status_code == 200, answer.text[:400]
    assert answer.json()["code"]["op"] == "sql" and answer.json()["code"]["can_reset"]
    names2, now = rows(client, cid, made)
    assert names2 == names and [row[1:] for row in now] == [row[1:] for row in before[::-1]]  # the same rows, the other way round (an SQL table numbers its rows)
    price = {line.split(",")[0]: Decimal(line.split(",")[1]) for line in PRICES.strip().split("\n")[1:]}
    assert [(row[names.index("variedade") + 1], None if row[names.index("preco") + 1] is None else Decimal(str(row[names.index("preco") + 1]))) for row in now] == [
        (r[1] or None, price.get(r[1])) for r in ROWS[::-1]
    ]
    back = client.post(c(cid, made, "/code/reset"))
    assert back.status_code == 200 and back.json()["code"]["op"] == "join"
    assert rows(client, cid, made)[1] == before


def test_script_sql_runs_with_duckdb_and_gives_the_table(eda, tmp_path):
    client, cid, harvest, prices = eda
    add(client, cid, harvest, "formula", {"name": "valor", "expr": "kg * 2"})
    made = client.post(f"/api/cases/{cid}/nodes", json={"kind": "group", "inputs": [harvest], "params": {"by": [{"col": "pomar"}], "aggs": [{"agg": "sum", "col": "valor"}]}}).json()["id"]
    response = client.get(c(cid, made, "/script.sql"))
    assert response.status_code == 200 and "script.sql" in response.headers["content-disposition"]
    assert response.headers["content-type"].startswith("application/sql")
    text = response.text
    assert "read_csv('colheita.csv'" in text and "WITH\n" in text and "sql(" not in text
    (tmp_path / "colheita.csv").write_text(HARVEST, encoding="utf-8")
    con = duckdb.connect(config={"threads": 1, "memory_limit": "1GB"})
    import os

    here = os.getcwd()
    os.chdir(tmp_path)
    try:
        statements = con.extract_statements(text)
        for statement in statements[:-1]:
            con.execute(statement.query)
        got = con.execute(statements[-1].query).fetchall()
    finally:
        os.chdir(here)
    totals: dict[str, Decimal] = {}
    for r in ROWS:
        totals[r[0]] = totals.get(r[0], Decimal(0)) + kg(r[2]) * 2
    assert {name: Decimal(str(total)) for name, total in got} == totals and len(got) == len(totals)
    names, shown = rows(client, cid, made)  # and in the app's order
    assert [name for name, _ in got] == [row[names.index("pomar") + 1] for row in shown]
