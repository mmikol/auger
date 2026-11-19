"""JSON and Parquet files come in like any other file (T3): the rows of the table against the
Python records the file was written from."""

from __future__ import annotations

import io
import json
from datetime import date

import duckdb
import pytest

from app import engine, ingest
from tests.helpers import names, status, table

RECORDS = [
    {"id": f"R{n}", "city": ["Reno", "Erie", None][n % 3], "units": n * 3, "price": round(n * 1.25, 2), "day": date(2026, 1, 1 + n % 28).isoformat(),
     "open": n % 2 == 0}
    for n in range(1, 61)
]  # fmt: skip


def rows_of(records: list[dict]) -> list[tuple]:
    return [(r["id"], r["city"], r["units"], r["price"], date.fromisoformat(r["day"]), r["open"]) for r in records]


def add(case, name: str, data: bytes) -> dict:
    return ingest.add_files(case, [(name, io.BytesIO(data))])


def check(case, out: dict, name: str) -> str:
    assert out["failed"] == [] and len(out["added"]) == 1, out
    nid = out["added"][0]
    assert case.recipe["nodes"][nid]["name"] == name and status(case, nid)["status"] == "ok"
    assert names(case, nid) == ["id", "city", "units", "price", "day", "open"]
    assert [column["family"] for column in engine.columns(case, nid)] == ["text", "text", "int", "decimal", "date", "bool"]
    assert table(case, nid) == rows_of(RECORDS)
    return nid


def test_a_json_list_of_records(case):
    check(case, add(case, "stock.json", json.dumps(RECORDS).encode()), "stock")


def test_json_with_one_record_per_line(case):
    lines = "\n".join(json.dumps(record) for record in RECORDS)
    check(case, add(case, "stock.jsonl", lines.encode()), "stock")
    check(case, add(case, "more.ndjson", lines.encode()), "more")


def test_json_that_wraps_its_records_in_one_object(case):
    wrapped = {"generated": "2026-03-01", "data": RECORDS, "count": len(RECORDS)}
    check(case, add(case, "export.json", json.dumps(wrapped).encode()), "export")


def test_json_keys_that_come_and_go_and_nested_values(case):
    records = [
        {"id": "a", "n": 1, "tags": ["x", "y"], "more": {"k": 1}},
        {"id": "b", "n": 2.5, "note": "line one\nline two"},
        {"n": 1200.0, "id": "c", "note": 'he said "hi", twice'},
    ]
    out = add(case, "odd.json", json.dumps(records).encode())
    nid = out["added"][0]
    assert out["failed"] == [] and names(case, nid) == ["id", "n", "tags", "more", "note"]
    assert table(case, nid) == [
        ("a", 1, '["x","y"]', '{"k":1}', None),
        ("b", 2.5, None, None, "line one\nline two"),
        ("c", 1200, None, None, 'he said "hi", twice'),
    ]


def test_a_parquet_file(case, tmp_path):
    path = tmp_path / "stock.parquet"
    source = tmp_path / "records.json"
    source.write_text(json.dumps(RECORDS), encoding="utf-8")
    con = duckdb.connect(":memory:", config={"threads": 1})
    con.execute(f"COPY (SELECT * FROM read_json_auto('{source}')) TO '{path}' (FORMAT parquet, ROW_GROUP_SIZE 7)")  # several row groups
    con.close()
    nid = check(case, add(case, "stock.parquet", path.read_bytes()), "stock")
    assert case.files[case.recipe["nodes"][nid]["params"]["file_id"]]["sheets"][0]["rows"] == len(RECORDS) + 1  # the names are row 1
    check(case, add(case, "renamed.csv", path.read_bytes()), "renamed")  # told by its content, not its name


def test_what_cannot_be_read_is_said_and_nothing_is_kept(case):
    for name, data, said in (
        ("cut.json", b'{"a": [1, 2', '"cut.json" could not be read as JSON.'),
        ("words.json", b"just some words", '"words.json" could not be read as JSON.'),
        ("bad.parquet", b"PAR1 and then nothing a parquet file holds", '"bad.parquet" could not be read as a Parquet file.'),
    ):
        out = add(case, name, data)
        assert out["added"] == [] and out["failed"][0]["message"].startswith(said), out
    assert case.files == {} and case.recipe["nodes"] == {}
    with pytest.raises(Exception):
        ingest.add_files(case, [])


def test_the_file_is_read_again_from_its_original(case):
    nid = check(case, add(case, "stock.json", json.dumps(RECORDS).encode()), "stock")
    file_id = case.recipe["nodes"][nid]["params"]["file_id"]
    with case.db() as cur:
        cur.execute(f"DROP TABLE {ingest.raw_table(file_id, 0)}")
    assert ingest.ensure_raw(case, file_id, 0) == ingest.raw_table(file_id, 0)
    assert case.query(f"SELECT count(*) FROM {ingest.raw_table(file_id, 0)}")[1][0][0] == len(RECORDS) + 1
