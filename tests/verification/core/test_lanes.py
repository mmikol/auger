"""Lanes (SPEC 13): a newer call on a lane stops the older one before it waits for the lock; the
older call ends with errors.Cancelled, which the API answers with a quiet 499.

The slow query (tests.helpers.SLOW_SQL) runs for more than ten seconds when nothing stops it
(measured), so a cancel that does not work shows as a slow, failing test, never as a hang."""

import logging
import sys
import threading
import time
import types

import duckdb
import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient

import app.main as main
from app import cases, engine
from app.api import request_lane
from app.case import LANES, Lane
from app.errors import Cancelled, UserError
from app.sqlutil import db_error, json_response, time_limit
from tests.helpers import SLOW_SQL, Background, add_step, add_table, column, status, wait_for_lane

SLOW = SLOW_SQL
BRIEF = "SELECT count(*) FROM range(12000) a, range(12000) b WHERE (a.range * 31 + b.range) % 1000003 = 7"  # well under a second
QUICK_S = 5.0  # a cancelled call ends within this, on a busy machine too
Call, running = Background, wait_for_lane


def test_the_lanes_are_the_ones_of_the_spec():
    assert LANES == ("grid", "profile", "preview", "join", "explore")


def test_a_query_with_a_lane_answers_like_any_query(case):
    assert case.query("SELECT 1 AS a, 'x' AS b", lane="grid") == (["a", "b"], [(1, "x")])
    assert case.query("SELECT ? + 1 AS n", [41], lane="explore") == (["n"], [(42,)])
    for lane in LANES:
        assert case.query("SELECT 7", None, lane)[1] == [(7,)]
    assert case._lanes == {}  # nothing is left behind


def test_a_newer_call_on_a_lane_stops_the_older_one(case):
    older = Call(lambda: case.query(SLOW, lane="grid"))
    running(case, "grid")
    started = time.monotonic()
    assert case.query("SELECT 42", lane="grid")[1] == [(42,)]
    assert time.monotonic() - started < QUICK_S  # it did not wait for the slow query to finish
    older.done()
    assert isinstance(older.error, Cancelled) and older.error.lane == "grid" and older.seconds < QUICK_S
    assert not isinstance(older.error, UserError)  # code that words UserErrors must not catch it
    assert case.query("SELECT 1", lane="grid")[1] == [(1,)] and case._lanes == {}


def test_only_the_same_lane_is_stopped(case):
    other = Call(lambda: case.query(BRIEF, lane="profile"))
    running(case, "profile")
    assert case.query("SELECT 1", lane="grid")[1] == [(1,)]  # waits for the lock like anyone
    assert case.query("SELECT 2")[1] == [(2,)]
    other.done()
    assert other.error is None and other.result[0] == ["count_star()"]


def test_a_call_without_a_lane_is_never_stopped_and_stops_nothing(case):
    plain = Call(lambda: case.query(BRIEF))
    time.sleep(0.1)
    assert case.query("SELECT 1", lane="grid")[1] == [(1,)]
    plain.done()
    assert plain.error is None
    laned = Call(lambda: case.query(BRIEF, lane="grid"))
    running(case, "grid")
    assert case.query("SELECT 3")[1] == [(3,)]
    laned.done()
    assert laned.error is None


def test_a_call_still_waiting_for_the_lock_is_cancelled_without_running(case):
    case.query("SELECT 1")  # open the database
    with case.lock:
        first = Call(lambda: case.query("CREATE TABLE x.ran_anyway AS SELECT 1 AS a", lane="join"))
        while "join" not in case._lanes:
            time.sleep(0.01)
        waiting = case._lanes["join"]
        second = Call(lambda: case.query("SELECT 5", lane="join"))
        while case._lanes.get("join") is waiting:
            time.sleep(0.01)
    first.done()
    second.done()
    assert isinstance(first.error, Cancelled) and second.result == (["5"], [(5,)])
    assert case.query("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'ran_anyway'")[1] == [(0,)]


def test_three_calls_in_a_row_only_the_last_one_answers(case):
    first = Call(lambda: case.query(SLOW, lane="explore"))
    running(case, "explore")
    second = Call(lambda: case.query(SLOW, lane="explore"))
    while first.is_alive():
        time.sleep(0.01)
    running(case, "explore")
    assert case.query("SELECT 'newest'", lane="explore")[1] == [("newest",)]
    for call in (first.done(), second.done()):
        assert isinstance(call.error, Cancelled) and call.seconds < QUICK_S


def test_a_cursor_on_a_lane_is_stopped_between_two_statements_too(case):
    """The older call is not running anything when the newer one arrives; its next statement is stopped."""
    newer_arrived, seen = threading.Event(), {}

    def several_statements():
        with case.db("profile") as cur:
            mine = seen["older"] = case._lanes["profile"]
            cur.execute("SELECT 1").fetchall()
            assert newer_arrived.wait(10)
            assert case._lanes["profile"] is not mine and mine.cancelled
            cur.execute(SLOW).fetchall()

    older = Call(several_statements)
    running(case, "profile")
    newer = Call(lambda: case.query("SELECT 2", lane="profile"))
    while case._lanes.get("profile") in (None, seen["older"]):
        time.sleep(0.01)
    newer_arrived.set()
    older.done()
    newer.done()
    assert isinstance(older.error, Cancelled) and older.seconds < QUICK_S and newer.result[1] == [(2,)]


def test_work_that_swallows_the_interrupt_still_ends_cancelled(case):
    def swallowing():
        with case.db("preview") as cur:
            try:
                cur.execute(SLOW).fetchall()
            except duckdb.Error as exc:
                return db_error(exc).sentence()  # what a careless module might hand back
            return "finished"

    older = Call(swallowing)
    running(case, "preview")
    case.query("SELECT 1", lane="preview")
    older.done()
    assert isinstance(older.error, Cancelled) and older.result is None


def test_a_lane_call_inside_another_on_the_same_lane_is_part_of_it(case):
    with case.db("grid") as cur:
        outer = case._lanes["grid"]
        assert case.query("SELECT 1", lane="grid")[1] == [(1,)]  # does not cancel the block it is in
        with case.db("grid") as inner:
            assert inner.execute("SELECT 2").fetchall() == [(2,)] and case._lanes["grid"] is outer
        assert cur.execute("SELECT 3").fetchall() == [(3,)] and not outer.cancelled
        assert case.query("SELECT 4", lane="profile")[1] == [(4,)]  # another lane inside it is fine too
    assert case._lanes == {}


def test_a_nested_cursor_is_stopped_with_the_call_it_belongs_to(case):
    def nested():
        with case.db("grid"):
            return case.query(SLOW, lane="grid")

    older = Call(nested)
    deadline = time.monotonic() + 10
    while not (case._lanes.get("grid") and len(case._lanes["grid"].cursors) == 2) and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.2)
    case.query("SELECT 1", lane="grid")
    older.done()
    assert isinstance(older.error, Cancelled) and older.seconds < QUICK_S


def test_a_replaced_call_that_goes_on_to_a_nested_call_does_not_stop_the_newer_one(case):
    """The newest call must win: what is left of an older one, also its nested calls, is only ever stopped."""
    newer_arrived, seen = threading.Event(), {}

    def outer_then_nested():
        with case.db("grid"):
            seen["older"] = case._lanes["grid"]
            assert newer_arrived.wait(10)
            return case.query("SELECT 'nested'", lane="grid")  # made after the newer call took the lane

    older = Call(outer_then_nested)
    running(case, "grid")
    newer = Call(lambda: case.query("SELECT 'newest'", lane="grid"))
    while case._lanes.get("grid") in (None, seen["older"]):
        time.sleep(0.01)
    newer_arrived.set()
    older.done()
    newer.done()
    assert isinstance(older.error, Cancelled) and newer.error is None and newer.result[1] == [("newest",)]
    assert case._lanes == {}


def test_a_call_that_cannot_get_a_cursor_leaves_the_lane_free(case, monkeypatch):
    case.query("SELECT 1")
    real = case.cursor

    def no_cursor():
        raise RuntimeError("the database cannot be opened")

    monkeypatch.setattr(case, "cursor", no_cursor)
    with pytest.raises(RuntimeError):
        case.query("SELECT 1", lane="grid")
    monkeypatch.setattr(case, "cursor", real)
    assert case._lanes == {} and case._own.calls == {}
    assert case.lock.acquire(blocking=False)  # and the lock was given back
    case.lock.release()
    older = Call(lambda: case.query(SLOW, lane="grid"))  # the lane works as before, from this thread and from others
    running(case, "grid")
    assert case.query("SELECT 1", lane="grid")[1] == [(1,)]
    assert isinstance(older.done().error, Cancelled)


# ---------------------------------------------------------------- newer means: arrived later


def test_a_request_that_arrived_earlier_never_stops_one_that_arrived_later(case):
    """Two requests are stamped as they arrive; the first is held up and reaches the database last."""
    first, second = Lane.stamp("grid"), Lane.stamp("grid")
    newer = Call(lambda: case.query(BRIEF, lane=second))
    running(case, "grid")
    started = time.monotonic()
    with pytest.raises(Cancelled):
        case.query("CREATE TABLE x.ran_anyway AS SELECT 1 AS a", lane=first)
    assert time.monotonic() - started < 0.2  # it did not even wait for the lock
    assert newer.done().error is None and newer.result[1][0][0] >= 0
    assert case.query("SELECT count(*) FROM duckdb_tables() WHERE table_name = 'ran_anyway'")[1] == [(0,)]
    assert case._lanes == {}


def test_a_request_with_several_queries_stops_between_them_once_a_newer_one_arrived(case):
    mine = Lane.stamp("profile")
    assert case.query("SELECT 1", lane=mine)[1] == [(1,)]
    assert case.query("SELECT 2", lane=mine)[1] == [(2,)]  # the same request may come back as often as it likes
    newer = Call(lambda: case.query(BRIEF, lane=Lane.stamp("profile")))
    running(case, "profile")
    with pytest.raises(Cancelled):
        case.query("SELECT 3", lane=mine)
    assert newer.done().error is None
    assert case.query("SELECT 4", lane=mine)[1] == [(4,)]  # nothing newer is on the lane any more


def test_a_plain_name_is_stamped_when_the_call_is_made(case):
    early = Lane.stamp("join")
    older = Call(lambda: case.query(BRIEF, lane="join"))  # made after `early` was stamped
    running(case, "join")
    with pytest.raises(Cancelled):
        case.query("SELECT 1", lane=early)
    assert older.done().error is None


def test_a_stamped_lane_is_still_its_name():
    first, second = Lane.stamp("grid"), Lane.stamp("grid")
    assert first == "grid" == second and second.seq > first.seq and isinstance(first, str) and {first: 1}["grid"] == 1
    assert json_response({"lane": first}).body == b'{"lane":"grid"}'
    with pytest.raises(ValueError):
        Lane.stamp("rows")
    stamped = request_lane("Grid")
    assert isinstance(stamped, Lane) and stamped == "grid" and stamped.seq > second.seq


def test_running_out_of_time_is_not_a_cancel(case):
    with pytest.raises(duckdb.InterruptException) as caught:
        with case.db("explore") as cur, time_limit(cur, 0.3):
            cur.execute(SLOW).fetchall()
    assert db_error(caught.value).sentence() == "That took longer than 0.3 seconds (AUGER_READ_SECONDS). Narrow it down with a filter first."
    assert case._lanes == {} and case.query("SELECT 1", lane="explore")[1] == [(1,)]


def test_an_error_on_a_lane_is_the_error_itself(case):
    with pytest.raises(duckdb.Error):
        case.query("SELECT * FROM no_such_table", lane="grid")
    with pytest.raises(UserError):
        with case.db("grid"):
            raise UserError("Pick a column.")
    assert case._lanes == {} and case.query("SELECT 1", lane="grid")[1] == [(1,)]


def test_a_name_that_is_not_a_lane_is_a_mistake_in_the_code(case):
    with pytest.raises(ValueError):
        case.query("SELECT 1", lane="rows")
    assert case.query("SELECT 1")[1] == [(1,)]  # the lock was not left taken


def test_lanes_of_two_cases_do_not_meet(case):
    other = cases.create("Another case")
    older = Call(lambda: case.query(BRIEF, lane="grid"))
    running(case, "grid")
    assert other.query("SELECT 1", lane="grid")[1] == [(1,)]
    older.done()
    assert older.error is None


# ---------------------------------------------------------------- the header and the 499


@pytest.mark.parametrize("header, lane", [(None, None), ("", None), ("  ", None), ("grid", "grid"), (" Explore ", "explore"), ("JOIN", "join")])
def test_request_lane_reads_the_header(header, lane):
    assert request_lane(header) == lane


def test_request_lane_refuses_a_name_that_is_not_a_lane():
    with pytest.raises(UserError) as caught:
        request_lane("rows")
    assert caught.value.message == '"rows" is not a lane. Use one of: grid, profile, preview, join, explore.'


@pytest.fixture
def reading_app(monkeypatch, data_dir):
    """The app with one more router, as a later builder would write it: a read that hands its lane on."""
    router = APIRouter(prefix="/api/cases/{case_id}")

    @router.get("/slow")
    def slow(case_id: str, sql: str = SLOW, lane: str | None = Depends(request_lane)):
        names, rows = cases.get(case_id).query(sql, lane=lane)
        return json_response({"lane": lane, "rows": rows})

    monkeypatch.setitem(sys.modules, "app.api.rows", types.SimpleNamespace(router=router))
    return main.create_app()


def client_of(app) -> TestClient:
    return TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})


def test_the_older_request_ends_with_a_quiet_499(reading_app, caplog):
    case = cases.create("Lanes")
    path = f"/api/cases/{case.id}/slow"
    older = Call(lambda: client_of(reading_app).get(path, headers={"X-Lane": "grid"}))
    running(case, "grid")
    with caplog.at_level(logging.WARNING, logger="auger"):
        newer = client_of(reading_app).get(path, params={"sql": "SELECT 9"}, headers={"X-Lane": "grid"})
        older.done()
    assert newer.status_code == 200 and newer.json() == {"lane": "grid", "rows": [[9]]}
    answer = older.result
    assert answer.status_code == 499 and older.seconds < QUICK_S
    assert answer.json() == {"error": {"message": "A newer request took the place of this one.", "hint": None, "code": "cancelled"}}
    assert caplog.records == []  # quiet: not an error, no reference, nothing in the log


def test_requests_without_the_header_or_on_another_lane_both_answer(reading_app):
    case = cases.create("Lanes")
    path = f"/api/cases/{case.id}/slow"
    older = Call(lambda: client_of(reading_app).get(path, params={"sql": BRIEF}, headers={"X-Lane": "profile"}))
    running(case, "profile")
    assert client_of(reading_app).get(path, params={"sql": "SELECT 1"}, headers={"X-Lane": "grid"}).json() == {"lane": "grid", "rows": [[1]]}
    assert client_of(reading_app).get(path, params={"sql": "SELECT 2"}).json() == {"lane": None, "rows": [[2]]}
    assert older.done().result.status_code == 200


def test_a_header_that_names_no_lane_is_refused(reading_app):
    case = cases.create("Lanes")
    answer = client_of(reading_app).get(f"/api/cases/{case.id}/slow", params={"sql": "SELECT 1"}, headers={"X-Lane": "rows"})
    assert answer.status_code == 400 and answer.json()["error"]["code"] == "bad_request"
    assert answer.json()["error"]["message"].startswith('"rows" is not a lane.')


# ---------------------------------------------------------------- the core's own reads: preview and effects


def test_a_newer_step_preview_stops_the_older_one(client):
    cid = client.post("/api/cases", json={"name": "Previews"}).json()["case"]["id"]
    nid = add_table(cases.get(cid), "t", ["a"], [["1"], ["2"]])
    path = f"/api/cases/{cid}/nodes/{nid}/steps/preview"
    slow = {"op": "filter", "params": {"where": {"sql": f"({SLOW}) >= 0"}}}
    older = Call(lambda: client_of(main.app).post(path, json=slow, headers={"X-Lane": "preview"}))
    running(cases.get(cid), "preview")
    newer = client.post(path, json={"op": "sort", "params": {"by": [{"col": "a", "dir": "desc"}]}}, headers={"X-Lane": "preview"})
    assert newer.status_code == 200 and newer.json()["ok"] and [row[1] for row in newer.json()["sample"]] == ["2", "1"]
    assert older.done().result.status_code == 499 and older.seconds < QUICK_S
    plain = client.post(path, json={"op": "sort", "params": {"by": [{"col": "a"}]}})  # without the header: as before
    assert plain.status_code == 200 and plain.json()["ok"]


def test_a_table_is_never_built_on_a_lane(case, monkeypatch):
    """A preview that is replaced while its table is still being built must not leave that table
    looking broken: the build runs to its end on a cursor of its own."""
    nid = add_table(case, "t", ["a"], [["1"], ["2"]])
    add_step(case, nid, "formula", name="slowly", expr=f"({BRIEF})")  # makes the build take a moment
    building, real = threading.Event(), engine._materialize

    def build(*args):
        building.set()
        return real(*args)

    monkeypatch.setattr(engine, "_materialize", build)
    older = Call(lambda: engine.preview(case, nid, "sort", {"by": [{"col": "a"}]}, "preview"))
    assert building.wait(10)
    newer = engine.preview(case, nid, "sort", {"by": [{"col": "a", "dir": "desc"}]}, "preview")  # arrives during the build
    assert newer["ok"] and [row[1] for row in newer["sample"]] == ["2", "1"]
    assert isinstance(older.done().error, Cancelled)
    found = status(case, nid)
    assert found["status"] == "ok" and found["error"] is None and len(set(column(case, nid, "slowly"))) == 1


def test_effects_take_a_lane_too(client, case):
    nid = add_table(case, "t", ["a"], [["1"], ["x"]])
    sid = add_step(case, nid, "set_types", columns={"a": "int"})
    wanted = {sid: {"rows_before": 2, "rows_after": 2, "lost": {"a": 1}, "sentence": "Cast type: a to integer", "cells": 1}}
    replaced, newest = Lane.stamp("profile"), Lane.stamp("profile")
    holder = Call(lambda: case.query(BRIEF, lane=newest))
    running(case, "profile")
    with pytest.raises(Cancelled):
        engine.effects(case, nid, replaced)
    assert holder.done().error is None
    assert engine.effects(case, nid, "profile") == wanted
    answer = client.get(f"/api/cases/{case.id}/nodes/{nid}/steps/effects", headers={"X-Lane": "profile"})
    assert answer.status_code == 200 and answer.json() == {"effects": wanted}
    assert client.get(f"/api/cases/{case.id}/nodes/{nid}/steps/effects", headers={"X-Lane": "nope"}).status_code == 400
