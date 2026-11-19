"""Lanes on the reading endpoints (SPEC 13): a newer request on a lane stops the older one, which
ends with a quiet 499; a table is never built on a lane; other lanes and requests without a lane
are left alone.

The slow condition holds tests.helpers.SLOW_SQL, which runs for more than ten seconds unless it is
stopped: a cancel that does not work shows as a slow, failing test.
"""

from __future__ import annotations

import time

import pytest

from app import cases, checks, engine, nodes, profile, rows
from app.errors import Cancelled
from tests.helpers import SLOW_SQL, Background, add_table, wait_for_lane
from tests.verification.rows_api.test_rows_kit import _query

SLOW = {"sql": f"({SLOW_SQL}) >= 0"}  # a condition the database needs more than ten seconds for
QUICK_S = 5.0  # a stopped request ends within this, on a busy machine too
BUILD = "SELECT count(*) AS n FROM range(26000) a, range(26000) b WHERE (a.range * 31 + b.range) % 1000003 = 7"  # about two seconds


@pytest.fixture
def table(case):
    return add_table(case, "t", ["a", "b"], [[str(i), "x" if i % 2 else "y"] for i in range(40)], {"a": "int"})


def _get(client, case, nid, path, lane="grid", **query):
    headers = {"X-Lane": lane} if lane else {}
    return client.get(f"/api/cases/{case.id}/nodes/{nid}/{path}", params=_query(query), headers=headers)


@pytest.mark.parametrize(
    "path, query",
    [("rows", {}), ("values", {"col": "a"}), ("aggregates", {"col": "a"}), ("profile", {})],
)
def test_a_newer_request_stops_the_older_one_on_its_lane(client, case, table, path, query):
    older = Background(lambda: _get(client, case, table, path, filter=SLOW, **query))
    wait_for_lane(case, "grid")
    started = time.monotonic()
    newer = _get(client, case, table, "rows")
    assert newer.status_code == 200 and time.monotonic() - started < QUICK_S
    assert older.done().result.status_code == 499 and older.seconds < QUICK_S
    assert older.result.json()["error"]["code"] == "cancelled"


def test_the_post_form_of_a_read_is_stopped_the_same_way(client, case, table):
    path = f"/api/cases/{case.id}/nodes/{table}/rows"
    older = Background(lambda: client.post(path, json={"filter": SLOW}, headers={"X-Lane": "grid"}))
    wait_for_lane(case, "grid")
    assert client.post(path, json={"limit": 5}, headers={"X-Lane": "grid"}).json()["matched"] == 40
    assert older.done().result.status_code == 499 and older.seconds < QUICK_S


def test_the_older_call_is_stopped_before_the_newer_one_waits_for_the_lock(case, table):
    """The order that matters (.build/defects-combine.md): the lane is entered before the table is
    looked up, so the newer call does not queue behind the older one's statement."""
    older = Background(lambda: rows.page(case, table, filter=SLOW, lane="grid"))
    wait_for_lane(case, "grid")
    started = time.monotonic()
    assert rows.page(case, table, lane="grid")["total"] == 40
    assert time.monotonic() - started < 1.0, "the newer call waited for the older one"
    assert isinstance(older.done().error, Cancelled) and older.seconds < QUICK_S


def test_requests_on_another_lane_or_without_one_stop_nothing(client, case, table):
    slow = Background(lambda: _get(client, case, table, "rows", filter=SLOW))
    wait_for_lane(case, "grid")
    other = Background(lambda: _get(client, case, table, "rows", lane="profile"))
    plain = Background(lambda: _get(client, case, table, "rows", lane=None))
    time.sleep(0.3)
    assert slow.is_alive() and other.is_alive() and plain.is_alive()  # both wait for the lock; the slow one runs on
    assert _get(client, case, table, "rows").status_code == 200  # only a request on its own lane stops it
    assert slow.done().result.status_code == 499
    assert other.done().result.status_code == 200 and plain.done().result.status_code == 200


def test_a_table_is_built_inside_the_lane_and_the_build_is_never_stopped(client, case):
    nid = nodes.add_node(case, "sql", [], {"sql": BUILD}, name="slow to build")
    assert engine.statuses(case, 0)[nid]["status"] == "pending"
    older = Background(lambda: _get(client, case, nid, "rows"))
    time.sleep(0.4)  # the older request is building now, on the engine's own cursor
    newer = _get(client, case, nid, "rows")
    assert newer.status_code == 200 and newer.json()["total"] == 1
    assert older.done().result.status_code == 499  # replaced, but its build went through
    assert engine.statuses(case, 0)[nid]["status"] == "ok"
    assert engine.node_status(case, nid)["error"] is None  # never remembered as "took too long"


def test_the_checks_and_the_search_take_a_lane_too(client, case, table, monkeypatch):
    run_checks = checks.run_checks

    def slow_checks(cur, table_name, columns, **settings):
        cur.execute(SLOW_SQL)
        return run_checks(cur, table_name, columns, **settings)

    monkeypatch.setattr(checks, "run_checks", slow_checks)
    older = Background(lambda: _get(client, case, table, "checks", lane="profile"))
    wait_for_lane(case, "profile")
    monkeypatch.setattr(checks, "run_checks", run_checks)
    newer = _get(client, case, table, "checks", lane="profile")
    assert newer.status_code == 200 and "checks" in newer.json()
    assert older.done().result.status_code == 499 and older.seconds < QUICK_S

    def slow_labels(cur, view, column):
        cur.execute(SLOW_SQL)
        return []

    labels = rows._label_values
    monkeypatch.setattr(rows, "_label_values", slow_labels)
    path = f"/api/cases/{case.id}/search"
    older = Background(lambda: client.get(path, params={"q": "x"}, headers={"X-Lane": "explore"}))
    wait_for_lane(case, "explore")
    monkeypatch.setattr(rows, "_label_values", labels)
    newer = client.get(path, params={"q": "x"}, headers={"X-Lane": "explore"})
    assert newer.status_code == 200 and newer.json()["hits"][0]["value"] == "x"  # the stopped read is done again
    assert older.done().result.status_code == 499 and older.seconds < QUICK_S


def test_a_stopped_profile_or_check_run_leaves_nothing_half_remembered(case, table, monkeypatch):
    profile_table = profile.profile_table

    def slow_profile(cur, table_name, columns, where_sql=None):
        cur.execute(SLOW_SQL)
        return profile_table(cur, table_name, columns, where_sql)

    monkeypatch.setattr(profile, "profile_table", slow_profile)
    older = Background(lambda: rows.table_profile(case, table, lane="profile"))
    wait_for_lane(case, "profile")
    monkeypatch.setattr(profile, "profile_table", profile_table)
    answer = rows.table_profile(case, table, lane="profile")
    assert isinstance(older.done().error, Cancelled)
    assert answer["rows"] == 40 and [column["name"] for column in answer["columns"]] == ["a", "b"]
    assert rows.table_profile(case, table) == answer


def test_a_name_that_is_no_lane_is_refused(client, case, table):
    answer = _get(client, case, table, "rows", lane="gird")
    assert answer.status_code == 400 and '"gird" is not a lane' in answer.json()["error"]["message"]


def test_a_case_is_not_blocked_for_good_by_a_read_that_runs_too_long(case, table, monkeypatch):
    monkeypatch.setattr(rows, "QUERY_LIMIT_S", 0.3)
    started = time.monotonic()
    with pytest.raises(Exception) as caught:
        rows.page(case, table, filter=SLOW)
    assert time.monotonic() - started < QUICK_S
    assert "took longer than 0.3 seconds (AUGER_READ_SECONDS)" in str(caught.value) and not isinstance(caught.value, Cancelled)
    assert rows.page(case, table)["total"] == 40
    assert cases.get(case.id) is case


def test_reads_are_stopped_by_the_one_time_limit_every_module_shares(case, table, monkeypatch):
    from app import sqlutil

    assert rows.time_limit is sqlutil.time_limit and not hasattr(rows, "STOP_EVERY_S") and not hasattr(rows, "_stopped_after")
    limits = []

    def counted(cur, seconds=30.0):
        limits.append(seconds)
        return sqlutil.time_limit(cur, seconds)

    monkeypatch.setattr(rows, "time_limit", counted)
    assert rows.page(case, table)["total"] == 40 and limits == [rows.QUERY_LIMIT_S]
