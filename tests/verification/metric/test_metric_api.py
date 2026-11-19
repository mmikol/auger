"""The Metric view (SPEC 45): a view step of type "metric" that works out one or more numbers over the rows that flow
into it, each a card. Through the HTTP API, on made-up tables of other languages and domains; every expected number
is worked out here in plain Python from the same rows (statistics, sums by hand), never read from the app."""

from __future__ import annotations

import math
import statistics

import pytest

from app import cases, engine
from app.config import limits

# A fruit shop in Japan (made up): store, sales, quantity, day, customer. Blanks on purpose.
HEAD = ["店舗", "売上", "数量", "日付", "顧客"]
ROWS = [
    ["東京", 1200.5, 3, "2026-02-01", "c1"],
    ["大阪", 800.0, 5, "2026-02-03", "c2"],
    ["東京", None, 2, "2026-02-04", "c1"],
    ["福岡", 450.25, None, "2026-02-07", "c3"],
    ["大阪", 990.0, 7, "2026-02-09", "c4"],
    ["東京", 300.0, 1, "2026-02-11", "c2"],
]


def _csv(head: list[str], rows: list[list]) -> bytes:
    def cell(value) -> str:
        if value is None:
            return ""
        return f"{value:g}" if isinstance(value, float) else str(value)

    return ("\n".join([",".join(head), *(",".join(cell(value) for value in row) for row in rows)]) + "\n").encode()


def _col(name: str) -> list:
    return [row[HEAD.index(name)] for row in ROWS]


def _filled(name: str) -> list:
    return [value for value in _col(name) if value is not None]


def _quantile(values: list[float], share: float) -> float:
    """Linear interpolation between the two nearest ranks (what quantile_cont does), by hand."""
    ordered = sorted(values)
    spot = (len(ordered) - 1) * share
    low = math.floor(spot)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (spot - low) * (ordered[high] - ordered[low])


def _pairs(a: str, b: str) -> list[tuple[float, float]]:
    return [(x, y) for x, y in zip(_col(a), _col(b)) if x is not None and y is not None]


@pytest.fixture
def shop(client):
    cid = client.post("/api/cases", json={"name": "果物"}).json()["case"]["id"]
    nid = client.post(f"/api/cases/{cid}/files", files={"files": ("shop.csv", _csv(HEAD, ROWS), "text/csv")}).json()["added"][0]
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    types = {column["name"]: column["family"] for column in state["nodes"][nid]["columns"]}
    assert types == {"店舗": "text", "売上": "decimal", "数量": "int", "日付": "date", "顧客": "text"}, types
    return cid, nid


def _add(client, cid: str, nid: str, metrics: list[dict], at: int | None = None) -> dict:
    body = {"op": "view", "params": {"type": "metric", "spec": {"metrics": metrics}}}
    if at is not None:
        body["at"] = at
    return client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json=body)


def _read(client, cid: str, nid: str, sid: str, spec: dict | None = None) -> dict:
    if spec is None:
        step = next(step for step in client.get(f"/api/cases/{cid}/state").json()["recipe"]["nodes"][nid]["steps"] if step["id"] == sid)
        spec = step["params"]["spec"]
    answer = client.post(f"/api/cases/{cid}/nodes/{nid}/metric", json={"spec": spec, "at": sid})
    assert answer.status_code == 200, answer.text[:400]
    return answer.json()


def _values(answer: dict) -> dict:
    return {metric["name"]: metric["value"] for metric in answer["metrics"]}


SALES, QTY = _filled("売上"), _filled("数量")
EXPECTED = {  # name -> (metric, value worked out by hand)
    "count": ({"agg": "count"}, len(ROWS)),
    "count_売上": ({"agg": "count", "col": "売上"}, len(SALES)),
    "count_distinct_店舗": ({"agg": "count_distinct", "col": "店舗"}, len(set(_filled("店舗")))),
    "sum_数量": ({"agg": "sum", "col": "数量"}, sum(QTY)),
    "mean_売上": ({"agg": "avg", "col": "売上"}, statistics.fmean(SALES)),
    "median_売上": ({"agg": "median", "col": "売上"}, statistics.median(SALES)),
    "min_売上": ({"agg": "min", "col": "売上"}, min(SALES)),
    "max_日付": ({"agg": "max", "col": "日付"}, max(_filled("日付"))),
    "p90_売上": ({"agg": "p90", "col": "売上"}, _quantile(SALES, 0.9)),
    "p25_売上": ({"agg": "pct", "col": "売上", "p": 25}, _quantile(SALES, 0.25)),
    "stddev_売上": ({"agg": "stddev", "col": "売上"}, statistics.stdev(SALES)),
    "var_数量": ({"agg": "var", "col": "数量"}, statistics.variance(QTY)),
    "first_日付": ({"agg": "first", "col": "日付"}, _filled("日付")[0]),
    "last_顧客": ({"agg": "last", "col": "顧客"}, _filled("顧客")[-1]),
    "mode_店舗": ({"agg": "mode", "col": "店舗"}, statistics.mode(_filled("店舗"))),
    "list_店舗": ({"agg": "list", "col": "店舗"}, ", ".join(_filled("店舗"))),
    "list_distinct_店舗": ({"agg": "list_distinct", "col": "店舗"}, ", ".join(sorted(set(_filled("店舗"))))),
    "product_数量": ({"agg": "product", "col": "数量"}, math.prod(QTY)),
    "weighted_mean_売上_by_数量": (
        {"agg": "wavg", "col": "売上", "weight": "数量"},
        sum(x * w for x, w in _pairs("売上", "数量")) / sum(w for _, w in _pairs("売上", "数量")),
    ),
    "arg_max_顧客_by_売上": ({"agg": "at_max", "col": "顧客", "by": "売上"}, ROWS[max(range(len(ROWS)), key=lambda i: ROWS[i][1] or -1)][4]),
    "arg_min_顧客_by_売上": ({"agg": "at_min", "col": "顧客", "by": "売上"}, ROWS[min(range(len(ROWS)), key=lambda i: ROWS[i][1] if ROWS[i][1] is not None else 1e18)][4]),
    "corr_売上_数量": ({"agg": "corr", "col": "売上", "with": "数量"}, statistics.correlation(*zip(*_pairs("売上", "数量")))),
    "slope_売上_数量": (
        {"agg": "slope", "col": "売上", "with": "数量"},
        statistics.linear_regression([w for _, w in _pairs("売上", "数量")], [x for x, _ in _pairs("売上", "数量")]).slope,
    ),
}


def _same(got, want) -> bool:
    if isinstance(want, float) or isinstance(got, float):
        return got is not None and math.isclose(float(got), float(want), rel_tol=1e-9, abs_tol=1e-9)
    return got == want


def test_every_aggregation_of_group_by_is_a_card_with_its_formal_default_name(client, shop):
    cid, nid = shop
    listed = [metric for metric, _ in EXPECTED.values()]
    half = len(listed) // 2  # two views: more than AUGER_METRIC_CARDS in one is refused (a test below)
    made = [_add(client, cid, nid, part) for part in (listed[:half], listed[half:])]
    assert [one.status_code for one in made] == [200, 200], made[0].text[:400]
    parts = [_read(client, cid, nid, one.json()["step_id"]) for one in made]
    answer = {"rows": parts[0]["rows"], "metrics": parts[0]["metrics"] + parts[1]["metrics"]}
    assert parts[1]["rows"] == answer["rows"] == len(ROWS)
    assert [metric["name"] for metric in answer["metrics"]] == list(EXPECTED)
    assert all(metric["error"] is None for metric in answer["metrics"]), [m for m in answer["metrics"] if m["error"]]
    for name, (_, want) in EXPECTED.items():
        assert _same(_values(answer)[name], want), (name, _values(answer)[name], want)
    families = {metric["name"]: metric["family"] for metric in answer["metrics"]}
    assert families["count"] == "int" and families["sum_数量"] == "int" and families["max_日付"] == "date" and families["mean_売上"] == "decimal"


def test_every_aggregation_the_catalog_offers_is_one_measures_knows():
    from app import catalog, measures

    view = next(entry for entry in catalog.catalog()["views"] if entry["params"]["type"] == "metric")
    assert view["label"] == "Metric" and view["group"] == "Show"
    assert {"kpi", "scorecard", "big number", "card", "headline number"} <= set(view["synonyms"])
    group = next(entry for entry in catalog.catalog()["nodes"] if entry["kind"] == "group")
    offered = next(field for field in group["fields"] if field["name"] == "aggs")["numbers"]
    assert [option["value"] for option in view["numbers"]] == list(measures.AGGS) == [option["value"] for option in offered if option["value"] != "share"]
    assert [option["label"] for option in view["numbers"]] == [option["label"] for option in offered if option["value"] != "share"]


def test_a_condition_keeps_only_the_rows_where_it_holds(client, shop):
    cid, nid = shop
    tokyo = [row for row in ROWS if row[0] == "東京"]
    listed = [
        {"agg": "sum", "col": "数量", "where": "\"店舗\" = '東京'"},
        {"agg": "count", "where": "\"売上\" > 500"},
        {"agg": "avg", "col": "売上", "where": "\"日付\" >= DATE '2026-02-05'", "name": "later"},
        {"agg": "count", "where": "\"店舗\" = 'nowhere'", "name": "none"},
        {"agg": "sum", "col": "売上", "where": "\"店舗\" = 'nowhere'", "name": "nothing"},
    ]
    sid = _add(client, cid, nid, listed).json()["step_id"]
    got = _values(_read(client, cid, nid, sid))
    later = [row[1] for row in ROWS if row[3] >= "2026-02-05" and row[1] is not None]
    assert got["sum_数量"] == sum(row[2] for row in tokyo if row[2] is not None)
    assert got["count"] == sum(1 for row in ROWS if row[1] is not None and row[1] > 500)
    assert _same(got["later"], statistics.fmean(later))
    assert got["none"] == 0 and got["nothing"] == 0  # a count and a sum of no rows are 0, as in a Group by


def test_a_formula_over_aggregates_is_worked_out_as_typed(client, shop):
    cid, nid = shop
    listed = [
        {"formula": 'sum("売上") / count(DISTINCT "顧客")', "name": "sales_per_customer"},
        {"formula": "sum(\"数量\") FILTER (WHERE \"店舗\" = '大阪') * 1.0 / count(*)", "name": "osaka_share"},
        {"formula": 'max("日付") - min("日付")', "name": "days"},
        {"formula": 'round(avg("売上") / 7, 3)'},
        {"formula": 'sum("数量") / 0'},
    ]
    sid = _add(client, cid, nid, listed).json()["step_id"]
    answer = _read(client, cid, nid, sid)
    got = _values(answer)
    assert _same(got["sales_per_customer"], sum(SALES) / len(set(_filled("顧客"))))
    assert _same(got["osaka_share"], sum(row[2] for row in ROWS if row[0] == "大阪") / len(ROWS))
    assert got["days"] == 10  # 2026-02-11 minus 2026-02-01
    assert _same(got["formula"], round(statistics.fmean(SALES) / 7, 3))
    assert got["formula_2"] is None and answer["metrics"][4]["error"] is None  # a division by zero is blank, as everywhere


def test_errors_are_per_card_one_short_line_and_the_other_cards_are_still_worked_out(client, shop):
    cid, nid = shop
    listed = [
        {"agg": "count"},
        {"agg": "sum", "col": "店舗"},
        {"agg": "sum", "col": "gone"},
        {"agg": "sum"},
        {"formula": ""},
        {"formula": '"数量" + 1', "name": "not_aggregated"},
        {"formula": "sum(CAST(\"店舗\" AS INTEGER))", "name": "bad_cast"},
        {"agg": "max", "col": "数量", "where": "\"nowhere\" > 1", "name": "bad_condition"},
        {"agg": "sum", "col": "数量"},
    ]
    sid = _add(client, cid, nid, listed).json()["step_id"]
    answer = _read(client, cid, nid, sid)
    errors = {metric["name"]: metric["error"] for metric in answer["metrics"]}
    assert errors["count"] is None and errors["sum_数量"] is None
    assert _values(answer)["count"] == len(ROWS) and _values(answer)["sum_数量"] == sum(QTY)
    assert errors["sum_店舗"] == '"店舗" is not a number.'
    assert errors["sum_gone"].startswith('The column "gone" no longer exists')
    assert errors["sum"] == "Pick a column to calculate with."
    assert errors["formula"] == "The formula is empty."
    assert errors["not_aggregated"].startswith("The formula does not work:")
    assert errors["bad_cast"].startswith("The formula does not work:") and "東京" in errors["bad_cast"] or "大阪" in errors["bad_cast"]
    assert errors["bad_condition"].startswith("The metric does not work:") or "nowhere" in errors["bad_condition"]
    for metric in answer["metrics"]:
        assert metric["error"] is None or ("\n" not in metric["error"] and len(metric["error"]) < 200), metric
        assert metric["error"] is None or metric["value"] is None


def test_the_spec_is_checked_on_the_way_in_and_nothing_is_saved_when_it_is_refused(client, shop):
    cid, nid = shop
    rev = client.get(f"/api/cases/{cid}/state").json()["rev"]
    refused = [
        ([{"agg": "total"}], "pick what to calculate"),
        ([{"agg": "sum", "col": 5}], "is a column name"),
        ([{"agg": "sum", "col": "数量", "formula": "sum(x)"}], "not both"),
        ([{"formula": "sum(x)", "where": "x > 1"}], "inside it"),
        ([{"agg": "count", "colour": "red"}], "does not take: colour"),
        ([{"agg": "count", "format": {"style": "money"}}], '"money" is not a format'),
        ([{"agg": "count", "format": {"style": "number", "decimals": 99}}], "AUGER_PLACES_MAX"),
        ([{"agg": "count", "format": {"style": "number", "decimals": 1.5}}], "decimals"),
        ([{"agg": "count", "name": "n"}, {"agg": "sum", "col": "数量", "name": "N"}], 'Two metrics are named "N"'),
        ([{"agg": "count", "name": "__secret"}], "cannot start with"),
        ([{"agg": "pct", "col": "売上", "p": 140}], "0 to 100"),
        ([5], "cannot be read"),
    ]
    for listed, said in refused:
        answer = _add(client, cid, nid, listed)
        assert answer.status_code == 400, (listed, answer.text[:300])
        assert said.lower() in answer.json()["error"]["message"].lower() + " " + str(answer.json()["error"]["hint"]).lower(), (listed, answer.json())
    bad = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "view", "params": {"type": "metric", "spec": {"metrics": "all"}}})
    assert bad.status_code == 400
    assert client.get(f"/api/cases/{cid}/state").json()["rev"] == rev


def test_a_formula_or_condition_is_kept_as_typed_and_what_does_not_read_is_the_cards_error(client, shop):
    cid, nid = shop
    listed = [
        {"formula": "1; DROP TABLE x", "name": "two"},
        {"formula": "(SELECT count(*) FROM other)", "name": "other"},
        {"agg": "count", "where": "\"数量\" >", "name": "half"},
        {"formula": " sum(\"数量\") ", "name": "spaced "},
        {"agg": "count"},
    ]
    made = _add(client, cid, nid, listed)
    assert made.status_code == 200, made.text[:300]
    sid = made.json()["step_id"]
    saved = next(step for step in made.json()["recipe"]["nodes"][nid]["steps"] if step["id"] == sid)["params"]["spec"]["metrics"]
    assert saved[3] == {"name": "spaced ", "formula": " sum(\"数量\") "}  # a pause in typing changes nothing in the box
    answer = _read(client, cid, nid, sid)
    errors = [metric["error"] for metric in answer["metrics"]]
    assert "single expression" in errors[0] and 'reads the table "other"' in errors[1] and errors[2].startswith('The condition "')
    assert errors[3] is None and answer["metrics"][3]["value"] == sum(QTY) and answer["metrics"][4]["value"] == len(ROWS)


def test_formats_are_kept_as_given(client, shop):
    cid, nid = shop
    listed = [
        {"agg": "avg", "col": "売上", "format": {"style": "currency", "decimals": 2, "currency": " JPY "}},
        {"formula": "count(*) FILTER (WHERE \"店舗\" = '東京') / count(*)", "name": "tokyo", "format": {"style": "percent", "decimals": 1}},
        {"agg": "sum", "col": "売上", "format": {"style": "compact"}},
        {"agg": "count", "format": {}},
        {"agg": "count", "name": "plain", "format": {"style": "number", "decimals": 0}},
    ]
    sid = _add(client, cid, nid, listed).json()["step_id"]
    saved = next(step for step in client.get(f"/api/cases/{cid}/state").json()["recipe"]["nodes"][nid]["steps"] if step["id"] == sid)["params"]["spec"]
    assert [metric.get("format") for metric in saved["metrics"]] == [
        {"style": "currency", "decimals": 2, "currency": "JPY"}, {"style": "percent", "decimals": 1}, {"style": "compact"},
        {"style": "number"}, {"style": "number", "decimals": 0},
    ]
    assert _same(_values(_read(client, cid, nid, sid))["tokyo"], 3 / 6)


def test_a_new_metric_view_starts_with_one_card_the_count_of_rows(client, shop):
    cid, nid = shop
    made = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "view", "params": {"type": "metric"}})
    assert made.status_code == 200
    sid = made.json()["step_id"]
    step = next(step for step in made.json()["recipe"]["nodes"][nid]["steps"] if step["id"] == sid)
    assert step["params"] == {"type": "metric", "title": "", "spec": {"metrics": [{"agg": "count"}]}, "height": None}
    assert _read(client, cid, nid, sid)["metrics"] == [
        {"id": None, "name": "count", "value": len(ROWS), "type": "BIGINT", "family": "int", "col": None, "error": None},
    ]
    assert made.json()["nodes"][nid]["sentences"][sid] == "Metric"


def test_the_metrics_are_of_the_rows_that_flow_into_the_view_and_build_nothing(client, shop):
    cid, nid = shop
    case = cases.get(cid)
    first = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "filter", "params": {"where": {"col": "店舗", "op": "=", "value": "東京"}}})
    assert first.status_code == 200
    hashes = engine.hashes(case)
    sid = _add(client, cid, nid, [{"agg": "count"}, {"agg": "sum", "col": "数量"}], at=1).json()["step_id"]  # after the types, before the filter
    after = _add(client, cid, nid, [{"agg": "count"}, {"agg": "sum", "col": "数量"}]).json()["step_id"]
    assert engine.hashes(case) == hashes
    assert _values(_read(client, cid, nid, sid)) == {"count": len(ROWS), "sum_数量": sum(QTY)}
    tokyo = [row for row in ROWS if row[0] == "東京"]
    assert _values(_read(client, cid, nid, after)) == {"count": len(tokyo), "sum_数量": sum(row[2] for row in tokyo)}


def test_a_rename_before_the_view_moves_the_names_in_its_spec_formulas_included(client, shop):
    cid, nid = shop
    listed = [
        {"agg": "sum", "col": "数量", "where": "\"店舗\" = '東京' AND \"数量\" > 1"},
        {"agg": "wavg", "col": "売上", "weight": "数量"},
        {"agg": "at_max", "col": "店舗", "by": "売上"},
        {"formula": "sum(\"数量\") FILTER (WHERE \"店舗\" = '大阪') + count(\"顧客\")", "name": "mixed"},
        {"formula": "list_sum(list_transform([1, 2], lambda 数量: 数量 * 2)) + count(*)", "name": "lambda"},
        {"formula": "count(*) FILTER (WHERE \"店舗\" = '店舗')", "name": "quoted_text"},
    ]
    sid = _add(client, cid, nid, listed).json()["step_id"]
    before = _values(_read(client, cid, nid, sid))
    renamed = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "rename", "params": {"map": {"数量": "qty", "店舗": "store front"}}, "at": 0})
    assert renamed.status_code == 200, renamed.text[:300]
    spec = next(step for step in renamed.json()["recipe"]["nodes"][nid]["steps"] if step["id"] == sid)["params"]["spec"]
    moved = spec["metrics"]
    assert moved[0]["col"] == "qty" and moved[0]["where"] == "\"store front\" = '東京' AND \"qty\" > 1"
    assert moved[1] == {"agg": "wavg", "col": "売上", "weight": "qty"}
    assert moved[2] == {"agg": "at_max", "col": "store front", "by": "売上"}
    assert moved[3]["formula"] == "sum(\"qty\") FILTER (WHERE \"store front\" = '大阪') + count(\"顧客\")"
    assert moved[4]["formula"] == listed[4]["formula"]  # a lambda's argument is no column
    assert moved[5]["formula"] == "count(*) FILTER (WHERE \"store front\" = '店舗')"  # a text in quotes stays
    after = _read(client, cid, nid, sid)
    assert all(metric["error"] is None for metric in after["metrics"]), after
    names = [metric["name"] for metric in after["metrics"]]
    assert names[:3] == ["sum_qty", "weighted_mean_売上_by_qty", "arg_max_store front_by_売上"]
    assert list(_values(after).values()) == list(before.values())


def test_a_bare_name_is_renamed_bare_or_quoted_as_it_must_be():
    from app.metrics import rename_sql

    assert rename_sql("sum(units) / count(DISTINCT region)", {"units": "qty"}) == "sum(qty) / count(DISTINCT region)"
    assert rename_sql("sum(units)", {"UNITS": "unit count"}) == 'sum("unit count")'
    assert rename_sql("sum(units)", {"units": "select"}) == 'sum("select")'
    assert rename_sql("sum(units) -- units\n + 1", {"units": "n"}) == "sum(n) -- units\n + 1"
    assert rename_sql("sum(\"Größe\") + max(größe2)", {"größe": "taille"}) == 'sum("taille") + max(größe2)'
    assert rename_sql("sum(t.units)", {"units": "n"}) == "sum(t.units)"
    assert rename_sql("sum(units", {"units": "n"}) == "sum(units"  # does not read: left as typed
    assert rename_sql("count(*)", {}) == "count(*)"


def test_the_number_of_metrics_is_a_setting_and_the_refusal_names_the_number_and_the_setting(client, shop, monkeypatch):
    cid, nid = shop
    assert limits.METRIC_CARDS == 20
    many = [{"agg": "count", "name": f"n{i}"} for i in range(21)]
    answer = _add(client, cid, nid, many)
    assert answer.status_code == 400
    assert answer.json()["error"]["message"] == "A Metric view shows at most 20 metrics (AUGER_METRIC_CARDS); this one has 21."
    assert _add(client, cid, nid, many[:20]).status_code == 200
    monkeypatch.setattr(limits, "METRIC_CARDS", 2)
    answer = _add(client, cid, nid, many[:3])
    assert answer.json()["error"]["message"] == "A Metric view shows at most 2 metrics (AUGER_METRIC_CARDS); this one has 3."
    listed = client.get("/api/settings").json()
    assert any(entry["name"] == "METRIC_CARDS" and entry.get("page") for entry in listed["limits"]), [e for e in listed["limits"] if e["name"] == "METRIC_CARDS"]


def test_the_route_reads_a_draft_spec_and_refuses_one_that_cannot_be_read(client, shop):
    cid, nid = shop
    sid = _add(client, cid, nid, [{"agg": "count"}]).json()["step_id"]
    draft = {"metrics": [{"agg": "max", "col": "売上", "id": "a"}, {"agg": "min", "col": "売上", "id": "b"}]}
    answer = _read(client, cid, nid, sid, draft)
    assert [(metric["id"], metric["value"]) for metric in answer["metrics"]] == [("a", max(SALES)), ("b", min(SALES))]
    bad = client.post(f"/api/cases/{cid}/nodes/{nid}/metric", json={"spec": {"metrics": [{"agg": "nothing"}]}, "at": sid})
    assert bad.status_code == 400
    gone = client.post(f"/api/cases/{cid}/nodes/missing/metric", json={"spec": draft})
    assert gone.status_code == 404


def test_default_names_are_the_ones_the_page_shows_before_a_read():
    from app.metrics import names

    listed = [{"agg": "count"}, {"agg": "count"}, {"agg": "count", "name": "count_2"}, {"formula": ""}, {"formula": "x"}]
    assert names({"metrics": listed}) == ["count", "count_3", "count_2", "formula", "formula_2"]  # tests/verification/js/data-metric.test.mjs
    assert names({"metrics": [{"agg": "pct", "col": "Größe", "p": 2.5}, {"agg": "slope", "col": "y", "with": "x"}, {"agg": "sum"}]}) == [
        "p2_5_Größe", "slope_y_x", "sum",
    ]
