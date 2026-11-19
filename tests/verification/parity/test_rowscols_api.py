"""The new steps and options of Rows, Columns and Clean through the API: previewed, added, said in
a short plain sentence, counted, switched off and on, changed, undone."""

from __future__ import annotations

import re

import pytest

from app import catalog, steps
from tests.helpers import add_table

HEADER = ["id", "name", "price", "qty", "day"]
ROWS = [
    ["a1", "Ann Lee", "10.5", "2", "2026-01-05"],
    ["a2", "bob ray", "7.25", "1", "2026-01-03"],
    ["a3", "Ann Lee", "10.5", "5", "2026-02-04"],
    ["a4", "Cy  Day", None, "3", None],
    ["a5", "bob ray", "1200", "8", "2026-11-30"],
    ["a6", None, "3", "3", "2026-01-01"],
]
TYPES = {"price": "decimal", "qty": "int", "day": "date"}
BANNED = re.compile(r"\b(tuple|predicate|cardinality|varchar|bigint|dedup|sha256|board|path)\b", re.I)  # formal operation terms are allowed

# (op, settings, other settings the step is changed to)
STEPS = [
    ("dedupe", {"keys": ["name"], "keep": "repeats"}, {"keys": ["name"], "keep": "singles"}),
    ("dedupe", {"keys": ["name"], "order": [{"col": "qty", "dir": "desc"}]}, {"keys": ["price"], "keep": "last", "order": [{"col": "day", "dir": "asc"}]}),
    ("top_rows", {"order": [{"col": "price", "dir": "desc"}, {"col": "qty", "dir": "asc"}], "n": 2}, {"order": [{"col": "qty", "dir": "asc"}], "n": 1, "by": ["name"]}),
    ("filter", {"where": {"col": "qty", "op": "<", "value_col": "price"}}, {"where": {"col": "price", "op": "=", "value_col": "qty"}, "mode": "remove"}),
    ("tidy_names", {"style": "upper", "cols": ["id", "name"]}, {"map": {"id": "Key"}}),
    ("round", {"cols": {"families": ["int", "decimal"]}, "places": 0}, {"cols": ["price"], "places": 1, "name": "r"}),
    ("clip", {"cols": ["price", "qty"], "high": 4}, {"cols": ["qty"], "low": 2}),
    ("pad", {"cols": ["id", "qty"], "width": 4}, {"cols": ["id"], "width": 3, "side": "right", "with": "."}),
    ("fill", {"cols": ["price", "qty"], "mode": "common"}, {"cols": ["name", "day"], "mode": "down"}),
    ("date_part", {"cols": ["day"], "part": "month"}, {"cols": ["day"], "part": "year", "name": "y"}),
    ("text_length", {"cols": ["id", "name"]}, {"cols": ["name"], "name": "long"}),
    ("formula", {"name": "a", "expr": "qty * 2", "more": [{"name": "b", "expr": "price / 2"}]}, {"to": "each", "cols": ["price", "qty"], "expr": "value * 2", "suffix": "_x2"}),
    ("formula", {"to": "each", "cols": {"families": ["text"]}, "expr": "upper(value)"}, {"to": "each", "cols": ["name"], "expr": "lower(value)"}),
    ("extract", {"col": "name", "part": "first", "n": 3}, {"col": "name", "part": "pattern", "pattern": "[A-Z][a-z]+", "name": "word"}),
    ("extract", {"col": "name", "part": "from", "start": 2, "length": 2}, {"col": "name", "part": "all", "pattern": "[a-z]", "sep": ""}),
    ("text", {"cols": ["name"], "fn": "sentence"}, {"fn": "upper"}),
    ("replace", {"find": "ab", "with": "xy", "mode": "chars"}, {"cols": ["name"], "find": " ", "with": "", "mode": "chars"}),
    ("split", {"col": "name", "mode": "pattern", "pattern": "\\s+", "into": ["first", "last"]}, {"col": "name", "mode": "width", "width": 2, "into": ["p", "q", "r"]}),
    ("encode", {"cols": ["name"], "fn": "base64"}, {"cols": ["name", "id"], "fn": "hex", "name": "hex"}),
    ("similar", {"col": "name", "against": "text", "text": "ann lee"}, {"col": "name", "to": "id", "how": "score", "name": "close"}),
    ("number_text", {"cols": ["price"]}, {"cols": ["price", "qty"], "places": 0, "thousands": False, "before": "$", "name": "t"}),
    ("make_id", {}, {"how": "random", "name": "uid"}),
]  # fmt: skip
ROW_CHANGING = ("dedupe", "top_rows", "filter")


def ok(answer) -> dict:
    assert answer.status_code == 200, answer.text
    return answer.json()


@pytest.fixture
def nid(case) -> str:
    return add_table(case, "people", HEADER, ROWS, types=TYPES)


def page(client, base: str, nid: str) -> list:
    body = ok(client.get(f"{base}/nodes/{nid}/rows", params={"limit": 500}))
    return [body["columns"], body["rows"]]


@pytest.mark.parametrize("op, params, edited", STEPS, ids=[f"{op}{i}" for i, (op, _, _) in enumerate(STEPS)])
def test_a_step_through_the_api(case, client, nid, op, params, edited):
    base, url = f"/api/cases/{case.id}", f"/api/cases/{case.id}/nodes/{nid}/steps"
    before = page(client, base, nid)
    seen = ok(client.post(f"{url}/preview", json={"op": op, "params": params}))
    assert seen["ok"], seen.get("error")
    assert seen["rows_before"] == len(ROWS) and seen["columns"]

    state = ok(client.post(url, json={"op": op, "params": params}))
    sid, status = state["step_id"], state["nodes"][nid]
    saved = next(step for step in state["recipe"]["nodes"][nid]["steps"] if step["id"] == sid) if "recipe" in state else case.recipe["nodes"][nid]["steps"][-1]
    sentence = status["sentences"][sid]
    assert status["status"] == "ok" and status["rows"] == seen["rows_after"]
    assert [column["name"] for column in status["columns"]] == [column["name"] for column in seen["columns"]]
    assert sentence == steps.describe(saved) and not BANNED.search(sentence), sentence
    assert len(sentence.split()) <= 16 and sentence[0].isupper() and not sentence.endswith(".")
    after = page(client, base, nid)
    assert after != before
    effect = ok(client.get(f"{url}/effects"))["effects"][sid]
    assert effect["rows_before"] == len(ROWS) and effect["rows_after"] == len(after[1])
    if op in ROW_CHANGING:
        assert len(after[1]) < len(ROWS) and {row[0] for row in after[1]} < {row[0] for row in before[1]}
    else:
        assert [row[0] for row in after[1]] == [row[0] for row in before[1]]  # the same rows, in the same order

    off = ok(client.patch(f"{url}/{sid}", json={"enabled": False}))
    assert off["nodes"][nid]["status"] == "ok" and page(client, base, nid) == before
    ok(client.patch(f"{url}/{sid}", json={"enabled": True}))
    assert page(client, base, nid) == after
    changed = ok(client.patch(f"{url}/{sid}", json={"params": edited}))
    assert changed["nodes"][nid]["status"] == "ok" and page(client, base, nid) not in (before, after)
    ok(client.post(f"{base}/undo"))
    assert page(client, base, nid) == after
    ok(client.delete(f"{url}/{sid}"))
    assert page(client, base, nid) == before


def test_what_is_refused_comes_back_in_words(case, client, nid):
    url = f"/api/cases/{case.id}/nodes/{nid}/steps"
    wrong = [
        ("dedupe", {"keep": "some"}), ("top_rows", {"n": 2}), ("filter", {"where": {"col": "name", "op": ">", "value_col": "qty"}}),
        ("tidy_names", {"style": "snake"}), ("round", {"cols": {"families": ["bool"]}}), ("formula", {"to": "each", "expr": "value +"}),
        ("extract", {"col": "name", "part": "pattern", "pattern": "("}), ("replace", {"find": "abc", "with": "x", "mode": "chars"}),
        ("split", {"col": "name", "mode": "width", "into": ["a"]}), ("encode", {"cols": ["name"], "fn": "zip"}),
        ("similar", {"col": "name", "against": "text"}), ("number_text", {"cols": ["name"]}), ("make_id", {"cols": ["nowhere"]}),
    ]  # fmt: skip
    for op, params in wrong:
        answer = client.post(url, json={"op": op, "params": params})
        assert answer.status_code == 400, (op, answer.text)
        message = answer.json()["error"]["message"]
        assert message and not BANNED.search(message) and "Traceback" not in message, message
        shown = ok(client.post(f"{url}/preview", json={"op": op, "params": params}))
        if op != "tidy_names":  # names that are tidy already preview as they are; only saving a step that does nothing is refused
            assert shown["ok"] is False and shown["error"]
    assert case.recipe["nodes"][nid]["steps"][-1]["op"] == "set_types"  # nothing was saved


def test_the_catalog_route_carries_the_new_steps(client):
    body = ok(client.get("/api/catalog"))
    found = {entry["op"]: entry for entry in body["steps"]}
    for op, group in {"tidy_names": "Columns", "encode": "Columns", "similar": "Columns", "number_text": "Columns", "make_id": "Calculate"}.items():
        assert found[op]["group"] == group and found[op]["label"] and found[op]["synonyms"] and found[op]["fields"]
        assert found[op] == catalog.step(op)
    when = {field["name"]: field["when"] for field in found["extract"]["fields"] if "when" in field}
    assert when["find"] == {"part": ["before", "after", "between"]} and when["n"] == {"part": ["first", "last"]} and when["end"] == {"part": "between"}
    more = next(field for field in found["formula"]["fields"] if field["name"] == "more")
    assert more["kind"] == "sets" and more["new_column"] is True and more["optional"] is True
