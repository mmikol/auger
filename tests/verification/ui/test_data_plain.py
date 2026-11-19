"""The workspace as a plain tool: it shows tables and applies what it is told to, and says nothing by itself.
One page: the tables on the left (a list, or the graph of tables), the graph of the table's pipeline in the middle
with the editor beside it, the table preview always under them with the column facts on demand. No tabs, no badges, no offered fixes. What is done by hand and
by keyboard here: edit a cell, tick rows and delete them, filter, sort, find and replace, remove duplicates,
merge several spellings of a value, chart a column. The join sheet reports numbers only. The panes hold at two
window sizes, light and dark."""

from __future__ import annotations

import re

import pytest

ADVICE = ("/checks", "/join/suggestions", "/similar", "/explore", "/pins", "/deck", "/notes")
SHEET = "dialog.ds-dialog[open]"


@pytest.fixture
def case_id(app):
    return app.sample_case()


@pytest.fixture
def asked(page):
    """Every request the page makes, as "METHOD url"."""
    seen: list[str] = []
    page.on("request", lambda request: seen.append(f"{request.method} {request.url}"))
    return seen


def open_data(page, app, case_id: str) -> str:
    """Open the case on its largest table (shipments) and return that table's id."""
    page.goto(f"{app.base}/#/c/{case_id}")
    page.wait_for_selector(".ag-row .ag-cell")
    assert page.locator(".dt-name").inner_text().strip() == "shipments"
    return page.url.rsplit("/", 1)[1]


def size(page) -> str:
    return " ".join(page.locator(".dt-size").inner_text().split())


def add(page, word: str) -> None:
    """The add menu at the end of the path: type, take the first match."""
    page.click('.pp-add[data-at="end"]')
    box = page.locator(".dv-ops-body input")
    box.fill(word)
    page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
    box.press("Enter")


def steps(app, case_id: str, table: str) -> list[dict]:
    return app.get(case_id, "/state")["recipe"]["nodes"][table]["steps"]


def values(app, case_id: str, table: str, col: str) -> dict:
    answer = app.call("POST", f"/api/cases/{case_id}/nodes/{table}/values", {"col": col, "limit": 200})
    return {entry["value"]: entry["n"] for entry in answer["values"]}


def cell(page, row: int, col: str):
    """The cell of a column (by its name) in a row on screen."""
    col_id = page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile(f"^{re.escape(col)}$"))).get_attribute("col-id")
    return page.locator(f'.ag-center-cols-container .ag-row[row-index="{row}"] .ag-cell[col-id="{col_id}"]')


def numbers(text: str) -> list[int]:
    return [int(part.replace(",", "")) for part in re.findall(r"\d[\d,]*", text)]


def test_the_view_shows_the_table_and_volunteers_nothing(app, page, case_id, asked):
    table = open_data(page, app, case_id)
    assert size(page) == "24,070 × 15" and page.locator(".dt-at").inner_text() == "End"
    # no tabs but the bottom dock's own two, Table | Code (dock.js; the owner asked for them 2026-11-18 18:50)
    assert page.locator("[role=tab]:not(.dk-tabs [role=tab]), .dv-panel, .dv-chart, .dp-card, .pc-badge, .pc-star, .pc-ghost, .ui-toast, .pc").count() == 0
    assert not re.search(r"issue|Explore|Next:|Deck|Notes|Pin|Steps", page.locator(".dv").inner_text())
    assert [" ".join(line.inner_text().split()) for line in page.locator(".dv-list-item").all()] == [
        "shipments 24,070 × 15", "lanes 21 × 4", "carriers 4 × 5", "dc_daily 224 × 5"]
    assert [button.inner_text().split()[0] for button in page.locator(".dv-bar > .ui-btn:not(.ui-btn-icon)").all()] == ["Tools", "Export", "Import"]
    # the graph: where the table comes from, one node per step, the end
    assert page.locator(".pb-source .pb-title").inner_text() == "File" and page.locator(".pb-source .pb-sum").inner_text() == "shipments.csv"
    assert page.locator("li.pb[data-op]").count() == len(steps(app, case_id, table))
    assert " ".join(page.locator(".pp-end").inner_text().split()) == "End 24,070 × 15"

    # the map is the other view of the same pane: the same four tables, nothing pinned on them
    page.locator(".dv-tables-top").get_by_role("radio", name="Graph").click()
    page.wait_for_selector(".dv-tables .pc-node")
    assert page.locator(".pc-node").count() == 4 and page.locator(".dv-list").count() == 0
    for gone in (".pc-badge", ".pc-star", ".pc-ghost", ".pc-pick", ".pc-bar__slot"):
        assert page.locator(gone).count() == 0, gone
    page.reload()  # the choice is kept
    page.wait_for_selector(".dv-tables .pc-node")
    page.locator(".dv-tables-top").get_by_role("radio", name="List").click()
    page.wait_for_selector(".dv-list-item")

    # the column facts, on demand: a few words until a column is picked, then that column's facts
    assert page.locator(".dt-facts").count() == 0
    page.click('.dt-head [data-act="facts"]')
    assert page.locator(".dt-facts").inner_text().strip() == "No column selected"
    page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile("^carrier$"))).click()
    page.wait_for_selector(".dp-col .dp-value")
    assert page.locator(".dp-col h2").inner_text() == "carrier"
    facts = dict(zip(page.locator(".dp-stats dt").all_inner_texts(), page.locator(".dp-stats dd").all_inner_texts()))
    assert facts["Non-null"] == "100%" and facts["Distinct"] == "8"
    top = page.locator(".dp-value").first
    assert top.locator(".dp-value-text").inner_text() == "Summit Parcel" and top.locator(".dp-value-n").inner_text() == "8,882"
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.keyboard.press("i")
    page.wait_for_selector(".dt-facts", state="detached")

    page.wait_for_load_state("networkidle")
    assert not [url for url in asked if any(part in url for part in ADVICE)]


def test_tables_are_switched_and_selected_columns_start_a_chart(app, page, case_id):
    table = open_data(page, app, case_id)
    header = lambda name: page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile(f"^{name}$")))  # noqa: E731
    spec = lambda: steps(app, case_id, table)[-1]["params"]["spec"]  # noqa: E731

    # a header's menu: Chart puts a chart board of that column at the end of the path
    header("carrier").focus()
    page.keyboard.press("Shift+F10")
    page.get_by_role("menuitem", name="Chart", exact=True).press("Enter")
    page.wait_for_selector('aside.fe[data-op="view.chart"] .cp[data-ready="true"]')   # selected: drawn in the editor
    assert steps(app, case_id, table)[-1]["op"] == "view" and (spec()["type"], spec()["x"]) == ("bar", "carrier")
    assert page.locator(".dt-grid .ag-row .ag-cell").first.is_visible()

    # Cmd/Ctrl+click adds a column, Shift+click takes every column up to it; neither sorts the rows
    header("origin_dc").click(modifiers=["ControlOrMeta"])
    header("promised_date").click(modifiers=["Shift"])
    header("carrier").click(modifiers=["ControlOrMeta"])
    page.wait_for_function("document.querySelectorAll('.ag-header-cell.cd-picked').length === 4")
    assert page.locator(".ag-header-cell[aria-sort=ascending], .ag-header-cell[aria-sort=descending]").count() == 0
    header("delivered_date").click(modifiers=["ControlOrMeta"])
    page.wait_for_function("document.querySelectorAll('.ag-header-cell.cd-picked').length === 3")
    header("carrier").click()  # a plain click starts over
    header("units").click(modifiers=["ControlOrMeta"])
    page.wait_for_function("document.querySelectorAll('.ag-header-cell.cd-picked').length === 2")
    add(page, "chart")  # a new chart board starts from the selected columns
    page.wait_for_function("document.querySelectorAll('li.pb[data-op=\"view.chart\"]').length === 2")
    assert (spec()["type"], spec()["x"], spec()["ys"]) == ("bar", "carrier", [{"agg": "sum", "col": "units"}])

    # another table: Tab reaches the list, Enter opens its path
    page.locator(".dv-list-item", has_text="lanes").focus()
    page.keyboard.press("Enter")
    page.wait_for_function("document.querySelector('.dt-size')?.textContent.startsWith('21 ×')")
    assert page.locator(".dv-bar .dt-name").inner_text().strip() == "lanes"
    assert page.locator(".dv-list-item[aria-current=true]").inner_text().split()[0] == "lanes"
    assert page.locator('li.pb[data-op="view.chart"]').count() == 0

    # a table made from this one: its graph starts at the table it reads, and a click goes there
    add(page, "transpose")
    page.wait_for_function("document.querySelector('li.fg-in .pb-title')?.textContent === 'lanes'")
    # in the list it stands one level in, right under the table it is made from, with the icon of its kind
    listed = page.locator(".dv-list > li").evaluate_all("els => els.map((el) => [el.querySelector('.dv-list-name').textContent, el.dataset.depth])")
    assert listed[[name for name, _ in listed].index("lanes") + 1][1] == "1"
    made = page.locator(".dv-list-item[aria-current=true]").inner_text().split()[0]
    assert made != "lanes" and page.locator(".pb-source .pb-title").inner_text() != "File"
    page.locator("li.fg-in").click()
    page.wait_for_function("document.querySelector('.dv-bar .dt-name')?.textContent.trim() === 'lanes'")


def test_a_cell_is_edited_and_rows_are_ticked_and_deleted_by_keyboard(app, page, case_id, asked):
    table = open_data(page, app, case_id)
    before = len(steps(app, case_id, table))
    cell(page, 0, "carrier").click()
    page.keyboard.type("Zed Carrier")
    page.keyboard.press("Enter")
    page.wait_for_function("n => document.querySelectorAll('li.pb[data-op]').length === n", arg=before + 1)
    assert cell(page, 0, "carrier").inner_text() == "Zed Carrier"
    assert steps(app, case_id, table)[-1]["op"] == "edit_cells"
    assert values(app, case_id, table, "carrier")["Zed Carrier"] == 1
    assert page.locator(".ui-toast button", has_text=re.compile("Change")).count() == 0  # nothing is offered afterwards

    # Enter moved down to the second row: tick it and the next one, then delete both
    page.wait_for_function("document.activeElement && document.activeElement.closest('.ag-row[row-index=\"1\"]')")
    page.keyboard.press("Shift+Space")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Shift+Space")
    page.wait_for_function("document.querySelector('.dt-ticked span')?.textContent.trim() === '2 rows'")
    assert page.locator('.cd-tick-box[aria-checked="true"]').count() == 2
    page.keyboard.press("Control+Backspace")
    page.wait_for_function("document.querySelector('.dt-size')?.textContent.startsWith('24,068 ×')")
    page.wait_for_selector(".dt-ticked", state="detached")
    last = steps(app, case_id, table)[-1]
    assert last["op"] == "delete_rows" and len(last["params"]["rids"]) == 2

    # with nothing ticked the same key deletes the row the keyboard is on; a click on a box ticks too
    page.wait_for_load_state("networkidle")
    page.locator('.ag-row[row-index="4"] .cd-tick').click()
    page.wait_for_selector(".dt-ticked")
    page.locator('.ag-row[row-index="6"] .cd-tick').click(modifiers=["Shift"])
    page.wait_for_function("document.querySelector('.dt-ticked span')?.textContent.trim() === '3 rows'")
    page.locator(".dt-ticked").get_by_role("button", name="Clear").click()
    page.wait_for_selector(".dt-ticked", state="detached")
    cell(page, 0, "carrier").click()
    page.keyboard.press("Control+Backspace")
    page.wait_for_function("document.querySelector('.dt-size')?.textContent.startsWith('24,067 ×')")
    assert not [url for url in asked if any(part in url for part in ADVICE)]


def test_rows_are_filtered_and_sorted_and_duplicates_removed_by_keyboard(app, page, case_id):
    table = open_data(page, app, case_id)
    before = len(steps(app, case_id, table))

    # filter: the cell's menu by keyboard; its Keep is a preview filter chip (SPEC 37: only the table below), and Save
    # as step, pressed with Enter, makes the Filter step
    cell(page, 0, "carrier").click()
    page.keyboard.press("Shift+F10")
    page.get_by_role("menuitem", name=re.compile("^Keep ")).press("Enter")
    page.wait_for_selector(".dt-filters .dt-chip")
    page.wait_for_function("(document.querySelector('.dt-filters .dt-filters-n')?.textContent || '').trim().startsWith('8,882 of ')")
    assert len(steps(app, case_id, table)) == before
    page.focus('.dt-filters [data-act="save-step"]')
    page.keyboard.press("Enter")
    page.wait_for_function("document.querySelector('.dt-size')?.textContent.startsWith('8,882 ×')")
    assert steps(app, case_id, table)[-1]["op"] == "filter"
    assert values(app, case_id, table, "carrier") == {"Summit Parcel": 8882}

    # sort: Enter on a column header
    region = page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile("^dest_region$")))
    region.focus()
    page.keyboard.press("Enter")
    page.wait_for_function("el => el.getAttribute('aria-sort') === 'ascending'", arg=region.element_handle())
    page.keyboard.press("Enter")
    page.wait_for_function("el => el.getAttribute('aria-sort') === 'descending'", arg=region.element_handle())
    page.wait_for_function("document.querySelector('.ag-center-cols-container .ag-row[row-index=\"0\"]') !== null")

    # remove duplicates: from the add menu (/ on the path), applied with Enter
    page.locator(".pp-end").focus()
    page.keyboard.press("/")
    page.wait_for_function("document.activeElement.matches('.dv-ops-body input')")
    page.keyboard.type("remove duplicates")
    page.keyboard.press("Enter")
    page.wait_for_selector(".pb-draft .dp-form")
    form = page.locator(".dp-form")
    form.get_by_role("combobox").first.focus()
    page.keyboard.type("carrier")
    page.keyboard.press("Enter")
    page.wait_for_function("document.querySelector('.dp-preview-head')?.textContent.includes('8,881 of 8,882')")
    form.get_by_role("button", name=re.compile("^Apply")).press("Enter")
    page.wait_for_function("document.querySelector('.dt-size')?.textContent.startsWith('1 ×')")
    assert [step["op"] for step in steps(app, case_id, table)[before:]] == ["filter", "dedupe"]


def test_text_is_found_and_replaced_and_spellings_are_merged_by_keyboard(app, page, case_id):
    table = open_data(page, app, case_id)
    before = values(app, case_id, table, "carrier")
    assert before["Kestrel Logisitcs"] == 77

    # find and replace: the column's menu by keyboard
    carrier = page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile("^carrier$")))
    carrier.focus()
    page.keyboard.press("Shift+F10")
    page.get_by_role("menuitem", name=re.compile("^Replace")).press("Enter")
    form = page.locator(".dp-form")
    form.get_by_label("Find", exact=True).fill("Kestrel Logisitcs")
    form.get_by_label("Replace with").fill("Kestrel Logistics")
    page.wait_for_function("document.querySelector('.dp-preview-head')?.textContent.includes('77 of 24,070')")
    form.get_by_label("Replace with").press("Enter")
    page.wait_for_selector(".pb-draft", state="detached")   # applied: the new node is selected, its own form beside it
    now = values(app, case_id, table, "carrier")
    assert "Kestrel Logisitcs" not in now and now["Kestrel Logistics"] == before["Kestrel Logistics"] + 77

    # merge values: open the column's facts, tick two spellings, Merge into the commoner one
    page.click('.dt-head [data-act="facts"]')
    carrier.click()
    page.wait_for_selector(".dp-col .dp-value")
    for spelling in ("Summit parcel", "Summit Parcel"):
        box = page.get_by_role("checkbox", name=f"Tick {spelling}", exact=True)
        box.focus()
        page.keyboard.press("Space")
    assert page.locator(".dp-values-bar").inner_text().startswith("2 ticked")
    page.locator(".dp-values-bar").get_by_role("button", name="Merge into…").press("Enter")
    into = page.get_by_label("New value")
    assert into.input_value() == "Summit Parcel"
    into.press("Enter")
    page.wait_for_function(
        "[...document.querySelectorAll('.dp-value')].some(li => li.querySelector('.dp-value-text').textContent === 'Summit Parcel'"
        " && li.querySelector('.dp-value-n').textContent === '9,170')")
    last = steps(app, case_id, table)[-1]
    assert last["op"] == "map_values" and last["params"] == {"col": "carrier", "map": {"Summit parcel": "Summit Parcel"}}
    now = values(app, case_id, table, "carrier")
    assert "Summit parcel" not in now and now["Summit Parcel"] == 8882 + 288


def test_the_join_sheet_reports_numbers_and_offers_nothing(app, page, case_id, asked):
    # the sheet of a join that is there already: the pencil of its source card
    on = [{"left": "origin_dc", "right": "origin_dc"}, {"left": "dest_region", "right": "dest_region"}]
    made = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "join", "inputs": ["n1", "n2"], "params": {"on": on, "how": "left", "match": "exact"}})["id"]
    page.goto(f"{app.base}/#/c/{case_id}/t/{made}")
    page.click(".pb-source .pb-tools button")
    page.wait_for_selector(f"{SHEET} .ds-report-body:not(.is-stale) .ds-facts")
    rows = {row.locator("th").inner_text(): numbers(row.inner_text()) for row in page.locator(f"{SHEET} .ds-facts tbody tr").all()}
    assert list(rows) == ["Rows", "Matched", "Unmatched", "Null keys", "Duplicate keys"]
    assert rows["Rows"] == [24070, 21]
    for side in (0, 1):
        assert rows["Matched"][side] + rows["Unmatched"][side] == rows["Rows"][side]
    assert rows["Unmatched"][0] == 7287  # "Reno NV" in shipments is written "Reno, NV" in lanes
    result = numbers(page.locator(f"{SHEET} .ds-result").inner_text())
    assert rows["Duplicate keys"][1] > 0  # so shipments rows repeat: the result says by how many
    assert result == [26262, len(page.locator(f"{SHEET} .ds-sample thead th").all()), 26262 - 24070]

    sheet = page.locator(SHEET)
    for gone in (".ds-offers", ".ds-fix", ".ds-warnings", ".ds-relation"):
        assert sheet.locator(gone).count() == 0, gone
    assert sheet.get_by_role("button", name=re.compile("Change|Add up|Treat")).count() == 0
    assert not re.search(r"Almost|Closest|likely|should", sheet.inner_text())
    page.wait_for_load_state("networkidle")
    assert not [url for url in asked if any(part in url for part in ADVICE)]


@pytest.mark.parametrize("width,height,dark", [(1440, 900, False), (1100, 700, True)])
def test_the_panes_hold_at_this_window_size(app, new_page, case_id, width, height, dark):
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": height})
    open_data(page, app, case_id)
    assert page.evaluate("getComputedStyle(document.documentElement).colorScheme.includes('dark') || document.documentElement.dataset.theme === 'dark'"
                         " || matchMedia('(prefers-color-scheme: dark)').matches") == dark

    box = lambda selector: page.evaluate(  # noqa: E731
        "s => { const r = document.querySelector(s).getBoundingClientRect(); return [r.x, r.y, r.width, r.height].map(Math.round); }", selector)
    fits = lambda selector: page.evaluate("s => { const el = document.querySelector(s); return el.scrollWidth <= el.clientWidth; }", selector)  # noqa: E731
    assert page.evaluate("document.documentElement.scrollWidth") == width
    tables, path, preview = box(".dv-tables"), box(".dv-path"), box(".dv-preview")
    assert tables[0] == 0 and tables[2] + 1 + path[2] == width and preview[2] == path[2]
    assert path[3] >= 120 and preview[3] >= 200 and box(".dt-grid")[3] >= 140 and fits(".dt-head") and fits(".dv-bar")
    assert path[1] + path[3] + 1 == preview[1]  # the preview sits right under the path

    # a chart and an open step form keep inside the editor beside the graph, above the preview, which stays on screen
    add(page, "chart")
    page.wait_for_selector('aside.fe[data-op="view.chart"] .cp-wells')
    chart = box("aside.fe")
    add(page, "filter rows")
    page.wait_for_selector(".pb-draft .dp-form")
    for card in (chart, box("aside.fe.pb-draft")):
        assert card[0] >= path[0] and card[0] + card[2] <= path[0] + path[2] and card[1] + card[3] <= box(".dv-preview")[1], card
    graph = box(".fg-view")
    assert graph[2] >= 240 and graph[0] + graph[2] <= chart[0]   # the graph keeps room on the left of the editor
    assert box(".dv-preview")[3] >= 200 and page.evaluate("document.documentElement.scrollWidth") == width
    page.keyboard.press("Escape")

    # the preview is under the view, always: no button puts it elsewhere; its header fits
    assert page.locator('.dt-head [data-act="dock"]').count() == 0 and page.locator(".dv-main-bottom").count() == 1
    assert page.locator(".dt-head [data-act='facts']").is_visible() and fits(".dt-head")

    # the tables are dragged wider and the path gives way
    handle = page.locator(".dv-tables + .ui-pane-handle").bounding_box()
    page.mouse.move(handle["x"] + handle["width"] / 2, handle["y"] + 60)
    page.mouse.down()
    page.mouse.move(handle["x"] + handle["width"] / 2 + 100, handle["y"] + 60, steps=5)
    page.mouse.up()
    wider = tables[2] + 100   # from its start (1440 / 6, from 200 to 240)
    page.wait_for_function("w => document.querySelector('.dv-tables').getBoundingClientRect().width === w", arg=wider)
    assert wider + 1 + box(".dv-main")[2] == width and page.evaluate("document.documentElement.scrollWidth") == width
