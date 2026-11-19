"""Values named in a step are found by what they are, not by how the database happens to write them."""

from __future__ import annotations

from datetime import date, datetime

from tests.helpers import add_step, add_table, column


def test_change_values_finds_a_number_however_it_is_written(case):
    """The value list of a decimal column shows 100 for 100.0 and sends "100": the step must find it."""
    rows = [["100", "7", "0.0000001"], ["12.5", "8", "3"], ["100.0", "9", "1E+21"]]
    nid = add_table(case, "t", ["price", "units", "tiny"], rows, types={"price": "decimal", "units": "int", "tiny": {"to": "decimal", "clean": True}})
    assert column(case, nid, "price") == [100.0, 12.5, 100.0]
    add_step(case, nid, "map_values", col="price", map={"100": "7.25"})
    assert column(case, nid, "price") == [7.25, 12.5, 7.25]
    add_step(case, nid, "map_values", col="price", map={"12.50": "1"})
    assert column(case, nid, "price") == [7.25, 1.0, 7.25]
    add_step(case, nid, "map_values", col="units", map={"8.0": "80"})
    assert column(case, nid, "units") == [7, 80, 9]
    add_step(case, nid, "map_values", col="tiny", map={"1e-7": "1", "1e+21": "2"})  # as JavaScript writes them
    assert column(case, nid, "tiny") == [1.0, 3.0, 2.0]


def test_change_values_on_dates_and_yes_no(case):
    rows = [["2026-03-09", "2026-03-09 10:00:00", "yes"], ["2026-03-10", "2026-03-10 00:00:00", "no"], ["", "", ""]]
    nid = add_table(case, "t", ["d", "ts", "ok"], rows, types={"d": "date", "ts": "datetime", "ok": "bool"})
    add_step(case, nid, "map_values", col="d", map={"2026-03-09": "2026-01-01", "not a date": "2026-01-02"})
    add_step(case, nid, "map_values", col="ts", map={"2026-03-10 00:00:00": "2026-01-01"})
    add_step(case, nid, "map_values", col="ok", map={"true": "no", "": "yes"})
    assert column(case, nid, "d") == [date(2026, 1, 1), date(2026, 3, 10), None]
    assert column(case, nid, "ts") == [datetime(2026, 3, 9, 10), datetime(2026, 1, 1), None]
    assert column(case, nid, "ok") == [False, False, True]


def test_blanking_a_column_keeps_its_type(case):
    """A bare NULL has the type "whole number" in the database: a text column that is blanked out
    must stay text, and a new blank column must take whatever is typed into it."""
    from app import engine, steps

    nid = add_table(case, "t", ["name", "when"], [["a", "2026-03-09"], ["b", "2026-03-10"]], types={"when": "date"})
    add_step(case, nid, "update", set=[{"col": "name", "expr": "NULL"}, {"col": "when", "expr": " null "}])
    add_step(case, nid, "formula", name="comment", expr="NULL")
    add_step(case, nid, "formula", name="when", expr="(NULL)")
    families = {found["name"]: found["family"] for found in engine.columns(case, nid)}
    assert families == {"name": "text", "when": "date", "comment": "text"}
    assert column(case, nid, "name") == [None, None]
    steps.apply_edits(case, nid, [{"rid": "2", "col": "comment", "value": "check this"}, {"rid": "2", "col": "name", "value": "x"}])
    assert column(case, nid, "comment") == ["check this", None] and column(case, nid, "name") == ["x", None]
