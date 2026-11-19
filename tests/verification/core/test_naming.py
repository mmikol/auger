"""SPEC 31: new aggregation columns get formal names (sum_units, mean_price, count), and a recipe saved before
keeps the old ones ("Total units", "Average price", "Rows") through opening, editing, undo and redo.

Made-up table of a bakery (region, quarter, loaves, price); every expected name is written out by hand and every
number worked out in Python from the rows."""

from __future__ import annotations

import pytest

from app import cases, measures, naming, nodes, steps
from app.case import new_recipe, read_json, write_json
from tests.helpers import add_table, names, table

ROWS = [
    ["North", "Q1", "4", "2.5"],
    ["North", "Q2", "6", "3.5"],
    ["South", "Q1", "10", "1.0"],
    ["South", "Q1", "2", "5.0"],
    ["South", "Q2", "1", "4.0"],
]
GROUP = {"by": [{"col": "region"}], "aggs": [{"agg": "count"}], "each": ["sum", "avg"], "each_of": "numbers"}
PIVOT = {"rows": [{"col": "region"}], "columns": {"col": "quarter"}, "value": {"agg": "sum", "col": "loaves"}, "more": [{"agg": "avg", "col": "price"}]}


@pytest.fixture
def bakery(case) -> str:
    return add_table(case, "bakery", ["region", "quarter", "loaves", "price"], ROWS, {"loaves": "int", "price": "decimal"})


def per_region() -> list[tuple]:
    out = []
    for region in ("North", "South"):
        rows = [row for row in ROWS if row[0] == region]
        loaves, price = [int(row[2]) for row in rows], [float(row[3]) for row in rows]
        out.append((region, len(rows), sum(loaves), pytest.approx(sum(loaves) / len(loaves)), pytest.approx(sum(price)), pytest.approx(sum(price) / len(price))))
    return out


def per_quarter() -> list[tuple]:
    out = []
    for region in ("North", "South"):
        cells = []
        for quarter in ("Q1", "Q2"):
            rows = [row for row in ROWS if row[0] == region and row[1] == quarter]
            cells.append((sum(int(row[2]) for row in rows), pytest.approx(sum(float(row[3]) for row in rows) / len(rows))))
        out.append((region, cells[0][0], cells[1][0], cells[0][1], cells[1][1]))
    return out


# ---------------------------------------------------------------- the names themselves


@pytest.mark.parametrize(
    "part, formal, old",
    [
        ({"agg": "count"}, "count", "Rows"),
        ({"agg": "count", "col": "price"}, "count_price", "Count of price"),
        ({"agg": "sum", "col": "loaves"}, "sum_loaves", "Total loaves"),
        ({"agg": "avg", "col": "late"}, "mean_late", "Average late"),
        ({"agg": "median", "col": "price"}, "median_price", "Median price"),
        ({"agg": "min", "col": "price"}, "min_price", "Lowest price"),
        ({"agg": "max", "col": "price"}, "max_price", "Highest price"),
        ({"agg": "count_distinct", "col": "region"}, "count_distinct_region", "Different region values"),
        ({"agg": "p90", "col": "price"}, "p90_price", "90th percentile price"),
        ({"agg": "pct", "col": "price", "p": 25}, "p25_price", "25th percentile price"),
        ({"agg": "pct", "col": "price", "p": 2.5}, "p2_5_price", "2.5th percentile price"),
        ({"agg": "stddev", "col": "price"}, "stddev_price", "Spread of price"),
        ({"agg": "var", "col": "price"}, "var_price", "Variance of price"),
        ({"agg": "first", "col": "region"}, "first_region", "First region"),
        ({"agg": "last", "col": "region"}, "last_region", "Last region"),
        ({"agg": "mode", "col": "region"}, "mode_region", "Most common region"),
        ({"agg": "list", "col": "region"}, "list_region", "List of region"),
        ({"agg": "list_distinct", "col": "region"}, "list_distinct_region", "Different region listed"),
        ({"agg": "product", "col": "price"}, "product_price", "Product of price"),
        ({"agg": "wavg", "col": "price", "weight": "loaves"}, "weighted_mean_price_by_loaves", "Average price weighted by loaves"),
        ({"agg": "at_max", "col": "region", "by": "price"}, "arg_max_region_by_price", "region at highest price"),
        ({"agg": "at_min", "col": "region", "by": "price"}, "arg_min_region_by_price", "region at lowest price"),
        ({"agg": "corr", "col": "price", "with": "loaves"}, "corr_price_loaves", "price with loaves"),
        ({"agg": "slope", "col": "price", "with": "loaves"}, "slope_price_loaves", "Slope of price per loaves"),
    ],
)
def test_every_aggregation_has_a_formal_name_and_keeps_its_old_one(part, formal, old) -> None:
    assert measures.part_name(part) == formal
    assert measures.part_name(part, 1) == old


def test_measures_of_a_share_and_a_ratio() -> None:
    late = {"kind": "share", "where": {"col": "late", "op": "=", "value": True}}
    assert measures.measure_name(late) == "share_late" and measures.measure_name(late, 1) == "Late rate"
    ratio = {"kind": "ratio", "num": {"agg": "sum", "col": "cost"}, "den": {"agg": "sum", "col": "loaves"}}
    assert measures.measure_name(ratio) == "sum_cost / sum_loaves"
    assert measures.measure_name(ratio, 1) == "Total cost / Total loaves"


# ---------------------------------------------------------------- a new EDA


def test_a_new_group_and_pivot_name_their_numbers_the_formal_way(case, bakery) -> None:
    assert case.recipe["naming"] == measures.NAMING == 2
    group = nodes.add_node(case, "group", [bakery], GROUP)
    assert names(case, group) == ["region", "count", "sum_loaves", "mean_loaves", "sum_price", "mean_price"]
    assert table(case, group) == per_region()
    assert "naming" not in case.recipe["nodes"][group]["params"]
    pivot = nodes.add_node(case, "pivot", [bakery], PIVOT)
    assert names(case, pivot) == ["region", "Q1 - sum_loaves", "Q2 - sum_loaves", "Q1 - mean_price", "Q2 - mean_price"]
    assert table(case, pivot) == per_quarter()


# ---------------------------------------------------------------- a recipe saved before


def _as_saved_before(case) -> None:
    """Make the case's files look as Auger wrote them before SPEC 31: no "naming" anywhere."""
    def strip(recipe: dict) -> dict:
        recipe.pop("naming", None)
        for node in recipe["nodes"].values():
            node["params"].pop("naming", None)
        return recipe

    folder = case.dir
    write_json(folder / "recipe.json", strip(read_json(folder / "recipe.json")))
    history = read_json(folder / "history.json")
    for key in ("undo", "redo"):
        for entry in history.get(key) or []:
            strip(entry["recipe"])
    history.pop("saving", None)
    write_json(folder / "history.json", history)
    cases.close_all()


def _old_group(case, bakery) -> str:
    """A Group by as an old Auger saved it: its listed number carries its old name, the "every column" ones none."""
    return nodes.add_node(case, "group", [bakery], {**GROUP, "aggs": [{"agg": "count", "name": "Rows"}]})


def test_an_old_recipe_file_builds_with_the_same_columns(case, bakery) -> None:
    group = _old_group(case, bakery)
    pivot = nodes.add_node(case, "pivot", [bakery], {**PIVOT, "more": [{"agg": "avg", "col": "price", "name": "Average price"}]})
    _as_saved_before(case)
    saved = read_json(case.dir / "recipe.json")
    assert "naming" not in saved and "naming" not in saved["nodes"][group]["params"]

    old = cases.get(case.id)
    assert names(old, group) == ["region", "Rows", "Total loaves", "Average loaves", "Total price", "Average price"]
    assert table(old, group) == per_region()
    assert names(old, pivot) == ["region", "Q1 - Total loaves", "Q2 - Total loaves", "Q1 - Average price", "Q2 - Average price"]
    assert table(old, pivot) == per_quarter()
    written = read_json(case.dir / "recipe.json")  # the pins are on the disk at once
    assert written["naming"] == 2 and written["nodes"][group]["params"]["naming"] == 1 and written["nodes"][pivot]["params"]["naming"] == 1
    assert "naming" not in written["nodes"][bakery]["params"]

    # edited from a form that knows nothing of the pin: the old names stay; a new table of the same EDA is formal
    nodes.update_node(old, group, {"params": {**GROUP, "aggs": [{"agg": "count", "name": "Rows"}, {"agg": "max", "col": "loaves"}]}})
    assert names(old, group) == ["region", "Rows", "Highest loaves", "Total loaves", "Average loaves", "Total price", "Average price"]
    fresh = nodes.add_node(old, "group", [bakery], GROUP)
    assert names(old, fresh) == ["region", "count", "sum_loaves", "mean_loaves", "sum_price", "mean_price"]


def test_undo_and_redo_to_a_recipe_saved_before_keep_the_old_names(case, bakery) -> None:
    group = _old_group(case, bakery)
    steps.add_step(case, bakery, "filter", {"where": {"col": "loaves", "op": ">", "value": 1}})
    _as_saved_before(case)
    old = cases.get(case.id)
    old.undo()  # back to before the filter, a recipe from the history with no pin
    assert old.recipe["nodes"][group]["params"]["naming"] == 1
    assert names(old, group) == ["region", "Rows", "Total loaves", "Average loaves", "Total price", "Average price"]
    assert table(old, group) == per_region()
    old.redo()
    kept = [row for row in ROWS if int(row[2]) > 1]
    assert names(old, group)[2:4] == ["Total loaves", "Average loaves"]
    assert [row[:3] for row in table(old, group)] == [
        (region, sum(1 for row in kept if row[0] == region), sum(int(row[2]) for row in kept if row[0] == region)) for region in ("North", "South")
    ]


def test_the_pin_is_put_once_and_only_where_names_are_worked_out() -> None:
    recipe = {
        "schema": 1, "seq": {"node": 4, "step": 0},
        "nodes": {
            "n1": {"kind": "group", "params": {"by": [], "aggs": [{"name": "Rows", "agg": "count"}], "each": None}},
            "n2": {"kind": "group", "params": {"by": [], "aggs": [], "each": ["sum"]}},
            "n3": {"kind": "pivot", "params": {"value": {"agg": "sum", "col": "x"}, "more": []}},
            "n4": {"kind": "python", "params": {"code": "..."}, "from": {"kind": "pivot", "params": {"more": [{"name": "m", "agg": "count"}]}}},
        },
    }  # fmt: skip
    assert naming.pin_old_names(recipe) is True
    assert [("naming" in recipe["nodes"][nid]["params"]) for nid in ("n1", "n2", "n3")] == [False, True, False]
    assert recipe["nodes"]["n4"]["from"]["params"]["naming"] == 1 and "naming" not in recipe["nodes"]["n4"]["params"]
    assert recipe["naming"] == 2 and naming.pin_old_names(recipe) is False
    assert naming.pin_old_names(new_recipe()) is False


def test_a_naming_other_than_one_or_two_is_refused(case, bakery) -> None:
    with pytest.raises(Exception, match="naming of new columns"):
        nodes.add_node(case, "group", [bakery], {**GROUP, "naming": 3})
