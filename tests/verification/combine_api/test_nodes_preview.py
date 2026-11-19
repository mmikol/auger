"""POST C/nodes/preview: the first 20 rows of a table that does not exist yet are, for every kind
of table, the first rows of the table that POST C/nodes then creates from the same body; nothing
is saved; and what is wrong comes back as {"ok": false, "error": {...}} in the words the table
itself would use."""

from __future__ import annotations

from collections import Counter

import pytest

import app.api.joins as api
from app import engine
from tests.helpers import SLOW_SQL, Background, add_table, status, wait_for_lane
from tests.verification.combine_api.test_combine_kit import (
    CARRIER_KEY,
    LANES,
    SHIPMENTS,
    base,
    clean,
    ids,
    ok,
    page,
    plain,
    practice,  # noqa: F401 - fixture
    refused,
)

LATE = {"sql": "delivered_date > promised_date"}
BODIES = {
    "stack by name": lambda t: {"kind": "append", "inputs": [t["lanes"], t["shipments"], t["dc_daily"]], "params": {"by": "name"}},
    "stack by position": lambda t: {"kind": "append", "inputs": [t["carriers"], t["lanes"]], "params": {"by": "position"}},
    "summarize": lambda t: {"kind": "group", "inputs": [t["shipments"]], "params": {
        "by": [{"col": "carrier"}, {"col": "ship_date", "grain": "week"}],
        "aggs": [{"agg": "count"}, {"agg": "sum", "col": "units", "name": "units"}, {"agg": "avg", "col": "weight"},
                 {"agg": "count", "where": LATE, "name": "late"}]}},
    "summarize to one row": lambda t: {"kind": "group", "inputs": [t["shipments"]], "params": {"by": [], "aggs": [{"agg": "max", "col": "units"}]}},
    "cross table": lambda t: {"kind": "pivot", "inputs": [t["shipments"]], "params": {
        "rows": [{"col": "origin_dc"}], "columns": {"col": "service_level"}, "value": {"agg": "sum", "col": "units"}}},
    "unpivot": lambda t: {"kind": "unpivot", "inputs": [t["lanes"]], "params": {
        "columns": ["std_transit_days", "cost_per_kg_usd"], "names_to": "what", "values_to": "how much"}},
    "query": lambda t: {"kind": "sql", "inputs": [], "params": {
        "sql": 'select s.carrier, c."Contract Type", count(*) as n from shipments s left join carriers c '
               'on s.carrier = c."Carrier Name" group by all order by n desc, 1'}},
    "join": lambda t: {"kind": "join", "inputs": [t["shipments"], t["carriers"]], "params": {"on": CARRIER_KEY, "how": "inner"}},
    "file": lambda t: {"kind": "source", "inputs": [], "params": {"file_id": "f2", "sheet": 0, "header_row": 1, "first_row": 4, "last_row": 9}},
}


def preview(client, case, body: dict, **headers) -> dict:
    return ok(client.post(f"{base(case)}/nodes/preview", json=body, headers=headers))


@pytest.mark.parametrize("what", list(BODIES))
def test_the_preview_is_the_start_of_the_table_that_is_then_created(client, practice, what):
    body = BODIES[what](ids(practice))
    before = ok(client.get(f"{base(practice)}/state"))
    found = preview(client, practice, body, **{"X-Lane": "preview"})
    after = ok(client.get(f"{base(practice)}/state"))
    assert (after["rev"], after["recipe"], after["history"]) == (before["rev"], before["recipe"], before["history"])

    nid = ok(client.post(f"{base(practice)}/nodes", json=body))["id"]
    columns, rows = page(practice, nid, 20)
    assert set(found) == {"ok", "columns", "rows", "total"} and found["ok"] is True
    assert found["columns"] == columns and found["rows"] == rows
    assert found["total"] == status(practice, nid)["rows"] and len(rows) == min(20, found["total"])


def test_the_numbers_of_a_summary_are_the_ones_counted_by_hand(client, practice):
    body = {"kind": "group", "inputs": [ids(practice)["shipments"]], "params": {
        "by": [{"col": "carrier"}], "aggs": [{"agg": "count", "name": "rows"}, {"agg": "sum", "col": "units", "name": "units"}]}}
    found = preview(client, practice, body)
    rows, units = Counter(), Counter()
    for row in SHIPMENTS:
        rows[clean(row["carrier"])] += 1
        units[clean(row["carrier"])] += int(row["units"])
    assert found["total"] == len(rows) == 8
    assert {row[1]: (row[2], row[3]) for row in found["rows"]} == {carrier: (rows[carrier], units[carrier]) for carrier in rows}
    assert [column["name"] for column in found["columns"]] == ["carrier", "rows", "units"]


def test_a_stack_says_where_each_row_came_from_and_counts_every_row(client, practice):
    tables = ids(practice)
    found = preview(client, practice, {"kind": "append", "inputs": [tables["lanes"], tables["shipments"]], "params": {}})
    assert found["total"] == len(LANES) + len(SHIPMENTS)
    names = [column["name"] for column in found["columns"]]
    assert names[:4] == list(LANES[0]) and names[-1] == "source_table"
    assert [row[0] for row in found["rows"][:2]] == ["0:2", "0:3"] and {row[-1] for row in found["rows"]} == {"lanes"}


def test_values_of_every_type_arrive_as_the_stored_table_will_hold_them(client, practice):
    query = (
        "select TIMESTAMPTZ '2026-03-09 14:30:00+02' as moment, 'a'::ENUM('a', 'b') as letter, [1, 2] as list, "
        "DATE 'infinity' as forever, 12345678901234567890 as big, 1.5::DECIMAL(9, 2) as price, INTERVAL 2 DAY as gap, "
        "NULL::DOUBLE as nothing, true as yes, DATE '2026-03-09' as day"
    )
    body = {"kind": "sql", "inputs": [], "params": {"sql": query}}
    found = preview(client, practice, body)
    assert found["rows"] == [["1", "2026-03-09 12:30:00", "a", "[1, 2]", None, "12345678901234567890", 1.5, "2 days", None, True, "2026-03-09"]]
    nid = ok(client.post(f"{base(practice)}/nodes", json=body))["id"]
    assert found["columns"] == engine.columns(practice, nid)
    assert [column["family"] for column in found["columns"]] == [
        "datetime", "text", "other", "date", "int", "decimal", "other", "decimal", "bool", "date"]  # fmt: skip


def test_tables_with_awkward_names_and_no_rows(client, case):
    name = 'my "odd" table; it\'s -- fine'
    odd = add_table(case, name, ["select", 'a "b"', "größe"], [["1", "x", "S"], ["2", "y", None]], types={"select": "int"})
    none = add_table(case, "none", ["select", "v"], [])
    for body in (
        {"kind": "append", "inputs": [odd, none], "params": {"by": "name"}},
        {"kind": "group", "inputs": [odd], "params": {"by": [{"col": 'a "b"'}], "aggs": [{"agg": "sum", "col": "select"}]}},
        {"kind": "unpivot", "inputs": [odd], "params": {"columns": ['a "b"', "größe"]}},
        {"kind": "sql", "inputs": [], "params": {"sql": f'select "größe", count(*) from "{name.replace(chr(34), chr(34) * 2)}" group by 1 order by 1'}},
        {"kind": "group", "inputs": [none], "params": {"by": [{"col": "v"}], "aggs": [{"agg": "count"}]}},
        {"kind": "append", "inputs": [none, none], "params": {}},
    ):
        found = preview(client, case, body)
        nid = ok(client.post(f"{base(case)}/nodes", json=body))["id"]
        columns, rows = page(case, nid, 20)
        assert (found["ok"], found["columns"], found["rows"], found["total"]) == (True, columns, rows, status(case, nid)["rows"])


# ---------------------------------------------------------------- what is wrong, in the table's own words


REFUSED = {
    "an unknown kind": lambda t: {"kind": "blend", "inputs": [], "params": {}},
    "no settings": lambda t: {"kind": "group", "inputs": [t["lanes"]], "params": "by carrier"},
    "one table to stack": lambda t: {"kind": "append", "inputs": [t["lanes"]], "params": {}},
    "a table that is not there": lambda t: {"kind": "append", "inputs": [t["lanes"], "n99"], "params": {}},
    "nothing to calculate": lambda t: {"kind": "group", "inputs": [t["lanes"]], "params": {"by": [{"col": "origin_dc"}], "aggs": []}},
    "a missing column": lambda t: {"kind": "group", "inputs": [t["lanes"]], "params": {"by": [{"col": "dc"}], "aggs": [{"agg": "count"}]}},
    "a total of text": lambda t: {"kind": "group", "inputs": [t["lanes"]], "params": {"by": [], "aggs": [{"agg": "sum", "col": "origin_dc"}]}},
    "a name taken": lambda t: {"kind": "unpivot", "inputs": [t["lanes"]], "params": {"columns": ["std_transit_days"], "names_to": "origin_dc"}},
    "too many columns": lambda t: {"kind": "pivot", "inputs": [t["shipments"]], "params": {
        "rows": [], "columns": {"col": "shipment_id"}, "value": {"agg": "count"}}},
    "an empty query": lambda t: {"kind": "sql", "inputs": [], "params": {"sql": "  ;"}},
    "two statements": lambda t: {"kind": "sql", "inputs": [], "params": {"sql": "select 1; select 2"}},
    "a statement that changes things": lambda t: {"kind": "sql", "inputs": [], "params": {"sql": "drop table lanes"}},
    "an unknown table": lambda t: {"kind": "sql", "inputs": [], "params": {"sql": "select * from lanez"}},
    "an unknown column": lambda t: {"kind": "sql", "inputs": [], "params": {"sql": "select origin from lanes"}},
    "a schema in front": lambda t: {"kind": "sql", "inputs": [], "params": {"sql": "select * from main.lanes"}},
    "a file": lambda t: {"kind": "sql", "inputs": [], "params": {"sql": "select * from read_csv('/etc/hosts')"}},
    "a typing mistake": lambda t: {"kind": "sql", "inputs": [], "params": {"sql": "select * frm lanes"}},
    "a join key that is not there": lambda t: {"kind": "join", "inputs": [t["shipments"], t["lanes"]], "params": {
        "on": [{"left": "dc", "right": "origin_dc"}]}},
}


@pytest.mark.parametrize("what", list(REFUSED))
def test_what_is_wrong_is_said_as_the_table_itself_would_say_it(client, practice, what):
    body = REFUSED[what](ids(practice))
    found = preview(client, practice, body)
    assert set(found) == {"ok", "error", "columns", "rows", "total"}
    assert (found["ok"], found["columns"], found["rows"], found["total"]) == (False, None, [], None)
    error = found["error"]
    assert set(error) == {"message", "hint", "code"} and error["code"] == "bad_request"
    if what != "an unknown kind":  # that sentence quotes the word it was given
        plain(f'{error["message"]} {error["hint"] or ""}')
    refusal = client.post(f"{base(practice)}/nodes", json=body)
    assert refusal.status_code == 400 and refusal.json()["error"] == error


def test_a_table_that_breaks_while_it_runs_and_one_built_on_a_broken_table(client, practice):
    tables = ids(practice)
    runs_badly = {"kind": "sql", "inputs": [], "params": {"sql": "select cast(carrier as integer) as n from shipments"}}
    found = preview(client, practice, runs_badly)
    assert found["ok"] is False and found["error"]["message"].startswith('The SQL does not work: the value "')
    nid = ok(client.post(f"{base(practice)}/nodes", json=runs_badly))["id"]  # it binds, so it is saved, and shows the same words
    assert status(practice, nid)["error"]["message"] == plain(f'{found["error"]["message"]} {found["error"]["hint"] or ""}'.strip())

    on_broken = {"kind": "group", "inputs": [nid], "params": {"by": [], "aggs": [{"agg": "count"}]}}
    found = preview(client, practice, on_broken)
    assert found == {
        "ok": False, "columns": None, "rows": [], "total": None,
        "error": {"message": "sql_1 has a problem, so this table cannot be built. Fix sql_1 first.", "hint": None, "code": "bad_request"},
    }
    blocked = ok(client.post(f"{base(practice)}/nodes", json=on_broken))["id"]
    assert status(practice, blocked)["error"]["message"] == found["error"]["message"]
    assert preview(client, practice, {"kind": "append", "inputs": [tables["lanes"], tables["carriers"]], "params": {}})["ok"] is True


def test_requests_that_are_not_about_a_table(client, practice):
    url = f"{base(practice)}/nodes/preview"
    assert client.post(url, json=["append"]).status_code == 400
    assert refused(client.post("/api/cases/c_nothere1/nodes/preview", json={"kind": "append"}), 404)
    assert client.post(url, json={"kind": "append"}, headers={"X-Lane": "sideways"}).status_code == 400
    assert client.get(url).status_code in (404, 405)


# ---------------------------------------------------------------- lanes and the time limit


def test_a_newer_preview_on_the_lane_stops_the_older_one(client, practice):
    slow = {"kind": "sql", "inputs": [], "params": {"sql": SLOW_SQL}}
    quick = {"kind": "sql", "inputs": [], "params": {"sql": "select count(*) as n from lanes"}}
    older = Background(lambda: client.post(f"{base(practice)}/nodes/preview", json=slow, headers={"X-Lane": "preview"}))
    wait_for_lane(practice, "preview")
    assert preview(client, practice, quick, **{"X-Lane": "preview"})["rows"] == [["1", 21]]
    assert older.done().result.status_code == 499 and older.seconds < 5


def test_a_preview_that_takes_too_long_is_stopped(client, practice, monkeypatch):
    monkeypatch.setattr(api, "READ_LIMIT_S", 0.3)
    older = Background(lambda: preview(client, practice, {"kind": "sql", "inputs": [], "params": {"sql": SLOW_SQL}}))
    found = older.done().result
    assert found["ok"] is False and older.seconds < 5
    assert found["error"] == {"message": "That took longer than 0.3 seconds (AUGER_READ_SECONDS).", "hint": "Narrow it down with a filter first.", "code": "bad_request"}
