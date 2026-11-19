"""Code and script.py within limits (clean-up wave, agent limits, 2026-11-18).

- Generated code that keeps its columns does not list them (`SELECT *`, `EXCLUDE`, `REPLACE`) and gives the
  engine's rows; its first comment says where it comes from ("From Filter: ...").
- The code length limit (AUGER_CODE_CHARS) holds only code the user typed, never the app's own code.
- script.py holds itself to a memory and thread budget (the app's settings, overridable when it runs) and
  stops itself beyond it; it reads Parquet, JSON, JSON lines and Numbers files itself.
- The check of a script's reading code runs on a sample; when it cannot run for memory it names the setting.
- A step made by a form that overflows gets no hint about typed SQL or another column.

The tables are made up here (a lab panel, a weather station, a library, a garden), none from the practice files.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import warnings
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from app import cases, codegen, nodes, pyrun, steps
from app.config import limits, settings
from app.errors import UserError
from tests.helpers import add_step, add_table, status
from tests.verification.code.test_code_kit import same, snapshot

LAB = [f"k{number:02d}" for number in range(1, 20)] + ["site"]  # 20 columns: 19 readings and the site
READINGS = [[str((row * 7 + col * 3) % 23) for col in range(19)] + [f"site {row % 3}"] for row in range(12)]
FRAMES = Path(__file__).resolve().parents[3] / "app" / "pyframes.py"


@pytest.fixture
def lab(case) -> str:
    return add_table(case, "lab", LAB, READINGS, types={name: "int" for name in LAB[:-1]})


def entry_of(case, nid: str, sid: str) -> dict:
    return codegen.step_code(case, nid, sid)


# ---------------------------------------------------------------- readable code


def test_a_filter_and_a_computed_column_on_twenty_columns_name_only_their_own_columns(case, lab):
    kept = add_step(case, lab, "filter", where={"col": "k03", "op": ">", "value": 10})
    made = add_step(case, lab, "formula", name="score", expr='"k01" * 2 + "k02"')
    upper = add_step(case, lab, "text", cols=["site"], fn="upper")
    for sid, own in ((kept, {"k03"}), (made, {"k01", "k02", "score"}), (upper, {"site"})):
        code = entry_of(case, lab, sid)["code"]
        assert {name for name in LAB + ["score"] if f'"{name}"' in code} == own, code
    filter_code = entry_of(case, lab, kept)["code"]
    assert filter_code == 'def node(df):\n    # From Filter: k03 > 10\n    return df[df["k03"].gt(10).fillna(False)]\n'  # SPEC 33: plain pandas
    assert "sql(" not in entry_of(case, lab, made)["code"] and 'df["k01"]' in entry_of(case, lab, made)["code"]
    assert 'df["site"] = df["site"].str.upper()' in entry_of(case, lab, upper)["code"]
    # the rows, worked out here from the readings
    want = [row for row in READINGS if int(row[2]) > 10]
    for sid in (kept, made, upper):
        ran = pyrun.dry_run(case, lab, entry_of(case, lab, sid)["code"], step_id=sid, limit=500)
        assert ran["ok"] and ran["total"] == len(want)
        same((ran_columns(ran), ran["rows"]), snapshot(case, lab, sid))
    final = pyrun.dry_run(case, lab, entry_of(case, lab, upper)["code"], step_id=upper)
    assert [row[1:] for row in final["rows"]] == [[int(v) for v in row[:19]] + [row[19].upper(), int(row[0]) * 2 + int(row[1])] for row in want]


def ran_columns(ran: dict) -> list[tuple[str, str]]:
    return [(column["name"], column["type"]) for column in ran["columns"]]


STAR = [{"name": name} for name in ("a", "b", "c")]


@pytest.mark.parametrize(
    "select, written",
    [
        ('SELECT "a", "b", "c", __rid, __ord FROM df WHERE "a" > 1', 'SELECT * FROM df WHERE "a" > 1'),
        ('SELECT "a", upper("b") AS "b", "c", __rid, __ord FROM df', 'SELECT * REPLACE (upper("b") AS "b") FROM df'),
        ('SELECT "a", "c", __rid, __ord FROM df', 'SELECT * EXCLUDE ("b") FROM df'),
        ('SELECT "a", "b", "c", "a" + "c" AS "d", __rid, __ord FROM df', 'SELECT *, "a" + "c" AS "d" FROM df'),
        ('SELECT "a", "b", "c", __rid, row_number() OVER (ORDER BY "a", __ord) AS __ord FROM df',
         'SELECT * REPLACE (row_number() OVER (ORDER BY "a", __ord) AS "__ord") FROM df'),
        ('SELECT "a", "b", "c", (\n"a" + 1\n) AS "e", __rid, __ord FROM df', 'SELECT *, ("a" + 1) AS "e" FROM df'),
        # left as they are: a new column in the middle, columns moved, DISTINCT, another spelling, no identity, nothing shorter
        ('SELECT "a", 1 AS "n", "b", "c", __rid, __ord FROM df', None),
        ('SELECT "b", "a", "c", __rid, __ord FROM df', None),
        ('SELECT DISTINCT "a", "b", "c", __rid, __ord FROM df', None),
        ('SELECT "a", upper("b") AS "B", "c", __rid, __ord FROM df', None),
        ('SELECT "a", "b", "c", __ord FROM df', None),
        ('SELECT 1 AS "a", 2 AS "b", 3 AS "c", __rid, __ord FROM df', None),
        ('SELECT "a", (\n"b" -- a note\n) AS "b", "c", __rid, __ord FROM df', 'SELECT * REPLACE ((\n"b" -- a note\n) AS "b") FROM df'),
    ],
)  # fmt: skip
def test_a_select_is_written_with_a_star_only_when_it_gives_the_same_table(select, written):
    got = codegen.starred(select, STAR)
    assert got == (written or select)
    if written is None:
        return
    con = duckdb.connect()
    con.execute("CREATE TABLE df AS SELECT * FROM (VALUES (1, 'x', 2.5, 'r1', 2), (3, 'y', NULL, 'r2', 1)) t(a, b, c, __rid, __ord)")

    def table(query: str) -> tuple[list[str], list[tuple]]:  # the visible columns in order, the rows by __ord with their identity
        shown = [name for name in con.sql(query).columns if name not in ("__rid", "__ord")]
        listed = ", ".join(f'"{name}"' for name in shown)
        return shown, con.sql(f"SELECT {listed}, __rid FROM ({query}) ORDER BY __ord").fetchall()

    assert table(got) == table(select)


def test_changed_code_keeps_its_origin_and_code_without_a_comment_is_python(case, lab):
    kept = add_step(case, lab, "filter", where={"col": "k03", "op": ">", "value": 10})
    generated = entry_of(case, lab, kept)["code"]
    codegen.edit_step(case, lab, kept, generated.replace(".gt(10)", ".gt(15)"))
    step = steps.get_step(nodes.get_node(case.recipe, lab), kept)
    assert steps.describe(step) == "Python: From Filter: k03 > 10"  # where it came from, not what it does now
    assert status(case, lab)["rows"] == sum(int(row[2]) > 15 for row in READINGS)
    assert steps.describe({"op": "python", "params": {"code": "def node(df):\n    return df.head(3)\n"}}) == "Python"


# ---------------------------------------------------------------- the code length limit


def test_the_apps_own_code_is_never_refused_for_its_length_and_typed_code_is(case, lab, monkeypatch, client):
    typed = add_step(case, lab, "set_types", columns={"site": "text"})  # a step whose code is long enough
    cast = case.recipe["nodes"][lab]["steps"][0]["id"]
    generated = entry_of(case, lab, cast)["code"]
    monkeypatch.setattr(pyrun, "CODE_MAX", len(generated) - 1)
    assert pyrun.dry_run(case, lab, generated, step_id=cast)["ok"]  # the app's own: tried out
    codegen.edit_step(case, lab, cast, generated)  # handed back as it is: nothing changes, nothing refused
    assert steps.get_step(nodes.get_node(case.recipe, lab), cast)["op"] == "set_types"
    longer = generated + "# my note\n"
    for call in (
        lambda: pyrun.dry_run(case, lab, longer, step_id=cast),
        lambda: codegen.edit_step(case, lab, cast, longer),
        lambda: add_step(case, lab, "python", code=longer),
    ):
        with pytest.raises(UserError) as caught:
            call()
        assert caught.value.message == f"The code has {len(longer):,} characters; code typed into one node may have {len(generated) - 1:,} characters (AUGER_CODE_CHARS)."
    cid = case.id
    answer = client.post(f"/api/cases/{cid}/nodes/{lab}/code/run", json={"code": generated, "step_id": cast})
    assert answer.status_code == 200 and answer.json()["ok"]
    assert client.post(f"/api/cases/{cid}/nodes/{lab}/code/run", json={"code": longer, "step_id": cast}).status_code == 400
    assert typed


def test_what_a_run_prints_is_cut_at_the_setting_and_says_so(case, lab, monkeypatch):
    monkeypatch.setattr(limits, "PY_PRINTED_LINES", 3)
    monkeypatch.setattr(limits, "PY_PRINTED_WIDTH", 12)
    ran = pyrun.dry_run(case, lab, "def node(df):\n    for n in range(5):\n        print('reading number', n)\n    return df\n")
    assert ran["printed"] == ["reading numb…", "reading numb…", "reading numb…", "[first 3 of 5 lines (AUGER_PY_PRINTED_LINES)]"]


# ---------------------------------------------------------------- script.py: memory and threads


def _script(client, cid: str, nid: str, folder: Path) -> Path:
    answer = client.get(f"/api/cases/{cid}/nodes/{nid}/script.py")
    assert answer.status_code == 200, answer.text[:300]
    path = folder / "script.py"
    path.write_text(answer.text, encoding="utf-8")
    return path


def _run(path: Path, *args: str, **env: str) -> subprocess.CompletedProcess:
    plain = {"PATH": os.environ.get("PATH", ""), "HOME": str(path.parent), **env}
    return subprocess.run([sys.executable, "-I", str(path), *args], cwd=path.parent, capture_output=True, text=True, timeout=300, env=plain)


def test_the_script_uses_the_apps_settings_and_takes_others_from_the_environment(client, tmp_path):
    cid = client.post("/api/cases", json={"name": "Station"}).json()["case"]["id"]
    rows = "day,rain_mm\n2026-04-01,3\n2026-04-02,0\n2026-04-03,11\n"
    nid = client.post(f"/api/cases/{cid}/files", files={"files": ("station.csv", rows.encode(), "text/csv")}).json()["added"][0]
    probe = "def node(df):\n    print('budget', duckdb.sql(\"SELECT current_setting('threads'), current_setting('memory_limit')\").fetchone())\n    return df\n"
    assert client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "python", "params": {"code": probe}}).status_code == 200
    path = _script(client, cid, nid, tmp_path)
    (tmp_path / "station.csv").write_text(rows, encoding="utf-8")
    text = path.read_text(encoding="utf-8")
    assert f"guard(os.environ.get('AUGER_PY_MB') or {settings.PY_MB}, os.environ.get('AUGER_THREADS') or {min(2, settings.THREADS)})" in text
    done = _run(path)
    assert done.returncode == 0, done.stderr[-500:]
    threads, memory = json.loads(done.stdout.split("budget ", 1)[1].split("\n", 1)[0].replace("(", "[").replace(")", "]").replace("'", '"'))
    assert threads == min(2, settings.THREADS) and _mib(memory) == pytest.approx(settings.PY_MB * 3 // 4 * 1e6 / 2**20, rel=0.05)  # DuckDB shows it rounded
    done = _run(path, AUGER_PY_MB="800", AUGER_THREADS="1")
    threads, memory = json.loads(done.stdout.split("budget ", 1)[1].split("\n", 1)[0].replace("(", "[").replace(")", "]").replace("'", '"'))
    assert done.returncode == 0 and threads == 1 and _mib(memory) == pytest.approx(600 * 1e6 / 2**20, rel=0.05)


def _mib(text: str) -> float:
    number, unit = text.split()
    return float(number) * {"KiB": 1 / 1024, "MiB": 1, "GiB": 1024}[unit]


def test_a_script_that_needs_more_memory_than_its_budget_stops_itself(client, tmp_path):
    cid = client.post("/api/cases", json={"name": "Library"}).json()["case"]["id"]
    rows = "isbn,loans\n978-0,4\n978-1,9\n"
    nid = client.post(f"/api/cases/{cid}/files", files={"files": ("loans.csv", rows.encode(), "text/csv")}).json()["added"][0]
    greedy = "def node(df):\n    held = [b'x' * 25_000_000 for _ in range(40)]\n    return df.assign(size=sum(map(len, held)))\n"  # a gigabyte, written
    assert client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "python", "params": {"code": greedy}}).status_code == 200
    path = _script(client, cid, nid, tmp_path)
    (tmp_path / "loans.csv").write_text(rows, encoding="utf-8")
    done = _run(path, AUGER_PY_MB="300")
    assert done.returncode == 3, (done.returncode, done.stderr[-500:])
    assert "used more than 300 MB of memory (AUGER_PY_MB)" in done.stderr
    assert _run(path, AUGER_PY_MB="1800").returncode == 0


# ---------------------------------------------------------------- script.py: files of every kind


def _station_parquet() -> bytes:
    table = pa.table({
        "station": pa.array(["Ålesund", "Tromsø", None, "Bodø"], pa.string()),
        "temp_c": pa.array([3.5, -12.0, 7.25, None], pa.float64()),
        "gusts": pa.array([[12, 30], [], None, [5]], pa.list_(pa.int16())),
        "calm": pa.array([True, False, None, True], pa.bool_()),
        "read_at": pa.array([1_712_000_000_000_000, None, 1_712_000_360_000_000, 1_712_003_600_000_000], pa.timestamp("us", "Europe/Oslo")),
    })  # fmt: skip
    sink = pa.BufferOutputStream()
    pq.write_table(table, sink)
    return sink.getvalue().to_pybytes()


def _garden_numbers(folder: Path) -> bytes:
    from numbers_parser import Document

    doc = Document(num_rows=1, num_cols=1)
    doc.sheets[0].name = "Beds"
    plants = doc.sheets[0].tables[0]
    for r, row in enumerate([["bed", "plant", "sown", "rows"], ["A", "Möhre", "2026-03-02", 4], ["B", "Kürbis", None, 2.5], ["C", "", "2026-04-11", 0]]):
        for c, value in enumerate(row):
            if value not in (None, ""):
                plants.write(r, c, value)
    doc.sheets[0].add_table("Tools").write(0, 0, "spade")
    path = folder / "garden.numbers"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        doc.save(str(path))
    return path.read_bytes()


LOANS = [{"isbn": "978-3", "member": {"id": 7, "city": "Graz"}, "days": 14, "late": False}, {"isbn": "978-4", "member": None, "days": None, "late": True}]


@pytest.mark.parametrize("kind", ["parquet", "jsonl", "json_wrapped", "numbers"])
def test_parquet_json_and_numbers_files_are_read_by_the_code_and_the_script(client, tmp_path, kind):
    files = {
        "parquet": lambda: ("stations.parquet", _station_parquet()),
        "jsonl": lambda: ("loans.jsonl", "\n".join(json.dumps(row) for row in LOANS).encode() + b"\n"),
        "json_wrapped": lambda: ("loans.json", json.dumps({"loans": LOANS}).encode()),
        "numbers": lambda: ("garden.numbers", _garden_numbers(tmp_path)),
    }
    name, content = files[kind]()
    cid = client.post("/api/cases", json={"name": "Files"}).json()["case"]["id"]
    added = client.post(f"/api/cases/{cid}/files", files={"files": (name, content, "application/octet-stream")}).json()
    assert added["added"], added
    case = cases.get(cid)
    for nid in added["added"]:
        entry = codegen.node_code(case, nid)["base"]
        assert entry["how"] == "pandas" and entry["runs"] and f"read_cells({name!r}" in entry["code"], entry["code"]  # app/pyread.py, no DuckDB
        twin = nodes.add_node(case, "python", [], {"code": entry["code"]})
        same(snapshot(case, nid, "start"), snapshot(case, twin))
    nid = added["added"][0]
    work = tmp_path / "work"
    work.mkdir()
    path = _script(client, cid, nid, work)
    (work / name).write_bytes(content)
    done = _run(path, "out.parquet")
    assert done.returncode == 0, done.stderr[-600:]
    got = pq.read_table(work / "out.parquet").to_pylist()
    shown = client.get(f"/api/cases/{cid}/nodes/{nid}/rows", params={"limit": 100}).json()
    names = [column["name"] for column in shown["columns"]]
    assert [list(row.keys()) for row in got[:1]] == [names] and len(got) == shown["total"]


def test_without_numbers_parser_the_script_says_which_package_it_needs(tmp_path):
    (tmp_path / "garden.numbers").write_bytes(_garden_numbers(tmp_path))
    probe = (
        "import sys, importlib.util; sys.modules['numbers_parser'] = None\n"
        f"spec = importlib.util.spec_from_file_location('frames', {str(FRAMES)!r}); frames = importlib.util.module_from_spec(spec); spec.loader.exec_module(frames)\n"
        "try:\n    frames.read_cells('garden.numbers')\nexcept RuntimeError as exc:\n    print(exc)\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", probe], cwd=tmp_path, capture_output=True, text=True, timeout=120)
    assert done.stdout.strip() == "Reading garden.numbers needs the numbers-parser package: pip install numbers-parser", done.stderr[-400:]


# ---------------------------------------------------------------- the check of the reading code


def test_the_reading_check_runs_on_a_sample_and_still_sees_every_column(client, monkeypatch):
    lines = ["plot,yield_kg,remark"] + [f"P{n},{n * 1.5}," + ("frost" if n == 50 else "") for n in range(1, 61)]
    monkeypatch.setattr(limits, "SCRIPT_SAMPLE_ROWS", 7)
    asked = []
    real = pyrun.run
    monkeypatch.setattr(pyrun, "run", lambda *args, **kwargs: asked.append(kwargs.get("sample_rows")) or real(*args, **kwargs))
    cid = client.post("/api/cases", json={"name": "Plots"}).json()["case"]["id"]
    nid = client.post(f"/api/cases/{cid}/files", files={"files": ("plots.csv", "\n".join(lines).encode(), "text/csv")}).json()["added"][0]
    case = cases.get(cid)
    entry = codegen.node_code(case, nid)["base"]
    assert entry["how"] == "pandas" and asked == [7]  # the remark of row 50 is a column although the sample ends at row 8
    twin = nodes.add_node(case, "python", [], {"code": entry["code"]})  # the code itself reads every row
    same(snapshot(case, nid, "start"), snapshot(case, twin))
    assert status(case, twin)["rows"] == 60


def test_a_reading_check_that_runs_out_of_memory_names_the_setting(client, monkeypatch):
    monkeypatch.setattr(settings, "PY_MB", 64)  # less than Python with pandas needs to start
    cid = client.post("/api/cases", json={"name": "Tiny"}).json()["case"]["id"]
    nid = client.post(f"/api/cases/{cid}/files", files={"files": ("beds.csv", b"bed,plant\nA,kale\n", "text/csv")}).json()["added"][0]
    code = codegen.node_code(cases.get(cid), nid)["base"]["code"]
    assert "cannot repeat" not in code and "read_cells" not in code
    assert "Auger could not check this reading of beds.csv within its Python limits: It used more than 64 MB of memory (AUGER_PY_MB)" in code


# ---------------------------------------------------------------- a step that overflows


def test_a_form_step_that_overflows_names_no_other_column_and_typed_sql_keeps_its_hint(case):
    nid = add_table(case, "loans", ["day", "huge"], [["2026-01-01", "3000000000"]], types={"day": "date", "huge": "int"})
    add_step(case, nid, "date_add", col="day", amount="column", other="huge", unit="days")
    message = status(case, nid)["error"]["message"]
    assert message == 'The step "Date add: day + huge days" does not work: a number became too large to work with.'
    other = add_table(case, "counts", ["huge"], [["3000000000"]], types={"huge": "int"})
    add_step(case, other, "formula", name="x", expr='"huge" * 9223372036854775807')
    said = status(case, other)["error"]["message"]
    assert said.startswith('The formula "') and "CAST(column AS DOUBLE)" in said
