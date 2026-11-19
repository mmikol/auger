"""The charts of the chart panel (specs with "plain": true): every number against a plain-Python
group-by over the practice shipments file. Nothing here imports the app's chart code to work a
number out: the reference reads the csv with the standard library and counts row by row.

The table is the file with typed columns and four columns worked out here from its own cells:
`ship_shift` (the ship date 45 days earlier, so weeks and years run across New Year), `late_flag`
("late" / "on time" / blank while not delivered), `days_late` and `late` (blank while not delivered).
"""

from __future__ import annotations

import csv
import math
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterator

import pytest
from fastapi.testclient import TestClient

from app import cases, charts
from app.case import Case
from app.errors import NotFound, UserError
from tests.helpers import add_table

SHIPMENTS = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries" / "shipments.csv"
HEADER = ["shipment_id", "order_id", "ship_date", "ship_shift", "delivered_date", "origin_dc", "dest_region", "carrier", "service_level",
          "product_family", "units", "weight", "freight_cost", "late_flag", "days_late", "late"]  # fmt: skip
TYPES = {"ship_date": "date", "ship_shift": "date", "delivered_date": "date", "units": "int", "weight": "decimal", "freight_cost": "decimal",
         "days_late": "int", "late": "bool"}  # fmt: skip
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
COLOURS = 8


def _day(text: str) -> date | None:
    text = text.strip()
    return datetime.strptime(text, "%m/%d/%Y" if "/" in text else "%Y-%m-%d").date() if text else None


def _money(text: str) -> float | None:
    """ "$5.00" as 5.0; a cell that holds no number ("N/A") is blank."""
    try:
        return float(text.replace("$", "").replace(",", ""))
    except ValueError:
        return None


def read() -> list[dict]:
    """The shipments as typed Python values; a blank cell is None."""
    out = []
    with open(SHIPMENTS, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            shipped, promised, delivered = _day(row["ship_date"]), _day(row["promised_date"]), _day(row["delivered_date"])
            late = None if delivered is None else delivered > promised
            out.append({
                "shipment_id": row["shipment_id"], "order_id": row["order_id"], "ship_date": shipped, "ship_shift": shipped - timedelta(days=45),
                "delivered_date": delivered, "origin_dc": row["origin_dc"], "dest_region": row["dest_region"], "carrier": row["carrier"],
                "service_level": row["service_level"], "product_family": row["product_family"], "units": int(row["units"]),
                "weight": float(row["weight"]), "freight_cost": _money(row["freight_cost"]),
                "late_flag": None if late is None else "late" if late else "on time",
                "days_late": None if delivered is None else (delivered - promised).days, "late": late,
            })  # fmt: skip
    return out


def _cell(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    return value.isoformat() if isinstance(value, date) else str(value)


@pytest.fixture(scope="module")
def book(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Case, str, list[dict]]]:
    case = Case.create(tmp_path_factory.mktemp("plain") / "cases" / "c_plain01", "Plain charts")
    rows = read()
    nid = add_table(case, "shipments", HEADER, [[_cell(row[name]) for name in HEADER] for row in rows], types=TYPES)
    yield case, nid, rows
    case.close()


# ---------------------------------------------------------------- the reference, row by row


def near(found: Any, expected: Any) -> bool:
    if found is None or expected is None:
        return found is None and expected is None
    return abs(found - expected) <= 1e-9 * max(1.0, abs(expected))


def grouped(rows: list[dict], key: Callable[[dict], Any]) -> dict[Any, list[dict]]:
    out: dict[Any, list[dict]] = defaultdict(list)
    for row in rows:
        out[key(row)].append(row)
    return dict(out)


def filled(rows: list[dict], name: str) -> list:
    return [row[name] for row in rows if row[name] is not None]


def total(name: str) -> Callable[[list[dict]], float]:
    return lambda rows: math.fsum(filled(rows, name))


def average(name: str) -> Callable[[list[dict]], float | None]:
    return lambda rows: math.fsum(filled(rows, name)) / len(filled(rows, name)) if filled(rows, name) else None


def middle(name: str) -> Callable[[list[dict]], float | None]:
    return lambda rows: statistics.median(filled(rows, name)) if filled(rows, name) else None


def late_rate(rows: list[dict]) -> float | None:
    return sum(1 for row in rows if row["late"] is True) / len(rows) if rows else None


def quantile(values: list[float], q: float) -> float:
    """The value q of the way through the sorted values, on a straight line between its two neighbours."""
    ordered = sorted(values)
    at = (len(ordered) - 1) * q
    low = math.floor(at)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (at - low)


def week(day: date | None) -> date | None:
    return None if day is None else day - timedelta(days=day.weekday())


def largest(groups: dict[Any, list[dict]], value: Callable[[list[dict]], Any], top: int) -> list:
    """The keys of the `top` groups with the largest value; a tie goes to the group with more rows."""
    return sorted(groups, key=lambda key: (-value(groups[key]), -len(groups[key])))[:top]


def by_label(keys: list) -> list:
    return sorted(keys, key=lambda key: (key is None, key))


def spec_of(nid: str, kind: str, **more: Any) -> dict:
    return {"plain": True, "node": nid, "type": kind, **more}


def labels(data: dict) -> list[str]:
    return [cat["label"] for cat in data["cats"]]


def one(data: dict, name: str | None = None) -> list:
    found = [series for series in data["series"] if name is None or series["name"] == name]
    assert len(found) == 1, [series["name"] for series in data["series"]]
    return found[0]["values"]


SUM_COST = {"kind": "agg", "agg": "sum", "col": "freight_cost"}
MEDIAN_WEIGHT = {"kind": "agg", "agg": "median", "col": "weight"}
LATE = {"kind": "share", "where": {"col": "late", "op": "=", "value": True}}

# ---------------------------------------------------------------- bar, pie, several numbers


def test_the_file_has_what_these_tests_rely_on(book: tuple[Case, str, list[dict]]) -> None:
    rows = book[2]
    assert len(rows) == 24070
    assert len(grouped(rows, lambda row: row["carrier"])) > COLOURS  # more carriers than colours
    assert sum(1 for row in rows if row["delivered_date"] is None) > 100  # blanks in a date, a text and a number
    assert {row["ship_shift"].year for row in rows} == {2025, 2026}


def test_a_bar_is_a_plain_group_by_largest_first(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "bar", x={"col": "carrier"}, measures=[SUM_COST]))
    groups = grouped(rows, lambda row: row["carrier"])
    order = largest(groups, total("freight_cost"), len(groups))
    assert labels(data) == order and [cat["key"] for cat in data["cats"]] == order
    assert all(near(found, total("freight_cost")(groups[key])) for found, key in zip(one(data), order))
    assert data["series"][0]["name"] == "Total freight_cost" and data["cut"] == {"x": 0, "series": 0}
    assert data["n"] == len(rows) and data["source"] == "shipments" and data["x_title"] == "carrier"


def test_sorting_by_label_and_smallest_first(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    groups = grouped(rows, lambda row: row["carrier"])
    by_name = charts.chart_data(case, spec_of(nid, "bar", x={"col": "carrier"}, sort="label"))
    assert labels(by_name) == sorted(groups) and one(by_name) == [len(groups[key]) for key in sorted(groups)]
    rising = charts.chart_data(case, spec_of(nid, "bar", x={"col": "carrier"}, sort="value_asc"))
    assert one(rising) == sorted(len(found) for found in groups.values())


@pytest.mark.parametrize("name, measure, value", [
    ("median", MEDIAN_WEIGHT, middle("weight")),
    ("rate", LATE, late_rate),
])  # fmt: skip
def test_other_is_worked_out_on_the_rows_outside_the_top(book: tuple[Case, str, list[dict]], name: str, measure: dict, value: Callable) -> None:
    case, nid, rows = book
    groups = grouped(rows, lambda row: row["carrier"])
    top = largest(groups, value, 3)
    rest = [row for row in rows if row["carrier"] not in top]
    data = charts.chart_data(case, spec_of(nid, "bar", x={"col": "carrier"}, measures=[measure], top=3))
    assert labels(data) == [*top, "Other"]
    assert data["cats"][-1] == {"key": None, "label": "Other", "other": True, "count": len(groups) - 3}
    assert all(near(found, value(groups[key])) for found, key in zip(one(data), top))
    assert near(one(data)[-1], value(rest))  # not the median of medians, not the average of rates
    assert not near(one(data)[-1], statistics.fmean(value(groups[key]) for key in groups if key not in top))
    assert data["cut"]["x"] == len(groups) - 3 and data["n"] == len(rows)

    without = charts.chart_data(case, spec_of(nid, "bar", x={"col": "carrier"}, measures=[measure], top=3, other=False))
    assert labels(without) == top and one(without) == one(data)[:3]
    assert without["cut"]["x"] == len(groups) - 3 and without["n"] == len(rows) - len(rest)


def test_a_pie_is_the_same_numbers_and_takes_no_split(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    groups = grouped(rows, lambda row: row["dest_region"])
    top = largest(groups, total("units"), 3)
    units = {"kind": "agg", "agg": "sum", "col": "units"}
    data = charts.chart_data(case, spec_of(nid, "pie", x={"col": "dest_region"}, measures=[units], top=3, series={"col": "carrier"}))
    assert labels(data) == [*top, "Other"] and len(data["series"]) == 1
    assert one(data) == [*(total("units")(groups[key]) for key in top), total("units")([row for row in rows if row["dest_region"] not in top])]
    assert math.fsum(one(data)) == total("units")(rows)


def test_several_numbers_side_by_side(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    listed = [
        ({"kind": "agg", "agg": "count"}, "Rows", len),
        ({"kind": "agg", "agg": "sum", "col": "units"}, "Total units", total("units")),
        ({"kind": "agg", "agg": "avg", "col": "weight"}, "Average weight", average("weight")),
        ({"kind": "agg", "agg": "min", "col": "days_late"}, "Lowest days_late", lambda found: min(filled(found, "days_late"))),
        ({"kind": "agg", "agg": "max", "col": "freight_cost"}, "Highest freight_cost", lambda found: max(filled(found, "freight_cost"))),
        ({"kind": "agg", "agg": "count_distinct", "col": "late_flag"}, "Different late_flag values", lambda found: len(set(filled(found, "late_flag")))),
    ]  # fmt: skip
    data = charts.chart_data(case, spec_of(nid, "bar", x={"col": "dest_region"}, measures=[model for model, _, _ in listed], sort="label"))
    groups = grouped(rows, lambda row: row["dest_region"])
    assert labels(data) == sorted(groups)
    assert [series["name"] for series in data["series"]] == [name for _, name, _ in listed]
    for _, name, value in listed:
        assert all(near(found, value(groups[key])) for found, key in zip(one(data, name), sorted(groups))), name
    assert [series["format"] for series in data["series"]] == ["number"] * 6


def test_blanks_are_a_category_of_their_own(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    groups = grouped(rows, lambda row: row["late_flag"])
    data = charts.chart_data(case, spec_of(nid, "bar", x={"col": "late_flag"}, measures=[{"kind": "agg", "agg": "avg", "col": "days_late"}], sort="label"))
    assert labels(data) == ["late", "on time", "(blank)"] and [cat["key"] for cat in data["cats"]] == ["late", "on time", None]
    assert near(one(data)[0], average("days_late")(groups["late"])) and one(data)[2] is None  # nothing to average while not delivered
    counted = charts.chart_data(case, spec_of(nid, "bar", x={"col": "delivered_date", "grain": "month"}, sort="label"))
    months = grouped(rows, lambda row: row["delivered_date"] and row["delivered_date"].replace(day=1))
    order = by_label(list(months))
    assert labels(counted) == [*(f"{MONTHS[key.month - 1]} {key.year}" for key in order[:-1]), "(blank)"]
    assert one(counted) == [len(months[key]) for key in order]


def test_a_filter_narrows_the_rows(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    only = {"col": "service_level", "op": "=", "value": "Express"}
    data = charts.chart_data(case, spec_of(nid, "bar", x={"col": "origin_dc"}, filter=only, sort="label"))
    groups = grouped([row for row in rows if row["service_level"] == "Express"], lambda row: row["origin_dc"])
    assert labels(data) == sorted(groups) and one(data) == [len(groups[key]) for key in sorted(groups)]
    assert data["n"] == sum(len(found) for found in groups.values())


def test_bands_of_a_number_column(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "bar", x={"col": "weight", "step": 5}, measures=[SUM_COST]))
    groups = grouped(rows, lambda row: math.floor(row["weight"] / 5) * 5)
    order = sorted(groups)
    assert labels(data) == [f"{low:,} to {low + 5:,}" for low in order] and [cat["key"] for cat in data["cats"]] == order
    assert all(near(found, total("freight_cost")(groups[key])) for found, key in zip(one(data), order))


# ---------------------------------------------------------------- stacked, line, area: a split


def test_a_stack_splits_every_bar(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "stacked", x={"col": "origin_dc"}, series={"col": "product_family"}, sort="label"))
    groups = grouped(rows, lambda row: (row["origin_dc"], row["product_family"]))
    sites, families = sorted({key[0] for key in groups}), sorted({key[1] for key in groups})
    assert labels(data) == sites and [series["name"] for series in data["series"]] == families
    for series in data["series"]:
        assert series["values"] == [len(groups.get((site, series["name"]), [])) for site in sites]
    assert data["split_title"] == "product_family"


def test_bars_are_ordered_by_their_whole_value_when_split(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "stacked", x={"col": "origin_dc"}, series={"col": "product_family"}, measures=[SUM_COST]))
    groups = grouped(rows, lambda row: row["origin_dc"])
    assert labels(data) == largest(groups, total("freight_cost"), len(groups))


def test_a_line_by_week_across_new_year_with_more_series_than_colours(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "line", x={"col": "ship_shift", "grain": "week"}, series={"col": "carrier"}, measures=[SUM_COST]))
    weeks = sorted({week(row["ship_shift"]) for row in rows})
    assert date(2025, 12, 29) in weeks and weeks[0].year == 2025 and weeks[-1].year == 2026  # the week New Year falls in is one point
    assert [cat["key"] for cat in data["cats"]] == [day.isoformat() for day in weeks]
    assert labels(data)[weeks.index(date(2025, 12, 29))] == "Dec 29, 2025"
    carriers = grouped(rows, lambda row: row["carrier"])
    kept = sorted(sorted(carriers, key=lambda key: -len(carriers[key]))[: COLOURS - 1])
    assert [series["name"] for series in data["series"]] == [*kept, "Other"] and len(data["series"]) == COLOURS
    cells = grouped(rows, lambda row: (week(row["ship_shift"]), row["carrier"] if row["carrier"] in kept else None))
    for series in data["series"]:
        key = None if series.get("other") else series["name"]
        assert all(near(found, total("freight_cost")(cells.get((day, key), []))) for found, day in zip(series["values"], weeks)), series["name"]
    assert data["series"][-1]["count"] == len(carriers) - len(kept) and data["cut"] == {"x": 0, "series": len(carriers) - len(kept)}
    assert near(math.fsum(value for series in data["series"] for value in series["values"]), total("freight_cost")(rows))

    without = charts.chart_data(case, spec_of(nid, "line", x={"col": "ship_shift", "grain": "week"}, series={"col": "carrier"}, measures=[SUM_COST], other=False))
    shown = sorted(sorted(carriers, key=lambda key: -len(carriers[key]))[:COLOURS])
    assert [series["name"] for series in without["series"]] == shown
    assert without["n"] == sum(len(carriers[key]) for key in shown)


@pytest.mark.parametrize("grain, start, label", [
    ("day", lambda day: day, lambda day: f"{MONTHS[day.month - 1]} {day.day}, {day.year}"),
    ("month", lambda day: day.replace(day=1), lambda day: f"{MONTHS[day.month - 1]} {day.year}"),
    ("quarter", lambda day: date(day.year, 3 * ((day.month - 1) // 3) + 1, 1), lambda day: f"Q{(day.month - 1) // 3 + 1} {day.year}"),
    ("year", lambda day: date(day.year, 1, 1), lambda day: str(day.year)),
])  # fmt: skip
def test_every_grain_of_a_date_across_new_year(book: tuple[Case, str, list[dict]], grain: str, start: Callable, label: Callable) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "area", x={"col": "ship_shift", "grain": grain}, measures=[LATE, MEDIAN_WEIGHT]))
    groups = grouped(rows, lambda row: start(row["ship_shift"]))
    order = sorted(groups)
    assert [cat["key"] for cat in data["cats"]] == [day.isoformat() for day in order] and labels(data) == [label(day) for day in order]
    assert all(near(found, late_rate(groups[day])) for found, day in zip(data["series"][0]["values"], order))
    assert all(near(found, middle("weight")(groups[day])) for found, day in zip(data["series"][1]["values"], order))
    assert [series["format"] for series in data["series"]] == ["percent", "number"]
    assert {day.year for day in order} == {2025, 2026}


def test_the_largest_dates_keep_their_order_and_the_rest_is_other(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "line", x={"col": "ship_shift", "grain": "week"}, top=4))
    groups = grouped(rows, lambda row: week(row["ship_shift"]))
    top = sorted(largest(groups, len, 4))
    assert [cat["key"] for cat in data["cats"]] == [*(day.isoformat() for day in top), None]
    assert one(data) == [*(len(groups[day]) for day in top), len(rows) - sum(len(groups[day]) for day in top)]


# ---------------------------------------------------------------- heat map and table


def test_a_heat_map_is_two_columns_and_a_number(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    cost = {"kind": "agg", "agg": "avg", "col": "freight_cost"}
    data = charts.chart_data(case, spec_of(nid, "heatmap", x={"col": "origin_dc"}, series={"col": "late_flag"}, measures=[cost], sort="label"))
    groups = grouped(rows, lambda row: (row["origin_dc"], row["late_flag"]))
    sites = sorted({key[0] for key in groups})
    assert labels(data) == sites and [series["name"] for series in data["series"]] == ["late", "on time", "(blank)"]
    for series, flag in zip(data["series"], ["late", "on time", None]):
        assert series.get("key", "missing") == flag
        assert all(near(found, average("freight_cost")(groups[site, flag])) for found, site in zip(series["values"], sites))
    with pytest.raises(UserError, match="second column"):
        charts.chart_data(case, spec_of(nid, "heatmap", x={"col": "origin_dc"}))


def test_a_heat_map_has_room_for_more_rows_than_a_split_has_colours(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "heatmap", x={"col": "dest_region"}, series={"col": "carrier"}))
    assert [series["name"] for series in data["series"]] == sorted(grouped(rows, lambda row: row["carrier"]))


def test_a_table_is_the_grid_as_rows(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "table", x={"col": "dest_region"}, measures=[SUM_COST, LATE], top=2))
    groups = grouped(rows, lambda row: row["dest_region"])
    top = largest(groups, total("freight_cost"), 2)
    rest = [row for row in rows if row["dest_region"] not in top]
    assert data["columns"] == ["dest_region", {"name": "Total freight_cost", "format": "number"}, {"name": "Late rate", "format": "percent"}]
    assert [row[0] for row in data["rows"]] == [*top, "Other"] and data["total"] == 3
    for row, found in zip(data["rows"], [*(groups[key] for key in top), rest]):
        assert near(row[1], total("freight_cost")(found)) and near(row[2], late_rate(found))


def test_one_number_format_for_every_number(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, _ = book
    data = charts.chart_data(case, spec_of(nid, "bar", x={"col": "carrier"}, measures=[SUM_COST, LATE], format="currency"))
    assert [series["format"] for series in data["series"]] == ["currency", "currency"] and data["format"] == "currency"


# ---------------------------------------------------------------- scatter, histogram, box


def test_a_scatter_shows_rows_of_the_table(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    spec = spec_of(nid, "scatter", x={"col": "weight"}, y={"col": "freight_cost"})
    data = charts.chart_data(case, spec)
    assert data["total"] == len(filled(rows, "freight_cost")) < len(rows) and data["sampled"] is True and len(data["points"]) == 2000 and data["series"] == []
    have = Counter((row["weight"], row["freight_cost"]) for row in rows)
    drawn = Counter((x, y) for x, y, _ in data["points"])
    assert all(have[pair] >= times for pair, times in drawn.items())
    assert charts.chart_data(case, spec)["points"] == data["points"]  # the same rows every time
    assert (data["x_label"], data["y_label"]) == ("weight", "freight_cost")


def test_a_small_scatter_is_every_row_coloured_by_its_split(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    only = {"col": "carrier", "op": "=", "value": "Local Courier Co"}
    data = charts.chart_data(case, spec_of(nid, "scatter", x={"col": "units"}, y={"col": "days_late"}, series={"col": "service_level"}, filter=only))
    found = [row for row in rows if row["carrier"] == "Local Courier Co" and row["days_late"] is not None]
    names = [series["name"] for series in data["series"]]
    assert names == sorted({row["service_level"] for row in found}) and data["sampled"] is False and data["total"] == len(found)
    assert Counter((x, y, names[s]) for x, y, s in data["points"]) == Counter((row["units"], row["days_late"], row["service_level"]) for row in found)


def test_a_scatter_split_by_more_values_than_colours(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "scatter", x={"col": "weight"}, y={"col": "freight_cost"}, series={"col": "carrier"}))
    carriers = grouped(rows, lambda row: row["carrier"])
    kept = sorted(sorted(carriers, key=lambda key: -len(carriers[key]))[: COLOURS - 1])
    assert [series["name"] for series in data["series"]] == [*kept, "Other"]
    pairs = {name: Counter((row["weight"], row["freight_cost"]) for row in found) for name, found in carriers.items()}
    for x, y, s in data["points"]:
        owners = [name for name, have in pairs.items() if have[x, y]]
        assert any((name in kept and kept.index(name) == s) or (name not in kept and s == len(kept)) for name in owners)


def reference_bars(values: list[float], asked: int) -> list[tuple[float, float, int]]:
    low, high = min(values), max(values)
    raw = (high - low) / asked
    size = 10.0 ** math.floor(math.log10(raw))
    step = next(times * size for times in (1.0, 2.0, 5.0, 10.0) if raw <= times * size * (1 + 1e-12))
    start = math.floor(low / step) * step
    counted = Counter(math.floor((value - start) / step) for value in values)
    return [(start + i * step, start + (i + 1) * step, counted.get(i, 0)) for i in range(max(counted) + 1)]


@pytest.mark.parametrize("column, asked", [("weight", 20), ("freight_cost", 12), ("days_late", 20), ("units", 5)])
def test_a_histogram_counts_the_values_between_round_edges(book: tuple[Case, str, list[dict]], column: str, asked: int) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "hist", x={"col": column}, bins=asked))
    values = [float(value) for value in filled(rows, column)]
    assert [(bar["lo"], bar["hi"], bar["n"]) for bar in data["bins"]] == reference_bars(values, asked)
    assert sum(bar["n"] for bar in data["bins"]) == len(values) == data["n"] and data["blank"] == len(rows) - len(values)
    assert all(sum(1 for value in values if bar["lo"] <= value < bar["hi"]) == bar["n"] for bar in data["bins"])
    assert asked / 2.5 <= len(data["bins"]) <= asked + 2


def test_a_histogram_of_one_value_and_of_nothing(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    same = charts.chart_data(case, spec_of(nid, "hist", x={"col": "units"}, filter={"col": "units", "op": "=", "value": 40}))
    assert same["bins"] == [{"lo": 40.0, "hi": 41.0, "n": sum(1 for row in rows if row["units"] == 40)}]
    none = charts.chart_data(case, spec_of(nid, "hist", x={"col": "units"}, filter={"col": "units", "op": ">", "value": 10**6}))
    assert none["bins"] == [] and none["n"] == 0


def test_a_box_is_five_numbers_per_category(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "box", x={"col": "carrier"}, y={"col": "days_late"}, top=4))
    groups = {key: filled(found, "days_late") for key, found in grouped(rows, lambda row: row["carrier"]).items()}
    top = sorted(groups, key=lambda key: (-statistics.median(groups[key]), -len(groups[key])))[:4]
    rest = [value for key, found in groups.items() if key not in top for value in found]
    assert labels(data) == [*top, "Other"] and data["y_label"] == "days_late"
    for box, values in zip(data["boxes"], [*(groups[key] for key in top), rest]):
        expected = (min(values), quantile(values, 0.25), statistics.median(values), quantile(values, 0.75), max(values))
        assert all(near(box[name], value) for name, value in zip(("min", "q1", "median", "q3", "max"), expected))
        assert box["n"] == len(values)  # the rows that are not delivered yet have no days to count


def test_a_box_of_the_whole_column(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, spec_of(nid, "box", y={"col": "freight_cost"}))
    values = filled(rows, "freight_cost")
    assert labels(data) == ["freight_cost"] and data["boxes"][0]["n"] == len(values)
    assert near(data["boxes"][0]["q1"], quantile(values, 0.25)) and near(data["boxes"][0]["q3"], quantile(values, 0.75))


# ---------------------------------------------------------------- what is refused, and what stays as it was


@pytest.mark.parametrize("change, message", [
    ({"type": "waterfall"}, "is not a kind of chart"),
    ({"sort": "none"}, "is not a way to sort"),
    ({"format": "auto"}, "is not a number format"),
    ({"top": 0}, "whole number from 1"),
    ({"x": None}, "Pick a column"),
    ({"x": {"col": "nope"}}, "nope"),
    ({"x": {"col": "carrier", "step": 5}}, "not a number"),
    ({"x": {"col": "weight", "step": 0}}, "above 0"),
    ({"series": {"col": "origin_dc"}, "measures": [SUM_COST, LATE]}, "one number"),
    ({"measures": [SUM_COST] * 7}, "at most 6"),
    ({"measures": [{"kind": "agg", "agg": "sum", "col": "carrier"}]}, "not a number"),
    ({"x": {"col": "ship_date", "grain": "day"}, "type": "line", "filter": 3}, "filter"),
])  # fmt: skip
def test_what_cannot_be_drawn_says_why(book: tuple[Case, str, list[dict]], change: dict, message: str) -> None:
    case, nid, _ = book
    with pytest.raises(UserError, match=message):
        charts.chart_data(case, {**spec_of(nid, "bar", x={"col": "carrier"}), **change})


def test_too_many_points_along_a_banded_axis(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, _ = book
    with pytest.raises(UserError, match=r"more than 400 points \(AUGER_CHART_BUCKETS\) can draw"):
        charts.chart_data(case, spec_of(nid, "line", x={"col": "weight", "step": 0.01}))
    assert len(charts.chart_data(case, spec_of(nid, "line", x={"col": "weight", "step": 0.01}, top=5, other=False))["cats"]) == 5


def test_a_chart_that_is_not_built_by_hand_is_untouched(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, rows = book
    data = charts.chart_data(case, {"node": nid, "type": "bar", "x": {"col": "origin_dc"}})
    assert "cats" not in data and "plain" not in data and sum(row["n"] for row in data["rows"]) == len(rows)
    with pytest.raises(UserError, match='"pie" is not a kind of chart'):
        charts.chart_data(case, {"node": nid, "type": "pie", "x": {"col": "origin_dc"}})


def test_the_fingerprint_follows_the_numbers(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, _ = book
    spec = spec_of(nid, "bar", x={"col": "carrier"})
    first = charts.chart_data(case, spec)
    assert charts.chart_data(case, {**spec, "title": "Another title"})["fingerprint"] == first["fingerprint"]
    assert charts.chart_data(case, {**spec, "top": 2})["fingerprint"] != first["fingerprint"]


# ---------------------------------------------------------------- pins: nothing is written about the chart


def test_a_pin_keeps_the_typed_title_and_says_nothing_else(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, _ = book
    spec = spec_of(nid, "bar", x={"col": "carrier"}, measures=[SUM_COST], title="Cost by carrier", horizontal=True, values=True, zero=True)
    made = charts.pin(case, {"chart": spec, "slide": "tray"})
    chart = made["chart"]
    assert chart["headline"] == "Cost by carrier" and chart["facts"] == [] and chart["source"] == "shipments" and made["slide"] is None
    assert {key: chart[key] for key in spec} == spec
    told = charts.status(case)["charts"][chart["id"]]
    assert told["status"] == "ok" and told["now"] == [] and told["headline"] == "Cost by carrier" and told["redrawn"] is False


def test_replacing_a_pin_keeps_its_id_and_its_slide(book: tuple[Case, str, list[dict]]) -> None:
    case, nid, _ = book
    first = charts.pin(case, {"chart": spec_of(nid, "bar", x={"col": "origin_dc"}, title="Rows by site"), "slide": "new:custom"})
    chart_id, slide_id = first["chart"]["id"], first["slide"]
    before = len(case.get_doc("charts")["charts"])
    again = charts.pin(case, {"chart": spec_of(nid, "pie", x={"col": "dest_region"}, title="Rows by region"), "replace": chart_id})
    assert again["chart"]["id"] == chart_id and again["chart"]["type"] == "pie" and again["chart"]["headline"] == "Rows by region"
    assert again["chart"]["pinned_at"] == first["chart"]["pinned_at"] and "horizontal" not in again["chart"]
    assert len(case.get_doc("charts")["charts"]) == before
    slide = next(slide for slide in case.get_doc("deck")["slides"] if slide["id"] == slide_id)
    assert slide["charts"] == [chart_id] and slide["title"] == "Rows by region"
    with pytest.raises(NotFound):
        charts.pin(case, {"chart": spec_of(nid, "bar", x={"col": "origin_dc"}), "replace": "ch999"})
    assert len(case.get_doc("charts")["charts"]) == before


def test_the_route_answers_a_plain_spec(client: TestClient) -> None:
    case = cases.create("Route")
    nid = add_table(case, "t", ["kind", "amount"], [["a", "1"], ["b", "2"], ["a", "4"], ["", "8"]], types={"amount": "int"})
    amount = {"kind": "agg", "agg": "sum", "col": "amount"}
    answer = client.post(f"/api/cases/{case.id}/charts/data", json={"spec": spec_of(nid, "bar", x={"col": "kind"}, measures=[amount], sort="label")})
    assert answer.status_code == 200
    data = answer.json()
    assert [cat["label"] for cat in data["cats"]] == ["a", "b", "(blank)"] and data["series"][0]["values"] == [5, 2, 8]
    refused = client.post(f"/api/cases/{case.id}/charts/data", json={"spec": spec_of(nid, "donut", x={"col": "kind"})})
    assert refused.status_code == 400 and "donut" in refused.text
