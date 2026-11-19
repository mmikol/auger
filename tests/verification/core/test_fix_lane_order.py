"""Fix 8: how a read hands its lane on. The lane is entered first and the engine is called inside it
(the pattern in the docstring of app.api): then a newer request stops the older one at once, and a
table that the older one was building is finished, not stopped. Called before the lane is entered,
the engine waits for the case lock behind the older request and nothing is stopped
(.build/defects-combine.md has the measurement)."""

from __future__ import annotations

import sys
import threading
import time
import types

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient

import app.api as api
import app.main as main
from app import cases, engine
from app.api import request_lane
from app.case import Lane
from app.errors import Cancelled
from app.sqlutil import json_response
from tests.helpers import SLOW_SQL, Background, add_step, add_table, column, status, wait_for_lane

BRIEF = "SELECT count(*) FROM range(12000) a, range(12000) b WHERE (a.range * 31 + b.range) % 1000003 = 7"  # well under a second
QUICK_S = 5.0  # a stopped call ends within this, on a busy machine too; the slow query runs for more than ten seconds


@pytest.fixture
def reading(monkeypatch, data_dir) -> TestClient:
    """The app with one more read route, written the way the docstring of app.api says."""
    router = APIRouter(prefix="/api/cases/{case_id}/nodes/{nid}")

    @router.get("/read")
    def read(case_id: str, nid: str, sql: str, lane: str | None = Depends(request_lane)):
        case = cases.get(case_id)
        with case.db(lane) as cur:  # here the older request is stopped
            table = engine.ensure(case, nid)  # inside: on the engine's own cursor
            found = cur.execute(sql.format(table=table)).fetchall()
        return json_response({"rows": found})

    monkeypatch.setattr(main, "OPTIONAL_ROUTERS", (*main.OPTIONAL_ROUTERS, "lane_order_probe"))
    monkeypatch.setitem(sys.modules, "app.api.lane_order_probe", types.SimpleNamespace(router=router))
    return TestClient(main.create_app(), base_url="http://localhost", headers={"X-Auger": "1"})


def test_the_docstring_enters_the_lane_before_it_calls_the_engine():
    example = api.__doc__[api.__doc__.index("@router.get") :]
    lines = [line.strip() for line in example.splitlines()]
    entered = next(n for n, line in enumerate(lines) if line.startswith("with case.db(lane) as cur:"))
    built = next(n for n, line in enumerate(lines) if "engine.ensure(" in line)
    read = next(n for n, line in enumerate(lines) if "cur.execute(" in line)
    assert entered < built < read
    assert "Never the other way round" in api.__doc__ and "enters the lane" in request_lane.__doc__


def test_a_newer_request_stops_the_older_one_at_once(reading):
    case = cases.create("Lanes")
    nid = add_table(case, "t", ["a"], [["1"], ["2"], ["3"]])
    path = f"/api/cases/{case.id}/nodes/{nid}/read"
    slow = {"sql": f"SELECT count(*) + ({SLOW_SQL}) FROM {{table}}"}
    older = Background(lambda: reading.get(path, params=slow, headers={"X-Lane": "grid"}))
    wait_for_lane(case, "grid")
    started = time.monotonic()
    newer = reading.get(path, params={"sql": "SELECT count(*) FROM {table}"}, headers={"X-Lane": "grid"})
    assert newer.status_code == 200 and newer.json() == {"rows": [[3]]}
    assert time.monotonic() - started < QUICK_S  # it did not wait for the slow query to finish
    answer = older.done().result
    assert answer.status_code == 499 and answer.json()["error"]["code"] == "cancelled" and older.seconds < QUICK_S
    assert case._lanes == {}  # nothing is left behind
    again = reading.get(path, params={"sql": "SELECT sum(CAST(a AS INTEGER)) FROM {table}"}, headers={"X-Lane": "grid"})
    assert again.status_code == 200 and again.json() == {"rows": [[6]]}


def test_a_table_the_older_request_was_building_is_finished_not_stopped(reading, monkeypatch):
    case = cases.create("Lanes")
    nid = add_table(case, "t", ["a"], [["1"], ["2"]])
    add_step(case, nid, "formula", name="slowly", expr=f"({BRIEF})")  # the build takes a moment
    path = f"/api/cases/{case.id}/nodes/{nid}/read"
    building, real, builds = threading.Event(), engine._materialize, []

    def build(*args):
        builds.append(args[4])  # the hash of the table being built
        building.set()
        return real(*args)

    monkeypatch.setattr(engine, "_materialize", build)
    older = Background(lambda: reading.get(path, params={"sql": "SELECT count(*) FROM {table}"}, headers={"X-Lane": "grid"}))
    assert building.wait(10)
    newer = reading.get(path, params={"sql": "SELECT count(*), count(slowly) FROM {table}"}, headers={"X-Lane": "grid"})  # arrives during the build
    assert newer.status_code == 200 and newer.json() == {"rows": [[2, 2]]}
    assert older.done().result.status_code == 499  # replaced, yet its build went through:
    found = status(case, nid)
    assert found["status"] == "ok" and found["error"] is None and len(builds) == 1  # built once, and not remembered as failed
    assert len(set(column(case, nid, "slowly"))) == 1


def test_one_statement_through_case_query_enters_the_lane_the_same_way(case):
    first, second, third = Lane.stamp("explore"), Lane.stamp("explore"), Lane.stamp("explore")  # as request_lane hands them on
    older = Background(lambda: case.query(SLOW_SQL, None, lane=first))
    wait_for_lane(case, "explore")
    started = time.monotonic()
    assert case.query("SELECT ? + 1 AS n", [41], lane=second) == (["n"], [(42,)])
    assert time.monotonic() - started < QUICK_S
    assert isinstance(older.done().error, Cancelled) and older.seconds < QUICK_S

    def as_documented():  # a block on the lane stops a single statement, and the other way round
        with case.db(third) as cur:
            return cur.execute(SLOW_SQL).fetchall()

    block = Background(as_documented)
    wait_for_lane(case, "explore")
    assert case.query("SELECT 7", lane=Lane.stamp("explore"))[1] == [(7,)]
    assert isinstance(block.done().error, Cancelled) and block.seconds < QUICK_S and case._lanes == {}
