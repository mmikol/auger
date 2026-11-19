"""The Flow view: a table's pipeline as a graph of nodes with the table preview always under it (practice EDA,
shipments).

A filter, a computed column and a chart are added from the add menu; a bar selected in the chart and Keep makes
a preview filter chip, Save as step puts a filter node right after it and the preview shrinks to those rows; a click on a node shows the table as it
leaves that node, read only, and opens its form, chart or view in the editor beside the graph; nodes are
moved, switched off and deleted, and each is undone; a reload brings back the graph and the preview at the end.
The preview's divider and the editor's divider are dragged and stay after a reload; a chart that is not
selected is not drawn and asks for nothing. A join shows its two inputs coming together, a split two tables
going apart. "+" on a link puts a node there. Arrows walk the graph, Enter edits, Delete removes, Cmd+C /
Cmd+V copy and paste, Cmd+Z / Shift+Cmd+Z undo and redo. The canvas pans, zooms and fits; 200 nodes stay
smooth (measured). Map | Flow switch the view and the preview stays where it is."""

from __future__ import annotations

import re
import time

import pytest

from tests.verification.ui import code_box
from tests.verification.ui import steps as S
from tests.verification.ui.chips import save_as_step
from tests.verification.ui.steps import BOARD, REDO, UNDO, board, editor, pick_column, until

JOIN_ON = [{"left": "origin_dc", "right": "origin_dc"}, {"left": "dest_region", "right": "dest_region"}]


@pytest.fixture
def case_id(app):
    return app.sample_case()


def open_path(page, app, case_id: str, table: str = "") -> str:
    page.goto(f"{app.base}/#/c/{case_id}" + (f"/t/{table}" if table else ""))
    page.wait_for_selector(".ag-row .ag-cell")
    if not table:
        assert page.locator(".dv-bar .dt-name").inner_text().strip() == "shipments"
    return page.url.rsplit("/", 1)[1]


def steps(app, case_id: str, table: str) -> list[dict]:
    return app.get(case_id, "/state?wait=1")["recipe"]["nodes"][table]["steps"]


def ops(page) -> list[str]:
    return page.locator(BOARD).evaluate_all("els => els.map((el) => el.dataset.op)")


def size(page) -> str:
    return " ".join(page.locator(".dt-size").inner_text().split())


def shows(page, at: str, rows: str) -> None:
    page.wait_for_function("([at, rows]) => document.querySelector('.dt-at')?.textContent === at && document.querySelector('.dt-size')?.textContent.startsWith(rows)",
                           arg=[at, rows])


def add(page, word: str, at: str = "end") -> None:
    S.add(page, word, at)


def box(page, selector: str) -> dict:
    return page.locator(selector).bounding_box()


def drag(page, selector: str, dx: int, dy: int) -> None:
    S.drag(page, selector, dx, dy)


def label_of(app, op: str) -> str:
    return next(step["label"] for step in app.call("GET", "/api/catalog")["steps"] if step["op"] == op)


def post_step(app, case_id: str, table: str, body: dict) -> dict:
    return app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", body)


def test_nodes_are_added_a_bar_is_kept_and_everything_is_undone_and_survives_a_reload(app, page, case_id):
    table = open_path(page, app, case_id)
    start = [step["op"] for step in steps(app, case_id, table)]
    n = len(start)
    filter_name, formula_name = label_of(app, "filter"), label_of(app, "formula")
    assert ops(page) == start
    assert page.locator(".dt-at").inner_text() == "End" and size(page) == "24,070 × 15"
    assert page.locator(".dv-panel, .dp-steps, [role=tab]:not(.dk-tabs [role=tab])").count() == 0  # the graph is the list of steps (the dock's Table | Code tabs aside)
    assert page.locator("aside.fe").count() == 0  # nothing selected: no editor

    # a filter node: carrier is Summit Parcel
    add(page, "filter rows")
    form = page.locator(".pb-draft .dp-form")
    form.wait_for()
    assert page.locator("li.fg-ghost").count() == 1  # the node that is being added stands in the graph
    pick_column(page, ".pb-draft", "Condition 1: column", "carrier")
    form.get_by_label("Condition 1: value").fill("Summit Parcel")
    page.wait_for_function("document.querySelector('.dp-preview-head')?.textContent.includes('15,188 of 24,070')")
    form.get_by_role("button", name=re.compile("^Apply")).click()
    page.wait_for_selector(".pb-draft", state="detached")
    shows(page, f"after {n + 1} · {filter_name}", "8,882 × 15")  # the new node is selected
    assert ops(page) == start + ["filter"] and page.locator("li.fg-ghost").count() == 0
    filter_id = steps(app, case_id, table)[-1]["id"]
    card = page.locator(board(filter_id))
    assert card.locator(".pb-title").inner_text() == filter_name
    assert "Summit Parcel" in card.locator(".pb-sum").get_attribute("title") and card.locator(".pb-rows").inner_text() == "8,882 rows"

    # a computed column, with / at the end
    page.keyboard.press("Escape")
    page.locator(".pp-end").click()
    page.keyboard.press("/")
    page.wait_for_function("document.activeElement.matches('.dv-ops-body input')")  # the keyboard is in the box at once
    page.keyboard.type("calculated column")
    page.keyboard.press("Enter")
    form = page.locator(".pb-draft .dp-form")
    form.get_by_label("New name").fill("cost_per_unit")
    code_box.Box(form.locator(".ce").first).fill("freight_cost / units")   # the formula box: a code editor
    form.get_by_role("button", name=re.compile("^Apply")).click()
    page.wait_for_selector(".pb-draft", state="detached")
    shows(page, f"after {n + 2} · {formula_name}", "8,882 × 16")
    page.keyboard.press("Escape")
    shows(page, "End", "8,882 × 16")

    # a chart node: rows by dest_region; the first bar, Keep
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url) if request.url.endswith("/charts/data") else None)
    add(page, "chart")
    page.wait_for_selector(f'{BOARD}[data-op="view.chart"].is-selected')
    page.wait_for_selector('aside.fe[data-op="view.chart"] .cp-wells')
    chart_id = steps(app, case_id, table)[-1]["id"]
    chart = editor(chart_id)
    assert steps(app, case_id, table)[-1]["params"]["type"] == "chart"
    pick_column(page, chart, "X", "dest_region")
    page.wait_for_selector(f'{chart} .cp[data-ready="true"]')
    until(lambda: steps(app, case_id, table)[-1]["params"]["spec"].get("x") == "dest_region")  # saved in the step
    page.focus(f"{chart} .cp-stage .cd-echart-canvas")
    page.keyboard.press("Home")
    page.keyboard.press("Enter")
    page.wait_for_selector(f"{chart} .cp-mark")
    label = page.inner_text(f"{chart} .cp-mark-name")
    assert label.startswith("dest_region: ")
    region = label.split(": ", 1)[1]
    drawn = len(asked)
    page.click(f'{chart} [data-act="keep"]')   # a preview filter chip (SPEC 37): nothing added until Save as step
    page.wait_for_selector(".dt-filters .dt-chip")
    assert len(steps(app, case_id, table)) == n + 3
    save_as_step(page)
    until(lambda: len(steps(app, case_id, table)) == n + 4)
    made = steps(app, case_id, table)
    assert [step["op"] for step in made[n:]] == ["filter", "formula", "view", "filter"]  # right after the chart
    assert made[-1]["params"] == {"where": {"col": "dest_region", "op": "=", "value": region}, "mode": "keep"}
    kept = app.get(case_id, "/state?wait=1")["nodes"][table]["rows"]
    assert 0 < kept < 8882
    shows(page, f"after {n + 4} · {filter_name}", f"{kept:,} × 16")  # the new node is selected: the preview shrank to its rows
    assert page.locator(".dt-readonly").count() == 0  # the last node: the end, hand edits allowed
    assert page.locator(board(made[-1])).get_attribute("class").count("is-selected") == 1
    page.wait_for_selector(f"{chart}", state="detached")  # the editor now holds the new node, not the chart
    page.wait_for_timeout(600)
    assert len(asked) == drawn, "a node after the chart must not make the chart ask again"

    # a click on a node shows the table as it leaves that node, read only, and opens its form beside the graph
    first = steps(app, case_id, table)[0]
    page.locator(BOARD).nth(0).locator(".pb-title").click()
    shows(page, f"after 1 · {page.locator(BOARD).nth(0).locator('.pb-title').inner_text()}", "24,070 × 15")
    assert page.locator(".dt-readonly").inner_text() == "Read only"
    page.wait_for_selector(f"{editor(first)} .pb-body .dp-form")
    page.wait_for_function("document.activeElement?.matches('li.pb.is-selected')")  # the keyboard stays on the graph
    page.locator(board(filter_id) + " .pb-title").click()
    shows(page, f"after {n + 1} · {filter_name}", "8,882 × 15")
    page.wait_for_selector(f"{editor(filter_id)} .dp-form")
    page.wait_for_function("document.activeElement?.matches('li.pb.is-selected')")
    page.keyboard.press("Escape")
    shows(page, "End", f"{kept:,} × 16")
    assert page.locator(".dt-readonly").count() == 0 and page.locator("aside.fe").count() == 0
    assert len(asked) == drawn

    # one node is switched off on the node itself, and Undo switches it back on
    last = made[-1]["id"]
    page.locator(board(last) + " .pb-tools .ui-switch").click()
    until(lambda: steps(app, case_id, table)[-1].get("enabled") is False)
    page.wait_for_selector(board(last) + ".is-off")
    shows(page, "End", "8,882 × 16")
    assert len(asked) == drawn
    page.keyboard.press(UNDO)
    until(lambda: steps(app, case_id, table)[-1].get("enabled") is not False)
    shows(page, "End", f"{kept:,} × 16")
    page.keyboard.press(REDO)
    until(lambda: steps(app, case_id, table)[-1].get("enabled") is False)
    page.keyboard.press(UNDO)
    until(lambda: steps(app, case_id, table)[-1].get("enabled") is not False)

    # two nodes change places (Alt+Right on the selected node), and Undo puts them back
    order = [step["id"] for step in made]
    page.locator(board(chart_id) + " .pb-title").click()
    page.keyboard.press("Alt+ArrowRight")
    until(lambda: [step["id"] for step in steps(app, case_id, table)] == order[:-2] + [order[-1], order[-2]])
    page.wait_for_function("id => [...document.querySelectorAll('li.pb[data-op]')].pop().dataset.id === id", arg=chart_id)
    page.keyboard.press(UNDO)
    until(lambda: [step["id"] for step in steps(app, case_id, table)] == order)

    # Right / Left walk the nodes, Backspace deletes the selected one, Undo brings it back
    page.locator(board(chart_id) + " .pb-title").click()
    page.keyboard.press("ArrowRight")
    page.wait_for_selector(board(last) + ".is-selected")
    page.keyboard.press("ArrowLeft")
    page.wait_for_selector(board(chart_id) + ".is-selected")
    page.keyboard.press("ArrowRight")
    page.wait_for_selector(board(last) + ".is-selected")
    page.keyboard.press("Backspace")
    until(lambda: len(steps(app, case_id, table)) == n + 3)
    shows(page, "End", "8,882 × 16")
    page.click('.ui-toast button:has-text("Undo")')
    until(lambda: [step["id"] for step in steps(app, case_id, table)] == order)
    shows(page, "End", f"{kept:,} × 16")

    # a reload: the graph, and the preview at the end; the chart is as it was left once its node is selected
    page.locator(BOARD).nth(0).locator(".pb-title").click()
    page.wait_for_selector(".dt-readonly")
    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    page.wait_for_selector(board(chart_id))
    assert ops(page) == start + ["filter", "formula", "view.chart", "filter"]
    shows(page, "End", f"{kept:,} × 16")
    assert page.locator(".pb.is-selected").count() == 0 and page.locator(".pp-end.is-selected").count() == 1
    S.select(page, chart_id)
    page.wait_for_selector(f'{chart} .cp[data-ready="true"]')
    assert page.locator(f'{chart} input[aria-label="X"]').input_value() == "dest_region"


def test_the_preview_and_the_editor_are_dragged_and_stay_and_a_chart_that_is_not_selected_asks_nothing(app, page, case_id):
    table = open_path(page, app, case_id)
    handle = '.ui-pane-handle[aria-label="Resize the table"]'
    before = box(page, ".dv-preview")["height"]
    drag(page, handle, 0, -120)
    page.wait_for_function("h => Math.abs(document.querySelector('.dv-preview').getBoundingClientRect().height - h) <= 2", arg=before + 120)
    drag(page, handle, 0, 2000)  # never smaller than its header, the column names and about four rows
    least = box(page, ".dv-preview")["height"]
    assert 190 <= least <= 230
    assert page.locator(".dv-preview .ag-center-cols-container .ag-row").count() >= 3
    drag(page, handle, 0, -100)
    kept = box(page, ".dv-preview")["height"]

    # the preview is under the view and nowhere else: no way to dock it to the right
    assert page.locator('.dt-head [data-act="dock"]').count() == 0
    view, preview = box(page, ".dv-path"), box(page, ".dv-preview")
    assert preview["y"] >= view["y"] + view["height"] and abs(preview["width"] - view["width"]) <= 1

    # a chart: its body fills the editor; the editor's divider is dragged, never narrower than its least
    add(page, "chart")
    page.wait_for_selector('aside.fe[data-op="view.chart"] .cp-wells')
    chart_id = steps(app, case_id, table)[-1]["id"]
    chart = editor(chart_id)
    side = '.ui-pane-handle[aria-label="Resize the editor"]'
    wide = box(page, "aside.fe")["width"]
    assert abs(wide - 440) <= 1
    panel, body = box(page, "aside.fe"), box(page, f"{chart} .cp")
    assert body["height"] >= 200 and body["y"] + body["height"] <= panel["y"] + panel["height"] + 1
    drag(page, side, -90, 0)
    page.wait_for_function("w => Math.abs(document.querySelector('aside.fe').getBoundingClientRect().width - w) <= 2", arg=wide + 90)
    drag(page, side, 3000, 0)
    page.wait_for_function("Math.abs(document.querySelector('aside.fe').getBoundingClientRect().width - 300) <= 2")
    drag(page, side, -200, 0)
    page.wait_for_function("Math.abs(document.querySelector('aside.fe').getBoundingClientRect().width - 500) <= 2")
    assert box(page, ".dv-graph")["width"] >= 240  # the graph keeps its room

    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    assert abs(box(page, ".dv-preview")["height"] - kept) <= 2
    assert page.locator("aside.fe").count() == 0  # the end is selected after a reload

    # not selected, the chart is not drawn and asks for nothing
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url) if request.url.endswith("/charts/data") else None)
    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    page.wait_for_selector(board(chart_id))
    page.wait_for_timeout(500)
    assert asked == [] and page.locator(".cp").count() == 0
    S.select(page, chart_id)
    page.wait_for_selector(f"{chart} .cp-wells")
    assert abs(box(page, "aside.fe")["width"] - 500) <= 2  # the editor is as wide as it was left


def test_a_cell_typed_in_the_preview_is_a_node_at_the_end_and_a_node_in_the_middle_is_read_only(app, page, case_id):
    table = open_path(page, app, case_id)
    n = len(steps(app, case_id, table))
    first = page.locator('.ag-center-cols-container .ag-row[row-index="0"] .ag-cell').nth(1)
    first.dblclick()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type("ORD-X")
    page.keyboard.press("Enter")
    until(lambda: len(steps(app, case_id, table)) == n + 1)
    assert steps(app, case_id, table)[-1]["op"] == "edit_cells"
    page.wait_for_function("n => document.querySelectorAll('li.pb[data-op]').length === n", arg=n + 1)
    assert page.locator(".dt-at").inner_text() == "End" and page.locator(".dt-readonly").count() == 0
    hand = page.locator(BOARD).last
    assert hand.get_attribute("data-op") == "edit_cells"
    hand.locator(".pb-title").click()  # a step made by hand has no form: the editor shows it, with nothing to fill in
    page.wait_for_selector('aside.fe[data-op="edit_cells"]')
    assert page.locator('aside.fe [data-act="edit"]').count() == 0 and page.locator("aside.fe .dp-form").count() == 0
    assert page.locator('aside.fe [data-act="delete"]').count() == 1

    page.locator(BOARD).nth(0).locator(".pb-title").click()
    page.wait_for_selector(".dt-readonly")
    first = page.locator('.ag-center-cols-container .ag-row[row-index="0"] .ag-cell').nth(1)
    first.dblclick()
    page.keyboard.type("nope")
    page.keyboard.press("Enter")
    page.wait_for_timeout(400)
    assert len(steps(app, case_id, table)) == n + 1
    assert page.locator(".dv-preview .ag-checkbox-input, .dv-preview .cd-tick").count() == 0  # no rows to tick here

    # the start: the rows before the first step, read only
    page.locator("li.pb-source .pb-title").click()
    shows(page, "Start", "24,070 × 15")
    assert page.locator(".dt-readonly").count() == 1 and page.locator('aside.fe[data-id="start"] [data-act="edit"]').count() == 1


def test_a_failing_node_says_why_in_place_and_the_nodes_after_it_are_dimmed(app, page, case_id, watch):
    watch.allow(r"http 400: POST .*/values$")  # the open form asks for the values of the column that is gone
    def post(body: dict) -> dict:
        rev = app.get(case_id, "/state")["rev"]
        return app.call("POST", f"/api/cases/{case_id}/nodes/n1/steps?rev={rev}", body)

    n = len(app.get(case_id, "/state")["recipe"]["nodes"]["n1"]["steps"])
    post({"op": "filter", "params": {"where": {"col": "carrier", "op": "=", "value": "Summit Parcel"}, "mode": "keep"}})
    post({"op": "sort", "params": {"by": [{"col": "units", "dir": "asc"}]}})
    post({"op": "view", "params": {"type": "stats", "title": "", "spec": {}, "height": None}})
    post({"op": "drop_columns", "params": {"cols": ["carrier"]}, "at": n})  # before the filter: the filter loses its column
    table = open_path(page, app, case_id)
    made = steps(app, case_id, table)[n:]
    assert [step["op"] for step in made] == ["drop_columns", "filter", "sort", "view"]
    card = lambda step: page.locator(board(step))  # noqa: E731
    page.wait_for_selector(board(made[1]) + ".is-broken .pb-error")
    assert "carrier" in card(made[1]).locator(".pb-error").inner_text()
    assert card(made[1]).evaluate("el => el.getBoundingClientRect().height") == 60  # one line: the node keeps its size
    assert card(made[1]).locator(".pb-rows").count() == 0  # no rows leave a node that fails
    assert "is-dim" not in card(made[0]).get_attribute("class") and "is-dim" not in card(made[1]).get_attribute("class")
    assert all("is-dim" in card(step).get_attribute("class") for step in made[2:])
    card(made[3]).locator(".pb-title").click()  # a view after the failing node has nothing to draw
    page.wait_for_selector(editor(made[3]))
    assert page.locator(f"{editor(made[3])} .pb-body").count() == 0

    # its editor says why in full; Enter puts the keyboard in its form; switching the cause off mends the pipeline
    card(made[1]).locator(".pb-title").click()
    page.wait_for_selector(f"{editor(made[1])} .pb-body .dp-form")
    assert "carrier" in page.locator(f"{editor(made[1])} .fe-error").inner_text()
    page.wait_for_function("document.activeElement?.matches('li.pb.is-selected')")
    page.keyboard.press("Enter")
    page.wait_for_function("!!document.activeElement?.closest('aside.fe .dp-form')")
    page.locator(".dp-form").get_by_role("button", name=re.compile("^Cancel")).click()
    page.wait_for_selector(".dp-form", state="detached")
    page.wait_for_selector(f'{editor(made[1])} [data-act="edit"]')  # the form comes back from here
    card(made[0]).locator(".pb-tools .ui-switch").click()
    page.wait_for_selector(".pb.is-broken", state="detached")
    assert page.locator(".pb.is-dim").count() == 0
    shows(page, f"after {n + 2} · {label_of(app, 'filter')}", "8,882 × 15")


@pytest.mark.parametrize("width,height,dark", [(1440, 900, False), (1100, 700, True)])
def test_forty_nodes_fit_the_window_and_the_selected_one_is_brought_into_sight(app, new_page, case_id, width, height, dark):
    for i in range(38):
        post_step(app, case_id, "n1", {"op": "sort", "params": {"by": [{"col": "units", "dir": "asc" if i % 2 else "desc"}]}})
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": height})
    open_path(page, app, case_id)
    assert page.locator(BOARD).count() == 40
    fits = page.evaluate("""() => {
        const out = (el) => { const r = el.getBoundingClientRect(); return r.right > innerWidth + 1 || r.left < -1; };
        const view = document.querySelector('.fg-view').getBoundingClientRect();
        const end = document.querySelector('.pp-end').getBoundingClientRect();
        const first = document.querySelector('.fg-node[data-id="start"]').getBoundingClientRect();
        return {
          wide: document.documentElement.scrollWidth > innerWidth,
          out: [...document.querySelectorAll('.dv-bar, .dt-head, .dv-preview, .dv-path, .fg-tools')].filter(out).length,
          sizes: [...new Set([...document.querySelectorAll('li.pb[data-op]')].map((el) => `${el.offsetWidth}x${el.offsetHeight}`))],
          end: end.left >= view.left && end.right <= view.right && end.top >= view.top && end.bottom <= view.bottom,
          first: first.left >= view.left && first.right <= view.right && first.top >= view.top && first.bottom <= view.bottom,
          zoom: document.querySelector('.fg-zoom').textContent,
          preview: document.querySelector('.dv-preview').getBoundingClientRect().height,
          rows: document.querySelectorAll('.dv-preview .ag-center-cols-container .ag-row').length,
        };
    }""")
    assert fits["wide"] is False and fits["out"] == 0 and fits["sizes"] == ["208x60"]
    # far wider than the room (a fit would need less than 60 %): 100 %, the first node in sight, End reachable
    assert fits["first"] and not fits["end"] and fits["zoom"] == "100%", fits
    page.locator(".pp-end").focus()  # the selection, End, is reachable: focusing it brings it into sight
    page.wait_for_function("""() => { const r = document.querySelector('.pp-end').getBoundingClientRect(), p = document.querySelector('.fg-view').getBoundingClientRect();
        return r.left >= p.left - 1 && r.right <= p.right + 1; }""")
    assert fits["preview"] >= 200 and fits["rows"] >= 4
    inside = """() => { const r = document.querySelector('li.pb.is-selected').getBoundingClientRect(), p = document.querySelector('.fg-view').getBoundingClientRect();
        return r.left >= p.left - 1 && r.right <= p.right + 1 && r.top >= p.top - 1 && r.bottom <= p.bottom + 1; }"""
    page.locator(".pp-end").click()
    page.keyboard.press("ArrowLeft")
    page.wait_for_function("[...document.querySelectorAll('li.pb[data-op]')].pop().classList.contains('is-selected')")
    page.wait_for_function(inside)
    for _ in range(39):  # all the way back to the first step: the canvas follows the selection
        page.keyboard.press("ArrowLeft")
    page.wait_for_function("document.querySelector('li.pb[data-op]').classList.contains('is-selected')")
    page.wait_for_function(inside)
    page.click('.fg-tools [data-act="fit"]')  # Fit: as much of the graph as the smallest zoom shows, from the start
    page.wait_for_function("document.querySelector('.fg-zoom').textContent === '30%'")


def test_a_join_shows_two_inputs_coming_together_and_a_split_two_tables_going_apart(app, page, case_id):
    made = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "join", "inputs": ["n1", "n2"], "params": {"on": JOIN_ON, "how": "left", "match": "exact"}})["id"]
    post_step(app, case_id, made, {"op": "filter", "params": {"where": {"col": "carrier", "op": "=", "value": "Summit Parcel"}, "mode": "keep"}})
    post_step(app, case_id, made, {"op": "sort", "params": {"by": [{"col": "units", "dir": "asc"}]}})
    first = steps(app, case_id, made)[0]["id"]
    yes, no = app.call("POST", f"/api/cases/{case_id}/nodes/{made}/branch", {"where": {"col": "units", "op": ">", "value": 10}, "at": first})["ids"]
    whole = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "group", "inputs": [made], "params": {"by": [{"col": "carrier"}], "aggs": [{"name": "Rows", "agg": "count"}]}})["id"]
    open_path(page, app, case_id, made)
    page.wait_for_selector("li.fg-out")

    drawn = page.evaluate("""() => {
      const at = (el) => { const r = el.getBoundingClientRect(); return [Math.round(r.left), Math.round(r.top)]; };
      const node = (sel) => [...document.querySelectorAll(sel)].map((el) => ({ id: el.dataset.id, table: el.dataset.table || null, at: at(el) }));
      return { ins: node('li.fg-in'), outs: node('li.fg-out'), chain: node('li.pb.fg-node, li.pp-end'),
               links: [...document.querySelectorAll('path.fg-edge')].map((p) => p.dataset.edge), plus: [...document.querySelectorAll('.pp-add')].map((b) => b.dataset.at) };
    }""")
    assert [n["table"] for n in drawn["ins"]] == ["n1", "n2"]
    assert [n["id"] for n in drawn["chain"]] == ["start", *[step["id"] for step in steps(app, case_id, made)], "end"]
    xs = [n["at"][0] for n in drawn["chain"]]
    assert xs == sorted(xs) and len({n["at"][1] for n in drawn["chain"]}) == 1  # the chain runs left to right on one line
    assert all(n["at"][0] < xs[0] for n in drawn["ins"]) and drawn["ins"][0]["at"][1] < drawn["ins"][1]["at"][1]  # both inputs left of the join, one under the other
    assert {n["table"] for n in drawn["outs"]} == {yes, no, whole}
    by_table = {n["table"]: n["at"] for n in drawn["outs"]}
    filter_x, end_x, line_y = xs[1], xs[-1], drawn["chain"][0]["at"][1]
    assert by_table[yes][0] == by_table[no][0] > filter_x and by_table[yes][1] > line_y and by_table[no][1] > by_table[yes][1]  # two going apart, under the chain
    assert by_table[whole][0] > end_x and by_table[whole][1] == line_y  # made from the whole table: after the end
    # links: two into the join, three along the chain, three out
    assert sorted(drawn["links"]) == sorted(["in:0", "in:1", f"chain:{steps(app, case_id, made)[0]['id']}", f"chain:{steps(app, case_id, made)[1]['id']}", "chain:end",
                                             *[n["id"] for n in drawn["outs"]]])
    assert drawn["plus"] == ["0", "1", "end"]  # a + on every link of the chain, none on the links to other tables
    assert page.locator("li.pb-source .pb-title").inner_text() == "Join" and page.locator("li.pb-source .pb-rows").inner_text() == "26,262 rows"
    assert page.locator(f'li.fg-out[data-table="{yes}"] .pb-rows').inner_text().endswith("× 17")

    # a table node is one click (or Enter) away from that table's own graph
    page.click(f'li.fg-out[data-table="{yes}"]')
    S.named(page, app.get(case_id, "/state")["recipe"]["nodes"][yes]["name"])
    page.wait_for_selector(f'li.fg-in[data-table="{made}"]')  # and there the join is its input
    page.locator(f'li.fg-in[data-table="{made}"]').focus()
    page.keyboard.press("Enter")
    S.named(page, "shipments_lanes")
    page.click('li.fg-in[data-table="n2"]')
    S.named(page, "lanes")

    # the pencil of the start opens what the table was made in; its editor lists the inputs
    open_path(page, app, case_id, made)
    page.locator("li.pb-source .pb-title").click()
    page.wait_for_selector('aside.fe[data-id="start"]')
    assert page.locator('aside.fe .fe-inputs .pb-link').all_inner_texts() == ["shipments", "lanes"]
    page.click('li.pb-source [data-act="edit"]')
    page.wait_for_selector("dialog.ds-dialog[open]")
    page.keyboard.press("Escape")


def test_plus_on_a_link_puts_a_node_there_and_the_menu_opens_next_to_it_with_every_group_in_reach(app, page, case_id):
    table = open_path(page, app, case_id)
    before = steps(app, case_id, table)
    n = len(before)
    assert page.locator(".pp-add").evaluate_all("els => els.map((el) => el.dataset.at)") == [str(i) for i in range(n)] + ["end"]

    # a + far from the selected node (End): the graph stays where it is while that +'s menu opens next to it
    plus = '.pp-add[data-at="1"]'
    for _ in range(3):
        page.click('.fg-tools [data-act="zoom-in"]')
    page.evaluate("document.querySelector('.fg-view').scrollLeft = 0")
    far = page.evaluate("""() => { const v = document.querySelector('.fg-view').getBoundingClientRect();
      return document.querySelector('.pp-end').getBoundingClientRect().left > v.right; }""")
    assert far   # End is out of sight on the right
    page.click(plus)
    page.wait_for_selector(".ui-popover.dv-ops[data-side]")
    assert page.evaluate("document.querySelector('.fg-view').scrollLeft") == 0
    assert page.evaluate("""(plus) => {   // the menu stands right under or over the row of nodes its + sits on, never over that row (SPEC 31)
      const at = document.querySelector(plus).getBoundingClientRect(), menu = document.querySelector('.ui-popover.dv-ops:popover-open').getBoundingClientRect();
      const mid = (at.top + at.bottom) / 2;
      const row = [...document.querySelectorAll('.fg-node')].map((el) => el.getBoundingClientRect())
        .filter((r) => r.top <= mid && r.bottom >= mid && r.right >= menu.left && r.left <= menu.right);
      const top = Math.min(at.top, ...row.map((r) => r.top)), bottom = Math.max(at.bottom, ...row.map((r) => r.bottom));
      const clear = row.every((r) => r.bottom <= menu.top || r.top >= menu.bottom);
      return clear && (Math.abs(menu.top - bottom) <= 8 || Math.abs(menu.bottom - top) <= 8);
    }""", plus), (box(page, plus), box(page, ".ui-popover.dv-ops"))
    page.keyboard.press("Escape")
    page.wait_for_selector(".ui-popover.dv-ops:popover-open", state="detached")
    page.click('.fg-tools [data-act="zoom-reset"]')

    # the menu opens right under (or over) the + that was clicked; the box stays while the list scrolls
    page.click(plus)
    page.wait_for_selector(".dv-ops-group")
    page.evaluate("() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")   # placed a frame after it opens
    menu = box(page, ".ui-popover.dv-ops")
    assert page.evaluate("""(plus) => {   // the menu stands right under or over the row of nodes its + sits on, never over that row (SPEC 31)
      const at = document.querySelector(plus).getBoundingClientRect(), menu = document.querySelector('.ui-popover.dv-ops:popover-open').getBoundingClientRect();
      const mid = (at.top + at.bottom) / 2;
      const row = [...document.querySelectorAll('.fg-node')].map((el) => el.getBoundingClientRect())
        .filter((r) => r.top <= mid && r.bottom >= mid && r.right >= menu.left && r.left <= menu.right);
      const top = Math.min(at.top, ...row.map((r) => r.top)), bottom = Math.max(at.bottom, ...row.map((r) => r.bottom));
      const clear = row.every((r) => r.bottom <= menu.top || r.top >= menu.bottom);
      return clear && (Math.abs(menu.top - bottom) <= 8 || Math.abs(menu.bottom - top) <= 8);
    }""", plus), (box(page, plus), menu)
    assert menu["y"] >= 0 and menu["y"] + menu["height"] <= page.viewport_size["height"]
    groups = page.locator(".dv-ops-group").evaluate_all("els => els.map((el) => el.dataset.group)")
    assert groups[-1] == "Code" and "Combine" in groups
    seen = page.evaluate("""() => {
      const list = document.querySelector('.dv-ops-list'), pop = document.querySelector('.ui-popover.dv-ops').getBoundingClientRect();
      const input = document.querySelector('.dv-ops-body input');
      const inside = (el) => { const r = el.getBoundingClientRect(); return r.top >= pop.top - 1 && r.bottom <= pop.bottom + 1; };
      const items = [...list.querySelectorAll('.dv-ops-item')];
      const reach = items.every((el) => { el.scrollIntoView({ block: 'nearest' }); return inside(el) && inside(input); });
      return { reach, items: items.length, popScroll: document.querySelector('.ui-popover.dv-ops').scrollTop };
    }""")
    assert seen["reach"] and seen["items"] >= 70 and seen["popScroll"] == 0  # every entry can be scrolled into sight with the box still there

    # typing takes the first match: a node at that very link, between the first and the second step
    page.locator(".dv-ops-body input").fill("sort rows")
    page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
    page.keyboard.press("Enter")
    form = page.locator(".pb-draft .dp-form")
    form.wait_for()
    assert page.locator("li.pb").evaluate_all("els => els.map((el) => el.dataset.id)").index("new") == 2  # start, the first step, the new one
    foot, panel = box(page, ".pb-draft .dp-form-foot"), box(page, "aside.fe")
    assert foot["y"] + foot["height"] <= panel["y"] + panel["height"] + 1  # Apply and Cancel are in sight, over the preview
    pick_column(page, ".pb-draft", form.locator("input[aria-label]").first.get_attribute("aria-label"), "units")
    form.get_by_role("button", name=re.compile("^Apply")).click()
    page.wait_for_selector(".pb-draft", state="detached")
    now = until(lambda: (listed := steps(app, case_id, table)) and len(listed) == n + 1 and listed)
    assert [step["id"] for step in now] == [before[0]["id"], now[1]["id"], *[step["id"] for step in before[1:]]] and now[1]["op"] == "sort"
    page.wait_for_selector(board(now[1]) + ".is-selected")
    assert page.locator(".dt-readonly").count() == 1  # in the middle: the preview reads the rows there

    # a join form opened at the end: its buttons are in sight too
    page.keyboard.press("Escape")
    add(page, "join")
    page.wait_for_selector('.pb-draft form[data-kind="join"]')
    foot, panel, preview = box(page, ".pb-draft .dp-form-foot"), box(page, "aside.fe"), box(page, ".dv-preview")
    assert foot["y"] + foot["height"] <= min(panel["y"] + panel["height"], preview["y"]) + 1
    page.click('.pb-draft [data-act="close"]')
    page.wait_for_selector(".pb-draft", state="detached")
    assert page.locator("li.fg-ghost").count() == 0


def test_the_keyboard_walks_the_graph_copies_pastes_deletes_and_undoes(app, page, case_id):
    post_step(app, case_id, "n1", {"op": "sort", "params": {"by": [{"col": "units", "dir": "desc"}]}})
    post_step(app, case_id, "n1", {"op": "filter", "params": {"where": {"col": "carrier", "op": "=", "value": "Summit Parcel"}, "mode": "keep"}})
    table = open_path(page, app, case_id)
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == 4 and now)
    ids = [step["id"] for step in listed]
    page.wait_for_function("document.querySelectorAll('li.pb[data-op]').length === 4")
    selected = lambda: page.evaluate("document.querySelector('.fg-node.is-selected')?.dataset.id")  # noqa: E731

    # arrows: from the end back along the chain to the start and forward again; Up and Down with nothing there do the same
    page.locator(".pp-end").click()
    walked = []
    for key in ["ArrowLeft", "ArrowLeft", "ArrowUp", "ArrowLeft", "ArrowLeft", "ArrowLeft", "ArrowRight", "ArrowDown"]:
        page.keyboard.press(key)
        walked.append(selected())
    assert walked == [ids[3], ids[2], ids[1], ids[0], "start", "start", ids[0], ids[1]]
    shows(page, f"after 2 · {label_of(app, listed[1]['op'])}", "24,070 × 15")
    page.wait_for_selector(f"{editor(ids[1])} .dp-form")
    assert page.evaluate("document.activeElement.dataset.id") == ids[1]  # the keyboard is on the node, not in its form

    # Enter: the keyboard goes into the node's form; Escape closes the form, Escape again goes back to the end
    page.keyboard.press("Enter")
    page.wait_for_function("!!document.activeElement?.closest('aside.fe .dp-form')")
    page.keyboard.press("Escape")
    page.wait_for_selector("aside.fe .dp-form", state="detached")
    assert selected() == ids[1]
    page.keyboard.press("Escape")
    page.wait_for_selector(".pp-end.is-selected")

    # Cmd+C on the selected node, Cmd+V after another: a copy of it right after that one, selected; Undo, Redo
    page.locator(board(ids[2]) + " .pb-title").click()
    page.keyboard.press("ControlOrMeta+c")
    page.locator(board(ids[0]) + " .pb-title").click()
    page.keyboard.press("ControlOrMeta+v")
    pasted = until(lambda: (now := steps(app, case_id, table)) and len(now) == 5 and now)
    assert [step["op"] for step in pasted] == [listed[0]["op"], "sort", listed[1]["op"], "sort", "filter"] and pasted[1]["params"] == listed[2]["params"]
    page.wait_for_selector(board(pasted[1]) + ".is-selected")
    shows(page, "after 2 · " + label_of(app, "sort"), "24,070 × 15")
    page.wait_for_load_state("networkidle")  # the rows at the new node have arrived: an Undo sent before them leaves a read of a step that is gone
    page.keyboard.press(UNDO)
    until(lambda: [step["id"] for step in steps(app, case_id, table)] == ids)
    page.keyboard.press(REDO)
    until(lambda: len(steps(app, case_id, table)) == 5)
    page.wait_for_load_state("networkidle")
    page.keyboard.press(UNDO)
    until(lambda: [step["id"] for step in steps(app, case_id, table)] == ids)

    # Delete removes the selected node; Undo brings it back; Alt+Left moves it earlier
    page.locator(board(ids[3]) + " .pb-title").click()
    page.keyboard.press("Delete")
    until(lambda: [step["id"] for step in steps(app, case_id, table)] == ids[:3])
    shows(page, "End", "24,070 × 15")
    page.keyboard.press(UNDO)
    until(lambda: [step["id"] for step in steps(app, case_id, table)] == ids)
    page.locator(board(ids[3]) + " .pb-title").click()
    page.keyboard.press("Alt+ArrowLeft")
    until(lambda: [step["id"] for step in steps(app, case_id, table)] == [ids[0], ids[1], ids[3], ids[2]])
    page.click(f'{editor(ids[3])} [data-act="later"]')  # the same from the editor
    until(lambda: [step["id"] for step in steps(app, case_id, table)] == ids)

    # typing in a form never walks or deletes
    page.locator(board(ids[3]) + " .pb-title").click()
    page.keyboard.press("Enter")
    page.wait_for_function("!!document.activeElement?.closest('aside.fe .dp-form')")
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("Backspace")
    page.wait_for_timeout(300)
    assert selected() == ids[3] and [step["id"] for step in steps(app, case_id, table)] == ids


def test_the_canvas_pans_zooms_and_fits(app, page, case_id):
    for i in range(6):  # eight steps: wider than the room, so there is something to pan
        post_step(app, case_id, "n1", {"op": "sort", "params": {"by": [{"col": "units", "dir": "asc" if i % 2 else "desc"}]}})
    open_path(page, app, case_id)
    page.wait_for_function("document.querySelectorAll('li.pb[data-op]').length === 8")
    at = lambda sel: page.locator(sel).bounding_box()  # noqa: E731
    left = lambda: page.evaluate("document.querySelector('.fg-view').scrollLeft")  # noqa: E731
    view = at(".fg-view")
    cx, cy = view["x"] + view["width"] / 2, view["y"] + view["height"] - 60
    assert page.locator(".fg-zoom").inner_text() == "100%" and round(at(".pp-end")["width"]) == 208
    # ten nodes are wider than the room even at 60 %: the graph opens at 100 % with its first node in sight
    assert left() == 0 and at('.fg-node[data-id="start"]')["x"] >= view["x"]
    line = at(".pp-end")["y"] + 30
    assert abs(line - (view["y"] + (view["height"] - 20) / 2)) <= 12  # one line of nodes stands in the middle of the room

    # a drag of the empty canvas pans it; the click that ends it selects nothing
    S.select(page, page.locator(BOARD).last.get_attribute("data-id"))
    view = at(".fg-view")  # narrower now: the editor is open beside it
    cx, far = view["x"] + view["width"] / 2, left()
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx + 60, cy + 30, steps=4)
    page.mouse.up()
    assert left() == far - 60
    assert page.locator("li.pb.is-selected").count() == 1

    # the wheel moves along the pipeline (there is nothing above or below); Ctrl + wheel zooms about the pointer
    page.mouse.move(cx, cy)
    page.mouse.wheel(0, 40)
    page.wait_for_function("x => document.querySelector('.fg-view').scrollLeft === x", arg=far - 20)
    page.mouse.wheel(0, -500)
    page.wait_for_function("x => document.querySelector('.fg-view').scrollLeft === x", arg=far - 520)
    under = page.evaluate("([x, y]) => document.elementFromPoint(x, y).closest('.fg-node')?.dataset.id", [cx, line])
    page.mouse.move(cx, line)
    page.keyboard.down("Control")
    page.mouse.wheel(0, -60)
    page.keyboard.up("Control")
    page.wait_for_function("document.querySelector('.fg-zoom').textContent !== '100%'")
    assert at(".pp-end")["width"] > 208 * 1.2
    assert page.evaluate("([x, y]) => document.elementFromPoint(x, y).closest('.fg-node')?.dataset.id", [cx, line]) == under  # what was under the pointer still is

    # the buttons: back to 100%, out, in; Fit and the key 0 show the whole graph, never larger than 100%
    page.click('.fg-tools [data-act="zoom-reset"]')
    page.wait_for_function("document.querySelector('.fg-zoom').textContent === '100%'")
    page.click('.fg-tools [data-act="zoom-out"]')
    page.wait_for_function("document.querySelector('.fg-zoom').textContent === '80%'")
    page.click('.fg-tools [data-act="zoom-in"]')
    page.wait_for_function("document.querySelector('.fg-zoom').textContent === '100%'")
    whole = """() => { const v = document.querySelector('.fg-view').getBoundingClientRect();
      return [...document.querySelectorAll('.fg-node')].every((el) => { const r = el.getBoundingClientRect(); return r.left >= v.left && r.right <= v.right && r.top >= v.top && r.bottom <= v.bottom; }); }"""
    assert page.evaluate(whole) is False
    page.locator(".pp-end").click()  # the end: the editor closes, the graph has the whole width
    page.wait_for_selector("aside.fe", state="detached")
    page.keyboard.press("0")
    page.wait_for_function(whole)
    fitted = int(page.locator(".fg-zoom").inner_text().rstrip("%"))
    assert 30 <= fitted < 100
    page.click('.fg-tools [data-act="zoom-reset"]')
    page.click('.fg-tools [data-act="fit"]')
    page.wait_for_function(whole)
    assert int(page.locator(".fg-zoom").inner_text().rstrip("%")) == fitted

    # a click on the empty canvas goes back to the end
    S.select(page, page.locator(BOARD).nth(0).get_attribute("data-id"))
    page.mouse.click(cx, cy)
    page.wait_for_selector(".pp-end.is-selected")
    assert page.locator("aside.fe").count() == 0


def test_map_and_flow_switch_the_view_and_the_preview_stays_under_either(app, page, case_id):
    open_path(page, app, case_id)
    switch = page.locator(".dv-bar .dv-view-switch")
    assert switch.locator("[role=radio]").all_inner_texts() == ["Map", "Flow"]
    assert switch.locator('[role=radio][aria-checked="true"]').inner_text() == "Flow"
    assert page.get_attribute("section.dv-path", "data-view") == "flow"
    before = box(page, ".dv-preview")
    page.locator(BOARD).nth(0).locator(".pb-title").click()
    page.wait_for_selector("aside.fe")
    shows(page, f"after 1 · {page.locator(BOARD).nth(0).locator('.pb-title').inner_text()}", "24,070 × 15")

    switch.get_by_role("radio", name="Map").click()
    page.wait_for_selector('section.dv-path[data-view="map"]')
    assert page.locator("aside.fe").count() == 0  # the editor is the Flow view's
    assert page.locator(".dv-graph").count() == 1  # where the Map view is mounted
    after = box(page, ".dv-preview")
    assert (after["x"], after["y"], after["width"], after["height"]) == (before["x"], before["y"], before["width"], before["height"])
    assert page.locator(".dt-readonly").count() == 1  # the selection, and with it the rows shown, is the same in both views
    S.preview_in_view(page)

    page.reload()  # the view is remembered
    page.wait_for_selector(".ag-row .ag-cell")
    assert page.get_attribute("section.dv-path", "data-view") == "map"
    page.locator(".dv-bar .dv-view-switch").get_by_role("radio", name="Flow").click()
    page.wait_for_selector("li.pb[data-op]")
    S.preview_in_view(page)


def test_two_hundred_nodes_stay_smooth(app, page, case_id):
    """Measured, with generous limits: what it takes to draw 200 nodes, to select one, and to pan a frame."""
    for i in range(198):
        post_step(app, case_id, "n1", {"op": "sort", "params": {"by": [{"col": "units", "dir": "asc" if i % 2 else "desc"}]}})
    began = time.perf_counter()
    open_path(page, app, case_id)
    page.wait_for_function("document.querySelectorAll('li.pb[data-op]').length === 200")
    opened = time.perf_counter() - began
    ids = page.locator(BOARD).evaluate_all("els => els.map((el) => el.dataset.id)")

    # selecting: from the key press to the node drawn as selected (the form beside it comes after)
    page.locator(".pp-end").click()
    took = page.evaluate("""async (ids) => {
      const times = [];
      for (const id of ids) {
        const el = document.querySelector(`li.pb[data-id="${id}"] .pb-title`);
        const t = performance.now();
        el.click();
        await new Promise((done) => { const look = () => (el.closest('li').classList.contains('is-selected') ? done() : requestAnimationFrame(look)); look(); });
        times.push(performance.now() - t);
      }
      times.sort((a, b) => a - b);
      return { median: times[times.length >> 1], worst: times[times.length - 1] };
    }""", ids[::10])
    # panning: 120 wheel events, one per frame; the frames' times say whether any was dropped
    view = page.locator(".fg-view").bounding_box()
    page.mouse.move(view["x"] + view["width"] / 2, view["y"] + view["height"] / 2)
    frames = page.evaluate("""async () => {
      const el = document.querySelector('.fg-view'), gaps = [];
      let last = performance.now();
      for (let i = 0; i < 120; i++) {
        el.dispatchEvent(new WheelEvent('wheel', { deltaY: i < 60 ? 80 : -80, deltaX: 0, bubbles: true, cancelable: true }));
        await new Promise((done) => requestAnimationFrame(done));
        const now = performance.now();
        gaps.push(now - last);
        last = now;
      }
      gaps.sort((a, b) => a - b);
      return { median: gaps[60], p95: gaps[114], worst: gaps[119] };
    }""")
    print(f"\n200 nodes: opened in {opened:.2f} s; select median {took['median']:.1f} ms, worst {took['worst']:.1f} ms; "
          f"pan frame median {frames['median']:.1f} ms, p95 {frames['p95']:.1f} ms, worst {frames['worst']:.1f} ms")
    assert took["median"] < 100 and took["worst"] < 400
    assert frames["median"] < 34 and frames["p95"] < 50
