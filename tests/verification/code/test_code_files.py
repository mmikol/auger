"""A table read from a file, as code (SPEC 21, SPEC 33): `read_cells` (app/pyread.py, no DuckDB) and
pandas that keeps the rows and columns of the import - only when that reading, run and compared,
gives the very table the app holds. A file the code cannot read the same way gets code that says so
and reads nothing."""

from __future__ import annotations

import io

import pytest
import xlsxwriter

from app import cases, codegen, codegen_pandas_script, engine, nodes
from tests.helpers import add_table
from tests.verification.code.test_code_kit import same, snapshot

PLAIN = 'id,name,amount,when\n1,Ann,10.5,2024-01-02\n2,"bob, jr",,2024-02-03\n\n3,ANN,7,\n4,  ,3,2023-12-31\n5,"said ""hi""\nthen left",1e3,2024-02-29\n'


def workbook() -> bytes:
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    sheet = book.add_worksheet("Orders")
    for r, row in enumerate([["id", "name", "amount", "ok"], [1, "Ann", 10.5, True], [2, None, 7, False], [], [3, "ünï \"q\"", None, None], [4, "  ", 1000000, True]]):
        for c, value in enumerate(row):
            if value is not None:
                sheet.write(r, c, value)
    other = book.add_worksheet("Second")
    other.write_row(0, 0, ["k", "v"])
    other.write_row(1, 0, ["a", 1])
    book.close()
    return out.getvalue()


FILES = [
    ("orders.csv", PLAIN.encode("utf-8"), True),
    ("bom.csv", b"\xef\xbb\xbf" + PLAIN.encode("utf-8"), True),
    ("semi.csv", "id;name;amount\n1;Åsa;1,5\n2;;2,5\n3;x y;\n".encode("utf-8"), True),
    ("tabs.tsv", "id\tname\n1\ta b\n2\t\n".encode("utf-8"), True),
    ("latin.csv", "id,name\n1,café\n2,naïve\n".encode("cp1252"), True),
    ("book.xlsx", workbook(), True),
    ("titled.csv", b"Report of the week\n\nid,name\n1,a\n2,b\nTotal,2\n", None),  # a title above the header: read the same way, or not read
    ("dashes.csv", b"id,name\n1,a\n---,---\n2,b\n", None),  # a line of dashes counts as blank in the app
    ("stray.csv", b'id,name\n1,"a\n2,b"c\n3,d\n', None),  # a stray quote, which the app repairs
]


@pytest.mark.parametrize("name, content, readable", FILES, ids=[name for name, _, _ in FILES])
def test_a_file_is_read_by_code_only_when_the_code_gives_the_same_table(client, name, content, readable):
    cid = client.post("/api/cases", json={"name": "Files"}).json()["case"]["id"]
    added = client.post(f"/api/cases/{cid}/files", files={"files": (name, content, "application/octet-stream")})
    assert added.status_code == 200, added.text[:300]
    case = cases.get(cid)
    for nid in list(case.recipe["nodes"]):
        entry = codegen.node_code(case, nid)["base"]
        assert entry["op"] == "source" and entry["label"] == "File" and not entry["edited"]
        if readable:
            assert entry["how"] == "pandas" and entry["runs"], entry["code"]
        if entry["how"] == "pandas":
            assert entry["code"].startswith("def node():\n    # File ") and f"cells = read_cells({name!r}" in entry["code"]
            assert "sql(" not in entry["code"] and "duckdb" not in codegen_pandas_script.reader_text()
            before = snapshot(case, nid, "start")
            assert before[1], "the file gave rows"
            for code in (entry["code"], codegen_pandas_script._checked(entry["code"])):  # the worker's reader, and the script's
                twin = nodes.add_node(case, "python", [], {"code": code})
                same(before, snapshot(case, twin), f"{name}\n{code[-600:]}")
        else:  # never a different reading: the code refuses to read
            assert entry["how"] == "none" and not entry["runs"] and "read_cells" not in entry["code"]
            assert "raise RuntimeError('Auger read " in entry["code"]


def test_rows_that_came_without_a_file_have_no_reading_code(case):
    nid = add_table(case, "typed", ["a"], [["1"], ["2"]])
    entry = codegen.node_code(case, nid)["base"]
    assert entry["how"] == "none" and "raise RuntimeError" in entry["code"] and engine.node_status(case, nid)["rows"] == 2
