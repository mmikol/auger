"""Transform boards built by clicking on the sample case (shipments), one of each family, each undone:
a rank within groups (a window), bands, a date part, if / else, and the three that continue in a table of
their own - a join (with its matched and unmatched rows as numbers), a summary and a stack. The form of a
step says in one line what it would do ("595 of 24,070 rows change")."""

from __future__ import annotations

import re
import time

import pytest

BOARD = "li.pb[data-op]"
UNDO = "ControlOrMeta+z"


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


def open_path(page, app, case_id: str) -> str:
    page.goto(f"{app.base}/#/c/{case_id}")
    page.wait_for_selector(".ag-row .ag-cell")
    assert page.locator(".dv-bar .dt-name").inner_text().strip() == "shipments"
    return page.url.rsplit("/", 1)[1]


def state(app, case_id: str) -> dict:
    return app.get(case_id, "/state?wait=1")


def steps(app, case_id: str, table: str) -> list[dict]:
    return state(app, case_id)["recipe"]["nodes"][table]["steps"]


def rows(app, case_id: str, table: str, limit: int = 200, where: dict | None = None) -> dict:
    return app.call("POST", f"/api/cases/{case_id}/nodes/{table}/rows", {"offset": 0, "limit": limit, "filter": where})


def shows(page, at: str, size: str) -> None:
    page.wait_for_function("([at, size]) => document.querySelector('.dt-at')?.textContent === at && document.querySelector('.dt-size')?.textContent.startsWith(size)",
                           arg=[at, size])


def add(page, word: str, at: str = "end") -> None:
    page.click(f'.pp-add[data-at="{at}"]')
    box = page.locator(".dv-ops-body input")
    box.fill(word)
    page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
    box.press("Enter")


def pick_column(page, scope: str, label: str, name: str) -> None:
    page.click(f'{scope} input[aria-label="{label}"]')
    page.keyboard.type(name)
    page.locator(".ui-option", has=page.locator(".ui-option-label", has_text=re.compile(f"^{re.escape(name)}$"))).click()


def says(page, text: str) -> None:
    page.wait_for_function("(text) => document.querySelector('.dp-preview-head')?.textContent === text", arg=text)


def apply(page, app, case_id: str, table: str, n: int) -> dict:
    """Apply the open form: the new last step of the table, once the page shows it."""
    page.locator(".pb-draft .dp-form").get_by_role("button", name=re.compile("^Apply")).click()
    page.wait_for_selector(".pb-draft", state="detached")
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 1 and now)
    page.wait_for_selector(f'li.pb[data-id="{listed[-1]["id"]}"].is-selected')
    return listed[-1]


def undo(page, app, case_id: str, table: str, n: int) -> None:
    page.keyboard.press(UNDO)
    until(lambda: len(steps(app, case_id, table)) == n)
    page.wait_for_function("(n) => document.querySelectorAll('li.pb[data-op]').length === n", arg=n)


def column(app, case_id: str, table: str, name: str, limit: int = 300) -> list:
    page = rows(app, case_id, table, limit)
    at = [col["name"] for col in page["columns"]].index(name) + 1
    return [row[at] for row in page["rows"]]


def test_a_rank_bands_a_date_part_and_an_if_else_are_each_a_board_and_each_is_undone(app, page, case_id):
    table = open_path(page, app, case_id)
    n = len(steps(app, case_id, table))

    # a window: the rank of units within each carrier
    add(page, "rank")
    page.wait_for_selector('.pb-draft form[aria-label="Rank"]')
    pick_column(page, ".pb-draft", "By", "units")
    pick_column(page, ".pb-draft", "Partition by", "carrier")
    page.click(".pb-draft .fe-title")
    page.locator(".pb-draft").get_by_label("New name").fill("units_rank")
    says(page, "Adds units_rank")
    step = apply(page, app, case_id, table, n)
    assert step["op"] == "rank" and step["params"]["col"] == "units" and step["params"]["by"] == ["carrier"] and step["params"]["name"] == "units_rank"
    shows(page, f"after {n + 1} · Rank", "24,070 × 16")
    assert page.locator(f'li.pb[data-id="{step["id"]}"] .pb-rows').inner_text() == "24,070 rows"
    top = rows(app, case_id, table, 5000, {"col": "units_rank", "op": "=", "value": 1})
    names = [col["name"] for col in top["columns"]]
    assert top["matched"] >= 8 and len({row[names.index("carrier") + 1] for row in top["rows"]}) == 8   # a first place in each of the 8 carriers
    undo(page, app, case_id, table, n)

    # bands of a number
    add(page, "bin")
    page.wait_for_selector('.pb-draft form[aria-label="Bin"]')
    pick_column(page, ".pb-draft", "Column", "units")
    page.locator(".pb-draft").get_by_label("New name").fill("units_band")
    says(page, "Adds units_band")
    step = apply(page, app, case_id, table, n)
    assert step["op"] == "bands" and step["params"]["col"] == "units"
    shows(page, f"after {n + 1} · Bin", "24,070 × 16")
    made = app.call("POST", f"/api/cases/{case_id}/nodes/{table}/histogram", {"col": "units_band", "how": "values"})
    assert 1 < len(made["bars"]) <= 6 and sum(bar["n"] for bar in made["bars"]) + made["blank"] == 24070
    undo(page, app, case_id, table, n)

    # a part of a date
    add(page, "weekday")
    page.wait_for_selector('.pb-draft form[aria-label="Date part"]')
    pick_column(page, ".pb-draft", "Columns", "ship_date")
    page.click(".pb-draft .fe-title")
    page.select_option('.pb-draft select[aria-label="Part"]', label="Year")
    page.locator(".pb-draft").get_by_label("New name").fill("ship_year")
    says(page, "Adds ship_year")
    step = apply(page, app, case_id, table, n)
    assert step["op"] == "date_part" and step["params"] == {"cols": ["ship_date"], "part": "year", "name": "ship_year"}
    assert set(column(app, case_id, table, "ship_year")) == {2026}
    undo(page, app, case_id, table, n)

    # if / else: heavy when the weight is over 50, light otherwise
    add(page, "if then")
    form = page.locator('.pb-draft form[aria-label="Case when"]')
    form.wait_for()
    form.get_by_label("New name").fill("size")
    first = form.get_by_role("group", name="When 1", exact=True)
    first.locator('input[aria-label="Condition 1: column"]').click()
    page.keyboard.type("weight")
    page.locator(".ui-option", has=page.locator(".ui-option-label", has_text=re.compile("^weight$"))).click()
    first.get_by_label("Condition 1: how to compare").select_option(label=">")
    first.get_by_label("Condition 1: value").fill("50")
    form.locator('input[aria-label="Then 1"]').fill("heavy")
    form.locator('input[aria-label="Else"]').fill("light")
    says(page, "Adds size")
    step = apply(page, app, case_id, table, n)
    assert step["op"] == "if_else" and step["params"]["otherwise"] == "light"
    assert step["params"]["cases"] == [{"where": {"col": "weight", "op": ">", "value": 50}, "then": "heavy"}]
    heavy = rows(app, case_id, table, 0, {"col": "size", "op": "=", "value": "heavy"})["matched"]
    assert heavy == rows(app, case_id, table, 0, {"col": "weight", "op": ">", "value": 50})["matched"] and 0 < heavy < 24070
    assert rows(app, case_id, table, 0, {"col": "size", "op": "=", "value": "light"})["matched"] == 24070 - heavy
    undo(page, app, case_id, table, n)

    # the one line of a form that changes cells: how many rows
    add(page, "find and replace")
    form = page.locator('.pb-draft form[aria-label="Replace"]')
    form.wait_for()
    pick_column(page, ".pb-draft", "Columns", "carrier")
    page.click(".pb-draft .fe-title")
    form.get_by_label("Find").fill("Summit parcel")
    form.get_by_label("Replace with").fill("Summit Parcel")
    says(page, "288 of 24,070 rows change")
    form.get_by_role("button", name="Cancel").click()
    page.wait_for_selector(".pb-draft", state="detached")


def test_a_join_board_says_what_matches_and_continues_in_the_joined_table(app, page, case_id):
    table = open_path(page, app, case_id)
    n = len(steps(app, case_id, table))
    before = state(app, case_id)["recipe"]["nodes"]
    lanes = next(nid for nid, node in before.items() if node["name"] == "lanes")
    add(page, "vlookup")
    form = page.locator('.pb-draft form.tf-form[data-kind="join"]')
    form.wait_for()
    assert page.locator(".pb-draft .fe-title").inner_text() == "Join"
    form.get_by_label("Table", exact=True).select_option(label="lanes")
    # the keys the two tables share are filled in
    page.wait_for_function("document.querySelectorAll('.tf-pair').length === 2")
    assert [page.input_value(f'.tf-pair >> nth={i} >> input >> nth=0') for i in (0, 1)] == ["origin_dc", "dest_region"]
    on = [{"left": "origin_dc", "right": "origin_dc"}, {"left": "dest_region", "right": "dest_region"}]
    want = app.call("POST", f"/api/cases/{case_id}/join/preview", {"left": table, "right": lanes, "on": on, "how": "left", "match": "exact"})
    fact = lambda key: int(page.locator(f'.tf-fact[data-fact="{key}"] b').inner_text().replace(",", "") or -1)  # noqa: E731
    until(lambda: fact("matched") == want["left"]["matched_rows"])
    assert fact("unmatched") == want["left"]["unmatched_rows"] == 7287 and fact("rows") == want["result_rows"] == 26262
    assert fact("matched") + fact("unmatched") == 24070
    form.get_by_role("radio", name="Inner join", exact=True).click()
    inner = app.call("POST", f"/api/cases/{case_id}/join/preview", {"left": table, "right": lanes, "on": on, "how": "inner", "match": "exact"})
    until(lambda: fact("rows") == inner["result_rows"])
    assert inner["result_rows"] == want["result_rows_by_how"]["inner"] == 18975

    form.get_by_role("button", name="Join").click()
    page.wait_for_function("document.querySelector('.dv-bar .dt-name')?.textContent.trim() !== 'shipments'")
    made = page.url.rsplit("/", 1)[1]
    node = state(app, case_id)["recipe"]["nodes"][made]
    last = steps(app, case_id, table)[-1]["id"]
    assert node["kind"] == "join" and node["inputs"] == [table, lanes] and node["at"] == [last, None]
    assert node["params"]["on"] == on and node["params"]["how"] == "inner"
    shows(page, "End", f'{inner["result_rows"]:,} × 17')
    assert len(steps(app, case_id, table)) == n   # the path of shipments is as it was
    # the graph of the joined table starts at its two tables (two lines coming together); shipments shows the joined
    # table hanging from its last node
    assert page.locator("li.fg-in .pb-title").all_inner_texts() == ["shipments", "lanes"]
    page.click(f'li.fg-in[data-table="{table}"]')
    link = page.locator(f'li.fg-out[data-table="{made}"]')
    link.wait_for()
    assert link.locator(".pb-title").inner_text().strip() == node["name"]
    assert page.locator(f'path.fg-edge[data-edge^="out:{made}:"]').count() == 1
    page.keyboard.press(UNDO)
    until(lambda: made not in state(app, case_id)["recipe"]["nodes"])
    page.wait_for_selector("li.fg-out", state="detached")


def test_a_summary_and_a_stack_continue_in_tables_of_their_own(app, page, case_id):
    # a filter first, and the summary above it: the summary reads the rows as they are before the filter
    n = len(steps(app, case_id, "n1"))
    app.call("POST", f"/api/cases/{case_id}/nodes/n1/steps", {"op": "filter", "params": {"where": {"col": "carrier", "op": "=", "value": "Summit Parcel"}, "mode": "keep"}})
    table = open_path(page, app, case_id)
    page.wait_for_function("(n) => document.querySelectorAll('li.pb[data-op]').length === n", arg=n + 1)
    anchor = steps(app, case_id, table)[n - 1]["id"]

    add(page, "group by", at=str(n))
    form = page.locator('.pb-draft form.tf-form[data-kind="group"]')
    form.wait_for()
    assert page.locator(".pb-draft .fe-title").inner_text() == "Group by"
    pick_column(page, ".pb-draft", "Group by", "carrier")
    # the numbers are of the rows at this place of the path (above the filter): all eight carriers
    page.wait_for_function("document.querySelector('.tf-fact[data-fact=rows] b')?.textContent === '8'")
    page.click(".pb-draft .fe-title")
    form.get_by_role("button", name="Aggregation", exact=True).click()
    form.get_by_label("Aggregation 2: calculation").select_option(label="Sum")
    pick_column(page, ".pb-draft", "Aggregation 2", "units")
    form.get_by_role("button", name="Group by", exact=True).click()
    page.wait_for_function("document.querySelector('.dv-bar .dt-name')?.textContent.trim() !== 'shipments'")
    made = page.url.rsplit("/", 1)[1]
    node = state(app, case_id)["recipe"]["nodes"][made]
    assert node["kind"] == "group" and node["inputs"] == [table] and node["at"] == [anchor]
    assert node["params"]["by"] == [{"col": "carrier"}] and [part["agg"] for part in node["params"]["aggs"]] == ["count", "sum"]
    shows(page, "End", "8 × 3")   # all eight carriers: the filter below does not reach it
    got = rows(app, case_id, made)
    assert sum(row[2] for row in got["rows"]) == 24070 and sum(row[3] for row in got["rows"]) == 202708
    page.keyboard.press(UNDO)
    until(lambda: made not in state(app, case_id)["recipe"]["nodes"])
    page.wait_for_function("document.querySelector('.dv-bar .dt-name')?.textContent.trim() === 'shipments'")

    # at the end of the path the form says how many rows there will be
    add(page, "summarize")
    form = page.locator('.pb-draft form.tf-form[data-kind="group"]')
    form.wait_for()
    pick_column(page, ".pb-draft", "Group by", "service_level")
    page.wait_for_function("document.querySelector('.tf-fact[data-fact=rows] b')?.textContent === '2'")
    page.click(".pb-draft .fe-title")   # closes the list of columns
    form.get_by_role("button", name="Cancel").click()
    page.wait_for_selector(".pb-draft", state="detached")

    # a stack: shipments with itself has no other table to offer but the three others; lanes under shipments by name
    add(page, "union")
    form = page.locator('.pb-draft form.tf-form[data-kind="append"]')
    form.wait_for()
    pick_column(page, ".pb-draft", "Tables", "lanes")
    page.click(".pb-draft .fe-title")
    page.wait_for_function("document.querySelector('.tf-fact[data-fact=rows] b')?.textContent === '8,903'")   # 8,882 + 21
    form.get_by_role("button", name="Union", exact=True).click()
    page.wait_for_function("document.querySelector('.dv-bar .dt-name')?.textContent.trim() !== 'shipments'")
    made = page.url.rsplit("/", 1)[1]
    node = state(app, case_id)["recipe"]["nodes"][made]
    assert node["kind"] == "append" and node["inputs"][0] == table and node["at"][0] == steps(app, case_id, table)[-1]["id"]
    shows(page, "End", "8,903 × ")
    page.keyboard.press(UNDO)
    until(lambda: made not in state(app, case_id)["recipe"]["nodes"])
