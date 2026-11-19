"""Summarize: a calculation for every column (ops-gap G2), subtotals (G3), empty groups (G4) and
the minute, second and date-and-hour grains (G5). Expected tables are built here in plain Python."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from app import catalog, dims, engine, nodes, ops_reshape, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, names, rids, table
from tests.verification.parity.test_reshape_kit import ROWS, filled, groups, orders, same  # noqa: F401 - orders is a fixture

NUMBER_COLUMNS = ["units", "cost", "weight"]
COUNT = {"agg": "count"}
UNITS = {"agg": "sum", "col": "units"}
COST = {"agg": "avg", "col": "cost"}


def total(rows: list[dict], name: str) -> float:
    return sum(filled(rows, name))


def average(rows: list[dict], name: str) -> float | None:
    values = filled(rows, name)
    return sum(values) / len(values) if values else None


def built(case, nid) -> list[list]:
    return [list(row) for row in table(case, nid)]


# ---------------------------------------------------------------- for every column


def test_one_calculation_for_every_number_column(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["region"], "each": ["sum", "max"]})
    assert names(case, made) == ["region", "sum_units", "max_units", "sum_cost", "max_cost", "sum_weight", "max_weight"]  # SPEC 31
    want = []
    for key, mine in groups(ROWS, "region").items():
        want.append([*key, *(work for name in NUMBER_COLUMNS for work in (total(mine, name), max(filled(mine, name), default=None)))])
    assert same(built(case, made), want)
    assert nodes.describe(case.recipe["nodes"][made], case.recipe, case.files) == "Group by region: Sum, Max of numeric columns"


def test_for_all_columns_a_calculation_skips_what_it_cannot_take(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["region"], "each": ["count", "avg"], "each_of": "all"})
    others = ["id", "carrier", "units", "cost", "weight", "day", "seen", "tags", "doc"]
    expected_names = ["region"]
    for name in others:
        expected_names.append(f"count_{name}")
        if name in NUMBER_COLUMNS:
            expected_names.append(f"mean_{name}")
    assert names(case, made) == expected_names
    want = []
    for key, mine in groups(ROWS, "region").items():
        row = [*key]
        for name in others:
            row.append(len(filled(mine, name)))
            if name in NUMBER_COLUMNS:
                row.append(average(mine, name))
        want.append(row)
    assert same(built(case, made), want)


def test_for_picked_columns_next_to_the_numbers_listed(case, orders):
    params = {"by": ["carrier"], "aggs": [UNITS, COUNT], "each": ["median", "first"], "each_of": "cols", "each_cols": ["cost", "units", "cost"]}
    made = nodes.add_node(case, "group", [orders], params)
    assert names(case, made) == ["carrier", "sum_units", "count", "median_cost", "first_cost", "median_units", "first_units"]

    def median(values: list[float]) -> float | None:
        ordered = sorted(values)
        half = len(ordered) // 2
        return None if not ordered else ordered[half] if len(ordered) % 2 else (ordered[half - 1] + ordered[half]) / 2

    want = [
        [*key, total(mine, "units"), len(mine), median(filled(mine, "cost")), (filled(mine, "cost") or [None])[0],
         median(filled(mine, "units")), (filled(mine, "units") or [None])[0]]
        for key, mine in groups(ROWS, "carrier").items()
    ]  # fmt: skip
    assert same(built(case, made), want)
    assert case.recipe["nodes"][made]["params"]["each_cols"] == ["cost", "units"]


def test_a_name_that_is_taken_gets_a_number(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["region"], "aggs": [{**COST, "name": "sum_units"}], "each": ["sum"], "each_of": "cols", "each_cols": ["units"]})
    assert names(case, made) == ["region", "sum_units", "sum_units_2"]
    got = built(case, made)
    assert same(got, [[*key, average(mine, "cost"), total(mine, "units")] for key, mine in groups(ROWS, "region").items()])


def test_the_columns_grouped_by_are_left_out(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["units", {"col": "cost", "bins": [10]}], "each": ["sum"]})
    assert names(case, made) == ["units", "cost_range", "sum_weight"]
    whole = nodes.add_node(case, "group", [orders], {"by": [], "each": ["sum", "count_distinct"]})
    assert built(case, whole) == [[v for name in NUMBER_COLUMNS for v in (total(ROWS, name), len(set(filled(ROWS, name))))]]


@pytest.mark.parametrize(
    "params, message",
    [
        ({"by": ["region"]}, "Add at least one thing to calculate"),
        ({"by": ["region"], "aggs": [], "each": []}, "Add at least one thing to calculate"),
        ({"by": ["region"], "each": ["pct"]}, "cannot be worked out for every column"),
        ({"by": ["region"], "each": ["wavg"]}, "cannot be worked out for every column"),
        ({"by": ["region"], "each": "sum"}, "cannot be read"),
        ({"by": ["region"], "each": ["sum"], "each_of": "some"}, "not a choice of columns"),
        ({"by": ["region"], "each": ["sum"], "each_of": "cols"}, "Pick the columns"),
        ({"by": ["region"], "each": ["sum"], "each_of": "cols", "each_cols": "cost"}, "list of names"),
        ({"by": ["region"], "aggs": [COUNT], "subtotals": "yes"}, "switched on or off"),
        ({"by": ["region"], "aggs": [COUNT], "gaps": 1}, "switched on or off"),
    ],
)
def test_settings_that_cannot_be_read_are_refused(case, orders, params, message):
    with pytest.raises(UserError, match=message):
        nodes.clean_params(case, case.recipe, "group", [orders], params)


def test_a_picked_column_must_fit_and_must_exist(case, orders):
    with pytest.raises(UserError, match='"carrier" is not a number'):
        nodes.add_node(case, "group", [orders], {"by": ["region"], "each": ["sum"], "each_of": "cols", "each_cols": ["carrier"]})
    with pytest.raises(UserError, match='"nowhere"'):
        nodes.add_node(case, "group", [orders], {"by": ["region"], "each": ["count"], "each_of": "cols", "each_cols": ["nowhere"]})
    words = add_table(case, "words", ["a", "b"], [["x", "y"]])
    with pytest.raises(UserError, match="words has no column to calculate that for"):
        nodes.add_node(case, "group", [words], {"by": ["a"], "each": ["sum"]})


def test_what_is_stored_and_a_rename_follows_the_picked_columns(case, orders):
    plain = nodes.clean_params(case, case.recipe, "group", [orders], {"by": ["region"], "aggs": [COUNT]})[1]
    assert plain == {"by": [{"col": "region"}], "aggs": [{"name": "count", "agg": "count"}], "each": None, "each_of": "numbers", "each_cols": None, "subtotals": False, "gaps": False}
    made = nodes.add_node(case, "group", [orders], {"by": ["region"], "each": ["sum", "sum"], "each_of": "cols", "each_cols": ["cost"]})
    before = built(case, made)
    steps.add_step(case, orders, "rename", {"map": {"cost": "price"}})
    assert case.recipe["nodes"][made]["params"]["each_cols"] == ["price"] and case.recipe["nodes"][made]["params"]["each"] == ["sum"]
    assert names(case, made) == ["region", "sum_price"] and built(case, made) == before


# ---------------------------------------------------------------- subtotals


def with_subtotals(rows: list[dict], keys: list, work) -> list[list]:
    """The summary by `keys` with a total row after each level and one for everything: the group
    columns as text, 'Total' in the column of the level that is totalled, blank to its right."""

    def said(value):
        return None if value is None else value.isoformat() if isinstance(value, (date, datetime)) else str(value)

    def level(mine: list[dict], depth: int, prefix: list) -> list[list]:
        if depth == len(keys):
            return [[*prefix, *work(mine)]]
        out = []
        for (value,), part in groups(mine, keys[depth]).items():
            out += level(part, depth + 1, [*prefix, said(value)])
        if depth > 0:
            out.append([*prefix, "Total", *[None] * (len(keys) - depth - 1), *work(mine)])
        return out

    return level(rows, 0, []) + ([["Total", *[None] * (len(keys) - 1), *work(rows)]] if rows else [])


def numbers(mine: list[dict]) -> list:
    return [len(mine), total(mine, "units"), average(mine, "cost")]


def test_subtotals_after_each_level_and_a_grand_total(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["region", "carrier"], "aggs": [COUNT, UNITS, COST], "subtotals": True})
    got = built(case, made)
    want = with_subtotals(ROWS, ["region", "carrier"], numbers)
    assert same(got, want)
    assert got[-1][:2] == ["Total", None] and got[-1][2] == 24
    east = [row for row in got if row[0] == "East"]
    assert [row[1] for row in east] == ["Harbor", "Kestrel", "Summit", None, "Total"] and east[-1][2] == sum(row[2] for row in east[:-1])
    blank = [row for row in got if row[0] is None]
    assert [row[1] for row in blank] == ["Kestrel", None, "Total"]  # the blank region has its own total, and is not the grand total
    # an average of everything, not an average of averages
    assert same([got[-1][4:]], [[average(ROWS, "cost")]]) and got[-1][4] != average([{"cost": row[4]} for row in got if row[1] != "Total" and row[0] != "Total"], "cost")
    family = {column["name"]: column["family"] for column in engine.node_status(case, made)["columns"]}
    assert family["region"] == family["carrier"] == "text"
    ids = rids(case, made)
    assert len(set(ids)) == len(ids) == len(got)
    assert [rid.startswith("total:") for rid in ids] == [row[1] == "Total" or row[0] == "Total" for row in got]
    assert nodes.describe(case.recipe["nodes"][made], case.recipe, case.files).endswith(", subtotals")


def test_subtotals_with_one_group_column_three_and_none(case, orders):
    one = nodes.add_node(case, "group", [orders], {"by": ["carrier"], "aggs": [COUNT, UNITS, COST], "subtotals": True})
    assert same(built(case, one), with_subtotals(ROWS, ["carrier"], numbers))
    month = lambda row: row["day"].replace(day=1) if row["day"] else None  # noqa: E731
    three = nodes.add_node(case, "group", [orders], {"by": ["region", {"col": "day", "grain": "month"}, "carrier"], "aggs": [COUNT, UNITS, COST], "subtotals": True})
    want = with_subtotals(ROWS, ["region", month, "carrier"], numbers)
    assert same(built(case, three), want)
    assert sum(1 for row in want if "Total" in row[:3]) == 1 + 4 + len(groups(ROWS, "region", month))
    none = nodes.add_node(case, "group", [orders], {"by": [], "aggs": [COUNT, UNITS, COST], "subtotals": True})
    assert same(built(case, none), [numbers(ROWS)])


def test_the_rows_of_a_summary_keep_their_identity_when_subtotals_are_switched_on(case, orders):
    plain = nodes.add_node(case, "group", [orders], {"by": ["region", "carrier"], "aggs": [COUNT]})
    rolled = nodes.add_node(case, "group", [orders], {"by": ["region", "carrier"], "aggs": [COUNT], "subtotals": True})
    assert rids(case, plain) == [rid for rid in rids(case, rolled) if not rid.startswith("total:")]


def test_subtotals_of_a_table_without_rows(case):
    empty = add_table(case, "none", ["a", "n"], [], types={"n": "int"})
    made = nodes.add_node(case, "group", [empty], {"by": ["a"], "aggs": [COUNT, {"agg": "sum", "col": "n"}], "subtotals": True, "gaps": True})
    assert built(case, made) == []


# ---------------------------------------------------------------- empty groups


def with_gaps(rows: list[dict], keys: list, domains: list[list], work, empty: list) -> list[list]:
    """Every combination of the domains, in order; `empty` is what a combination without rows shows."""
    held = groups(rows, *keys)

    def combos(depth: int) -> list[tuple]:
        if depth == len(domains):
            return [()]
        return [(value, *rest) for value in domains[depth] for rest in combos(depth + 1)]

    return [[*combo, *(work(held[combo]) if combo in held else empty)] for combo in combos(0)]


def mondays(rows: list[dict]) -> list:
    days = [row["day"] - timedelta(days=row["day"].weekday()) for row in rows if row["day"]]
    found, day = [], min(days)
    while day <= max(days):
        found.append(day)
        day += timedelta(days=7)
    return found


def test_every_week_between_the_first_and_the_last(case, orders):
    week = lambda row: row["day"] - timedelta(days=row["day"].weekday()) if row["day"] else None  # noqa: E731
    made = nodes.add_node(case, "group", [orders], {"by": [{"col": "day", "grain": "week"}], "aggs": [COUNT, UNITS, COST, {"agg": "count_distinct", "col": "carrier"}, {"agg": "list", "col": "id"}], "gaps": True})

    def work(mine: list[dict]) -> list:
        return [*numbers(mine), len(set(filled(mine, "carrier"))), ", ".join(row["id"] for row in mine)]

    weeks = mondays(ROWS)
    want = with_gaps(ROWS, [week], [[*weeks, None]], work, [0, 0, None, 0, None])
    got = built(case, made)
    assert same(got, want)
    assert len(weeks) == 16 and sum(1 for row in got if row[1] == 0) == 16 - len({week(row) for row in ROWS if row["day"]}) > 0
    assert sum(row[1] for row in got) == 24  # nothing counted twice, nothing lost
    plain = nodes.add_node(case, "group", [orders], {"by": [{"col": "day", "grain": "week"}], "aggs": [COUNT]})
    assert rids(case, plain) == [rid for rid, row in zip(rids(case, made), got) if row[1] > 0]
    assert nodes.describe(case.recipe["nodes"][made], case.recipe, case.files).endswith(", empty groups")


@pytest.mark.parametrize(
    "grain, step",
    [
        ("day", lambda day: day + timedelta(days=1)),
        ("month", lambda day: (day.replace(day=28) + timedelta(days=4)).replace(day=1)),
        ("quarter", lambda day: date(day.year + (day.month + 3 > 12), (day.month + 2) % 12 + 1, 1)),
        ("year", lambda day: day.replace(year=day.year + 1)),
    ],
)
def test_every_period_of_a_date_grain(case, grain, step):
    days = ["2025-11-30", "2025-12-01", "2026-03-15", "2026-03-15", None, "2026-08-02"]
    nid = add_table(case, "d", ["day", "n"], [[day, str(i)] for i, day in enumerate(days)], types={"day": "date", "n": "int"})
    made = nodes.add_node(case, "group", [nid], {"by": [{"col": "day", "grain": grain}], "aggs": [COUNT, {"agg": "sum", "col": "n"}, {"agg": "max", "col": "n"}], "gaps": True})

    def start(day: date) -> date:
        if grain == "day":
            return day
        if grain == "month":
            return day.replace(day=1)
        if grain == "quarter":
            return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
        return date(day.year, 1, 1)

    rows = [{"day": date.fromisoformat(day) if day else None, "n": i} for i, day in enumerate(days)]
    key = lambda row: start(row["day"]) if row["day"] else None  # noqa: E731
    periods, period = [], min(start(row["day"]) for row in rows if row["day"])
    while period <= max(start(row["day"]) for row in rows if row["day"]):
        periods.append(period)
        period = step(period)
    want = with_gaps(rows, [key], [[*periods, None]], lambda mine: [len(mine), total(mine, "n"), max(filled(mine, "n"))], [0, 0, None])
    assert built(case, made) == want
    assert len(want) == {"day": 247, "month": 11, "quarter": 5, "year": 3}[grain]


def test_every_combination_of_two_columns(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["region", "carrier"], "aggs": [COUNT, UNITS, COST], "gaps": True})
    regions, carriers = ["East", "North", "West", None], ["Harbor", "Kestrel", "Summit", None]
    want = with_gaps(ROWS, ["region", "carrier"], [regions, carriers], numbers, [0, 0, None])
    assert same(built(case, made), want) and len(want) == 16
    assert [row[:2] for row in want if row[2] == 0] == [["North", None], ["West", None], [None, "Harbor"], [None, "Summit"]]


def test_every_range_weekday_and_hour(case, orders):
    edges = [5, 10, 100]
    labels = ["< 5", "5 to 10", "10 to 100", ">= 100"]

    def band(row: dict):
        return None if row["cost"] is None else labels[sum(row["cost"] >= edge for edge in edges)]

    ranged = nodes.add_node(case, "group", [orders], {"by": [{"col": "cost", "bins": edges}], "aggs": [COUNT, UNITS], "gaps": True})
    held = groups(ROWS, band)
    want = [[label, len(held.get((label,), [])), total(held.get((label,), []), "units")] for label in [*labels, None]]
    assert built(case, ranged) == want and want[3] == [">= 100", 0, 0]
    weekday = nodes.add_node(case, "group", [orders], {"by": [{"col": "day", "grain": "dow"}], "aggs": [COUNT], "gaps": True})
    said = ["1 Mon", "2 Tue", "3 Wed", "4 Thu", "5 Fri", "6 Sat", "7 Sun"]
    counts = [sum(1 for row in ROWS if row["day"] and row["day"].weekday() == n) for n in range(7)]
    assert built(case, weekday) == [*([label, count] for label, count in zip(said, counts)), [None, sum(1 for row in ROWS if row["day"] is None)]]
    assert 0 in counts
    hour = nodes.add_node(case, "group", [orders], {"by": [{"col": "seen", "grain": "hour"}], "aggs": [COUNT], "gaps": True})
    per_hour = [sum(1 for row in ROWS if row["seen"] and row["seen"].hour == n) for n in range(24)]
    assert built(case, hour) == [*([n, count] for n, count in enumerate(per_hour)), [None, 1]]


def test_empty_groups_with_subtotals(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["region", "carrier"], "aggs": [COUNT, UNITS, COST], "gaps": True, "subtotals": True})
    regions, carriers = ["East", "North", "West", None], ["Harbor", "Kestrel", "Summit", None]
    held = groups(ROWS, "region", "carrier")
    want = []
    for region in regions:
        for carrier in carriers:
            want.append([region, carrier, *(numbers(held[(region, carrier)]) if (region, carrier) in held else [0, 0, None])])
        want.append([region, "Total", *numbers([row for row in ROWS if row["region"] == region])])
    want.append(["Total", None, *numbers(ROWS)])
    assert same(built(case, made), want) and len(want) == 21
    ids = rids(case, made)
    assert len(set(ids)) == len(ids)


def test_too_many_empty_groups_are_refused(case, orders):
    before = len(case.recipe["nodes"])
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "group", [orders], {"by": [{"col": "seen", "grain": "second"}, "region"], "aggs": [COUNT], "gaps": True})
    assert "orders with empty groups: about" in caught.value.message and "the most is 200,000 rows (AUGER_GAPS_ROWS)" in caught.value.message
    assert len(case.recipe["nodes"]) == before
    assert ops_reshape.GAPS_MAX == 200_000


def test_gaps_and_subtotals_change_nothing_without_a_group_column(case, orders):
    plain = nodes.add_node(case, "group", [orders], {"by": [], "aggs": [COUNT, UNITS]})
    both = nodes.add_node(case, "group", [orders], {"by": [], "aggs": [COUNT, UNITS], "gaps": True, "subtotals": True})
    assert built(case, plain) == built(case, both) == [[24, total(ROWS, "units")]]


# ---------------------------------------------------------------- minute, second, date and hour


@pytest.mark.parametrize(
    "grain, cut, label",
    [
        ("datehour", lambda t: t.replace(minute=0, second=0), "Jan 5, 2026 08:00"),
        ("minute", lambda t: t.replace(second=0), "Jan 5, 2026 08:15"),
        ("second", lambda t: t, "Jan 5, 2026 08:15:10"),
    ],
)
def test_a_date_time_grouped_by_the_hour_the_minute_and_the_second(case, orders, grain, cut, label):
    made = nodes.add_node(case, "group", [orders], {"by": [{"col": "seen", "grain": grain}], "aggs": [COUNT, UNITS]})
    key = lambda row: cut(row["seen"]) if row["seen"] else None  # noqa: E731
    want = [[*value, len(mine), total(mine, "units")] for value, mine in groups(ROWS, key).items()]
    assert built(case, made) == want
    assert names(case, made)[0] == f"seen_{grain}"
    assert engine.node_status(case, made)["columns"][0]["family"] == "datetime"
    first = want[0][0]
    assert dims.dim_label({"col": "seen", "grain": grain}, first) == label
    assert dims.dim_label({"col": "seen", "grain": grain}, first.isoformat()) == label  # as it travels in JSON
    assert dims.dim_label({"col": "seen", "grain": grain}, str(first)) == label
    assert dims.dim_label({"col": "seen", "grain": grain}, None) == "(blank)"


def test_every_minute_between_the_first_and_the_last(case):
    times = ["2026-03-01 09:58:30", "2026-03-01 10:01:00", "2026-03-01 10:01:59", None]
    nid = add_table(case, "t", ["at"], [[t] for t in times], types={"at": "datetime"})
    made = nodes.add_node(case, "group", [nid], {"by": [{"col": "at", "grain": "minute"}], "aggs": [COUNT], "gaps": True})
    minute = lambda n: datetime(2026, 3, 1, 9, 58) + timedelta(minutes=n)  # noqa: E731
    assert built(case, made) == [[minute(0), 1], [minute(1), 0], [minute(2), 0], [minute(3), 2], [None, 1]]
    seconds = nodes.add_node(case, "group", [nid], {"by": [{"col": "at", "grain": "second"}], "aggs": [COUNT], "gaps": True})
    assert len(built(case, seconds)) == 210 + 1 and sum(row[1] for row in built(case, seconds)) == 4
    hours = nodes.add_node(case, "group", [nid], {"by": [{"col": "at", "grain": "datehour"}], "aggs": [COUNT], "gaps": True})
    assert built(case, hours) == [[datetime(2026, 3, 1, 9), 1], [datetime(2026, 3, 1, 10), 2], [None, 1]]


def test_a_date_without_a_time_takes_the_grains_too_and_text_does_not(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": [{"col": "day", "grain": "minute"}], "aggs": [COUNT]})
    want = [[datetime(value.year, value.month, value.day) if value else None, len(mine)] for (value,), mine in groups(ROWS, "day").items()]
    assert built(case, made) == want
    with pytest.raises(UserError, match='"carrier" is not a date: no second'):
        nodes.add_node(case, "group", [orders], {"by": [{"col": "carrier", "grain": "second"}], "aggs": [COUNT]})
    with pytest.raises(UserError, match="not a way to group dates"):
        nodes.add_node(case, "group", [orders], {"by": [{"col": "seen", "grain": "millisecond"}], "aggs": [COUNT]})


def test_a_filter_on_the_minute_keeps_the_rows_of_that_minute(case, orders):
    add_step(case, orders, "filter", where={"col": "seen", "grain": "minute", "op": "=", "value": "2026-01-05 08:15:00"})
    want = [row["id"] for row in ROWS if row["seen"] and row["seen"].replace(second=0) == datetime(2026, 1, 5, 8, 15)]
    assert [row[0] for row in table(case, orders, "id")] == want and len(want) == 14


def test_the_names_and_titles_of_the_grains():
    assert dims.GRAINS == ("day", "week", "month", "quarter", "year", "dow", "hour", "datehour", "minute", "second")
    assert [dims.dim_name({"col": "seen", "grain": grain}) for grain in dims.GRAINS[-3:]] == ["seen_datehour", "seen_minute", "seen_second"]
    assert [dims.dim_title({"col": "seen", "grain": grain}) for grain in dims.GRAINS[-3:]] == ["date and hour of seen", "minute of seen", "second of seen"]


def test_the_catalog_offers_all_of_it(client):
    body = client.get("/api/catalog").json()
    group = next(entry for entry in body["nodes"] if entry["kind"] == "group")
    fields = {f["name"]: f for f in group["fields"]}
    assert list(fields) == ["by", "aggs", "each", "each_of", "each_cols", "subtotals", "gaps"]
    assert [(g["value"], g["label"]) for g in fields["by"]["grains"]] == [
        ("day", "Day"), ("week", "Week"), ("month", "Month"), ("quarter", "Quarter"), ("year", "Year"), ("dow", "Day of week"),
        ("hour", "Hour of day"), ("datehour", "Date hour"), ("minute", "Minute"), ("second", "Second"),
    ]  # fmt: skip
    assert [g["value"] for g in fields["by"]["grains"]] == list(dims.GRAINS)
    assert (fields["each"]["kind"], fields["each"]["label"], fields["each"]["optional"]) == ("list", "Per column", True)
    assert [o["value"] for o in fields["each"]["numbers"]] == list(ops_reshape.EACH) and set(ops_reshape.EACH) == set(ops_reshape.EACH_WORDS)
    assert [o["value"] for o in fields["each_of"]["options"]] == list(ops_reshape.EACH_OF) and fields["each_of"]["default"] == "numbers"
    assert fields["each_cols"]["when"] == {"each_of": "cols"} and fields["each_cols"]["kind"] == "cols"
    assert (fields["subtotals"]["label"], fields["subtotals"]["kind"], fields["subtotals"]["default"]) == ("Subtotals", "bool", False)
    assert (fields["gaps"]["label"], fields["gaps"]["kind"], fields["gaps"]["default"]) == ("Empty groups", "bool", False)
    pivot = next(entry for entry in body["nodes"] if entry["kind"] == "pivot")
    assert all("grains" in f for f in pivot["fields"] if f["kind"] in ("dims", "dim"))
    moved = catalog.moved(catalog.node("group"), {"by": ["a"], "each": ["sum"], "each_cols": ["a", "b"]}, [{"a": "A", "b": "B"}])
    assert moved == {"by": ["A"], "each": ["sum"], "each_cols": ["A", "B"]}


def test_a_chart_a_histogram_and_the_pivot_board_take_the_grains(client, case, orders):
    minute = lambda row: row["seen"].replace(second=0) if row["seen"] else None  # noqa: E731
    want = {None if key is None else str(key): len(mine) for (key,), mine in groups(ROWS, minute).items()}
    spec = {"plain": True, "type": "bar", "node": orders, "x": {"col": "seen", "grain": "minute"}, "sort": "label"}
    data = client.post(f"/api/cases/{case.id}/charts/data", json={"spec": spec}).json()
    assert {cat["key"]: value for cat, value in zip(data["cats"], data["series"][0]["values"])} == want
    assert data["cats"][0]["label"] == "Jan 5, 2026 08:15" and data["x_title"] == "minute of seen"
    bars = client.post(f"/api/cases/{case.id}/nodes/{orders}/histogram", json={"col": "seen", "grain": "datehour"}).json()["bars"]
    hour = lambda row: row["seen"].replace(minute=0, second=0) if row["seen"] else None  # noqa: E731
    assert [(bar["key"], bar["n"]) for bar in bars] == [(str(key), len(mine)) for (key,), mine in groups(ROWS, hour).items() if key is not None]
    board = client.post(f"/api/cases/{case.id}/nodes/{orders}/pivot", json={"spec": {"rows": [{"col": "seen", "grain": "second"}], "values": [{"agg": "count"}]}}).json()
    assert [row[1:] for row in board["rows"]] == [[None if key is None else str(key), len(mine)] for (key,), mine in groups(ROWS, lambda row: row["seen"]).items()]
