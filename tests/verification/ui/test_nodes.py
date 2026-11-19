"""The nodes of the Flow view as the nodes agent left them (SPEC 25), on the practice EDA, in the browser:

- Undo right after a node was applied in the middle asks nothing about the node it takes back (no 404; the page
  fixture fails a test on any 4xx answer).
- A new chart says it is ready only once it is drawn: a click aimed at once picks its bar.
- The growth mark: a left join that repeats rows of its first table shows it, a right join does not.
- The list of tables: a lookup, a series and a Python table stand with their icons; the lookup one level in under
  the table it reads; choosing it shows its graph.
- The command palette offers the other view, Fit and what the selected node can do, and does it; the keys list
  names Fit, Select row, Delete selected rows and Apply form.
- A named value of kind column is picked in a column field and sent as "{name}".
- A node's line is terse: the settings, not its name again; a made table's start says where its rows come from.

Expected numbers are worked out here from the exported CSV with the csv module.
"""

from __future__ import annotations

import csv
import io
import re
import urllib.request

import pytest

from tests.verification.ui import steps as do

UNDO = do.UNDO


@pytest.fixture
def case_id(app):
    return app.sample_case()


def post(app, case_id, path, body):
    return app.call("POST", f"/api/cases/{case_id}{path}", body)


def export(app, case_id: str, table: str) -> list[dict]:
    request = urllib.request.Request(f"{app.base}/api/cases/{case_id}/nodes/{table}/export?format=csv", headers={"X-Auger": "1"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return list(csv.DictReader(io.StringIO(answer.read().decode("utf-8-sig"))))


def blur(page) -> None:
    page.evaluate("document.activeElement && document.activeElement.blur()")


def palette(page, text: str, title: str) -> None:
    blur(page)
    page.keyboard.press("ControlOrMeta+k")
    field = page.locator("dialog.palette input")
    field.wait_for()
    field.fill(text)
    page.locator(".palette-row", has=page.locator(".palette-title", has_text=re.compile(f"^{re.escape(title)}$"))).first.click()
    page.wait_for_selector("dialog.palette[open]", state="detached")


def test_undo_right_after_a_node_in_the_middle_asks_nothing_about_it(app, page, case_id):
    table = do.open_case(page, app, case_id, "n1")
    before = do.steps_of(app, case_id, table)
    for _ in range(3):   # three times: the race was there 3 of 3 runs before (defects-close 5, defects-forms 3)
        do.add(page, "sort", at="1")   # between the two steps of shipments
        form = do.form(page, "Sort")
        do.pick_column(page, ".pb-draft", "Sort column 1", "units")
        form.get_by_role("button", name=re.compile("^Apply")).click()
        page.wait_for_selector(".pb-draft", state="detached")
        new = do.until(lambda: (now := do.steps_of(app, case_id, table)) and len(now) == len(before) + 1 and now[1])
        page.wait_for_selector(f'li.pb[data-id="{new["id"]}"].is-selected')
        blur(page)
        page.keyboard.press(UNDO)   # at once, while the preview may still be asking for the rows at the new node
        page.wait_for_selector(f'li.pb[data-id="{new["id"]}"]', state="detached")
        do.until(lambda: len(do.steps_of(app, case_id, table)) == len(before))
        page.wait_for_selector(".ag-row .ag-cell")
        page.wait_for_load_state("networkidle")


def test_a_new_chart_is_ready_once_drawn_and_a_click_at_once_picks_a_bar(app, page, case_id):
    do.open_case(page, app, case_id, "n1")
    rows = export(app, case_id, "n1")
    page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile("^carrier$"))).click()
    do.add(page, "chart")
    page.wait_for_selector('aside.fe .cp[data-ready="true"]')
    # ready means drawn: the canvas is there and the bars can be found where they are drawn, at once
    at = page.evaluate("""() => {
        const host = document.querySelector('aside.fe .cp-stage .cd-echart-canvas');
        const [x, y] = echarts.getInstanceByDom(host).convertToPixel({ seriesIndex: 0 }, [0, 0]);
        const box = host.getBoundingClientRect();
        return [box.left + x, box.top + y - 12];
    }""")
    page.mouse.click(*at)
    page.wait_for_selector("aside.fe .cp-mark")
    counts = {}
    for row in rows:
        name = " ".join(row["carrier"].split())
        counts[name] = counts.get(name, 0) + 1
    first = max(counts, key=lambda name: (counts[name], name))   # a bar chart of counts, largest first
    assert page.inner_text("aside.fe .cp-mark-name") == f"carrier: {first}"


def test_the_growth_mark_only_where_rows_of_the_first_table_repeat(app, page, case_id):
    lanes = export(app, case_id, "n2")
    shipments = export(app, case_id, "n1")
    on = [{"left": "origin_dc", "right": "origin_dc"}]
    left = post(app, case_id, "/nodes", {"kind": "join", "inputs": ["n1", "n2"], "params": {"on": on}})["id"]
    right = post(app, case_id, "/nodes", {"kind": "join", "inputs": ["n1", "n2"], "params": {"on": on, "how": "right"}})["id"]
    per_origin = {}
    for lane in lanes:
        per_origin[lane["origin_dc"]] = per_origin.get(lane["origin_dc"], 0) + 1
    joined = sum(per_origin.get(row["origin_dc"], 1) for row in shipments)   # a left join: every shipment, once per lane of its origin
    assert joined > len(shipments)
    do.open_case(page, app, case_id, left)
    page.wait_for_function("(n) => document.querySelector('li.pb-source .pb-rows')?.textContent === n", arg=f"{joined:,} rows")
    assert page.locator("li.pb-source .pb-grew").get_attribute("aria-label") == "Repeated rows"
    do.open_case(page, app, case_id, right)
    page.wait_for_selector("li.pb-source .pb-rows")
    assert page.locator("li.pb-source .pb-grew").count() == 0


def test_the_list_shows_made_tables_with_their_kind_under_what_they_read(app, page, case_id):
    lookup = post(app, case_id, "/nodes", {"kind": "lookup", "inputs": ["n1", "n3"],
                                           "params": {"cols": ["carrier"], "key": "Carrier Name", "value": "Carrier Code"}})["id"]
    series = post(app, case_id, "/nodes", {"kind": "sequence", "inputs": [], "params": {"what": "numbers", "from": "1", "to": "10"}})["id"]
    code = post(app, case_id, "/nodes", {"kind": "python", "inputs": ["n3"], "params": {"code": "def node(df):\n    return df"}})["id"]
    do.open_case(page, app, case_id, "n1")
    listed = page.locator(".dv-list > li").evaluate_all(
        "els => els.map((el) => [el.querySelector('button').dataset.table, el.querySelector('button').dataset.kind, el.dataset.depth])")
    order = [t for t, _, _ in listed]
    assert listed[order.index("n1") + 1] == [lookup, "lookup", "1"]       # under shipments, the table it reads first
    assert listed[order.index("n3") + 1] == [code, "python", "1"]          # under carriers
    assert listed[-1] == [series, "sequence", "0"]                         # reads no table: after the files and theirs
    for table in (lookup, series, code):
        assert page.locator(f'.dv-list-item[data-table="{table}"] .dv-list-icon').count() == 1
    # choosing one shows its graph: the tables it reads come in from the left, its start says where the rows come from
    page.click(f'.dv-list-item[data-table="{lookup}"]')
    page.wait_for_function("(t) => location.hash.endsWith('/' + t)", arg=lookup)
    page.wait_for_selector('li.fg-in[data-table="n1"]')
    page.wait_for_selector('li.fg-in[data-table="n3"]')
    assert page.locator("li.pb-source .pb-title").inner_text() == "Map from table"
    assert page.locator("li.pb-source .pb-sum").inner_text().startswith("Map carrier from carriers")


def test_the_palette_and_the_keys_list_reach_the_nodes(app, page, case_id):
    table = do.open_case(page, app, case_id, "n1")
    steps = do.steps_of(app, case_id, table)
    second = steps[1]
    do.select(page, second)
    palette(page, "turn off", "Turn off node")
    page.wait_for_selector(f'li.pb[data-id="{second["id"]}"].is-off')
    do.until(lambda: do.steps_of(app, case_id, table)[1].get("enabled") is False)
    palette(page, "turn on", "Turn on node")
    page.wait_for_selector(f'li.pb[data-id="{second["id"]}"]:not(.is-off)')
    palette(page, "earlier", "Move node earlier")
    do.until(lambda: do.steps_of(app, case_id, table)[0]["id"] == second["id"])
    palette(page, "map view", "Map view")
    page.wait_for_selector('section.dv-path[data-view="map"]')
    palette(page, "flow view", "Flow view")
    page.wait_for_selector('section.dv-path[data-view="flow"] .pp-end')
    palette(page, "hide tables", "Hide tables")
    page.wait_for_selector(".dv-tables", state="detached")
    palette(page, "show tables", "Show tables")
    page.wait_for_selector(".dv-tables")
    # the words of other tools find the formal names
    blur(page)
    page.keyboard.press("ControlOrMeta+k")
    page.locator("dialog.palette input").fill("melt")
    page.wait_for_function("document.querySelector('dialog.palette .palette-title')?.textContent === 'Unpivot'")
    page.keyboard.press("Escape")
    page.wait_for_selector("dialog.palette[open]", state="detached")
    # the keys list
    blur(page)
    page.keyboard.press("?")
    page.wait_for_selector(".keys-grid")
    listed = page.locator(".keys-row span:first-child").all_inner_texts()
    for label in ("Fit", "Select row", "Delete selected rows", "Apply form", "Tables", "Rename table", "Edit node", "Delete node", "Add"):
        assert label in listed, label
    assert not [label for label in listed if re.search(r"\b(board|path|case)s?\b", label, re.I)]


def test_a_named_value_of_kind_column_is_picked_in_a_column_field(app, page, case_id):
    app.call("PUT", f"/api/cases/{case_id}/values/measure", {"kind": "column", "value": "units"})
    table = do.open_case(page, app, case_id, "n1")
    do.add(page, "rank")
    form = do.form(page, "Rank")
    form.locator('[data-act="values"]').first.click()
    page.get_by_role("menuitem", name=re.compile("measure")).click()
    page.wait_for_selector(".pb-draft .nv-chip")
    form.get_by_role("button", name=re.compile("^Apply")).click()
    page.wait_for_selector(".pb-draft", state="detached")
    made = do.until(lambda: (now := do.steps_of(app, case_id, table)) and now[-1]["op"] == "rank" and now[-1])
    assert made["params"]["col"] == "{measure}"
