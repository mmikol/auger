"""Every operation of SPEC 15 through the HTTP endpoints: added, previewed (with its count),
switched off and on, edited, read as the table stood after it, undone and redone; on the awkward
table, on an empty table and on a single row. And what the catalog says about them."""

from __future__ import annotations

import pytest

from app import catalog, nodes, steps
from tests.helpers import add_table, table
from tests.qa.texts import banned
from tests.verification.ops.test_ops_kit import HEADER, ROWS, TYPES, awkward  # noqa: F401 - awkward is a fixture

BIG = {"col": "val", "op": ">", "value": 4}

# (op, settings, other settings the step is edited to), on the awkward table of the kit
STEPS = [
    ("running", {"col": "val", "by": ["grp"], "order": [{"col": "day", "dir": "asc"}]}, {"col": "qty", "fn": "pct"}),
    ("number_rows", {}, {"by": ["grp"], "order": [{"col": "day", "dir": "desc"}], "name": "n"}),
    ("moving", {"col": "val", "n": 2}, {"col": "val", "n": 3, "fn": "sum"}),
    ("shift", {"col": "txt"}, {"col": "txt", "fn": "next", "n": 2}),
    ("change", {"col": "val"}, {"col": "val", "fn": "percent", "by": ["grp"]}),
    ("rank", {"col": "val"}, {"col": "val", "dir": "asc", "ties": "dense", "by": ["grp"]}),
    ("top_rows", {"col": "val", "n": 3}, {"col": "val", "n": 1, "which": "bottom", "by": ["grp"]}),
    ("share", {"col": "val"}, {"col": "val", "fn": "diff", "by": ["grp"]}),
    ("scale", {"col": "val"}, {"col": "val", "how": "spread"}),
    ("flag_unusual", {"col": "val", "k": 1}, {"col": "val", "how": "fence"}),
    ("sample", {"n": 4}, {"how": "percent", "n": 50, "seed": 9, "by": ["grp"]}),
    ("keep_frequent", {"col": "grp", "n": 1}, {"col": "qty", "n": 2}),
    ("bands", {"col": "val"}, {"col": "val", "how": "edges", "edges": [0, 5]}),
    ("date_part", {"col": "day", "part": "week"}, {"col": "day", "part": "quarter_start"}),
    ("date_diff", {"col": "day", "to": "due"}, {"col": "day", "against": "date", "date": "2026-06-30", "unit": "months"}),
    ("if_else", {"name": "size", "where1": BIG, "then1": "big", "otherwise": "small"}, {"name": "size", "where1": BIG, "then1": 1}),
    ("round", {"col": "val", "places": 0}, {"col": "val", "fn": "ceil", "multiple": 4}),
    ("clip", {"col": "val", "low": 0, "high": 6}, {"col": "val", "high": 1}),
    ("extract", {"col": "txt", "find": "-"}, {"col": "txt", "part": "after", "find": "-"}),
    ("text_flag", {"col": "txt", "find": "x"}, {"col": "txt", "how": "ends", "find": "2"}),
    ("text_length", {"col": "txt"}, {"col": "id"}),
    ("pad", {"col": "id", "width": 5}, {"col": "id", "width": 4, "with": "*", "side": "right"}),
    ("across", {"cols": ["val", "qty"]}, {"cols": ["val", "qty"], "fn": "max"}),
    ("fill", {"col": "qty", "mode": "median", "by": ["grp"]}, {"col": "qty", "mode": "common"}),
]
# (kind, settings, other settings the table is changed to)
TABLES = [
    ("pivot", {"rows": ["grp"], "columns": {"col": "qty"}, "value": {"agg": "sum", "col": "val"}, "more": [{"agg": "count"}], "total_row": True, "total_col": True},
     {"rows": ["grp"], "columns": {"col": "qty"}, "value": {"agg": "count"}, "show": "row"}),
    ("describe", {}, {"columns": ["val", "txt"]}),
    ("relate", {}, {"columns": ["qty", "val"]}),
    ("count_values", {"columns": ["grp"]}, {"columns": ["grp", "qty"]}),
    ("transpose", {}, {"names": "id"}),
    ("explode", {"col": "txt", "by": "-"}, {"col": "txt", "by": "2"}),
]  # fmt: skip
NEW_STEPS = sorted({op for op, _, _ in STEPS} - {"fill"})


def ok(answer) -> dict:
    assert answer.status_code == 200, answer.text
    return answer.json()


def page(client, base: str, nid: str, at: str | None = None) -> list:
    body = ok(client.get(f"{base}/nodes/{nid}/rows", params={"limit": 500, **({"at": at} if at else {})}))
    return [body["columns"], body["rows"]]


def test_the_lists_above_cover_every_operation_of_the_wave():
    old = {"set_types", "rename", "drop_columns", "keep_columns", "reorder_columns", "edit_cells", "delete_rows", "filter", "replace",
           "map_values", "text", "fill", "split", "merge_columns", "formula", "update", "dedupe", "sort"}  # fmt: skip
    assert set(NEW_STEPS) <= set(steps.OPS) - old and len(NEW_STEPS) == 23  # later steps: tests/verification/parity
    assert {kind for kind, _, _ in TABLES} == set(nodes.KINDS) - {"source", "join", "append", "group", "unpivot", "sql"} - {"lookup", "sequence", "blank", "branch"} - {"python"}


@pytest.mark.parametrize("op, params, edited", STEPS, ids=[op for op, _, _ in STEPS])
def test_a_step_through_the_api(case, client, awkward, op, params, edited):
    base, steps_url = f"/api/cases/{case.id}", f"/api/cases/{case.id}/nodes/{awkward}/steps"
    before = page(client, base, awkward)

    seen = ok(client.post(f"{steps_url}/preview", json={"op": op, "params": params}))
    assert seen["ok"] and seen["rows_before"] == 10 and seen["rows_after"] is not None and seen["columns"]

    state = ok(client.post(steps_url, json={"op": op, "params": params}))
    sid = state["step_id"]
    status = state["nodes"][awkward]
    sentence = status["sentences"][sid]
    assert status["status"] == "ok" and status["rows"] == seen["rows_after"]
    assert [column["name"] for column in status["columns"]] == [column["name"] for column in seen["columns"]]
    assert sentence == steps.describe({"op": op, "params": params}) and not banned(sentence)
    assert len(sentence.split()) <= 14 and sentence in state["history"]["undo_label"]
    after = page(client, base, awkward)
    assert after != before
    effect = ok(client.get(f"{steps_url}/effects"))["effects"][sid]
    assert effect["rows_before"] == 10 and effect["rows_after"] == len(after[1]) and effect["sentence"] == sentence
    if op in steps.ROW_CHANGING:
        assert len(after[1]) < 10 and {row[0] for row in after[1]} < {row[0] for row in before[1]}
    else:
        assert [row[0] for row in after[1]] == [row[0] for row in before[1]]  # the same rows, in the same order

    off = ok(client.patch(f"{steps_url}/{sid}", json={"enabled": False}))
    assert off["nodes"][awkward]["status"] == "ok" and page(client, base, awkward) == before
    ok(client.patch(f"{steps_url}/{sid}", json={"enabled": True}))
    assert page(client, base, awkward) == after

    changed = ok(client.patch(f"{steps_url}/{sid}", json={"params": edited}))
    assert changed["nodes"][awkward]["status"] == "ok" and changed["nodes"][awkward]["sentences"][sid] != sentence
    other = page(client, base, awkward)
    assert other != after and other != before

    later = ok(client.post(steps_url, json={"op": "sort", "params": {"by": [{"col": "id", "dir": "desc"}]}}))["step_id"]
    assert page(client, base, awkward, at=sid) == other and page(client, base, awkward, at=later) != other
    first = case.recipe["nodes"][awkward]["steps"][0]["id"]
    assert page(client, base, awkward, at=first) == before

    for _ in range(5):  # the sort, the edit, on, off, the step itself
        ok(client.post(f"{base}/undo"))
    assert page(client, base, awkward) == before and len(case.recipe["nodes"][awkward]["steps"]) == 1
    ok(client.post(f"{base}/redo"))
    assert page(client, base, awkward) == after
    for _ in range(3):
        ok(client.post(f"{base}/redo"))
    assert page(client, base, awkward) == other
    ok(client.delete(f"{steps_url}/{sid}"))
    assert [row[1:] for row in sorted(page(client, base, awkward)[1], key=lambda row: int(row[0]))] == [row[1:] for row in before[1]]


@pytest.mark.parametrize("op, params, edited", STEPS, ids=[op for op, _, _ in STEPS])
@pytest.mark.parametrize("rows", [0, 1])
def test_a_step_on_an_empty_table_and_on_a_single_row(case, client, op, params, edited, rows):
    nid = add_table(case, "small", HEADER, ROWS[:rows], types=TYPES)
    for settings in (params, edited):
        seen = ok(client.post(f"/api/cases/{case.id}/nodes/{nid}/steps/preview", json={"op": op, "params": settings}))
        assert seen["ok"], seen.get("error")
        state = ok(client.post(f"/api/cases/{case.id}/nodes/{nid}/steps", json={"op": op, "params": settings}))
        assert state["nodes"][nid]["status"] == "ok" and state["nodes"][nid]["rows"] == seen["rows_after"] <= rows


@pytest.mark.parametrize("kind, params, edited", TABLES, ids=[kind for kind, _, _ in TABLES])
def test_a_table_through_the_api(case, client, awkward, kind, params, edited):
    base = f"/api/cases/{case.id}"
    seen = ok(client.post(f"{base}/nodes/preview", json={"kind": kind, "inputs": [awkward], "params": params}))
    state = ok(client.post(f"{base}/nodes", json={"kind": kind, "inputs": [awkward], "params": params}))
    nid = state["id"]
    status = state["nodes"][nid]
    assert status["status"] == "ok" and status["rows"] > 0 and not banned(str(state["recipe"]["nodes"][nid]["name"]))
    made = page(client, base, nid)
    assert len(made[1]) == status["rows"] and len({row[0] for row in made[1]}) == len(made[1])  # every row has its own identity
    assert [column["name"] for column in seen["columns"]] == [column["name"] for column in status["columns"]]

    ok(client.patch(f"{base}/nodes/{nid}", json={"params": edited}))
    other = page(client, base, nid)
    assert other != made
    step = ok(client.post(f"{base}/nodes/{nid}/steps", json={"op": "sort", "params": {"by": [{"col": other[0][0]["name"], "dir": "desc"}]}}))
    assert step["nodes"][nid]["status"] == "ok"
    exported = client.get(f"{base}/nodes/{nid}/export", params={"format": "csv"})
    assert exported.status_code == 200 and len(exported.text.strip().splitlines()) == len(other[1]) + 1

    ok(client.post(f"{base}/undo"))
    ok(client.post(f"{base}/undo"))
    assert page(client, base, nid) == made
    ok(client.post(f"{base}/undo"))
    assert nid not in ok(client.get(f"{base}/state"))["recipe"]["nodes"]
    ok(client.post(f"{base}/redo"))
    assert page(client, base, nid) == made

    changed = ok(client.post(f"{base}/nodes/{awkward}/steps", json={"op": "filter", "params": {"where": {"col": "grp", "op": "=", "value": "A"}}}))
    assert changed["nodes"][nid]["status"] in ("ok", "pending") and page(client, base, nid) != made  # it follows the table it reads


@pytest.mark.parametrize("kind, params, edited", TABLES, ids=[kind for kind, _, _ in TABLES])
@pytest.mark.parametrize("rows", [0, 1])
def test_a_table_from_an_empty_table_and_from_a_single_row(case, client, kind, params, edited, rows):
    nid = add_table(case, "small", HEADER, ROWS[:rows], types=TYPES)
    for settings in (params, edited):
        answer = client.post(f"/api/cases/{case.id}/nodes", json={"kind": kind, "inputs": [nid], "params": settings})
        if kind == "pivot" and rows == 0:  # with row columns an empty pivot is an empty table
            assert ok(answer)["nodes"][ok(answer)["id"]]["rows"] == 0
        else:
            made = ok(answer)
            assert made["nodes"][made["id"]]["status"] == "ok"
            assert len(table(case, made["id"])) == made["nodes"][made["id"]]["rows"]


def test_the_catalog_describes_them_briefly_and_in_plain_words(client):
    body = ok(client.get("/api/catalog"))
    entries = [entry for entry in body["steps"] if entry["op"] in NEW_STEPS]
    entries += [entry for entry in body["nodes"] if entry["kind"] in {kind for kind, _, _ in TABLES}]
    assert len(entries) == 29
    for entry in entries:
        assert len(entry["label"].split()) <= 4 and len(entry["sentence"].split()) <= 7, entry["label"]
        said = [entry["label"], entry["sentence"]]  # the synonyms are search words ("case" finds Case when): tests/qa/test_identity.py reads them
        said += [text for f in entry["fields"] for text in [f["label"], *(option["label"] for option in f.get("options", []))]]
        assert not [text for text in said if banned(text)], entry["label"]
        assert all(len(f["label"].split()) <= 3 for f in entry["fields"]), entry["label"]
    pivot = catalog.node("pivot")
    assert pivot["label"] == "Pivot" and {"pivot table", "crosstab", "cross table"} <= set(pivot["synonyms"])
    kinds = {f["kind"] for entry in entries for f in entry["fields"]}
    assert kinds <= {"col", "cols", "text", "number", "bool", "choice", "filter", "list", "sort", "dims", "dim", "agg", "aggs",
                     "cases", "result"}  # nothing a form cannot draw yet (cases / result: step-form.js CasesField, ResultField)
