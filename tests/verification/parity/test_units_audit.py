"""The small backend defects of .build/defects-audit.md ("Found and not fixed") that agent units fixed, 2026-11-18.
Each test names its item. Made-up tables; the expected values are written out by hand."""

from __future__ import annotations

import pytest

from app import catalog, cases, engine, user_checks
from app.errors import UserError
from tests.helpers import add_step, add_table, column, status


def test_1_case_sensitive_is_offered_only_where_it_does_something(case):
    field = next(f for f in catalog.step("replace")["fields"] if f["name"] == "case_sensitive")
    assert field["when"] == {"mode": ["exact", "contains", "regex"]}
    nid = add_table(case, "t", ["code"], [["a1"], ["A1"]])
    add_step(case, nid, "replace", cols=["code"], find="A", **{"with": "z"}, mode="chars")
    assert column(case, nid, "code") == ["a1", "z1"]  # Characters: capitals always count


def test_2_a_cell_that_is_no_url_encoding_decodes_to_a_blank(case):
    nid = add_table(case, "t", ["u"], [["100%"], ["a%20b"], ["%zz"], ["%E2%82"], ["caf%C3%A9"], ["50%25"], [None], ["plain"]])
    add_step(case, nid, "encode", cols=["u"], fn="unurl")
    assert status(case, nid)["status"] == "ok"  # "%E2%82" (no UTF-8 text) used to stop the whole table
    assert column(case, nid, "u") == [None, "a b", None, None, "café", "50%", None, "plain"]


def test_3_a_bracketed_part_the_pattern_has_not_is_refused(case):
    nid = add_table(case, "t", ["code"], [["ab12"], ["x9"]])
    with pytest.raises(UserError) as caught:
        add_step(case, nid, "extract", col="code", part="pattern", pattern=r"([a-z])(\d)", group=5, name="part")
    assert caught.value.message == "The pattern has 2 groups: no group 5."
    add_step(case, nid, "extract", col="code", part="pattern", pattern=r"([a-z])(\d)", group=2, name="part")
    assert column(case, nid, "part") == ["1", "9"]


def test_4_true_and_false_typed_as_such_make_a_yes_no_column(case):
    nid = add_table(case, "t", ["n"], [["5"], ["1"], [None]], types={"n": "int"})
    add_step(case, nid, "if_else", name="big", cases=[{"where": {"col": "n", "op": ">", "value": 3}, "then": True}], otherwise=False)
    assert column(case, nid, "big") == [True, False, False]
    assert next(c for c in engine.columns(case, nid) if c["name"] == "big")["family"] == "bool"
    add_step(case, nid, "if_else", name="said", cases=[{"where": {"col": "n", "op": ">", "value": 3}, "then": "true"}], otherwise="no")
    assert column(case, nid, "said") == ["true", "no", "no"]  # text typed stays text


def test_5_between_on_a_text_column_is_refused(case):
    nid = add_table(case, "t", ["s", "n"], [["EU", "3"], ["US", "9"]], types={"n": "int"})
    with pytest.raises(UserError) as caught:
        user_checks.add_check(case, nid, {"kind": "between", "col": "s", "min": 1})
    assert caught.value.message == '"s" is not a number or date column. Use Accepted values for text.'
    assert user_checks.add_check(case, nid, {"kind": "between", "col": "n", "min": 1, "max": 5})


def test_8_a_new_step_with_a_setting_it_does_not_know_is_refused(client):
    cid = client.post("/api/cases", json={"name": "Audit"}).json()["case"]["id"]
    assert client.post(f"/api/cases/{cid}/files", files={"files": ("t.csv", b"a,b\n1,2\n3,4\n", "text/csv")}).status_code == 200
    nid = next(iter(client.get(f"/api/cases/{cid}/state?wait=1").json()["recipe"]["nodes"]))
    answer = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "sort", "params": {"by": [{"col": "a"}]}, "position": 0})
    assert answer.status_code == 400
    assert answer.json()["error"]["message"] == 'A new step takes "op", "params" and "at"; "position" is not one of them.'
    assert client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "sort", "params": {"by": [{"col": "a"}]}, "at": 0}).status_code == 200
    assert [step["op"] for step in cases.get(cid).recipe["nodes"][nid]["steps"]] == ["sort", "set_types"]  # at 0: before the automatic Cast type
