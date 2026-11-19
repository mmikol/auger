"""`POST C/explore` over HTTP: the shape of SPEC 8, plain errors, remembered results, and the
"explore" lane on which the newest request wins."""

from __future__ import annotations

import threading
import time

import pytest

from app import cases, explore
from app.errors import Cancelled
from tests.helpers import add_step, add_table

HEADER = ["order_id", "carrier", "lane", "day", "units", "late", "note"]
TYPES = {"day": "date", "units": "int", "late": "bool"}
SHARE = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}}


def orders(n: int = 400) -> list[list[str | None]]:
    rows = []
    for i in range(n):
        carrier = ["Acme", "Bolt", "Crux"][i % 3]
        late = "yes" if (carrier == "Bolt" and i % 2 == 0) or i % 17 == 0 else "no"
        rows.append([f"O{i:04d}", carrier, f"L{i % 7}", f"2026-03-{1 + i % 28:02d}", str(1 + i % 5), late, f"note {i}"])
    return rows


@pytest.fixture
def table(case):
    return case, add_table(case, "orders", HEADER, orders(), types=TYPES)


def post(client, case, body, **headers):
    return client.post(f"/api/cases/{case.id}/explore", json=body, headers=headers)


def request(nid: str, **changes) -> dict:
    return {"node": nid, "measure": SHARE, "scope": None, "path": [], "time": None, "dims": None, "compare": None,
            "extra_measures": [], **changes}  # fmt: skip


def test_the_response_has_the_shape_of_the_spec(client, table):
    case, nid = table
    path = [{"col": "carrier", "op": "=", "value": "Bolt"}]
    answer = post(client, case, request(nid, path=path, extra_measures=[{"kind": "agg", "agg": "sum", "col": "units"}]), **{"X-Lane": "explore"})
    assert answer.status_code == 200
    out = answer.json()
    assert set(out) == {"measure", "here", "trend", "dims", "standouts", "path", "compare", "pairs", "suggest", "rows", "span", "skipped", "ms", "cached"}
    assert out["measure"] == {"name": "Late rate", "format": "percent", "family": "rate", "better": "lower",
                              "words": "rows where late = yes divided by all rows that can be judged",
                              "keep": {"col": "late", "op": "not_blank"}}  # fmt: skip
    assert set(out["here"]) == {"value", "n", "a", "b", "left_out", "rest", "noise", "guard"}
    assert set(out["here"]["left_out"]) == {"rows", "why", "text", "filter"}
    assert set(out["here"]["rest"]) == {"value", "n", "a", "b"}
    assert set(out["here"]["noise"]) == {"label", "text", "evidence"}
    assert set(out["trend"]) == {"col", "grain", "points", "extra", "undated", "verdict"}
    assert set(out["trend"]["points"][0]) == {"t", "value", "n", "a", "b", "partial"}
    assert out["trend"]["extra"][0]["name"] == "Total units"
    assert len(out["trend"]["extra"][0]["values"]) == len(out["trend"]["points"])
    assert {"kind", "at", "sentence", "noise", "before", "after"} <= set(out["trend"]["verdict"])
    card = out["dims"][0]
    assert set(card) == {"dim", "label", "kind", "ordered", "values", "spread", "star", "restates", "segments", "other", "bridge"}
    assert set(card["segments"][0]) == {"key", "label", "filter", "n", "a", "b", "value", "share", "top_share", "rest_value", "gap",
                                        "per_row", "impact", "score", "eligible", "noise", "chip", "cmp"}  # fmt: skip
    for standout in out["standouts"]:
        assert {"kind", "sentence", "why", "dim", "filter", "noise", "guard", "chart"} <= set(standout)
    assert set(out["path"]) == {"steps", "sentence"}
    assert set(out["path"]["steps"][0]) == {"filter", "label", "share_of_volume", "share_of_problem"}
    assert set(out["suggest"]) == {"measures", "time_cols", "split_at"}
    assert out["rows"] == {"scope": 400, "here": 133}
    assert (out["compare"], out["pairs"], card["bridge"], card["segments"][0]["cmp"]) == (None, [], None, None)
    assert set(out["here"]["guard"]) == {"label", "name", "text", "dim", "gap", "like_for_like", "mix", "comparable", "checked",
                                         "held", "hidden_offset"}  # fmt: skip
    assert set(out["span"]) == {"col", "first", "last", "days"}


def test_what_is_suggested_on_opening_a_table(client, table):
    case, nid = table
    out = post(client, case, request(nid, measure={"kind": "agg", "agg": "count"})).json()
    assert out["suggest"]["measures"] == [
        {"kind": "agg", "agg": "count", "name": "Rows"},
        {"kind": "agg", "agg": "sum", "col": "units"},
        {"kind": "share", "where": {"col": "late", "op": "=", "value": True}},
    ]
    assert out["suggest"]["time_cols"] == ["day"]
    assert out["trend"]["col"] == "day" and out["trend"]["grain"] == "day"  # time: null picks the date column
    assert [card["label"] for card in out["dims"]] == ["carrier", "lane", "units", "late", "weekday of day", "day of day"]


@pytest.mark.parametrize(
    "change, status, message",
    [
        ({"node": "n99"}, 404, "no longer exists"),
        ({"node": None}, 400, "Pick a table to explore."),
        ({"measure": None}, 400, "Pick something to measure."),
        ({"measure": {"kind": "agg", "agg": "median", "col": "units"}}, 400, "Explore cannot break down Median units: a median does not add up across segments."),
        ({"measure": {"kind": "agg", "agg": "sum", "col": "carrier"}}, 400, '"carrier" is not a number, so it cannot be added up.'),
        ({"measure": {"kind": "agg", "agg": "sum", "col": "weight"}}, 400, 'The column "weight" no longer exists in orders.'),
        ({"measure": {"kind": "share", "where": None}}, 400, "A share needs a condition: the share of rows where what?"),
        ({"measure": {**SHARE, "better": "sideways"}}, 400, '"better" says which direction is good: use "lower" or "higher".'),
        ({"scope": {"col": "gone", "op": "=", "value": 1}}, 400, 'The column "gone" no longer exists in orders.'),
        ({"scope": ["carrier"]}, 400, "The filter on what counts cannot be read."),
        ({"path": [{"col": "day", "op": ">=", "value": "soon"}]}, 400, 'The filter on "day" needs a date such as 2026-03-15, but got "soon".'),
        ({"path": "carrier"}, 400, "The drill-down must be a list of conditions."),
        ({"dims": [{"col": "nope"}]}, 400, 'The column "nope" no longer exists in orders.'),
        ({"dims": [{"col": "carrier", "grain": "week"}]}, 400, '"carrier" is not a date: no week.'),
        ({"dims": [{"col": "carrier"}] * 31}, 400, "Explore breaks a number down by at most 30 columns at a time."),
        ({"time": {"col": "carrier", "grain": None}}, 400, '"carrier" is not a date, so it cannot be the timeline of the trend.'),
        ({"time": {"col": "day", "grain": "dow"}}, 400, 'A trend runs by day, week, month, quarter or year, not by "dow".'),
        ({"extra_measures": [{"kind": "agg", "agg": "count"}] * 3}, 400, "The trend takes at most 2 extra measures."),
    ],
)
def test_what_the_user_gets_wrong_is_said_in_plain_words(client, table, change, status, message):
    case, nid = table
    answer = post(client, case, request(nid, **change))
    assert answer.status_code == status
    error = answer.json()["error"]
    assert message in error["message"]
    assert error["code"] == ("not_found" if status == 404 else "bad_request")


def test_a_measure_that_does_not_add_up_points_to_a_share(client, table):
    case, nid = table
    for agg in ("median", "min", "max", "p90", "count_distinct"):
        error = post(client, case, request(nid, measure={"kind": "agg", "agg": agg, "col": "units"})).json()["error"]
        assert error["message"].startswith("Explore cannot break down ")
        assert '"% of rows where"' in error["hint"]
    ratio = {"kind": "ratio", "num": {"agg": "avg", "col": "units"}, "den": {"agg": "count"}}
    assert '"% of rows where"' in post(client, case, request(nid, measure=ratio)).json()["error"]["hint"]


def test_a_free_condition_that_fails_is_a_plain_error(client, table):
    case, nid = table
    answer = post(client, case, request(nid, scope={"sql": "units / 'x' > 1"}))
    assert answer.status_code == 400 and answer.json()["error"]["code"] == "bad_request"


def test_the_lane_comes_from_the_header(client, table):
    case, nid = table
    assert post(client, case, request(nid), **{"X-Lane": "explore"}).status_code == 200
    refused = post(client, case, request(nid), **{"X-Lane": "explroe"})
    assert refused.status_code == 400 and "is not a lane" in refused.json()["error"]["message"]


def test_results_are_remembered_per_table_and_request(client, table):
    case, nid = table
    first = post(client, case, request(nid)).json()
    again = post(client, case, request(nid)).json()
    assert (first["cached"], again["cached"]) == (False, True)
    assert {key: value for key, value in again.items() if key not in ("ms", "cached")} == {
        key: value for key, value in first.items() if key not in ("ms", "cached")
    }
    assert post(client, case, request(nid, path=[{"col": "carrier", "op": "=", "value": "Bolt"}])).json()["cached"] is False

    add_step(case, nid, "filter", where={"col": "carrier", "op": "=", "value": "Crux"}, mode="remove")
    changed = post(client, case, request(nid)).json()
    assert changed["cached"] is False and changed["rows"]["scope"] < first["rows"]["scope"]
    case.undo()
    assert post(client, case, request(nid)).json()["cached"] is True  # the old table is back, and so is its answer


def test_only_the_latest_answers_are_kept(table, monkeypatch):
    case, nid = table
    monkeypatch.setattr(explore, "CACHE_SIZE", 3)
    paths = [[{"col": "lane", "op": "=", "value": f"L{i}"}] for i in range(5)]
    for path in paths:
        explore.explore(case, request(nid, path=path))
    assert len(case.memo["explore"]) == 3
    assert explore.explore(case, request(nid, path=paths[4]))["cached"] is True
    assert explore.explore(case, request(nid, path=paths[0]))["cached"] is False


def test_a_newer_request_on_the_lane_stops_the_older_one(table, monkeypatch):
    case, nid = table
    explore.explore(case, request(nid))  # the table's facts are read; only the scan is left to do
    started, newer_asked = threading.Event(), threading.Event()
    real = explore.read_scan
    outcome: dict = {}

    def slow_read(scan, rows):
        if threading.current_thread().name == "older":
            started.set()
            newer_asked.wait(5)
            time.sleep(0.3)  # the newer request has reached the lane and stopped this one by now
        real(scan, rows)

    monkeypatch.setattr(explore, "read_scan", slow_read)

    def older():
        try:
            outcome["older"] = explore.explore(case, request(nid, path=[{"col": "carrier", "op": "=", "value": "Acme"}]), "explore")
        except Cancelled as stopped:
            outcome["older"] = stopped

    thread = threading.Thread(target=older, name="older")
    thread.start()
    assert started.wait(5)
    newer_asked.set()
    newer = explore.explore(case, request(nid, path=[{"col": "carrier", "op": "=", "value": "Bolt"}]), "explore")
    thread.join(10)
    assert isinstance(outcome["older"], Cancelled)
    assert newer["rows"]["here"] == 133 and newer["cached"] is False
    assert cases.get(case.id) is case


def test_a_count_of_rows_has_no_gap_to_judge_against_everything_else(client, table):
    """A plain count of rows is the same on every row: the path against the rest gets the same
    words as its segments, never a range of "+0 to +0" (.build/defects-explore-view.md)."""
    case, nid = table
    bolt = [{"col": "carrier", "op": "=", "value": "Bolt"}]
    out = post(client, case, request(nid, measure={"kind": "agg", "agg": "count"}, path=bolt)).json()
    told = out["here"]["noise"]["text"]
    assert told == "No gap to judge: the measure is the same on every row here, so segments differ only in size."
    assert "+0" not in told and "noise" not in told.lower()
    judged = post(client, case, request(nid, path=bolt)).json()["here"]["noise"]  # a rate is still judged
    assert judged["label"] == "solid" and judged["text"].startswith("Solid: 133 rows vs 267")
