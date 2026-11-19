"""The code of a Metric view (SPEC 45.4): in Map its pandas (a pd.Series of the metrics) and its SQL (one SELECT of the
aggregates FROM input), read only; script.py and script.sql end on it when asked for that node (?at=<its step id>).

Made-up sensor readings with Greek column names (negative decimals, blanks, a zone written with spaces). The scripts
run on their own - script.py in a Python where `import duckdb` fails, script.sql in a fresh DuckDB - and must give
the values the app's route gives."""

from __future__ import annotations

import math
import subprocess
import sys

import duckdb
import pyarrow.parquet as pq
import pytest

HEAD = ["αισθητήρας", "θερμοκρασία", "υγρασία", "ημέρα", "ζώνη"]
ROWS = [
    ["S-1", "-3.5", "81", "2026-01-05", "βόρεια"],
    ["S-2", "12.25", "40", "2026-01-06", "νότια"],
    ["S-1", "", "77", "2026-01-07", "βόρεια"],
    ["S-3", "7", "", "2026-01-09", "  "],
    ["S-2", "15.5", "35", "2026-01-12", "νότια"],
    ["S-4", "-1", "90", "", "ανατολικά"],
    ["S-1", "4.75", "70", "2026-01-15", "βόρεια"],
]
CSV = ("\n".join(",".join(row) for row in [HEAD, *ROWS]) + "\n").encode()
METRICS = [
    {"agg": "count"},
    {"agg": "sum", "col": "υγρασία"},
    {"agg": "avg", "col": "θερμοκρασία", "where": "ζώνη = 'βόρεια'", "name": "north_mean"},
    {"agg": "count_distinct", "col": "ζώνη"},
    {"agg": "count", "col": "ζώνη"},
    {"agg": "min", "col": "θερμοκρασία"},
    {"agg": "max", "col": "ημέρα"},
    {"agg": "median", "col": "υγρασία"},
    {"agg": "p90", "col": "θερμοκρασία"},
    {"agg": "pct", "col": "υγρασία", "p": 30},
    {"agg": "stddev", "col": "θερμοκρασία"},
    {"agg": "first", "col": "ημέρα"},
    {"agg": "last", "col": "θερμοκρασία"},
    {"agg": "mode", "col": "αισθητήρας"},
    {"agg": "wavg", "col": "θερμοκρασία", "weight": "υγρασία"},
    {"agg": "at_max", "col": "αισθητήρας", "by": "θερμοκρασία"},
    {"agg": "slope", "col": "θερμοκρασία", "with": "υγρασία"},
    {"formula": "sum(υγρασία) / count(DISTINCT αισθητήρας)", "name": "per_sensor"},
    {"formula": "count(*) FILTER (WHERE θερμοκρασία < 0) * 100 / count(*)", "name": "below_zero_pct"},
    {"formula": "max(ημέρα) - min(ημέρα)", "name": "span_days"},
]


@pytest.fixture
def readings(client):
    cid = client.post("/api/cases", json={"name": "Αισθητήρες"}).json()["case"]["id"]
    nid = client.post(f"/api/cases/{cid}/files", files={"files": ("readings.csv", CSV, "text/csv")}).json()["added"][0]
    client.get(f"/api/cases/{cid}/state?wait=1")
    made = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "view", "params": {"type": "metric", "spec": {"metrics": METRICS}}})
    assert made.status_code == 200, made.text[:400]
    sid = made.json()["step_id"]
    later = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "filter", "params": {"where": {"col": "αισθητήρας", "op": "=", "value": "S-1"}}})
    assert later.status_code == 200  # a step after the view: the metrics stay those of the rows that flow into it
    values = client.post(f"/api/cases/{cid}/nodes/{nid}/metric", json={"spec": {"metrics": METRICS}, "at": sid}).json()
    assert all(metric["error"] is None for metric in values["metrics"]), values
    return cid, nid, sid, {metric["name"]: metric["value"] for metric in values["metrics"]}


def _close(got, want) -> bool:
    if want is None or got is None:
        return got is None and want is None
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        return math.isclose(float(got), float(want), rel_tol=1e-9, abs_tol=1e-9)
    return str(got)[:10] == str(want)[:10] if hasattr(got, "isoformat") or "-" in str(want) else got == want


def _cell(client, cid: str, nid: str, sid: str, lang: str) -> dict:
    code = client.get(f"/api/cases/{cid}/nodes/{nid}/code?lang={lang}")
    assert code.status_code == 200, code.text[:300]
    return next(entry for entry in code.json()["steps"] if entry["id"] == sid)


def test_map_shows_the_metric_view_as_pandas_and_as_sql_read_only(client, readings):
    cid, nid, sid, values = readings
    pandas = _cell(client, cid, nid, sid, "pandas")
    assert pandas["how"] == "view" and pandas["error"] is None and pandas["edited"] is False and pandas["label"] == "Metric"
    text = pandas["code"]
    assert text.startswith("def node(df):") and "return pd.Series({" in text and "sql(" not in text and "duckdb" not in text
    for name in values:
        assert f'"{name}":' in text, name
    assert '"count": len(df),' in text and 'df["υγρασία"].sum(),' in text
    sql = _cell(client, cid, nid, sid, "sql")
    assert sql["how"] == "view" and sql["error"] is None
    assert "SELECT" in sql["code"] and "FROM (SELECT *, row_number() OVER () AS row_no FROM input)" in sql["code"]
    assert "__ord" not in sql["code"] and "__rid" not in sql["code"]
    assert 'sum(υγρασία) / count(DISTINCT αισθητήρας) AS "per_sensor"' in sql["code"]
    refused = client.put(f"/api/cases/{cid}/nodes/{nid}/steps/{sid}/code", json={"code": "def node(df):\n    return df\n", "lang": "pandas"})
    assert refused.status_code == 400  # a view has no code to change


def test_the_sql_cell_gives_the_routes_values(client, readings):
    cid, nid, sid, values = readings
    sql = _cell(client, cid, nid, sid, "sql")["code"]
    db = duckdb.connect()
    db.execute("SET ieee_floating_point_ops = false")
    db.execute(f"CREATE TABLE input AS SELECT * FROM read_csv('{_written(CSV)}', header = true, types = "
               "{'θερμοκρασία': 'DOUBLE', 'υγρασία': 'BIGINT', 'ημέρα': 'DATE'})")
    names = [row[0] for row in db.execute(f"DESCRIBE {sql}").fetchall()]
    row = db.execute(sql).fetchone()
    assert names == list(values)
    for name, got in zip(names, row):
        assert _close(got, values[name]), (name, got, values[name])


def _written(content: bytes) -> str:
    import tempfile

    handle = tempfile.NamedTemporaryFile("wb", suffix=".csv", delete=False)
    handle.write(content)
    handle.close()
    return handle.name


WITHOUT_DUCKDB = "import runpy, sys\nsys.modules['duckdb'] = None\nsys.argv = ['script.py', 'out.parquet']\nrunpy.run_path('script.py', run_name='__main__')\n"


def test_script_py_asked_for_the_view_ends_on_its_metrics_and_runs_without_duckdb(client, readings, tmp_path):
    cid, nid, sid, values = readings
    whole = client.get(f"/api/cases/{cid}/nodes/{nid}/script.py").text
    text = client.get(f"/api/cases/{cid}/nodes/{nid}/script.py?at={sid}").text
    assert "metrics = node(" in text and "metrics = node(" not in whole and text.count("def node(df):") > whole.count("def node(df):")
    (tmp_path / "readings.csv").write_bytes(CSV)
    (tmp_path / "script.py").write_text(text, encoding="utf-8")
    done = subprocess.run([sys.executable, "-I", "-c", WITHOUT_DUCKDB], cwd=tmp_path, capture_output=True, text=True, timeout=300,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})  # fmt: skip
    assert done.returncode == 0, done.stderr[-2500:]
    for name in values:
        assert name in done.stdout
    row = pq.read_table(tmp_path / "out.parquet").to_pylist()[0]
    assert list(row) == list(values)
    for name, want in values.items():
        assert _close(row[name], want), (name, row[name], want)


def test_script_sql_asked_for_the_view_ends_on_its_select(client, readings, tmp_path):
    cid, nid, sid, values = readings
    text = client.get(f"/api/cases/{cid}/nodes/{nid}/script.sql?at={sid}&format=sql").text
    assert text.rstrip().endswith(";") and "per_sensor" in text and "__ord" not in text
    (tmp_path / "readings.csv").write_bytes(CSV)
    db = duckdb.connect()
    found = None
    import os

    here = os.getcwd()
    os.chdir(tmp_path)
    try:
        for statement in db.extract_statements(text):
            found = db.execute(statement)
        row = found.fetchone()
        names = [column[0] for column in found.description]
    finally:
        os.chdir(here)
    assert names == list(values)
    for name, got in zip(names, row):
        assert _close(got, values[name]), (name, got, values[name])


def test_a_script_asked_for_another_node_is_refused(client, readings):
    cid, nid, sid, _ = readings
    steps = client.get(f"/api/cases/{cid}/state").json()["recipe"]["nodes"][nid]["steps"]
    other = next(step["id"] for step in steps if step["op"] == "filter")
    for path in ("script.py", "script.sql"):
        assert client.get(f"/api/cases/{cid}/nodes/{nid}/{path}?at={other}").status_code == 400
        assert client.get(f"/api/cases/{cid}/nodes/{nid}/{path}?at=nothing").status_code == 404


def test_a_metric_that_cannot_be_worked_out_is_a_comment_and_the_rest_still_runs(client, readings):
    cid, nid, sid, _ = readings
    spec = {"metrics": [{"agg": "count"}, {"agg": "sum", "col": "gone"}, {"formula": "υγρασία + 1", "name": "single"}]}
    assert client.patch(f"/api/cases/{cid}/nodes/{nid}/steps/{sid}", json={"params": {"type": "metric", "spec": spec}}).status_code == 200
    pandas = _cell(client, cid, nid, sid, "pandas")["code"]
    sql = _cell(client, cid, nid, sid, "sql")["code"]
    for text, mark in ((pandas, "#"), (sql, "--")):
        assert f'{mark} sum_gone: The column "gone" no longer exists' in text
        assert f"{mark} single: The formula does not work:" in text
        assert "gone" not in text.split(f"{mark} single")[1]
    assert '"count": len(df),' in pandas and 'count(*) AS "count"' in sql


def test_a_formula_with_no_pandas_form_says_so_in_the_pandas_cell_only(client, readings):
    cid, nid, sid, _ = readings
    spec = {"metrics": [{"agg": "count"}, {"formula": "string_agg(ζώνη, '/')", "name": "zones"}]}
    assert client.patch(f"/api/cases/{cid}/nodes/{nid}/steps/{sid}", json={"params": {"type": "metric", "spec": spec}}).status_code == 200
    pandas = _cell(client, cid, nid, sid, "pandas")
    assert pandas["how"] == "none" and "zones: string_agg() has no pandas form" in pandas["error"]
    assert "raise NotImplementedError(" in pandas["code"]
    sql = _cell(client, cid, nid, sid, "sql")
    assert sql["how"] == "view" and "string_agg(ζώνη, '/') AS \"zones\"" in sql["code"]
