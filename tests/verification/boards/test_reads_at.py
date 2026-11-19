"""What a board reads at its step: a chart, a pivot, the stats and a histogram of the rows as they
leave a step in the middle of a path, and of one behind a step that is switched off. Every number
is worked out again here in plain Python."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import timedelta

import pytest

from app import charts, engine, rows
from app.errors import NotFound, UserError
from tests.verification.boards.test_boards_kit import DATA, at_keep, builds, path  # noqa: F401 - fixtures

KEPT = at_keep(DATA)
CARRIERS = ["Harbor", "Kestrel", "Summit", None]  # in the order a table lists them: blanks last


def ok(answer) -> dict:
    assert answer.status_code == 200, answer.text
    return answer.json()


def post(client, case, path, what: str, body: dict, lane: str | None = "grid") -> dict:
    return ok(client.post(f"/api/cases/{case.id}/nodes/{path.nid}/{what}", json=body, headers={"X-Lane": lane} if lane else {}))


def close(got, want) -> bool:
    if got is None or want is None:
        return got is want
    return math.isclose(got, want, rel_tol=1e-9, abs_tol=1e-9)


# ---------------------------------------------------------------- charts


def bars(client, case, path, at) -> dict:
    spec = {"plain": True, "type": "bar", "node": path.nid, "x": {"col": "carrier"}, "sort": "label"}
    body = {"spec": spec} if at is None else {"spec": spec, "at": at}
    data = ok(client.post(f"/api/cases/{case.id}/charts/data", json=body, headers={"X-Lane": "explore"}))
    return {cat["key"]: value for cat, value in zip(data["cats"], data["series"][0]["values"])}


def test_a_chart_draws_the_rows_as_they_leave_its_step(client, case, path):
    assert bars(client, case, path, "start") == dict(Counter(row["carrier"] for row in DATA))
    assert bars(client, case, path, path.types) == dict(Counter(row["carrier"] for row in DATA))
    assert bars(client, case, path, path.keep) == dict(Counter(row["carrier"] for row in KEPT))  # in the middle of the path
    assert bars(client, case, path, path.off) == bars(client, case, path, path.keep)  # behind a step that is switched off
    assert bars(client, case, path, None) == bars(client, case, path, path.sort) == bars(client, case, path, path.keep)
    assert len(KEPT) < len(DATA)


def test_a_chart_at_a_step_sees_the_columns_of_that_step(client, case, path):
    spec = {"plain": True, "type": "bar", "node": path.nid, "x": {"col": "carrier"}, "measures": [{"kind": "agg", "agg": "sum", "col": "double"}]}
    url = f"/api/cases/{case.id}/charts/data"
    late = ok(client.post(url, json={"spec": spec, "at": path.double}))
    assert sum(late["series"][0]["values"]) == sum(row["units"] * 2 for row in KEPT)
    early = client.post(url, json={"spec": spec, "at": path.keep})  # the column is made one step later
    assert early.status_code == 400 and "double" in early.json()["error"]["message"]
    assert client.post(url, json={"spec": spec, "at": "s999"}).status_code == 404
    assert client.post(url, json={"spec": spec, "at": 5}).status_code == 400


# ---------------------------------------------------------------- pivot

SPEC = {"rows": ["carrier"], "across": {"col": "units"}, "values": [{"agg": "sum", "col": "weight"}], "total_row": True, "total_col": True}


def weights(found: list[dict]) -> float | None:
    filled = [row["weight"] for row in found if row["weight"] is not None]
    return sum(filled) if filled else None


def test_a_pivot_at_a_step_in_the_middle_is_the_pivot_of_those_rows(client, case, path, builds):
    engine.ensure_at(case, path.nid, path.keep)  # the rows at that step are there, as they are once a board shows them
    del builds[:]
    data = post(client, case, path, "pivot", {"spec": SPEC, "at": path.keep})
    units = sorted({row["units"] for row in KEPT})
    assert [column["name"] for column in data["columns"]] == ["carrier", *map(str, units), "Total"]
    assert data["across"] == {"dim": {"col": "units"}, "keys": units, "labels": [str(u) for u in units]}
    assert data["fields"][0] == {"name": "carrier", "role": "row", "dim": {"col": "carrier"}}
    assert data["fields"][1:-1] == [{"name": str(u), "role": "value", "value": "sum_weight", "across": u} for u in units]  # SPEC 31
    assert data["fields"][-1] == {"name": "Total", "role": "value", "value": "sum_weight", "total": True}
    assert data["count"] == 4 and data["cut"] is False and data["total_row"] is True and len(data["rows"]) == 5
    for got, carrier in zip(data["rows"], CARRIERS):
        mine = [row for row in KEPT if row["carrier"] == carrier]
        assert got[1] == carrier
        assert all(close(cell, weights([row for row in mine if row["units"] == u])) for cell, u in zip(got[2:-1], units))
        assert close(got[-1], weights(mine))
    total = data["rows"][-1]
    assert total[:2] == ["total", "Total"] and close(total[-1], weights(KEPT))
    assert all(close(cell, weights([row for row in KEPT if row["units"] == u])) for cell, u in zip(total[2:-1], units))
    assert builds == [] and len(case.recipe["nodes"]) == 1  # no table was made for it
    assert data["table"] == {
        "kind": "pivot",
        "params": {"rows": [{"col": "carrier"}], "columns": {"col": "units"}, "value": {"agg": "sum", "col": "weight"}, "more": [],
                   "only": None, "show": "value", "total_row": True, "total_col": True},
    }  # fmt: skip


def test_a_pivot_reads_the_step_it_is_given(client, case, path):
    whole = post(client, case, path, "pivot", {"spec": SPEC, "at": path.types})
    assert close(whole["rows"][-1][-1], weights(DATA)) and len(whole["columns"]) == 2 + len({row["units"] for row in DATA})
    middle = post(client, case, path, "pivot", {"spec": SPEC, "at": path.keep})
    assert post(client, case, path, "pivot", {"spec": SPEC, "at": path.off}) == middle  # behind a step that is switched off
    assert post(client, case, path, "pivot", {"spec": SPEC}) == middle  # the later steps add a column and sort
    assert rows.pivot_at(case, path.nid, SPEC, path.keep) == middle


def test_a_pivot_without_an_across_column_is_one_row_per_group(client, case, path):
    spec = {"rows": ["carrier"], "values": [{"agg": "count"}, {"agg": "avg", "col": "weight", "name": "usual weight"}], "total_row": True}
    data = post(client, case, path, "pivot", {"spec": spec, "at": path.keep})
    assert [column["name"] for column in data["columns"]] == ["carrier", "count", "usual weight"]
    assert data["fields"][1:] == [{"role": "value", "name": "count", "value": "count"}, {"role": "value", "name": "usual weight", "value": "usual weight"}]
    assert data["across"] is None and data["count"] == 4 and data["total_row"] is True
    for got, carrier in zip(data["rows"], CARRIERS):
        mine = [row for row in KEPT if row["carrier"] == carrier]
        filled = [row["weight"] for row in mine if row["weight"] is not None]
        assert got[1:3] == [carrier, len(mine)] and close(got[3], sum(filled) / len(filled))
    filled = [row["weight"] for row in KEPT if row["weight"] is not None]
    assert data["rows"][-1][:3] == ["total", "Total", len(KEPT)] and close(data["rows"][-1][3], sum(filled) / len(filled))
    assert data["table"]["kind"] == "group" and data["table"]["params"]["by"] == [{"col": "carrier"}]
    plain = post(client, case, path, "pivot", {"spec": {"rows": ["carrier"]}, "at": path.keep})  # a count, when no number is named
    assert [row[1:] for row in plain["rows"]] == [[carrier, sum(row["carrier"] == carrier for row in KEPT)] for carrier in CARRIERS]
    assert plain["total_row"] is False


def test_a_pivot_shows_percentages_dates_by_month_and_only_so_many_rows(client, case, path):
    spec = {"rows": [{"col": "day", "grain": "month"}], "across": "carrier", "values": [{"agg": "count"}], "show": "row", "total_col": True}
    data = post(client, case, path, "pivot", {"spec": spec, "at": path.keep, "limit": 3})
    months = sorted({row["day"].replace(day=1) for row in KEPT if row["day"]})
    assert data["count"] == len(months) + 1 and data["cut"] is True and len(data["rows"]) == 3  # one more: the rows without a day
    assert data["across"]["labels"] == ["Harbor", "Kestrel", "Summit", "(blank)"] and data["across"]["keys"][-1] is None
    for got, month in zip(data["rows"], months):
        mine = [row for row in KEPT if row["day"] and row["day"].replace(day=1) == month]
        assert got[1] == month.isoformat() and close(got[-1], 100.0)
        assert all(close(cell, 100 * sum(row["carrier"] == carrier for row in mine) / len(mine)) for cell, carrier in zip(got[2:-1], CARRIERS))


@pytest.mark.parametrize(
    "spec, words",
    [
        ({"rows": ["nope"], "values": [{"agg": "count"}]}, "nope"),
        ({"rows": ["carrier"], "across": "units", "values": [{"agg": "avg", "col": "weight"}], "show": "row"}, "Only sums and counts"),
        ({"rows": ["carrier"], "values": [{"agg": "guess", "col": "units"}]}, "Pick what to calculate"),
        ({"rows": ["carrier"], "values": "units"}, "cannot be read"),
        (["carrier"], "cannot be read"),
    ],
)
def test_a_pivot_that_cannot_be_made_says_why(client, case, path, spec, words):
    answer = client.post(f"/api/cases/{case.id}/nodes/{path.nid}/pivot", json={"spec": spec, "at": path.types})
    assert answer.status_code == 400 and words in answer.json()["error"]["message"]
    with pytest.raises(NotFound):
        rows.pivot_at(case, path.nid, SPEC, "s999")


# ---------------------------------------------------------------- stats


def test_the_stats_at_a_step_are_the_numbers_of_those_rows(client, case, path, builds):
    engine.ensure_at(case, path.nid, path.keep)
    del builds[:]
    data = post(client, case, path, "stats", {"at": path.keep}, lane="profile")
    assert [column["name"] for column in data["columns"]] == [
        "column", "type", "filled", "blank", "different values", "lowest", "highest", "average", "lower quarter", "median",
        "upper quarter", "most common",
    ]  # fmt: skip
    assert [row[0] for row in data["rows"]] == ["id", "carrier", "weight", "units", "day"]  # not yet "double"
    by_name = {row[0]: dict(zip([column["name"] for column in data["columns"]], row[1:])) for row in data["rows"]}
    filled = sorted(row["weight"] for row in KEPT if row["weight"] is not None)
    weight = by_name["weight"]
    assert (weight["filled"], weight["blank"], weight["different values"]) == (len(filled), len(KEPT) - len(filled), len(set(filled)))
    assert float(weight["lowest"]) == filled[0] and float(weight["highest"]) == filled[-1] and close(weight["average"], sum(filled) / len(filled))
    middle = (filled[(len(filled) - 1) // 2] + filled[len(filled) // 2]) / 2
    assert close(weight["median"], middle)
    carrier = by_name["carrier"]
    named = Counter(row["carrier"] for row in KEPT if row["carrier"])
    assert (carrier["filled"], carrier["blank"], carrier["different values"]) == (sum(named.values()), len(KEPT) - sum(named.values()), 3)
    assert carrier["most common"] == min(name for name, n in named.items() if n == max(named.values())) and carrier["average"] is None
    assert builds == [] and len(case.recipe["nodes"]) == 1


def test_the_stats_read_the_step_and_the_columns_they_are_given(client, case, path):
    whole = post(client, case, path, "stats", {"at": "start"})
    assert {row[0]: row[3] for row in whole["rows"]}["units"] == 60 and whole["rows"][3][2] == "Text"  # before the types are set
    middle = post(client, case, path, "stats", {"at": path.keep})
    assert post(client, case, path, "stats", {"at": path.off}) == middle
    end = post(client, case, path, "stats", {"columns": ["double", "units"]})
    assert [row[0] for row in end["rows"]] == ["double", "units"] and end["rows"][0][7] == str(max(row["units"] for row in KEPT) * 2)
    assert rows.stats_at(case, path.nid, ["double", "units"]) == end
    assert client.post(f"/api/cases/{case.id}/nodes/{path.nid}/stats", json={"columns": ["double"], "at": path.keep}).status_code == 400


# ---------------------------------------------------------------- histogram


def matched(case, path, at, where) -> int:
    return rows.page(case, path.nid, limit=0, filter=where, at=at)["matched"]


def test_a_number_column_is_cut_into_round_bands(client, case, path):
    data = post(client, case, path, "histogram", {"col": "weight", "at": path.keep})
    filled = [row["weight"] for row in KEPT if row["weight"] is not None]
    assert (data["col"], data["family"], data["kind"]) == ("weight", "decimal", "bands")
    assert data["n"] == len(filled) and data["blank"] == len(KEPT) - len(filled) and sum(bar["n"] for bar in data["bars"]) == len(filled)
    width = data["bars"][0]["hi"] - data["bars"][0]["lo"]
    assert width in (1, 2, 2.5, 5, 10) and data["bars"][0]["lo"] <= min(filled) and data["bars"][-1]["hi"] > max(filled)
    for bar in data["bars"]:
        assert bar["n"] == sum(bar["lo"] <= value < bar["hi"] for value in filled)
        assert close(bar["hi"] - bar["lo"], width) and bar["label"] == f"{bar['lo']:g} to {bar['hi']:g}"
        assert matched(case, path, path.keep, bar["filter"]) == bar["n"]  # selecting the bar keeps exactly its rows
    assert matched(case, path, path.keep, {"col": "weight", "op": "is_blank"}) == data["blank"]
    fewer = post(client, case, path, "histogram", {"col": "weight", "at": path.keep, "bins": 4})
    assert len(fewer["bars"]) < len(data["bars"]) and sum(bar["n"] for bar in fewer["bars"]) == len(filled)


def test_a_date_column_is_counted_by_week_month_or_as_asked(client, case, path):
    data = post(client, case, path, "histogram", {"col": "day", "at": path.keep})
    days = [row["day"] for row in KEPT if row["day"]]
    assert (data["kind"], data["grain"], data["family"]) == ("dates", "week", "date")  # five months: by week
    weeks = Counter((day - timedelta(days=day.weekday())).isoformat() for day in days)
    assert {bar["key"]: bar["n"] for bar in data["bars"]} == dict(weeks) and [bar["key"] for bar in data["bars"]] == sorted(weeks)
    assert data["n"] == len(days) and data["blank"] == len(KEPT) - len(days)
    assert all(matched(case, path, path.keep, bar["filter"]) == bar["n"] for bar in data["bars"])
    monthly = post(client, case, path, "histogram", {"col": "day", "at": path.keep, "grain": "month"})
    months = Counter(day.replace(day=1).isoformat() for day in days)
    assert {bar["key"]: bar["n"] for bar in monthly["bars"]} == dict(months) and monthly["bars"][0]["label"] == "Jan 2026"
    assert monthly["bars"][0]["filter"] == {"col": "day", "grain": "month", "op": "=", "value": "2026-01-01"}


def test_a_text_column_is_counted_per_value_with_the_rest_as_other(client, case, path):
    data = post(client, case, path, "histogram", {"col": "carrier", "at": path.keep, "top": 2})
    named = Counter(row["carrier"] for row in KEPT if row["carrier"])
    best = sorted(named.items(), key=lambda item: (-item[1], item[0]))
    assert (data["kind"], data["n"], data["blank"]) == ("values", sum(named.values()), len(KEPT) - sum(named.values()))
    assert [(bar["key"], bar["n"]) for bar in data["bars"][:2]] == best[:2]
    other = data["bars"][2]
    assert (other["label"], other["other"], other["values"], other["n"]) == ("Other", True, 1, best[2][1])
    assert [matched(case, path, path.keep, bar["filter"]) for bar in data["bars"]] == [bar["n"] for bar in data["bars"]]
    everything = post(client, case, path, "histogram", {"col": "carrier", "at": path.keep})
    assert [(bar["key"], bar["n"]) for bar in everything["bars"]] == best and "other" not in everything["bars"][-1]
    by_value = post(client, case, path, "histogram", {"col": "units", "at": path.keep, "how": "values"})
    assert {bar["key"]: bar["n"] for bar in by_value["bars"]} == dict(Counter(row["units"] for row in KEPT))


def test_a_histogram_reads_the_step_it_is_given(client, case, path):
    whole = post(client, case, path, "histogram", {"col": "carrier", "at": path.types})
    middle = post(client, case, path, "histogram", {"col": "carrier", "at": path.keep})
    assert whole["n"] + whole["blank"] == 60 and middle["n"] + middle["blank"] == len(KEPT)
    assert post(client, case, path, "histogram", {"col": "carrier", "at": path.off}) == middle
    assert post(client, case, path, "histogram", {"col": "carrier"}) == middle
    assert charts.histogram(case, path.nid, "carrier", path.keep) == middle
    text = post(client, case, path, "histogram", {"col": "units", "at": "start"})  # still text before the types are set
    assert text["kind"] == "values" and text["family"] == "text"
    url = f"/api/cases/{case.id}/nodes/{path.nid}/histogram"
    assert client.post(url, json={"col": "double", "at": path.keep}).status_code == 400
    assert client.post(url, json={"col": "weight", "bins": 0}).status_code == 400
    assert client.post(url, json={"col": "weight", "how": "pie"}).status_code == 400
    assert client.post(url, json={}).status_code == 400
    with pytest.raises(UserError):
        charts.histogram(case, path.nid, "day", grain="decade")


def test_an_empty_table_has_no_bars(client, case, path):
    from tests.helpers import add_step

    none = add_step(case, path.nid, "filter", where={"col": "units", "op": ">", "value": 99})
    for column in ("weight", "day", "carrier"):
        data = post(client, case, path, "histogram", {"col": column, "at": none})
        assert data["bars"] == [] and data["n"] == 0 and data["blank"] == 0
    assert post(client, case, path, "pivot", {"spec": {"rows": ["carrier"], "total_row": True}, "at": none})["count"] == 0
    assert [row[3] for row in post(client, case, path, "stats", {"at": none})["rows"]] == [0] * 6


# ---------------------------------------------------------------- lanes


@pytest.mark.parametrize(
    "what, body",
    [("pivot", {"spec": SPEC}), ("stats", {}), ("histogram", {"col": "weight"})],
)
def test_every_read_of_a_board_runs_on_the_lane_of_its_request(client, case, path, monkeypatch, what, body):
    entered, real = [], case.db

    def spy(lane=None):
        entered.append(lane)
        return real(lane)

    monkeypatch.setattr(case, "db", spy)
    post(client, case, path, what, {**body, "at": path.keep}, lane="explore")
    assert entered[0] == "explore"  # the lane is entered first, before anything waits for the engine
    del entered[:]
    post(client, case, path, what, {**body, "at": path.keep}, lane=None)
    assert entered[0] is None
    bad = client.post(f"/api/cases/{case.id}/nodes/{path.nid}/{what}", json=body, headers={"X-Lane": "fast"})
    assert bad.status_code == 400
