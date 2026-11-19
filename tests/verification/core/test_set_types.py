"""set_types reads text through app.typeparse (SPEC 6: the extended TypeSpec) and says how many
filled cells it turned blank, per column, in the step's effect and in its preview (SPEC 14)."""

from datetime import date, datetime

import pytest

from app import cases, engine, steps, typeparse
from app.errors import UserError
from tests.helpers import add_step, add_table, column, status, table

AWKWARD = ['we"ird', "it's", "two spaces", "Ünï côdé ✓", "select", "back\\slash", "%_"]


def typed(case, cells: list, spec, name: str = "v") -> list:
    """A one-column table of text cells, read with one TypeSpec."""
    nid = add_table(case, f"t{len(case.recipe['nodes'])}", [name], [[cell] for cell in cells], types={name: spec})
    return column(case, nid, name)


def lost(case, nid) -> dict:
    """The "lost" of the node's first step."""
    return engine.effects(case, nid)[case.recipe["nodes"][nid]["steps"][0]["id"]]["lost"]


# ---------------------------------------------------------------- every option of the TypeSpec


def test_the_step_compiles_through_typeparse(case, monkeypatch):
    """One place knows how text becomes a value: when it changes, the step changes with it."""
    seen = []

    def parse(col_sql, spec):
        seen.append((col_sql, spec))
        return f"length({col_sql})"

    monkeypatch.setattr(typeparse, "parse_sql", parse)
    assert typed(case, ["abc", "12"], {"to": "int", "clean": True}) == [3, 2]
    assert ('"v"', {"to": "int", "clean": True}) in seen


def test_clean_reads_money_and_brackets(case):
    cells = ["$1,234", "(12)", "US$ 5", "12-", "€7", "1 234", "12.0", "1,2,3", "12.5"]
    assert typed(case, cells, {"to": "int", "clean": True}) == [1234, -12, 5, -12, 7, 1234, 12, None, None]
    assert typed(case, cells, "int") == [None] * 9
    assert typed(case, ["$1,234.50", "(0.5)", "1.23E+11"], {"to": "decimal", "clean": True}) == [1234.5, -0.5, 123000000000.0]


def test_percent_divides_by_a_hundred_only_where_the_sign_is(case):
    assert typed(case, ["45%", "0.45", "100 %", "-5%", "%"], {"to": "decimal", "percent": True}) == [0.45, 0.45, 1.0, -0.05, None]
    assert typed(case, ["45%"], "decimal") == [None]


def test_decimal_comma_reads_continental_numbers(case):
    spec = {"to": "decimal", "clean": True, "decimal_comma": True}
    assert typed(case, ["1.234,56", "0,5", "12", "1,234.56"], spec) == [1234.56, 0.5, 12.0, None]
    assert typed(case, ["1.234,56", "1,234.56"], {"to": "decimal", "clean": True}) == [None, 1234.56]


def test_multipliers_read_thousands_and_millions(case):
    spec = {"to": "decimal", "multipliers": True}
    assert typed(case, ["1.5K", "2M", "2MM", "3B", "3bn", "7", "K"], spec) == [1500.0, 2e6, 2e6, 3e9, 3e9, 7.0, None]
    assert typed(case, ["12k", "1.5K"], {"to": "int", "multipliers": True}) == [12000, 1500]
    assert typed(case, ["1.5K"], "decimal") == [None]


def test_blank_words_are_blank_in_every_family_and_are_not_a_loss(case):
    cells = ["N/A", " n/a ", "-", "5", "x", None, ""]
    header = ["as int", "as text", "as date", "as bool"]
    nid = add_table(case, "t", header, [[cell] * 4 for cell in cells])
    words = ["N/A", "-"]
    kinds = {
        "as int": {"to": "int", "blanks": words},
        "as text": {"to": "text", "blanks": words},
        "as date": {"to": "date", "blanks": words},
        "as bool": {"to": "bool", "blanks": words},
    }
    add_step(case, nid, "set_types", columns=kinds)
    assert column(case, nid, "as int") == [None, None, None, 5, None, None, None]
    assert column(case, nid, "as text") == [None, None, None, "5", "x", None, ""]
    assert column(case, nid, "as date") == [None] * 7
    assert column(case, nid, "as bool") == [None] * 7
    # "x" is lost as a number; "5" and "x" are lost as dates and as yes/no; a blank word never is
    assert lost(case, nid) == {"as int": 1, "as date": 2, "as bool": 2}


def test_day_first_decides_how_3_4_2026_is_read(case):
    cells = ["3/4/2026", "13/4/2026", "4/13/2026"]
    assert typed(case, cells, {"to": "date", "day_first": True}) == [date(2026, 4, 3), date(2026, 4, 13), None]
    assert typed(case, cells, {"to": "date", "day_first": False}) == [date(2026, 3, 4), None, date(2026, 4, 13)]
    assert typed(case, cells, "date") == [date(2026, 3, 4), None, date(2026, 4, 13)]


def test_formats_are_tried_in_order_and_nothing_else_is(case):
    cells = ["03.04.2026", "2026-04-03", "Apr 3, 2026", "3 April 2026 14:05"]
    assert typed(case, cells, {"to": "date", "formats": ["%d.%m.%Y", "%b %d, %Y"]}) == [date(2026, 4, 3), None, date(2026, 4, 3), None]
    stamps = typed(case, cells, {"to": "datetime", "formats": ["%d %B %Y %H:%M", "%Y-%m-%d"]})
    assert stamps == [None, datetime(2026, 4, 3), None, datetime(2026, 4, 3, 14, 5)]


def test_excel_serial_reads_spreadsheet_day_numbers(case):
    cells = ["46096", "46096.75", "2026-03-15", "1", "999999"]  # day numbers run from 2 (1900-01-01) to the year 2100
    assert typed(case, cells, {"to": "date", "excel_serial": True}) == [date(2026, 3, 15), date(2026, 3, 15), date(2026, 3, 15), None, None]
    assert typed(case, cells, {"to": "datetime", "excel_serial": True})[:2] == [datetime(2026, 3, 15), datetime(2026, 3, 15, 18)]
    assert typed(case, cells, "date") == [None, None, date(2026, 3, 15), None, None]


def test_an_identifier_stays_text_with_its_leading_zeros(case):
    assert typed(case, ["00123", "0456", " 7 "], {"to": "text", "id": True}) == ["00123", "0456", " 7 "]
    assert typed(case, ["00123"], "int") == [123]


def test_yes_no(case):
    cells = ["Yes", "no", "TRUE", "f", "1", "0", " y ", "maybe", "2"]
    assert typed(case, cells, "bool") == [True, False, True, False, True, False, True, None, None]


def test_whole_numbers_too_long_for_a_number_become_blank_not_an_error(case):
    nid = add_table(case, "t", ["v"], [["123456789012345678"], ["1234567890123456789012"], ["9"]], types={"v": "int"})
    assert column(case, nid, "v") == [123456789012345678, None, 9]
    assert status(case, nid)["status"] == "ok" and lost(case, nid) == {"v": 1}


# ---------------------------------------------------------------- columns that have a type already


@pytest.fixture
def stock(case) -> str:
    rows = [["a", "5", "10.0", "2026-03-09", "yes", "46096"], ["b", "12", "2.5", "2026-03-10", "no", "1"], ["c", None, None, None, None, None]]
    kinds = {"units": "int", "weight": "decimal", "day": "date", "late": "bool", "serial": "int"}
    return add_table(case, "stock", ["id", "units", "weight", "day", "late", "serial"], rows, types=kinds)


def test_close_kinds_convert_as_values(case, stock):
    sid = add_step(case, stock, "set_types", columns={"units": "decimal", "weight": "int", "day": "datetime", "late": "int"})
    assert table(case, stock, "units", "weight", "day", "late") == [
        (5.0, 10, datetime(2026, 3, 9), 1), (12.0, 2, datetime(2026, 3, 10), 0), (None, None, None, None),
    ]  # fmt: skip
    assert engine.effects(case, stock)[sid]["lost"] == {}  # 2.5 became 2: changed, not lost
    back = add_step(case, stock, "set_types", columns={"units": "bool", "day": "date", "late": "bool"})
    assert table(case, stock, "units", "day", "late")[:2] == [(True, date(2026, 3, 9), True), (True, date(2026, 3, 10), False)]
    assert engine.effects(case, stock)[back]["lost"] == {}


def test_other_changes_read_the_text_of_the_value(case, stock):
    kinds = {"units": "text", "weight": "date", "day": "int", "serial": {"to": "date", "excel_serial": True}, "late": "text"}
    sid = add_step(case, stock, "set_types", columns=kinds)
    assert table(case, stock, "units", "weight", "day", "serial", "late") == [
        ("5", None, None, date(2026, 3, 15), "true"), ("12", None, None, None, "false"), (None, None, None, None, None),
    ]  # fmt: skip
    # a decimal is no date, a date no whole number, and 1 is no spreadsheet day number: those cells are lost
    assert engine.effects(case, stock)[sid]["lost"] == {"weight": 2, "day": 2, "serial": 1}
    assert {c["name"]: c["family"] for c in status(case, stock)["columns"]} == {
        "id": "text", "units": "text", "weight": "date", "day": "int", "late": "text", "serial": "date",
    }  # fmt: skip


def test_a_column_of_the_same_kind_is_left_alone(case, stock):
    before = table(case, stock)
    sid = add_step(case, stock, "set_types", columns={"units": {"to": "int", "clean": True}, "day": {"to": "date", "day_first": True}})
    assert table(case, stock) == before and engine.effects(case, stock)[sid]["lost"] == {}


def test_a_number_that_does_not_fit_is_lost_not_an_error(case):
    nid = add_table(case, "t", ["v"], [["1e30"], ["12.5"], ["x"]], types={"v": {"to": "decimal", "clean": True}})
    assert column(case, nid, "v") == [None, 12.5, None]
    big = add_table(case, "big", ["v"], [["90000000000B"], ["3"]], types={"v": {"to": "decimal", "multipliers": True}})
    assert column(case, big, "v") == [9e19, 3.0]
    sid = add_step(case, big, "set_types", columns={"v": "int"})  # 9e19 > a whole number can hold
    assert column(case, big, "v") == [None, 3] and engine.effects(case, big)[sid]["lost"] == {"v": 1}


# ---------------------------------------------------------------- lost cells


def test_lost_counts_filled_cells_that_became_blank_per_column(case):
    rows = [["1", "2026-03-09", "x"], ["two", "soon", "y"], ["3", None, ""], ["", "03/10/2026", None], ["n/a", "n/a", "n/a"], ["  ", "2026-13-45", "z"]]
    nid = add_table(case, "t", ["n", "day", "label"], rows)
    kinds = {"n": {"to": "int", "blanks": ["n/a"]}, "day": {"to": "date", "formats": ["%Y-%m-%d"]}, "label": "text"}
    sid = add_step(case, nid, "set_types", columns=kinds)
    assert column(case, nid, "n") == [1, None, 3, None, None, None]
    effect = engine.effects(case, nid)[sid]
    # n: "two"; day: "soon", "03/10/2026" (not in the format named), "n/a" (no blank word here), "2026-13-45"
    said = "Cast type: n to integer, day to date, label to text"
    # cells that read differently: the five that were lost, and the "n/a" of n, a blank word that is filled text before
    assert effect == {"rows_before": 6, "rows_after": 6, "lost": {"n": 1, "day": 4}, "sentence": said, "cells": 6}
    assert sum(value is None for value in column(case, nid, "day")) - 1 == effect["lost"]["day"]  # one was blank before


def test_lost_is_empty_when_nothing_is_lost_and_absent_on_other_steps(case):
    nid = add_table(case, "t", ["n"], [["1"], [None], ["3"]])
    kept = add_step(case, nid, "filter", where={"col": "n", "op": "not_blank"})
    sid = add_step(case, nid, "set_types", columns={"n": "int", "gone": "date"})
    found = engine.effects(case, nid)
    assert found[sid] == {"rows_before": 2, "rows_after": 2, "lost": {}, "sentence": "Cast type: n to integer, gone to date", "cells": 0}
    assert found[kept] == {"rows_before": 3, "rows_after": 2, "sentence": "Filter: n Is not null"}


def test_lost_is_counted_on_the_table_as_it_is_at_that_step(case):
    nid = add_table(case, "t", ["n", "keep"], [["1", "yes"], ["x", "yes"], ["y", "no"], ["4", "yes"]])
    add_step(case, nid, "filter", where={"col": "keep", "op": "=", "value": "yes"})
    sid = add_step(case, nid, "set_types", columns={"n": "int"})
    assert column(case, nid, "n") == [1, None, 4] and engine.effects(case, nid)[sid]["lost"] == {"n": 1}  # "y" was filtered out
    first = steps.add_step(case, nid, "set_types", {"columns": {"n": "int"}}, at=0)  # now before the filter
    found = engine.effects(case, nid)
    assert found[first]["lost"] == {"n": 2} and found[sid]["lost"] == {}  # the later step finds a number column


@pytest.mark.parametrize("name", AWKWARD)
def test_lost_names_awkward_columns_as_they_are(case, name):
    nid = add_table(case, "t", [name, "other"], [["1", "a"], ["oops", "b"]])
    sid = add_step(case, nid, "set_types", columns={name: "int"})
    assert engine.effects(case, nid)[sid]["lost"] == {name: 1}
    assert column(case, nid, name) == [1, None]


def test_the_preview_says_what_would_be_lost_before_anything_is_saved(case):
    nid = add_table(case, "t", ["n", "d"], [["1", "2026-03-09"], ["x", "tomorrow"], ["3", None]])
    before = case.recipe
    answer = engine.preview(case, nid, "set_types", {"columns": {"n": "int", "d": "date"}})
    assert answer["ok"] and answer["lost"] == {"n": 1, "d": 1} and case.recipe is before
    assert [c["family"] for c in answer["columns"]] == ["int", "date"]
    assert engine.preview(case, nid, "set_types", {"columns": {"n": "text"}})["lost"] == {}
    assert "lost" not in engine.preview(case, nid, "sort", {"by": [{"col": "n"}]})
    assert "lost" not in engine.preview(case, nid, "set_types", {"columns": {"n": "currency"}})  # refused: nothing to count


def test_the_effects_route_carries_lost_next_to_the_row_counts(client):
    cid = client.post("/api/cases", json={"name": "c"}).json()["case"]["id"]
    nid = add_table(cases.get(cid), "t", ["n", "label"], [["1", "a"], ["x", "b"], ["", "c"]])
    added = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "set_types", "params": {"columns": {"n": "int"}}})
    sid = added.json()["step_id"]
    body = client.get(f"/api/cases/{cid}/nodes/{nid}/steps/effects").json()
    assert body == {"effects": {sid: {"rows_before": 3, "rows_after": 3, "lost": {"n": 1}, "sentence": "Cast type: n to integer", "cells": 1}}}
    preview = client.post(f"/api/cases/{cid}/nodes/{nid}/steps/preview", json={"op": "set_types", "params": {"columns": {"label": "date"}}})
    assert preview.json()["lost"] == {"label": 3}


# ---------------------------------------------------------------- settings that cannot be read


@pytest.mark.parametrize(
    "spec, words",
    [
        ("currency", "must be one of"),
        ({"to": "money"}, "must be one of"),
        ({"clean": True}, "must be one of"),
        (None, "must be one of"),
        ({"to": "date", "formats": "%Y"}, "Date formats must be a list"),
        ({"to": "date", "formats": ["%Q"]}, "%Q"),
        ({"to": "int", "blanks": "N/A"}, "Blank words must be a list"),
    ],
)
def test_a_type_that_cannot_be_read_is_refused_whatever_the_column_is(case, spec, words):
    nid = add_table(case, "t", ["text", "number"], [["a", "1"]], types={"number": "int"})
    before = case.recipe
    for name in ("text", "number", "not there"):
        with pytest.raises(UserError) as caught:
            add_step(case, nid, "set_types", columns={name: spec})
        assert words in caught.value.message
    assert case.recipe is before


def test_the_core_keeps_no_text_conversion_of_its_own():
    """sqlutil.parse_cell reads ONE typed cell in Python; whole columns are typeparse's."""
    source = open(steps.__file__, encoding="utf-8").read()
    for leftover in ("TRY_CAST(lower(", "try_strptime", "regexp_replace(regexp_replace("):
        assert leftover not in source
    assert "typeparse.parse_sql" in source and "typeparse.fits_sql" in source
