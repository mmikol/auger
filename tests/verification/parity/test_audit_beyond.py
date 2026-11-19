"""Audit of what goes beyond single operations (gap list section D) through the HTTP API: checks
the user sets, named values, saved formulas, copied steps, saved steps, the list of functions and
the note view - then the Python step and an Apple Numbers file, each once from end to end.

Expected rows are written out by hand for the small tables below.
"""

from __future__ import annotations

import datetime as dt
import warnings

import duckdb
import pytest

from app import engine
from tests.verification.parity.test_audit_kit import api, close, plain  # noqa: F401 - fixture

ODD = 'unit "price"'
HEADER = ["id", "k", "x", "s", "d", ODD]
ROWS = [
    ["1", "a", "10", "EU", "2026-01-31", "2"],
    ["2", "a", "-5", "US", "2026-02-01", "3"],
    ["3", "b", None, "eu", "2025-12-31", None],
    ["4", None, "7", "", "2024-02-29", "1.5"],
    ["5", "b", "7", "EU", None, "0"],
    ["6", "b", "7", "EU", None, "0"],
]


@pytest.fixture
def stock(api):
    return api.table("stock", HEADER, ROWS, {"x": "decimal", "d": "date", ODD: "decimal"})


def ids(api, nid, where=None) -> list[str]:
    if where is None:
        return api.col(nid, "id")
    api.step(nid, "filter", {"where": where})
    found = api.col(nid, "id")
    api.post("/undo")
    return found


# ====================================================================== checks

CHECKS = [
    ({"kind": "key", "cols": ["id"]}, ""),
    ({"kind": "key", "cols": ["k"]}, "123456"),  # one blank, a twice, b three times
    ({"kind": "key", "cols": ["k", "x"]}, "3456"),  # two rows with a blank, b / 7 twice
    ({"kind": "no_repeats", "cols": ["k"]}, "12356"),  # the row with a blank is not looked at
    ({"kind": "no_repeats", "cols": ["k", "x", "s"]}, "56"),
    ({"kind": "no_repeats", "cols": ["s"]}, "156"),  # eu is not EU
    ({"kind": "no_blanks", "cols": ["k", "x"]}, "34"),
    ({"kind": "no_blanks", "cols": ["s"]}, "4"),  # an empty cell is a blank
    ({"kind": "one_of", "col": "s", "values": ["EU", "US"]}, "3"),  # only filled cells are judged
    ({"kind": "one_of", "col": "x", "values": [7, 10]}, "2"),
    ({"kind": "between", "col": "x", "min": 0}, "2"),  # a blank passes
    ({"kind": "between", "col": "x", "min": -5, "max": 10}, ""),
    ({"kind": "between", "col": ODD, "max": 1.5}, "12"),
    ({"kind": "between", "col": "d", "min": "2025-01-01", "max": "2026-01-31"}, "24"),
    ({"kind": "formula", "where": {"col": "x", "op": ">", "value": 0}}, "23"),  # a blank answer fails
    ({"kind": "formula", "expr": "x > 0 or x is null"}, "2"),
    ({"kind": "formula", "expr": f'x * "unit ""price""" >= 0'}, "23"),
    ({"kind": "formula", "where": {"col": "x", "op": "<=", "value_col": ODD}}, "134"),  # 7 <= 0 fails twice more: see below
]  # fmt: skip


@pytest.mark.parametrize("check, failing", CHECKS)
def test_a_check_counts_the_rows_that_fail_and_hands_their_filter(api, stock, check, failing):
    if check.get("where", {}).get("value_col"):
        failing = "13456"  # 10 <= 2 no; -5 <= 3 yes; blank; 7 <= 1.5 no; 7 <= 0 no, twice
    api.post(f"/nodes/{stock}/user-checks", check)
    answer = api.get(f"/nodes/{stock}/user-checks")
    (result,) = answer["checks"]
    assert answer["rows"] == 6 and result["kind"] == check["kind"]
    assert result["status"] == ("fail" if failing else "pass") and result["failing"] == len(failing)
    assert (answer["passed"], answer["failed"]) == ((0, 1) if failing else (1, 0))
    if failing:
        assert ids(api, stock, result["filter"]) == list(failing)  # the ready filter shows exactly those rows
    else:
        assert result["filter"] is None


def test_row_counts(api, stock):
    for check in ({"kind": "row_count", "min": 1, "max": 5}, {"kind": "row_count", "min": 6}, {"kind": "row_count", "max": 6}, {"kind": "row_count", "min": 6, "max": 6}, {"kind": "row_count", "min": 7}):
        api.post(f"/nodes/{stock}/user-checks", check)
    answer = api.get(f"/nodes/{stock}/user-checks")
    assert [result["status"] for result in answer["checks"]] == ["fail", "pass", "pass", "pass", "fail"]
    assert all(result["failing"] is None and result["filter"] is None for result in answer["checks"])
    none = api.table("none", ["a"], [])
    for check in ({"kind": "row_count", "min": 1}, {"kind": "row_count", "max": 0}, {"kind": "key", "cols": ["a"]}, {"kind": "no_blanks", "cols": ["a"]}, {"kind": "formula", "expr": "a = 'x'"}):
        api.post(f"/nodes/{none}/user-checks", check)
    answer = api.get(f"/nodes/{none}/user-checks")
    assert answer["rows"] == 0 and [result["status"] for result in answer["checks"]] == ["fail", "pass", "pass", "pass", "pass"]


@pytest.mark.parametrize(
    "check",
    [
        {"kind": "row_count"}, {"kind": "row_count", "min": -1}, {"kind": "row_count", "min": 5, "max": 2}, {"kind": "row_count", "min": 1.5}, {"kind": "key", "cols": ["zz"]}, {"kind": "key", "cols": []},
        {"kind": "one_of", "col": "s", "values": []}, {"kind": "one_of", "col": "zz", "values": ["a"]}, {"kind": "between", "col": "x"}, {"kind": "between", "col": "x", "min": 5, "max": 1},
        {"kind": "between", "col": "d", "min": "2026-02-01", "max": "2026-01-01"}, {"kind": "between", "col": "d", "min": "soon"}, {"kind": "between", "col": "x", "min": "abc"}, {"kind": "nope"},
        {"kind": "formula", "expr": "x +"}, {"kind": "formula", "expr": "sum(x) > 1"}, {"kind": "formula", "expr": "zz > 1"}, {"kind": "formula"}, {"kind": "formula", "expr": "x > {nope}"}, {},
    ],
)  # fmt: skip
def test_a_check_that_cannot_be_read_is_refused_in_words(api, stock, check):
    api.refused("POST", f"/nodes/{stock}/user-checks", check)
    assert "checks" not in api.case.recipe["nodes"][stock]


def test_checks_build_nothing_follow_the_steps_and_are_read_at_a_step(api, stock):
    before = engine.hashes(api.case)[stock]
    for check in ({"kind": "key", "cols": ["k", "x"]}, {"kind": "no_blanks", "cols": ["s"]}, {"kind": "between", "col": "x", "min": 0}, {"kind": "row_count", "max": 3}):
        api.post(f"/nodes/{stock}/user-checks", check)
    assert engine.hashes(api.case)[stock] == before and api.status(stock)["status"] == "ok"
    read = lambda **at: [(r["status"], r["failing"]) for r in api.get(f"/nodes/{stock}/user-checks", **at)["checks"]]  # noqa: E731
    assert read() == [("fail", 4), ("fail", 1), ("fail", 1), ("fail", None)]
    keep = api.step(stock, "filter", {"where": {"col": "k", "op": "=", "value": "b"}})  # rows 3, 5, 6
    assert read() == [("fail", 3), ("pass", 0), ("pass", 0), ("pass", None)]
    drop = api.step(stock, "drop_columns", {"cols": ["x"]})
    answer = api.get(f"/nodes/{stock}/user-checks")
    assert [r["status"] for r in answer["checks"]] == ["error", "pass", "error", "pass"] and (answer["passed"], answer["failed"]) == (2, 2)
    assert all("x" in plain(r["error"]) for r in answer["checks"] if r["status"] == "error")
    assert api.status(stock)["status"] == "ok" and api.names(stock) == ["id", "k", "s", "d", ODD]  # a check never stops a table
    # as the table leaves each step
    # before the first step: all six rows, x still text there, which Between does not compare (defects-audit 5)
    assert read(at="start") == [("fail", 4), ("fail", 1), ("error", None), ("fail", None)]
    assert read(at=keep) == [("fail", 3), ("pass", 0), ("pass", 0), ("pass", None)]
    assert read(at=drop) == read()
    types = api.case.recipe["nodes"][stock]["steps"][0]["id"]
    assert read(at=types) == [("fail", 4), ("fail", 1), ("fail", 1), ("fail", None)]
    api.refused("GET", f"/nodes/{stock}/user-checks?at=s999")


def test_a_check_is_changed_removed_and_undone(api, stock):
    first = api.post(f"/nodes/{stock}/user-checks", {"kind": "no_blanks", "cols": ["k"], "junk": 1})["check_id"]
    assert api.case.recipe["nodes"][stock]["checks"] == [{"id": first, "kind": "no_blanks", "cols": ["k"]}]
    api.ok(api.client.patch(f"{api.base}/nodes/{stock}/user-checks/{first}", json={"kind": "one_of", "col": "k", "values": ["a"]}))
    assert api.get(f"/nodes/{stock}/user-checks")["checks"][0]["failing"] == 3
    api.refused("PATCH", f"/nodes/{stock}/user-checks/{first}", {"kind": "key", "cols": ["zz"]})
    api.refused("PATCH", f"/nodes/{stock}/user-checks/k999", {"kind": "key", "cols": ["id"]})
    api.refused("DELETE", f"/nodes/{stock}/user-checks/k999")
    api.post("/undo")
    assert api.case.recipe["nodes"][stock]["checks"][0]["kind"] == "no_blanks"
    api.ok(api.client.delete(f"{api.base}/nodes/{stock}/user-checks/{first}"))
    assert api.get(f"/nodes/{stock}/user-checks") == {"rows": None, "passed": 0, "failed": 0, "checks": []}
    api.post("/undo")
    assert api.get(f"/nodes/{stock}/user-checks")["checks"][0]["failing"] == 1


def test_many_repeated_values_cut_the_ready_filter_not_the_count(api):
    rows = [[str(i), str(i // 2)] for i in range(500)]  # 250 values, each twice
    nid = api.table("pairs", ["id", "v"], rows)
    api.post(f"/nodes/{nid}/user-checks", {"kind": "no_repeats", "cols": ["v"]})
    (result,) = api.get(f"/nodes/{nid}/user-checks")["checks"]
    assert result["failing"] == 500 and result["filter_cut"] is True and len(result["filter"]["value"]) == 200


# ====================================================================== named values


def put(api, path: str, body: dict) -> dict:
    return api.ok(api.client.put(api.base + path, json=body))


def new_column(api, nid, expr: str) -> list:
    api.step(nid, "formula", {"name": "f", "expr": expr})
    found = api.col(nid, "f")
    api.post("/undo")
    return found


@pytest.fixture
def named(api, stock):
    for name, kind, value in (("cut", "number", 5), ("region", "text", "EU"), ("day", "date", "2026-01-31"), ("regions", "list", ["EU", "US"]), ("col", "column", "x"), ("neg", "number", -0.5), ("quote", "text", "O'Brien \"x\" {cut}")):
        put(api, f"/values/{name}", {"kind": kind, "value": value})
    return stock


def test_a_named_value_stands_in_a_formula_as_what_it_is(api, named):
    assert new_column(api, named, "x > {cut}") == [True, False, None, True, True, True]
    assert new_column(api, named, "s = {region}") == [True, False, False, False, True, True]
    assert new_column(api, named, "d <= {day}") == [True, False, True, True, None, None]
    assert new_column(api, named, "s IN {regions}") == [True, True, False, False, True, True]
    assert new_column(api, named, "{col} * 2") == [20, -10, None, 14, 14, 14]
    assert new_column(api, named, "x + {neg}") == [9.5, -5.5, None, 6.5, 6.5, 6.5]
    assert new_column(api, named, "'{cut}' || {quote}")[0] == "{cut}O'Brien \"x\" {cut}"  # inside quotes it is text; a value is never read twice
    assert "nope" in api.refused_step(named, "formula", {"name": "f", "expr": "x > {nope}"})


def test_a_named_value_stands_in_the_fields_of_a_step(api, named):
    assert ids(api, named, {"col": "x", "op": ">", "value": {"named": "cut"}}) == list("1456")
    assert ids(api, named, {"col": "x", "op": ">", "value": "{cut}"}) == list("1456")
    assert ids(api, named, {"col": "s", "op": "in", "value": {"named": "regions"}}) == list("1256")
    assert ids(api, named, {"col": {"named": "col"}, "op": "<", "value": 0}) == ["2"]
    assert ids(api, named, {"col": "d", "op": "=", "value": {"named": "day"}}) == ["1"]
    assert ids(api, named, {"sql": "x > {cut} and s = {region}"}) == list("156")
    api.step(named, "clip", {"cols": ["{col}"], "high": "{cut}"})
    assert api.col(named, "x") == [5, -5, None, 5, 5, 5]
    assert "nope" in api.refused_step(named, "filter", {"where": {"col": "x", "op": ">", "value": {"named": "nope"}}})


def test_changing_renaming_and_removing_a_value(api, named):
    other = api.table("other", ["a"], [["1"]])
    sid = api.step(named, "filter", {"where": {"col": "x", "op": ">", "value": {"named": "cut"}}})
    api.post(f"/nodes/{named}/user-checks", {"kind": "between", "col": "x", "max": "{cut}"})
    assert api.recipe_step(named, sid)["params"]["where"]["value"] == {"named": "cut"}  # the recipe keeps the name
    hashes = engine.hashes(api.case)
    put(api, "/values/cut", {"kind": "number", "value": -10})
    assert ids(api, named) == list("12456") and engine.hashes(api.case)[named] != hashes[named] and engine.hashes(api.case)[other] == hashes[other]
    assert api.get(f"/nodes/{named}/user-checks")["checks"][0]["failing"] == 5
    used = {value["name"]: value["used"] for value in api.get("/values")["values"]}
    assert [use["node"] for use in used["cut"]] and all(use["node"] == named for use in used["cut"]) and used["region"] == []
    assert "cut" in api.refused("DELETE", "/values/cut")
    put(api, "/values/cut", {"kind": "number", "value": 8, "name": "cutoff"})
    assert api.recipe_step(named, sid)["params"]["where"]["value"] == {"named": "cutoff"} and ids(api, named) == ["1"]
    assert "cut" not in [value["name"] for value in api.get("/values")["values"]]
    # a value of the wrong kind for where it is used: the table says so, nothing breaks
    put(api, "/values/cutoff", {"kind": "text", "value": "abc"})
    status = api.status(named)
    assert status["status"] != "ok" and status["error"]["step_id"] == sid and plain(status["error"]["message"])
    api.post("/undo")
    assert ids(api, named) == ["1"]
    api.ok(api.client.delete(api.base + "/values/region"))
    api.refused("DELETE", "/values/region")
    api.post("/undo")
    assert "region" in [value["name"] for value in api.get("/values")["values"]]


@pytest.mark.parametrize(
    "name, body",
    [("bad name", {"kind": "number", "value": 1}), ("n", {"kind": "number", "value": "abc"}), ("d2", {"kind": "date", "value": "31/01/2026"}), ("l2", {"kind": "list", "value": "a"}), ("k2", {"kind": "colour", "value": 1}),
     ("x" * 41, {"kind": "number", "value": 1}), ("1st", {"kind": "number", "value": 1}), ("n", {"kind": "number"}), ("n", {"value": 1})],
)  # fmt: skip
def test_a_value_that_cannot_be_read_is_refused_in_words(api, stock, name, body):
    api.refused("PUT", f"/values/{name}", body)
    assert api.get("/values")["values"] == []


# ====================================================================== saved formulas


def test_a_saved_formula_is_called_like_a_function_and_its_users_follow_it(api, named):
    put(api, "/functions/margin", {"args": ["price", "cost"], "expr": "(price - cost) / nullif(price, 0)", "note": "share kept"})
    put(api, "/functions/twice", {"args": ["v"], "expr": "margin(v, 1) * 2"})
    put(api, "/functions/capped", {"args": ["v"], "expr": "least(v, {cut})"})
    put(api, "/functions/answer", {"args": [], "expr": "42"})
    found = new_column(api, named, f'margin(x, "unit ""price""")')
    assert all(close(a, b) for a, b in zip(found, [0.8, 1.6, None, (7 - 1.5) / 7, 1, 1]))
    assert all(close(a, b) for a, b in zip(new_column(api, named, "twice(x)"), [1.8, 2.4, None, 12 / 7, 12 / 7, 12 / 7]))
    assert new_column(api, named, "capped(x)") == [5, -5, 5, 5, 5, 5] and new_column(api, named, "answer()") == [42] * 6
    saved = {entry["name"]: entry for entry in api.get("/functions")["functions"] if entry["group"] == "Saved"}
    assert sorted(saved) == ["answer", "capped", "margin", "twice"] and saved["margin"]["args"] == ["price", "cost"] and saved["margin"]["note"] == "share kept"
    api.step(named, "formula", {"name": "m", "expr": "twice(x)"})
    other = api.table("other", ["a"], [["1"]])
    hashes = engine.hashes(api.case)
    put(api, "/functions/margin", {"args": ["price", "cost"], "expr": "price - cost"})  # twice calls it: its users are worked out again
    assert api.col(named, "m") == [18, -12, None, 12, 12, 12]
    assert engine.hashes(api.case)[named] != hashes[named] and engine.hashes(api.case)[other] == hashes[other]
    assert "twice" in api.refused("DELETE", "/functions/margin") and "stock" in api.refused("DELETE", "/functions/twice")
    # fewer arguments than its callers give: the table says which step fails, in words
    put(api, "/functions/margin", {"args": ["price"], "expr": "price"})
    status = api.status(named)
    assert status["status"] != "ok" and "margin" in plain(status["error"]["message"])
    api.post("/undo")
    assert api.status(named)["status"] == "ok" and api.col(named, "m")[0] == 18
    api.ok(api.client.delete(api.base + "/functions/answer"))
    api.refused("DELETE", "/functions/answer")


@pytest.mark.parametrize(
    "name, body",
    [("Bad", {"args": ["v"], "expr": "v"}), ("round", {"args": ["v"], "expr": "v"}), ("uses_col", {"args": ["v"], "expr": "v + x"}), ("broken", {"args": ["v"], "expr": "v +"}), ("dup", {"args": ["a", "a"], "expr": "a"}),
     ("itself", {"args": ["v"], "expr": "itself(v)"}), ("two", {"args": ["v"], "expr": "v; select 1"}), ("reads", {"args": ["v"], "expr": "(select count(*) from stock)"}), ("no_body", {"args": ["v"]}), ("1st", {"args": [], "expr": "1"})],
)  # fmt: skip
def test_a_saved_formula_that_cannot_be_read_is_refused_in_words(api, stock, name, body):
    api.refused("PUT", f"/functions/{name}", body)
    assert [entry for entry in api.get("/functions")["functions"] if entry["group"] == "Saved"] == []


def test_a_formula_given_the_wrong_number_of_values_is_refused_in_words(api, stock):
    put(api, "/functions/margin", {"args": ["price", "cost"], "expr": "price - cost"})
    assert "margin" in api.refused_step(stock, "formula", {"name": "m", "expr": "margin(x)"})
    api.refused_step(stock, "formula", {"name": "m", "expr": "margin(x, 1, 2)"})


# ====================================================================== the list of functions


def test_the_list_of_functions_gives_what_it_says(client):
    body = client.get("/api/functions").json()
    functions = body["functions"]
    assert len(functions) >= 200 and {entry["group"] for entry in functions} <= set(body["groups"])
    assert all(entry["words"] and entry["name"] and entry["insert"] and entry["example"] and entry["result"] is not None for entry in functions)
    assert len({(entry["group"], entry["words"]) for entry in functions}) == len(functions)  # no two read alike
    con = duckdb.connect(":memory:", config={"threads": 1})
    con.execute("SET TimeZone = 'UTC'")
    wrong = []
    for entry in functions:
        try:
            found = con.execute(f"SELECT CAST(({entry['example']}) AS VARCHAR)").fetchone()[0]
        except duckdb.Error as exc:
            wrong.append((entry["words"], entry["example"], str(exc).split("\n")[0]))
            continue
        if str(found).replace("'", "") != str(entry["result"]).replace("'", "") and not close_text(found, entry["result"]):
            wrong.append((entry["words"], entry["example"], found, entry["result"]))
    assert wrong == []


def close_text(found, said) -> bool:
    """The same number written two ways (0.5 and 0.50), a blank said as such, yes / no for true / false."""
    if found is None:
        return str(said).lower() in ("", "none", "null", "blank", "(blank)")
    if str(found).lower() in ("true", "false"):
        return str(said).lower() in (str(found).lower(), {"true": "yes", "false": "no"}[str(found).lower()])
    try:
        return close(float(found), float(str(said).replace(",", "")), 6)
    except ValueError:
        return False


# ====================================================================== copied steps and saved steps


@pytest.fixture
def pair(api):
    a = api.table("a", ["id", "x", "s"], [["1", "10", "p"], ["2", "-5", "q"], ["3", None, "p"]], {"x": "decimal"})
    made = [
        api.step(a, "filter", {"where": {"col": "x", "op": ">", "value": 0}}),
        api.step(a, "formula", {"name": "twofold", "expr": "x * 2"}),
        api.step(a, "text", {"cols": ["s"], "fn": "upper"}),
        api.step(a, "sort", {"by": [{"col": "twofold", "dir": "desc"}]}),
    ]
    b = api.table("b", ["id", "amount", "label", 'odd "col"'], [["7", "3", "p", "u"], ["8", "30", "r", "v"], ["9", "-1", "s", "w"]], {"amount": "decimal"})
    return a, made, b


def ops(api, nid) -> list[str]:
    return [step["op"] for step in api.case.recipe["nodes"][nid]["steps"]]


def test_steps_are_copied_in_the_order_given_each_checked_where_it_lands(api, pair):
    a, (keep, double, upper, sort), b = pair
    c = api.table("c", ["id", "x", "s"], [["5", "1", "z"], ["6", "100", "y"], ["7", "-1", "w"]], {"x": "decimal"})
    dry = api.post(f"/nodes/{c}/steps/copy", {"from": a, "steps": [upper, keep, double, sort], "dry": True})
    assert dry["copied"] == 4 and ops(api, c) == ["set_types"]  # nothing saved
    done = api.post(f"/nodes/{c}/steps/copy", {"from": a, "steps": [upper, keep, double, sort]})
    assert done["copied"] == 4 and [line["ok"] for line in done["report"]] == [True] * 4 and len(set(done["step_ids"])) == 4
    assert ops(api, c) == ["set_types", "text", "filter", "formula", "sort"]
    assert api.rows(c) == [("6", 100, "Y", 200), ("5", 1, "Z", 2)] and api.rows(a) == [("1", 10, "P", 20)]
    api.post("/undo")  # one undo step for all four
    assert ops(api, c) == ["set_types"]
    # a table without those columns: nothing fits, each line says why, nothing is saved
    none = api.post(f"/nodes/{b}/steps/copy", {"from": a, "steps": [upper, keep, double, sort]})
    assert none["copied"] == 0 and none["step_ids"] == [] and ops(api, b) == ["set_types"]
    assert all(not line["ok"] and plain(line["error"]) for line in none["report"])
    # the sort alone does not fit (its column is made by the formula): it is left out, the rest goes in
    some = api.post(f"/nodes/{c}/steps/copy", {"from": a, "steps": [sort, keep]})
    assert some["copied"] == 1 and [line["ok"] for line in some["report"]] == [False, True] and ops(api, c) == ["set_types", "filter"]
    # at a position: before the types x is text, so the formula does not fit there; after them it does
    assert api.post(f"/nodes/{c}/steps/copy", {"from": a, "steps": [double], "at": 0})["copied"] == 0
    assert api.post(f"/nodes/{c}/steps/copy", {"from": a, "steps": [double], "at": 1})["copied"] == 1
    assert ops(api, c) == ["set_types", "formula", "filter"] and api.rows(c) == [("5", 1, "z", 2), ("6", 100, "y", 200)]
    for body in ({"from": a, "steps": ["s999"]}, {"from": "n99", "steps": [keep]}, {"from": a, "steps": []}, {"from": a, "steps": [keep], "at": 99}, {"steps": [keep]}):
        api.refused("POST", f"/nodes/{c}/steps/copy", body)


def test_saved_steps_are_applied_with_other_columns_and_keep_no_link(api, pair):
    a, (keep, double, upper, sort), b = pair
    api.post("/saved-steps", {"name": "tidy up", "node": a, "steps": [keep, double, upper]})
    (saved,) = api.get("/saved-steps")["saved"]
    assert saved["name"] == "tidy up" and saved["table"] == "a" and saved["columns"] == ["x", "s"] and [step["op"] for step in saved["steps"]] == ["filter", "formula", "text"]
    dry = api.post(f"/nodes/{b}/steps/apply", {"name": "tidy up", "map": {"x": "amount", "s": 'odd "col"'}, "dry": True})
    assert dry["copied"] == 3 and ops(api, b) == ["set_types"]
    done = api.post(f"/nodes/{b}/steps/apply", {"name": "tidy up", "map": {"x": "amount", "s": 'odd "col"'}})
    assert done["copied"] == 3 and ops(api, b) == ["set_types", "filter", "formula", "text"]
    assert api.names(b) == ["id", "amount", "label", 'odd "col"', "twofold"]
    assert api.rows(b) == [("7", 3, "p", "U", 6), ("8", 30, "r", "V", 60)]  # the typed formula follows the column too
    api.post("/undo")
    assert ops(api, b) == ["set_types"]
    # a column left out of the map: the steps that need it do not fit
    part = api.post(f"/nodes/{b}/steps/apply", {"name": "tidy up", "map": {"x": "amount"}})
    assert [line["ok"] for line in part["report"]] == [True, True, False] and plain(part["report"][2]["error"])
    api.post("/undo")
    assert api.post(f"/nodes/{b}/steps/apply", {"name": "tidy up", "map": {"x": "zz", "s": "label"}, "dry": True})["copied"] <= 1
    # changing the steps they were taken from changes neither the saved steps nor a table they went to
    api.post(f"/nodes/{b}/steps/apply", {"name": "tidy up", "map": {"x": "amount", "s": "label"}})
    api.ok(api.client.patch(f"{api.base}/nodes/{a}/steps/{double}", json={"params": {"name": "twofold", "expr": "x * 3"}}))
    assert api.col(a, "twofold") == [30] and api.col(b, "twofold") == [6, 60]
    again = api.table("again", ["x", "s"], [["4", "k"]], {"x": "decimal"})
    api.post(f"/nodes/{again}/steps/apply", {"name": "tidy up", "map": {"x": "x", "s": "s"}})
    assert api.rows(again) == [(4, "K", 8)]
    for body in ({"name": "nope", "map": {}}, {"name": "tidy up", "map": "x"}, {"name": "tidy up", "map": {"x": "amount", "s": "label"}, "at": 99}):
        api.refused("POST", f"/nodes/{b}/steps/apply", body)
    for body in ({"name": "", "node": a, "steps": [keep]}, {"name": "x", "node": a, "steps": []}, {"name": "x", "node": a, "steps": ["s999"]}, {"name": "x", "node": "n99", "steps": [keep]}):
        api.refused("POST", "/saved-steps", body)
    api.ok(api.client.delete(api.base + "/saved-steps/tidy up"))
    api.refused("DELETE", "/saved-steps/tidy up")
    assert api.get("/saved-steps") == {"saved": []} and api.col(b, "twofold") == [6, 60]
    api.post("/undo")
    assert [entry["name"] for entry in api.get("/saved-steps")["saved"]] == ["tidy up"]


# ====================================================================== the note view


def test_a_note_changes_no_row_and_no_hash_wherever_it_stands(api, stock):
    api.step(stock, "filter", {"where": {"col": "x", "op": ">", "value": 0}})
    before, rows = engine.hashes(api.case)[stock], api.rows(stock)
    text = 'Why: only what sells.\nSecond line "quoted" <b>bold</b> {cut} 100%'
    note = api.post(f"/nodes/{stock}/steps", {"op": "view", "params": {"type": "text", "spec": {"text": text}}, "at": 1})["step_id"]
    saved = api.recipe_step(stock, note)
    assert saved["op"] == "view" and saved["params"]["type"] == "text" and saved["params"]["spec"]["text"] == text  # kept letter for letter
    assert [step["op"] for step in api.case.recipe["nodes"][stock]["steps"]] == ["set_types", "view", "filter"]
    assert engine.hashes(api.case)[stock] == before and api.rows(stock) == rows and api.status(stock)["status"] == "ok"
    assert len(api.rows(stock, at=note)) == 6  # the rows as they leave the note: the table before the filter
    api.ok(api.client.patch(f"{api.base}/nodes/{stock}/steps/{note}", json={"params": {"type": "text", "spec": {"text": ""}}}))
    api.ok(api.client.patch(f"{api.base}/nodes/{stock}/steps/{note}", json={"enabled": False}))
    assert engine.hashes(api.case)[stock] == before and api.rows(stock) == rows
    api.post("/undo")
    api.post("/undo")
    assert api.recipe_step(stock, note)["params"]["spec"]["text"] == text
    api.ok(api.client.delete(f"{api.base}/nodes/{stock}/steps/{note}"))
    assert api.rows(stock) == rows
    api.refused_step(stock, "view", {"type": "nope"})
    views = {entry["params"]["type"] for entry in api.client.get("/api/catalog").json()["views"]}
    assert {"text", "checks"} <= views


# ====================================================================== the Python step, once from end to end

CODE = '''# keep what sells
def node(df):
    df = df[df["x"] > 0].copy()
    df["twice"] = df["x"] * 2
    df["cost"] = df['unit "price"'] * df["x"]
    return df
'''


def test_a_python_step_runs_in_the_path_and_fails_in_words(api, stock):
    step = api.step(stock, "python", {"code": CODE})
    assert api.names(stock) == [*HEADER, "twice", "cost"]
    assert api.rows(stock, "id", "x", "twice", "cost") == [("1", 10, 20, 20), ("4", 7, 14, 10.5), ("5", 7, 14, 0), ("6", 7, 14, 0)]
    keep = api.step(stock, "filter", {"where": {"col": "twice", "op": ">", "value": 15}})
    assert ids(api, stock) == ["1"]
    for code in ("def node(df):\n    return df[", "x = 1", "def node(df):\n    return df['zz']", "def node(df):\n    return 5", "def node(df):\n    df['X'] = 1\n    return df", "def node(df):\n    raise ValueError('no good')", ""):
        answer = api.client.post(f"{api.base}/nodes/{stock}/steps", json={"op": "python", "params": {"code": code}})
        message = answer.json()["error"]["message"]  # one line that names the line of the code and what Python said last
        assert answer.status_code == 400 and message and "Traceback" not in message and "\n" not in message and len(message) < 300, message
    # tried out without saving
    tried = api.post(f"/nodes/{stock}/code/run", {"code": "def node(df):\n    print(len(df))\n    return df.sort_values('x')", "at": step})
    assert tried["ok"] and tried["total"] == 4 and tried["printed"] == ["4"] and len(api.case.recipe["nodes"][stock]["steps"]) == 3
    # the code of a form step is edited: it is a python step under the same id; reset brings the form back
    edited = api.ok(api.client.put(f"{api.base}/nodes/{stock}/steps/{keep}/code", json={"code": "def node(df):\n    return df[df['twice'] > 10]"}))
    assert edited["nodes"][stock]["status"] == "ok" and api.recipe_step(stock, keep)["op"] == "python" and ids(api, stock) == list("1456")
    api.post(f"/nodes/{stock}/steps/{keep}/code/reset")
    assert api.recipe_step(stock, keep)["op"] == "filter" and ids(api, stock) == ["1"]
    # the step before it switched off: the python step's column is still made, from every row
    api.ok(api.client.patch(f"{api.base}/nodes/{stock}/steps/{step}", json={"enabled": False}))
    status = api.status(stock)
    assert status["status"] != "ok" and status["error"]["step_id"] == keep and plain(status["error"]["message"])
    api.post("/undo")
    assert ids(api, stock) == ["1"]
    # code that stops working later (a column it names is gone) is the failing step of its table
    state = api.post(f"/nodes/{stock}/steps", {"op": "drop_columns", "params": {"cols": [ODD]}, "at": 1})
    failing = state["nodes"][stock]
    assert failing["status"] != "ok" and failing["error"]["step_id"] == step and "Traceback" not in failing["error"]["message"]
    api.post("/undo")
    assert api.status(stock)["status"] == "ok"


def test_a_python_table_reads_two_tables(api, stock):
    names = api.table("names", ["k", "label"], [["a", "Apple"], ["b", "Berry"], ["b", "Berry 2"]])
    made = api.node("python", [stock, names], {"code": "def node(left, right):\n    return left.merge(right, on='k', how='inner')[['id', 'k', 'label']]"})
    assert sorted(api.rows(made)) == sorted([("1", "a", "Apple"), ("2", "a", "Apple"), ("3", "b", "Berry"), ("3", "b", "Berry 2"), ("5", "b", "Berry"), ("5", "b", "Berry 2"), ("6", "b", "Berry"), ("6", "b", "Berry 2")])
    script = api.client.get(f"{api.base}/nodes/{made}/script.py")
    assert script.status_code == 200 and "def node(left, right)" in script.text
    wrong = api.client.post(f"{api.base}/nodes", json={"kind": "python", "inputs": [stock, names], "params": {"code": "def node(left):\n    return left"}})
    assert wrong.status_code == 400 and "Traceback" not in wrong.json()["error"]["message"] and "\n" not in wrong.json()["error"]["message"]


# ====================================================================== an Apple Numbers file, once


def test_a_numbers_file_arrives_with_its_values_and_takes_steps(client, tmp_path):
    numbers_parser = pytest.importorskip("numbers_parser")
    doc = numbers_parser.Document(num_rows=1, num_cols=1)
    table = doc.sheets[0].tables[0]
    written = [
        ["Order ID", 'unit "price"', "When", "Note", "Paid"],
        ["A1", 1234.5, dt.datetime(2024, 2, 29), "Zoë", True],
        ["a1", -0.5, dt.datetime(2026, 12, 31, 23, 59), None, False],
        [None, None, None, None, None],
        ["A3", 0.0, None, "two\nlines", None],
    ]
    for r, row in enumerate(written):
        for c, value in enumerate(row):
            if value is not None:
                table.write(r, c, value)
    path = tmp_path / "orders.numbers"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        doc.save(str(path))
    cid = client.post("/api/cases", json={"name": "numbers"}).json()["case"]["id"]
    answer = client.post(f"/api/cases/{cid}/files", files=[("files", ("orders.numbers", path.read_bytes(), "application/octet-stream"))])
    assert answer.status_code == 200, answer.text[:300]
    body = answer.json()
    assert body["failed"] == [] and len(body["added"]) == 1
    nid = body["added"][0]
    page = client.get(f"/api/cases/{cid}/nodes/{nid}/rows?limit=100").json()
    assert [column["name"] for column in page["columns"]] == written[0]
    assert [row[1:] for row in page["rows"]] == [
        ["A1", 1234.5, "2024-02-29 00:00:00", "Zoë", True],
        ["a1", -0.5, "2026-12-31 23:59:00", None, False],
        ["A3", 0, None, "two\nlines", None],  # the blank row is gone
    ]
    state = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "math", "params": {"col": 'unit "price"', "fn": "times", "n": 2, "name": "twofold"}}).json()
    assert state["nodes"][nid]["status"] == "ok"
    page = client.get(f"/api/cases/{cid}/nodes/{nid}/rows?limit=100").json()
    at = [column["name"] for column in page["columns"]].index("twofold") + 1
    assert [row[at] for row in page["rows"]] == [2469, -1, 0]
