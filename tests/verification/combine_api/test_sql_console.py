"""POST C/sql: one SELECT over the tables of the case, answered with numbers that Python's csv
module confirms; the tables are read as they are right now; everything that is not a single
SELECT over those tables is refused in plain words; a long query is stopped."""

from __future__ import annotations

from collections import Counter

import pytest

import app.api.sql as console
from app import engine
from tests.helpers import SLOW_SQL, Background, add_step, add_table, wait_for_lane
from tests.verification.combine_api.test_combine_kit import (
    LANES,
    SHIPMENTS,
    base,
    clean,
    ids,
    ok,
    practice,  # noqa: F401 - fixture
    refused,
)


def run(client, case, sql, **more) -> dict:
    return ok(client.post(f"{base(case)}/sql", json={"sql": sql, **more}))


def said(client, case, sql, status: int = 400, **more) -> str:
    return refused(client.post(f"{base(case)}/sql", json={"sql": sql, **more}), status)


# ---------------------------------------------------------------- answers


def test_a_query_answers_with_columns_rows_total_and_time(client, practice):
    found = run(client, practice, "select carrier, count(*) as n, sum(units) as units from shipments group by carrier order by n desc, carrier")
    assert set(found) == {"columns", "rows", "total", "ms"} and isinstance(found["ms"], int) and 0 <= found["ms"] < 5000
    assert found["columns"] == [
        {"name": "carrier", "type": "VARCHAR", "family": "text"},
        {"name": "n", "type": "BIGINT", "family": "int"},
        {"name": "units", "type": "HUGEINT", "family": "int"},
    ]
    rows, units = Counter(), Counter()
    for row in SHIPMENTS:
        rows[clean(row["carrier"])] += 1
        units[clean(row["carrier"])] += int(row["units"])
    expected = sorted(rows, key=lambda carrier: (-rows[carrier], carrier))
    assert found["rows"] == [[str(n), carrier, rows[carrier], units[carrier]] for n, carrier in enumerate(expected, start=1)]
    assert found["total"] == len(rows) == 8


def test_rows_come_in_the_order_the_query_asks_for_or_the_order_of_the_table(client, practice):
    plain_order = run(client, practice, "select shipment_id from shipments", limit=7)
    assert [row[1] for row in plain_order["rows"]] == [row["shipment_id"] for row in SHIPMENTS[:7]]
    backwards = run(client, practice, "select distinct shipment_id from shipments order by shipment_id desc", limit=7)
    assert [row[1] for row in backwards["rows"]] == sorted({row["shipment_id"] for row in SHIPMENTS}, reverse=True)[:7]
    assert backwards["total"] == len({row["shipment_id"] for row in SHIPMENTS}) == 24016


@pytest.mark.parametrize("limit, shown", [(None, 21), (5, 5), (0, 0), (20, 20), (21, 21), (22, 21), (5000, 21)])
def test_limit_cuts_the_rows_and_total_still_counts_them_all(client, practice, limit, shown):
    found = run(client, practice, "select * from lanes", **({} if limit is None else {"limit": limit}))
    assert len(found["rows"]) == shown and found["total"] == len(LANES) == 21
    assert [row[0] for row in found["rows"]] == [str(n) for n in range(1, shown + 1)]
    assert [row[1:3] for row in found["rows"]] == [[lane["origin_dc"], lane["dest_region"]] for lane in LANES[:shown]]


def test_the_default_is_200_rows_and_1000_at_most(client, practice):
    assert len(run(client, practice, "select * from shipments")["rows"]) == 200
    most = run(client, practice, "select * from shipments", limit=99999)
    assert len(most["rows"]) == 1000 and most["total"] == 24070


def test_joins_subqueries_and_with_parts_work(client, practice):
    query = """
        with late as (select * from shipments where delivered_date > promised_date)
        select c."Contract Type" as contract, count(*) as n
        from late join carriers c on late.carrier = c."Carrier Name"
        where late.units > (select 0)
        group by 1 order by 1 -- by contract"""
    found = run(client, practice, query)
    assert [column["name"] for column in found["columns"]] == ["contract", "n"] and found["total"] == len(found["rows"]) > 0
    assert run(client, practice, "with lanes as (select 1 as x) select * from lanes")["rows"] == [["1", 1]]  # its own name wins
    assert run(client, practice, "select 6 * 7 as answer;")["rows"] == [["1", 42]]
    assert run(client, practice, "SELECT count(*) FROM SHIPMENTS s, Lanes l WHERE s.dest_region = l.dest_region")["rows"][0][1] > 24070
    assert run(client, practice, "select range from range(3)")["total"] == 3


def test_values_travel_as_in_every_other_answer(client, practice):
    found = run(client, practice, "select 9007199254740993 as big, 0.5 as half, null as nothing, DATE '2026-03-09' as day, 1 as n, 2 as n")
    assert found["rows"] == [["1", "9007199254740993", 0.5, None, "2026-03-09", 1, 2]]
    assert [column["name"] for column in found["columns"]][-2:] == ["n", "n_1"]  # as the saved table would name them
    nid = ok(client.post(f"{base(practice)}/nodes", json={"kind": "sql", "params": {"sql": "select 1 as n, 2 as n"}}))["id"]
    assert [column["name"] for column in engine.columns(practice, nid)] == ["n", "n_1"]


# ---------------------------------------------------------------- the tables as they are right now


def test_a_query_reads_the_tables_as_they_are_now(client, practice):
    tables = ids(practice)
    count = "select count(*) from lanes"
    assert run(client, practice, count)["rows"] == [["1", 21]]
    add_step(practice, tables["lanes"], "filter", where={"col": "origin_dc", "op": "=", "value": "Dallas TX"}, mode="keep")
    assert run(client, practice, count)["rows"] == [["1", 5]]  # the step was added a moment ago
    practice.undo()  # nothing has looked at the table since
    assert run(client, practice, count)["rows"] == [["1", 21]]
    practice.redo()
    assert run(client, practice, count)["rows"] == [["1", 5]]


def test_a_renamed_table_is_found_by_its_new_name_only(client, practice):
    tables = ids(practice)
    ok(client.patch(f"{base(practice)}/nodes/{tables['lanes']}", json={"name": 'the "lanes" we use'}))
    assert run(client, practice, 'select count(*) from "the ""lanes"" we use"')["rows"] == [["1", 21]]
    assert said(client, practice, "select count(*) from lanes") == 'The SQL does not work: there is no table called "lanes".'


def test_a_table_that_is_not_built_yet_is_built_first(client, case):
    add_table(case, "stock", ["sku", "qty"], [["a", "5"], ["b", "7"]], types={"qty": "int"})
    assert engine.statuses(case, 0.0)[ids(case)["stock"]]["status"] == "pending"
    assert run(client, case, "select sum(qty) as total from stock")["rows"] == [["1", 12]]


def test_a_query_changes_nothing(client, practice):
    before = ok(client.get(f"{base(practice)}/state"))
    run(client, practice, "select * from shipments where units > 5")
    after = ok(client.get(f"{base(practice)}/state"))
    assert (after["rev"], after["recipe"], after["history"]) == (before["rev"], before["recipe"], before["history"])


# ---------------------------------------------------------------- what is refused


REFUSALS = {
    "": "The SQL is empty. Write one SELECT over a table.",
    " ; ": "The SQL is empty. Write one SELECT over a table.",
    "select 1; select 2": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "select * from lanes; drop table lanes": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "delete from lanes": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "update lanes set origin_dc = 'x'": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "insert into lanes select * from lanes": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "create table t as select 1": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "drop table lanes": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "copy lanes to 'out.csv'": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "attach 'other.db'": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "set threads = 64": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "explain select 1": "The SQL must be one SELECT statement. It can read tables but cannot change them.",
    "select * from lanez": 'The SQL does not work: there is no table called "lanez".',
    "select * from main.lanes": "The SQL names a table as main.lanes. Use the table's name, quoted if it has spaces or dots.",
    "select * from x.meta": "The SQL names a table as x.meta. Use the table's name, quoted if it has spaces or dots.",
    "select * from 'lanes.csv'": 'The SQL does not work: there is no table called "lanes.csv".',
    "select * from read_csv('/etc/hosts')": (
        "SQL here can only read the tables of this EDA; read_csv is not available. "
        "Add the file to the EDA first."
    ),
    "select * from duckdb_tables()": "SQL here can only read the tables of this EDA; duckdb_tables is not available.",
    "select origin from lanes": 'The SQL does not work: there is no column called "origin". Did you mean "origin_dc"?',
    "select * frm lanes": 'The SQL does not work: there is a typing mistake near "lanes".',
    "select * from lanes where": "The SQL does not work: it stops too early, something is missing at the end.",
    "select origin_dc, count(*) from lanes": (
        "The SQL does not work: it mixes a total (such as sum or count) with values from single rows. "
        "For a total on every row: sum(x) OVER ()."
    ),
}


@pytest.mark.parametrize("sql", list(REFUSALS))
def test_only_one_select_over_the_tables_of_the_case(client, practice, sql):
    assert said(client, practice, sql) == REFUSALS[sql]
    assert len(practice.recipe["nodes"]) == 4 and run(client, practice, "select count(*) from lanes")["rows"] == [["1", 21]]


def test_a_value_that_cannot_be_read_and_a_request_that_is_not_a_query(client, practice):
    assert said(client, practice, "select cast(origin_dc as integer) from lanes").startswith('The SQL does not work: the value "Reno, NV" cannot be read as')
    assert said(client, practice, None) == "The SQL is empty. Write one SELECT over a table."
    assert said(client, practice, 42) == "The SQL is empty. Write one SELECT over a table."
    for limit in (-1, 2.5, "ten", True):
        assert said(client, practice, "select 1", limit=limit) == "The limit must be a whole number, 0 or higher."
    assert client.post(f"{base(practice)}/sql", json="select 1").status_code == 400
    assert refused(client.post("/api/cases/c_nothere1/sql", json={"sql": "select 1"}), 404)


def test_a_table_with_a_problem_is_named(client, practice):
    broken = ok(client.post(f"{base(practice)}/nodes", json={"kind": "sql", "params": {"sql": "select * from lanes"}, "name": "short lanes"}))["id"]
    practice.commit("break it", lambda recipe: recipe["nodes"][broken]["params"].update(sql="select nope from lanes"))
    assert said(client, practice, 'select * from "short lanes"') == "short lanes has a problem, so the SQL cannot read it. Fix short lanes first."
    assert run(client, practice, "select count(*) from lanes")["rows"] == [["1", 21]]  # the other tables still answer


# ---------------------------------------------------------------- long queries


def test_a_query_that_runs_too_long_is_stopped(client, practice, monkeypatch):
    monkeypatch.setattr(console, "QUERY_LIMIT_S", 0.3)
    older = Background(lambda: client.post(f"{base(practice)}/sql", json={"sql": SLOW_SQL}))
    assert refused(older.done().result) == "That took longer than 0.3 seconds (AUGER_READ_SECONDS). Narrow it down with a filter first."
    assert older.seconds < 5
    assert run(client, practice, "select count(*) from lanes")["rows"] == [["1", 21]]  # and the case answers again


def test_a_newer_query_on_the_lane_stops_the_older_one(client, practice):
    lane = {"X-Lane": "preview"}
    older = Background(lambda: client.post(f"{base(practice)}/sql", json={"sql": SLOW_SQL}, headers=lane))
    wait_for_lane(practice, "preview")
    newer = client.post(f"{base(practice)}/sql", json={"sql": "select count(*) from lanes"}, headers=lane)
    assert ok(newer)["rows"] == [["1", 21]]
    assert older.done().result.status_code == 499 and older.seconds < 5
