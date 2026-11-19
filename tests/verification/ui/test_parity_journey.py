"""THE SECOND JOURNEY: one path on the practice case that uses the newer options, by clicking, with its numbers checked.

shipments -> every text column in capitals (columns picked by type) -> two days added to the promised date -> the
ship date as "2026-03" -> the weight in lb (unit conversion) -> the units of the whole carrier next to every row
(group total) -> if / else with two cases, one of them a column -> the first three characters of the carrier ->
the units as text with thousands separators -> a Checks board with a key on shipment_id -> only the rows whose
shipment_id repeats -> a summary by carrier (percent below, for every column, subtotals) -> back on shipments, a
join to lanes with the first match only and a name prefix -> the joined table split in two -> a list of months.

Every expected number is worked out here in plain Python from the table as the app exports it right before the
step (csv module), never by the SQL under test.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import date, timedelta

import pytest

from tests.verification.ui import steps as do
from tests.verification.ui.test_parity_forms import (
    add, apply_step, by_name, close_list, export, fact, made_table, names, nodes, num, open_table, page_of, percentile, pick, steps, until,
)

LB_PER_KG = 1 / 0.45359237


@pytest.fixture
def case_id(app):
    return app.sample_case()


def test_the_journey_of_the_newer_options(app, page, case_id):
    table = open_table(page, app, case_id)
    used: list[str] = []   # the newer options this path went through

    def step_form(word: str, label: str):
        add(page, word)
        form = page.locator(f'.pb-draft form[aria-label="{label}"]')
        form.wait_for()
        return form

    def applied(op: str) -> tuple[dict, list[dict]]:
        """Apply the open form: (the step made, the table as it is exported now)."""
        made = apply_step(page, app, case_id, table, len(steps(app, case_id, table)))
        assert made["op"] == op, made
        return made, export(app, case_id, table)

    # ---- 1. every text column, in capitals ---------------------------------------------------------------------
    before = export(app, case_id, table)
    assert len(before) == 24070
    form = step_form("clean text", "Trim / case")
    form.locator('.dp-kind[data-kind="text"]').click()
    form.get_by_label("Function", exact=True).select_option(label="Upper case")
    made, now = applied("text")
    assert made["params"] == {"cols": {"families": ["text"]}, "fn": "upper"}
    for name in ("carrier", "status", "origin_dc", "dest_region"):
        assert [row[name] for row in now] == [row[name].upper() for row in before], name
    assert [row["units"] for row in now] == [row["units"] for row in before]   # a number column is left alone
    used.append("columns by type")

    # ---- 2. two days added to the promised date ----------------------------------------------------------------
    before = now
    form = step_form("add days", "Date add")
    pick(page, ".pb-draft", "Column", "promised_date")
    form.get_by_label("Value", exact=True).fill("2")
    form.get_by_label("New name").fill("grace")
    made, now = applied("date_add")
    want = [(date.fromisoformat(row["promised_date"][:10]) + timedelta(days=2)).isoformat() if row["promised_date"] else "" for row in before]
    assert [row["grace"][:10] for row in now] == want and sum(1 for day in want if day) > 20000
    used.append("add to date")

    # ---- 3. the ship date as year and month --------------------------------------------------------------------
    before = now
    form = step_form("format date", "Format date")
    pick(page, ".pb-draft", "Column", "ship_date")
    form.get_by_label("Format", exact=True).select_option(label="2026-03")
    form.get_by_label("New name").fill("ship_month")
    made, now = applied("date_text")
    assert [row["ship_month"] for row in now] == [row["ship_date"][:7] for row in before]
    months = Counter(row["ship_month"] for row in now)
    assert set(months) == {"2026-02", "2026-03"} and sum(months.values()) == len(now)
    used.append("date as text")

    # ---- 4. the weight in lb -----------------------------------------------------------------------------------
    before = now
    form = step_form("arithmetic", "Arithmetic")  # "kg to lb" finds Standardize units since 2026-11-18
    pick(page, ".pb-draft", "Column", "weight")
    form.get_by_label("Function", exact=True).select_option(label="Convert units")
    form.get_by_label("Units").select_option(label="kg to lb")
    form.get_by_label("New name").fill("weight_lb")
    made, now = applied("math")
    assert made["params"]["fn"] == "convert" and made["params"]["units"] == "kg_lb"
    for old, new in zip(before, now):
        weight = num(old["weight"])
        assert (num(new["weight_lb"]) is None) if weight is None else num(new["weight_lb"]) == pytest.approx(weight * LB_PER_KG, rel=1e-6)
    used.append("unit conversion")

    # ---- 5. the units of the whole carrier next to every row ---------------------------------------------------
    before = now
    form = step_form("group total", "Percent of total")
    pick(page, ".pb-draft", "Column", "units")
    form.get_by_label("Function", exact=True).select_option(label="Group sum")
    pick(page, ".pb-draft", "Partition by", "carrier")
    close_list(page)
    form.get_by_label("New name").fill("carrier_units")
    made, now = applied("share")
    totals: dict[str, float] = {}
    for row in before:
        totals[row["carrier"]] = totals.get(row["carrier"], 0) + (num(row["units"]) or 0)
    assert [num(row["carrier_units"]) for row in now] == [totals[row["carrier"]] for row in before]
    assert len(totals) >= 5 and sum(totals.values()) == sum(num(row["units"]) or 0 for row in before)
    used.append("group total")

    # ---- 6. if / else with two cases ---------------------------------------------------------------------------
    before = now
    form = step_form("case when", "Case when")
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
    made, now = applied("if_else")

    def size(row: dict) -> str:
        weight, units = num(row["weight"]), num(row["units"])
        if weight is not None and weight > 50:
            return "heavy"
        return row["carrier"] if units is not None and units > 20 else "light"

    assert [row["size"] for row in now] == [size(row) for row in before]
    assert len(made["params"]["cases"]) == 2 and Counter(row["size"] for row in now)["heavy"] > 0
    used.append("if / else cases")

    # ---- 7. the first three characters of the carrier ----------------------------------------------------------
    before = now
    form = step_form("first characters", "Substring")
    pick(page, ".pb-draft", "Column", "carrier")
    form.get_by_label("Part", exact=True).select_option(label="Left")
    form.get_by_label("Length", exact=True).fill("3")
    form.get_by_label("New name").fill("code")
    made, now = applied("extract")
    assert [row["code"] for row in now] == [row["carrier"][:3] for row in before]
    used.append("first characters")

    # ---- 8. the units as text ----------------------------------------------------------------------------------
    before = now
    form = step_form("format number", "Format number")
    pick(page, ".pb-draft", "Columns", "carrier_units")
    close_list(page)
    form.get_by_label("Decimal places").fill("0")
    made, now = applied("number_text")
    assert [row["carrier_units_text"] for row in now] == [f"{int(num(row['carrier_units'])):,}" for row in before]
    assert any("," in row["carrier_units_text"] for row in now)
    used.append("number as text")

    # ---- 9. a key on shipment_id, checked ----------------------------------------------------------------------
    seen = Counter(row["shipment_id"] for row in now)
    repeated = [row for row in now if seen[row["shipment_id"]] > 1]
    assert len(repeated) == 108 and not any(row["shipment_id"] == "" for row in now)
    step_id, scope = do.add_view(page, app, case_id, table, "checks", "checks")
    page.locator(f"{scope} form.ck-form").wait_for()
    page.select_option(f'{scope} form.ck-form select[aria-label="Check"]', label="Primary key")
    do.pick_column(page, f"{scope} form.ck-form", "Columns", "shipment_id")
    page.keyboard.press("Escape")
    page.click(f'{scope} form.ck-form [data-act="check-save"]')
    page.wait_for_selector(f'{scope} .bd-checks[data-ready="true"] .ck-row')
    until(lambda: page.locator(f"{scope} .ck-row .ck-n").all_inner_texts() == [f"{len(repeated)} rows"])
    assert page.locator(f"{scope} .ck-row").get_attribute("data-status") == "fail"
    used.append("checks")

    # ---- 10. only the rows whose shipment_id repeats -----------------------------------------------------------
    form = step_form("find duplicates", "Deduplicate")
    pick(page, ".pb-draft", "Keys", "shipment_id")
    close_list(page)
    form.get_by_label("Keep", exact=True).select_option(label="Duplicates only")
    made, now = applied("dedupe")
    assert made["params"]["keep"] == "repeats"
    assert sorted(row["shipment_id"] for row in now) == sorted(row["shipment_id"] for row in repeated)
    used.append("only the repeats")

    # ---- 11. a summary by carrier ------------------------------------------------------------------------------
    groups: dict[str, list[dict]] = {}
    for row in now:
        groups.setdefault(row["carrier"], []).append(row)
    add(page, "group by")
    form = page.locator('.pb-draft form.tf-form[data-kind="group"]')
    form.wait_for()
    pick(page, ".pb-draft", "Group by", "carrier")
    close_list(page)
    until(lambda: fact(page, "rows") == len(groups))
    form.get_by_label("Aggregation 1: calculation").select_option(label="Percentile")
    pick(page, ".pb-draft", "Aggregation 1", "weight")
    form.get_by_label("Aggregation 1: Percentile").fill("90")
    form.get_by_label("Aggregation 1: name").fill("weight_p90")
    pick(page, ".pb-draft", "Per column", "Sum")
    close_list(page)
    form.get_by_label("Per column: of").select_option(label="Selected columns")
    pick(page, ".pb-draft", "Per column: columns", "units")
    close_list(page)
    form.locator("label.ui-check", has_text="Subtotals").click()
    until(lambda: fact(page, "rows") == len(groups) + 1)
    form.get_by_role("button", name="Group by", exact=True).click()
    summary = made_table(page, table)
    got = page_of(app, case_id, summary)
    assert [col["name"] for col in got["columns"]] == ["carrier", "weight_p90", "sum_units"]  # SPEC 31
    lines = {row[1]: row[2:] for row in got["rows"]}
    assert set(lines) == set(groups) | {"Total"}
    for carrier, rows in list(groups.items()) + [("Total", now)]:
        weights = [num(row["weight"]) for row in rows if num(row["weight"]) is not None]
        assert lines[carrier][0] == pytest.approx(percentile(weights, 90), rel=1e-9), carrier
        assert lines[carrier][1] == sum(num(row["units"]) or 0 for row in rows), carrier
    used += ["percent below", "for every column", "subtotals"]

    # ---- 12. back on shipments: lanes joined on, the first match only, with a name prefix ----------------------
    open_table(page, app, case_id, table)
    page.wait_for_selector(".ag-row .ag-cell")
    lanes = by_name(app, case_id, "lanes")
    lane_rows = export(app, case_id, lanes)
    add(page, "join")
    form = page.locator('.pb-draft form.tf-form[data-kind="join"]')
    form.wait_for()
    form.get_by_label("Table", exact=True).select_option(label="lanes")
    page.wait_for_function("document.querySelectorAll('.tf-pair').length === 2")
    form.get_by_label("Key match", exact=True).select_option(label="Normalized")
    loose = lambda text: re.sub(r"[^a-z0-9]", "", text.lower())  # noqa: E731
    keys = {(loose(row["origin_dc"]), loose(row["dest_region"])) for row in lane_rows}
    matched = [row for row in now if row["origin_dc"].strip() and row["dest_region"].strip() and (loose(row["origin_dc"]), loose(row["dest_region"])) in keys]
    until(lambda: fact(page, "matched") == len(matched))
    form.get_by_label("Multiple matches").select_option(label="First")
    until(lambda: fact(page, "rows") == len(now))
    form.get_by_label("Prefix", exact=True).fill("lane_")
    form.get_by_role("button", name="Join").click()
    joined = made_table(page, table)
    params = nodes(app, case_id)[joined]["params"]
    assert params["one"] == "first" and params["prefix"] == "lane_"
    out = export(app, case_id, joined)
    assert len(out) == len(now) and [name for name in names(app, case_id, joined) if name.startswith("lane_")] == ["lane_std_transit_days", "lane_cost_per_kg_usd"]
    assert sum(1 for row in out if row["lane_std_transit_days"] != "") == len(matched) > 0
    used += ["first match only", "name prefix"]

    # ---- 13. the joined table split in two ---------------------------------------------------------------------
    heavy = sum(1 for row in out if row["size"] == "heavy")
    assert 0 < heavy < len(out)
    sid = app.call("POST", f"/api/cases/{case_id}/nodes/{joined}/steps",
                   {"op": "filter", "params": {"where": {"col": "size", "op": "=", "value": "heavy"}, "mode": "keep"}})["step_id"]
    page.reload()
    page.click(f'li.pb[data-id="{sid}"] .pb-title')
    page.click(f'aside.fe[data-id="{sid}"] [data-act="split"]')   # Split in two, in the editor of the filter node
    yes = made_table(page, joined)
    no = by_name(app, case_id, nodes(app, case_id)[joined]["name"] + "_no")
    assert nodes(app, case_id)[yes]["kind"] == "branch"
    assert (page_of(app, case_id, yes, 1)["total"], page_of(app, case_id, no, 1)["total"]) == (heavy, len(out) - heavy)
    used.append("split in two")

    # ---- 14. a list of months ----------------------------------------------------------------------------------
    add(page, "date range")
    form = page.locator('.pb-draft form.tf-form[data-kind="sequence"]')
    form.wait_for()
    form.get_by_label("Type", exact=True).select_option(label="Dates")
    form.get_by_label("Start", exact=True).fill("2026-01-31")
    form.get_by_label("End", exact=True).fill("2026-06-30")
    form.get_by_label("Step unit").select_option(label="Months")
    until(lambda: fact(page, "rows") == 6)
    form.get_by_role("button", name="Generate series").click()
    listed = made_table(page, yes)
    days = [str(value)[:10] for value in page_of(app, case_id, listed)["rows"]]
    assert page_of(app, case_id, listed, 1)["total"] == 6 and len(days) == 6
    used.append("date list")

    assert len(used) >= 12, used
    # the path of shipments holds the boards in the order they were added
    own = [step["op"] for step in steps(app, case_id, table) if not step.get("auto")]
    assert own == ["text", "date_add", "date_text", "math", "share", "if_else", "extract", "number_text", "view", "dedupe"]
