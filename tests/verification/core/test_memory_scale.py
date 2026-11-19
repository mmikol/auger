"""Memory at scale (agent memory, 2026-11-18; app/memory.py, docs/SETTINGS.md "Memory").

- Tables DuckDB holds in memory only are written into db.duckdb once they pass AUGER_UNWRITTEN_MB (`relieve`).
- A batch handed between DuckDB and Python holds at most AUGER_BATCH_CELLS cells (`batch_rows`).
- A code run of a step (pandas and SQL) reads its first rows without copying the answer (G10), in the code's order.
- Stats and the Describe table read a wide table a part of AUGER_PROFILE_COLUMNS columns at a time (B16).
- Counts that were count(*) FILTER (...) per column or pair are count(CASE ...): the same numbers, without memory
  that grew with the square of the columns (a correlation matrix of 30 columns held 7 GB).

Every expected number is worked out again here in plain Python from the rows the test made. The datasets are made in
code with names and values of several scripts (Greek, Korean, Japanese, Hindi), none from another test.
"""

from __future__ import annotations

import json
import math
import os
import random
import subprocess
import sys
from pathlib import Path

import duckdb
import pytest

from app import cases, memory, setting_names
from app.config import limits

ROOT = Path(__file__).resolve().parents[3]


def _csv(header: list[str], rows: list[list]) -> bytes:
    lines = [",".join(header)] + [",".join("" if value is None else str(value) for value in row) for row in rows]
    return ("\n".join(lines) + "\n").encode()


def _upload(client, name: str, data: bytes) -> tuple[str, str]:
    cid = client.post("/api/cases", json={"name": "memory"}).json()["case"]["id"]
    answer = client.post(f"/api/cases/{cid}/files", files={"files": (name, data, "text/csv")})
    assert answer.status_code == 200, answer.text[:300]
    added = answer.json()["added"]
    assert added, answer.json().get("failed")
    return cid, added[0]


def _step(client, cid: str, nid: str, op: str, params: dict) -> str:
    answer = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": op, "params": params})
    assert answer.status_code == 200, answer.text[:300]
    return answer.json()["step_id"]


def _all_rows(client, cid: str, nid: str) -> tuple[list[dict], list[list]]:
    page = client.get(f"/api/cases/{cid}/nodes/{nid}/rows?limit=1000").json()
    return page["columns"], page["rows"]


# ---------------------------------------------------------------- relieve and batch_rows


def _wide_table(cur: duckdb.DuckDBPyConnection, name: str, columns: int, rows: int) -> None:
    listed = ", ".join(f"(i * {j}) % 97 AS \"στήλη_{j:03d}\"" for j in range(columns))
    cur.execute(f"CREATE OR REPLACE TABLE {name} AS SELECT {listed} FROM range({rows}) r(i)")


def test_relieve_writes_tables_held_in_memory_once_they_pass_the_setting(case, monkeypatch):
    with case.db() as cur:
        _wide_table(cur, "x.memory_probe", 400, 20)
        held = memory.unwritten_mb(cur)
        assert held > 2, held  # 400 columns of a table just made: DuckDB keeps a block of each in memory
        monkeypatch.setattr(limits, "UNWRITTEN_MB", int(held) + 100)
        assert memory.relieve(cur) is False
        assert memory.unwritten_mb(cur) == pytest.approx(held, rel=0.01)
        monkeypatch.setattr(limits, "UNWRITTEN_MB", 1)
        assert memory.relieve(cur) is True
        assert memory.unwritten_mb(cur) < 1
        assert cur.execute('SELECT sum("στήλη_005") FROM x.memory_probe').fetchone()[0] == sum((i * 5) % 97 for i in range(20))


def test_relieve_leaves_a_database_in_memory_and_an_open_transaction_alone(case, monkeypatch):
    monkeypatch.setattr(limits, "UNWRITTEN_MB", 1)
    alone = duckdb.connect()
    _wide_table(alone, "t", 300, 10)
    assert memory.unwritten_mb(alone) > 1
    assert memory.relieve(alone) is False  # nothing to write to
    alone.close()
    with case.db() as cur:
        _wide_table(cur, "x.memory_probe", 300, 10)
        other = case.cursor()
        other.execute("BEGIN")
        other.execute("CREATE TABLE x.memory_open (k INTEGER)")
        assert memory.relieve(cur) is False  # DuckDB refuses a checkpoint now: left for the next table, no error
        other.execute("COMMIT")
        other.close()
        assert memory.relieve(cur) is True


def test_a_batch_holds_at_most_the_cells_of_the_setting(monkeypatch):
    monkeypatch.setattr(limits, "BATCH_CELLS", 1000)
    assert memory.batch_rows(3) == 333
    assert memory.batch_rows(1000) == 1
    assert memory.batch_rows(5000) == 1  # wider than the setting: a row at a time, never none
    assert memory.batch_rows(0) == 1000


def test_a_table_the_engine_builds_is_written_once_tables_in_memory_pass_the_setting(client, monkeypatch):
    header = [f"열{j:04d}" for j in range(300)]
    rows = [[(i * 7 + j) % 50 for j in range(300)] for i in range(15)]
    cid, nid = _upload(client, "넓은.csv", _csv(header, rows))
    case = cases.get(cid)
    monkeypatch.setattr(limits, "UNWRITTEN_MB", 100_000)
    branch = client.post(f"/api/cases/{cid}/nodes", json={"kind": "branch", "inputs": [nid], "params": {}}).json()["id"]
    _step(client, cid, branch, "filter", {"where": {"col": header[3], "op": ">", "value": 20}, "mode": "keep"})
    with case.db() as cur:
        before = memory.unwritten_mb(cur)
    assert before > 1, before
    monkeypatch.setattr(limits, "UNWRITTEN_MB", 1)
    _step(client, cid, branch, "filter", {"where": {"col": header[4], "op": "<", "value": 40}, "mode": "keep"})
    with case.db() as cur:
        after = memory.unwritten_mb(cur)
    assert after < min(before / 2, 5), (before, after)  # the build wrote the tables held in memory; small notes after it may remain
    _, got = _all_rows(client, cid, branch)
    want = [row for row in rows if row[3] > 20 and row[4] < 40]
    assert [r[1:] for r in got] == want


# ---------------------------------------------------------------- code runs (G10)


def test_a_sql_run_gives_the_first_rows_in_the_querys_order_and_the_whole_count(client):
    header = ["नाम", "मात्रा"]
    rows = [[f"वस्तु{i}", (i * 37) % 101] for i in range(60)]
    cid, nid = _upload(client, "सूची.csv", _csv(header, rows))
    code = 'SELECT * FROM input WHERE "मात्रा" > 10 ORDER BY "मात्रा" DESC, "नाम"'
    run = client.post(f"/api/cases/{cid}/nodes/{nid}/code/run", json={"code": code, "lang": "sql", "limit": 7}).json()
    assert run["ok"], run
    kept = sorted((row for row in rows if row[1] > 10), key=lambda row: (-row[1], row[0]))
    assert run["total"] == len(kept)
    assert [r[1:] for r in run["rows"]] == kept[:7]


def test_a_pandas_run_gives_the_rows_in_the_codes_order_also_with_a_column_called_rowid(client):
    header = ["名前", "数"]
    rows = [[f"品{i:02d}", (i * 13) % 29] for i in range(40)]
    cid, nid = _upload(client, "表.csv", _csv(header, rows))
    for extra in ("", '    df["rowid"] = df["数"] * 2\n'):
        code = f'def node(df):\n    df = df.sort_values(["数", "名前"], ascending=[False, True])\n{extra}    return df\n'
        run = client.post(f"/api/cases/{cid}/nodes/{nid}/code/run", json={"code": code, "lang": "pandas", "limit": 9}).json()
        assert run["ok"], run
        want = sorted(rows, key=lambda row: (-row[1], row[0]))[:9]
        if extra:
            want = [[*row, row[1] * 2] for row in want]
        assert run["total"] == len(rows)
        assert [r[1:] for r in run["rows"]] == want


_WIDE_CHILD = r"""
import json, os, resource, sys
from pathlib import Path
from fastapi.testclient import TestClient
from app.config import settings
settings.DATA_DIR = Path(sys.argv[1])
from app import cases
from app.main import app
names = [f"Δ{j:04d}" for j in range(int(sys.argv[2]))]
rows = int(sys.argv[3])
cells = [[(i * 31 + j * 7) % 1000 if j % 2 == 0 else f"λέξη{(i + j) % 5}" for j in range(len(names))] for i in range(rows)]
text = ",".join(names) + "\n" + "\n".join(",".join(map(str, row)) for row in cells) + "\n"
client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
cid = client.post("/api/cases", json={"name": "wide"}).json()["case"]["id"]
nid = client.post(f"/api/cases/{cid}/files", files={"files": ("wide.csv", text.encode(), "text/csv")}).json()["added"][0]
branch = client.post(f"/api/cases/{cid}/nodes", json={"kind": "branch", "inputs": [nid], "params": {}}).json()["id"]
sid = client.post(f"/api/cases/{cid}/nodes/{branch}/steps", json={"op": "filter", "params": {"where": {"col": names[2], "op": ">", "value": 400}, "mode": "keep"}}).json()["step_id"]
out = {"want": [[r[0], r[1], r[2]] for r in cells if r[2] > 400]}
for lang in ("pandas", "sql"):
    code = client.get(f"/api/cases/{cid}/nodes/{branch}/steps/{sid}/code?lang={lang}").json()["code"]
    run = client.post(f"/api/cases/{cid}/nodes/{branch}/code/run", json={"code": code, "step_id": sid, "lang": lang, "limit": 500}).json()
    out[lang] = {"ok": run.get("ok"), "error": run.get("error"), "total": run.get("total"), "first": [r[1:4] for r in run.get("rows") or []]}
cases.close_all()
scale = 1 if sys.platform == "darwin" else 1024
out["peak_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 1e6
print(json.dumps(out))
"""


def _child(code: str, args: list[str], env_extra: dict, timeout: int = 600) -> dict:
    env = {key: value for key, value in os.environ.items() if not key.startswith((setting_names.PREFIX, setting_names.OLD_PREFIX))}
    env.update({"AUGER_THREADS": "2", **env_extra})
    done = subprocess.run([sys.executable, "-c", code, *args], cwd=ROOT, env=env, capture_output=True, text=True, timeout=timeout)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_a_code_run_on_a_table_of_1500_columns_works_within_a_small_memory_setting(tmp_path):
    """Before: the run copied every column of its answer and sorted it whole; at 1,500 columns that took more than this
    setting holds (G10). The rows come back as the filter leaves them."""
    got = _child(_WIDE_CHILD, [str(tmp_path / "data"), "1500", "30"], {"AUGER_MEMORY": "700MB", "AUGER_FILE_COLUMNS": "2000"})
    for lang in ("pandas", "sql"):
        assert got[lang]["ok"], (lang, got[lang]["error"])
        assert got[lang]["total"] == len(got["want"])
        assert got[lang]["first"] == got["want"], lang


# ---------------------------------------------------------------- Stats and Describe of wide tables (B16)


def test_stats_of_a_table_of_1100_columns_lists_every_column_with_its_numbers(client):
    names = [f"列{j:04d}" for j in range(1100)]
    rng = random.Random(5)
    rows = [[rng.randint(-50, 500) if j % 3 else rng.choice(["春", "夏", "秋", None]) for j in range(1100)] for _ in range(25)]
    cid, nid = _upload(client, "広い.csv", _csv(names, rows))
    answer = client.post(f"/api/cases/{cid}/nodes/{nid}/stats", json={"columns": None})
    assert answer.status_code == 200, answer.text[:300]
    got = answer.json()
    shown = [column["name"] for column in got["columns"]]
    assert [row[0] for row in got["rows"]] == names  # one row per column, in the table's order, named by it
    for j in (1, 502, 998, 1099):  # number columns (every third one holds words)
        row = dict(zip(shown, got["rows"][j][1:]))
        values = [r[j] for r in rows if r[j] is not None]
        assert row["filled"] == len(values) and row["blank"] == len(rows) - len(values)
        assert row["different values"] == len(set(values))
        assert row["lowest"] == str(min(values)) and row["highest"] == str(max(values))
        assert math.isclose(row["average"], sum(values) / len(values), rel_tol=1e-12)
    text = dict(zip(shown, got["rows"][0][1:]))
    seasons = [r[0] for r in rows if r[0] is not None]
    assert text["filled"] == len(seasons) and text["different values"] == len(set(seasons))
    top = max(sorted(set(seasons)), key=seasons.count)  # the most common, the smallest of a tie
    assert text["most common"] == top


def test_a_describe_table_of_more_columns_than_one_part_is_the_parts_in_order(client):
    width = limits.PROFILE_COLUMNS * 2 + 7
    names = [f"स्तंभ{j}" for j in range(width)]
    rows = [[(i * (j + 3)) % 17 for j in range(width)] for i in range(12)]
    cid, nid = _upload(client, "वर्णन.csv", _csv(names, rows))
    made = client.post(f"/api/cases/{cid}/nodes", json={"kind": "describe", "inputs": [nid], "params": {"columns": None}})
    assert made.status_code == 200, made.text[:300]
    did = made.json()["id"]
    columns, got = _all_rows(client, cid, did)
    shown = [column["name"] for column in columns]
    assert [row[1] for row in got] == names
    for j in (0, limits.PROFILE_COLUMNS - 1, limits.PROFILE_COLUMNS, width - 1):
        row = dict(zip(shown, got[j][1:]))
        values = [r[j] for r in rows]
        assert row["filled"] == len(values) and row["different values"] == len(set(values))
        assert row["lowest"] == str(min(values)) and row["highest"] == str(max(values))
        assert math.isclose(row["average"], sum(values) / len(values), rel_tol=1e-12)


# ---------------------------------------------------------------- counts that were FILTER aggregates


def test_a_correlation_matrix_counts_the_rows_where_both_columns_are_filled(client):
    rng = random.Random(9)
    names = ["ἄλφα", "βῆτα", "γάμμα", "δέλτα"]
    rows = [[None if rng.random() < 0.2 else round(rng.uniform(-10, 10), 2) for _ in names] for _ in range(80)]
    cid, nid = _upload(client, "σχέσεις.csv", _csv(names, rows))
    made = client.post(f"/api/cases/{cid}/nodes", json={"kind": "relate", "inputs": [nid], "params": {"columns": None}})
    assert made.status_code == 200, made.text[:300]
    columns, got = _all_rows(client, cid, made.json()["id"])
    shown = [column["name"] for column in columns]
    found = {(row["column a"], row["column b"]): row for row in (dict(zip(shown, r[1:])) for r in got)}
    assert len(found) == 6
    for a in range(4):
        for b in range(a + 1, 4):
            pairs = [(r[a], r[b]) for r in rows if r[a] is not None and r[b] is not None]
            xs, ys = zip(*pairs)
            mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
            r = sum((x - mx) * (y - my) for x, y in pairs) / math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
            row = found[(names[a], names[b])]
            assert row["rows"] == len(pairs)
            assert math.isclose(row["strength"], r, rel_tol=1e-9, abs_tol=1e-12)


_COUNTS_CHILD = r"""
import json, resource, sys
from pathlib import Path
from fastapi.testclient import TestClient
from app.config import settings
settings.DATA_DIR = Path(sys.argv[1])
from app import cases
from app.main import app
width, rows = int(sys.argv[2]), int(sys.argv[3])
names = [f"x{j}" for j in range(width)]
text = ",".join(names) + "\n" + "\n".join(",".join(str((i * (j + 1)) % 89) for j in range(width)) for i in range(rows)) + "\n"
client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
cid = client.post("/api/cases", json={"name": "counts"}).json()["case"]["id"]
nid = client.post(f"/api/cases/{cid}/files", files={"files": ("n.csv", text.encode(), "text/csv")}).json()["added"][0]
relate = client.post(f"/api/cases/{cid}/nodes", json={"kind": "relate", "inputs": [nid], "params": {"columns": names[:30]}})
pivot = client.post(f"/api/cases/{cid}/nodes", json={"kind": "pivot", "inputs": [nid], "params": {
    "rows": [{"col": names[0]}], "columns": {"col": names[1]}, "value": {"agg": "sum", "col": names[2]}}})
short = client.post(f"/api/cases/{cid}/nodes", json={"kind": "branch", "inputs": [nid], "params": {}}).json()["id"]
client.post(f"/api/cases/{cid}/nodes/{short}/steps", json={"op": "top_rows", "params": {"order": [{"col": names[0], "dir": "asc"}], "n": 200}})
turned = client.post(f"/api/cases/{cid}/nodes", json={"kind": "transpose", "inputs": [short], "params": {}})
preview = client.post(f"/api/cases/{cid}/nodes/{nid}/steps/preview", json={"op": "set_types", "params": {"columns": {name: "text" for name in names}}})
effects = client.get(f"/api/cases/{cid}/nodes/{nid}/steps/effects")
cases.close_all()
scale = 1 if sys.platform == "darwin" else 1024
print(json.dumps({"relate": relate.status_code, "pivot": pivot.status_code, "transpose": turned.status_code,
                  "pivot_text": pivot.text[:300], "preview": preview.status_code, "effects": effects.status_code,
                  "peak_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 1e6}))
"""


def test_counts_over_many_columns_hold_little_memory(tmp_path):
    """A correlation matrix of 30 columns (435 pairs), a Pivot whose columns are the 89 values of a column, a Transpose
    of 200 rows and a preview of a Cast type over 800 columns: before, DuckDB gave every aggregate's FILTER (...) a chunk
    of all of the query's inputs (7 GB for the matrix, 1.6 GB for the transpose, about 2 GB for the preview), outside
    AUGER_MEMORY. The bound leaves room for the import of 800 columns, Python, pandas and the app."""
    settings = {"AUGER_MEMORY": "1GB", "AUGER_FILE_COLUMNS": "1000", "AUGER_PIVOT_VALUES": "200"}  # as a person who raised them
    got = _child(_COUNTS_CHILD, [str(tmp_path / "data"), "800", "300"], settings)
    assert (got["relate"], got["pivot"], got["transpose"], got["effects"]) == (200, 200, 200, 200), got
    assert got["preview"] in (200, 400), got  # a preview may refuse a change that alters nothing; it must not take the memory
    assert got["peak_mb"] < 1500, got


# ---------------------------------------------------------------- the check of a script's reading code


def test_the_reading_check_compares_rows_place_by_place_a_part_of_the_columns_at_a_time(monkeypatch):
    from app import codegen

    monkeypatch.setattr(limits, "PROFILE_COLUMNS", 2)
    con = duckdb.connect()
    con.execute("CREATE TABLE ours AS SELECT * FROM (VALUES (1, 'α', 'x', 1.5, NULL), (2, 'β', 'y', 2.5, 'z')) t(__place, a, b, c, d)")
    names = ["a", "b", "c", "d"]
    same = "SELECT * FROM (VALUES (2, 'β', 'y', 2.5, 'z'), (1, 'α', 'x', 1.5, NULL)) t(__place, a, b, c, d)"  # order does not matter
    assert codegen._same_places(con, "ours", same, names) is True
    late = "SELECT * FROM (VALUES (1, 'α', 'x', 1.5, NULL), (2, 'β', 'y', 2.5, 'w')) t(__place, a, b, c, d)"  # the last part differs
    assert codegen._same_places(con, "ours", late, names) is False
    short = "SELECT * FROM (VALUES (1, 'α', 'x', 1.5, NULL)) t(__place, a, b, c, d)"
    assert codegen._same_places(con, "ours", short, names) is False
    moved = "SELECT * FROM (VALUES (1, 'β', 'y', 2.5, 'z'), (2, 'α', 'x', 1.5, NULL)) t(__place, a, b, c, d)"  # same rows, other places
    assert codegen._same_places(con, "ours", moved, names) is False
    con.execute("CREATE TABLE texts AS SELECT * FROM (VALUES (1, '7'), (2, 'a')) t(__place, a)")
    assert codegen._same_places(con, "texts", "SELECT * FROM (VALUES (1, 7), (2, 8)) t(__place, a)", ["a"]) is False  # 'a' and 8: not the same, no error
