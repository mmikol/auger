"""Fix 7: sqlutil.lit writes text that holds a NUL character (DuckDB stops reading a statement at
one, so it cannot stand between quotes)."""

from __future__ import annotations

import duckdb
import pytest

from app import steps
from app.sqlutil import lit
from tests.helpers import add_step, add_table, column, table

NUL = "\x00"
TEXTS = [
    NUL,
    NUL * 3,
    f"a{NUL}b",
    f"{NUL}start",
    f"end{NUL}",
    f"it's{NUL}'quoted'{NUL}",
    f"Zoë{NUL}日本 \u200b{NUL}{NUL}'",
    f"line\n{NUL}\ttab",
    f"a || chr(0) || b{NUL}",
    f"'); DROP TABLE x; --{NUL}",
]


@pytest.fixture(scope="module")
def con():
    con = duckdb.connect()
    yield con
    con.close()


@pytest.mark.parametrize("text", TEXTS)
def test_text_with_a_nul_character_round_trips_through_duckdb(con, text):
    written = lit(text)
    assert NUL not in written
    assert con.execute(f"SELECT {written}").fetchone()[0] == text
    # against a value that never went through SQL text: the bound parameter
    assert con.execute(f"SELECT {written} = ?, typeof({written}), length({written})", [text]).fetchone() == (True, "VARCHAR", len(text))


def test_the_expression_stands_wherever_the_literal_could(con):
    text, other = f"a{NUL}b", f"c{NUL}"
    assert con.execute(f"SELECT x FROM (VALUES ({lit(text)}), ({lit('plain')}), ({lit(other)})) v(x) WHERE x IN ({lit(text)}, {lit(other)}) ORDER BY 1").fetchall() == [(text,), (other,)]
    assert con.execute(f"SELECT CASE WHEN {lit(text)} = {lit(text)} THEN {lit(other)} ELSE 'no' END").fetchone()[0] == other
    assert con.execute(f"SELECT {lit(text)} || 'x', upper({lit(text)}), {lit(text)} < {lit('b')}, NOT {lit(text)} = 'a'").fetchone() == (f"a{NUL}bx", f"A{NUL}B", True, True)
    assert con.execute(f"SELECT replace({lit(text)}, {lit(NUL)}, '-'), str_split({lit(text)}, {lit(NUL)})").fetchone() == ("a-b", ["a", "b"])
    assert con.execute(f"SELECT CAST({lit('12' + NUL)} AS VARCHAR), TRY_CAST({lit('12' + NUL)} AS INTEGER)").fetchone() == (f"12{NUL}", None)


def test_text_without_a_nul_is_written_as_before():
    assert lit("it's") == "'it''s'" and lit("") == "''" and lit("chr(0)") == "'chr(0)'"
    assert lit(None) == "NULL" and lit(5) == "5" and lit(True) == "TRUE"


def test_steps_carry_values_with_a_nul_character(case):
    odd = f"Reno{NUL}NV"
    nid = add_table(case, "t", ["id", "city"], [["1", "Reno"], ["2", odd], ["3", None]])
    assert column(case, nid, "city") == ["Reno", odd, None]  # the file's own cell, loaded through lit
    add_step(case, nid, "map_values", col="city", map={odd: "Reno, NV", "Reno": f"R{NUL}"})
    assert column(case, nid, "city") == [f"R{NUL}", "Reno, NV", None]
    steps.apply_edits(case, nid, [{"rid": "4", "col": "city", "value": f"{NUL}x'"}])  # the file's 4th row: header + 3
    assert column(case, nid, "city") == [f"R{NUL}", "Reno, NV", f"{NUL}x'"]
    add_step(case, nid, "filter", where={"col": "city", "op": "in", "value": [f"R{NUL}", f"{NUL}x'"]})
    assert table(case, nid) == [("1", f"R{NUL}"), ("3", f"{NUL}x'")]
    add_step(case, nid, "replace", cols=["city"], find=NUL, **{"with": " "}, mode="contains", case_sensitive=True)
    assert column(case, nid, "city") == ["R ", " x'"]
    add_step(case, nid, "fill", col="city", mode="value", value="-")
    add_step(case, nid, "formula", name="tag", expr=f"city || {lit(NUL)}")
    assert column(case, nid, "tag") == [f"R {NUL}", f" x'{NUL}"]
