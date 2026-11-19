"""A raw table is made in several statements. When the reading stops half way - the app is killed,
or the reader fails - no half-made table may stay behind: a raw table that exists is trusted."""

from __future__ import annotations

import io

import pytest

from app import engine, ingest, readers
from app.errors import UserError
from tests.helpers import table

CSV = b"id,,name\n1,,a\n2,,b\n3,,c\n"  # the empty column is dropped and "name" renumbered after the cells are loaded


def test_a_reading_that_stops_half_way_leaves_no_raw_table(case, monkeypatch):
    nid = ingest.add_files(case, [("t.csv", io.BytesIO(CSV))])["added"][0]
    expected = table(case, nid)
    assert expected == [("1", "a"), ("2", "b"), ("3", "c")]
    raw = ingest.raw_table("f1", 0)
    case.query(f"DROP TABLE {raw}")
    case.memo.clear()
    case.query("DELETE FROM x.meta")
    fill = readers._fill_table

    def stops_after_the_cells(cur, *args, **kwargs):
        fill(cur, *args, **kwargs)
        raise RuntimeError("stopped")

    monkeypatch.setattr(readers, "_fill_table", stops_after_the_cells)
    with pytest.raises(UserError):
        ingest.ensure_raw(case, "f1", 0)
    assert not case.query("SELECT 1 FROM duckdb_tables() WHERE schema_name = 'x' AND table_name = 'raw_f1_0'")[1]
    monkeypatch.undo()
    assert ingest.ensure_raw(case, "f1", 0) == raw
    case.memo.clear()
    assert engine.node_status(case, nid)["status"] == "ok"
    assert table(case, nid) == expected
