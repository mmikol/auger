"""Regressions from attacking charts and pins: odd specs and documents, columns named like the
aliases the queries use, odd keys, and every chart Explore offers to pin on the practice case."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import charts, explore
from app.case import Case
from app.errors import UserError
from tests.helpers import add_table
from tests.verification.charts_api.test_kit import CHANNEL, COST, LATE, REGION, ROWS, TOTAL_COST, book, grouped, late_rate, near  # noqa: F401
from tests.verification.charts_api.test_story import DELIVERED, LATE_RATE, practice  # noqa: F401

Book = tuple[Case, str, list[dict]]


def draw(book: Book, **spec: object) -> tuple[dict, list[dict], str]:  # noqa: F811
    spec = {"node": book[1], **spec}
    data = charts.chart_data(book[0], spec)
    return data, *charts.chart_story(spec, data)


# ---------------------------------------------------------------- specs that are not what they should be


def test_the_highest_date_is_not_a_number_to_draw(book: Book) -> None:  # noqa: F811
    for agg, word in (("max", "highest"), ("min", "lowest")):
        with pytest.raises(UserError) as told:
            draw(book, type="bar", x={"col": REGION}, measure={"kind": "agg", "agg": agg, "col": "day"})
        assert told.value.message == f'"day" is not a number, so its {word} value cannot be drawn.'
    data, _, _ = draw(book, type="bar", x={"col": CHANNEL}, measure={"kind": "agg", "agg": "max", "col": "units"})
    assert {row["value"] for row in data["rows"]} == {40}


@pytest.mark.parametrize("kind", ["number", "waterfall", "bridge", "dumbbell"])
@pytest.mark.parametrize("compare", [5, "before", [], True, {"kind": "rest"}, {"kind": "split"}, {"kind": "split", "col": "product", "at": 3}, {"kind": "filters", "a": 1}])
def test_a_comparison_that_cannot_be_read_is_refused(book: Book, kind: str, compare: object) -> None:  # noqa: F811
    with pytest.raises(UserError):
        draw(book, type=kind, x={"col": REGION}, measure=LATE, compare=compare)


@pytest.mark.parametrize("field", ["x", "series", "measure", "filter", "top", "highlight", "reference", "y", "measures", "columns", "time"])
@pytest.mark.parametrize("junk", [5, "zz", [1], {"col": 5}, True, {"kind": "zz"}])
def test_junk_in_a_spec_is_a_plain_refusal_or_ignored(client: TestClient, case: Case, field: str, junk: object) -> None:
    nid = add_table(case, "t", ["who", "amount", "day"], [["a", "1", "2026-01-05"], ["b", "2", "2026-02-05"]], types={"amount": "int", "day": "date"})
    for kind in charts.TYPES:
        base = {"type": kind, "node": nid, "x": {"col": "amount" if kind in ("hist", "scatter") else "who"}, "series": {"col": "who"},
                "compare": {"kind": "split", "col": "day", "at": "2026-02-01"}, "y": {"col": "amount"}}  # fmt: skip
        answer = client.post(f"/api/cases/{case.id}/charts/data", json={"spec": {**base, field: junk}})
        assert answer.status_code in (200, 400), (kind, answer.text)
        if answer.status_code == 400:
            assert answer.json()["error"]["code"] == "bad_request" and answer.json()["error"]["message"]


# ---------------------------------------------------------------- documents that are not what they should be


def test_a_deck_with_slides_that_are_not_slides_loses_nothing(client: TestClient, case: Case) -> None:
    nid = add_table(case, "t", ["who", "amount"], [["a", "1"], ["b", "2"]], types={"amount": "int"})
    odd = {"title": "Mine", "seq": [1], "slides": [1, None, {"id": 5}, {"id": "sl2", "layout": ["chart"], "charts": "ch1", "title": "Kept"}]}
    client.put(f"/api/cases/{case.id}/docs/deck", json=odd)
    spec = {"type": "bar", "node": nid, "x": {"col": "who"}}
    for target, where in (("sl2", 4), ("new:driver", 5), ("appendix", 6), ("tray", None)):
        out = client.post(f"/api/cases/{case.id}/pin", json={"chart": spec, "slide": target})
        assert out.status_code == 200, out.text
        slides = out.json()["deck"]["slides"]
        assert slides[:3] == [1, None, {"id": 5}] and slides[3]["title"] == "Kept" and slides[3]["charts"] == "ch1"
        if where is not None:
            assert slides[where]["id"] == out.json()["slide"] and slides[where]["charts"] == [out.json()["chart"]["id"]]
    assert out.json()["deck"]["title"] == "Mine"
    client.put(f"/api/cases/{case.id}/docs/charts", json={"seq": "x", "charts": [1, None, {"id": 5}, {"id": "ch7", "facts": "zz", **spec}]})
    status = client.get(f"/api/cases/{case.id}/charts/status").json()["charts"]
    assert list(status) == ["5", "ch7"] and status["ch7"]["status"] == "numbers_changed" and status["5"]["status"] == "broken"
    assert client.post(f"/api/cases/{case.id}/pin", json={"chart": spec}).json()["chart"]["id"] == "ch8"
    assert client.delete(f"/api/cases/{case.id}/charts/ch7").status_code == 200


def test_without_a_deck_module_maker_the_skeleton_of_the_spec_is_used(client: TestClient, case: Case, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr("app.deck.new_deck")
    nid = add_table(case, "t", ["who", "amount"], [["a", "1"], ["b", "2"]], types={"amount": "int"})
    out = client.post(f"/api/cases/{case.id}/pin", json={"chart": {"type": "bar", "node": nid, "x": {"col": "who"}}, "slide": "sl2"}).json()
    deck = out["deck"]
    assert [(slide["id"], slide["role"], slide["layout"]) for slide in deck["slides"]] == [
        ("sl1", "answer", "numbers"), ("sl2", "driver", "chart"), ("sl3", "size", "numbers"), ("sl4", "plan", "plan"), ("sl5", "risks", "two_columns")]  # fmt: skip
    assert deck["title"] == "Test case" and deck["slides"][1]["charts"] == ["ch1"]
    assert [row["label"] for row in deck["slides"][3]["plan"]] == ["Stop it now", "Fix the cause", "Keep it fixed"]
    again = client.post(f"/api/cases/{case.id}/pin", json={"chart": {"type": "bar", "node": nid, "x": {"col": "who"}}, "slide": "sl2"}).json()
    assert again["slide"] == "sl6" and again["deck"]["seq"] == 6


# ---------------------------------------------------------------- names and keys that need care


def test_columns_named_like_the_aliases_of_the_queries(case: Case) -> None:
    header = ["k", "o", "n", "v", "x", "y", "r", "m0", "k0", "s"]
    rows = [[f"g{i % 3}", f"h{i % 2}", str(i), str(i * 1.5), str(i % 7), str(i * 2), str(i), str(i % 4), f"z{i % 5}", f"q{i % 2}"] for i in range(60)]
    numbers = {name: "int" for name in ("n", "x", "y", "r", "m0")} | {"v": "decimal"}
    nid = add_table(case, "select", header, rows, types=numbers)
    total = {"kind": "agg", "agg": "sum", "col": "n"}
    by_k = charts.chart_data(case, {"type": "bar", "node": nid, "measure": total, "x": {"col": "k"}, "top": 2, "sort": "label"})
    assert [(row["key"], row["value"]) for row in by_k["rows"]] == [("g0", sum(range(0, 60, 3))), ("g1", sum(range(1, 60, 3)))]
    assert by_k["other"]["value"] == sum(range(2, 60, 3)) and by_k["overall"]["value"] == sum(range(60))
    lines = charts.chart_data(case, {"type": "line", "node": nid, "measure": {"kind": "agg", "agg": "avg", "col": "v"}, "x": {"col": "o"}, "series": {"col": "k"}})
    assert lines["x"] == ["h0", "h1"] and len(lines["series"]) == 3
    assert near(lines["series"][0]["values"][0], sum(i * 1.5 for i in range(0, 60, 6)) / 10)
    heat = charts.chart_data(case, {"type": "heatmap", "node": nid, "measure": total, "x": {"col": "r", "bins": [30]}, "series": {"col": "o"}})
    assert sorted(cell[2] for cell in heat["cells"]) == sorted(sum(i for i in range(60) if (i < 30) == low and i % 2 == odd) for low in (True, False) for odd in (0, 1))
    table = charts.chart_data(case, {"type": "table", "node": nid, "x": [{"col": "k0"}, {"col": "o"}], "measure": total, "measures": [{"kind": "agg", "agg": "max", "col": "m0"}]})
    assert table["total"] == 10 and table["rows"][0][2] == max(sum(i for i in range(60) if i % 5 == a and i % 2 == b) for a in range(5) for b in range(2))
    dots = charts.chart_data(case, {"type": "scatter", "node": nid, "x": {"col": "x"}, "y": {"col": "y"}})
    assert sorted(map(tuple, (point[:2] for point in dots["points"]))) == sorted((i % 7, i * 2) for i in range(60))
    per = charts.chart_data(case, {"type": "scatter", "node": nid, "x": {"col": "x"}, "measure": total, "series": {"col": "k"}})
    assert sorted(point[1] for point in per["points"]) == sorted(sum(range(j, 60, 3)) for j in range(3))
    assert charts.chart_data(case, {"type": "hist", "node": nid, "x": {"col": "n"}})["n"] == 60
    moved = charts.chart_data(case, {"type": "waterfall", "node": nid, "measure": total, "x": {"col": "k"}, "compare": {"kind": "split", "col": "r", "at": 30}})
    assert near(moved["start"]["value"] + sum(step["delta"] for step in moved["steps"]), moved["end"]["value"])
    assert (moved["start"]["value"], moved["end"]["value"], moved["over_time"]) == (sum(range(30)), sum(range(30, 60)), False)


def test_keys_that_are_yes_no_blank_or_very_large(case: Case) -> None:
    big = 9007199254740993  # past what a browser's numbers hold
    rows = [[flag, str(big + i % 3), "1"] for i, flag in enumerate(["true"] * 5 + ["false"] * 3 + [None] * 2 + [""] * 1)]
    nid = add_table(case, "t", ["flag", "big", "one"], rows, types={"flag": "bool", "big": "int", "one": "int"})
    flags = charts.chart_data(case, {"type": "bar", "node": nid, "x": {"col": "flag"}, "highlight": ["Yes"], "top": 1, "sort": "value_asc"})
    assert [(row["key"], row["label"], row["value"]) for row in flags["rows"]] == [(True, "Yes", 5)]
    assert flags["other"]["value"] == 6 and flags["other"]["filter"] == {"col": "flag", "op": "not_in", "value": [True]}
    marked = charts.chart_data(case, {"type": "bar", "node": nid, "x": {"col": "flag"}, "highlight": ["(blank)"], "top": 1, "sort": "value_desc"})
    assert [(row["key"], row["value"]) for row in marked["rows"]] == [(None, 3)] and marked["other"]["value"] == 8
    blanks = charts.chart_data(case, {"type": "bar", "node": nid, "x": {"col": "flag"}, "top": 2, "sort": "value_asc"})
    assert [(row["key"], row["label"], row["value"]) for row in blanks["rows"]] == [(False, "No", 3), (None, "(blank)", 3)]
    assert blanks["other"]["value"] == 5 and blanks["other"]["filter"]["value"] == [False, None]
    bigs = charts.chart_data(case, {"type": "bar", "node": nid, "x": {"col": "big"}, "top": 1, "sort": "label"})
    assert bigs["rows"][0]["key"] == str(big) and bigs["rows"][0]["value"] == 4 and bigs["other"]["value"] == 7
    summed = charts.chart_data(case, {"type": "number", "node": nid, "measure": {"kind": "agg", "agg": "sum", "col": "big"}})
    assert near(summed["items"][0]["value"], float(sum(big + i % 3 for i in range(11))))


# ---------------------------------------------------------------- headlines found wanting


def test_ordered_ranges_that_move_one_way_say_so(book: Book) -> None:  # noqa: F811
    case, nid, rows = book
    measure = {"kind": "agg", "agg": "avg", "col": "units", "name": "Average units"}
    data, facts, headline = draw(book, type="column", measure=measure, x={"col": "units", "bins": [10, 20, 30]})
    first, last = (charts.say(data["rows"][i]["value"], "number") for i in (0, -1))
    assert headline == f"Average units rises with units: {first} (< 10) to {last} (>= 30)"
    assert [fact["key"] for fact in facts] == ["first", "last", "change"]
    data, facts, headline = draw(book, type="column", measure=LATE, x={"col": "units", "bins": [10, 20, 30]})
    top = max(data["rows"], key=lambda row: row["value"])
    assert headline.startswith(f"units {top['label']} has a late rate of ")  # no one-way move: the top range, with its column


def test_a_side_by_side_comparison_is_not_told_as_a_change_over_time(book: Book) -> None:  # noqa: F811
    rows = [row for row in book[2] if row["late"] is not None]
    judged = {"col": "late", "op": "not_blank"}
    web, store = ({"col": CHANNEL, "op": "=", "value": name} for name in ("web", "store"))
    compare = {"kind": "filters", "a": web, "b": store, "a_label": "web", "b_label": "store"}
    a = charts.say(late_rate([row for row in rows if row[CHANNEL] == "web"]), "percent")
    b = charts.say(late_rate([row for row in rows if row[CHANNEL] == "store"]), "percent")
    data, _, headline = draw(book, type="dumbbell", measure=LATE, x={"col": REGION}, compare=compare, filter=judged, highlight=["north"])
    north = next(row for row in data["rows"] if row["key"] == "north")
    assert data["over_time"] is False
    assert headline == f"Late rate for north is {charts.say(north['b'], 'percent')} for store against {charts.say(north['a'], 'percent')} for web"
    data, _, headline = draw(book, type="waterfall", measure=LATE, x={"col": REGION}, compare=compare, filter=judged)
    assert headline.startswith(f"Late rate is {b} for store against {a} for web; ") and " of the " in headline and "rose" not in headline
    data, _, headline = draw(book, type="bridge", measure=LATE, x={"col": REGION}, compare=compare, filter=judged)
    assert " gap in late rate between store and web, " in headline
    data, _, headline = draw(book, type="number", measure=LATE, compare=compare, filter=judged)
    assert headline.startswith(f"Late rate is {b} for store, ") and headline.endswith(f"the {a} for web")


def test_a_label_keeps_its_own_capitals(case: Case) -> None:
    nid = add_table(case, "t", ["what", "day"], [["iPhone", "2026-03-09"]] * 40 + [["eBook", "2026-03-17"]] * 35, types={"day": "date"})
    spec = {"type": "bar", "node": nid, "x": {"col": "what"}}
    assert charts.chart_story(spec, charts.chart_data(case, spec))[1] == "iPhone accounts for 53% of rows (40 of 75)"
    spec = {"type": "column", "node": nid, "x": {"col": "day", "grain": "week"}}
    assert charts.chart_story(spec, charts.chart_data(case, spec))[1] == "The week of Mar 9, 2026 accounts for 53% of rows (40 of 75)"


# ---------------------------------------------------------------- what Explore offers to pin


def test_every_chart_explore_offers_on_the_practice_case_draws_and_pins(practice: tuple[Case, str]) -> None:  # noqa: F811
    case, nid = practice
    kestrel = {"col": "carrier", "op": "=", "value": "Kestrel Logistics"}
    late_count = {"kind": "agg", "agg": "count", "where": {"all": [DELIVERED, {"sql": "delivered_date > promised_date"}]}, "name": "Late shipments"}
    asked = []
    for measure in (LATE_RATE, late_count, {"kind": "agg", "agg": "sum", "col": "freight_cost"}, {"kind": "agg", "agg": "avg", "col": "freight_cost"}):
        base = {"node": nid, "measure": measure, "scope": DELIVERED}
        asked += [base, {**base, "path": [kestrel]}, {**base, "path": [kestrel], "compare": {"kind": "rest"}},
                  {**base, "compare": {"kind": "split", "col": "ship_date", "at": "2026-03-09"}}]  # fmt: skip
    kinds = set()
    before = len(case.get_doc("charts").get("charts") or [])
    pinned = []
    for request in asked:
        out = explore.explore(case, request)
        offered = [found["chart"] for found in out["standouts"] if found.get("chart")] + [found["chart"] for found in out["pairs"]]
        assert offered
        for spec in offered:
            data = charts.chart_data(case, spec)
            drawn = data.get("rows") or data.get("series") or data.get("cells") or data.get("steps") or data.get("by_segment") or data.get("mix")
            assert drawn, spec["title"]
            chart = charts.pin(case, {"chart": spec, "explore": request, "slide": "tray"})["chart"]
            assert chart["headline"] and chart["headline"][-1] != "." and len(chart["headline"]) < 200
            assert chart["facts"], spec["title"]
            kinds.add(spec["type"])
            pinned.append(chart["id"])
            if spec["type"] in ("waterfall", "bridge"):
                steps = [step["delta"] for step in data["steps"]] if spec["type"] == "waterfall" else [
                    part["delta"] if isinstance(part, dict) else part for part in (data["mix"], data["rate"])]  # fmt: skip
                assert near(data["start"]["value"] + sum(steps), data["end"]["value"]), spec["title"]
    assert kinds == {"bar", "column", "line", "heatmap", "waterfall", "bridge", "dumbbell"}
    status = charts.status(case)["charts"]
    assert len(pinned) == len(status) - before > 40 and {status[cid]["status"] for cid in pinned} == {"ok"}
