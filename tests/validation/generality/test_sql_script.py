"""script.sql on every regular generality dataset (agent sqlmode, SPEC 35): run with the duckdb package in a
folder that holds the dataset's files, its rows are the app's CSV export of the same table, byte for byte.

For each dataset, the main table gets a filter, a computed column and a sort (columns picked by the family
the app reports), and a Group by table is made from it: both tables are compared. A file DuckDB cannot read
the way Auger did (a workbook, a Numbers file) is read from a Parquet copy in the .zip the route gives (agent sqlclean); the other
files are read with read_csv / read_parquet / read_json, and this test says which."""

from __future__ import annotations

import pytest

from app import cases
from app.config import settings
from tests.validation.generality.datasets import NAMES
from tests.validation.generality.sql_script import run

READ_FROM_EXPORT = {"excel_multi", "numbers_doc", "excel_two_blocks"}  # workbooks: read from the Parquet copies of the .zip (agent sqlclean)


@pytest.mark.parametrize("name", NAMES)
def test_script_sql_gives_the_rows_of_the_export(name, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_DIR", tmp_path / "data")
    try:
        answer = run(name, tmp_path)
    finally:
        cases.close_all()
    assert answer["tables"], answer
    for table in answer["tables"]:
        assert table["same"], f"{name} / {table['name']}: {table['detail']}\n{table['script'][:3000]}"
        script = table["script"]
        assert "sql(" not in script and "def node" not in script
        if name in READ_FROM_EXPORT:
            assert table["exports"] and all(file.endswith(".parquet") for file in table["exports"]), f"{name}: a workbook is read from a Parquet copy"
        else:
            why = [line.strip() for line in script.splitlines() if ".parquet holds" in line]
            assert not table["exports"], f"{name}: read from a Parquet copy: {why}"
            assert any(reader in script for reader in ("read_csv(", "read_parquet(", "read_json_auto(")), script[:2000]
