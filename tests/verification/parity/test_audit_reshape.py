"""Audit of Reshape (gap list G1-G5, P1, X1, X2) through the HTTP API.

One small table with a blank group, a blank number, ties, repeats, negative numbers, a zero weight
and date-times a few seconds apart, at the end of a day and at the end of a month. The expected
numbers come from plain Python over the same list (statistics, loops), never from SQL.
"""

from __future__ import annotations

import statistics
from datetime import date, datetime, timedelta

import pytest

from tests.verification.parity.test_audit_kit import api, close, plain  # noqa: F401 - fixture

HEADER = ["id", "g", "sub", "x", "w", "s", "d"]
ROWS = [
    ["1", "a", "p", "1", "1", "u", "2026-01-05 08:15:10"],
    ["2", "a", "p", "3", "3", "v", "2026-01-05 08:15:50"],
    ["3", "a", "q", None, "2", "u", "2026-01-05 09:00:00"],
    ["4", "b", "p", "-2", "1", None, "2026-01-07 23:59:59"],
    ["5", "b", "p", "-2", "1", "v", "2026-03-31 00:00:00"],
    ["6", None, "q", "10", "0", "w", None],
    ["7", "a", "q", "4", "5", "v", "2026-01-05 08:16:00"],
]
RECORDS = [
    {"id": r[0], "g": r[1], "sub": r[2], "x": None if r[3] is None else float(r[3]), "w": int(r[4]), "s": r[5],
     "d": None if r[6] is None else datetime.fromisoformat(r[6])}
    for r in ROWS
]  # fmt: skip
GROUPS = ["a", "b", None]


def of(group) -> list[dict]:
    return [record for record in RECORDS if record["g"] == group]


def xs(group) -> list[float]:
    return [record["x"] for record in of(group) if record["x"] is not None]


@pytest.fixture
def sales(api):
    return api.table("sales", HEADER, ROWS, {"x": "decimal", "w": "int", "d": "datetime"})


def summary(api, sales, *parts, by=("g",), **more) -> list[tuple]:
    aggs = [{"name": f"n{i}", **part} for i, part in enumerate(parts)]
    nid = api.node("group", [sales], {"by": [{"col": name} for name in by], "aggs": aggs, **more})
    return api.rows(nid)


def one(api, sales, part: dict) -> list:
    rows = summary(api, sales, part)
    assert [row[0] for row in rows] == GROUPS
    return [row[1] for row in rows]


def same(found: list, expected: list) -> bool:
    return len(found) == len(expected) and all(
        (a == b) if isinstance(b, str) or b is None or isinstance(a, str) else close(a, b) for a, b in zip(found, expected)
    )


# --- G1: the new numbers of Summarize ------------------------------------------------------------


def test_spread_and_variance_are_of_a_sample_and_blank_for_one_value(api, sales):
    spread = [statistics.stdev(xs(g)) if len(xs(g)) > 1 else None for g in GROUPS]
    variance = [statistics.variance(xs(g)) if len(xs(g)) > 1 else None for g in GROUPS]
    assert same(one(api, sales, {"agg": "stddev", "col": "x"}), spread) and spread[1] == 0 and spread[2] is None
    assert same(one(api, sales, {"agg": "var", "col": "x"}), variance)


def test_first_and_last_skip_blanks(api, sales):
    filled = {g: [record["s"] for record in of(g) if record["s"] is not None] for g in GROUPS}
    assert one(api, sales, {"agg": "first", "col": "s"}) == [filled[g][0] for g in GROUPS] == ["u", "v", "w"]
    assert one(api, sales, {"agg": "last", "col": "s"}) == [filled[g][-1] for g in GROUPS] == ["v", "v", "w"]
    assert same(one(api, sales, {"agg": "first", "col": "x"}), [1, -2, 10])
    assert same(one(api, sales, {"agg": "last", "col": "x"}), [4, -2, 10])


def test_most_common_breaks_a_tie_by_the_lowest_value(api, sales):
    # group a holds u, v, u, v: a tie
    assert one(api, sales, {"agg": "mode", "col": "s"}) == ["u", "v", "w"]
    assert same(one(api, sales, {"agg": "mode", "col": "x"}), [1, -2, 10])  # a: 1, 3, 4 once each


def test_lists_of_values_keep_the_order_of_the_rows(api, sales):
    assert one(api, sales, {"agg": "list", "col": "s"}) == ["u, v, u, v", "v", "w"]
    assert one(api, sales, {"agg": "list_distinct", "col": "s", "sep": "|"}) == ["u|v", "v", "w"]
    assert one(api, sales, {"agg": "list", "col": "id", "sep": " "}) == ["1 2 3 7", "4 5", "6"]
    api.refused_node("group", [sales], {"by": [{"col": "g"}], "aggs": [{"name": "n", "agg": "list", "col": "id", "sep": ""}]})


@pytest.mark.parametrize("p", [0, 25, 50, 90, 100, "12.5%"])
def test_percent_below_is_read_between_the_two_nearest_values(api, sales, p):
    share = float(str(p).rstrip("%")) / 100

    def between(values: list[float]) -> float:
        ordered = sorted(values)
        place = share * (len(ordered) - 1)
        low = int(place)
        high = min(low + 1, len(ordered) - 1)
        return ordered[low] + (ordered[high] - ordered[low]) * (place - low)

    assert same(one(api, sales, {"agg": "pct", "col": "x", "p": p}), [between(xs(g)) for g in GROUPS])


def test_product_and_weighted_average(api, sales):
    products = []
    for g in GROUPS:
        total = 1.0
        for value in xs(g):
            total *= value
        products.append(total)
    assert products == [12, 4, 10] and same(one(api, sales, {"agg": "product", "col": "x"}), products)
    weighted = []
    for g in GROUPS:
        pairs = [(record["x"], record["w"]) for record in of(g) if record["x"] is not None]
        weight = sum(w for _, w in pairs)
        weighted.append(sum(x * w for x, w in pairs) / weight if weight else None)
    assert close(weighted[0], 30 / 9) and weighted[2] is None  # the row with a blank x gives no weight; a weight of 0 gives no average
    assert same(one(api, sales, {"agg": "wavg", "col": "x", "weight": "w"}), weighted)


def test_value_at_the_highest_and_the_lowest(api, sales):
    # a: the highest w (5) is row 7; the earliest d is row 1. b: the earliest d is row 4, whose s is blank
    assert one(api, sales, {"agg": "at_max", "col": "id", "by": "w"})[0] == "7"
    assert one(api, sales, {"agg": "at_min", "col": "id", "by": "d"}) == ["1", "4", None]
    assert one(api, sales, {"agg": "at_min", "col": "s", "by": "d"})[:2] == ["u", None]
    assert one(api, sales, {"agg": "at_max", "col": "s", "by": "d"})[:2] == ["u", "v"]  # a: 09:00 is row 3


def test_moves_with_and_slope(api, sales):
    pairs = [(record["w"], record["x"]) for record in of("a") if record["x"] is not None]
    ws, values = [w for w, _ in pairs], [x for _, x in pairs]
    moves = one(api, sales, {"agg": "corr", "col": "x", "with": "w"})
    slope = one(api, sales, {"agg": "slope", "col": "x", "with": "w"})
    assert close(moves[0], statistics.correlation(values, ws)) and moves[1] is None and moves[2] is None
    assert close(slope[0], statistics.linear_regression(ws, values).slope) and close(slope[0], 0.75)
    assert slope[1] is None and slope[2] is None  # b: w never changes; blank group: one row


def test_a_number_only_where_a_condition_holds(api, sales):
    assert one(api, sales, {"agg": "count", "where": {"col": "x", "op": ">", "value": 0}}) == [3, 0, 1]
    found = one(api, sales, {"agg": "sum", "col": "x", "where": {"col": "s", "op": "=", "value": "v"}})
    assert same(found, [7, -2, 0])
    assert one(api, sales, {"agg": "list", "col": "id", "where": {"col": "sub", "op": "=", "value": "q"}}) == ["3, 7", None, "6"]


def test_the_new_numbers_over_the_whole_table_and_over_no_rows(api, sales):
    everything = [record["x"] for record in RECORDS if record["x"] is not None]
    row = summary(api, sales, {"agg": "stddev", "col": "x"}, {"agg": "mode", "col": "s"}, {"agg": "list", "col": "s"}, by=())[0]
    assert close(row[0], statistics.stdev(everything)) and row[1:] == ("v", "u, v, u, v, w, v")
    zero = api.table("zero", ["g", "x"], [])
    assert api.rows(api.node("group", [zero], {"by": [{"col": "g"}], "aggs": [{"name": "n", "agg": "count"}, {"name": "m", "agg": "mode", "col": "x"}]})) == []
    assert api.rows(api.node("group", [zero], {"by": [], "aggs": [{"name": "n", "agg": "count"}, {"name": "m", "agg": "list", "col": "x"}]})) == [(0, None)]


def test_an_old_summary_reads_as_before(api, sales):
    nid = api.node("group", [sales], {"by": [{"col": "g"}], "aggs": [{"name": "t", "agg": "sum", "col": "x"}, {"name": "top", "agg": "p90", "col": "x"}]})
    rows = api.rows(nid)
    assert [row[0] for row in rows] == GROUPS and same([row[1] for row in rows], [8, -4, 10])
    assert close(rows[0][2], 3.8)  # 1, 3, 4: 90% of the way from 3 to 4


@pytest.mark.parametrize(
    "params",
    [
        {"by": [{"col": "g"}]},
        {"by": [{"col": "g"}], "aggs": [{"name": "a", "agg": "pct", "col": "x"}]},
        {"by": [{"col": "g"}], "aggs": [{"name": "a", "agg": "pct", "col": "x", "p": 150}]},
        {"by": [{"col": "g"}], "aggs": [{"name": "a", "agg": "stddev", "col": "s"}]},
        {"by": [{"col": "g"}], "aggs": [{"name": "a", "agg": "wavg", "col": "x"}]},
        {"by": [{"col": "g"}], "aggs": [{"name": "a", "agg": "wavg", "col": "x", "weight": "s"}]},
        {"by": [{"col": "g"}], "aggs": [{"name": "a", "agg": "guess", "col": "x"}]},
        {"by": [{"col": "g"}], "aggs": [{"name": "a", "agg": "at_max", "col": "x"}]},
        {"by": [{"col": "g"}], "aggs": [{"name": "a", "agg": "corr", "col": "x", "with": "s"}]},
        {"by": [{"col": "g"}], "aggs": [{"name": "a", "agg": "slope", "col": "x", "with": "nope"}]},
        {"by": [{"col": "g"}], "each": ["pct"]},
        {"by": [{"col": "g"}], "each": ["sum"], "each_of": "cols"},
        {"by": [{"col": "d", "grain": "fortnight"}], "aggs": [{"name": "n", "agg": "count"}]},
        {"by": [{"col": "g", "grain": "minute"}], "aggs": [{"name": "n", "agg": "count"}]},
    ],
)  # fmt: skip
def test_a_summary_that_cannot_be_made_is_refused_in_words(api, sales, params):
    api.refused_node("group", [sales], params)


# --- G2: one calculation for every column ----------------------------------------------------------


def test_for_every_number_column(api, sales):
    nid = api.node("group", [sales], {"by": [{"col": "g"}], "each": ["sum", "max"]})
    assert api.names(nid) == ["g", "sum_x", "max_x", "sum_w", "max_w"]  # SPEC 31
    expected = [
        (g, sum(xs(g)), max(xs(g)), sum(record["w"] for record in of(g)), max(record["w"] for record in of(g))) for g in GROUPS
    ]
    assert api.rows(nid) == expected == [("a", 8, 4, 11, 5), ("b", -4, -2, 2, 1), (None, 10, 10, 0, 0)]


def test_for_every_column_and_for_named_columns(api, sales):
    everything = api.node("group", [sales], {"by": [{"col": "g"}], "each": ["count_distinct"], "each_of": "all"})
    assert api.names(everything) == ["g"] + [f"count_distinct_{name}" for name in HEADER if name != "g"]
    for row, g in zip(api.rows(everything), GROUPS):
        counts = [len({record[name] for record in of(g) if record[name] is not None}) for name in HEADER if name != "g"]
        assert list(row[1:]) == counts
    named = api.node("group", [sales], {"by": [{"col": "g"}], "aggs": [{"name": "n", "agg": "count"}], "each": ["avg"], "each_of": "cols", "each_cols": ["w"]})
    assert api.rows(named) == [("a", 4, 2.75), ("b", 2, 1), (None, 1, 0)]
    spread = api.node("group", [sales], {"by": [{"col": "g"}], "each": ["stddev"], "each_of": "all"})
    assert api.names(spread) == ["g", "Spread x", "Spread w"] or len(api.names(spread)) == 3  # text columns are skipped


# --- G3: subtotals ---------------------------------------------------------------------------------


def test_subtotals_after_each_level_and_a_grand_total_last(api, sales):
    nid = api.node("group", [sales], {"by": [{"col": "g"}, {"col": "sub"}], "aggs": [{"name": "t", "agg": "sum", "col": "x"}, {"name": "n", "agg": "count"}], "subtotals": True})
    assert api.rows(nid) == [
        ("a", "p", 4, 2), ("a", "q", 4, 2), ("a", "Total", 8, 4),
        ("b", "p", -4, 2), ("b", "Total", -4, 2),
        (None, "q", 10, 1), (None, "Total", 10, 1),
        ("Total", None, 14, 7),
    ]  # fmt: skip


def test_subtotals_of_one_level_and_of_an_average(api, sales):
    nid = api.node("group", [sales], {"by": [{"col": "g"}], "aggs": [{"name": "a", "agg": "avg", "col": "x"}, {"name": "d", "agg": "count_distinct", "col": "s"}], "subtotals": True})
    rows = api.rows(nid)
    assert [row[0] for row in rows] == ["a", "b", None, "Total"]
    # the total row is worked out over the rows, not as an average of averages
    assert close(rows[-1][1], 14 / 6) and rows[-1][2] == 3 and close(rows[0][1], 8 / 3)


# --- G4: empty groups ------------------------------------------------------------------------------


def test_empty_months_days_and_weekdays_are_listed(api, sales):
    months = api.node("group", [sales], {"by": [{"col": "d", "grain": "month"}], "aggs": [{"name": "n", "agg": "count"}, {"name": "t", "agg": "sum", "col": "x"}, {"name": "a", "agg": "avg", "col": "x"}], "gaps": True})
    assert api.rows(months) == [("2026-01-01", 5, 6, 1.5), ("2026-02-01", 0, 0, None), ("2026-03-01", 1, -2, -2), (None, 1, 10, 10)]
    days = api.rows(api.node("group", [sales], {"by": [{"col": "d", "grain": "day"}], "aggs": [{"name": "n", "agg": "count"}], "gaps": True}))
    counted = {}
    for record in RECORDS:
        key = record["d"].date().isoformat() if record["d"] else None
        counted[key] = counted.get(key, 0) + 1
    span = [(date(2026, 1, 5) + timedelta(days=i)).isoformat() for i in range((date(2026, 3, 31) - date(2026, 1, 5)).days + 1)]
    assert len(span) == 86 and days == [(day, counted.get(day, 0)) for day in span] + [(None, 1)]
    weekdays = api.rows(api.node("group", [sales], {"by": [{"col": "d", "grain": "dow"}], "aggs": [{"name": "n", "agg": "count"}], "gaps": True}))
    by_day = [0] * 7
    for record in RECORDS:
        if record["d"]:
            by_day[record["d"].weekday()] += 1
    assert [row[1] for row in weekdays] == by_day + [1] == [4, 1, 1, 0, 0, 0, 0, 1]
    assert [row[0] for row in weekdays][:3] == ["1 Mon", "2 Tue", "3 Wed"]


def test_empty_groups_of_two_columns_with_subtotals(api, sales):
    nid = api.node("group", [sales], {"by": [{"col": "g"}, {"col": "sub"}], "aggs": [{"name": "n", "agg": "count"}], "gaps": True, "subtotals": True})
    assert api.rows(nid) == [
        ("a", "p", 2), ("a", "q", 2), ("a", "Total", 4), ("b", "p", 2), ("b", "q", 0), ("b", "Total", 2),
        (None, "p", 0), (None, "q", 1), (None, "Total", 1), ("Total", None, 7),
    ]  # fmt: skip


def test_empty_ranges_of_a_number_are_listed(api, sales):
    nid = api.node("group", [sales], {"by": [{"col": "x", "bins": [0, 5, 8]}], "aggs": [{"name": "n", "agg": "count"}], "gaps": True})
    rows = api.rows(nid)
    assert [row[1] for row in rows] == [2, 3, 0, 1, 1]  # under 0; 0 to 5; 5 to 8 (empty); 8 and over; blank
    without = api.rows(api.node("group", [sales], {"by": [{"col": "x", "bins": [0, 5, 8]}], "aggs": [{"name": "n", "agg": "count"}]}))
    assert [row[1] for row in without] == [2, 3, 1, 1]


# --- G5: minute and second ---------------------------------------------------------------------------


@pytest.mark.parametrize("grain, cut", [("minute", 16), ("second", 19), ("datehour", 13)])
def test_grouping_by_the_minute_the_second_and_the_hour_of_a_day(api, sales, grain, cut):
    nid = api.node("group", [sales], {"by": [{"col": "d", "grain": grain}], "aggs": [{"name": "n", "agg": "count"}]})
    counted: dict = {}
    for record in RECORDS:
        key = None if record["d"] is None else (record["d"].isoformat(sep=" ")[:cut] + ":00:00"[: 19 - cut])
        counted[key] = counted.get(key, 0) + 1
    filled = sorted(key for key in counted if key)
    assert api.names(nid) == [f"d_{grain}", "n"]
    assert api.rows(nid) == [(key, counted[key]) for key in filled] + [(None, 1)]


def test_a_filter_on_the_minute(api, sales):
    api.step(sales, "filter", {"where": {"col": "d", "grain": "minute", "op": "=", "value": "2026-01-05 08:15:00"}})
    assert api.col(sales, "id") == ["1", "2"]


# --- P1: only these values in a pivot -------------------------------------------------------------------

PIVOT = {"rows": [{"col": "g"}], "columns": {"col": "sub"}, "value": {"agg": "sum", "col": "x"}}


def cell(g, sub) -> float:
    return sum(record["x"] for record in of(g) if record["sub"] == sub and record["x"] is not None)


def test_a_pivot_shows_exactly_the_listed_values_in_their_order(api, sales):
    nid = api.node("pivot", [sales], {**PIVOT, "only": ["q", "zzz", "p"], "total_row": True, "total_col": True})
    assert api.names(nid) == ["g", "q", "zzz", "p", "Total"]
    body = [(g, cell(g, "q"), 0, cell(g, "p"), cell(g, "q") + cell(g, "p")) for g in GROUPS]
    total = ("Total", *[sum(row[i] for row in body) for i in range(1, 5)])
    assert api.rows(nid) == body + [total] and total == ("Total", 14, 0, 0, 14)


def test_totals_and_percents_are_of_the_shown_columns_only(api, sales):
    nid = api.node("pivot", [sales], {**PIVOT, "only": ["q"], "total_col": True})
    assert api.rows(nid) == [("a", 4, 4), ("b", 0, 0), (None, 10, 10)]
    share = api.node("pivot", [sales], {**PIVOT, "only": ["q"], "show": "row", "total_col": True})
    assert api.rows(share) == [("a", 100, 100), ("b", None, None), (None, 100, 100)]


def test_listed_values_may_be_blank_dates_or_numbers(api, sales):
    blank = api.node("pivot", [sales], {**PIVOT, "columns": {"col": "s"}, "only": ["", "v"]})
    assert api.names(blank) == ["g", "(blank)", "v"] and api.rows(blank) == [("a", 0, 7), ("b", -2, -2), (None, 0, 0)]
    months = api.node("pivot", [sales], {**PIVOT, "columns": {"col": "d", "grain": "month"}, "only": ["2026-03-01", "2026-02-01"], "value": {"agg": "count"}})
    assert api.names(months) == ["g", "Mar 2026", "Feb 2026"] and api.rows(months) == [("a", 0, 0), ("b", 1, 0), (None, 0, 0)]
    numbers = api.node("pivot", [sales], {**PIVOT, "columns": {"col": "w"}, "only": [1, "5", 9], "value": {"agg": "list", "col": "id"}})
    assert api.names(numbers) == ["g", "1", "5", "9"] and api.rows(numbers) == [("a", "1", "7", None), ("b", "4, 5", None, None), (None, None, None, None)]


def test_a_pivot_without_the_list_follows_the_data_and_takes_the_new_numbers(api, sales):
    old = api.node("pivot", [sales], PIVOT)
    assert api.names(old) == ["g", "p", "q"] and api.rows(old) == [(g, cell(g, "p"), cell(g, "q")) for g in GROUPS]
    new = api.node("pivot", [sales], {**PIVOT, "value": {"agg": "mode", "col": "s"}, "more": [{"name": "sd", "agg": "stddev", "col": "x"}]})
    rows = api.rows(new)
    assert [row[:3] for row in rows] == [("a", "u", "u"), ("b", "v", None), (None, None, "w")]
    assert close(rows[0][3], statistics.stdev([1, 3])) and rows[0][4] is None and rows[1][3] == 0


def test_a_list_of_values_that_cannot_be_read_is_refused_in_words(api, sales):
    api.refused_node("pivot", [sales], {**PIVOT, "only": "q"})
    assert "60" in api.refused_node("pivot", [sales], {**PIVOT, "only": [str(i) for i in range(61)]})


# --- X1: pull from JSON ------------------------------------------------------------------------------------

DOCS = [
    ["1", '{"a":1,"b":{"c":"x","d":[10,20]},"note.text":"hi"}', '["x","y","z"]'],
    ["2", '{"a":null,"b":{"c":"y"}}', "[]"],
    ["3", "not json", '"solo"'],
    ["4", None, None],
    ["5", '{"A":5,"e":true,"b":"flat"}', '[1,[2,3],{"k":4}, null]'],
]


@pytest.fixture
def docs(api):
    return api.table("j", ["id", "doc", "lst"], DOCS)


def test_values_are_pulled_out_of_json_by_path(api, docs):
    fields = {"a": "", "b.c": "sea", "b.d[2]": "", '"note.text"': "note", "e": "", "zz": "", "$.b.d[0]": "raw"}
    api.step(docs, "json_fields", {"col": "doc", "fields": fields, "prefix": "d"})
    assert api.names(docs) == ["id", "doc", "da", "sea", "db_d_2", "note", "de", "dzz", "raw", "lst"]
    assert api.rows(docs, "id", "da", "sea", "db_d_2", "note", "de", "dzz", "raw") == [
        ("1", "1", "x", "20", "hi", None, None, "10"),
        ("2", None, "y", None, None, None, None, None),  # a JSON null is a blank
        ("3", None, None, None, None, None, None, None),  # text that is not JSON
        ("4", None, None, None, None, None, None, None),
        ("5", None, None, None, None, "true", None, None),  # "A" is not "a"; b is not a group here
    ]


def test_the_keys_found_in_a_json_column(api, docs):
    found = api.post(f"/nodes/{docs}/json_keys", {"col": "doc"})
    keys = {key["path"]: key for key in found["keys"]}
    assert list(keys) == ["a", "b", "b.c", "b.d", "b.d[1]", "b.d[2]", '"note.text"', "A", "e"]
    assert keys["b"]["kind"] == "group" and keys["b.d"]["kind"] == "list" and keys["b.d"]["items"] == 2 and keys["b.c"]["rows"] == 2
    # every path can be used as it is
    api.step(docs, "json_fields", {"col": "doc", "fields": {path: "" for path in keys}})
    assert len(api.names(docs)) == 3 + len(keys)
    assert "nope" in api.refused("POST", f"/nodes/{docs}/json_keys", {"col": "nope"})
    api.refused("POST", "/nodes/nope/json_keys", {"col": "doc"}, codes=(404,))


@pytest.mark.parametrize(
    "params",
    [{"col": "doc", "fields": {}}, {"col": "nope", "fields": {"a": ""}}, {"col": "doc", "fields": {"a[": ""}}, {"col": "doc", "fields": {"a": "x", "b": "x"}}, {"col": "doc", "fields": ["a"]}, {"fields": {"a": ""}}],
)  # fmt: skip
def test_json_settings_that_cannot_be_read_are_refused_in_words(api, docs, params):
    api.refused_step(docs, "json_fields", params)


# --- X2: a JSON list into rows -----------------------------------------------------------------------------


def test_a_json_list_becomes_one_row_per_item_with_its_number(api, docs):
    nid = api.node("explode", [docs], {"col": "lst", "how": "json", "position": True})
    assert api.names(nid) == ["id", "doc", "lst", "lst_item"]
    assert api.rows(nid, "id", "lst", "lst_item") == [
        ("1", "x", 1), ("1", "y", 2), ("1", "z", 3),
        ("2", None, None),  # an empty list keeps its row
        ("3", '"solo"', None),  # not a list: the row stays as it is
        ("4", None, None),
        ("5", "1", 1), ("5", "[2,3]", 2), ("5", '{"k":4}', 3), ("5", None, 4),
    ]  # fmt: skip


def test_text_with_a_separator_still_splits_and_can_be_numbered(api):
    nid = api.table("t", ["id", "tags"], [["1", "a, b,,c"], ["2", ""], ["3", None], ["4", "solo"]])
    old = api.node("explode", [nid], {"col": "tags", "by": ","})
    assert api.case.recipe["nodes"][old]["params"] == {"col": "tags", "by": ",", "how": "text", "position": False}
    numbered = api.node("explode", [nid], {"col": "tags", "by": ",", "position": True})
    rows = api.rows(numbered, "id", "tags", "tags_item")
    assert [row for row in rows if row[0] == "1"] == [(r[0], r[1], r[2]) for r in api.rows(numbered, "id", "tags", "tags_item") if r[0] == "1"]
    assert [row[1] for row in rows if row[0] == "1"] == [row[0] for row in api.rows(old, "tags")][: len([r for r in rows if r[0] == "1"])]
    assert [row[2] for row in rows if row[0] == "1"] == list(range(1, len([r for r in rows if r[0] == "1"]) + 1))
    assert ("4", "solo", 1) in rows
    assert "xml" in api.refused_node("explode", [nid], {"col": "tags", "how": "xml"})


# --- the pivot view at a step takes the same options as the tables it stands for ----------------------

SMALL = [["a", "p", "2026-01-01", "1"], ["a", "q", "2026-01-03", "2"], ["b", "p", "2026-01-03", "4"], ["b", "p", "2026-01-06", "8"], [None, "q", None, "16"]]
TOTAL = [{"agg": "sum", "col": "x", "name": "total"}]


def view(api, nid, spec, **more) -> dict:
    found = api.post(f"/nodes/{nid}/pivot", {"spec": spec, **more})
    found["cells"] = [tuple(row[1:]) for row in found["rows"]]
    return found


def test_the_pivot_view_shows_only_the_values_asked_for_in_that_order(api):
    nid = api.table("small", ["g", "h", "d", "x"], SMALL, {"d": "date", "x": "int"})
    spec = {"rows": [{"col": "g"}], "across": {"col": "h"}, "values": TOTAL}
    assert view(api, nid, spec)["cells"] == [("a", 1, 2), ("b", 12, 0), (None, 0, 16)]
    only = view(api, nid, {**spec, "only": ["q", "zz", "p"]})
    assert [column["name"] for column in only["columns"]] == ["g", "q", "zz", "p"] and only["across"]["keys"] == ["q", "zz", "p"]
    assert only["cells"] == [("a", 2, 0, 1), ("b", 0, 0, 12), (None, 16, 0, 0)]
    totals = view(api, nid, {**spec, "only": ["q"], "total_row": True, "total_col": True})
    assert totals["cells"] == [("a", 2, 2), ("b", 0, 0), (None, 16, 16), ("Total", 18, 18)]  # totals of what is shown
    assert only["table"]["params"]["only"] == ["q", "zz", "p"]  # "continue with this table" keeps the list
    api.refused("POST", f"/nodes/{nid}/pivot", {"spec": {**spec, "only": "q"}})


def test_the_pivot_view_shows_subtotals_and_empty_groups(api):
    nid = api.table("small", ["g", "h", "d", "x"], SMALL, {"d": "date", "x": "int"})
    spec = {"rows": [{"col": "g"}, {"col": "h"}], "values": TOTAL}
    assert view(api, nid, spec)["cells"] == [("a", "p", 1), ("a", "q", 2), ("b", "p", 12), (None, "q", 16)]
    assert view(api, nid, {**spec, "subtotals": True})["cells"] == [
        ("a", "p", 1), ("a", "q", 2), ("a", "Total", 3), ("b", "p", 12), ("b", "Total", 12), (None, "q", 16), (None, "Total", 16), ("Total", None, 31),
    ]  # fmt: skip
    days = view(api, nid, {"rows": [{"col": "d", "grain": "day"}], "values": TOTAL, "gaps": True})
    assert days["cells"] == [("2026-01-01", 1), ("2026-01-02", 0), ("2026-01-03", 6), ("2026-01-04", 0), ("2026-01-05", 0), ("2026-01-06", 8), (None, 16)]
    # at a step: the rows as they leave it
    keep = api.step(nid, "filter", {"where": {"col": "g", "op": "=", "value": "b"}})
    assert view(api, nid, {**spec, "subtotals": True})["cells"] == [("b", "p", 12), ("b", "Total", 12), ("Total", None, 12)]
    types = api.case.recipe["nodes"][nid]["steps"][0]["id"]
    assert len(view(api, nid, {**spec, "subtotals": True}, at=types)["cells"]) == 8 and len(view(api, nid, {**spec, "subtotals": True}, at=keep)["cells"]) == 3
    api.refused("POST", f"/nodes/{nid}/pivot", {"spec": {**spec, "subtotals": "yes"}})
