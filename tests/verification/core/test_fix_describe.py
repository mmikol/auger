"""Fix 2: no sentence about a step says NULL (or any other banned word). A step that empties
cells reads "Blank out ..."."""

from __future__ import annotations

import re

import pytest

from app import engine, steps
from tests.helpers import add_step, add_table, column
from tests.qa import texts  # its rule: formal operation terms (null, regex, outlier) are allowed

LATE = {"col": "late", "op": "=", "value": True}


def say(op: str, **params) -> str:
    return steps.describe({"op": op, "params": params})


@pytest.mark.parametrize("expr", ["NULL", "null", "Null", " NULL ", "(NULL)", "( null )", "\tnULl\n"])
def test_an_update_that_empties_cells_reads_blank_out(expr):
    text = say("update", set=[{"col": "delivered", "expr": expr}], where={"col": "delivered", "op": "<", "value": "2020-01-01"})
    assert text == "Update delivered = null where delivered < 2020-01-01"
    assert say("update", set=[{"col": "delivered", "expr": expr}]) == "Update delivered = null"
    assert not texts.banned(text)


def test_blank_outs_next_to_other_changes():
    both = [{"col": "note", "expr": "null"}, {"col": "units", "expr": "units * 2"}, {"col": "eta", "expr": "NULL"}]
    assert say("update", set=both, where=LATE) == "Update note = null, units = units * 2, eta = null where late = yes"
    # a label next to a blank-out is no unit conversion: nothing is converted
    label = [{"col": "weight", "expr": "NULL"}, {"col": "uom", "expr": "'kg'"}]
    assert say("update", set=label) == "Update weight = null, uom = 'kg'"
    unit = [{"col": "weight", "expr": "weight * 0.453592"}, {"col": "uom", "expr": "'kg'"}]
    assert say("update", set=unit, where={"col": "uom", "op": "=", "value": "lb"}) == 'Update weight = weight * 0.453592, uom = \'kg\' where uom = "lb"'
    many = [{"col": name, "expr": "NULL"} for name in "abcde"]
    assert say("update", set=many) == "Update a = null, b = null, c = null and 2 more"
    # an expression that merely contains the word is the user's own text and is left as typed
    assert say("update", set=[{"col": "a", "expr": "nullif(a, 0)"}]) == "Update a = nullif(a, 0)"


def test_a_formula_that_is_nothing_reads_as_a_blank_column():
    assert say("formula", name="checked", expr="NULL") == "Computed column: checked = null"
    assert say("formula", name="checked", expr=" null ") == "Computed column: checked = null"
    assert say("formula", name="margin", expr="revenue - cost") == "Computed column: margin = revenue - cost"


def test_the_blank_out_sentence_is_what_the_change_log_and_errors_show(case):
    rows = [["1", "2026-03-01", "x"], ["2", "1999-01-01", "y"], ["3", None, "z"]]
    nid = add_table(case, "ship ments", ["id", "delivered", "note"], rows, types={"delivered": "date"})
    add_step(case, nid, "update", set=[{"col": "delivered", "expr": "null"}], where={"col": "delivered", "op": "<", "value": "2020-01-01"})
    assert [str(day) if day else None for day in column(case, nid, "delivered")] == ["2026-03-01", None, None]
    label = case.log()[-1]["label"]
    assert label == "ship ments: Update delivered = null where delivered < 2020-01-01"
    add_step(case, nid, "formula", name="flag", expr="NULL")
    assert case.log()[-1]["label"] == "ship ments: Computed column: flag = null"
    assert column(case, nid, "flag") == [None, None, None]
    # a step that empties cells and then stops working: its error names it without the banned word
    add_step(case, nid, "update", set=[{"col": "delivered", "expr": "NULL"}], where={"sql": "note = 'x'"})
    steps.add_step(case, nid, "drop_columns", {"cols": ["note"]}, at=0)
    message = engine.node_status(case, nid)["error"]["message"]
    assert message.startswith('The update "delivered = blank" does not work: there is no column called "note"'), message
    assert not texts.banned(message), message
    assert steps.subject({"op": "update", "params": {"set": [{"col": "note", "expr": "NULL"}]}}) == 'The update "note = blank"'
    assert steps.subject({"op": "update", "params": {"set": [{"col": "uom", "expr": "units"}]}}) == 'The update "uom = units"'
    assert steps.subject({"op": "formula", "params": {"name": "flag", "expr": "null"}}) == 'The step "Computed column: flag = null"'


EVERY_SENTENCE = [
    ("set_types", {"columns": {"units": "int", "day": {"to": "date", "formats": ["%m/%d/%Y"]}}}),
    ("set_types", {"columns": {name: "text" for name in "abcde"}}),
    ("rename", {"map": {"a": "b"}}),
    ("rename", {"map": {"a": "b", "c": "d"}}),
    ("drop_columns", {"cols": ["a"]}),
    ("keep_columns", {"cols": ["a", "b"]}),
    ("reorder_columns", {"order": ["a"]}),
    ("split", {"col": "a", "by": ",", "into": ["x", "y"]}),
    ("json_fields", {"col": "a", "fields": {"b.c": "", "d[1]": "first"}}),
    ("split", {"col": "a", "by": " ", "into": ["x", "y"]}),
    ("merge_columns", {"cols": ["a", "b"], "sep": "-", "name": "ab"}),
    ("formula", {"name": "x", "expr": "NULL"}),
    ("formula", {"name": "x", "expr": "a + 1"}),
    ("edit_cells", {"edits": [{"rid": "1", "col": "a", "value": None}]}),
    ("delete_rows", {"rids": ["1", "2"]}),
    ("add_rows", {"rows": [["a", "1"], ["b", None]]}),
    ("filter", {"where": {"col": "a", "op": "is_blank"}, "mode": "remove"}),
    ("filter", {"where": {"col": "a", "op": "=", "value": None}}),
    ("filter", {"where": {"col": "a", "op": "in", "value": [None, "x"]}}),
    ("filter", {"where": {"col": "a", "op": "matches", "value": "^x"}}),
    ("filter", {"where": {"not": {"any": [{"col": "a", "op": "!=", "value": ""}, {"col": "b", "op": "between", "value": [None, 5]}]}}}),
    ("dedupe", {"keys": None, "keep": "first"}),
    ("dedupe", {"keys": ["a"], "keep": "last"}),
    ("sort", {"by": [{"col": "a", "dir": "desc"}]}),
    ("replace", {"cols": None, "find": "x", "with": None, "mode": "exact"}),
    ("replace", {"cols": ["a"], "find": "x+", "with": "", "mode": "regex"}),
    ("replace", {"cols": ["a"], "find": "x", "with": "y", "mode": "contains"}),
    ("map_values", {"col": "a", "map": {"": "Unknown", "x": None}}),
    ("text", {"cols": None, "fn": "clean"}),
    ("text", {"cols": ["a"], "fn": "title"}),
    ("fill", {"col": "a", "mode": "value", "value": "0"}),
    ("fill", {"col": "a", "mode": "down"}),
    ("update", {"set": [{"col": "a", "expr": "NULL"}], "where": {"col": "b", "op": "is_blank"}}),
    ("update", {"set": [{"col": "a", "expr": "null"}, {"col": "b", "expr": "1"}], "where": None}),
    ("fill", {"col": "a", "mode": "median", "by": ["b"]}),
    ("fill", {"col": "a", "mode": "common"}),
    ("running", {"col": "a", "fn": "count", "by": ["b"], "order": [{"col": "c", "dir": "desc"}]}),
    ("running", {"col": "a", "fn": "pct"}),
    ("number_rows", {}),
    ("number_rows", {"by": ["b"], "order": [{"col": "c", "dir": "asc"}], "name": "n"}),
    ("moving", {"col": "a", "fn": "sum", "n": 3}),
    ("shift", {"col": "a"}),
    ("shift", {"col": "a", "fn": "next", "n": 2, "by": ["b"]}),
    ("change", {"col": "a", "fn": "percent", "n": 12}),
    ("rank", {"col": "a", "dir": "asc", "by": ["b"]}),
    ("top_rows", {"col": "a", "n": 1, "which": "bottom"}),
    ("share", {"col": "a"}),
    ("share", {"col": "a", "fn": "diff", "by": ["b"]}),
    ("scale", {"col": "a"}),
    ("scale", {"col": "a", "how": "spread"}),
    ("flag_unusual", {"col": "a", "k": 2.5}),
    ("flag_unusual", {"col": "a", "how": "fence", "by": ["b"]}),
    ("sample", {"n": 100}),
    ("sample", {"how": "percent", "n": 10, "seed": 3, "by": ["b"]}),
    ("keep_frequent", {"col": "a", "n": 5}),
    ("bands", {"col": "a"}),
    ("bands", {"col": "a", "how": "edges", "edges": ["10", 50]}),
    ("date_part", {"col": "a", "part": "week_start", "name": "week"}),
    ("date_diff", {"col": "a", "to": "b", "unit": "weeks"}),
    ("date_diff", {"col": "a", "against": "date", "date": "2026-01-01"}),
    ("if_else", {"name": "c", "where1": {"col": "a", "op": ">", "value": 1}, "then1": "big", "otherwise": "small"}),
    ("if_else", {"name": "c", "where1": {"col": "a", "op": ">", "value": 1}, "then1": 1, "where2": {"col": "b", "op": "is_blank"}, "then2": 2}),
    ("round", {"col": "a", "places": 2}),
    ("round", {"col": "a", "fn": "ceil", "multiple": 0.5, "name": "c"}),
    ("round", {"col": "a", "fn": "abs"}),
    ("clip", {"col": "a", "low": 0}),
    ("clip", {"col": "a", "low": 0, "high": 100}),
    ("extract", {"col": "a", "part": "between", "find": "(", "end": ")"}),
    ("text_flag", {"col": "a", "how": "ends", "find": "x"}),
    ("text_length", {"col": "a"}),
    ("pad", {"col": "a", "width": 5}),
    ("across", {"cols": ["a", "b"], "fn": "first", "name": "c"}),
    ("moving", {"col": "a", "fn": "spread", "span": "time", "n": 7, "unit": "days", "order": [{"col": "b", "dir": "asc"}], "centre": True}),
    ("shift", {"col": "a", "fn": "nth", "n": 2, "by": ["b"]}),
    ("rank", {"col": "a", "ties": "cumulative"}),
    ("rank", {"col": "a", "ties": "groups", "n": 10}),
    ("running", {"col": "a", "fn": "distinct"}),
    ("share", {"col": "a", "fn": "median", "by": ["b"]}),
    ("date_part", {"col": "a", "part": "unix"}),
    ("date_diff", {"col": "a", "against": "today", "unit": "years"}),
    ("date_add", {"col": "a", "n": -3, "unit": "months"}),
    ("date_add", {"col": "a", "amount": "column", "other": "b", "unit": "hours", "name": "c"}),
    ("date_text", {"col": "a", "format": "week"}),
    ("date_text", {"col": "a", "format": "custom", "pattern": "%d/%m/%Y"}),
    ("time_zone", {"col": "a", "from": "UTC", "to": "Asia/Kolkata"}),
    ("if_else", {"name": "c", "cases": [{"where": {"col": "a", "op": ">", "value": 1}, "then": {"col": "b"}}], "otherwise": {"expr": "a * 2"}}),
    ("math", {"col": "a", "fn": "remainder", "n": 7}),
    ("math", {"col": "a", "fn": "log10"}),
    ("math", {"col": "a", "fn": "convert", "units": "litres_us_gallons"}),
    ("random", {"how": "bell", "mean": 100, "spread": 15, "seed": 4}),
    ("random", {}),
    ("tidy_names", {"style": "title", "cols": ["a", "b"]}),
    ("encode", {"cols": ["a"], "fn": "unbase64", "name": "c"}),
    ("similar", {"col": "a", "against": "text", "text": "x", "how": "score"}),
    ("number_text", {"cols": ["a", "b"], "places": 1, "before": "$"}),
    ("make_id", {"how": "random"}),
    ("make_id", {"cols": ["a", "b"], "name": "key"}),
    ("units", {"col": "a", "to": "kg"}),
    ("units", {"col": "a", "units_from": "column", "unit_col": "b", "to": "degF", "name": "c"}),
    ("units", {"col": "a", "mode": "split", "unit_name": "b_unit"}),
    ("dedupe", {"keys": ["a"], "keep": "repeats"}),
    ("dedupe", {"keys": ["a"], "keep": "last", "order": [{"col": "b", "dir": "desc"}]}),
    ("top_rows", {"order": [{"col": "a", "dir": "desc"}, {"col": "b"}], "n": 3}),
    ("formula", {"to": "each", "cols": ["a", "b"], "expr": "value * 2", "suffix": "_x2"}),
    ("formula", {"name": "c", "expr": "a + 1", "more": [{"name": "d", "expr": "b + 1"}]}),
    ("extract", {"col": "a", "part": "pattern", "pattern": "[0-9]+"}),
    ("extract", {"col": "a", "part": "from", "start": 2, "length": 3}),
    ("split", {"col": "a", "mode": "width", "width": 2, "into": ["c", "d"]}),
    ("replace", {"find": "ab", "with": "xy", "mode": "chars"}),
    ("round", {"cols": {"families": ["int", "decimal"]}, "places": 1}),
    ("filter", {"where": {"col": "a", "op": ">", "value_col": "b"}}),
]


@pytest.mark.parametrize("op, params", EVERY_SENTENCE)
def test_no_sentence_about_a_step_uses_a_banned_word(op, params):
    step = {"op": op, "params": params}
    for text in (steps.describe(step), steps.subject(step)):
        assert text and not texts.banned(text), text
    assert steps.describe(step) != f"Step {op}"  # a real sentence, not the fallback


def test_every_op_has_a_sentence_checked_here():
    assert {op for op, _ in EVERY_SENTENCE} == set(steps.OPS) - {"python", "sql"}  # their sentences: tests/verification/code/test_code_python.py, test_code_sql_api.py
