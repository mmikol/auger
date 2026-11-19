"""The newer numbers of Summarize and Pivot (ops-gap G1): spread, variance, first, last, most common,
lists of values, any percentile, product, weighted average, value at the highest / lowest, moves with,
slope, and a count or a total where a condition holds - in a summary, in a pivot, in what a pivot board
and a chart read. Every expected number is worked out here in plain Python."""

from __future__ import annotations

import math

import pytest

from app import catalog, engine, measures, nodes, steps
from app.errors import UserError
from tests.helpers import names, table
from tests.verification.parity.test_reshape_kit import (
    ROWS,
    close,
    filled,
    groups,
    most_common,
    orders,  # noqa: F401 - fixture
    percentile,
    same,
    slope,
    spread,
    together,
    variance,
    weighted,
)


def product(values: list[float]) -> float | None:
    return math.prod(values) if values else None


def at_end(rows: list[dict], name: str, by: str, highest: bool):
    """The cell of `name` in the row that holds the highest (lowest) `by`; of several, the first."""
    held = [row for row in rows if row[by] is not None]
    if not held:
        return None
    best = max(row[by] for row in held) if highest else min(row[by] for row in held)
    return next(row for row in held if row[by] == best)[name]


def text(value) -> str:
    return str(value)


# (the AggPart, what it gives for the rows of one group)
NUMBERS = [
    ({"agg": "stddev", "col": "cost"}, lambda rows: spread(filled(rows, "cost"))),
    ({"agg": "var", "col": "cost"}, lambda rows: variance(filled(rows, "cost"))),
    ({"agg": "first", "col": "units"}, lambda rows: (filled(rows, "units") or [None])[0]),
    ({"agg": "last", "col": "units"}, lambda rows: (filled(rows, "units") or [None])[-1]),
    ({"agg": "first", "col": "carrier"}, lambda rows: (filled(rows, "carrier") or [None])[0]),
    ({"agg": "last", "col": "tags"}, lambda rows: (filled(rows, "tags") or [None])[-1]),
    ({"agg": "last", "col": "day"}, lambda rows: (filled(rows, "day") or [None])[-1]),
    ({"agg": "mode", "col": "units"}, lambda rows: most_common(filled(rows, "units"))),
    ({"agg": "mode", "col": "carrier"}, lambda rows: most_common(filled(rows, "carrier"))),
    ({"agg": "list", "col": "carrier"}, lambda rows: ", ".join(filled(rows, "carrier")) or None),
    ({"agg": "list", "col": "units", "sep": " | "}, lambda rows: " | ".join(map(text, filled(rows, "units"))) or None),
    ({"agg": "list_distinct", "col": "carrier"}, lambda rows: ", ".join(sorted(set(filled(rows, "carrier")))) or None),
    ({"agg": "list_distinct", "col": "units", "sep": "/"}, lambda rows: "/".join(map(text, sorted(set(filled(rows, "units"))))) or None),
    ({"agg": "pct", "col": "cost", "p": 25}, lambda rows: percentile(filled(rows, "cost"), 25)),
    ({"agg": "pct", "col": "units", "p": 99.5}, lambda rows: percentile(filled(rows, "units"), 99.5)),
    ({"agg": "pct", "col": "units", "p": 0}, lambda rows: min(filled(rows, "units"), default=None)),
    ({"agg": "pct", "col": "units", "p": 100}, lambda rows: max(filled(rows, "units"), default=None)),
    ({"agg": "product", "col": "units"}, lambda rows: product(filled(rows, "units"))),
    ({"agg": "wavg", "col": "cost", "weight": "weight"}, lambda rows: weighted(rows, "cost", "weight")),
    ({"agg": "at_max", "col": "carrier", "by": "cost"}, lambda rows: at_end(rows, "carrier", "cost", True)),
    ({"agg": "at_min", "col": "id", "by": "day"}, lambda rows: at_end(rows, "id", "day", False)),
    ({"agg": "at_max", "col": "units", "by": "weight"}, lambda rows: at_end(rows, "units", "weight", True)),
    ({"agg": "corr", "col": "cost", "with": "units"}, lambda rows: together(rows, "cost", "units")),
    ({"agg": "slope", "col": "cost", "with": "units"}, lambda rows: slope(rows, "cost", "units")),
]  # fmt: skip
BIG = {"col": "units", "op": ">=", "value": 5}


def is_big(row: dict) -> bool:
    return row["units"] is not None and row["units"] >= 5


def expected(keys: tuple, numbers=NUMBERS, rows=ROWS) -> list[list]:
    return [[*key, *(work(mine) for _, work in numbers)] for key, mine in groups(rows, *keys).items()]


def test_every_newer_number_in_a_summary_by_region(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["region"], "aggs": [part for part, _ in NUMBERS]})
    got = [list(row) for row in table(case, made)]
    want = expected(("region",))
    assert len(got) == 4 and [row[0] for row in got] == ["East", "North", "West", None]
    for mine, theirs in zip(got, want):
        for (part, _), a, b in zip(NUMBERS, mine[1:], theirs[1:]):
            assert close(a, b), (mine[0], part, a, b)
    # the hand-worked numbers are not all the same thing: a few of them, spelled out
    east = got[0]
    assert east[1 + 2] == 5 and east[1 + 3] == 4 and east[1 + 4] == "Kestrel" and east[1 + 9].startswith("Kestrel, Summit, Kestrel")
    assert east[1 + 11] == "Harbor, Kestrel, Summit" and east[1 + 7] == 5


def test_the_same_numbers_by_two_columns_and_for_the_whole_table(case, orders):
    parts = [part for part, _ in NUMBERS]
    two = nodes.add_node(case, "group", [orders], {"by": ["region", "carrier"], "aggs": parts})
    assert same([list(row) for row in table(case, two)], expected(("region", "carrier")))
    whole = nodes.add_node(case, "group", [orders], {"by": [], "aggs": parts})
    assert same([list(row) for row in table(case, whole)], [[work(ROWS) for _, work in NUMBERS]])


def test_a_group_of_one_row_has_no_spread_and_no_slope(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["id"], "aggs": [
        {"agg": "stddev", "col": "cost"}, {"agg": "var", "col": "cost"}, {"agg": "corr", "col": "cost", "with": "units"},
        {"agg": "slope", "col": "cost", "with": "units"}, {"agg": "mode", "col": "cost"}, {"agg": "wavg", "col": "cost", "weight": "weight"},
    ]})  # fmt: skip
    by_id = {row[0]: row[1:] for row in table(case, made)}
    assert len(by_id) == 24
    for row in ROWS:
        got = by_id[row["id"]]
        assert got[:4] == (None, None, None, None)
        assert close(got[4], row["cost"])
        assert close(got[5], row["cost"] if row["cost"] is not None and row["weight"] else None)  # a weight of 0 gives no average


def test_every_number_takes_a_condition(case, orders):
    """A count or a total where a condition holds (Aggregate on condition), and the same for the newer numbers."""
    big = [row for row in ROWS if is_big(row)]
    parts = [{"agg": "count", "where": BIG}, {"agg": "sum", "col": "cost", "where": BIG}, {"agg": "count", "col": "tags", "where": BIG}]
    parts += [{**part, "where": BIG} for part, _ in NUMBERS]
    made = nodes.add_node(case, "group", [orders], {"by": ["region"], "aggs": parts})
    want = []
    for key, mine in groups(ROWS, "region").items():
        kept = [row for row in mine if is_big(row)]
        want.append([*key, len(kept), sum(filled(kept, "cost")), len(filled(kept, "tags")), *(work(kept) for _, work in NUMBERS)])
    assert same([list(row) for row in table(case, made)], want)
    assert names(case, made)[1:4] == ["count where units ≥ 5", "sum_cost where units ≥ 5", "count_tags where units ≥ 5"]
    assert sum(row[1] for row in table(case, made)) == len(big)


def test_default_names(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["region"], "aggs": [part for part, _ in NUMBERS]})
    assert names(case, made) == [
        "region", "stddev_cost", "var_cost", "first_units", "last_units", "first_carrier", "last_tags", "last_day",
        "mode_units", "mode_carrier", "list_carrier", "list_units", "list_distinct_carrier",
        "list_distinct_units", "p25_cost", "p99_5_units", "p0_units", "p100_units",
        "product_units", "weighted_mean_cost_by_weight", "arg_max_carrier_by_cost", "arg_min_id_by_day", "arg_max_units_by_weight",
        "corr_cost_units", "slope_cost_units",
    ]  # fmt: skip
    assert [measures.part_name({"agg": "pct", "col": "x", "p": p}) for p in (1, 2, 3, 11, 12, 13, 21, 22, 50, 2.5)] == [
        f"p{p}_x" for p in ("1", "2", "3", "11", "12", "13", "21", "22", "50", "2_5")
    ]  # SPEC 31; the old words: test_naming.py


def test_types_of_the_results(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["region"], "aggs": [part for part, _ in NUMBERS]})
    family = {column["name"]: column["family"] for column in engine.node_status(case, made)["columns"]}
    assert family["first_carrier"] == family["list_units"] == family["list_distinct_units"] == family["mode_carrier"] == "text"
    assert family["last_day"] == "date" and family["first_units"] == family["mode_units"] == "int"
    assert family["arg_min_id_by_day"] == "text" and family["arg_max_units_by_weight"] == "int"
    for name in ("stddev_cost", "var_cost", "p25_cost", "product_units", "weighted_mean_cost_by_weight", "corr_cost_units"):
        assert family[name] == "decimal", name


# ---------------------------------------------------------------- in a pivot, and what the boards read


def test_a_pivot_shows_the_newer_numbers_per_value_and_in_total(case, orders):
    params = {
        "rows": ["region"], "columns": "carrier", "value": {"agg": "pct", "col": "cost", "p": 75},
        "more": [{"agg": "mode", "col": "units"}, {"agg": "list_distinct", "col": "units"}], "total_col": True,
    }  # fmt: skip
    made = nodes.add_node(case, "pivot", [orders], params)
    carriers = ["Harbor", "Kestrel", "Summit", None]
    labels = ["Harbor", "Kestrel", "Summit", "(blank)"]
    numbers = [
        ("p75_cost", lambda rows: percentile(filled(rows, "cost"), 75)),
        ("mode_units", lambda rows: most_common(filled(rows, "units"))),
        ("list_distinct_units", lambda rows: ", ".join(map(str, sorted(set(filled(rows, "units"))))) or None),
    ]
    # the layout: per number its four values, then its total
    assert names(case, made) == ["region", *(f"{label} - {name}" for name, _ in numbers for label in [*labels, "Total"])]
    want = []
    for (region,), mine in groups(ROWS, "region").items():
        cells = []
        for _, work in numbers:
            cells += [work([row for row in mine if row["carrier"] == carrier]) for carrier in carriers] + [work(mine)]
        want.append([region, *cells])
    got = {row[0]: row for row in table(case, made)}
    for row in want:
        mine = got[row[0]]
        assert len(mine) == len(row) == 16 and all(close(a, b) for a, b in zip(mine[1:], row[1:])), (row[0], mine, row)


def test_a_pivot_with_a_total_row_works_the_total_out_from_the_rows(case, orders):
    params = {"rows": ["region"], "columns": "carrier", "value": {"agg": "stddev", "col": "cost"}, "total_row": True, "total_col": True}
    made = nodes.add_node(case, "pivot", [orders], params)
    got = [list(row) for row in table(case, made)]
    carriers = ["Harbor", "Kestrel", "Summit", None]
    assert got[-1][0] == "Total"
    for carrier, cell in zip(carriers, got[-1][1:5]):
        assert close(cell, spread(filled([row for row in ROWS if row["carrier"] == carrier], "cost")))
    assert close(got[-1][5], spread(filled(ROWS, "cost")))  # of every row: not a spread of spreads
    east = next(row for row in got if row[0] == "East")
    assert close(east[5], spread(filled([row for row in ROWS if row["region"] == "East"], "cost")))


def test_only_totals_and_counts_can_be_a_percent(case, orders):
    with pytest.raises(UserError, match="Only sums and counts"):
        nodes.add_node(case, "pivot", [orders], {"rows": ["region"], "columns": "carrier", "value": {"agg": "product", "col": "units"}, "show": "row"})


def test_the_pivot_board_reads_them(client, case, orders):
    spec = {"rows": ["carrier"], "values": [{"agg": "wavg", "col": "cost", "weight": "weight"}, {"agg": "first", "col": "tags"}, {"agg": "pct", "col": "units", "p": 10}]}
    answer = client.post(f"/api/cases/{case.id}/nodes/{orders}/pivot", json={"spec": spec})
    assert answer.status_code == 200, answer.text
    data = answer.json()
    assert [column["name"] for column in data["columns"]] == ["carrier", "weighted_mean_cost_by_weight", "first_tags", "p10_units"]
    want = [[carrier, weighted(mine, "cost", "weight"), (filled(mine, "tags") or [None])[0], percentile(filled(mine, "units"), 10)] for (carrier,), mine in groups(ROWS, "carrier").items()]
    assert same([row[1:] for row in data["rows"]], want)
    across = {"rows": ["region"], "across": "carrier", "values": [{"agg": "at_max", "col": "id", "by": "cost"}]}
    data = client.post(f"/api/cases/{case.id}/nodes/{orders}/pivot", json={"spec": across}).json()
    cells = {row[1]: row[2:] for row in data["rows"]}
    for (region,), mine in groups(ROWS, "region").items():
        for carrier, cell in zip(["Harbor", "Kestrel", "Summit", None], cells[region]):
            held = [row for row in mine if row["carrier"] == carrier and row["cost"] is not None]
            assert cell == (max(held, key=lambda row: (row["cost"], -int(row["id"])))["id"] if held else None), (region, carrier)


def test_a_chart_draws_them(client, case, orders):
    def bars(measure: dict) -> dict:
        spec = {"plain": True, "type": "bar", "node": orders, "x": {"col": "region"}, "measures": [{"kind": "agg", **measure}], "sort": "label"}
        answer = client.post(f"/api/cases/{case.id}/charts/data", json={"spec": spec})
        assert answer.status_code == 200, answer.text
        data = answer.json()
        return {cat["key"]: value for cat, value in zip(data["cats"], data["series"][0]["values"])}

    by_region = {key[0]: mine for key, mine in groups(ROWS, "region").items()}
    for measure, work in [
        ({"agg": "stddev", "col": "cost"}, lambda rows: spread(filled(rows, "cost"))),
        ({"agg": "pct", "col": "cost", "p": 40}, lambda rows: percentile(filled(rows, "cost"), 40)),
        ({"agg": "wavg", "col": "cost", "weight": "weight"}, lambda rows: weighted(rows, "cost", "weight")),
        ({"agg": "product", "col": "units"}, lambda rows: product(filled(rows, "units"))),
        ({"agg": "last", "col": "units"}, lambda rows: filled(rows, "units")[-1]),
        ({"agg": "mode", "col": "units", "where": BIG}, lambda rows: most_common([row["units"] for row in rows if is_big(row)])),
    ]:
        got = bars(measure)
        assert set(got) == set(by_region)
        for region, mine in by_region.items():
            assert close(got[region], work(mine)), (measure, region)


def test_a_chart_refuses_a_number_that_is_text(client, case, orders):
    for measure in ({"agg": "list", "col": "carrier"}, {"agg": "first", "col": "carrier"}, {"agg": "at_max", "col": "carrier", "by": "cost"}, {"agg": "mode", "col": "tags"}):
        spec = {"plain": True, "type": "bar", "node": orders, "x": {"col": "region"}, "measures": [{"kind": "agg", **measure}]}
        answer = client.post(f"/api/cases/{case.id}/charts/data", json={"spec": spec})
        assert answer.status_code == 400 and "is not a number" in answer.json()["error"]["message"], measure


# ---------------------------------------------------------------- what is refused


@pytest.mark.parametrize(
    "part, message",
    [
        ({"agg": "pct", "col": "cost"}, "which percentile"),
        ({"agg": "pct", "col": "cost", "p": 101}, "from 0 to 100"),
        ({"agg": "pct", "col": "cost", "p": -1}, "from 0 to 100"),
        ({"agg": "pct", "col": "cost", "p": "half"}, "from 0 to 100"),
        ({"agg": "pct", "col": "cost", "p": True}, "from 0 to 100"),
        ({"agg": "wavg", "col": "cost"}, "column of weights"),
        ({"agg": "at_max", "col": "cost"}, "find the highest"),
        ({"agg": "at_min", "col": "cost", "by": ""}, "find the lowest"),
        ({"agg": "corr", "col": "cost"}, "second column"),
        ({"agg": "slope", "col": "cost", "with": 5}, "second column"),
        ({"agg": "list", "col": "cost", "sep": ""}, "between the values"),
        ({"agg": "stddev"}, "Pick a column"),
        ({"agg": "std", "col": "cost"}, "Pick what to calculate"),
    ],
)
def test_a_number_that_is_not_complete_is_refused(case, orders, part, message):
    with pytest.raises(UserError, match=message):
        nodes.clean_params(case, case.recipe, "group", [orders], {"by": ["region"], "aggs": [part]})
    with pytest.raises(UserError, match=message):
        nodes.clean_params(case, case.recipe, "pivot", [orders], {"rows": ["region"], "columns": "carrier", "value": part})


@pytest.mark.parametrize(
    "part, message",
    [
        ({"agg": "stddev", "col": "carrier"}, '"carrier" is not a number'),
        ({"agg": "var", "col": "day"}, '"day" is not a number'),
        ({"agg": "pct", "col": "tags", "p": 5}, '"tags" is not a number'),
        ({"agg": "product", "col": "carrier"}, '"carrier" is not a number'),
        ({"agg": "wavg", "col": "carrier", "weight": "weight"}, '"carrier" is not a number'),
        ({"agg": "wavg", "col": "cost", "weight": "carrier"}, '"carrier" is not a number'),
        ({"agg": "corr", "col": "cost", "with": "day"}, '"day" is not a number'),
        ({"agg": "slope", "col": "region", "with": "cost"}, '"region" is not a number'),
        ({"agg": "at_max", "col": "cost", "by": "nowhere"}, 'The column "nowhere"'),
        ({"agg": "first", "col": "nowhere"}, 'The column "nowhere"'),
    ],
)
def test_a_number_that_does_not_fit_the_table_is_refused(case, orders, part, message):
    before = len(case.recipe["nodes"])
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "group", [orders], {"by": ["region"], "aggs": [part]})
    assert message in caught.value.message and len(case.recipe["nodes"]) == before


def test_percent_typed_as_text_is_read(case, orders):
    cleaned = nodes.clean_params(case, case.recipe, "group", [orders], {"by": [], "aggs": [{"agg": "pct", "col": "cost", "p": "12.5%"}, {"agg": "pct", "col": "cost", "p": "90"}]})[1]
    assert [part["p"] for part in cleaned["aggs"]] == [12.5, 90]
    assert cleaned["aggs"][0]["name"] == "p12_5_cost"


def test_what_is_stored_is_the_part_and_nothing_else(case, orders):
    noisy = {"agg": "wavg", "col": "cost", "weight": "weight", "p": 5, "by": "day", "with": "units", "sep": ";", "junk": 1, "name": "W"}
    cleaned = nodes.clean_params(case, case.recipe, "group", [orders], {"by": [], "aggs": [noisy, {"agg": "list", "col": "tags", "sep": ", "}]})[1]
    assert cleaned["aggs"] == [{"name": "W", "agg": "wavg", "col": "cost", "weight": "weight"}, {"name": "list_tags", "agg": "list", "col": "tags"}]


# ---------------------------------------------------------------- renames, old recipes, the catalog


def test_a_rename_follows_into_the_second_column_of_a_number(case, orders):
    parts = [{"agg": "wavg", "col": "cost", "weight": "weight"}, {"agg": "at_max", "col": "carrier", "by": "cost"}, {"agg": "slope", "col": "cost", "with": "units"}]
    made = nodes.add_node(case, "group", [orders], {"by": ["region"], "aggs": parts})
    before = table(case, made)
    steps.add_step(case, orders, "rename", {"map": {"weight": "kg", "cost": "price", "units": "qty", "carrier": "hauler"}})
    stored = case.recipe["nodes"][made]["params"]["aggs"]
    assert [{key: part[key] for key in part if key not in ("name", "agg")} for part in stored] == [
        {"col": "price", "weight": "kg"}, {"col": "hauler", "by": "price"}, {"col": "price", "with": "qty"},
    ]  # fmt: skip
    assert table(case, made) == before and engine.node_status(case, made)["status"] == "ok"
    entry = catalog.node("pivot")
    moved = catalog.moved(entry, {"value": {"agg": "corr", "col": "a", "with": "b"}, "more": [{"agg": "at_min", "col": "b", "by": "a"}]}, [{"a": "A", "b": "B"}])
    assert moved == {"value": {"agg": "corr", "col": "A", "with": "B"}, "more": [{"agg": "at_min", "col": "B", "by": "A"}]}


def test_a_summary_saved_before_these_options_still_builds(case, orders):
    made = nodes.add_node(case, "group", [orders], {"by": ["region"], "aggs": [{"agg": "sum", "col": "units"}, {"kind": "share", "where": BIG}]})
    before = table(case, made)

    def as_it_was(recipe: dict) -> None:
        recipe["nodes"][made]["params"] = {"by": [{"col": "region"}], "aggs": [
            {"name": "Total units", "agg": "sum", "col": "units"}, {"name": "Share where units ≥ 5", "kind": "share", "where": BIG, "format": "percent"},
        ]}  # fmt: skip

    case.commit("as saved by an older version", as_it_was)
    assert set(case.recipe["nodes"][made]["params"]) == {"by", "aggs"}
    assert table(case, made) == before
    want = [[key[0], sum(filled(mine, "units")), sum(is_big(row) for row in mine) / len(mine)] for key, mine in groups(ROWS, "region").items()]
    assert same([list(row) for row in before], want)
    assert nodes.describe(case.recipe["nodes"][made], case.recipe, case.files) == "Group by region: Sum units, Percent where units ≥ 5"


def test_the_catalog_lists_every_number_with_what_it_needs(client):
    body = client.get("/api/catalog").json()
    group = next(entry for entry in body["nodes"] if entry["kind"] == "group")
    pivot = next(entry for entry in body["nodes"] if entry["kind"] == "pivot")
    fields = {f["name"]: f for f in group["fields"]}
    offered = {option["value"]: option for option in fields["aggs"]["numbers"]}
    assert set(offered) == set(measures.AGGS) | {"share"}
    assert [option["label"] for option in fields["aggs"]["numbers"]][8:22] == [
        "Std dev", "Variance", "First", "Last", "Mode", "List", "Distinct list", "Percentile", "Product",
        "Weighted mean", "Arg max", "Arg min", "Correlation", "Slope",
    ]  # fmt: skip
    needs = {value: [(f["name"], f["kind"]) for f in option.get("fields", [])] for value, option in offered.items() if option.get("fields")}
    assert needs == {
        "pct": [("p", "number")], "wavg": [("weight", "col")], "at_max": [("by", "col")], "at_min": [("by", "col")],
        "corr": [("with", "col")], "slope": [("with", "col")], "list": [("sep", "text")], "list_distinct": [("sep", "text")],
    }  # fmt: skip
    for value, option in offered.items():  # the catalog and the code agree on which numbers need a number column
        assert (option.get("families") == ["int", "decimal"]) == (value in measures.NUMBERS_ONLY), value
        assert set(option) <= {"value", "label", "families", "fields"}
        for f in option.get("fields", []):
            assert f["name"] in measures.PART_KEYS and len(f["label"].split()) <= 3
    assert fields["aggs"]["where"] == "Where" and fields["aggs"]["optional"] is True
    for name in ("value", "more"):
        same_numbers = next(f for f in pivot["fields"] if f["name"] == name)
        assert [o["value"] for o in same_numbers["numbers"]] == list(measures.AGGS) and same_numbers["where"] == "Where"
    words = {"rollup", "aggregate on condition", "stddev", "variance", "percentile", "weighted average", "sumproduct", "string_agg", "groupby"}
    assert words <= set(group["synonyms"])
