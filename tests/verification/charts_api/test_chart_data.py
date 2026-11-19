"""`charts.chart_data`: every chart type against numbers worked out row by row (SPEC 9)."""

from __future__ import annotations

import statistics
from datetime import timedelta

import pytest

from app import charts
from app.case import Case
from app.errors import UserError
from tests.helpers import add_table
from tests.verification.charts_api.test_kit import (
    CHANNEL,
    COST,
    FIRST_DAY,
    LATE,
    REGION,
    REGIONS,
    ROWS,
    SPLIT,
    SPLIT_DAY,
    TABLE,
    TOTAL_COST,
    book,  # noqa: F401 - fixture
    grouped,
    late_rate,
    median_cost,
    near,
    total_cost,
    week,
)

Book = tuple[Case, str, list[dict]]


def draw(book: Book, **spec: object) -> dict:  # noqa: F811
    case, nid, _ = book
    return charts.chart_data(case, {"node": nid, **spec})


def rate_row(found: dict, rows: list[dict]) -> bool:
    late = sum(1 for row in rows if row["late"] is True)
    return found["n"] == len(rows) and found["num"] == late and found["den"] == len(rows) and near(found["value"], late / len(rows))


# ---------------------------------------------------------------- bar and column


def test_bar_ranks_every_segment_and_gives_the_overall(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="bar", measure=LATE, x={"col": REGION}, reference={"kind": "overall"})
    by_region = grouped(rows, lambda row: row[REGION])
    assert len(data["rows"]) == len(by_region) and data["other"] is None and data["segments"] == 8
    values = [found["value"] for found in data["rows"]]
    assert values == sorted(values, reverse=True)
    for found in data["rows"]:
        assert rate_row(found, by_region[found["key"]])
    blank = next(found for found in data["rows"] if found["key"] is None)
    assert blank["label"] == "(blank)"
    assert rate_row(data["overall"], rows)
    assert data["format"] == "percent" and data["measure"] == "Late rate"
    assert data["reference"] == {"value": data["overall"]["value"], "label": "Overall"}
    assert data["source"] == f"{TABLE}, 3,000 rows, Jan 5 - Apr 4 2026"


def test_bar_folds_the_tail_into_other_exactly(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="bar", measure=LATE, x={"col": "product"}, top=5)
    by_product = grouped(rows, lambda row: row["product"])
    ranked = sorted(by_product, key=lambda key: (-late_rate(by_product[key]), -len(by_product[key]), key))
    assert [found["key"] for found in data["rows"]] == ranked[:5]
    rest = [row for row in rows if row["product"] not in ranked[:5]]
    other = data["other"]
    assert rate_row(other, rest)
    assert other["label"] == f"Other ({len(by_product) - 5})" and other["count"] == len(by_product) - 5
    assert other["filter"] == {"col": "product", "op": "not_in", "value": ranked[:5]}
    assert sum(found["n"] for found in data["rows"]) + other["n"] == len(rows)


def test_other_of_a_median_is_the_median_of_the_other_rows(book: Book) -> None:  # noqa: F811
    rows = book[2]
    measure = {"kind": "agg", "agg": "median", "col": COST}
    data = draw(book, type="bar", measure=measure, x={"col": "product"}, top=3, sort="value_asc")
    by_product = grouped(rows, lambda row: row["product"])
    shown = [found["key"] for found in data["rows"]]
    values = [found["value"] for found in data["rows"]]
    assert values == sorted(values) and len(shown) == 3
    for found in data["rows"]:
        assert near(found["value"], median_cost(by_product[found["key"]])) and found["num"] is None
    assert near(data["other"]["value"], median_cost([row for row in rows if row["product"] not in shown]))
    assert near(data["overall"]["value"], median_cost(rows)) and data["format"] == "number"


def test_a_highlighted_segment_is_never_folded_away(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="bar", measure=ROWS, x={"col": "product"}, top=4, highlight=["P31"])
    by_product = grouped(rows, lambda row: row["product"])
    keys = [found["key"] for found in data["rows"]]
    assert "P31" in keys and len(keys) == 4
    assert data["rows"][-1]["key"] == "P31" and data["rows"][-1]["value"] == len(by_product["P31"])
    assert data["other"]["value"] == len(rows) - sum(found["value"] for found in data["rows"])
    assert "P31" in data["other"]["filter"]["value"]


def test_label_order_keeps_the_largest_segments(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="bar", measure=TOTAL_COST, x={"col": "product"}, top=6, sort="label")
    by_product = grouped(rows, lambda row: row["product"])
    largest = sorted(by_product, key=lambda key: (-len(by_product[key]), key))[:6]
    assert [found["key"] for found in data["rows"]] == sorted(largest)
    for found in data["rows"]:
        assert near(found["value"], total_cost(by_product[found["key"]]))
    assert near(data["other"]["value"], total_cost([row for row in rows if row["product"] not in largest]))
    assert near(data["overall"]["value"], total_cost(rows))


def test_column_by_week_keeps_time_order_under_a_filter(book: Book) -> None:  # noqa: F811
    rows = [row for row in book[2] if row[CHANNEL] == "web"]
    web = {"col": CHANNEL, "op": "=", "value": "web"}
    data = draw(book, type="column", measure=LATE, x={"col": "day", "grain": "week"}, filter=web, top=3, sort="value_desc")
    by_week = grouped(rows, week)
    assert [found["key"] for found in data["rows"]] == sorted(by_week)  # every week, whatever top and sort say
    assert data["rows"][0]["label"] == "Jan 5, 2026" and data["other"] is None
    for found in data["rows"]:
        assert rate_row(found, by_week[found["key"]])
    assert rate_row(data["overall"], rows)
    assert data["source"] == f"{TABLE}, {len(rows):,} rows, Jan 5 - Apr 4 2026"


def test_column_by_ranges_is_in_range_order(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="column", measure=ROWS, x={"col": "units", "bins": [10, 20, 30]})
    assert [found["key"] for found in data["rows"]] == ["< 10", "10 to 20", "20 to 30", ">= 30"]
    counted = [sum(1 for row in rows if low <= row["units"] < high) for low, high in ((0, 10), (10, 20), (20, 30), (30, 99))]
    assert [found["value"] for found in data["rows"]] == counted


# ---------------------------------------------------------------- line and stacked


def test_line_without_series_is_the_measure_per_period(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="line", measure=LATE, x={"col": "day", "grain": "week"})
    by_week = grouped(rows, week)
    assert data["x"] == sorted(by_week) and len(data["series"]) == 1
    line = data["series"][0]
    assert line["name"] == "Late rate" and line["n"] == [len(by_week[key]) for key in data["x"]]
    assert all(near(value, late_rate(by_week[key])) for key, value in zip(data["x"], line["values"]))
    assert rate_row(data["overall"], rows)


def test_line_keeps_five_series_and_folds_the_others_exactly(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="line", measure=LATE, x={"col": "day", "grain": "month"}, series={"col": REGION})
    by_region = grouped(rows, lambda row: row[REGION])
    largest = sorted(by_region, key=lambda key: -len(by_region[key]))[:5]
    assert [line["key"] for line in data["series"][:-1]] == largest
    other = data["series"][-1]
    assert len(data["series"]) == charts.MAX_LINES and other["other"] is True and other["name"] == "Other" and other["count"] == 3
    months = sorted({row["day"].replace(day=1).isoformat() for row in rows})
    assert data["x"] == months
    for line in data["series"]:
        mine = [row for row in rows if (row[REGION] not in largest if line.get("other") else row[REGION] == line["key"])]
        by_month = grouped(mine, lambda row: row["day"].replace(day=1).isoformat())
        assert line["n"] == [len(by_month.get(month, [])) for month in months]
        assert all(near(value, late_rate(by_month.get(month, []))) for month, value in zip(months, line["values"]))


def test_stacked_parts_add_up_to_the_total_of_every_bar(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="stacked", measure=TOTAL_COST, x={"col": CHANNEL}, series={"col": "product"}, sort="label")
    by_channel = grouped(rows, lambda row: row[CHANNEL])
    assert data["x"] == sorted(by_channel)
    assert len(data["series"]) == charts.MAX_STACK and data["series"][-1]["other"] is True
    for i, channel in enumerate(data["x"]):
        assert near(sum(line["values"][i] for line in data["series"]), total_cost(by_channel[channel]))
        assert sum(line["n"][i] for line in data["series"]) == len(by_channel[channel])
    first = data["series"][0]
    mine = grouped([row for row in rows if row["product"] == first["key"]], lambda row: row[CHANNEL])
    assert all(near(value, total_cost(mine.get(channel, []))) for channel, value in zip(data["x"], first["values"]))


def test_a_highlighted_series_takes_a_line(book: Book) -> None:  # noqa: F811
    data = draw(book, type="line", measure=ROWS, x={"col": "day", "grain": "month"}, series={"col": REGION}, highlight=["tiny"])
    rows = book[2]
    tiny = next(line for line in data["series"] if line["key"] == "tiny")
    assert sum(tiny["values"]) == sum(1 for row in rows if row[REGION] == "tiny")
    assert len(data["series"]) == charts.MAX_LINES
    assert sum(sum(line["values"]) for line in data["series"]) == len(rows)


def test_stacked_needs_a_series(book: Book) -> None:  # noqa: F811
    with pytest.raises(UserError, match="needs a second column"):
        draw(book, type="stacked", measure=ROWS, x={"col": CHANNEL})


# ---------------------------------------------------------------- heatmap


def test_heatmap_cells_are_the_measure_of_each_pair(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="heatmap", measure=LATE, x={"col": CHANNEL}, series={"col": REGION})
    pairs = grouped(rows, lambda row: (row[CHANNEL], row[REGION]))
    assert len(data["cells"]) == len(pairs) and data["cut"] == {"x": 0, "y": 0}
    assert set(data["x"]) == {"web", "store", "phone"} and set(data["y"]) == {*REGIONS, None}
    for x, y, value, n in data["cells"]:
        assert n == len(pairs[x, y]) and near(value, late_rate(pairs[x, y]))
    assert rate_row(data["overall"], rows)


def test_heatmap_keeps_the_largest_segments_of_a_long_column(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="heatmap", measure=ROWS, x={"col": "product"}, series={"col": CHANNEL}, top=6)
    by_product = grouped(rows, lambda row: row["product"])
    largest = sorted(by_product, key=lambda key: (-len(by_product[key]), key))[:6]
    assert data["x"] == largest and data["cut"] == {"x": len(by_product) - 6, "y": 0}
    assert sum(cell[2] for cell in data["cells"]) == sum(len(by_product[key]) for key in largest)


# ---------------------------------------------------------------- comparisons


def sides(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    return [row for row in rows if row["day"] < SPLIT_DAY], [row for row in rows if row["day"] >= SPLIT_DAY]


def test_waterfall_of_a_total_adds_up_from_start_to_end(book: Book) -> None:  # noqa: F811
    rows = [row for row in book[2] if row[COST] is not None]
    data = draw(book, type="waterfall", measure=TOTAL_COST, x={"col": REGION}, compare=SPLIT, top=4)
    before, after = sides(rows)
    assert data["per"] is None  # both sides are 45 days long
    assert near(data["start"]["value"], total_cost(before)) and near(data["end"]["value"], total_cost(after))
    assert data["start"]["label"] == "before Feb 19, 2026" and data["end"]["label"] == "since Feb 19, 2026"
    assert near(data["start"]["value"] + sum(step["delta"] for step in data["steps"]), data["end"]["value"])
    a, b = grouped(before, lambda row: row[REGION]), grouped(after, lambda row: row[REGION])
    moves = {key: total_cost(b.get(key, [])) - total_cost(a.get(key, [])) for key in set(a) | set(b)}
    ranked = sorted(moves, key=lambda key: -abs(moves[key]))
    assert [step["key"] for step in data["steps"][:4]] == ranked[:4]
    assert all(near(step["delta"], moves[step["key"]]) for step in data["steps"][:4])
    others = data["steps"][4]
    assert others["label"] == "All others" and others["other"] is True and "key" not in others and others["count"] == 4
    assert near(others["delta"], sum(moves[key] for key in ranked[4:]))
    assert others["filter"] == {"col": REGION, "op": "not_in", "value": ranked[:4]}


def test_bridge_splits_the_change_of_a_rate_exactly(book: Book) -> None:  # noqa: F811
    rows = [row for row in book[2] if row["late"] is not None]  # Explore leaves out rows it cannot judge
    data = draw(book, type="bridge", measure=LATE, x={"col": REGION}, compare=SPLIT, filter={"col": "late", "op": "not_blank"})
    before, after = sides(rows)
    assert near(data["start"]["value"], late_rate(before)) and near(data["end"]["value"], late_rate(after))
    assert near(data["mix"] + data["rate"], data["end"]["value"] - data["start"]["value"])
    a, b = grouped(before, lambda row: row[REGION]), grouped(after, lambda row: row[REGION])
    like_for_like = mix = 0.0
    middle = (late_rate(before) + late_rate(after)) / 2
    for key in set(a) | set(b):
        share_a, share_b = len(a.get(key, [])) / len(before), len(b.get(key, [])) / len(after)
        rate_a, rate_b = late_rate(a.get(key, [])), late_rate(b.get(key, []))
        if rate_a is None or rate_b is None:
            continue
        like_for_like += (share_a + share_b) / 2 * (rate_b - rate_a)
        mix += (share_b - share_a) * ((rate_a + rate_b) / 2 - middle)
    assert near(data["rate"], like_for_like) and near(data["mix"], mix)
    north = next(part for part in data["by_segment"] if part["key"] == "north")
    assert data["by_segment"][0] is north and north["rate"] > 0.03  # the planted step is north's own


def test_bridge_of_a_total_puts_volume_with_where_it_goes(book: Book) -> None:  # noqa: F811
    """Explore pins a bridge for totals too; the renderer draws two bars, so the volume goes with the mix."""
    rows = [row for row in book[2] if row[COST] is not None]
    data = draw(book, type="bridge", measure=TOTAL_COST, x={"col": REGION}, compare=SPLIT)
    before, after = sides(rows)
    assert near(data["start"]["value"], total_cost(before)) and near(data["end"]["value"], total_cost(after))
    assert data["mix"]["label"] == "How much volume, and where it goes" and data["rate"]["label"] == "The same segments performing differently"
    assert near(data["start"]["value"] + data["mix"]["delta"] + data["rate"]["delta"], data["end"]["value"])
    middle = (total_cost(before) / len(before) + total_cost(after) / len(after)) / 2
    assert near(data["volume"], middle * (len(after) - len(before))) and data["by_segment"] == []
    assert abs(data["volume"]) <= abs(data["mix"]["delta"]) + abs(data["rate"]["delta"]) + abs(data["end"]["value"] - data["start"]["value"])


def test_dumbbell_gives_both_sides_of_every_segment(book: Book) -> None:  # noqa: F811
    rows = [row for row in book[2] if row["late"] is not None]
    data = draw(book, type="dumbbell", measure=LATE, x={"col": REGION}, compare=SPLIT, filter={"col": "late", "op": "not_blank"})
    before, after = sides(rows)
    a, b = grouped(before, lambda row: row[REGION]), grouped(after, lambda row: row[REGION])
    assert {found["key"] for found in data["rows"]} == set(a) | set(b) and data["cut"] == 0
    for found in data["rows"]:
        assert found["n_a"] == len(a.get(found["key"], [])) and found["n_b"] == len(b.get(found["key"], []))
        assert near(found["a"], late_rate(a.get(found["key"], []))) and near(found["b"], late_rate(b.get(found["key"], [])))
    assert data["rows"][0]["key"] in ("north", "tiny")  # the largest move first
    assert (data["a_label"], data["b_label"]) == ("before Feb 19, 2026", "since Feb 19, 2026")


def test_a_comparison_chart_without_a_comparison_says_so(book: Book) -> None:  # noqa: F811
    with pytest.raises(UserError, match="none is set"):
        draw(book, type="waterfall", measure=ROWS, x={"col": REGION})


# ---------------------------------------------------------------- hist, scatter, table, number


def test_hist_bars_hold_every_filled_row_once(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="hist", x={"col": COST})
    costs = [row[COST] for row in rows if row[COST] is not None]
    assert data["n"] == len(costs) and data["blank"] == len(rows) - len(costs) and len(data["bins"]) <= 12
    for bar in data["bins"]:
        assert bar["n"] == sum(1 for cost in costs if bar["lo"] <= cost < bar["hi"])
    assert sum(bar["n"] for bar in data["bins"]) == len(costs)
    assert near(data["median"], statistics.median(costs)) and near(data["mean"], statistics.fmean(costs))
    assert data["format"] == "number" and "overall" not in data


def test_hist_of_a_text_column_is_refused(book: Book) -> None:  # noqa: F811
    with pytest.raises(UserError, match='"product" is not a number'):
        draw(book, type="hist", x={"col": "product"})


def test_scatter_of_rows_is_the_same_2000_rows_every_time(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="scatter", x={"col": "units"}, y={"col": COST})
    pairs = [(row["units"], row[COST]) for row in rows if row[COST] is not None]
    assert data["total"] == len(pairs) and data["sampled"] is True and len(data["points"]) == charts.MAX_POINTS
    assert (data["x_label"], data["y_label"]) == ("units", COST)
    left = list(pairs)
    for x, y, label in data["points"]:
        left.remove((x, y))  # every dot is a row, and no row is drawn twice
        assert label is None
    again = draw(book, type="scatter", x={"col": "units"}, y={"col": COST})
    assert again["points"] == data["points"] and again["fingerprint"] == data["fingerprint"]
    web = draw(book, type="scatter", x={"col": "units"}, y={"col": COST}, filter={"col": CHANNEL, "op": "=", "value": "web"})
    assert web["total"] == sum(1 for row in rows if row[COST] is not None and row[CHANNEL] == "web") == len(web["points"])
    assert web["sampled"] is False


def test_scatter_of_segments_is_one_dot_per_segment(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="scatter", measure=LATE, series={"col": "product"})
    by_product = grouped(rows, lambda row: row["product"])
    assert len(data["points"]) == len(by_product) == data["total"] and data["sampled"] is False
    for x, y, label, key in data["points"]:
        assert x == len(by_product[key]) and near(y, late_rate(by_product[key])) and label == key
    assert (data["x_label"], data["y_label"], data["format"]) == ("Rows", "Late rate", "percent")
    averaged = draw(book, type="scatter", measure=LATE, series={"col": CHANNEL}, x={"col": "units"})
    by_channel = grouped(rows, lambda row: row[CHANNEL])
    for x, _, _, key in averaged["points"]:
        assert near(x, statistics.fmean(row["units"] for row in by_channel[key]))
    assert averaged["x_label"] == "Average units"


def test_table_of_segments_has_at_most_twelve_rows(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="table", x=[{"col": "product"}, {"col": CHANNEL}], measure=ROWS, measures=[LATE, TOTAL_COST], top=40)
    pairs = grouped(rows, lambda row: (row["product"], row[CHANNEL]))
    assert data["columns"] == ["product", CHANNEL, {"name": "Rows", "format": "number"}, {"name": "Late rate", "format": "percent"},
                               {"name": f"Total {COST}", "format": "number"}]  # fmt: skip
    assert len(data["rows"]) == charts.TABLE_ROWS and data["total"] == len(pairs)
    counts = [found[2] for found in data["rows"]]
    assert counts == sorted(counts, reverse=True) and counts[0] == max(len(found) for found in pairs.values())
    for product, channel, n, rate, cost in data["rows"]:
        mine = pairs[product, channel]
        assert n == len(mine) and near(rate, late_rate(mine)) and near(cost, total_cost(mine))


def test_table_of_rows_shows_them_as_written(book: Book) -> None:  # noqa: F811
    rows = book[2]
    data = draw(book, type="table", columns=["id", REGION, "units", COST, "day"], top=5, filter={"col": "units", "op": ">", "value": 30})
    mine = [row for row in rows if row["units"] > 30]
    assert data["columns"] == ["id", REGION, "units", COST, "day"] and data["total"] == len(mine)
    expected = [[row["id"], row[REGION], str(row["units"]), row[COST], row["day"].isoformat()] for row in mine[:5]]
    assert data["rows"] == expected


def test_number_tiles_and_their_change(book: Book) -> None:  # noqa: F811
    rows = book[2]
    plain = draw(book, type="number", measure=LATE, measures=[ROWS, TOTAL_COST])
    assert [item["label"] for item in plain["items"]] == ["Late rate", "Rows", f"Total {COST}"]
    assert [item["format"] for item in plain["items"]] == ["percent", "number", "number"]
    assert near(plain["items"][0]["value"], late_rate(rows)) and plain["items"][1]["value"] == len(rows)
    assert near(plain["items"][2]["value"], total_cost(rows)) and "delta" not in plain["items"][0]
    before, after = sides(rows)
    moved = draw(book, type="number", measure=LATE, measures=[ROWS], compare=SPLIT)
    rate, count = moved["items"]
    assert near(rate["value"], late_rate(after)) and near(rate["delta"]["value"], late_rate(after) - late_rate(before))
    assert rate["delta"]["label"] == "against before Feb 19, 2026" and rate["delta"]["good"] == "down"
    assert count["value"] == len(after) and count["delta"] == {"value": len(after) - len(before), "label": "against before Feb 19, 2026", "good": "up"}
    assert (moved["a_label"], moved["b_label"]) == ("before Feb 19, 2026", "since Feb 19, 2026")


# ---------------------------------------------------------------- what cannot be drawn


@pytest.mark.parametrize(
    "spec, says",
    [
        ({"type": "pie"}, '"pie" is not a kind of chart'),
        ({"type": "bar", "x": {"col": "nope"}}, '"nope"'),
        ({"type": "bar"}, "Pick a column to break the number down by"),
        ({"type": "bar", "x": {"col": REGION}, "sort": "random"}, '"random" is not a way to sort'),
        ({"type": "bar", "x": {"col": REGION}, "top": 0}, "whole number from 1"),
        ({"type": "bar", "x": {"col": REGION}, "measure": {"kind": "agg", "agg": "sum", "col": "product"}}, '"product" is not a number'),
        ({"type": "column", "x": {"col": REGION, "grain": "week"}}, "is not a date"),
        ({"type": "scatter", "x": {"col": "units"}, "y": {"col": "product"}}, '"product" is not a number'),
        ({"type": "table", "columns": ["id", "gone"]}, '"gone"'),
        ({"type": "number", "measures": [ROWS] * 5}, "at most 4"),
        ({"type": "bar", "x": {"col": REGION}, "filter": {"col": "units", "op": ">", "value": "many"}}, "units"),
    ],
)
def test_what_cannot_be_drawn_is_said_in_plain_words(book: Book, spec: dict, says: str) -> None:  # noqa: F811
    with pytest.raises(UserError) as told:
        draw(book, **spec)
    assert says in told.value.sentence()
    banned = ("null", "NULL", "tuple", "cardinality", "predicate", "outlier", "regex")
    assert not any(word in told.value.sentence() for word in banned)


def test_a_table_that_is_gone_is_said(book: Book) -> None:  # noqa: F811
    with pytest.raises(UserError, match="no longer exists"):
        charts.chart_data(book[0], {"node": "n99", "type": "bar", "x": {"col": REGION}})


def test_too_many_points_ask_for_a_coarser_grain(case: Case) -> None:
    days = [[(FIRST_DAY + timedelta(days=i)).isoformat()] for i in range(charts.MAX_BUCKETS + 5)]
    nid = add_table(case, "calendar", ["day"], days, types={"day": "date"})
    with pytest.raises(UserError, match=r"405 points, more than 400 points \(AUGER_CHART_BUCKETS\) can draw") as told:
        charts.chart_data(case, {"node": nid, "type": "line", "x": {"col": "day", "grain": "day"}})
    assert "week or month" in told.value.hint
    monthly = charts.chart_data(case, {"node": nid, "type": "column", "x": {"col": "day", "grain": "month"}})
    assert sum(found["value"] for found in monthly["rows"]) == len(days)


# ---------------------------------------------------------------- empty and tiny tables


@pytest.mark.parametrize("kind", ["bar", "column", "line", "stacked", "heatmap", "hist", "scatter", "table", "number"])
def test_no_rows_draw_nothing_and_raise_nothing(book: Book, kind: str) -> None:  # noqa: F811
    nothing = {"col": "units", "op": ">", "value": 1000}
    data = draw(book, type=kind, measure=LATE, x={"col": "units"} if kind in ("hist", "scatter") else {"col": REGION},
                series={"col": CHANNEL} if kind in ("stacked", "heatmap") else None, y={"col": COST}, filter=nothing)  # fmt: skip
    assert data["source"] == f"{TABLE}, 0 rows"
    empty = {"bar": "rows", "column": "rows", "line": "series", "stacked": "series", "heatmap": "cells", "hist": "bins",
             "scatter": "points", "table": "rows"}  # fmt: skip
    if kind == "number":
        assert data["items"] == [{"label": "Late rate", "value": None, "format": "percent"}]
    else:
        assert data[empty[kind]] == [] and data.get("overall") is None


def test_one_row_draws(case: Case) -> None:
    nid = add_table(case, "one", ["who", "amount", "day"], [["a", "5", "2026-03-09"]], types={"amount": "int", "day": "date"})
    measure = {"kind": "agg", "agg": "sum", "col": "amount"}
    bar = charts.chart_data(case, {"node": nid, "type": "bar", "measure": measure, "x": {"col": "who"}})
    assert bar["rows"] == [{"key": "a", "label": "a", "value": 5, "n": 1, "num": None, "den": None}]
    assert bar["source"] == "one, 1 row, Mar 9 2026"
    hist = charts.chart_data(case, {"node": nid, "type": "hist", "x": {"col": "amount"}})
    assert sum(bar["n"] for bar in hist["bins"]) == 1 and hist["median"] == 5
    line = charts.chart_data(case, {"node": nid, "type": "line", "measure": measure, "x": {"col": "day", "grain": "week"}})
    assert line["x"] == ["2026-03-09"] and line["series"][0]["values"] == [5]
