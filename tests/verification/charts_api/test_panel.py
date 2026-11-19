"""The bridge from a chart to its table, as the chart panel uses it: the Filter a clicked mark stands for
(the shapes `pickOf` builds in app/static/js/views/chart/state.js, restated here) keeps exactly the rows the
mark counted, as a chart filter and as a filter step; and the summarize table "Table from this" makes holds
the numbers of the chart. Every expectation is a plain-Python count over the practice shipments file.
"""

from __future__ import annotations

import math
from datetime import date, timedelta
from typing import Any, Iterator

import pytest

from app import charts, nodes
from app.case import Case
from tests.helpers import add_step, add_table, table
from tests.verification.charts_api.test_plain import HEADER, TYPES, _cell, filled, grouped, near, read, spec_of, total, week

ROWS = {"kind": "agg", "agg": "count"}


@pytest.fixture(scope="module")
def book(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Case, str, list[dict]]]:
    case = Case.create(tmp_path_factory.mktemp("panel") / "cases" / "c_panel01", "Chart panel")
    rows = read()
    nid = add_table(case, "shipments", HEADER, [[_cell(row[name]) for name in HEADER] for row in rows], types=TYPES)
    yield case, nid, rows
    case.close()


# ---------------------------------------------------------------- the filters of state.js


def span(col: str, low: Any, high: Any) -> dict:
    return {"all": [{"col": col, "op": ">=", "value": low}, {"col": col, "op": "<", "value": high}]}


def period_end(start: date, grain: str) -> date:
    if grain == "day":
        return start + timedelta(days=1)
    if grain == "week":
        return start + timedelta(days=7)
    if grain == "year":
        return start.replace(year=start.year + 1)
    months = start.month - 1 + (3 if grain == "quarter" else 1)
    return start.replace(year=start.year + months // 12, month=months % 12 + 1)


def dim_filter(dim: dict, key: Any) -> dict:
    if key is None:
        return {"col": dim["col"], "op": "is_blank"}
    if dim.get("grain"):
        start = date.fromisoformat(str(key)[:10])
        return span(dim["col"], start.isoformat(), period_end(start, dim["grain"]).isoformat())
    if dim.get("step"):
        return span(dim["col"], key, key + dim["step"])
    return {"col": dim["col"], "op": "=", "value": key}


def counted(case: Case, nid: str, where: dict) -> int:
    """The rows of the table that pass a filter, counted by a one-bar chart of it."""
    return charts.chart_data(case, spec_of(nid, "hist", x={"col": "units"}, filter=where))["n"]


def period_start(day: date, grain: str) -> date:
    if grain == "week":
        return week(day)
    if grain == "month":
        return day.replace(day=1)
    if grain == "quarter":
        return day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1)
    return day.replace(month=1, day=1) if grain == "year" else day


# ---------------------------------------------------------------- a clicked mark


@pytest.mark.parametrize("column", ["carrier", "late_flag", "late", "units", "service_level"])
def test_a_clicked_bar_keeps_the_rows_it_counted(book: tuple[Case, str, list[dict]], column: str) -> None:
    case, nid, rows = book
    dim = {"col": column}
    data = charts.chart_data(case, spec_of(nid, "bar", x=dim, measures=[ROWS], top=200))
    groups = grouped(rows, lambda row: row[column])
    assert len(data["cats"]) == len(groups) and not any(cat.get("other") for cat in data["cats"])
    for cat, value in zip(data["cats"], data["series"][0]["values"]):
        assert counted(case, nid, dim_filter(dim, cat["key"])) == value == len(groups[cat["key"]]), cat["label"]
    assert sum(data["series"][0]["values"]) == len(rows)


def test_the_blank_bar_is_there_and_its_filter_keeps_the_blank_rows(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "bar", x={"col": "late_flag"}, measures=[ROWS]))
    blank = [cat for cat in data["cats"] if cat["key"] is None]
    assert len(blank) == 1 and blank[0]["label"] == "(blank)"
    undelivered = sum(1 for row in rows if row["late_flag"] is None)
    assert undelivered > 0 and counted(case, nid, dim_filter({"col": "late_flag"}, None)) == undelivered


@pytest.mark.parametrize("grain", ["day", "week", "month", "quarter", "year"])
def test_a_clicked_period_keeps_its_days_also_across_new_year(book: tuple[Case, str, list[dict]], grain: str) -> None:
    case, nid, rows = book
    dim = {"col": "ship_shift", "grain": grain}
    data = charts.chart_data(case, spec_of(nid, "line", x=dim, measures=[ROWS]))
    periods = grouped(rows, lambda row: period_start(row["ship_shift"], grain))
    assert [cat["key"] for cat in data["cats"]] == [day.isoformat() for day in sorted(periods)]
    assert {day.year for day in periods} == {2025, 2026}
    picked = data["cats"] if grain != "day" else [cat for cat in data["cats"] if cat["key"][5:] in ("12-31", "01-01", "02-28", "03-01")] or data["cats"][:3]
    for cat in picked:
        start = date.fromisoformat(cat["key"])
        value = data["series"][0]["values"][data["cats"].index(cat)]
        assert counted(case, nid, dim_filter(dim, cat["key"])) == value == len(periods[start]), cat["label"]


def test_a_clicked_piece_of_a_split_bar_keeps_the_rows_of_both_values(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    across, split = {"col": "origin_dc"}, {"col": "service_level"}
    data = charts.chart_data(case, spec_of(nid, "stacked", x=across, series=split, measures=[ROWS]))
    cells = grouped(rows, lambda row: (row["origin_dc"], row["service_level"]))
    assert len(data["cats"]) * len(data["series"]) >= len(cells) > 4
    for series in data["series"]:
        for cat, value in zip(data["cats"], series["values"]):
            where = {"all": [dim_filter(across, cat["key"]), dim_filter(split, series["key"])]}
            assert counted(case, nid, where) == value == len(cells.get((cat["key"], series["key"]), [])), (cat["label"], series["name"])


def test_a_clicked_band_and_a_clicked_bar_of_a_histogram(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    dim = {"col": "weight", "step": 5}
    data = charts.chart_data(case, spec_of(nid, "bar", x=dim, measures=[ROWS]))
    weights = filled(rows, "weight")
    for cat, value in zip(data["cats"], data["series"][0]["values"]):
        inside = sum(1 for weight in weights if cat["key"] <= weight < cat["key"] + 5)
        assert counted(case, nid, dim_filter(dim, cat["key"])) == value == inside, cat["label"]
    bars = charts.chart_data(case, spec_of(nid, "hist", x={"col": "freight_cost"}, bins=12))
    costs = filled(rows, "freight_cost")
    assert len(costs) < len(rows) and sum(bar["n"] for bar in bars["bins"]) == len(costs)
    for bar in bars["bins"]:
        inside = sum(1 for cost in costs if bar["lo"] <= cost < bar["hi"])
        assert counted(case, nid, span("freight_cost", bar["lo"], bar["hi"])) == bar["n"] == inside


def test_a_clicked_point_keeps_the_rows_with_its_two_numbers(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "scatter", x={"col": "weight"}, y={"col": "freight_cost"}))
    pairs = grouped([row for row in rows if row["freight_cost"] is not None], lambda row: (row["weight"], row["freight_cost"]))
    assert len(data["points"]) == 2000
    for x, y, _ in data["points"][:40]:
        where = {"all": [{"col": "weight", "op": "=", "value": x}, {"col": "freight_cost", "op": "=", "value": y}]}
        assert counted(case, nid, where) == len(pairs[x, y]) >= 1, (x, y)


def test_the_filter_of_a_mark_is_a_filter_step_the_table_takes(tmp_path_factory: pytest.TempPathFactory) -> None:
    case = Case.create(tmp_path_factory.mktemp("step") / "cases" / "c_step01", "Step")
    rows = read()
    nid = add_table(case, "shipments", HEADER, [[_cell(row[name]) for name in HEADER] for row in rows], types=TYPES)
    try:
        dim = {"col": "ship_shift", "grain": "week"}
        where = {"all": [dim_filter(dim, "2025-12-29"), dim_filter({"col": "carrier"}, "Summit Parcel")]}
        add_step(case, nid, "filter", where=where, mode="keep")
        kept = [row for row in rows if date(2025, 12, 29) <= row["ship_shift"] < date(2026, 1, 5) and row["carrier"] == "Summit Parcel"]
        assert len(kept) > 0 and sorted(found[0] for found in table(case, nid, "shipment_id")) == sorted(row["shipment_id"] for row in kept)
    finally:
        case.close()


# ---------------------------------------------------------------- "Table from this"


def test_the_summarize_table_of_a_chart_holds_its_numbers(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    across, split = {"col": "ship_shift", "grain": "week"}, {"col": "service_level"}
    units = {"kind": "agg", "agg": "sum", "col": "units"}
    data = charts.chart_data(case, spec_of(nid, "line", x=across, series=split, measures=[units]))
    made = nodes.add_node(case, "group", [nid], {"by": [across, split], "aggs": [{"agg": "sum", "col": "units"}]})
    found = {(row[0], row[1]): row[2] for row in table(case, made)}
    cells = grouped(rows, lambda row: (week(row["ship_shift"]), row["service_level"]))
    assert len(found) == len(cells) and all(near(found[key], total("units")(group)) for key, group in cells.items())
    for series in data["series"]:
        for cat, value in zip(data["cats"], series["values"]):
            assert near(value, found.get((date.fromisoformat(cat["key"]), series["key"]), 0)), (cat["label"], series["name"])
    assert near(math.fsum(value for series in data["series"] for value in series["values"]), total("units")(rows))


def test_the_summarize_table_of_several_numbers(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    listed = [{"agg": "count"}, {"agg": "median", "col": "weight"}, {"agg": "count_distinct", "col": "carrier"}]
    data = charts.chart_data(case, spec_of(nid, "bar", x={"col": "origin_dc"}, measures=[{"kind": "agg", **part} for part in listed], sort="label"))
    made = nodes.add_node(case, "group", [nid], {"by": [{"col": "origin_dc"}], "aggs": listed})
    found = sorted(table(case, made), key=lambda row: (row[0] is None, row[0]))
    assert [cat["key"] for cat in data["cats"]] == [row[0] for row in found]
    for i, series in enumerate(data["series"]):
        assert all(near(value, row[i + 1]) for value, row in zip(series["values"], found)), series["name"]
    groups = grouped(rows, lambda row: row["origin_dc"])
    assert [row[1] for row in found] == [len(groups[row[0]]) for row in found]
    assert [row[3] for row in found] == [len({item["carrier"] for item in groups[row[0]] if item["carrier"]}) for row in found]
