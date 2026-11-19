"""Every step and every kind of table, fed odd values one field at a time and in seeded mixes, through
the HTTP API: the answer is a 200 or a refusal in plain words on one line, never a server error and
never the database's own words - also when the rows are read afterwards.

The values come from the catalog's own fields (a new field is fuzzed without a change here); the
table has names with spaces and quotes, blanks, a negative, zero, the largest whole number of 32
bits, a leap day, the night the clocks go forward and the night they go back.
"""

from __future__ import annotations

import random
import re

import pytest

from app import catalog
from tests.verification.parity.test_audit_kit import RAW, api  # noqa: F401 - fixture

# what the kit's RAW does not name: other words the database uses for its own types and clauses
MORE_RAW = re.compile(r"INT64|INT128|HUGEINT|failed to cast|out of range:|timestamp range|table function|scalar function|FROM clause|Candidate", re.I)

COLS = ["t x", 'n "q"', "d ec", "d t", "ts", "b", "J"]
ROWS = [
    ["Ann", "1", "10.5", "2026-01-31", "2026-03-08 02:30:00", "true", '{"a": [1, 2]}'],
    ["ann ", "-3", "-0.5", "2024-02-29", "2026-11-01 01:30:00", "false", '["x", "y"]'],
    [None, "0", None, "2026-12-31", None, None, None],
    ["", None, "1e3", None, "2026-12-31 23:59:59", "true", "not json"],
    ["Zoë, Day", "2147483647", "0", "2026-02-28", "2024-02-29 00:00:00", None, "[]"],
]
TYPES = {'n "q"': "int", "d ec": "decimal", "d t": "date", "ts": "datetime", "b": "bool"}

BAD_COL = ["nope", "", None, 5, ["t x"], "N \"Q\"", "T X"]
BAD_TEXT = ["", "x", "'; select 1; --", '"', "%", "\\", None, 123, "{named}", "a" * 300]
BAD_NUM = [0, -1, 1.5, 1e12, -1e12, "abc", None, "3", True, 1e308]
BAD_EXPR = ["sum(", "1/0", '"t x" + 1', '"n ""q""" * 2', "nope + 1", "count(*)", "current_date", "x::int", "", None, "'a' || ",
            "read_csv('x.csv')", "now()", "{cutoff}", "random()"]  # fmt: skip


def variants(field: dict) -> list:
    kind = field.get("kind")
    options = [option["value"] for option in field.get("options", [])]
    table = {
        "col": COLS + BAD_COL,
        "cols": [[c] for c in COLS] + [COLS, [], ["nope"], "t x", {"families": ["int", "decimal"]}, {"families": ["nope"]}, {"families": []}, [None]],
        "choice": options + ["nope", None, 3],
        "number": BAD_NUM,
        "text": BAD_TEXT,
        "longtext": BAD_TEXT,
        "bool": [True, False, "yes", None],
        "sort": [[{"col": c, "dir": "asc"}] for c in COLS[:3]] + [[{"col": "nope"}], [{"col": "t x", "dir": "up"}], "t x", [], [{"col": "t x"}, {"col": "t x"}]],
        "list": [[], ["a"], ["Ann", None, ""], "x", [1, 2], [{"value": "Ann"}], ["sum", "avg"], ["nope"]],
        "map": [{}, {"t x": "new"}, {"$.a": "x"}, {"t x": ""}, {"t x": 'n "q"'}, "x", {"nope": "y"}, {"Ann": "B"}],
        "filter": [{"col": c, "op": op, "value": v} for c in COLS[:4] for op, v in ((">", "x"), ("=", None), ("between", [1]), ("in", "x"), ("matches", "("))]
        + [{"all": []}, "x", {"col": "nope", "op": "=", "value": 1}],
        "names": [["a", "b"], ["", ""], ["a", "a"], ["t x"], "x", [None], ["A", "a"]],
        "sets": [[{"name": "z", "expr": e}] for e in BAD_EXPR[:6]] + ["x", [{"name": ""}], [{"name": "t x", "expr": "1"}]],
        "expr": BAD_EXPR,
        "sql": ["select * from {in1}", "select 1/0", "drop table x", "", None, "select * from nope"],
        "cases": [[{"where": {"col": "t x", "op": "=", "value": "Ann"}, "then": t}] for t in ("x", 1, {"col": "nope"}, {"expr": "sum("}, {"col": 'n "q"'}, None)] + ["x", []],
        "result": ["x", 1, None, {"col": "nope"}, {"expr": "1/0"}, {"expr": '"t x"'}, [1]],
        "type": [{"t x": "int"}, {"t x": "date"}, {"ts": {"type": "date", "format": "%d"}}, {'n "q"': {"type": "datetime", "unix": "s"}}, {"nope": "int"}, "x", {"t x": "nope"}],
        "edits": [[{"rid": "1", "col": "t x", "value": "z"}], [{"rid": "nope", "col": "t x", "value": 1}], "x", []],
        "rows": [[["a"] * 7], [["a"]], "x", [], [[None] * 7], [["a"] * 9]],
        "pairs": [[{"left": "t x", "right": "t x"}], [{"left": "d t", "right": "t x", "op": "<"}], [{"left": "t x", "right": "t x", "op": "nearest_before"}],
                  [{"left": "nope", "right": "t x"}], "x", [], [{"left": 'n "q"', "right": "w", "op": ">="}]],
        "colmap": [{}, {"t x": "t x"}, "x", {"nope": "t x"}],
        "dims": [[{"col": "t x"}], [{"col": "d t", "grain": "minute"}], [{"col": "ts", "grain": "nope"}], [{"col": 'n "q"', "bands": {"width": 0}}], [], "x", [{"col": "nope"}]],
        "dim": [{"col": "t x"}, {"col": "d t", "grain": "month"}, {"col": "nope"}, "x", None],
        "aggs": [[{"name": "s", "agg": "sum", "col": c}] for c in COLS]
        + [[{"name": "p", "agg": "pct", "col": "d ec", "p": p}] for p in (-1, 101, "x", None)]
        + [[{"name": "c", "agg": "corr", "col": "d ec", "with": "t x"}], [{"name": "x", "agg": "nope"}], "x", [{"name": "l", "agg": "list", "col": "t x", "sep": ""}],
           [{"name": "m", "agg": "at_max", "col": "t x", "by": "nope"}]],
        "agg": [{"agg": "sum", "col": "d ec"}, {"agg": "sum", "col": "t x"}, {"agg": "pct", "col": "d ec", "p": 200}, "x", None, {"agg": "nope"}],
    }  # fmt: skip
    return table.get(kind, [None, "x", 1, [], {}])


def raw(message) -> bool:
    if not isinstance(message, str) or not message.strip() or len(message) >= 400 or "\n" in message:
        return True
    return bool(RAW.search(message) or MORE_RAW.search(message))


class Fuzz:
    def __init__(self, api) -> None:
        self.api, self.found = api, []

    def judge(self, what: str, params: dict, answer, nid: str | None) -> bool:
        """True when the call was taken (and so is to be undone)."""
        if answer.status_code >= 500:
            self.found.append((what, params, answer.status_code, answer.text[:200]))
            return False
        body = answer.json()
        if answer.status_code != 200:
            message = (body.get("error") or {}).get("message")
            if raw(message):
                self.found.append((what, params, answer.status_code, message))
            return False
        nid = nid or body["id"]
        status = body["nodes"][nid]
        if status["status"] != "ok" and raw((status.get("error") or {}).get("message")):
            self.found.append((what, params, "built", status.get("error")))
        rows = self.api.client.get(f"{self.api.base}/nodes/{nid}/rows", params={"limit": 20})
        if rows.status_code >= 500 or (rows.status_code != 200 and raw((rows.json().get("error") or {}).get("message"))):
            self.found.append((what + " rows", params, rows.status_code, rows.text[:200]))
        return True

    def step(self, nid: str, op: str, params: dict) -> None:
        answer = self.api.client.post(f"{self.api.base}/nodes/{nid}/steps", json={"op": op, "params": params})
        if self.judge(op, params, answer, nid):
            self.api.post("/undo")

    def node(self, kind: str, inputs: list, params: dict) -> None:
        answer = self.api.client.post(f"{self.api.base}/nodes", json={"kind": kind, "inputs": inputs, "params": params})
        if self.judge(kind, params, answer, None):
            self.api.post("/undo")


CATALOG = catalog.catalog()
STEPS = [entry for entry in CATALOG["steps"] if entry["op"] != "python"]  # Python keeps its own words (SPEC 21.3)
KINDS = [entry for entry in CATALOG["nodes"] if entry["kind"] not in ("python", "source")]


def calls(entry: dict, seed: str):
    """(params) one field at a time from a first plausible value of each, then 12 seeded mixes."""
    first = {field["name"]: variants(field)[0] for field in entry["fields"]}
    for field in entry["fields"]:
        for value in variants(field):
            yield {**first, field["name"]: value}
    rng = random.Random(seed)
    for _ in range(12):
        yield {field["name"]: rng.choice(variants(field)) for field in entry["fields"] if rng.random() < 0.8}


@pytest.fixture
def fuzz(api):
    return Fuzz(api)


@pytest.mark.parametrize("entry", STEPS, ids=[entry["op"] for entry in STEPS])
def test_every_step_answers_in_words(api, fuzz, entry):
    table = api.table("fuzz me", COLS, ROWS, TYPES)
    empty = api.table("no rows", COLS, [], TYPES)
    for number, params in enumerate(calls(entry, entry["op"])):
        fuzz.step(table, entry["op"], params)
        if number < 8:
            fuzz.step(empty, entry["op"], params)
    assert not fuzz.found, fuzz.found[:5]


@pytest.mark.parametrize("entry", KINDS, ids=[entry["kind"] for entry in KINDS])
def test_every_kind_of_table_answers_in_words(api, fuzz, entry):
    table = api.table("fuzz me", COLS, ROWS, TYPES)
    other = api.table("other", ["t x", "w"], [["Ann", "1"], ["ann", "2"], [None, "3"]])
    kind = entry["kind"]
    inputs = [table, other] if kind in ("join", "lookup", "append") else [] if kind in ("sequence", "blank") else [table]
    for params in calls(entry, kind):
        fuzz.node(kind, inputs, params)
    assert not fuzz.found, fuzz.found[:5]
