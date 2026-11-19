"""script.py is pure pandas (SPEC 33): it reads the files of the EDA with app/pyread.py and runs every
table and step of the path as pandas, so it runs where DuckDB is not installed and gives the app's rows.

Made-up files of other domains and languages (a CSV in cp1252 with semicolons, a JSON list, a
Parquet file, a workbook); a Join, a Group by, a Union and steps between them. The script is run in
a separate Python where `import duckdb` fails, and its rows must be the app's rows."""

from __future__ import annotations

import io
import json
import subprocess
import sys

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import xlsxwriter

from app import cases, engine
from app.sqlutil import ORD, cells, qi

HARVEST = "parcela;cultivo;kilos;fecha\nA1;maíz;120,5;2026-03-02\nA2;trigo;80;2026-03-05\nB1;maíz;;2026-04-11\nB2;café;33,25;\nC1;trigo;7;2026-05-30\n"
PLOTS = [{"parcela": "A1", "hectareas": 2.5, "riego": True}, {"parcela": "B1", "hectareas": 1.25, "riego": False}, {"parcela": "C1", "hectareas": None, "riego": True}]


def _parquet() -> bytes:
    out = io.BytesIO()
    pq.write_table(pa.table({"cultivo": ["maíz", "trigo", "café"], "precio": [0.31, 0.27, 2.4]}), out)
    return out.getvalue()


def _workbook() -> bytes:
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    sheet = book.add_worksheet("Más")
    for r, row in enumerate([["parcela", "cultivo", "kilos", "fecha"], ["D1", "café", 12, "2026-06-01"], ["D2", "maíz", 40.5, None]]):
        for c, value in enumerate(row):
            if value is not None:
                sheet.write(r, c, value)
    book.close()
    return out.getvalue()


FILES = [
    ("cosecha.csv", HARVEST.encode("cp1252")),
    ("parcelas.json", json.dumps(PLOTS).encode()),
    ("precios.parquet", _parquet()),
    ("mas.xlsx", _workbook()),
]
WITHOUT_DUCKDB = "import runpy, sys\nsys.modules['duckdb'] = None\nsys.argv = ['script.py', 'out.parquet']\nrunpy.run_path('script.py', run_name='__main__')\n"


def _state(client, cid: str) -> dict:
    return client.get(f"/api/cases/{cid}/state?wait=1").json()


def test_the_script_is_pandas_and_runs_without_duckdb(client, tmp_path) -> None:
    cid = client.post("/api/cases", json={"name": "Cosecha"}).json()["case"]["id"]
    base = f"/api/cases/{cid}"
    added = client.post(f"{base}/files", files=[("files", (name, content, "application/octet-stream")) for name, content in FILES])
    assert added.status_code == 200, added.text[:300]
    nodes = _state(client, cid)["recipe"]["nodes"]
    by_file = {node["name"]: nid for nid, node in nodes.items()}
    harvest = next(nid for name, nid in by_file.items() if name.startswith("cosecha"))
    plots = next(nid for name, nid in by_file.items() if name.startswith("parcelas"))
    prices = next(nid for name, nid in by_file.items() if name.startswith("precios"))
    more = next(nid for name, nid in by_file.items() if name.startswith("mas"))
    stacked = client.post(f"{base}/nodes", json={"kind": "append", "inputs": [harvest, more], "params": {"by": "name"}}).json()
    union = stacked.get("node_id") or stacked.get("id") or next(iter(set(_state(client, cid)["recipe"]["nodes"]) - set(nodes)))
    assert client.post(f"{base}/nodes/{union}/steps", json={"op": "formula", "params": {"name": "toneladas", "expr": "round(kilos / 1000, 3)"}}).status_code == 200
    assert client.post(f"{base}/nodes/{union}/steps", json={"op": "filter", "params": {"where": {"sql": "kilos IS NOT NULL AND cultivo <> 'trigo'"}}}).status_code == 200
    seen = set(_state(client, cid)["recipe"]["nodes"])
    joined = client.post(f"{base}/nodes", json={"kind": "join", "inputs": [union, plots], "params": {"on": [{"left": "parcela", "right": "parcela"}], "how": "left", "match": "loose"}})
    assert joined.status_code == 200, joined.text[:300]
    join = next(iter(set(_state(client, cid)["recipe"]["nodes"]) - seen))
    seen = set(_state(client, cid)["recipe"]["nodes"])
    grouped = client.post(f"{base}/nodes", json={"kind": "group", "inputs": [join], "params": {"by": [{"col": "cultivo"}], "aggs": [{"agg": "count"}, {"agg": "sum", "col": "kilos"}, {"agg": "max", "col": "hectareas"}]}})
    assert grouped.status_code == 200, grouped.text[:300]
    group = next(iter(set(_state(client, cid)["recipe"]["nodes"]) - seen))
    seen = set(_state(client, cid)["recipe"]["nodes"])
    priced = client.post(f"{base}/nodes", json={"kind": "lookup", "inputs": [group, prices], "params": {"cols": ["cultivo"], "key": "cultivo", "value": "precio", "match": "exact"}})
    assert priced.status_code == 200, priced.text[:300]
    last = next(iter(set(_state(client, cid)["recipe"]["nodes"]) - seen))

    text = client.get(f"{base}/nodes/{last}/script.py").text
    assert "import duckdb" not in text and "sql(" not in text and "def read_cells(" in text, text[:2000]
    for name, content in FILES:
        (tmp_path / name).write_bytes(content)
    (tmp_path / "script.py").write_text(text, encoding="utf-8")
    done = subprocess.run([sys.executable, "-I", "-c", WITHOUT_DUCKDB], cwd=tmp_path, capture_output=True, text=True, timeout=300,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})  # fmt: skip
    assert done.returncode == 0, done.stderr[-2500:]
    case = cases.get(cid)
    for nid in (last,):
        columns = engine.columns(case, nid)
        listed = ", ".join(qi(column["name"]) for column in columns)
        expected = cells(case.query(f"SELECT {listed} FROM {engine.ensure(case, nid)} ORDER BY {ORD}")[1])
        got = cells(duckdb.connect().execute(f"SELECT * FROM read_parquet('{tmp_path / 'out.parquet'}')").fetchall())
        assert got == expected
        assert pq.read_table(tmp_path / "out.parquet").column_names == [column["name"] for column in columns]
