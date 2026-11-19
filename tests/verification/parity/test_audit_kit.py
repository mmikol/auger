"""Shared pieces of the audit of the operations: every call goes through the HTTP API, on small
tables made up for the nasty cases, and every expected value is worked out by hand or in plain
Python in the test that uses it.

    api          fixture: an Api for an empty case
    Api.table(name, header, rows, types=None) -> table id      a source table (cells: text or None)
    Api.step(nid, op, params) -> step id                        POST steps, must answer 200
    Api.node(kind, inputs, params, name=None) -> table id       POST nodes, must answer 200
    Api.rows(nid, *cols, at=None) -> [tuple...]                 the rows as the grid shows them
    Api.col(nid, name) -> [value...]                            one column
    Api.names(nid) -> [column name...]
    Api.refused(method, path, body=None) -> message             a 4xx with a plain message
    Api.refused_step(nid, op, params) / refused_node(kind, inputs, params) -> message
    Api.status(nid) -> the table's status object from GET state
    plain(message)                                              asserts the words are a user's, not the database's
    close(a, b)                                                 two numbers, equal to 9 digits
"""

from __future__ import annotations

import json
import math
import re

import pytest

from tests.helpers import add_table

RAW = re.compile(
    r"Traceback|duckdb|Binder Error|Parser Error|Conversion Error|Catalog Error|Invalid Input Error|"
    r"Out of Range Error|Not implemented|INTERNAL|LINE \d+|__rid|__ord|\bVARCHAR\b|\bBIGINT\b|\bDOUBLE\b|"
    r"KeyError|TypeError|ValueError|AttributeError|IndexError|NoneType|syntax error at",
    re.I,
)


def plain(message) -> str:
    assert isinstance(message, str) and message.strip(), message
    assert not RAW.search(message), message
    assert len(message) < 400, message
    return message


def close(a, b, digits: int = 9) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return math.isclose(float(a), float(b), rel_tol=10**-digits, abs_tol=10**-digits)


class Api:
    def __init__(self, client, case) -> None:
        self.client, self.case, self.base = client, case, f"/api/cases/{case.id}"

    def table(self, name: str, header: list, rows: list, types: dict | None = None) -> str:
        return add_table(self.case, name, header, rows, types=types)

    def ok(self, answer) -> dict:
        assert answer.status_code == 200, answer.text
        return answer.json()

    def post(self, path: str, body: dict | None = None) -> dict:
        return self.ok(self.client.post(self.base + path, json=body or {}))

    def get(self, path: str, **params) -> dict:
        return self.ok(self.client.get(self.base + path, params=params))

    def step(self, nid: str, op: str, params: dict) -> str:
        state = self.post(f"/nodes/{nid}/steps", {"op": op, "params": params})
        assert state["nodes"][nid]["status"] == "ok", state["nodes"][nid]
        return state["step_id"]

    def node(self, kind: str, inputs: list, params: dict, name: str | None = None) -> str:
        state = self.post("/nodes", {"kind": kind, "inputs": inputs, "params": params, "name": name})
        assert state["nodes"][state["id"]]["status"] == "ok", state["nodes"][state["id"]]
        return state["id"]

    def page(self, nid: str, at: str | None = None) -> dict:
        params = {"limit": 5000}
        if at:
            params["at"] = at
        return self.get(f"/nodes/{nid}/rows", **params)

    def names(self, nid: str, at: str | None = None) -> list[str]:
        return [c["name"] if isinstance(c, dict) else c for c in self.page(nid, at)["columns"]]

    def rows(self, nid: str, *cols: str, at: str | None = None) -> list[tuple]:
        body = self.page(nid, at)
        names = [c["name"] if isinstance(c, dict) else c for c in body["columns"]]
        start = len(body["rows"][0]) - len(names) if body["rows"] else 0
        found = [tuple(row[start:]) for row in body["rows"]]
        if not cols:
            return found
        places = [names.index(name) for name in cols]
        return [tuple(row[i] for i in places) for row in found]

    def col(self, nid: str, name: str, at: str | None = None) -> list:
        return [row[0] for row in self.rows(nid, name, at=at)]

    def status(self, nid: str) -> dict:
        return self.get("/state")["nodes"][nid]

    def refused(self, method: str, path: str, body: dict | None = None, codes=(400, 404, 409, 413, 422)) -> str:
        answer = self.client.request(method, self.base + path, json=body)
        assert answer.status_code in codes, (answer.status_code, answer.text[:300])
        return plain(answer.json()["error"]["message"])

    def refused_step(self, nid: str, op: str, params: dict) -> str:
        return self.refused("POST", f"/nodes/{nid}/steps", {"op": op, "params": params})

    def refused_node(self, kind: str, inputs: list, params: dict) -> str:
        return self.refused("POST", "/nodes", {"kind": kind, "inputs": inputs, "params": params})

    def recipe_step(self, nid: str, sid: str) -> dict:
        return next(step for step in self.case.recipe["nodes"][nid]["steps"] if step["id"] == sid)


@pytest.fixture
def api(case, client) -> Api:
    return Api(client, case)


def dump(value) -> str:
    return json.dumps(value, default=str)
