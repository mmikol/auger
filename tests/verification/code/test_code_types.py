"""Types across the worker's boundary (SPEC 21.1): a table that goes through Python code comes
back with the types it had, and generated code stays exact behind unusual columns."""

from __future__ import annotations

from app import codegen, nodes
from tests.helpers import add_step, status, table
from tests.verification.code.test_code_kit import nid, same, snapshot  # noqa: F401

EVERY_TYPE = """select units, cast(units as integer) i, cast(units % 100 as tinyint) ti, cast(abs(units) as ubigint) ub, cast(units as hugeint) h,
 sum(units) over () s, cast(weight as decimal(10,2)) d, cast(weight as float) f, weight * 2 dbl, time '10:00:00' t, [units, 2] l,
 {'x': units, 'y': label} st, day - date '2026-01-01' gap, seen - timestamp '2026-01-01 00:00:00' iv, day, seen, late, label,
 cast(null as varchar) nv, cast(null as integer) ni, cast(seen as timestamp_s) tss, encode(label) bl from stock"""


def test_every_type_comes_back_as_it_went(case, nid):
    made = nodes.add_node(case, "sql", [], {"sql": EVERY_TYPE})
    kinds = {column["name"]: column["type"] for column in status(case, made)["columns"]}
    assert kinds["s"] == "HUGEINT" and kinds["iv"] == "INTERVAL" and kinds["tss"] == "TIMESTAMP_S" and kinds["d"] == "DECIMAL(10,2)" and kinds["l"] == "BIGINT[]"
    for code in ("def node(df):\n    return df\n", "def node(df):\n    return sql('select * from df', df=df)\n", "def node(df):\n    return df.iloc[::-1].iloc[::-1]\n"):
        same(snapshot(case, made), snapshot(case, nodes.add_node(case, "python", [made], {"code": code})), code)
    sid = add_step(case, made, "python", code="def node(df):\n    return df\n")
    assert codegen.step_code(case, made, sid)["how"] == "python" and {c["name"]: c["type"] for c in status(case, made)["columns"]} == kinds


def test_generated_code_is_exact_behind_whole_numbers_too_large_for_64_bits_and_lengths_of_time(case, nid):
    made = nodes.add_node(case, "sql", [], {"sql": EVERY_TYPE})
    for op, form in (
        ("formula", {"name": "half", "expr": "s // 2 + h"}),
        ("formula", {"name": "later", "expr": "seen + iv"}),
        ("sort", {"by": [{"col": "h", "dir": "desc"}, {"col": "d"}]}),
        ("dedupe", {"keys": ["h", "d", "day"]}),
        ("fill", {"cols": ["h", "d"], "mode": "down"}),
    ):
        sid = add_step(case, made, op, **form)
        before = snapshot(case, made)
        entry = codegen.step_code(case, made, sid)
        codegen.edit_step(case, made, sid, entry["code"] + "# tried\n")
        same(before, snapshot(case, made), f"{op} ({entry['how']})\n{entry['code']}")


def test_exact_copies_over_every_column_are_removed_by_pandas_when_no_column_is_a_floating_number(case, nid):
    add_step(case, nid, "drop_columns", cols=["weight"])
    for keep in ("first", "last", "repeats", "singles"):
        sid = add_step(case, nid, "dedupe", keep=keep)
        before, entry = snapshot(case, nid), codegen.step_code(case, nid, sid)
        assert entry["how"] == "pandas" and "subset" not in entry["code"]
        codegen.edit_step(case, nid, sid, entry["code"] + "# tried\n")
        same(before, snapshot(case, nid), entry["code"])
        assert 0 < len(table(case, nid)) < 12
        case.undo(), case.undo()
