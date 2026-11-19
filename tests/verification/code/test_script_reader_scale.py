"""The reader a downloaded script.py carries (app/pyread.py, agent memory 2026-11-18): files are turned into Arrow a
chunk at a time instead of every row being kept as Python text (G11), and a Parquet file's lists, objects and maps are
written as the JSON Auger's database writes for them (G09: a map is an object).

The datasets are made here, in code: Turkish, Korean, Greek and Arabic names and values, nested Parquet columns of
every kind of key. The expected cells are written out by hand or worked out in plain Python; the app's own reading of a
Parquet file (readers._as_text over DuckDB's read_parquet) is the reference for the long comparison.
"""

from __future__ import annotations

import csv
import datetime
import decimal
import io
import os
import random
import subprocess
import sys
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from app import pyread, readers


def _reference(rows: list[list], first: int) -> tuple[list[str], list[list], list[int]]:
    """What read_cells gives, worked out plainly: the columns with content (c1..), the rows with content, their numbers."""
    kept, numbers, filled = [], [], set()
    for place, row in enumerate(rows):
        if not "".join(value for value in row if value).strip(pyread.NOTHING):
            continue
        filled.update(at for at, value in enumerate(row) if value and value.strip(pyread.WHITE))
        kept.append(row)
        numbers.append(first + place)
    order = sorted(filled)
    return [f"c{n}" for n in range(1, len(order) + 1)], [[row[at] if at < len(row) else None for at in order] for row in kept], numbers


def _ragged(seed: int, count: int) -> list[list]:
    rng = random.Random(seed)
    words = ["kırmızı", "mavi", "노랑", "πράσινο", "أزرق", " ", "", "---", None, "ç"]
    rows = []
    for _ in range(count):
        width = rng.choice([0, 1, 2, 3, 5, 8])
        rows.append([rng.choice(words) for _ in range(width)])
    return rows


@pytest.mark.parametrize("chunk", [1, 3, 7, 65_536])
def test_cells_read_a_chunk_at_a_time_equal_the_cells_read_at_once(monkeypatch, chunk):
    monkeypatch.setattr(pyread, "CHUNK", chunk)
    rows = _ragged(17, 120)
    rows[40] = ["", "", "", "", "", "", "", "", "", "", "son"]  # a row wider than every row before it, late
    names, want, numbers = _reference(rows, 1)
    got = pyread._cells(iter(rows), 1)
    assert list(got.columns) == [*names, pyread.RID]
    assert all(str(got[name].dtype) == "string[pyarrow]" for name in names) and str(got[pyread.RID].dtype) == "int64[pyarrow]"
    assert got[pyread.RID].tolist() == numbers
    assert [[None if pd.isna(v) else v for v in row] for row in got[names].itertuples(index=False)] == want


def test_the_check_of_reading_code_keeps_its_sample_of_rows_and_every_column(monkeypatch):
    monkeypatch.setattr(pyread, "CHUNK", 4)
    monkeypatch.setattr(pyread, "SAMPLE", 5)
    rows = [["a", ""], ["b", ""], ["", ""], ["c", ""], ["d", ""], ["e", ""], ["f", "", "", "late column"]]
    got = pyread._cells(iter(rows), 1)
    assert list(got.columns) == ["c1", "c2", pyread.RID]  # the late column counts although its row is past the sample
    assert got["c1"].tolist() == ["a", "b", "c", "d", "e"] and got[pyread.RID].tolist() == [1, 2, 4, 5, 6]


def test_a_csv_file_is_read_with_its_encoding_and_delimiter(tmp_path, monkeypatch):
    monkeypatch.setattr(pyread, "CHUNK", 2)
    text = 'ad;şehir;not\n"Ayşe";İzmir;"iki\nsatır"\n\n;;\nMehmet;Bursa;\n'
    path = tmp_path / "kişiler.csv"
    path.write_bytes(text.encode("cp1254"))
    got = pyread.read_cells(str(path), encoding="cp1254", delimiter=";")
    assert got[pyread.RID].tolist() == [1, 2, 5]  # rows counted as records: the quoted line break is one row
    assert got["c1"].tolist() == ["ad", "Ayşe", "Mehmet"] and got["c2"].tolist() == ["şehir", "İzmir", "Bursa"]
    assert got["c3"].tolist()[:2] == ["not", "iki\nsatır"] and pd.isna(got["c3"].tolist()[2])


# ---------------------------------------------------------------- Parquet: maps and nested values (G09)


def _nested_table() -> pa.Table:
    return pa.table({
        "ağırlık": pa.array([[("kg", 1.5), ("lb", 3.3)], None, []], pa.map_(pa.string(), pa.float64())),
        "번호": pa.array([[(7, "일곱"), (8, None)], [(1, "하나")], None], pa.map_(pa.int64(), pa.string())),
        "ημέρα": pa.array([[(datetime.date(2026, 3, 9), 2)], None, [(datetime.date(2026, 1, 1), 0)]], pa.map_(pa.date32(), pa.int32())),
        "iç_içe": pa.array([{"m": [("a", [1, 2])], "d": decimal.Decimal("12.50")}, None, {"m": None, "d": None}],
                           pa.struct([("m", pa.map_(pa.string(), pa.list_(pa.int64()))), ("d", pa.decimal128(10, 2))])),
        "liste": pa.array([[[("x", True)]], [], None], pa.list_(pa.map_(pa.string(), pa.bool_()))),
        "zaman": pa.array([{"t": datetime.datetime(2026, 5, 1, 8, 30, 0, 120000), "s": "a\r\nb"}, None, None],
                          pa.struct([("t", pa.timestamp("us")), ("s", pa.string())])),
        "sayılar": pa.array([[1e20, 0.000001, 1e-7], [2.0], None], pa.list_(pa.float64())),
        "oran": pa.array([0.1, 3.0, None], pa.float32()),
    })  # fmt: skip


def test_a_parquet_map_is_an_object_the_way_auger_writes_it(tmp_path):
    path = tmp_path / "iç_içe.parquet"
    pq.write_table(_nested_table(), path)
    rows = list(pyread._parquet_rows(path))
    assert rows[0] == ["ağırlık", "번호", "ημέρα", "iç_içe", "liste", "zaman", "sayılar", "oran"]
    assert rows[1] == [
        '{"kg":1.5,"lb":3.3}', '{"7":"일곱","8":null}', '{"2026-03-09":2}', '{"m":{"a":[1,2]},"d":12.5}', '[{"x":true}]',
        '{"t":"2026-05-01 08:30:00.12","s":"a\\r\\nb"}', "[100000000000000000000.0,0.000001,1e-7]", "0.1",
    ]  # fmt: skip  (a decimal of 10 digits is written as a double in JSON, as DuckDB writes it: 12.5)
    assert rows[2] == [None, '{"1":"하나"}', None, None, "[]", None, "[2.0]", "3"]
    assert rows[3] == ["{}", None, '{"2026-01-01":0}', '{"m":null,"d":null}', None, None, None, None]


def test_every_parquet_cell_reads_as_the_apps_import_reads_it(tmp_path, monkeypatch):
    monkeypatch.setattr(pyread, "CHUNK", 2)  # several batches
    path = tmp_path / "karışık.parquet"
    rng = random.Random(3)
    table = _nested_table()
    more = pa.table({
        "tz": pa.array([datetime.datetime(2026, 1, 2, 3, 4, 5, 500000, tzinfo=datetime.timezone(datetime.timedelta(hours=3)))] * 3, pa.timestamp("us", tz="Asia/Riyadh")),
        "kod": pa.array(["أ", None, "ب"]).dictionary_encode(),
        "uzun": pa.array([[rng.randint(-9, 9) for _ in range(4)] for _ in range(3)], pa.large_list(pa.int16())),
        "saat": pa.array([{"c": datetime.time(9, 5, 7, 250000)}, None, {"c": None}], pa.struct([("c", pa.time64("us"))])),
        "geniş": pa.array([{"d": decimal.Decimal("-0.0000001")}, {"d": decimal.Decimal("123456789.5")}, None], pa.struct([("d", pa.decimal128(20, 7))])),
        "küçük": pa.array([decimal.Decimal("0.0000001"), decimal.Decimal("-2.5"), None], pa.decimal128(12, 7)),
    })  # fmt: skip
    for name in more.column_names:
        table = table.append_column(name, more[name])
    pq.write_table(table, path)
    con = duckdb.connect()
    con.execute("SET TimeZone = 'UTC'")  # as Auger keeps time
    source = f"read_parquet('{path}')"
    described = con.execute(f"DESCRIBE SELECT * FROM {source}").fetchall()
    app_rows = con.execute(f"SELECT {', '.join(readers._as_text(name, kind) for name, kind, *_ in described)} FROM {source}").fetchall()
    ours = list(pyread._parquet_rows(path))
    assert ours[0] == [name for name, *_ in described]
    assert [tuple(row) for row in ours[1:]] == [tuple(None if value == "" else value for value in row) for row in app_rows]


_SCRIPT_ROWS = 400_000


def _script_case(client, name: str, data: bytes) -> tuple[str, str]:
    cid = client.post("/api/cases", json={"name": "script"}).json()["case"]["id"]
    answer = client.post(f"/api/cases/{cid}/files", files={"files": (name, data)}).json()
    assert answer["added"], answer.get("failed")
    return cid, answer["added"][0]


def _run_script(text: str, folder: Path, files: dict[str, bytes], mb: int) -> subprocess.CompletedProcess:
    for name, data in files.items():
        (folder / name).write_bytes(data)
    (folder / "script.py").write_text(text, encoding="utf-8")
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(folder), "AUGER_PY_MB": str(mb), "AUGER_THREADS": "2"}
    return subprocess.run([sys.executable, "-I", "script.py", "out.csv"], cwd=folder, env=env, capture_output=True, text=True, timeout=600)


def test_script_py_of_a_parquet_file_with_maps_gives_the_apps_export(client, tmp_path):
    buffer = io.BytesIO()
    table = _nested_table().append_column("adet", pa.array([3, 1, 4], pa.int64()))
    pq.write_table(table, buffer)
    data = buffer.getvalue()
    cid, nid = _script_case(client, "δεδομένα.parquet", data)
    text = client.get(f"/api/cases/{cid}/nodes/{nid}/script.py").text
    assert "cannot repeat" not in text, text[-600:]
    done = _run_script(text, tmp_path, {"δεδομένα.parquet": data}, 1024)
    assert done.returncode == 0, done.stderr[-800:]
    export = client.get(f"/api/cases/{cid}/nodes/{nid}/export?format=csv").content.decode("utf-8-sig")
    assert list(csv.reader(io.StringIO((tmp_path / "out.csv").read_text(encoding="utf-8-sig"), newline=""))) == list(csv.reader(io.StringIO(export, newline="")))


def test_script_py_reads_a_long_file_within_a_cap_the_whole_rows_reader_went_over(client, tmp_path):
    """400,000 rows of two text columns. With every row kept as Python lists the script peaked at 309 MB, a chunk at a
    time at 173 MB (measured on a Mac, .build/progress-memory.md): the cap sits between the two."""
    rng = random.Random(11)
    lines = ["şehir,ürün"] + [f"{rng.choice(['İzmir', 'Muğla', 'Çorum', 'Iğdır'])}{i % 97},{rng.choice(['çay', 'şeker', 'ıhlamur'])}-{i}" for i in range(_SCRIPT_ROWS)]
    data = ("\n".join(lines) + "\n").encode()
    cid, nid = _script_case(client, "satış.csv", data)
    text = client.get(f"/api/cases/{cid}/nodes/{nid}/script.py").text
    done = _run_script(text, tmp_path, {"satış.csv": data}, 260)
    assert done.returncode == 0, (done.returncode, done.stderr[-800:])
    out = list(csv.reader(io.StringIO((tmp_path / "out.csv").read_text(encoding="utf-8-sig"), newline="")))
    assert out[0] == ["şehir", "ürün"] and len(out) == _SCRIPT_ROWS + 1
    assert out[1:4] == [line.split(",") for line in lines[1:4]] and out[-1] == lines[-1].split(",")
