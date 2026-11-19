"""Fix 1: the step preview says how many rows a step would change and shows examples (SPEC 12.2:
"Will change 418 of 24,070 rows" with before -> after examples).

Every number is checked against a computation of its own: the step is really applied, the table is
read before and after, and the rows are compared cell by cell in Python (matched by row identity);
for changes of type the expected cells are written out by hand; on the practice case the expected
counts come from the file itself, read with Python's csv module."""

from __future__ import annotations

import csv
import threading
from collections import Counter
from datetime import date, datetime
from pathlib import Path

import pytest

from app import cases, engine, nodes, steps
from app.errors import Cancelled
from app.sqlutil import ORD, RID, cell, norm
from tests.helpers import Background, add_step, add_table, column, names

PRACTICE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
NASTY = 'ship "ments" it\'s'  # the table's name
COLUMNS = ["id", "carrier name", "select", 'a"b', "it's", "Größe"]
ROWS = [
    ["S1", "KESTREL", " x ", "a  b", "N/A", "10"],
    ["S2", "Kestrel ", "", "   ", "n/a", "5"],
    ["S3", "kestrel", None, None, "ok", ""],
    ["S4", "Summit", "y", "tab\there", "", None],
    ["S5", "KESTREL", "y ", "a  b", "N/A", "10"],
    ["S6", " Summit", "\u00a0z", "\u200bzero", "ok ", "7"],
    ["S7", "Osprey  Air", "x", "plain", "ok", "007"],
    ["S8", "KESTREL", " x ", "a  b", "N/A", "10"],
]


@pytest.fixture
def texts(case) -> str:
    return add_table(case, NASTY, COLUMNS, ROWS)


@pytest.fixture
def typed(case) -> str:
    rows = [
        ["T1", "5", "12.7", "2026-03-09", "2026-03-09 14:30:00", "yes", "lb"],
        ["T2", "0", "12.0", "2026-03-10", "2026-03-10 00:00:00", "no", "kg"],
        ["T3", None, None, None, None, None, None],
        ["T4", "5", "0", "2026-03-09", "2026-03-11 00:00:00", "yes", "lb"],
        ["T5", "-3", "2.5", "2026-12-31", "2026-12-31 23:59:59", "no", "kg"],
        ["T6", "5", "12.7", "2026-03-09", "2026-03-09 14:30:00", "yes", "lb"],
    ]
    types = {"units": "int", "weight": "decimal", "day": "date", "seen": "datetime", "flag": "bool"}
    return add_table(case, "typed", ["id", "units", "weight", "day", "seen", "flag", "uom"], rows, types=types)


# ---------------------------------------------------------------- the computation of its own


def snapshot(case, nid) -> tuple[list[str], dict[str, tuple]]:
    """(column names, {row identity: cells}) of a table, rows in display order."""
    found = case.query(f"SELECT {RID}, * EXCLUDE ({RID}, {ORD}) FROM {engine.ensure(case, nid)} ORDER BY {ORD}")[1]
    return names(case, nid), {row[0]: row[1:] for row in found}


def blank(value) -> bool:
    return value is None or (isinstance(value, str) and value.strip(" \t\n\r\u00a0") == "")


def differs(before, after) -> bool:
    """Two cells of the same kind read differently: another value, and not both blank."""
    return before != after and not (blank(before) and blank(after))


def compared(before: tuple[list[str], dict], after: tuple[list[str], dict], reads=differs) -> tuple[int, list[dict]]:
    """(rows that changed, the examples to expect) from the table before and after a step: the
    rows found in both, the columns found in both under the same name, cell by cell."""
    (old_names, old_rows), (new_names, new_rows) = before, after
    shared = [(new, [norm(name) for name in old_names].index(norm(name))) for new, name in enumerate(new_names) if norm(name) in map(norm, old_names)]
    changed, kinds = 0, {}
    for position, (rid, cells) in enumerate(new_rows.items()):  # display order after the step
        if rid not in old_rows:
            continue
        hit = False
        for new, old in shared:
            if reads(old_rows[rid][old], cells[new]):
                hit = True
                kinds.setdefault((new, cell(old_rows[rid][old]), cell(cells[new])), []).append((position, rid))
        changed += hit
    ranked = sorted(kinds.items(), key=lambda kind: (-len(kind[1]), kind[1][0][0], kind[0][0]))
    examples, used = [], set()
    for (new, was, now), rows in ranked:
        rid = next((rid for _, rid in rows if rid not in used), None)
        if rid is not None and len(examples) < 5:
            used.add(rid)
            examples.append({"rid": rid, "col": new_names[new], "before": was, "after": now})
    return changed, examples


def previewed(case, nid, op, params, reads=differs) -> dict:
    """The preview of a step, after checking it against the step really applied."""
    before = snapshot(case, nid)
    seen = engine.preview(case, nid, op, params)
    assert seen["ok"] is True, seen
    sid = steps.add_step(case, nid, op, params)
    after = snapshot(case, nid)
    steps.delete_step(case, nid, sid)
    changed, examples = compared(before, after, reads)
    assert (seen["changed"], seen["examples"]) == (changed, examples)
    assert (seen["rows_before"], seen["rows_after"]) == (len(before[1]), len(after[1]))
    assert [found["name"] for found in seen["columns"]] == after[0]
    assert seen["sample"] == [[rid, *map(cell, cells)] for rid, cells in list(after[1].items())[:20]]  # the first rows, as they will be
    assert len({example["rid"] for example in seen["examples"]}) == len(seen["examples"]) <= 5
    return seen


# ---------------------------------------------------------------- every step that writes cells where they stand

IN_PLACE = [
    ("text", {"fn": "trim"}, 5),
    ("text", {"fn": "clean", "cols": ["carrier name", 'a"b']}, 7),
    ("text", {"fn": "upper", "cols": ["carrier name", "it's"]}, 5),
    ("text", {"fn": "lower"}, 8),
    ("text", {"fn": "title", "cols": ["carrier name"]}, 4),
    ("replace", {"cols": ["carrier name"], "find": "kestrel", "with": "Kestrel"}, 4),
    ("replace", {"cols": ["carrier name"], "find": "kestrel", "with": "Kestrel", "case_sensitive": True}, 1),
    ("replace", {"find": "s", "with": "$", "mode": "contains"}, 8),
    ("replace", {"find": "S", "with": "$", "mode": "contains", "case_sensitive": True}, 8),
    ("replace", {"cols": ['a"b', "carrier name"], "find": "\\s+", "with": " ", "mode": "regex"}, 5),
    ("replace", {"cols": ["it's"], "find": "N/A", "with": None}, 4),
    ("map_values", {"col": "carrier name", "map": {"KESTREL": "Kestrel", "kestrel": "Kestrel", "": "Unknown"}}, 4),
    ("map_values", {"col": "select", "map": {"": "none", "y": "yes"}}, 3),
    ("map_values", {"col": "carrier name", "map": {"Summit": ""}}, 1),
    ("fill", {"col": "select", "mode": "value", "value": "none"}, 2),
    ("fill", {"col": 'a"b', "mode": "down"}, 2),
    ("fill", {"col": "Größe", "mode": "up"}, 2),
    ("fill", {"col": "it's", "mode": "down"}, 1),
    ("update", {"set": [{"col": "select", "expr": 'upper("select")'}], "where": {"col": "carrier name", "op": "=", "value": "KESTREL"}}, 3),
    ("update", {"set": [{"col": "it's", "expr": "NULL"}, {"col": "Größe", "expr": "'1'"}], "where": {"col": "it's", "op": "in", "value": ["N/A", "n/a"]}}, 4),
    ("update", {"set": [{"col": "id", "expr": "id || '!'"}]}, 8),
    ("formula", {"name": "Größe", "expr": '"Größe" || \'0\''}, 7),
    ("formula", {"name": "SELECT", "expr": "'y'"}, 7),
    ("formula", {"name": "it's", "expr": '"it\'s"'}, 0),
    ("edit_cells", {"edits": [{"rid": "2", "col": "carrier name", "value": "Kestrel"}, {"rid": "5", "col": 'a"b', "value": None}, {"rid": "99", "col": "id", "value": "gone"}, {"rid": "3", "col": "id", "value": "S2"}]}, 2),
    ("split", {"col": 'a"b', "by": " ", "into": ['a"b', "rest"]}, 3),
    ("merge_columns", {"cols": ["id", "select"], "sep": "-", "name": "ID"}, 6),
]


@pytest.mark.parametrize("op, params, rows", IN_PLACE, ids=[f"{op}-{n}" for n, (op, _, _) in enumerate(IN_PLACE)])
def test_changed_rows_and_examples_match_the_step_really_applied(case, texts, op, params, rows):
    seen = previewed(case, texts, op, params)
    assert seen["changed"] == rows  # counted by hand from ROWS
    assert all(example["before"] != example["after"] for example in seen["examples"])


def test_the_examples_read_as_the_task_says(case, texts):
    seen = previewed(case, texts, "replace", {"cols": ["carrier name"], "find": "kestrel", "with": "Kestrel"})
    assert seen["changed"] == 4 and seen["rows_before"] == seen["rows_after"] == 8
    assert seen["examples"] == [  # the most common kind first, each from the first row that shows it
        {"rid": "2", "col": "carrier name", "before": "KESTREL", "after": "Kestrel"},
        {"rid": "4", "col": "carrier name", "before": "kestrel", "after": "Kestrel"},
    ]
    upper = previewed(case, texts, "text", {"fn": "upper", "cols": ["it's", "carrier name"]})
    assert upper["examples"] == [
        {"rid": "4", "col": "it's", "before": "ok", "after": "OK"},  # 2 rows say ok, ahead of the kinds seen once
        {"rid": "3", "col": "carrier name", "before": "Kestrel ", "after": "KESTREL "},
        {"rid": "5", "col": "carrier name", "before": "Summit", "after": "SUMMIT"},
        {"rid": "7", "col": "carrier name", "before": " Summit", "after": " SUMMIT"},
        {"rid": "8", "col": "carrier name", "before": "Osprey  Air", "after": "OSPREY  AIR"},
    ]


def test_a_blank_that_stays_blank_is_no_change(case, texts):
    seen = previewed(case, texts, "text", {"fn": "clean", "cols": ['a"b', "select"]})
    by_rid = {example["rid"]: example for example in seen["examples"]}
    assert "3" not in by_rid  # row S2: only spaces before, empty after - blank both times
    assert column(case, texts, 'a"b')[1] == "   "
    blanked = previewed(case, texts, "update", {"set": [{"col": "select", "expr": "NULL"}], "where": {"col": "select", "op": "is_blank"}})
    assert blanked["changed"] == 0 and blanked["examples"] == []  # empty text made no value: still blank
    filled = previewed(case, texts, "fill", {"col": "Größe", "mode": "value", "value": "0"})
    assert filled["changed"] == 2 and filled["examples"] == [{"rid": "4", "col": "Größe", "before": "", "after": "0"}, {"rid": "5", "col": "Größe", "before": None, "after": "0"}]


NO_CELLS = [
    # (step, the rows it leaves: what a step removes shows there, never in "changed")
    ("rename", {"map": {"carrier name": "select", "select": "carrier name"}}, 8),  # two names swapped: the cells stay with their column
    ("rename", {"map": {"id": "Shipment"}}, 8),
    ("drop_columns", {"cols": ["select", "it's"]}, 8),
    ("keep_columns", {"cols": ["Größe", "id"]}, 8),
    ("reorder_columns", {"order": ["Größe", "id"]}, 8),
    ("filter", {"where": {"col": "carrier name", "op": "=", "value": "KESTREL"}}, 3),
    ("filter", {"where": {"col": "carrier name", "op": "=", "value": "KESTREL"}, "mode": "remove"}, 5),
    ("delete_rows", {"rids": ["2", "3", "404"]}, 6),
    ("dedupe", {"keys": ["carrier name"]}, 6),
    ("dedupe", {"keys": None, "keep": "last"}, 8),
    ("sort", {"by": [{"col": "carrier name", "dir": "desc"}]}, 8),
    ("formula", {"name": "new", "expr": "id || 'x'", "after": "id"}, 8),
    ("split", {"col": "carrier name", "by": " ", "into": ["first", "second"]}, 8),
    ("merge_columns", {"cols": ["id", "select"], "sep": "-", "name": "both"}, 8),
    ("text", {"fn": "upper", "cols": ["id"]}, 8),  # already upper case: written anew, yet nothing reads differently
]


@pytest.mark.parametrize("op, params, left", NO_CELLS, ids=[f"{op}-{n}" for n, (op, _, _) in enumerate(NO_CELLS)])
def test_steps_that_leave_every_remaining_cell_as_it_was_change_no_rows(case, texts, op, params, left):
    seen = engine.preview(case, texts, op, params)
    assert seen["ok"] is True and (seen["changed"], seen["examples"]) == (0, [])
    assert (seen["rows_before"], seen["rows_after"]) == (8, left)
    if op != "rename":  # the check of its own follows cells by column name, which a rename changes
        previewed(case, texts, op, params)


def test_typed_columns_are_compared_as_values(case, typed):
    convert = {"set": [{"col": "weight", "expr": "weight * 0.5"}, {"col": "uom", "expr": "'kg'"}], "where": {"col": "uom", "op": "=", "value": "lb"}}
    seen = previewed(case, typed, "update", convert)
    assert seen["changed"] == 3  # T4 weighs 0: half of it is 0 still, but its unit changes
    assert seen["examples"] == [
        {"rid": "2", "col": "uom", "before": "lb", "after": "kg"},
        {"rid": "7", "col": "weight", "before": 12.7, "after": 6.35},
    ]
    doubled = previewed(case, typed, "formula", {"name": "units", "expr": "units * 2"})
    assert doubled["changed"] == 4 and doubled["examples"][0] == {"rid": "2", "col": "units", "before": 5, "after": 10}
    assert previewed(case, typed, "formula", {"name": "units", "expr": "units * 1.0"})["changed"] == 0  # 5 and 5.0: the same number
    assert previewed(case, typed, "formula", {"name": "units", "expr": "units + 0.5"})["changed"] == 5
    assert previewed(case, typed, "fill", {"col": "units", "mode": "value", "value": "0"})["examples"] == [{"rid": "4", "col": "units", "before": None, "after": 0}]
    assert previewed(case, typed, "map_values", {"col": "units", "map": {"5": "50", "": "1"}})["changed"] == 4
    later = previewed(case, typed, "update", {"set": [{"col": "day", "expr": "day + 1"}, {"col": "flag", "expr": "NOT flag"}], "where": {"col": "units", "op": ">", "value": 0}})
    assert later["changed"] == 3 and later["examples"] == [
        {"rid": "2", "col": "day", "before": "2026-03-09", "after": "2026-03-10"},
        {"rid": "5", "col": "flag", "before": True, "after": False},
    ]
    edited = previewed(case, typed, "edit_cells", {"edits": [{"rid": "3", "col": "seen", "value": "2026-03-10 08:00:00"}, {"rid": "3", "col": "units", "value": 0}]})
    assert edited["changed"] == 1 and edited["examples"] == [{"rid": "3", "col": "seen", "before": "2026-03-10 00:00:00", "after": "2026-03-10 08:00:00"}]


# ---------------------------------------------------------------- a new type: what reads differently, by hand

RETYPED = [
    # (cells, the new type, the cells afterwards, which of them read differently)
    (["12", " 12 ", "007", "1,234", "N/A", "", None, "12.0", "-5", "(5)", "$7", "0"], {"to": "int", "clean": True, "blanks": ["N/A"]},
     [12, 12, 7, 1234, None, None, None, 12, -5, -5, 7, 0], [0, 0, 1, 1, 1, 0, 0, 0, 0, 1, 1, 0]),
    (["12.50", "12", "0.5", "00.5", "1,234.5", "n/a", "   ", "45%", "1e3"], {"to": "decimal", "clean": True, "percent": True},
     [12.5, 12.0, 0.5, 0.5, 1234.5, None, None, 0.45, None], [0, 0, 0, 1, 1, 1, 0, 1, 1]),
    (["2026-03-15", "3/15/2026", "2026-3-5", "soon", None, "2026-03-15"], {"to": "date", "formats": ["%Y-%m-%d", "%m/%d/%Y"]},
     [date(2026, 3, 15), date(2026, 3, 15), date(2026, 3, 5), None, None, date(2026, 3, 15)], [0, 1, 0, 1, 0, 0]),
    (["2026-03-15 14:30:00", "2026-03-15", "3/15/2026 14:30", ""], {"to": "datetime", "formats": ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m/%d/%Y %H:%M"]},
     [datetime(2026, 3, 15, 14, 30), datetime(2026, 3, 15), datetime(2026, 3, 15, 14, 30), None], [0, 0, 1, 0]),
    (["yes", "No", "true", "maybe", None, "1"], "bool", [True, False, True, None, None, True], [0, 0, 0, 1, 0, 0]),
]


@pytest.mark.parametrize("values, spec, afterwards, flags", RETYPED, ids=["int", "decimal", "date", "datetime", "bool"])
def test_text_given_a_type_counts_the_cells_that_read_differently(case, values, spec, afterwards, flags):
    nid = add_table(case, "t", ["id", "v"], [[f"R{n}", value] for n, value in enumerate(values)])
    seen = engine.preview(case, nid, "set_types", {"columns": {"v": spec}})
    add_step(case, nid, "set_types", columns={"v": spec})
    assert column(case, nid, "v") == afterwards  # what the step really makes of the cells
    assert seen["ok"] is True and seen["changed"] == sum(flags)
    wanted = {str(n + 2) for n, flag in enumerate(flags) if flag}  # row identities: the header is row 1
    assert {example["rid"] for example in seen["examples"]} <= wanted and len(seen["examples"]) == min(5, len(wanted))
    for example in seen["examples"]:
        at = int(example["rid"]) - 2
        assert (example["col"], example["before"], example["after"]) == ("v", values[at], cell(afterwards[at]))
    lost = sum(1 for value, after in zip(values, afterwards) if after is None and value is not None and value.strip() and value != "N/A")
    assert sum(seen["lost"].values()) == lost  # every lost cell is also a changed one


def test_a_type_given_to_typed_columns(case, typed):
    def changed(columns: dict) -> dict:
        return engine.preview(case, typed, "set_types", {"columns": columns})

    assert changed({"units": "decimal"})["changed"] == 0  # 5 -> 5.0
    whole = changed({"weight": "int"})
    assert whole["changed"] == 3 and whole["examples"] == [  # 12.7 is rounded to 13 twice, 2.5 to 2 (or 3); 12.0 and 0 stay
        {"rid": "2", "col": "weight", "before": 12.7, "after": 13},
        {"rid": "6", "col": "weight", "before": 2.5, "after": column_after(case, typed, {"weight": "int"}, "weight")[4]},
    ]
    assert changed({"day": "datetime"})["changed"] == 0  # the same day, now with a time of 00:00
    days = changed({"seen": "date"})
    assert days["changed"] == 3 and days["examples"][0] == {"rid": "2", "col": "seen", "before": "2026-03-09 14:30:00", "after": "2026-03-09"}
    assert changed({"units": "text", "weight": "text", "day": "text", "flag": "text"})["changed"] == 0  # written as they were
    flags = changed({"units": "bool"})
    assert flags["changed"] == 5 and flags["examples"][0] == {"rid": "2", "col": "units", "before": 5, "after": True}
    assert changed({"uom": "text", "id": "text"}) | {"sample": None, "columns": None} == {
        "ok": True, "rows_before": 6, "rows_after": 6, "columns": None, "sample": None, "changed": 0, "examples": [], "lost": {},
    }  # fmt: skip


def column_after(case, nid, columns: dict, name: str) -> list:
    sid = add_step(case, nid, "set_types", columns=columns)
    values = column(case, nid, name)
    steps.delete_step(case, nid, sid)
    return values


# ---------------------------------------------------------------- shape, failures, many rows, the lane


def test_a_step_that_does_not_work_has_no_count(case, texts):
    for op, params in [("formula", {"name": "id", "expr": "nope + 1"}), ("text", {"fn": "upper", "cols": ["gone"]}), ("wobble", {})]:
        seen = engine.preview(case, texts, op, params)
        assert seen["ok"] is False and seen["error"] and (seen["changed"], seen["examples"]) == (None, [])
        assert (seen["rows_before"], seen["rows_after"], seen["columns"], seen["sample"]) == (8, None, None, [])
    breaks = engine.preview(case, texts, "formula", {"name": "id", "expr": "CAST(\"Größe\" AS INTEGER) / CAST(id AS INTEGER)"})
    assert breaks["ok"] is False and (breaks["changed"], breaks["examples"]) == (None, [])  # binds, fails on the data


def test_empty_and_one_row_tables(case):
    empty = add_table(case, "empty", ["a", "b"], [])
    seen = engine.preview(case, empty, "text", {"fn": "upper"})
    assert seen["ok"] is True and (seen["rows_before"], seen["rows_after"], seen["changed"], seen["examples"]) == (0, 0, 0, [])
    one = add_table(case, "one", ["a", "b", "c"], [["x", "y", "Z"]])
    seen = previewed(case, one, "text", {"fn": "upper"})
    assert seen["changed"] == 1 and seen["examples"] == [{"rid": "2", "col": "a", "before": "x", "after": "X"}]  # one row gives one example


def test_over_http_the_answer_carries_both_fields(client):
    cid = client.post("/api/cases", json={"name": "Preview"}).json()["case"]["id"]
    nid = add_table(cases.get(cid), NASTY, COLUMNS, ROWS)
    path = f"/api/cases/{cid}/nodes/{nid}/steps/preview"
    rev = client.get(f"/api/cases/{cid}/state").json()["rev"]
    answer = client.post(path, json={"op": "map_values", "params": {"col": "it's", "map": {"N/A": "", "n/a": ""}}}, headers={"X-Lane": "preview"})
    seen = answer.json()
    assert answer.status_code == 200 and set(seen) == {"ok", "rows_before", "rows_after", "columns", "sample", "changed", "examples"}
    assert (seen["rows_before"], seen["rows_after"], seen["changed"]) == (8, 8, 4)
    assert seen["examples"] == [{"rid": "2", "col": "it's", "before": "N/A", "after": None}, {"rid": "3", "col": "it's", "before": "n/a", "after": None}]
    failed = client.post(path, json={"op": "fill", "params": {"col": "nope", "mode": "down"}}).json()
    assert failed["ok"] is False and failed["changed"] is None and failed["examples"] == []
    assert client.get(f"/api/cases/{cid}/state").json()["rev"] == rev  # nothing was saved


def test_with_more_changed_cells_than_are_drawn_the_count_stays_exact_and_the_kinds_are_ranked(case):
    kinds = [("A ", 3000), ("B  b", 2000), (" C", 900), ("ok", 100)]
    cells = [text for text, count in kinds for _ in range(count)]
    cells = [cells[(n * 3571) % len(cells)] for n in range(len(cells))]  # well mixed: 3571 is prime to 6,000
    nid = add_table(case, "many", ["id", "c"], [[f"R{n}", text] for n, text in enumerate(cells)])
    assert Counter(column(case, nid, "c")) == dict(kinds)
    seen = engine.preview(case, nid, "text", {"fn": "clean", "cols": ["c"]})
    assert seen["changed"] == 5900 > engine.EXAMPLE_POOL and seen["rows_after"] == 6000
    assert [(example["before"], example["after"]) for example in seen["examples"]] == [("A ", "A"), ("B  b", "B b"), (" C", "C")]
    for example in seen["examples"]:
        assert cells[int(example["rid"]) - 2] == example["before"] and example["col"] == "c"
    assert seen == engine.preview(case, nid, "text", {"fn": "clean", "cols": ["c"]})  # the same draw every time


def test_a_newer_preview_stops_one_that_is_comparing_cells(case, monkeypatch):
    """The comparison runs on the lane's cursor like the rest of the preview. Left alone it takes
    more than fifteen seconds here (measured: a costly formula over 200,000 rows), while the first
    twenty rows cost nothing."""
    nid = nodes.add_node(case, "sql", [], {"sql": "select range as n from range(200000)"})
    comparing, real = threading.Event(), engine._changes

    def changes(*args):
        comparing.set()
        return real(*args)

    monkeypatch.setattr(engine, "_changes", changes)
    costly = {"name": "n", "expr": "list_sum(list_transform(range(50000), x -> x % (n + 7)))"}
    older = Background(lambda: engine.preview(case, nid, "formula", costly, "preview"))
    assert comparing.wait(20)
    newer = engine.preview(case, nid, "formula", {"name": "n", "expr": "n + 1"}, "preview")
    assert newer["ok"] is True and newer["changed"] == 200000 and newer["examples"][0]["after"] == newer["examples"][0]["before"] + 1
    assert isinstance(older.done().error, Cancelled) and older.seconds < 8


# ---------------------------------------------------------------- the practice case, against the file itself


@pytest.fixture(scope="module")
def shipments_file() -> tuple[list[str], list[list[str]]]:
    with open(PRACTICE / "shipments.csv", newline="", encoding="utf-8") as handle:
        header, *rows = list(csv.reader(handle))
    return header, rows


def test_the_practice_case_counts_match_the_file(case, shipments_file):
    header, rows = shipments_file
    nid = add_table(case, "shipments", header, rows)
    at = {name: header.index(name) for name in header}
    assert len(rows) == 24070

    def tidy(text: str) -> str:
        return " ".join(text.split())

    untidy = [row for row in rows if any(tidy(row[at[name]]) != row[at[name]] for name in ("carrier", "status"))]
    seen = engine.preview(case, nid, "text", {"fn": "clean", "cols": ["carrier", "status"]})
    assert seen["changed"] == len(untidy) > 0 and (seen["rows_before"], seen["rows_after"]) == (24070, 24070)
    kinds = Counter((name, row[at[name]], tidy(row[at[name]])) for row in rows for name in ("carrier", "status") if tidy(row[at[name]]) != row[at[name]])
    assert [(e["col"], e["before"], e["after"]) for e in seen["examples"]] == [kind for kind, _ in kinds.most_common(5)]
    for example in seen["examples"]:
        assert rows[int(example["rid"]) - 2][at[example["col"]]] == example["before"]

    lower = [row for row in rows if row[at["status"]].lower() == "delivered" and row[at["status"]] != "Delivered"]
    replaced = engine.preview(case, nid, "replace", {"cols": ["status"], "find": "delivered", "with": "Delivered"})
    assert replaced["changed"] == len(lower) > 0

    costs = [row[at["freight_cost"]] for row in rows]
    assert all(text == "N/A" or (text.startswith("$") and float(text[1:]) >= 0) for text in costs)  # no cost is a plain number
    cost = {"freight_cost": {"to": "decimal", "clean": True, "blanks": ["N/A"]}}
    priced = engine.preview(case, nid, "set_types", {"columns": cost})
    assert priced["changed"] == 24070 and priced["lost"] == {} and len(priced["examples"]) == 5  # "$5.00" reads 5.0, "N/A" turns blank
    for example in priced["examples"]:
        was = costs[int(example["rid"]) - 2]
        assert example == {"rid": example["rid"], "col": "freight_cost", "before": was, "after": None if was == "N/A" else float(was[1:])}

    steps.add_step(case, nid, "set_types", {"columns": {"weight": "decimal", **cost}})
    pounds = [row for row in rows if row[at["weight_uom"]] == "lb" and float(row[at["weight"]]) != 0]
    convert = {"set": [{"col": "weight", "expr": "weight * 0.4536"}], "where": {"col": "weight_uom", "op": "=", "value": "lb"}}
    converted = engine.preview(case, nid, "update", convert)
    assert converted["changed"] == len(pounds) > 0
    for example in converted["examples"]:
        was = float(rows[int(example["rid"]) - 2][at["weight"]])
        assert example["before"] == was and example["after"] == pytest.approx(was * 0.4536) and example["col"] == "weight"
