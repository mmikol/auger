"""The code routes (SPEC 21): a table's steps as code, a step's code changed and reset, code tried
out, and the whole path downloaded as a script that runs on its own."""

from __future__ import annotations

import subprocess
import sys

import duckdb
import pytest

from app import cases, engine
from app.sqlutil import ORD, cells, qi

ORDERS = 'id,cust,amount,when\n1,acme,10.5,2024-01-02\n2,"Bolt, Inc",,2024-02-03\n\n3,ACME,7,\n4,  ,3,2023-12-31\n5,acme,20,2024-03-01\n6,cora,0.5,2024-03-02\n'
CUSTOMERS = "cust;region\nacme;North\nBolt, Inc;South\ncora;\n"
ENTRY = {"id", "op", "label", "sentence", "code", "edited", "can_reset", "enabled", "runs", "how", "error", "printed", "lang"}  # lang: code-contract 2


@pytest.fixture
def base(client) -> str:
    cid = client.post("/api/cases", json={"name": "Code"}).json()["case"]["id"]
    for name, text in (("orders.csv", ORDERS), ("customers.csv", CUSTOMERS)):
        assert client.post(f"/api/cases/{cid}/files", files={"files": (name, text.encode(), "text/csv")}).status_code == 200
    return f"/api/cases/{cid}"


def ids(client, base: str) -> dict[str, str]:
    return {node["name"]: nid for nid, node in client.get(f"{base}/state?wait=1").json()["recipe"]["nodes"].items()}


def step(client, base: str, nid: str, op: str, **params) -> str:
    answer = client.post(f"{base}/nodes/{nid}/steps", json={"op": op, "params": params})
    assert answer.status_code == 200, answer.text[:300]
    return answer.json()["step_id"]


def rows(client, base: str, nid: str) -> list:
    return client.get(f"{base}/nodes/{nid}/rows?limit=100").json()["rows"]


def test_the_catalog_lists_python_as_a_step_and_as_a_table(client):
    catalog = client.get("/api/catalog").json()
    assert catalog["groups"] == ["Clean", "Columns", "Rows", "Calculate", "Reshape", "Combine", "Code", "Show"]
    code = {"name": "code", "kind": "longtext", "label": "Code"}
    sql = {"name": "sql", "kind": "sql", "label": "SQL"}  # kind sql moved to "Code" (names agent)
    assert [(e["op"], e["label"], e["group"], e["fields"]) for e in catalog["steps"] if e["group"] == "Code"] == [("python", "Python", "Code", [code]), ("sql", "SQL", "Code", [sql])]  # sql: agent sqlmode
    assert [(e["kind"], e["label"], e["group"], e["fields"]) for e in catalog["nodes"] if e["group"] == "Code"] == [("sql", "SQL table", "Code", [sql]), ("python", "Python table", "Code", [code])]


def test_the_code_of_a_table_lists_its_start_and_every_step(client, base):
    orders = ids(client, base)["orders"]
    sort = step(client, base, orders, "sort", by=[{"col": "when", "dir": "desc"}])
    chart = step(client, base, orders, "view", type="chart", title="By day")
    keep = step(client, base, orders, "filter", where={"col": "amount", "op": ">", "value": 1})
    off = step(client, base, orders, "drop_columns", cols=["when"])
    assert client.patch(f"{base}/nodes/{orders}/steps/{off}", json={"enabled": False}).status_code == 200
    answer = client.get(f"{base}/nodes/{orders}/code")
    assert answer.status_code == 200
    body = answer.json()
    assert set(body) == {"id", "name", "lang", "base", "steps", "script"} and body["id"] == orders and body["name"] == "orders"
    assert set(body["base"]) == ENTRY and all(set(entry) == ENTRY for entry in body["steps"])
    assert (body["base"]["id"], body["base"]["op"], body["base"]["label"], body["base"]["how"], body["base"]["edited"]) == ("base", "source", "File", "pandas", False)
    assert "read_cells('orders.csv')" in body["base"]["code"]
    listed = {entry["id"]: entry for entry in body["steps"]}
    assert [entry["id"] for entry in body["steps"]] == ["s1", sort, chart, keep, off]
    assert (listed[sort]["op"], listed[sort]["label"], listed[sort]["how"], listed[sort]["sentence"]) == ("sort", "Sort", "pandas", "Sort by when desc")
    assert listed[sort]["code"] == 'def node(df):\n    # From Sort: by when desc\n    return df.sort_values("when", ascending=False, na_position="last", kind="stable")\n'
    assert listed[chart]["how"] == "view" and listed[keep]["how"] == "pandas" and 'df["amount"].gt(1).fillna(False)' in listed[keep]["code"]  # SPEC 33: plain pandas
    assert not listed[off]["enabled"] and not listed[off]["runs"] and listed[off]["code"].endswith('return df.drop(columns=["when"])\n')
    assert all(not entry["edited"] and not entry["can_reset"] and entry["error"] is None and entry["printed"] == [] for entry in body["steps"])
    script = body["script"]  # the table's own blocks: its start, then the steps that run, in order
    assert script.index("# ---- orders: File") < script.index("# ---- orders, step 2: Sort") < script.index("# ---- orders, step 3: Filter")
    assert "By day" not in script and "drop(columns" not in script and script.count("df = node(df)") == 3
    one = client.get(f"{base}/nodes/{orders}/steps/{keep}/code")
    assert one.status_code == 200 and one.json() == listed[keep]
    assert client.get(f"{base}/nodes/{orders}/steps/s99/code").status_code == 404 and client.get(f"{base}/nodes/n99/code").status_code == 404


def test_changing_the_code_makes_a_python_step_and_reset_brings_the_form_back(client, base):
    orders = ids(client, base)["orders"]
    keep = step(client, base, orders, "filter", where={"col": "amount", "op": ">", "value": 1})
    before = rows(client, base, orders)
    generated = client.get(f"{base}/nodes/{orders}/steps/{keep}/code").json()["code"]
    code = generated.replace(".gt(1)", ".gt(5)")
    answer = client.put(f"{base}/nodes/{orders}/steps/{keep}/code", json={"code": code})
    assert answer.status_code == 200, answer.text[:300]
    body = answer.json()
    assert body["step_id"] == keep and body["code"]["edited"] and body["code"]["can_reset"] and body["code"]["code"] == code and body["code"]["op"] == "python"
    saved = next(s for s in body["recipe"]["nodes"][orders]["steps"] if s["id"] == keep)
    assert saved == {"id": keep, "op": "python", "params": {"code": code}, "auto": False, "enabled": True, "from": {"op": "filter", "params": {"where": {"col": "amount", "op": ">", "value": 1}}}}
    assert body["history"]["can_undo"] and body["nodes"][orders]["rows"] == 3 and len(rows(client, base, orders)) == 3
    assert client.post(f"{base}/undo").status_code == 200
    assert rows(client, base, orders) == before and client.get(f"{base}/nodes/{orders}/steps/{keep}/code").json()["how"] == "pandas"
    assert client.post(f"{base}/redo").status_code == 200 and len(rows(client, base, orders)) == 3
    broken = client.put(f"{base}/nodes/{orders}/steps/{keep}/code", json={"code": "def node(df):\n    print('before')\n    return df.query('nope > 1')\n"})
    assert broken.status_code == 400
    error = broken.json()["error"]
    assert error["code"] == "python_error" and error["line"] == 3 and error["printed"] == ["before"] and "Line 3: " in error["message"]
    assert "Traceback" not in broken.text and len(rows(client, base, orders)) == 3  # the code that worked is still there
    assert client.put(f"{base}/nodes/{orders}/steps/{keep}/code", json={}).status_code == 400
    stale = client.put(f"{base}/nodes/{orders}/steps/{keep}/code", json={"code": generated}, headers={"X-Rev": "1"})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale"
    back = client.post(f"{base}/nodes/{orders}/steps/{keep}/code/reset")
    assert back.status_code == 200 and back.json()["code"]["op"] == "filter" and not back.json()["code"]["edited"]
    assert rows(client, base, orders) == before
    again = client.post(f"{base}/nodes/{orders}/steps/{keep}/code/reset")
    assert again.status_code == 400 and "no form to go back to" in again.json()["error"]["message"]


def test_code_is_tried_out_without_saving_anything(client, base):
    orders = ids(client, base)["orders"]
    keep = step(client, base, orders, "filter", where={"col": "amount", "op": ">", "value": 1})
    rev = client.get(f"{base}/state").json()["rev"]
    code = "def node(df):\n    print(len(df), list(df.columns))\n    return df.assign(double=df['amount'] * 2)\n"
    now = client.post(f"{base}/nodes/{orders}/code/run", json={"code": code}).json()
    assert set(now) == {"ok", "columns", "rows", "total", "printed", "seconds"} and now["ok"] and now["total"] == 4
    assert now["columns"][-1] == {"name": "double", "type": "DOUBLE", "family": "decimal"} and now["printed"] == ["4 ['id', 'cust', 'amount', 'when']"]
    assert now["rows"][0] == ["2", "1", "acme", 10.5, "2024-01-02", 21.0]
    assert client.post(f"{base}/nodes/{orders}/code/run", json={"code": code, "step_id": keep}).json()["total"] == 6  # as it stands before that step
    assert client.post(f"{base}/nodes/{orders}/code/run", json={"code": code, "at": "s1"}).json()["total"] == 6
    assert client.post(f"{base}/nodes/{orders}/code/run", json={"code": code, "at": keep, "limit": 2}).json()["rows"].__len__() == 2
    first = client.post(f"{base}/nodes/{orders}/code/run", json={"code": "def node(df):\n    print(df.dtypes.iloc[2])\n    return df\n", "at": "start"}).json()
    assert first["printed"] == ["string[pyarrow]"] and first["total"] == 6  # before the types were set
    failed = client.post(f"{base}/nodes/{orders}/code/run", json={"code": "def node(df):\n    print('x')\n    return 1 / 0\n"})
    assert failed.status_code == 200 and failed.json() == {"ok": False, "error": "The Python code did not run. Line 3: ZeroDivisionError: division by zero", "line": 3, "printed": ["x"]}
    assert client.post(f"{base}/nodes/{orders}/code/run", json={"code": "x = 1"}).status_code == 400
    assert client.post(f"{base}/nodes/{orders}/code/run", json={"code": code, "at": "s99"}).status_code == 404
    state = client.get(f"{base}/state").json()
    assert state["rev"] == rev and len(state["recipe"]["nodes"][orders]["steps"]) == 2


def test_python_steps_through_the_ordinary_routes(client, base):
    orders = ids(client, base)["orders"]
    code = "def node(df):\n    # Whole amounts only\n    return df[df['amount'] == df['amount'].round()]\n"
    preview = client.post(f"{base}/nodes/{orders}/steps/preview", json={"op": "python", "params": {"code": code}}, headers={"X-Lane": "preview"}).json()
    assert preview["ok"] and preview["rows_before"] == 6 and preview["rows_after"] == 3
    sid = step(client, base, orders, "python", code=code)
    state = client.get(f"{base}/state?wait=1").json()
    assert state["nodes"][orders]["sentences"][sid] == "Python: Whole amounts only" and state["nodes"][orders]["rows"] == 3
    page = client.get(f"{base}/nodes/{orders}/rows?limit=2", headers={"X-Lane": "grid"})
    assert page.status_code == 200 and len(page.json()["rows"]) == 2
    assert client.get(f"{base}/nodes/{orders}/columns?at={sid}").json()["rows"] == 3
    made = client.post(f"{base}/nodes", json={"kind": "python", "inputs": [orders], "params": {"code": "def node(df):\n    return df.head(1)\n"}})
    assert made.status_code == 200 and made.json()["nodes"][made.json()["id"]]["rows"] == 1
    refused = client.post(f"{base}/nodes/{orders}/steps", json={"op": "python", "params": {"code": "def node(df):\n    return df.nope\n"}})
    assert refused.status_code == 400 and refused.json()["error"]["line"] == 2
    assert client.patch(f"{base}/nodes/{orders}/steps/{sid}", json={"params": {"code": code.replace("==", "!=")}}).status_code == 200
    assert client.get(f"{base}/state?wait=1").json()["nodes"][orders]["rows"] == 2


def test_the_downloaded_script_runs_on_its_own_and_gives_the_same_table(client, base, tmp_path):
    names = ids(client, base)
    orders, customers = names["orders"], names["customers"]
    early = step(client, base, orders, "filter", where={"col": "cust", "op": "is_blank"}, mode="remove")
    step(client, base, orders, "python", code="def node(df):\n    # A python step in the middle\n    df['cust'] = df['cust'].str.lower()\n    return df\n")
    step(client, base, orders, "sort", by=[{"col": "when", "dir": "desc"}])
    step(client, base, orders, "view", type="table")
    late = step(client, base, orders, "drop_columns", cols=["id"])
    joined = client.post(f"{base}/nodes", json={
        "kind": "join", "inputs": [{"table": orders, "at": early}, customers], "name": "with region",
        "params": {"on": [{"left": "cust", "right": "cust"}], "how": "left", "match": "loose", "take": ["region"]},
    }).json()["id"]  # fmt: skip
    step(client, base, joined, "formula", name="share", expr="amount / sum(amount) OVER ()")
    total = client.post(f"{base}/nodes", json={
        "kind": "group", "inputs": [joined], "name": "by region",
        "params": {"by": [{"col": "region"}], "aggs": [{"agg": "count"}, {"agg": "avg", "col": "amount"}, {"agg": "max", "col": "when"}]},
    }).json()["id"]  # fmt: skip
    stacked = client.post(f"{base}/nodes", json={"kind": "python", "inputs": [total, {"table": orders, "at": late}], "name": "1 odd name!", "params": {
        "code": "def node(regions, orders):\n    return pd.DataFrame({'what': ['regions', 'orders'], 'rows': [len(regions), len(orders)], 'columns': [regions.shape[1], orders.shape[1]]})\n",
    }}).json()["id"]  # fmt: skip
    case = cases.get(base.rsplit("/", 1)[1])
    folder = tmp_path / "elsewhere"
    folder.mkdir()
    (folder / "orders.csv").write_text(ORDERS, encoding="utf-8")
    (folder / "customers.csv").write_text(CUSTOMERS, encoding="utf-8")
    for nid in (total, stacked, orders, joined):
        answer = client.get(f"{base}/nodes/{nid}/script.py")
        assert answer.status_code == 200 and answer.headers["content-type"].startswith("text/x-python")
        assert 'attachment; filename="script.py"' in answer.headers["content-disposition"]
        compile(answer.text, "script.py", "exec")
        script = tmp_path / f"script_{nid}.py"  # not next to the files: they are found through AUGER_FILES
        script.write_text(answer.text, encoding="utf-8")
        out = tmp_path / f"{nid}.parquet"
        done = subprocess.run(
            [sys.executable, "-I", str(script), str(out)], capture_output=True, text=True, timeout=120, cwd=tmp_path,
            env={"AUGER_FILES": str(folder), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
        )  # fmt: skip
        assert done.returncode == 0, done.stderr[-2000:]
        columns = engine.columns(case, nid)
        listed = ", ".join(qi(column["name"]) for column in columns)
        expected = cells(case.query(f"SELECT {listed} FROM {engine.ensure(case, nid)} ORDER BY {ORD}")[1])
        scratch = duckdb.connect()
        found = scratch.execute(f"SELECT * FROM read_parquet('{out}')").fetchall()
        described = scratch.execute(f"DESCRIBE SELECT * FROM read_parquet('{out}')").fetchall()
        assert [(name, kind) for name, kind, *_ in described] == [(column["name"], column["type"]) for column in columns]
        assert cells(found) == expected and expected, nid
        assert done.stdout.strip()  # it also prints the table
    text = client.get(f"{base}/nodes/{stacked}/script.py").text
    assert "A python step in the middle" in text and text.index("# ---- orders: File") < text.index("# ---- with region: Join") < text.index("# ---- by region: Group by")
    assert "orders_at_" in text and "t_1_odd_name = node(by_region.copy(), orders_at_" in text and "result = t_1_odd_name" in text
    alone = (tmp_path / "next_to_the_files")
    alone.mkdir()
    for name, content in (("orders.csv", ORDERS), ("customers.csv", CUSTOMERS), ("script.py", client.get(f"{base}/nodes/{total}/script.py").text)):
        (alone / name).write_text(content, encoding="utf-8")
    done = subprocess.run([sys.executable, "-I", "script.py", "out.csv"], capture_output=True, text=True, timeout=120, cwd=alone, env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})
    assert done.returncode == 0, done.stderr[-800:]
    saved = (alone / "out.csv").read_text(encoding="utf-8").splitlines()
    assert saved[0].split(",")[0] == "region" and len(saved) == 1 + len(case.query(f"SELECT 1 FROM {engine.ensure(case, total)}")[1])


def test_a_path_with_a_problem_has_no_script(client, base):
    orders = ids(client, base)["orders"]
    case = cases.get(base.rsplit("/", 1)[1])
    from app import ingest

    fid = ingest.load_rows(case, "typed.csv", [["a"], ["1"]])
    typed = client.post(f"{base}/nodes", json={"kind": "source", "inputs": [], "params": {"file_id": fid, "sheet": 0, "header_row": 1, "first_row": 2, "last_row": None, "columns": ["a"]}}).json()["id"]
    text = client.get(f"{base}/nodes/{typed}/script.py").text  # rows that came without a file: the script says so and reads nothing else
    assert "raise RuntimeError('Auger read typed.csv in a way this code cannot repeat." in text and "read_cells('typed.csv'" not in text
    assert client.get(f"{base}/nodes/n99/script.py").status_code == 404
    assert client.get(f"{base}/nodes/{orders}/script.py").status_code == 200
