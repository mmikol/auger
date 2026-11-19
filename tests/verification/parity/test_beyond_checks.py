"""Checks the user sets on a table (app/user_checks.py), the Checks board and the Note board.

The rows that fail each check are worked out here in plain Python from ROWS; the ready filter of
each result is then put into a real filter step, which has to leave exactly those rows."""

from __future__ import annotations

from collections import Counter
from datetime import date

import pytest

from app import cases, catalog, engine, nodes, steps, user_checks, values
from app.errors import NotFound, UserError
from tests.helpers import add_step, add_table, column, status

HEADER = ["n", "id", "sku", "status", "qty", "day"]
ROWS = [  # n is the row's own number, so a filter's rows can be named
    (1, 1, "A1", "open", 5, date(2026, 1, 5)),
    (2, 2, "A2", "closed", 12, date(2026, 1, 6)),
    (3, 2, "A2", "open", 0, date(2026, 1, 7)),
    (4, 3, None, "shipped", -3, date(2026, 1, 8)),
    (5, None, "B1", "lost", 7, None),
    (6, 4, None, "open", None, date(2026, 2, 1)),
    (7, 5, "C1", "OPEN", 100, date(2026, 2, 2)),
    (8, 5, "C2", "closed", 50, date(2026, 2, 3)),
]
TYPES = {"n": "int", "id": "int", "qty": "int", "day": "date"}
COL = {name: place for place, name in enumerate(HEADER)}


def make(case, name="orders") -> str:
    return add_table(case, name, HEADER, [[None if item is None else str(item) for item in row] for row in ROWS], types=TYPES)


def failing_key(cols: list[str], blanks_fail: bool) -> list[int]:
    keys = [tuple(row[COL[col]] for col in cols) for row in ROWS]
    seen = Counter(key for key in keys if None not in key)
    return [row[0] for row, key in zip(ROWS, keys) if (None in key and blanks_fail) or (None not in key and seen[key] > 1)]


EXPECTED = [  # (check, the rows that fail it)
    ({"kind": "key", "cols": ["id"]}, failing_key(["id"], True)),
    ({"kind": "key", "cols": ["id", "sku"]}, failing_key(["id", "sku"], True)),
    ({"kind": "key", "cols": ["n"]}, []),
    ({"kind": "no_repeats", "cols": ["sku"]}, failing_key(["sku"], False)),
    ({"kind": "no_repeats", "cols": ["id", "status"]}, failing_key(["id", "status"], False)),
    ({"kind": "no_blanks", "cols": ["sku", "day"]}, [row[0] for row in ROWS if row[2] is None or row[5] is None]),
    ({"kind": "no_blanks", "cols": ["status"]}, []),
    ({"kind": "one_of", "col": "status", "values": ["open", "closed", "shipped"]}, [row[0] for row in ROWS if row[3] not in ("open", "closed", "shipped")]),
    ({"kind": "between", "col": "qty", "min": 0, "max": 50}, [row[0] for row in ROWS if row[4] is not None and not 0 <= row[4] <= 50]),
    ({"kind": "between", "col": "qty", "max": "10"}, [row[0] for row in ROWS if row[4] is not None and row[4] > 10]),
    ({"kind": "between", "col": "day", "min": "2026-01-06"}, [row[0] for row in ROWS if row[5] is not None and row[5] < date(2026, 1, 6)]),
    ({"kind": "formula", "where": {"sql": "qty >= 0"}}, [row[0] for row in ROWS if row[4] is None or row[4] < 0]),
    ({"kind": "formula", "where": {"all": [{"col": "qty", "op": ">=", "value": 0}, {"col": "status", "op": "!=", "value": "lost"}]}},
     [row[0] for row in ROWS if row[4] is None or row[4] < 0 or row[3] == "lost"]),
]  # fmt: skip


def test_the_expectations_are_what_the_data_says():
    assert [found for _, found in EXPECTED[:5]] == [[2, 3, 5, 7, 8], [2, 3, 4, 5, 6], [], [2, 3], []]
    assert [found for _, found in EXPECTED[5:]] == [[4, 5, 6], [], [5, 7], [4, 7], [2, 7, 8], [1], [4, 6], [4, 5, 6]]


@pytest.mark.parametrize("check, failing", EXPECTED, ids=[user_checks.describe(check) for check, _ in EXPECTED])
def test_each_check_counts_its_failing_rows_and_hands_a_filter_for_them(case, check, failing):
    nid = make(case)
    cid = user_checks.add_check(case, nid, check)
    found = user_checks.results(case, nid)
    assert found["rows"] == len(ROWS) and (found["passed"], found["failed"]) == ((0, 1) if failing else (1, 0))
    result = found["checks"][0]
    assert (result["id"], result["kind"], result["status"], result["failing"]) == (cid, check["kind"], "fail" if failing else "pass", len(failing))
    assert result["label"] == user_checks.describe(check) and "error" not in result and "filter_cut" not in result
    if not failing:
        assert result["filter"] is None
        return
    add_step(case, nid, "filter", where=result["filter"])  # the ready filter, as the page would post it
    assert column(case, nid, "n") == failing


def test_row_count(case):
    nid = make(case)
    for check, passes in (({"min": 5, "max": 10}, True), ({"max": 7}, False), ({"min": 8}, True), ({"min": 9}, False), ({"min": 8.0, "max": 8}, True)):
        user_checks.add_check(case, nid, {"kind": "row_count", **check})
        result = user_checks.results(case, nid)["checks"][-1]
        assert (result["status"], result["failing"], result["filter"]) == ("pass" if passes else "fail", None, None), check
    for wrong in ({}, {"min": -1}, {"min": 2.5}, {"min": 5, "max": 2}, {"max": "many"}):
        with pytest.raises(UserError):
            user_checks.add_check(case, nid, {"kind": "row_count", **wrong})
    assert [check["id"] for check in case.recipe["nodes"][nid]["checks"]] == ["k1", "k2", "k3", "k4", "k5"]


def test_checks_are_read_at_the_end_of_the_path(case):
    nid = make(case)
    user_checks.add_check(case, nid, {"kind": "key", "cols": ["id"]})
    user_checks.add_check(case, nid, {"kind": "row_count", "min": 6})
    assert [result["failing"] for result in user_checks.results(case, nid)["checks"]] == [5, None]
    add_step(case, nid, "filter", where={"col": "id", "op": "not_blank"})
    add_step(case, nid, "dedupe", keys=["id"])
    found = user_checks.results(case, nid)
    assert found["rows"] == 5 and [(result["status"], result["failing"]) for result in found["checks"]] == [("pass", 0), ("fail", None)]


def test_nothing_is_checked_or_built_unless_the_user_added_a_check(case, monkeypatch):
    nid = make(case)
    built = []
    monkeypatch.setattr(engine, "ensure", lambda *args: built.append(args) or pytest.fail("built for nothing"))
    assert user_checks.results(case, nid) == {"rows": None, "passed": 0, "failed": 0, "checks": []}
    assert "checks" not in case.recipe["nodes"][nid] and built == []


def test_a_check_is_no_part_of_the_hash_and_is_one_undo_step(case):
    nid = make(case)
    before = engine.hashes(case)
    cid = user_checks.add_check(case, nid, {"kind": "no_blanks", "cols": ["sku"], "junk": 1})
    assert case.recipe["nodes"][nid]["checks"] == [{"id": cid, "kind": "no_blanks", "cols": ["sku"]}]
    user_checks.update_check(case, nid, cid, {"kind": "one_of", "col": "status", "values": ["open"]})
    assert engine.hashes(case) == before and status(case, nid)["status"] == "ok"
    assert [entry["label"] for entry in case.log()[-2:]] == ["orders: Added the check - Not null: sku", 'orders: Changed the check - Accepted values: status in ("open")']
    assert case.undo() == 'orders: Changed the check - Accepted values: status in ("open")'
    assert case.recipe["nodes"][nid]["checks"][0]["kind"] == "no_blanks"
    user_checks.delete_check(case, nid, cid)
    assert "checks" not in case.recipe["nodes"][nid] and case.undo().startswith("orders: Removed the check")
    with pytest.raises(NotFound):
        user_checks.delete_check(case, nid, "k99")
    copy = nodes.duplicate_node(case, nid)
    assert case.recipe["nodes"][copy]["checks"] == case.recipe["nodes"][nid]["checks"]


def test_a_check_that_cannot_be_read_is_refused_and_one_that_stops_fitting_says_so(case):
    nid = make(case)
    for wrong in (
        {"kind": "key", "cols": ["nope"]}, {"kind": "key", "cols": []}, {"kind": "one_of", "col": "status", "values": []},
        {"kind": "between", "col": "qty"}, {"kind": "between", "col": "qty", "min": "abc"}, {"kind": "formula", "where": {"sql": "qty >"}},
        {"kind": "formula", "where": {"sql": "nope > 1"}}, {"kind": "formula"}, {"kind": "sum"}, "key", {"kind": "formula", "where": {"sql": "qty > {nope}"}},
    ):  # fmt: skip
        with pytest.raises(UserError):
            user_checks.add_check(case, nid, wrong)
    assert "checks" not in case.recipe["nodes"][nid]
    user_checks.add_check(case, nid, {"kind": "no_blanks", "cols": ["sku"]})
    user_checks.add_check(case, nid, {"kind": "formula", "expr": "qty < 1000"})  # a typed condition
    assert case.recipe["nodes"][nid]["checks"][1] == {"id": "k2", "kind": "formula", "where": {"sql": "qty < 1000"}}
    add_step(case, nid, "drop_columns", cols=["sku"])
    found = user_checks.results(case, nid)
    assert (found["passed"], found["failed"]) == (0, 2)
    gone, typed = found["checks"]
    assert gone["status"] == "error" and "sku" in gone["error"] and gone["failing"] is None and gone["filter"] is None
    assert typed["status"] == "fail" and typed["failing"] == 1  # the row without a qty


def test_named_values_in_a_check(case):
    nid = make(case)
    values.set_value(case, "allowed", "list", ["open", "closed", "shipped", "lost"])
    values.set_value(case, "most", "number", 50)
    values.set_value(case, "keycol", "column", "id")
    user_checks.add_check(case, nid, {"kind": "one_of", "col": "status", "values": "{allowed}"})
    user_checks.add_check(case, nid, {"kind": "formula", "where": {"sql": "qty <= {most}"}})
    user_checks.add_check(case, nid, {"kind": "key", "cols": ["{keycol}"]})
    assert [result["failing"] for result in user_checks.results(case, nid)["checks"]] == [1, 2, 5]
    values.set_value(case, "most", "number", 200)
    values.set_value(case, "keycol", "column", "n")
    assert [result["failing"] for result in user_checks.results(case, nid)["checks"]] == [1, 1, 0]
    with pytest.raises(UserError, match='"most" is used in orders'):
        values.delete_value(case, "most")


def test_many_repeated_values_cut_the_filter_not_the_count(case):
    rows = [[str(n % 300)] for n in range(900)]  # 300 values, each three times
    nid = add_table(case, "many", ["v"], rows, types={"v": "int"})
    user_checks.add_check(case, nid, {"kind": "no_repeats", "cols": ["v"]})
    result = user_checks.results(case, nid)["checks"][0]
    assert result["failing"] == 900 and result["filter_cut"] is True
    assert result["filter"] == {"col": "v", "op": "in", "value": list(range(user_checks.REPEATS))}


# ---------------------------------------------------------------- the routes, the catalog, the boards


def test_the_check_routes(client):
    cid = client.post("/api/cases", json={"name": "Checks"}).json()["case"]["id"]
    nid = make(cases.get(cid))
    base = f"/api/cases/{cid}/nodes/{nid}/user-checks"
    assert client.get(base, headers={"X-Lane": "profile"}).json() == {"rows": None, "passed": 0, "failed": 0, "checks": []}
    state = client.post(base, json={"kind": "key", "cols": ["id"]}).json()
    assert state["check_id"] == "k1" and state["recipe"]["nodes"][nid]["checks"] == [{"id": "k1", "kind": "key", "cols": ["id"]}]
    assert state["history"]["undo_label"] == "orders: Added the check - Primary key: id"
    found = client.get(base, headers={"X-Lane": "profile"}).json()
    assert found["checks"] == [{
        "id": "k1", "kind": "key", "label": "Primary key: id", "status": "fail", "failing": 5,
        "filter": {"any": [{"col": "id", "op": "is_blank"}, {"col": "id", "op": "in", "value": [2, 5]}]},
    }]  # fmt: skip
    rows = client.post(f"/api/cases/{cid}/nodes/{nid}/rows", json={"filter": found["checks"][0]["filter"], "limit": 50}).json()
    assert sorted(row[1] for row in rows["rows"]) == [2, 3, 5, 7, 8]
    assert client.patch(f"{base}/k1", json={"kind": "between", "col": "qty", "min": 0}).status_code == 200
    assert client.get(base).json()["checks"][0]["failing"] == 1
    assert client.post(base, json={"kind": "key", "cols": ["nope"]}).status_code == 400
    assert client.patch(f"{base}/k9", json={"kind": "key", "cols": ["id"]}).status_code == 404
    assert client.post(base, json={"kind": "row_count", "min": 1}, headers={"X-Rev": "0"}).status_code == 409
    assert client.get(base, headers={"X-Lane": "nolane"}).status_code == 400
    assert client.delete(f"{base}/k1").json()["recipe"]["nodes"][nid].get("checks") is None
    assert client.post(f"/api/cases/{cid}/undo").json()["recipe"]["nodes"][nid]["checks"][0]["kind"] == "between"


def test_the_catalog_lists_the_kinds_of_check(client):
    body = client.get("/api/catalog").json()
    assert [entry["kind"] for entry in body["checks"]] == list(user_checks.KINDS) == ["key", "no_repeats", "no_blanks", "one_of", "between", "row_count", "formula"]
    assert [entry["label"] for entry in body["checks"]] == ["Primary key", "Unique", "Not null", "Accepted values", "Between", "Row count", "Row condition"]
    words = [word for group in ("steps", "nodes", "views", "checks") for entry in body[group] for word in (entry["label"].lower(), *entry["synonyms"])]
    assert sorted(word for word, n in Counter(words).items() if n > 1) == ["pivot table"]  # the board and the kind of table share that name
    for entry in body["checks"]:
        assert entry["group"] == "Checks" and len(entry["synonyms"]) >= 3 and len(entry["sentence"].split()) <= 6
        assert all(field["kind"] in catalog.FIELD_KINDS and set(field) <= {"name", "kind", "label", "optional"} for field in entry["fields"])
    assert "primary key check" in body["checks"][0]["synonyms"] and "required" in body["checks"][2]["synonyms"]
    views = {entry["params"]["type"]: entry for entry in body["views"]}
    assert views["checks"]["label"] == "Checks" and "data expectations" in views["checks"]["synonyms"]
    assert views["text"]["label"] == "Note" and "text block" in views["text"]["synonyms"] and views["text"]["group"] == "Show"


def test_the_checks_board_and_the_note_board_are_view_steps(case):
    nid = make(case)
    add_step(case, nid, "formula", name="double", expr="qty * 2")
    before = engine.hashes(case)
    note = steps.add_step(case, nid, "view", {"type": "text", "spec": {"text": "Returns are **not** in here.\nAsk ops."}, "height": 120}, at=1)
    board = steps.add_step(case, nid, "view", {"type": "checks", "title": "Before export"})
    assert engine.hashes(case) == before and status(case, nid)["status"] == "ok"
    said = status(case, nid)["sentences"]
    assert said[note] == "Note" and said[board] == "Before export"
    stored = steps.get_step(case.recipe["nodes"][nid], note)["params"]
    assert stored == {"type": "text", "title": "", "spec": {"text": "Returns are **not** in here.\nAsk ops."}, "height": 120}
    assert engine.ensure_at(case, nid, note) == engine.ensure_at(case, nid, case.recipe["nodes"][nid]["steps"][0]["id"])
    steps.update_step(case, nid, note, params={**stored, "spec": {"text": "Changed."}})
    assert case.undo() == "orders: Changed a step - Note" and engine.hashes(case) == before
    with pytest.raises(UserError):
        steps.add_step(case, nid, "view", {"type": "memo"})
