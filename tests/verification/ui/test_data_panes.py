"""Every divider of the workspace is dragged, and what was dragged stays after a reload: the tables on the left,
the table preview (always under the view), the editor beside the graph and the column facts beside the rows. A double click puts a
divider back. The tables hide and come back; the preview never does. A column of the grid and a sheet keep the
size they were given."""

from __future__ import annotations

import pytest


@pytest.fixture
def case_id(app):
    return app.sample_case()


def box(page, selector: str) -> dict:
    return page.evaluate(
        "s => { const r = document.querySelector(s).getBoundingClientRect();"
        " return {x: Math.round(r.x), y: Math.round(r.y), width: Math.round(r.width), height: Math.round(r.height)}; }", selector)


def drag(page, selector: str, dx: int, dy: int) -> None:
    at = page.locator(selector).bounding_box()
    x, y = at["x"] + at["width"] / 2, at["y"] + at["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx, y + dy, steps=6)
    page.mouse.up()


def size_is(page, selector: str, side: str, px: int) -> None:
    page.wait_for_function("([s, side, px]) => { const el = document.querySelector(s); return !!el && Math.round(el.getBoundingClientRect()[side]) === px; }",
                           arg=[selector, side, px])


def open_data(page, app, case_id: str) -> None:
    page.goto(f"{app.base}/#/c/{case_id}")
    page.wait_for_selector(".ag-row .ag-cell")


def bare(page) -> None:
    page.evaluate("document.activeElement && document.activeElement.blur()")


def summarize(page) -> None:
    """Open the sheet of a Group by table: the pencil of its start node."""
    page.click(".pb-source .pb-tools button")
    page.wait_for_selector("dialog.ds-dialog[open] .ds-preview")


def test_every_divider_is_dragged_and_the_sizes_stay_after_a_reload(app, page, case_id):
    open_data(page, app, case_id)
    tables, preview = ".dv-tables + .ui-pane-handle", '.ui-pane-handle[aria-label="Resize the table"]'
    assert (box(page, ".dv-tables")["width"], box(page, ".dv-preview")["height"]) == (240, 300)  # 1440 / 6, at most 240
    drag(page, tables, 80, 0)
    size_is(page, ".dv-tables", "width", 320)
    drag(page, preview, 0, -90)
    size_is(page, ".dv-preview", "height", 390)
    assert box(page, ".dt-grid")["height"] > 250  # the grid took the room

    page.click('.dt-head [data-act="facts"]')
    facts = '.ui-pane-handle[aria-label="Resize the column facts"]'
    size_is(page, ".dt-facts", "width", 300)
    drag(page, facts, -60, 0)
    size_is(page, ".dt-facts", "width", 360)

    # the editor beside the graph has a divider of its own; the preview spans the whole width under both
    assert page.locator('.dt-head [data-act="dock"]').count() == 0  # the table is under the view, always
    page.locator("li.pb[data-op] .pb-title").first.click()
    editor = '.ui-pane-handle[aria-label="Resize the editor"]'
    size_is(page, "aside.fe", "width", 440)
    drag(page, editor, -70, 0)
    size_is(page, "aside.fe", "width", 510)
    drag(page, editor, 3000, 0)  # never narrower than its least
    size_is(page, "aside.fe", "width", 300)
    drag(page, editor, -200, 0)
    size_is(page, "aside.fe", "width", 500)
    assert box(page, ".dv-preview")["width"] == box(page, ".dv-path")["width"] == box(page, ".dv-graph")["width"] + 500 + box(page, editor)["width"]

    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    assert (box(page, ".dv-tables")["width"], box(page, ".dv-preview")["height"]) == (320, 390)
    assert box(page, ".dt-body")["width"] >= 200  # beside the rows the facts give way before the rows do
    size_is(page, ".dt-facts", "width", 360)
    page.locator("li.pb[data-op] .pb-title").first.click()
    size_is(page, "aside.fe", "width", 500)
    page.locator(editor).dblclick()  # back to where it started
    size_is(page, "aside.fe", "width", 440)
    page.locator(preview).dblclick()
    size_is(page, ".dv-preview", "height", 300)
    page.locator(tables).dblclick(position={"x": 0, "y": 40})
    size_is(page, ".dv-tables", "width", 240)


def test_the_tables_hide_and_come_back_and_the_preview_stays(app, page, case_id):
    open_data(page, app, case_id)
    wide = box(page, ".dv-path")["width"]
    bare(page)
    page.keyboard.press("t")
    page.wait_for_selector(".dv-tables", state="detached")
    assert box(page, ".dv-path")["width"] >= wide + 180
    page.reload()  # hidden stays hidden
    page.wait_for_selector(".ag-row .ag-cell")
    assert page.locator(".dv-tables").count() == 0
    page.locator('.ui-pane-tab[aria-label="Show the tables"]').click()
    page.wait_for_selector(".dv-tables")
    assert box(page, ".dv-path")["width"] == wide
    # the preview has no way to be hidden: no tab on its divider, and a drag stops at its least height
    assert page.locator('.ui-pane-handle[aria-label="Resize the table"] .ui-pane-tab').count() == 0
    drag(page, '.ui-pane-handle[aria-label="Resize the table"]', 0, 3000)
    size_is(page, ".dv-preview", "height", 200)
    assert page.locator(".dv-preview .ag-center-cols-container .ag-row").count() >= 3


def test_a_column_is_dragged_wider_and_a_double_click_on_its_edge_fits_it(app, page, case_id):
    open_data(page, app, case_id)
    page.wait_for_load_state("networkidle")  # the columns have taken the widths of what they hold
    header, edge = ".ag-header-cell:nth-child(2)", ".ag-header-cell:nth-child(2) .ag-header-cell-resize"
    before = box(page, header)["width"]
    drag(page, edge, 90, 0)
    page.wait_for_function("([s, w]) => document.querySelector(s).getBoundingClientRect().width >= w + 80", arg=[header, before])
    page.locator(edge).dblclick()
    page.wait_for_function("([s, w]) => document.querySelector(s).getBoundingClientRect().width < w + 60", arg=[header, before])


def test_a_sheet_fills_the_height_of_the_window_and_keeps_the_size_it_was_dragged_to(app, page, case_id):
    made = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "group", "inputs": ["n1"], "params": {"by": [{"col": "carrier"}], "aggs": [{"name": "Rows", "agg": "count"}]}})["id"]
    page.goto(f"{app.base}/#/c/{case_id}/t/{made}")
    page.wait_for_selector(".ag-row .ag-cell")
    summarize(page)
    sheet = box(page, "dialog.ds-dialog[open]")
    assert sheet["height"] == page.viewport_size["height"] - 48
    preview = box(page, "dialog.ds-dialog[open] .ds-preview")
    assert preview["y"] + preview["height"] > sheet["y"] + sheet["height"] - 80  # the rows reach down to the footer

    # the corner drag is the browser's own; what it leaves behind is a size in the element's style
    page.evaluate("() => { const d = document.querySelector('dialog.ds-dialog[open]'); d.style.width = '900px'; d.style.height = '600px'; }")
    page.wait_for_function("(localStorage.getItem('auger.sheet.size') || '').includes('900')")
    page.keyboard.press("Escape")
    page.wait_for_selector("dialog.ds-dialog", state="detached")
    summarize(page)
    again = box(page, "dialog.ds-dialog[open]")
    assert (again["width"], again["height"]) == (900, 600)
