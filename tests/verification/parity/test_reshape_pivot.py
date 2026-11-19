"""A pivot limited to typed values (ops-gap P1): exactly those columns, in that order, whether the
table holds the value or not; totals and percentages are of the columns shown. Worked out in plain Python."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from app import catalog, nodes, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, names, table
from tests.verification.parity.test_reshape_kit import ROWS, close, filled, groups, orders, same  # noqa: F401 - orders is a fixture

UNITS = {"agg": "sum", "col": "units"}


def units(rows: list[dict]) -> int:
    return sum(filled(rows, "units"))


def built(case, nid) -> list[list]:
    return [list(row) for row in table(case, nid)]


def test_only_the_values_named_in_the_order_given(case, orders):
    made = nodes.add_node(case, "pivot", [orders], {"rows": ["region"], "columns": "carrier", "value": UNITS, "only": ["Summit", "Nobody", "Harbor"]})
    assert names(case, made) == ["region", "Summit", "Nobody", "Harbor"]
    want = [[region, *(units([row for row in mine if row["carrier"] == carrier]) for carrier in ("Summit", "Nobody", "Harbor"))] for (region,), mine in groups(ROWS, "region").items()]
    assert built(case, made) == want
    assert [row[2] for row in want] == [0, 0, 0, 0]  # a value the table does not hold still has its column
    assert case.recipe["nodes"][made]["params"]["only"] == ["Summit", "Nobody", "Harbor"]
    assert "(\"Summit\", \"Nobody\", \"Harbor\")" in nodes.describe(case.recipe["nodes"][made], case.recipe, case.files)


def test_the_columns_stay_when_the_data_changes(case, orders):
    """What the option is for: a later step that names a column keeps working when its value is filtered away."""
    made = nodes.add_node(case, "pivot", [orders], {"rows": ["region"], "columns": "carrier", "value": UNITS, "only": ["Harbor", "Kestrel"]})
    add_step(case, made, "formula", name="both", expr='"Harbor" + "Kestrel"')
    add_step(case, orders, "filter", where={"col": "carrier", "op": "!=", "value": "Harbor"})
    kept = [row for row in ROWS if row["carrier"] != "Harbor"]
    want = [[region, 0, units([row for row in mine if row["carrier"] == "Kestrel"])] for (region,), mine in groups(kept, "region").items()]
    assert built(case, made) == [[*row, row[1] + row[2]] for row in want]
    loose = nodes.add_node(case, "pivot", [orders], {"rows": ["region"], "columns": "carrier", "value": UNITS})
    assert "Harbor" not in names(case, loose)  # without the list the column is gone


def test_the_blank_value_and_a_value_named_twice(case, orders):
    made = nodes.add_node(case, "pivot", [orders], {"rows": ["region"], "columns": "carrier", "value": {"agg": "count"}, "only": ["", "Kestrel", None, "(blank)", "Kestrel"]})
    assert names(case, made) == ["region", "(blank)", "Kestrel"]
    want = [[region, sum(row["carrier"] is None for row in mine), sum(row["carrier"] == "Kestrel" for row in mine)] for (region,), mine in groups(ROWS, "region").items()]
    assert built(case, made) == want


def test_totals_and_percentages_are_of_the_columns_shown(case, orders):
    shown = ("Kestrel", "Summit")
    params = {"rows": ["region"], "columns": "carrier", "value": UNITS, "only": list(shown), "total_row": True, "total_col": True}
    made = nodes.add_node(case, "pivot", [orders], params)
    held = [row for row in ROWS if row["carrier"] in shown]
    want = []
    for (region,), mine in groups(ROWS, "region").items():
        cells = [units([row for row in mine if row["carrier"] == carrier]) for carrier in shown]
        want.append([region, *cells, sum(cells)])
    want.append(["Total", *(units([row for row in held if row["carrier"] == carrier]) for carrier in shown), units(held)])
    assert built(case, made) == want
    assert want[-1][-1] < units(ROWS)  # Harbor and the blank carrier are not in the total
    plain = nodes.add_node(case, "pivot", [orders], {**params, "total_row": False})
    assert built(case, plain) == want[:-1]
    percent = nodes.add_node(case, "pivot", [orders], {**params, "show": "row"})
    got = built(case, percent)
    for row, numbers in zip(got, want):
        for cell, number in zip(row[1:], numbers[1:]):
            assert close(cell, 100 * number / numbers[-1] if numbers[-1] else None)
    of_all = nodes.add_node(case, "pivot", [orders], {**params, "show": "all"})
    assert all(close(cell, 100 * number / units(held)) for row, numbers in zip(built(case, of_all), want) for cell, number in zip(row[1:], numbers[1:]))


def test_several_numbers_keep_the_order_too(case, orders):
    params = {"rows": ["region"], "columns": "carrier", "value": UNITS, "more": [{"agg": "avg", "col": "cost"}], "only": ["Summit", "Harbor"]}
    made = nodes.add_node(case, "pivot", [orders], params)
    assert names(case, made) == ["region", "Summit - sum_units", "Harbor - sum_units", "Summit - mean_cost", "Harbor - mean_cost"]

    def average(rows: list[dict]):
        values = filled(rows, "cost")
        return sum(values) / len(values) if values else None

    want = []
    for (region,), mine in groups(ROWS, "region").items():
        parts = [[row for row in mine if row["carrier"] == carrier] for carrier in ("Summit", "Harbor")]
        want.append([region, *(units(part) for part in parts), *(average(part) for part in parts)])
    assert same(built(case, made), want)


def test_values_are_read_as_what_the_column_holds(case, orders):
    months = nodes.add_node(case, "pivot", [orders], {"rows": ["region"], "columns": {"col": "day", "grain": "month"}, "value": {"agg": "count"}, "only": ["2026-03-01", "2025-12-01", "2026-01-01"]})
    assert names(case, months) == ["region", "Mar 2026", "Dec 2025", "Jan 2026"]
    month = lambda row, m: row["day"] is not None and (row["day"].year, row["day"].month) == m  # noqa: E731
    want = [[region, *(sum(month(row, m) for row in mine) for m in ((2026, 3), (2025, 12), (2026, 1)))] for (region,), mine in groups(ROWS, "region").items()]
    assert built(case, months) == want
    numbers = nodes.add_node(case, "pivot", [orders], {"rows": ["region"], "columns": "units", "value": {"agg": "count"}, "only": [9, "5", "1,000", 5.0]})
    assert names(case, numbers) == ["region", "9", "5", "1000"]
    assert built(case, numbers) == [[region, sum(row["units"] == 9 for row in mine), sum(row["units"] == 5 for row in mine), 0] for (region,), mine in groups(ROWS, "region").items()]
    ranges = nodes.add_node(case, "pivot", [orders], {"rows": ["region"], "columns": {"col": "cost", "bins": [10]}, "value": {"agg": "count"}, "only": [">= 10", "< 10"]})
    assert names(case, ranges) == ["region", ">= 10", "< 10"]
    assert built(case, ranges) == [
        [region, sum(row["cost"] is not None and row["cost"] >= 10 for row in mine), sum(row["cost"] is not None and row["cost"] < 10 for row in mine)]
        for (region,), mine in groups(ROWS, "region").items()
    ]
    flags = add_table(case, "flags", ["k", "ok", "at"], [["a", "yes", "2026-01-01 10:00:00"], ["a", "no", "2026-01-01 10:30:00"], ["b", "yes", None]], types={"ok": "bool", "at": "datetime"})
    yes_no = nodes.add_node(case, "pivot", [flags], {"rows": ["k"], "columns": "ok", "value": {"agg": "count"}, "only": ["no", "Yes", True]})
    assert names(case, yes_no) == ["k", "No", "Yes"] and built(case, yes_no) == [["a", 1, 1], ["b", 0, 1]]
    moments = nodes.add_node(case, "pivot", [flags], {"rows": ["k"], "columns": {"col": "at", "grain": "datehour"}, "value": {"agg": "count"}, "only": ["2026-01-01 10:00:00", "2026-01-01T11:00:00"]})
    assert names(case, moments) == ["k", "Jan 1, 2026 10:00", "Jan 1, 2026 11:00"] and built(case, moments) == [["a", 2, 0], ["b", 0, 0]]


@pytest.mark.parametrize(
    "columns, value, message",
    [
        ("units", "many", '"many" is not a whole number, which is what units holds'),
        ({"col": "day", "grain": "month"}, "March", '"March" is not a date, which is what month of day holds'),
        ("cost", "cheap", '"cheap" is not a number, which is what cost holds'),
        ({"col": "seen", "grain": "minute"}, "noon", '"noon" is not a date and time'),
    ],
)
def test_a_value_that_the_column_cannot_hold_is_refused(case, orders, columns, value, message):
    before = len(case.recipe["nodes"])
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "pivot", [orders], {"rows": ["region"], "columns": columns, "value": {"agg": "count"}, "only": [value]})
    assert message in caught.value.message and len(case.recipe["nodes"]) == before


def test_the_list_is_checked(case, orders):
    base = {"rows": ["region"], "columns": "carrier", "value": UNITS}
    for bad in ("Summit", [["Summit"]], [{"value": "Summit"}]):
        with pytest.raises(UserError, match="must be a list of values"):
            nodes.clean_params(case, case.recipe, "pivot", [orders], {**base, "only": bad})
    with pytest.raises(UserError, match=r"A pivot can show 60 values \(AUGER_PIVOT_VALUES\) as columns; that list has 61"):
        nodes.clean_params(case, case.recipe, "pivot", [orders], {**base, "only": [str(n) for n in range(61)]})
    for nothing in (None, []):
        assert nodes.clean_params(case, case.recipe, "pivot", [orders], {**base, "only": nothing})[1]["only"] is None
    sixty = nodes.add_node(case, "pivot", [orders], {**base, "only": [f"v{n}" for n in range(59)] + ["Summit"]})
    assert len(names(case, sixty)) == 61 and [row[-1] for row in built(case, sixty)] == [units([r for r in mine if r["carrier"] == "Summit"]) for mine in groups(ROWS, "region").values()]


def test_a_pivot_saved_before_the_option_still_builds(case, orders):
    made = nodes.add_node(case, "pivot", [orders], {"rows": ["region"], "columns": "carrier", "value": UNITS, "total_col": True})
    before = built(case, made)

    def as_it_was(recipe: dict) -> None:
        recipe["nodes"][made]["params"].pop("only")

    case.commit("as saved by an older version", as_it_was)
    assert "only" not in case.recipe["nodes"][made]["params"] and built(case, made) == before
    assert names(case, made) == ["region", "Harbor", "Kestrel", "Summit", "(blank)", "Total"]
    steps.add_step(case, orders, "rename", {"map": {"carrier": "hauler"}})  # and follows a rename as before
    assert case.recipe["nodes"][made]["params"]["columns"] == {"col": "hauler"} and built(case, made) == before


def test_the_catalog_offers_it(client):
    pivot = next(entry for entry in client.get("/api/catalog").json()["nodes"] if entry["kind"] == "pivot")
    only = next(f for f in pivot["fields"] if f["name"] == "only")
    assert only == {"name": "only", "kind": "list", "label": "Column values", "optional": True}
    assert [f["name"] for f in pivot["fields"]] == ["rows", "columns", "value", "more", "only", "show", "total_row", "total_col"]
    assert {"pivot_table", "pivot wider"} <= set(pivot["synonyms"])
    moved = catalog.moved(catalog.node("pivot"), {"columns": "a", "only": ["a", "b"]}, [{"a": "A"}])
    assert moved == {"columns": "A", "only": ["a", "b"]}  # the values are not column names
    assert isinstance(date.today(), date) and isinstance(datetime.now(), datetime)
