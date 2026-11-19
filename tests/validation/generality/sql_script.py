"""script.sql against the app's export, for one generality dataset (agent sqlmode, SPEC 35).

The dataset's files are dropped into a new EDA through the HTTP API; on its main table a few steps are
added that name no column (columns are picked by the family the app reports: `pipeline.pick`), and a
Group by table is made from it. Then, for the main table and the group table, script.sql is downloaded,
run with the duckdb package in a folder that holds the dataset's files (and, where the route answers a
.zip, the Parquet copies in it), and its rows are written the way the app's CSV export
writes them and compared with the export, byte for byte.

    run(name, folder) -> {"tables": [{"name", "same", "detail", "reads", "exports"}...]}
"""

from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path
from typing import Any

import duckdb



def _csv_of(con: duckdb.DuckDBPyConnection, select: str, columns: list[dict], path: Path) -> bytes:
    """The rows of `select` as the app's CSV export writes them (exports._write_csv), without the header."""
    from app.exports import _value
    from app.sqlutil import qi

    items = ", ".join(f"{_value(column)} AS {qi(column['name'])}" for column in columns)
    if len(columns) == 1:
        items = f"coalesce(CAST({_value(columns[0])} AS VARCHAR), '') AS {qi(columns[0]['name'])}"
    con.execute(f"COPY (SELECT {items} FROM ({select})) TO '{path}' (FORMAT csv, HEADER false, DELIMITER ',', QUOTE '\"', ESCAPE '\"', NULLSTR '')")
    return path.read_bytes()


def run_script(text: str, folder: Path, columns: list[dict]) -> bytes:
    """Run script.sql in `folder` with a fresh DuckDB (2 threads, 2 GB) and give its rows as the export writes them."""
    import os

    here = os.getcwd()
    os.chdir(folder)
    try:
        con = duckdb.connect(config={"threads": 2, "memory_limit": "2GB", "autoinstall_known_extensions": False, "autoload_known_extensions": False})
        statements = [piece for piece in con.extract_statements(text)]
        for statement in statements[:-1]:
            con.execute(statement.query)
        last = statements[-1].query.strip().rstrip(";")
        return _csv_of(con, last, columns, folder / "__script_rows.csv")
    finally:
        os.chdir(here)


def run(name: str, folder: Path) -> dict:
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app
    from tests.validation.generality.datasets import build
    from tests.validation.generality.pipeline import Api, pick

    settings.DATA_DIR = folder / "data"
    ds = build(name)
    client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
    cid = client.post("/api/cases", json={"name": f"SQL script {name}"}).json()["case"]["id"]
    api = Api(client, cid)
    body = api.drop(ds.files)
    api.state(True)
    added = list(body["added"])
    if not added:
        return {"tables": [], "detail": "nothing was imported"}
    main = added[min(ds.main, len(added) - 1)]
    columns, rows = api.rows(main)
    picked = pick(columns, rows)
    made = [main]
    first = picked["first"]
    if first:
        api.step(main, "filter", {"where": {"col": first, "op": "is_blank"}, "mode": "remove"})
    if picked["num"]:
        api.step(main, "formula", {"name": "sql_check_twice", "expr": f'"{picked["num"]}" * 2'})
    if first:
        api.step(main, "sort", {"by": [{"col": first, "dir": "desc"}]})
    if picked["cat"]:
        aggs = [{"agg": "count"}] + ([{"agg": "sum", "col": picked["num"]}] if picked["num"] else [])
        nid, _ = api.node("group", [main], {"by": [{"col": picked["cat"]}], "aggs": aggs})
        made.append(nid)
    work = folder / "run"
    work.mkdir(exist_ok=True)
    for file, content in ds.files:
        (work / file).write_bytes(content)
    answers = []
    for nid in made:
        state = api.state(True)
        table = state["recipe"]["nodes"][nid]["name"]
        shown = state["nodes"][nid]["columns"]
        response = client.get(f"/api/cases/{cid}/nodes/{nid}/script.sql")
        assert response.status_code == 200, response.text[:300]
        exports: list[str] = []
        if response.headers["content-type"].startswith("application/zip"):  # with the Parquet copies of what DuckDB cannot read offline (agent sqlclean)
            with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
                text = bundle.read("script.sql").decode("utf-8")
                for member in bundle.namelist():
                    if member.endswith(".parquet"):
                        exports.append(member)
                        (work / member).write_bytes(bundle.read(member))
        else:
            text = response.text
        assert "__" not in "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("--")), text[:2000]  # no hidden name
        exported = client.get(f"/api/cases/{cid}/nodes/{nid}/export", params={"format": "csv"}).content
        expected = exported.split(b"\n", 1)[1] if b"\n" in exported else b""
        try:
            got = run_script(text, work, shown)
            same, detail = got == expected, ""
            if not same:
                one, two = io.BytesIO(expected).read().split(b"\n"), got.split(b"\n")
                place = next((i for i, (a, b) in enumerate(zip(one, two)) if a != b), min(len(one), len(two)))
                detail = f"{len(one)} lines exported, {len(two)} from the script; first difference at line {place + 1}: {one[place:place + 1]!r} / {two[place:place + 1]!r}"
        except duckdb.Error as exc:
            same, detail = False, f"the script did not run: {' '.join(str(exc).split())[:400]}"
        answers.append({"name": table, "same": same, "detail": detail, "exports": exports, "script": text})
    return {"tables": answers}
