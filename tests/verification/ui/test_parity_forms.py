"""The forms of the newer options, each driven once by clicking on the sample case (shipments, lanes, dc_daily):
join pairs with an operator and "closest earlier", every combination, one match per row and a name prefix;
the numbers of a summary (percent below, weighted average, "only where", for every column, subtotals, empty
groups); a stack that keeps the shared columns; a replacement from a table; a list of dates; a blank table
and rows typed into it; columns picked by type; several sort keys; if / else with several cases (and an
older step opened in the form); more columns in one formula; JSON and Parquet files and values pulled out
of JSON; "Split in two" on a filter board; several marks of a chart kept together; a pivot table with only
some values across.

Every expected number is worked out here in plain Python from the table as the app exports it (csv module),
never by the SQL under test.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import time
import urllib.request
from datetime import date, timedelta
from pathlib import Path

import pytest

from app import setting_names  # AUGER_SHOTS (or its old name)
from tests.verification.ui import code_box
from tests.verification.ui.chips import save_as_step

UNDO = "ControlOrMeta+z"
SHOTS = setting_names.get("SHOTS")   # a folder: the forms are also saved as pictures there


@pytest.fixture
def case_id(app):
    return app.sample_case()


def until(check, timeout: float = 15.0, every: float = 0.05):
    end = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError("still not true after %.0f s" % timeout)
        time.sleep(every)


def export(app, case_id: str, table: str) -> list[dict]:
    """A table as the app exports it, read with the csv module."""
    request = urllib.request.Request(f"{app.base}/api/cases/{case_id}/nodes/{table}/export?format=csv", headers={"X-Auger": "1"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return list(csv.DictReader(io.StringIO(answer.read().decode("utf-8-sig"))))


def num(text) -> float | None:
    try:
        return float(str(text).replace(",", "").replace("$", ""))
    except ValueError:
        return None


def state(app, case_id: str) -> dict:
    return app.get(case_id, "/state?wait=1")


def nodes(app, case_id: str) -> dict:
    return state(app, case_id)["recipe"]["nodes"]


def by_name(app, case_id: str, name: str) -> str:
    return next(nid for nid, node in nodes(app, case_id).items() if node["name"] == name)


def steps(app, case_id: str, table: str) -> list[dict]:
    return nodes(app, case_id)[table]["steps"]


def page_of(app, case_id: str, table: str, limit: int = 500) -> dict:
    return app.call("POST", f"/api/cases/{case_id}/nodes/{table}/rows", {"offset": 0, "limit": limit})


def column(app, case_id: str, table: str, name: str, limit: int = 500) -> list:
    got = page_of(app, case_id, table, limit)
    at = [col["name"] for col in got["columns"]].index(name) + 1
    return [row[at] for row in got["rows"]]


def names(app, case_id: str, table: str) -> list[str]:
    return [col["name"] for col in page_of(app, case_id, table, 1)["columns"]]


def open_table(page, app, case_id: str, table: str | None = None) -> str:
    page.goto(f"{app.base}/#/c/{case_id}" + (f"/t/{table}" if table else ""))
    page.wait_for_selector(".pp-end")   # the graph of the Flow view is drawn (its last node)
    if table is None:
        page.wait_for_selector(".ag-row .ag-cell")
    return page.url.rsplit("/", 1)[1]


def add(page, word: str, at: str = "end") -> None:
    page.click(f'.pp-add[data-at="{at}"]')
    box = page.locator(".dv-ops-body input")
    box.fill(word)
    page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
    box.press("Enter")


def pick(page, scope: str, label: str, name: str) -> None:
    """One option of a picker (a column, a table, a calculation) by typing its name."""
    page.click(f'{scope} input[aria-label="{label}"]')
    page.keyboard.type(name)
    page.locator(".ui-option", has=page.locator(".ui-option-label", has_text=re.compile(f"^{re.escape(name)}$"))).click()


def close_list(page) -> None:
    page.click(".pb-draft .fe-title")   # the title of the editor that holds the new node's form


def fact(page, key: str) -> int:
    return int(page.locator(f'.tf-fact[data-fact="{key}"] b').inner_text().replace(",", "") or -1)


def made_table(page, was: str) -> str:
    page.wait_for_function("(was) => !location.hash.endsWith('/' + was)", arg=was)
    return page.url.rsplit("/", 1)[1]


def shot(page, name: str) -> None:
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def apply_step(page, app, case_id: str, table: str, n: int) -> dict:
    page.locator(".pb-draft .dp-form").get_by_role("button", name=re.compile("^Apply")).click()
    page.wait_for_selector(".pb-draft", state="detached")
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 1 and now)
    return listed[-1]


# ---- join ---------------------------------------------------------------------------------------------------------

def test_a_join_of_every_combination_then_one_match_per_row_with_a_name_prefix(app, page, case_id):
    table = open_table(page, app, case_id)
    lanes = by_name(app, case_id, "lanes")
    ships, lane_rows = export(app, case_id, table), export(app, case_id, lanes)
    add(page, "merge")
    form = page.locator('.pb-draft form.tf-form[data-kind="join"]')
    form.wait_for()
    form.get_by_label("Table", exact=True).select_option(label="lanes")
    page.wait_for_function("document.querySelectorAll('.tf-pair').length === 2")
    assert form.locator('.vj-row [role="radio"]').evaluate_all("els => els.map((el) => el.getAttribute('aria-label'))") == [
        "Inner join", "Left join", "Right join", "Full outer join", "Left anti join", "Left semi join", "Cross join"]

    # every combination: no keys are asked for, rows of one times rows of the other
    form.get_by_role("radio", name="Cross join", exact=True).click()
    page.wait_for_function("document.querySelectorAll('.tf-pair').length === 0")
    assert form.get_by_label("Key match", exact=True).count() == 0 and form.get_by_label("Multiple matches").count() == 0
    until(lambda: fact(page, "rows") == len(ships) * len(lane_rows))
    assert len(ships) * len(lane_rows) == 24070 * 21

    # all of the first table, loosely compared ("Reno NV" and "Reno, NV"), the first match only: no row is doubled
    form.get_by_role("radio", name="Left join", exact=True).click()
    page.wait_for_function("document.querySelectorAll('.tf-pair').length === 2")
    form.get_by_label("Key match", exact=True).select_option(label="Normalized")
    loose = lambda text: re.sub(r"[^a-z0-9]", "", text.lower())  # noqa: E731
    keys = {(loose(row["origin_dc"]), loose(row["dest_region"])) for row in lane_rows}
    matched = sum(1 for row in ships if row["origin_dc"].strip() and row["dest_region"].strip() and (loose(row["origin_dc"]), loose(row["dest_region"])) in keys)
    until(lambda: fact(page, "matched") == matched)
    form.get_by_label("Multiple matches").select_option(label="First")
    until(lambda: fact(page, "rows") == len(ships))
    assert fact(page, "matched") + fact(page, "unmatched") == len(ships)
    form.get_by_label("Prefix", exact=True).fill("lane_")
    shot(page, "join-form")
    form.get_by_role("button", name="Join").click()
    made = made_table(page, table)
    node = nodes(app, case_id)[made]
    assert node["kind"] == "join" and node["params"]["one"] == "first" and node["params"]["prefix"] == "lane_" and node["params"]["match"] == "loose"
    got = page_of(app, case_id, made, 1)
    assert got["total"] == len(ships)
    assert [name for name in names(app, case_id, made) if name.startswith("lane_")] == ["lane_std_transit_days", "lane_cost_per_kg_usd"]

    # the sheet that changes the join holds the same settings and keeps them
    page.locator(".pb-source").get_by_role("button", name="Edit").click()
    sheet = page.locator("dialog.ds-dialog")
    sheet.wait_for()
    assert sheet.locator('input[aria-label="Prefix"]').input_value() == "lane_"
    assert sheet.locator('.vj-row [role="radio"]').count() == 7
    sheet.get_by_text("Last", exact=True).click()
    sheet.get_by_role("button", name="Apply").click()
    sheet.wait_for(state="detached")
    until(lambda: nodes(app, case_id)[made]["params"]["one"] == "last")
    assert nodes(app, case_id)[made]["params"]["prefix"] == "lane_"


def test_a_join_on_the_closest_earlier_date(app, page, case_id):
    table = open_table(page, app, case_id)
    daily = by_name(app, case_id, "dc_daily")
    ships, days = export(app, case_id, table), export(app, case_id, daily)
    first_day: dict[str, str] = {}
    for row in days:
        if row["date"] and (row["dc"] not in first_day or row["date"] < first_day[row["dc"]]):
            first_day[row["dc"]] = row["date"]
    # a shipment finds a day when its warehouse has one on or before the day it shipped (ISO dates compare as text)
    matched = sum(1 for row in ships if row["ship_date"] and row["origin_dc"] in first_day and first_day[row["origin_dc"]] <= row["ship_date"][:10])
    assert 0 < matched <= len(ships)
    days_of: dict[str, list[str]] = {}
    for row in days:
        days_of.setdefault(row["dc"], []).append(row["date"])
    found = sorted(max((day for day in days_of.get(row["origin_dc"], []) if row["ship_date"] and day <= row["ship_date"][:10]), default="") for row in ships)

    add(page, "join")
    form = page.locator('.pb-draft form.tf-form[data-kind="join"]')
    form.wait_for()
    form.get_by_label("Table", exact=True).select_option(label="dc_daily")
    page.wait_for_function("document.querySelectorAll('.tf-pair').length >= 1")
    pick(page, ".pb-draft", "Key 1", "origin_dc")
    pick(page, ".pb-draft", "Key 1 right", "dc")
    if page.locator(".tf-pair").count() < 2:
        form.get_by_role("button", name="Key", exact=True).click()
    pick(page, ".pb-draft", "Key 2", "ship_date")
    assert form.get_by_label("Key 2 operator").locator("option").all_inner_texts() == ["=", "<", "<=", ">", ">=", "As-of"]
    form.get_by_label("Key 2 operator").select_option(label="As-of")
    pick(page, ".pb-draft", "Key 2 right", "date")
    assert form.get_by_label("Multiple matches").count() == 0   # the closest one is one row already
    until(lambda: fact(page, "matched") == matched)
    assert fact(page, "unmatched") == len(ships) - matched and fact(page, "rows") == len(ships)
    form.get_by_role("button", name="Join").click()
    made = made_table(page, table)
    assert nodes(app, case_id)[made]["params"]["on"] == [{"left": "origin_dc", "right": "dc"}, {"left": "ship_date", "right": "date", "op": "nearest_before"}]
    assert page_of(app, case_id, made, 1)["total"] == len(ships)
    assert sorted(row["date"][:10] for row in export(app, case_id, made)) == found   # each shipment has the latest day not after it


# ---- summarize ----------------------------------------------------------------------------------------------------

def percentile(values: list[float], p: float) -> float:
    ordered = sorted(values)
    spot = (len(ordered) - 1) * p / 100
    low = math.floor(spot)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (spot - low)


def test_the_numbers_of_a_summary(app, page, case_id):
    table = open_table(page, app, case_id)
    ships = export(app, case_id, table)
    groups: dict[str, list[dict]] = {}
    for row in ships:
        groups.setdefault(row["carrier"], []).append(row)

    add(page, "group by")
    form = page.locator('.pb-draft form.tf-form[data-kind="group"]')
    form.wait_for()
    pick(page, ".pb-draft", "Group by", "carrier")
    close_list(page)
    until(lambda: fact(page, "rows") == len(groups))
    # 1: a count, only where the status is Delivered
    form.locator('.tf-number[aria-label="Aggregation 1"] [data-act="where"]').click()
    one = form.locator('.tf-number[aria-label="Aggregation 1"]')
    pick(page, '.pb-draft .tf-number[aria-label="Aggregation 1"]', "Condition 1: column", "status")
    one.get_by_label("Condition 1: value").fill("Delivered")
    one.get_by_label("Aggregation 1: name").fill("delivered")
    # 2: the weight 90 percent of the rows stay below
    form.get_by_role("button", name="Aggregation", exact=True).click()
    form.get_by_label("Aggregation 2: calculation").select_option(label="Percentile")
    pick(page, ".pb-draft", "Aggregation 2", "weight")
    form.get_by_label("Aggregation 2: Percentile").fill("90")
    form.get_by_label("Aggregation 2: name").fill("weight_p90")
    # 3: the average weight, weighted by the units
    form.get_by_role("button", name="Aggregation", exact=True).click()
    form.get_by_label("Aggregation 3: calculation").select_option(label="Weighted mean")
    pick(page, ".pb-draft", "Aggregation 3", "weight")
    pick(page, ".pb-draft", "Aggregation 3: Weight", "units")
    form.get_by_label("Aggregation 3: name").fill("weight_by_units")
    # for every column: the total of units
    pick(page, ".pb-draft", "Per column", "Sum")
    close_list(page)
    form.get_by_label("Per column: of").select_option(label="Selected columns")
    pick(page, ".pb-draft", "Per column: columns", "units")
    close_list(page)
    form.locator("label.ui-check", has_text="Subtotals").click()
    until(lambda: fact(page, "rows") == len(groups) + 1)   # one line per carrier and the total
    shot(page, "summary-form")
    form.get_by_role("button", name="Group by", exact=True).click()
    made = made_table(page, table)
    params = nodes(app, case_id)[made]["params"]
    assert params["subtotals"] is True and params["each"] == ["sum"] and params["each_of"] == "cols" and params["each_cols"] == ["units"]
    assert [part.get("agg") for part in params["aggs"]] == ["count", "pct", "wavg"] and params["aggs"][1]["p"] == 90 and params["aggs"][2]["weight"] == "units"
    got = page_of(app, case_id, made)
    cols = [col["name"] for col in got["columns"]]
    assert cols == ["carrier", "delivered", "weight_p90", "weight_by_units", "sum_units"]  # SPEC 31
    seen = {}
    for row in got["rows"]:
        seen["" if row[1] is None else row[1]] = row[2:]
    assert set(seen) == set(groups) | {"Total"}
    for carrier, rows in list(groups.items()) + [("Total", ships)]:
        delivered, p90, wavg, units = seen[carrier]
        weights = [num(row["weight"]) for row in rows if num(row["weight"]) is not None]
        pairs = [(num(row["weight"]), num(row["units"])) for row in rows if num(row["weight"]) is not None and num(row["units"]) is not None]
        assert delivered == sum(1 for row in rows if row["status"] == "Delivered"), carrier
        assert p90 == pytest.approx(percentile(weights, 90), rel=1e-9), carrier
        assert wavg == pytest.approx(sum(w * u for w, u in pairs) / sum(u for _, u in pairs), rel=1e-9), carrier
        assert units == sum(num(row["units"]) or 0 for row in rows), carrier


def test_a_summary_in_the_middle_of_a_path_counts_there_and_shows_empty_groups(app, page, case_id):
    table = "n1"
    n = len(steps(app, case_id, table))
    ships = export(app, case_id, table)

    def days_above(least: float) -> list[str]:
        return sorted({row["ship_date"][:10] for row in ships if row["ship_date"] and (num(row["weight"]) or 0) > least})

    def span(days: list[str]) -> int:
        return (date.fromisoformat(days[-1]) - date.fromisoformat(days[0])) // timedelta(days=1) + 1

    # a first filter that leaves so few rows that some days have none, and a second one at the end
    least = next(k for k in range(20, 2000, 5) if len(days_above(k)) > 1 and span(days_above(k)) > len(days_above(k)))
    days = days_above(least)
    kept = [row for row in ships if (num(row["weight"]) or 0) > least]
    blank = any(not row["ship_date"] for row in kept)
    for where in ({"col": "weight", "op": ">", "value": least}, {"col": "carrier", "op": "=", "value": "no such carrier"}):
        app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": "filter", "params": {"where": where, "mode": "keep"}})
    open_table(page, app, case_id, table)
    page.wait_for_function("(n) => document.querySelectorAll('li.pb[data-op]').length === n", arg=n + 2)
    assert page_of(app, case_id, table, 1)["total"] == 0   # the table ends empty; the forms stand above the second filter

    add(page, "summarize", at=str(n + 1))
    form = page.locator('.pb-draft form.tf-form[data-kind="group"]')
    form.wait_for()
    pick(page, ".pb-draft", "Group by", "ship_date")
    close_list(page)
    until(lambda: fact(page, "rows") == len(days) + (1 if blank else 0))
    form.get_by_label("Dates").select_option(label="Day")
    form.locator("label.ui-check", has_text="Empty groups").click()
    until(lambda: fact(page, "rows") == span(days) + (1 if blank else 0))
    form.get_by_role("button", name="Cancel").click()
    page.wait_for_selector(".pb-draft", state="detached")

    # a join in the middle counts there too: the rows the first filter leaves
    add(page, "join", at=str(n + 1))
    form = page.locator('.pb-draft form.tf-form[data-kind="join"]')
    form.wait_for()
    form.get_by_label("Table", exact=True).select_option(label="lanes")
    until(lambda: fact(page, "matched") >= 0 and fact(page, "matched") + fact(page, "unmatched") == len(kept))
    assert 0 < len(kept) < len(ships)


# ---- stack, replace from a table, a list of dates, a blank table --------------------------------------------------

def test_a_stack_keeps_the_shared_columns_and_leaves_the_table_name_out(app, page, case_id):
    table = open_table(page, app, case_id)
    lanes = by_name(app, case_id, "lanes")
    total = len(export(app, case_id, table)) + len(export(app, case_id, lanes))
    add(page, "union")
    form = page.locator('.pb-draft form.tf-form[data-kind="append"]')
    form.wait_for()
    pick(page, ".pb-draft", "Tables", "lanes")
    close_list(page)
    form.get_by_label("Columns", exact=True).select_option(label="Intersection")
    form.locator("label.ui-check", has_text="Source column").click()
    until(lambda: fact(page, "rows") == total)
    form.get_by_role("button", name="Union", exact=True).click()
    made = made_table(page, table)
    assert nodes(app, case_id)[made]["params"] == {"by": "name", "mapping": None, "columns": "shared", "label": False}
    assert names(app, case_id, made) == ["origin_dc", "dest_region"]   # what shipments and lanes both have
    assert page_of(app, case_id, made, 1)["total"] == total


def test_values_are_replaced_from_another_table(app, page, case_id):
    app.call("POST", f"/api/cases/{case_id}/paste", {"text": "from\tto\nDelivered\tDone\nIn Transit\tMoving\n", "name": "status_map"})
    table = open_table(page, app, case_id, "n1")
    page.wait_for_selector(".ag-row .ag-cell")
    ships = export(app, case_id, table)
    want = {"Delivered": "Done", "In Transit": "Moving"}
    expected = sorted(want.get(row["status"], "Other") for row in ships)
    assert expected.count("Done") > 0 and expected.count("Other") > 0

    add(page, "lookup table")
    form = page.locator('.pb-draft form.tf-form[data-kind="lookup"]')
    form.wait_for()
    form.get_by_label("Table", exact=True).select_option(label="status_map")
    pick(page, ".pb-draft", "Columns", "status")
    close_list(page)
    pick(page, ".pb-draft", "Key column", "from")
    pick(page, ".pb-draft", "Value column", "to")
    form.get_by_label("Default", exact=True).fill("Other")
    until(lambda: fact(page, "rows") == len(ships))
    shot(page, "lookup-form")
    form.get_by_role("button", name="Map from table").click()
    made = made_table(page, table)
    assert nodes(app, case_id)[made]["kind"] == "lookup"
    got = sorted(row["status"] for row in export(app, case_id, made))
    assert got == expected


def test_a_list_of_dates_then_a_blank_table_with_rows_typed_in(app, page, case_id):
    table = open_table(page, app, case_id)
    add(page, "date range")
    form = page.locator('.pb-draft form.tf-form[data-kind="sequence"]')
    form.wait_for()
    form.get_by_label("Type", exact=True).select_option(label="Dates")
    form.get_by_label("Start", exact=True).fill("2026-01-31")
    form.get_by_label("End", exact=True).fill("2026-04-30")
    form.get_by_label("Step unit").select_option(label="Months")
    until(lambda: fact(page, "rows") == 4)
    form.get_by_role("button", name="Generate series").click()
    made = made_table(page, table)
    node = nodes(app, case_id)[made]
    assert node["kind"] == "sequence" and node["inputs"] == []
    # months counted from the start: the 31st, then the last day of each shorter month
    assert [str(value)[:10] for value in column(app, case_id, made, names(app, case_id, made)[0])] == ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"]

    add(page, "blank table")
    form = page.locator('.pb-draft form.tf-form[data-kind="blank"]')
    form.wait_for()
    form.get_by_label("Column names").fill("name, qty")
    until(lambda: fact(page, "rows") == 0)
    form.get_by_role("button", name="Empty table").click()
    blank = made_table(page, made)
    assert names(app, case_id, blank) == ["name", "qty"] and page_of(app, case_id, blank, 1)["total"] == 0

    add(page, "new row")
    form = page.locator('.pb-draft form[aria-label="Insert rows"]')
    form.wait_for()
    page.wait_for_function("document.querySelectorAll('.dp-rows-table thead th').length === 3")   # name, qty and the remove column
    form.get_by_label("Row 1: name").fill("bolt")
    form.get_by_label("Row 1: qty").fill("12")
    form.get_by_role("button", name="Row", exact=True).click()
    form.get_by_label("Row 2: name").fill("nut")
    page.wait_for_function("document.querySelector('.dp-preview-head')?.textContent === '2 rows added to 0'")
    shot(page, "rows-form")
    step = apply_step(page, app, case_id, blank, 0)
    assert step["op"] == "add_rows" and step["params"]["rows"] == [["bolt", "12"], ["nut", None]]
    assert page_of(app, case_id, blank)["total"] == 2
    assert column(app, case_id, blank, "name") == ["bolt", "nut"] and column(app, case_id, blank, "qty") == ["12", None]


# ---- the fields of a step ------------------------------------------------------------------------------------------

def test_columns_by_type_several_sort_keys_and_more_columns_in_one_formula(app, page, case_id):
    table = open_table(page, app, case_id)
    n = len(steps(app, case_id, table))
    ships = export(app, case_id, table)

    # all text columns, in capitals
    add(page, "clean text")
    form = page.locator('.pb-draft form[aria-label="Trim / case"]')
    form.wait_for()
    assert form.locator(".dp-kind").all_inner_texts() == ["All text columns"]   # the step takes text columns only
    form.locator('.dp-kind[data-kind="text"]').click()
    assert form.locator('input[aria-label="Columns"]').count() == 0
    form.get_by_label("Function", exact=True).select_option(label="Upper case")
    page.wait_for_function("document.querySelector('.dp-preview-head')?.textContent.includes('rows change')")
    step = apply_step(page, app, case_id, table, n)
    assert step["op"] == "text" and step["params"] == {"cols": {"families": ["text"]}, "fn": "upper"}
    upper = export(app, case_id, table)
    for name in ("carrier", "status", "origin_dc"):
        assert sorted(row[name] for row in upper) == sorted(row[name].upper() for row in ships), name
    page.keyboard.press(UNDO)
    until(lambda: len(steps(app, case_id, table)) == n)

    # the three rows with the most units, the heavier first among equals
    add(page, "top n")
    form = page.locator('.pb-draft form[aria-label="Top N"]')
    form.wait_for()
    pick(page, ".pb-draft", "Sort column 1", "units")
    form.get_by_label("Order", exact=True).select_option(label="Descending")
    form.get_by_role("button", name="Then by").click()
    pick(page, ".pb-draft", "Sort column 2", "weight")
    form.get_by_label("Order", exact=True).nth(1).select_option(label="Descending")
    form.get_by_label("N", exact=True).fill("3")
    step = apply_step(page, app, case_id, table, n)
    assert step["params"]["order"] == [{"col": "units", "dir": "desc"}, {"col": "weight", "dir": "desc"}] and step["params"]["n"] == 3
    ranked = sorted(((num(row["units"]), num(row["weight"])) for row in ships if num(row["units"]) is not None and num(row["weight"]) is not None), reverse=True)[:3]
    top = export(app, case_id, table)
    assert sorted(((num(row["units"]), num(row["weight"])) for row in top), reverse=True) == ranked   # the three rows, in the table's own order
    page.keyboard.press(UNDO)
    until(lambda: len(steps(app, case_id, table)) == n)

    # two new columns in one step
    add(page, "formula")
    form = page.locator('.pb-draft form[aria-label="Computed column"]')
    form.wait_for()
    form.get_by_label("New name", exact=True).fill("double")
    code_box.Box(form.locator('.ce[data-label="Expression"]')).fill("units * 2")
    form.get_by_role("button", name="Column", exact=True).click()
    form.get_by_label("New name 2").fill("more")
    code_box.Box(form.locator('.ce[data-label="Formula 2"]')).fill("units + 1")
    page.wait_for_function("document.querySelector('.dp-preview-head')?.textContent.includes('Adds 2 columns')")
    step = apply_step(page, app, case_id, table, n)
    assert step["params"]["more"] == [{"name": "more", "expr": "units + 1"}]
    made = export(app, case_id, table)
    units = [num(row["units"]) for row in ships if num(row["units"]) is not None]
    assert sum(num(row["double"]) or 0 for row in made) == 2 * sum(units)
    assert sum(num(row["more"]) or 0 for row in made) == sum(units) + len(units)


def test_if_else_with_several_cases_and_an_older_step_in_the_form(app, page, case_id):
    table = open_table(page, app, case_id)
    n = len(steps(app, case_id, table))
    ships = export(app, case_id, table)

    def want(row: dict) -> str:
        weight, units = num(row["weight"]), num(row["units"])
        if weight is not None and weight > 50:
            return "heavy"
        if units is not None and units > 20:
            return row["carrier"]
        return "light"

    add(page, "case when")
    form = page.locator('.pb-draft form[aria-label="Case when"]')
    form.wait_for()
    form.get_by_label("New name").fill("size")
    pick(page, '.pb-draft [data-case="1"]', "Condition 1: column", "weight")
    form.locator('[data-case="1"]').get_by_label("Condition 1: how to compare").select_option(label=">")
    form.locator('[data-case="1"]').get_by_label("Condition 1: value").fill("50")
    form.locator('input[aria-label="Then 1"]').fill("heavy")
    form.get_by_role("button", name="When", exact=True).click()
    second = form.locator('[data-case="2"]')
    pick(page, '.pb-draft [data-case="2"]', "Condition 1: column", "units")
    second.get_by_label("Condition 1: how to compare").select_option(label=">")
    second.get_by_label("Condition 1: value").fill("20")
    second.get_by_label("Then 2: kind").select_option(label="A column")
    pick(page, '.pb-draft [data-case="2"]', "Then 2", "carrier")
    form.locator('input[aria-label="Else"]').fill("light")
    page.wait_for_function("document.querySelector('.dp-preview-head')?.textContent === 'Adds size'")
    shot(page, "if-else-form")
    step = apply_step(page, app, case_id, table, n)
    assert step["params"]["cases"] == [
        {"where": {"col": "weight", "op": ">", "value": 50}, "then": "heavy"},
        {"where": {"col": "units", "op": ">", "value": 20}, "then": {"col": "carrier"}}]
    assert sorted(row["size"] for row in export(app, case_id, table)) == sorted(want(row) for row in ships)
    page.keyboard.press(UNDO)
    until(lambda: len(steps(app, case_id, table)) == n)

    # a step saved before there was a list of cases opens as one case and is saved as a list
    old = {"name": "big", "where1": {"col": "units", "op": ">", "value": 20}, "then1": "many", "otherwise": "few"}
    sid = app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": "if_else", "params": old})["step_id"]
    page.reload()
    page.wait_for_selector(f'li.pb[data-id="{sid}"]')
    page.click(f'li.pb[data-id="{sid}"] .pb-title')   # selected: its form opens in the editor
    form = page.locator(f'aside.fe[data-id="{sid}"] form[aria-label="Case when"]')
    form.wait_for()
    assert form.locator("[data-case]").count() == 1
    assert form.locator('input[aria-label="Then 1"]').input_value() == "many"
    form.locator('input[aria-label="Then 1"]').fill("lots")
    form.get_by_role("button", name="Save").click()
    until(lambda: steps(app, case_id, table)[-1]["params"].get("cases") is not None)
    saved = steps(app, case_id, table)[-1]["params"]
    assert saved == {"name": "big", "cases": [{"where": {"col": "units", "op": ">", "value": 20}, "then": "lots"}], "otherwise": "few"}
    lots = sum(1 for row in ships if num(row["units"]) is not None and num(row["units"]) > 20)
    assert sum(1 for row in export(app, case_id, table) if row["big"] == "lots") == lots


# ---- files ---------------------------------------------------------------------------------------------------------

def test_json_and_parquet_files_and_values_pulled_out_of_json(app, page, case_id, tmp_path):
    import duckdb

    records = [{"id": 1, "dims": {"w": 2, "h": 3}, "tags": ["a", "b"]}, {"id": 2, "dims": {"w": 5, "h": 1}, "tags": []}, {"id": 3, "dims": {"w": 7}, "tags": ["c"]}]
    (tmp_path / "parts.json").write_text(json.dumps(records))
    duckdb.connect().execute(f"COPY (SELECT i AS n, i * i AS square FROM range(1, 6) t(i)) TO '{tmp_path / 'squares.parquet'}' (FORMAT PARQUET)")
    open_table(page, app, case_id)
    page.set_input_files("input.dv-file", [str(tmp_path / "parts.json"), str(tmp_path / "squares.parquet")])
    until(lambda: {"parts", "squares"} <= {node["name"] for node in nodes(app, case_id).values()})
    parts, squares = by_name(app, case_id, "parts"), by_name(app, case_id, "squares")
    assert page_of(app, case_id, squares)["total"] == 5
    assert [int(value) for value in column(app, case_id, squares, "square")] == [n * n for n in range(1, 6)]
    assert page_of(app, case_id, parts)["total"] == len(records) and names(app, case_id, parts) == ["id", "dims", "tags"]

    # the import settings show the file's rows like any other file
    open_table(page, app, case_id, parts)
    page.locator('.pb-source [data-act="edit"]').click()   # the start node of a file: Import settings
    sheet = page.locator("dialog.ds-dialog")
    sheet.wait_for()
    sheet.get_by_role("button", name="Cancel").click()
    sheet.wait_for(state="detached")

    # the values inside the JSON column: the paths found are listed, the ticked one becomes a column
    before = len(steps(app, case_id, parts))
    add(page, "parse json")
    form = page.locator('.pb-draft form[aria-label="Extract JSON"]')
    form.wait_for()
    pick(page, ".pb-draft", "Column", "dims")
    page.wait_for_selector('.dp-json [data-path="w"]')
    assert form.locator(".dp-json [data-path]").evaluate_all("els => els.map((el) => el.dataset.path)") == ["w", "h"]
    assert form.locator('.dp-json [data-path="w"] .dp-map-n').inner_text() == "3"   # every record has a width
    form.locator('.dp-json [data-path="w"] label.ui-check').click()
    form.get_by_label("Name of w").fill("width")
    page.wait_for_function("document.querySelector('.dp-preview-head')?.textContent === 'Adds width'")
    shot(page, "json-form")
    step = apply_step(page, app, case_id, parts, before)
    assert step["op"] == "json_fields" and step["params"]["fields"] == {"w": "width"}
    assert [str(value) for value in column(app, case_id, parts, "width")] == [str(record["dims"]["w"]) for record in records]


# ---- split in two, several marks of a chart, a pivot with only some values ----------------------------------------

def test_a_filter_board_is_split_in_two_tables(app, page, case_id):
    table = "n1"
    ships = export(app, case_id, table)
    yes = sum(1 for row in ships if row["carrier"] == "Summit Parcel")
    assert 0 < yes < len(ships)
    sid = app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps",
                   {"op": "filter", "params": {"where": {"col": "carrier", "op": "=", "value": "Summit Parcel"}, "mode": "keep"}})["step_id"]
    open_table(page, app, case_id, table)
    page.click(f'li.pb[data-id="{sid}"] .pb-title')
    page.click(f'aside.fe[data-id="{sid}"] [data-act="split"]')   # Split in two, in the editor of the filter node
    made = made_table(page, table)
    now = nodes(app, case_id)
    assert now[made]["name"] == "shipments_yes" and now[made]["kind"] == "branch"
    other = by_name(app, case_id, "shipments_no")
    assert page_of(app, case_id, made, 1)["total"] == yes and page_of(app, case_id, other, 1)["total"] == len(ships) - yes
    assert [step["params"]["mode"] for step in now[made]["steps"] + now[other]["steps"]] == ["keep", "remove"]
    page.keyboard.press(UNDO)   # one step back takes both tables away
    until(lambda: made not in nodes(app, case_id) and other not in nodes(app, case_id))


def steady(page) -> None:
    """Wait until the chart stays where it is: a new board is scrolled into view, and a click aimed before that misses."""
    page.wait_for_function("""() => new Promise((done) => {
        const at = () => { const box = document.querySelector('.cp-stage .cd-echart-canvas')?.getBoundingClientRect(); return box ? `${box.left},${box.top},${box.width},${box.height}` : ''; };
        const was = at();
        setTimeout(() => done(was !== '' && was === at()), 250);
    })""")


def test_several_marks_of_a_chart_are_kept_together(app, page, case_id):
    table = open_table(page, app, case_id)
    ships = export(app, case_id, table)
    header = page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile("^carrier$")))
    header.click()
    add(page, "chart")
    panel = "aside.fe .cp"   # the chart of the selected view node, in the editor
    page.wait_for_selector(f'{panel}[data-ready="true"]')
    page.wait_for_selector(".cp-stage .cd-echart-canvas canvas")
    spot = """(i) => {
        const host = document.querySelector('.cp-stage .cd-echart-canvas');
        const chart = echarts.getInstanceByDom(host);
        const [x, y] = chart.convertToPixel({ seriesIndex: 0 }, [i, 0]);
        const box = host.getBoundingClientRect();
        return { at: [box.left + x, box.top + y - 12], label: chart.getOption().xAxis[0].data[i].value };
    }"""
    shot(page, "chart-before")
    steady(page)
    first = page.evaluate(spot, 0)
    page.mouse.click(*first["at"])
    page.wait_for_function("(text) => document.querySelector('.cp-mark-name')?.textContent === text", arg=f"carrier: {first['label']}")
    steady(page)   # the line that names the mark may have moved the chart
    second = page.evaluate(spot, 1)
    page.keyboard.down("Shift")
    page.mouse.click(*second["at"])
    page.keyboard.up("Shift")
    page.wait_for_function("document.querySelector('.cp-mark-name')?.textContent === '2 selected'")
    shot(page, "chart-two-marks")
    both = sum(1 for row in ships if row["carrier"] in (first["label"], second["label"]))
    assert 0 < both < len(ships)
    page.click(f'{panel} [data-act="keep"]')   # a preview filter chip (SPEC 37); Save as step makes the node
    save_as_step(page)
    until(lambda: page_of(app, case_id, table, 1)["total"] == both)
    last = steps(app, case_id, table)[-1]
    assert last["op"] == "filter" and last["params"] == {"mode": "keep", "where": {"any": [
        {"col": "carrier", "op": "=", "value": first["label"]}, {"col": "carrier", "op": "=", "value": second["label"]}]}}
    # a plain click after that selects one mark alone again
    page.keyboard.press(UNDO)
    until(lambda: page_of(app, case_id, table, 1)["total"] == len(ships))


def test_a_pivot_table_with_only_some_values_across(app, page, case_id):
    ships = export(app, case_id, "n1")
    params = {"rows": [{"col": "carrier"}], "columns": {"col": "service_level"}, "value": {"agg": "count"}, "show": "value", "total_row": False, "total_col": False}
    made = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "pivot", "inputs": ["n1"], "params": params})["id"]
    levels = sorted({row["service_level"] for row in ships if row["service_level"]})
    assert len(levels) >= 2
    open_table(page, app, case_id, made)
    page.locator(".pb-source").get_by_role("button", name="Edit").click()
    sheet = page.locator("dialog.ds-dialog")
    sheet.wait_for()
    sheet.get_by_label("Column values").fill(levels[0])
    sheet.get_by_role("button", name="Apply").click()
    sheet.wait_for(state="detached")
    until(lambda: nodes(app, case_id)[made]["params"].get("only") == [levels[0]])
    assert names(app, case_id, made) == ["carrier", levels[0]]
    assert sum(value or 0 for value in column(app, case_id, made, levels[0])) == sum(1 for row in ships if row["service_level"] == levels[0])


# ---- the look -------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("width,dark", [(1440, False), (1100, True)])
def test_the_forms_fit_their_board(app, new_page, case_id, width, dark):
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": 900})
    open_table(page, app, case_id)
    for word, selector in (("join", 'form.tf-form[data-kind="join"]'), ("group by", 'form.tf-form[data-kind="group"]'), ("case when", 'form[aria-label="Case when"]')):
        add(page, word)
        form = page.locator(f".pb-draft {selector}")
        form.wait_for()
        if word == "join":
            form.get_by_label("Table", exact=True).select_option(label="lanes")
            page.wait_for_function("document.querySelectorAll('.tf-pair').length === 2")
        if word == "group by":
            form.get_by_label("Aggregation 1: calculation").select_option(label="Weighted mean")
        box = form.evaluate("el => [el.scrollWidth, el.clientWidth, [...el.querySelectorAll('input, select, button')].every((c) => c.getBoundingClientRect().right <= el.getBoundingClientRect().right + 1)]")
        assert box[0] <= box[1] and box[2], (word, box)
        shot(page, f"fit-{word.replace(' ', '-')}-{width}-{'dark' if dark else 'light'}")
        form.get_by_role("button", name="Cancel").click()
        page.wait_for_selector(".pb-draft", state="detached")
