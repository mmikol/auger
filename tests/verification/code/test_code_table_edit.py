"""The code of a whole table changed by hand (SPEC 24.4, `app/codetables.py`): PUT C/nodes/{nid}/code turns a
table made by a form (join, group by, pivot, SQL ...) into a python table that remembers the form, POST
C/nodes/{nid}/code/reset brings the form back with the very same rows. Expected rows are worked out by hand
from the two small files below, not read from the app."""

from __future__ import annotations

import pytest

ORDERS = 'id,cust,amount,when\n1,acme,10.5,2024-01-02\n2,"Bolt, Inc",,2024-02-03\n3,ACME,7,\n4,zed,3,2023-12-31\n5,acme,20,2024-03-01\n6,cora,0.5,2024-03-02\n'
CUSTOMERS = "cust;region\nacme;North\nBolt, Inc;South\ncora;\n"
INNER = (
    "def node(left, right):\n"
    "    # Orders that have a customer\n"
    "    print(len(left), len(right))\n"
    '    return sql("SELECT l.__rid, l.__ord, l.id, r.region FROM t1 l JOIN t2 r ON l.cust = r.cust", t1=left, t2=right)\n'
)


@pytest.fixture
def base(client) -> str:
    cid = client.post("/api/cases", json={"name": "Tables as code"}).json()["case"]["id"]
    for name, text in (("orders.csv", ORDERS), ("customers.csv", CUSTOMERS)):
        assert client.post(f"/api/cases/{cid}/files", files={"files": (name, text.encode(), "text/csv")}).status_code == 200
    return f"/api/cases/{cid}"


def state(client, base: str) -> dict:
    return client.get(f"{base}/state?wait=1").json()


def ids(client, base: str) -> dict[str, str]:
    return {node["name"]: nid for nid, node in state(client, base)["recipe"]["nodes"].items()}


def table(client, base: str, kind: str, inputs: list, params: dict) -> str:
    answer = client.post(f"{base}/nodes", json={"kind": kind, "inputs": inputs, "params": params})
    assert answer.status_code == 200, answer.text[:400]
    return answer.json()["id"]


def rows(client, base: str, nid: str) -> tuple[list[str], list[list]]:
    body = client.get(f"{base}/nodes/{nid}/rows?limit=100").json()
    return [column["name"] for column in body["columns"]], body["rows"]


def test_a_join_becomes_code_and_reset_brings_the_join_back_with_the_same_rows(client, base):
    named = ids(client, base)
    params = {"on": [{"left": "cust", "right": "cust"}], "how": "left"}
    joined = table(client, base, "join", [named["orders"], named["customers"]], params)
    params = state(client, base)["recipe"]["nodes"][joined]["params"]  # as saved, with the form's defaults
    names, before = rows(client, base, joined)
    assert names == ["id", "cust", "amount", "when", "region"]
    assert [(row[1], row[5]) for row in before] == [("1", "North"), ("2", "South"), ("3", None), ("4", None), ("5", "North"), ("6", None)]
    entry = client.get(f"{base}/nodes/{joined}/code").json()["base"]
    assert entry["op"] == "join" and not entry["edited"] and not entry["can_reset"] and entry["code"].startswith("def node(left, right):")
    rev = state(client, base)["rev"]

    answer = client.put(f"{base}/nodes/{joined}/code", json={"code": INNER})
    assert answer.status_code == 200, answer.text[:400]
    body = answer.json()
    node = body["recipe"]["nodes"][joined]
    assert node["kind"] == "python" and node["params"] == {"code": INNER} and node["inputs"] == [named["orders"], named["customers"]]
    assert node["from"] == {"kind": "join", "params": params} and params["how"] == "left" and params["on"][0]["left"] == "cust"
    assert body["code"]["op"] == "python" and body["code"]["edited"] and body["code"]["can_reset"] and body["code"]["code"] == INNER
    assert body["history"]["can_undo"] and body["rev"] > rev
    names, after = rows(client, base, joined)
    # acme (1, 5), Bolt, Inc (2) and cora (6) have a customer; ACME and zed do not (exact match)
    assert names == ["id", "region"] and [row[1:] for row in after] == [["1", "North"], ["2", "South"], ["5", "North"], ["6", None]]
    assert client.get(f"{base}/nodes/{joined}/code").json()["base"]["printed"] == ["6 3"]

    back = client.post(f"{base}/nodes/{joined}/code/reset")
    assert back.status_code == 200, back.text[:400]
    node = back.json()["recipe"]["nodes"][joined]
    assert node["kind"] == "join" and node["params"] == params and "from" not in node
    assert back.json()["code"]["op"] == "join" and not back.json()["code"]["edited"]
    assert rows(client, base, joined) == (["id", "cust", "amount", "when", "region"], before)  # same rows, ids and order
    again = client.post(f"{base}/nodes/{joined}/code/reset")
    assert again.status_code == 400 and "no form to go back to" in again.json()["error"]["message"]


def test_undo_and_redo_of_a_table_turned_into_code(client, base):
    named = ids(client, base)
    grouped = table(client, base, "group", [named["orders"]], {"by": [{"col": "cust"}], "aggs": [{"agg": "count"}]})
    hash_before = state(client, base)["nodes"][grouped]["hash"]
    _, before = rows(client, base, grouped)
    code = "def node(df):\n    counted = df.groupby('cust', sort=False).size().reset_index(name='n')\n    return counted.sort_values(['n', 'cust'], ascending=[False, True])\n"
    assert client.put(f"{base}/nodes/{grouped}/code", json={"code": code}).status_code == 200
    names, edited = rows(client, base, grouped)
    # acme twice; the others once each, by name: ACME, "Bolt, Inc", cora, zed
    assert names == ["cust", "n"] and [row[1:] for row in edited] == [["acme", 2], ["ACME", 1], ["Bolt, Inc", 1], ["cora", 1], ["zed", 1]]
    assert client.post(f"{base}/undo").status_code == 200
    now = state(client, base)
    assert now["recipe"]["nodes"][grouped]["kind"] == "group" and "from" not in now["recipe"]["nodes"][grouped]
    assert rows(client, base, grouped)[1] == before and now["nodes"][grouped]["hash"] == hash_before
    assert client.post(f"{base}/redo").status_code == 200
    assert state(client, base)["recipe"]["nodes"][grouped]["kind"] == "python" and rows(client, base, grouped)[1] == edited
    assert client.post(f"{base}/nodes/{grouped}/code/reset").status_code == 200
    assert state(client, base)["nodes"][grouped]["hash"] == hash_before  # "from" is no part of the hash: the old build is found again


def test_the_generated_code_itself_changes_nothing_and_failing_code_is_refused(client, base):
    named = ids(client, base)
    grouped = table(client, base, "group", [named["orders"]], {"by": [{"col": "cust"}], "aggs": [{"agg": "sum", "col": "amount"}]})
    generated = client.get(f"{base}/nodes/{grouped}/code").json()["base"]["code"]
    rev = state(client, base)["rev"]
    assert client.put(f"{base}/nodes/{grouped}/code", json={"code": generated}).status_code == 200
    assert state(client, base)["rev"] == rev and state(client, base)["recipe"]["nodes"][grouped]["kind"] == "group"
    broken = client.put(f"{base}/nodes/{grouped}/code", json={"code": "def node(df):\n    print('here')\n    return df['nope']\n"})
    assert broken.status_code == 400
    error = broken.json()["error"]
    assert error["code"] == "python_error" and error["line"] == 3 and error["printed"] == ["here"] and "KeyError" in error["message"]
    assert client.put(f"{base}/nodes/{grouped}/code", json={"code": "x = 1"}).status_code == 400
    assert client.put(f"{base}/nodes/{grouped}/code", json={}).status_code == 400
    assert state(client, base)["rev"] == rev and state(client, base)["recipe"]["nodes"][grouped]["kind"] == "group"


def test_a_file_table_and_a_table_written_as_code_from_the_start(client, base):
    named = ids(client, base)
    refused = client.put(f"{base}/nodes/{named['orders']}/code", json={"code": "def node():\n    return {'a': [1]}\n"})
    assert refused.status_code == 400 and "has no code to change" in refused.json()["error"]["message"]
    made = table(client, base, "python", [named["orders"]], {"code": "def node(df):\n    return df\n"})
    assert client.post(f"{base}/nodes/{made}/code/reset").status_code == 400
    code = "def node(df):\n    return df[df['amount'] > 5]\n"
    answer = client.put(f"{base}/nodes/{made}/code", json={"code": code})
    assert answer.status_code == 200 and answer.json()["recipe"]["nodes"][made]["params"] == {"code": code}
    assert "from" not in answer.json()["recipe"]["nodes"][made] and not answer.json()["code"]["can_reset"]
    # 10.5, 7 and 20 are above 5
    assert [row[1] for row in rows(client, base, made)[1]] == ["1", "3", "5"]
    assert client.put(f"{base}/nodes/n99/code", json={"code": code}).status_code == 404


def test_a_table_read_at_a_step_keeps_that_step_and_a_query_keeps_its_inputs(client, base):
    named = ids(client, base)
    orders = named["orders"]
    big = client.post(f"{base}/nodes/{orders}/steps", json={"op": "filter", "params": {"where": {"col": "amount", "op": ">", "value": 5}}}).json()["step_id"]
    client.post(f"{base}/nodes/{orders}/steps", json={"op": "filter", "params": {"where": {"col": "amount", "op": ">", "value": 15}}})
    grouped = table(client, base, "group", [{"table": orders, "at": big}], {"by": [], "aggs": [{"agg": "count"}]})
    assert rows(client, base, grouped)[1][0][1] == 3  # 10.5, 7, 20 pass the first filter
    code = "def node(df):\n    return {'n': [len(df)], 'top': [df['amount'].max()]}\n"
    answer = client.put(f"{base}/nodes/{grouped}/code", json={"code": code})
    assert answer.status_code == 200, answer.text[:400]
    node = answer.json()["recipe"]["nodes"][grouped]
    assert node["at"] == [big] and node["inputs"] == [orders]
    assert [row[1:] for row in rows(client, base, grouped)[1]] == [[3, 20.0]]
    assert client.post(f"{base}/nodes/{grouped}/code/reset").json()["recipe"]["nodes"][grouped]["at"] == [big]
    assert rows(client, base, grouped)[1][0][1] == 3

    query = table(client, base, "sql", [], {"sql": "select cust, region from customers order by cust"})
    _, before = rows(client, base, query)
    assert client.put(f"{base}/nodes/{query}/code", json={"code": "def node(df):\n    return df.iloc[:1]\n"}).status_code == 200
    assert state(client, base)["recipe"]["nodes"][query]["inputs"] == [named["customers"]]
    assert len(rows(client, base, query)[1]) == 1
    back = client.post(f"{base}/nodes/{query}/code/reset").json()["recipe"]["nodes"][query]
    assert back["kind"] == "sql" and back["inputs"] == [named["customers"]] and rows(client, base, query)[1] == before


def test_a_python_table_over_two_inputs_is_tried_out_and_saved_through_the_table_routes(client, base):
    named = ids(client, base)
    one = "def node(df):\n    return df\n"
    made = table(client, base, "python", [named["orders"]], {"code": one})
    two = "def node(left, right):\n    print(len(left) + len(right))\n    return right\n"
    inputs = [named["orders"], named["customers"]]
    tried = client.post(f"{base}/nodes/preview", json={"kind": "python", "inputs": inputs, "params": {"code": two}}, headers={"X-Lane": "preview"})
    assert tried.status_code == 200 and tried.json()["ok"] and tried.json()["total"] == 3
    failed = client.post(f"{base}/nodes/preview", json={"kind": "python", "inputs": inputs, "params": {"code": one}}, headers={"X-Lane": "preview"})
    assert failed.status_code == 200 and not failed.json()["ok"]
    assert "positional argument" in failed.json()["error"]["message"] and failed.json()["error"]["code"] == "python_error"
    answer = client.patch(f"{base}/nodes/{made}", json={"inputs": inputs, "params": {"code": two}})
    assert answer.status_code == 200, answer.text[:400]
    assert [row[1:] for row in rows(client, base, made)[1]] == [["acme", "North"], ["Bolt, Inc", "South"], ["cora", None]]
    assert client.get(f"{base}/nodes/{made}/code").json()["base"]["printed"] == ["9"]
