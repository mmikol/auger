"""The Calculate additions (ops-gap W1-W4, D1-D6, C1-C4) through the HTTP endpoints, and what the
catalog tells the page about them: every new option is a listed choice with a plain label, every
step is previewed, added, edited, switched off and undone, on the awkward table, on an empty one
and on a single row."""

from __future__ import annotations

import pytest

from app import catalog, steps
from tests.helpers import add_table
from tests.qa.texts import banned
from tests.verification.ops.test_ops_kit import HEADER, ROWS, TYPES, awkward  # noqa: F401 - awkward is a fixture

BIG = {"col": "val", "op": ">", "value": 4}
BY_DAY = [{"col": "day", "dir": "asc"}]

# (op, settings, other settings the step is edited to), on the awkward table of the ops kit
STEPS = [
    ("moving", {"col": "val", "fn": "median", "n": 3, "centre": True}, {"col": "val", "fn": "max", "span": "time", "n": 30, "unit": "days", "order": BY_DAY, "partial": True}),
    ("shift", {"col": "txt", "fn": "first", "by": ["grp"]}, {"col": "txt", "fn": "nth", "n": 2, "order": BY_DAY}),
    ("rank", {"col": "val", "ties": "percent"}, {"col": "val", "ties": "groups", "n": 3, "by": ["grp"]}),
    ("running", {"col": "val", "fn": "median"}, {"col": "qty", "fn": "distinct", "by": ["grp"]}),
    ("share", {"col": "val", "fn": "sum", "by": ["grp"]}, {"col": "val", "fn": "median"}),
    ("date_part", {"col": "day", "part": "month_end"}, {"col": "day", "part": "day_of_year"}),
    ("date_diff", {"col": "day", "to": "due", "unit": "years"}, {"col": "day", "against": "today", "unit": "hours"}),
    ("date_add", {"col": "day", "n": 7}, {"col": "day", "amount": "column", "other": "qty", "unit": "months"}),
    ("date_text", {"col": "day", "format": "month"}, {"col": "day", "format": "custom", "pattern": "%d/%m/%y"}),
    ("math", {"col": "val", "fn": "times", "n": 2}, {"col": "val", "fn": "convert", "units": "kg_lb"}),
    ("random", {}, {"how": "whole", "low": 1, "high": 6, "seed": 3}),
    ("if_else", {"name": "size", "cases": [{"where": BIG, "then": "big"}, {"where": {"col": "val", "op": "is_blank"}, "then": {"col": "txt"}}], "otherwise": "small"},
     {"name": "size", "cases": [{"where": BIG, "then": {"expr": "val * 2"}}], "otherwise": {"col": "qty"}}),
]  # fmt: skip


def ok(answer) -> dict:
    assert answer.status_code == 200, answer.text
    return answer.json()


def page(client, base: str, nid: str) -> list:
    body = ok(client.get(f"{base}/nodes/{nid}/rows", params={"limit": 500}))
    return [body["columns"], body["rows"]]


@pytest.mark.parametrize("op, params, edited", STEPS, ids=[op for op, _, _ in STEPS])
def test_a_step_through_the_api(case, client, awkward, op, params, edited):
    base, steps_url = f"/api/cases/{case.id}", f"/api/cases/{case.id}/nodes/{awkward}/steps"
    before = page(client, base, awkward)
    seen = ok(client.post(f"{steps_url}/preview", json={"op": op, "params": params}))
    assert seen["ok"] and seen["rows_before"] == seen["rows_after"] == 10

    state = ok(client.post(steps_url, json={"op": op, "params": params}))
    sid, status = state["step_id"], state["nodes"][awkward]
    sentence = status["sentences"][sid]
    assert status["status"] == "ok" and status["rows"] == 10
    assert [column["name"] for column in status["columns"]] == [column["name"] for column in seen["columns"]]
    assert len(status["columns"]) == len(before[0]) + 1  # one new column, nothing else touched
    assert sentence == steps.describe({"op": op, "params": params}) and not banned(sentence) and len(sentence.split()) <= 14
    after = page(client, base, awkward)
    assert [row[0] for row in after[1]] == [row[0] for row in before[1]]

    ok(client.patch(f"{steps_url}/{sid}", json={"enabled": False}))
    assert page(client, base, awkward) == before
    ok(client.patch(f"{steps_url}/{sid}", json={"enabled": True}))
    assert page(client, base, awkward) == after

    changed = ok(client.patch(f"{steps_url}/{sid}", json={"params": edited}))
    assert changed["nodes"][awkward]["status"] == "ok" and changed["nodes"][awkward]["sentences"][sid] != sentence
    assert not banned(changed["nodes"][awkward]["sentences"][sid])
    assert page(client, base, awkward) != after
    for _ in range(4):  # the edit, on, off, the step itself
        ok(client.post(f"{base}/undo"))
    assert page(client, base, awkward) == before
    ok(client.post(f"{base}/redo"))
    assert page(client, base, awkward) == after


@pytest.mark.parametrize("op, params, edited", STEPS, ids=[op for op, _, _ in STEPS])
@pytest.mark.parametrize("rows", [0, 1])
def test_a_step_on_an_empty_table_and_on_a_single_row(case, client, op, params, edited, rows):
    nid = add_table(case, "small", HEADER, ROWS[:rows], types=TYPES)
    for settings in (params, edited):
        seen = ok(client.post(f"/api/cases/{case.id}/nodes/{nid}/steps/preview", json={"op": op, "params": settings}))
        assert seen["ok"], seen.get("error")
        state = ok(client.post(f"/api/cases/{case.id}/nodes/{nid}/steps", json={"op": op, "params": settings}))
        assert state["nodes"][nid]["status"] == "ok" and state["nodes"][nid]["rows"] == rows


def test_a_time_zone_and_a_count_since_1970_through_the_api(case, client):
    nid = add_table(case, "log", ["t"], [["1773585045"], ["1773588645"], [None]])
    steps_url = f"/api/cases/{case.id}/nodes/{nid}/steps"
    typed = ok(client.post(steps_url, json={"op": "set_types", "params": {"columns": {"t": {"to": "datetime", "unix": "s"}}}}))
    assert typed["nodes"][nid]["columns"][0]["family"] == "datetime"
    moved = ok(client.post(steps_url, json={"op": "time_zone", "params": {"col": "t", "from": "UTC", "to": "Asia/Kolkata", "name": "local"}}))
    assert moved["nodes"][nid]["sentences"][moved["step_id"]] == "Convert time zone of t: UTC to Asia/Kolkata as local"
    rows = ok(client.get(f"/api/cases/{case.id}/nodes/{nid}/rows"))["rows"]
    assert [row[-2:] for row in rows] == [["2026-03-15 14:30:45", "2026-03-15 20:00:45"], ["2026-03-15 15:30:45", "2026-03-15 21:00:45"], [None, None]]
    refused = client.post(steps_url, json={"op": "time_zone", "params": {"col": "t", "to": "Nowhere/City"}})
    assert refused.status_code == 400 and not banned(refused.json()["error"]["message"])


def test_a_mistake_in_a_formula_result_comes_back_in_plain_words(case, client, awkward):
    steps_url = f"/api/cases/{case.id}/nodes/{awkward}/steps"
    params = {"name": "x", "cases": [{"where": BIG, "then": {"expr": "no_such_column * 2"}}]}
    seen = ok(client.post(f"{steps_url}/preview", json={"op": "if_else", "params": params}))
    assert not seen["ok"] and "no_such_column" in seen["error"] and not banned(seen["error"])
    assert client.post(steps_url, json={"op": "if_else", "params": params}).status_code == 400


# ---------------------------------------------------------------- what the catalog tells the page

NEW_CHOICES = {  # (op, field): the values this wave added, each of which must be offered with a label
    ("moving", "fn"): ["min", "max", "count", "median", "spread"],
    ("moving", "span"): ["rows", "time"],
    ("moving", "unit"): ["minutes", "hours", "days", "weeks", "months"],
    ("shift", "fn"): ["first", "last", "nth"],
    ("rank", "ties"): ["percent", "cumulative", "groups"],
    ("running", "fn"): ["median", "product", "distinct"],
    ("share", "fn"): ["sum", "avg", "count", "min", "max", "median"],
    ("date_part", "part"): ["weekday_number", "day_of_year", "hour", "minute", "date", "hour_start", "year_start", "week_end", "month_end", "quarter_end", "year_end", "unix"],
    ("date_diff", "against"): ["today"],
    ("date_diff", "unit"): ["years", "hours", "minutes", "seconds"],
    ("date_add", "unit"): ["seconds", "minutes", "hours", "days", "weeks", "months", "years"],
    ("date_add", "amount"): ["number", "column"],
    ("math", "fn"): ["plus", "minus", "times", "divide", "remainder", "power", "sqrt", "ln", "log10", "exp", "sign", "negate", "convert"],
    ("math", "with"): ["number", "column"],
    ("random", "how"): ["unit", "whole", "bell"],
}  # fmt: skip
FINDS = {
    "rolling median": "moving", "window function": "moving", "last 7 days": "moving", "first_value": "shift", "nth value": "shift",
    "percent rank": "rank", "ntile": "rank", "cume_dist": "rank", "cumprod": "running", "group total": "share", "eomonth": "date_part",
    "end of month": "date_part", "date_trunc": "date_part", "epoch": "date_part", "hours between": "date_diff", "days since": "date_diff",
    "edate": "date_add", "dateadd": "date_add", "add days": "date_add", "add to date": "date_add", "strftime": "date_text",
    "format date": "date_text", "date as text": "date_text", "timezone": "time_zone", "at time zone": "time_zone", "utc to local": "time_zone",
    "case when": "if_else", "np.where": "if_else", "ifs": "if_else", "sqrt": "math", "modulo": "math", "divide": "math", "math": "math",
    "km to miles": "math", "rand": "random", "randbetween": "random", "random number": "random",
}  # fmt: skip


def test_the_route_lists_every_new_option_with_a_plain_label(client):
    body = client.get("/api/catalog").json()
    entries = {entry["op"]: entry for entry in body["steps"]}
    for (op, name), values in NEW_CHOICES.items():
        f = next(f for f in entries[op]["fields"] if f["name"] == name)
        offered = {option["value"]: option["label"] for option in f["options"]}
        assert set(values) <= set(offered), (op, name)
        assert all(offered[value] and not banned(offered[value]) and len(offered[value]) <= 30 for value in values), (op, name)
    for op in ("date_add", "date_text", "time_zone", "math", "random"):
        assert entries[op]["group"] == "Calculate" and steps.OPS.count(op) == 1
    kinds = {op: {f["name"]: f["kind"] for f in entries[op]["fields"]} for op in entries}
    assert kinds["if_else"] == {"name": "text", "cases": "cases", "otherwise": "result"}
    assert kinds["moving"] == {"col": "col", "fn": "choice", "span": "choice", "n": "number", "unit": "choice", "centre": "bool", "partial": "bool", "by": "cols", "order": "sort", "name": "text"}
    assert kinds["date_add"] == {"col": "col", "amount": "choice", "n": "number", "other": "col", "unit": "choice", "name": "text"}
    assert kinds["date_text"] == {"col": "col", "format": "choice", "pattern": "text", "name": "text"}
    assert kinds["time_zone"] == {"col": "col", "from": "choice", "to": "choice", "name": "text"}
    assert kinds["math"] == {"col": "col", "fn": "choice", "with": "choice", "n": "number", "other": "col", "units": "choice", "name": "text"}
    assert kinds["random"] == {"how": "choice", "low": "number", "high": "number", "mean": "number", "spread": "number", "seed": "number", "name": "text"}
    assert "cases" in catalog.FIELD_KINDS and "result" in catalog.FIELD_KINDS


def test_fields_show_only_while_their_choice_is_made():
    when = {(entry["op"], f["name"]): f["when"] for entry in catalog.STEPS for f in entry["fields"] if "when" in f}
    binary = ["plus", "minus", "times", "divide", "remainder", "power"]
    assert {key: value for key, value in when.items() if key[0] in ("moving", "shift", "rank", "date_add", "date_text", "math", "random")} == {
        ("moving", "unit"): {"span": "time"},
        ("shift", "n"): {"fn": ["prev", "next", "nth"]},
        ("rank", "n"): {"ties": "groups"},
        ("date_add", "n"): {"amount": "number"},
        ("date_add", "other"): {"amount": "column"},
        ("date_text", "pattern"): {"format": "custom"},
        ("math", "with"): {"fn": binary},
        ("math", "n"): {"fn": binary, "with": "number"},
        ("math", "other"): {"fn": binary, "with": "column"},
        ("math", "units"): {"fn": "convert"},
        ("random", "low"): {"how": "whole"},
        ("random", "high"): {"how": "whole"},
        ("random", "mean"): {"how": "bell"},
        ("random", "spread"): {"how": "bell"},
    }


@pytest.mark.parametrize("typed, wanted", FINDS.items())
def test_the_words_people_know_these_by_find_them(typed, wanted):
    found = [entry["op"] for entry in catalog.STEPS if typed in [entry["label"].lower(), *entry["synonyms"]]]
    assert found == [wanted]
    assert all(typed not in [entry["label"].lower(), *entry["synonyms"]] for entry in [*catalog.NODES, *catalog.VIEWS])
