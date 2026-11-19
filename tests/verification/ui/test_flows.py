"""Flows across the screen of an EDA, beyond the one journey: undo and redo through a pipeline, a reload that
brings everything back (the nodes, the settings of the views, the dividers, the editor's width, the theme), the
app stopped and started on the same folder, two windows on one EDA, the dark theme, the palette, Map and Flow
as two views of one pipeline with one selection, a made-up second EDA (its downloaded script run on its own),
and a pipeline of 40 nodes that scrolls and is edited without lag.

The Flow view is a graph (`li.pb[data-id]` per step); what a selected node holds is drawn in the editor beside
it (`aside.fe[data-id]`): a view draws only while it is selected."""

from __future__ import annotations

import csv
import datetime
import io
import re
import sys

import pytest

from tests.verification.container import journey as plain
from tests.verification.ui import code_box
from tests.verification.ui import steps as do
from tests.verification.ui.chips import save_as_step

SUMMIT = {"where": {"col": "carrier", "op": "=", "value": "Summit Parcel"}, "mode": "keep"}
BY_CARRIER = {"rows": [{"col": "carrier"}], "across": {"col": "service_level"}, "values": [{"agg": "count", "col": None}],
              "show": "value", "total_row": False, "total_col": False}
BARS = {"type": "bar", "x": "carrier", "ys": [{"agg": "count", "col": None}], "split": None, "grain": "month", "step": None, "sort": "auto",
        "top": None, "other": True, "bins": 20, "horizontal": False, "values": False, "zero": True, "format": "auto", "title": None, "auto": False}
READY = {"chart": '.cp[data-ready="true"]', "histogram": '.bd-hist[data-ready="true"]', "pivot": '.bd-pivot[data-ready="true"]',
         "stats": '.bd-stats[data-ready="true"]', "table": '.bd-rows[data-ready="true"]'}
SPECS = {"histogram": {"col": "carrier"}, "pivot": BY_CARRIER, "chart": BARS, "stats": {}, "table": {}}


@pytest.fixture
def case_id(app):
    """The practice case as it comes: four tables, their automatic steps, nothing else."""
    return app.sample_case()


def step(app, case_id: str, op: str, params: dict, table: str = "n1", at: int | None = None) -> dict:
    """A board made through the API: the step as the server keeps it."""
    before = {made["id"] for made in do.steps_of(app, case_id, table)}
    app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": op, "params": params, **({} if at is None else {"at": at})})
    return next(made for made in do.steps_of(app, case_id, table) if made["id"] not in before)


def view(app, case_id: str, kind: str, table: str = "n1", at: int | None = None) -> dict:
    return step(app, case_id, "view", {"type": kind, "title": "", "spec": SPECS[kind], "height": None}, table, at)


def drawn(page, made: dict) -> str:
    """Select a view node and wait until its body has drawn in the editor: the editor's css selector."""
    scope = do.select(page, made)
    page.wait_for_selector(f"{scope} {READY[made['params']['type']]}")
    return scope


def rows_at_end(app, case_id: str, table: str = "n1") -> int:
    return do.state(app, case_id)["nodes"][table]["rows"]


def blur(page) -> None:
    """Take the keyboard out of any box, so that the keys of the page are heard."""
    page.evaluate("document.activeElement && document.activeElement.blur()")


def box(page, selector: str) -> dict:
    return page.locator(selector).bounding_box()


# ---- undo and redo ----------------------------------------------------------------------------------------

def test_undo_and_redo_walk_back_and_forth_through_a_path(app, page, case_id):
    table = do.open_case(page, app, case_id)
    trail = [do.steps_of(app, case_id, table)]

    def changed() -> None:
        trail.append(do.until(lambda: (now := do.steps_of(app, case_id, table)) != trail[-1] and now))

    def on_screen(listed: list[dict]) -> None:
        """The path shows these boards, and the preview the rows at its end."""
        want = [f"view.{made['params']['type']}" if made["op"] == "view" else made["op"] for made in listed]
        off = [made["id"] for made in listed if made.get("enabled") is False]
        page.wait_for_function("""([want, off]) => {
          const ids = (selector, key) => JSON.stringify([...document.querySelectorAll(selector)].map((el) => el.dataset[key]));
          return ids('li.pb[data-op]', 'op') === JSON.stringify(want) && ids('li.pb.is-off', 'id') === JSON.stringify(off);
        }""", arg=[want, off])
        do.to_end(page)
        do.shows(page, f"{rows_at_end(app, case_id, table):,} × ", "End")
        do.preview_in_view(page)

    # five changes: a filter board, a histogram, a bar of it kept, the two last boards swapped, the first filter switched off
    do.add(page, "filter rows")
    form = do.form(page, "Filter")
    do.pick_column(page, ".pb-draft", "Condition 1: column", "carrier")
    form.get_by_label("Condition 1: value").fill("Summit Parcel")
    do.says(page, "15,188 of 24,070 rows removed")
    do.apply(page)
    changed()
    first = trail[-1][-1]
    hist_id, hist = do.add_view(page, app, case_id, table, "histogram", "histogram")
    changed()
    do.pick_column(page, hist, "Column", "service_level")
    express = do.until(lambda: do.bars(page, hist).get("Express"))
    changed()  # the board's column, saved in its step
    page.click(f'{hist} .bh-bar[data-label="Express"]')
    page.click(f'{hist} [data-act="keep"]')   # a preview filter chip (SPEC 37); Save as step makes the node
    save_as_step(page)
    changed()
    do.shows(page, f"{express:,} × 15")
    page.click(f"{do.board(hist_id)} .pb-title")   # the keyboard on the histogram's node: Alt+Down moves it later
    page.keyboard.press("Alt+ArrowDown")
    changed()
    assert [made["id"] for made in trail[-1][-2:]] == [trail[-2][-1]["id"], hist_id]
    page.click(f"{do.board(first)} .pb-tools .ui-switch")
    changed()
    assert len(trail) == 7 and rows_at_end(app, case_id, table) == 7198  # every Express shipment, the first filter being off
    on_screen(trail[-1])

    # back to the start with Cmd+Z, one change at a time; forward again with Shift+Cmd+Z
    blur(page)
    for listed in reversed(trail[:-1]):
        page.keyboard.press(do.UNDO)
        do.until(lambda: do.steps_of(app, case_id, table) == listed)
        on_screen(listed)
        blur(page)
    assert page.locator(".app-undo").is_disabled() is False  # the practice case's own making is still there to undo
    for listed in trail[1:]:
        page.keyboard.press(do.REDO)
        do.until(lambda: do.steps_of(app, case_id, table) == listed)
        on_screen(listed)
        blur(page)
    assert page.locator(".app-redo").is_disabled()

    # the buttons do the same, and a new change after an undo leaves nothing to redo
    page.locator(".app-undo").click()
    do.until(lambda: do.steps_of(app, case_id, table) == trail[-2])
    page.locator(".app-redo").click()
    do.until(lambda: do.steps_of(app, case_id, table) == trail[-1])
    page.locator(".app-undo").click()
    do.until(lambda: do.steps_of(app, case_id, table) == trail[-2])
    on_screen(trail[-2])
    do.add_view(page, app, case_id, table, "stats", "stats")
    page.wait_for_function("document.querySelector('.app-redo').disabled")


# ---- a reload ---------------------------------------------------------------------------------------------

def test_a_reload_brings_back_the_nodes_the_settings_of_the_views_and_the_dividers(app, page, case_id):
    step(app, case_id, "filter", SUMMIT)
    made = {kind: view(app, case_id, kind) for kind in ("pivot", "histogram", "chart", "stats", "table")}
    table = do.open_case(page, app, case_id, "n1")
    do.shows(page, "8,882 × 15", "End")

    # the dividers (the tables, the table preview under the view, the editor beside the graph), a setting of a view, the theme
    do.drag(page, ".dv-tables + .ui-pane-handle", 60, 0)
    do.drag(page, '.ui-pane-handle[aria-label="Resize the table"]', 0, -80)
    list_width, preview_height = box(page, ".dv-tables")["width"], box(page, ".dv-preview")["height"]
    assert (list_width, preview_height) == (300, 380)  # 240 (1440 / 6) + 60
    pivot_at = drawn(page, made["pivot"])
    do.drag(page, '.ui-pane-handle[aria-label="Resize the editor"]', -90, 0)
    editor_width = box(page, "aside.fe")["width"]
    assert editor_width >= 520
    page.click(f"{pivot_at} th.bp-head[data-name=\"Ground\"] button")  # sorted by a column: part of the view's settings
    do.until(lambda: next(found for found in do.steps_of(app, case_id, table) if found["id"] == made["pivot"]["id"])["params"]["spec"].get("sort"))
    pivot = do.pivot_grid(page, pivot_at)
    bars = do.bars(page, drawn(page, made["histogram"]))
    page.get_by_role("button", name="Dark theme").click()
    page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
    address = page.url

    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    assert page.url == address and do.table_name(page) == "shipments"
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"
    assert do.ops(page) == ["set_types", "text", "filter", "view.pivot", "view.histogram", "view.chart", "view.stats", "view.table"]
    do.shows(page, "8,882 × 15", "End")
    assert page.locator(".dv-main-bottom").count() == 1   # the table is under the view, always
    assert abs(box(page, ".dv-preview")["height"] - preview_height) <= 2 and abs(box(page, ".dv-tables")["width"] - list_width) <= 2
    assert do.pivot_grid(page, drawn(page, made["pivot"])) == pivot
    assert abs(box(page, "aside.fe")["width"] - editor_width) <= 2
    assert do.bars(page, drawn(page, made["histogram"])) == bars
    assert page.input_value(f'{drawn(page, made["chart"])} input[aria-label="X"]') == "carrier"
    drawn(page, made["stats"])
    drawn(page, made["table"])
    page.wait_for_selector(".dv-preview .ag-row .ag-cell")
    do.preview_in_view(page)

    # another table, and a reload there: the address holds the table
    lanes = do.open_table(page, "lanes")
    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    assert page.url.endswith("/" + lanes) and do.table_name(page) == "lanes"
    do.shows(page, "21 × 4", "End")


# ---- the app stopped and started again --------------------------------------------------------------------

def test_the_case_survives_a_restart_of_the_app(app, page, watch, case_id):
    # contact is lost on purpose: refused connections while the app is down are not defects
    watch.allow(r"ERR_CONNECTION_REFUSED|ERR_CONNECTION_RESET|ERR_EMPTY_RESPONSE|ERR_SOCKET_NOT_CONNECTED")
    table = do.open_case(page, app, case_id)
    do.add(page, "exact copies")
    do.form(page, "Deduplicate")
    do.says(page, "36 of 24,070 rows removed")
    do.apply(page)
    do.shows(page, "24,034 × 15")
    pivot_id, pivot = do.add_view(page, app, case_id, table, "pivot table", "pivot")
    do.pick_column(page, pivot, "Rows", "carrier")
    page.click(f"{pivot} .fe-title")
    do.until(lambda: do.steps_of(app, case_id, table)[-1]["params"]["spec"].get("rows") == [{"col": "carrier"}])
    grid = do.pivot_grid(page, pivot)
    assert len(grid[1]) == 8
    page.click(f'{pivot} [data-act="continue"]')
    page.wait_for_function("document.querySelector('.dv-bar .dt-name')?.textContent.trim() !== 'shipments'")
    made = page.url.rsplit("/", 1)[1]
    do.shows(page, "8 × 2", "End")
    before = do.state(app, case_id)

    app.stop()
    # a click while the app is down: said plainly, and gone again when contact is back
    page.locator(f'li.fg-in[data-table="{table}"]').click()   # the node of the table it reads
    page.wait_for_selector("text=Lost contact")
    app.start()
    page.wait_for_selector("text=Lost contact", state="detached", timeout=20000)

    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    after = do.state(app, case_id)
    assert after["recipe"] == before["recipe"] and after["rev"] == before["rev"]
    assert {nid: node["rows"] for nid, node in after["nodes"].items()} == {nid: node["rows"] for nid, node in before["nodes"].items()}
    do.open_table(page, "shipments")
    do.shows(page, "24,034 × 15", "End")
    assert do.ops(page) == ["set_types", "text", "dedupe", "view.pivot"]
    assert do.pivot_grid(page, do.select(page, pivot_id)) == grid
    # the table made from the pivot hangs from its node
    out = page.locator(f'li.fg-out[data-table="{made}"]')
    assert out.count() == 1
    assert page.evaluate("(made) => document.querySelector(`path.fg-edge[data-edge^='out:${made}:']`) !== null", made)
    # undo still reaches back across the restart
    blur(page)
    page.keyboard.press(do.UNDO)
    do.until(lambda: made not in do.state(app, case_id)["recipe"]["nodes"])
    page.wait_for_selector("li.fg-out", state="detached")


# ---- two windows on one case ------------------------------------------------------------------------------

def shown_again(page) -> None:
    """What the browser tells a window when its tab is brought to the front."""
    page.evaluate("""() => { for (const state of ['hidden', 'visible']) {
        Object.defineProperty(document, 'visibilityState', { value: state, configurable: true });
        document.dispatchEvent(new Event('visibilitychange')); } }""")


def test_two_windows_on_one_case_lose_nothing(app, new_page, watch, case_id):
    watch.allow(r"http 409: POST .*/nodes/n1/steps")  # the refusal of a change made on an old picture of the case
    first = new_page()
    second = new_page(context=first.context)
    for page in (first, second):
        do.open_case(page, app, case_id, "n1")
    n = len(do.steps_of(app, case_id, "n1"))

    # a board in the first window; the second, still showing the old path, tries another
    do.add(first, "exact copies")
    do.form(first, "Deduplicate")
    do.says(first, "36 of 24,070 rows removed")
    do.apply(first)
    do.shows(first, "24,034 × 15")
    do.add(second, "stats")
    second.wait_for_selector("text=Changed in another window: newest version shown.")
    second.wait_for_function("(n) => document.querySelectorAll('li.pb[data-op]').length === n", arg=n + 1)
    do.shows(second, "24,034 × 15")  # the newest is on screen
    assert [made["op"] for made in do.steps_of(app, case_id, "n1")[n:]] == ["dedupe"]  # nothing was changed behind the person's back
    stats_id, stats = do.add_view(second, app, case_id, "n1", "stats", "stats")
    second.wait_for_selector(f'{stats} .bd-stats[data-ready="true"]')
    assert second.locator(f'{stats} tr.bs-row[data-col="carrier"] td[data-stat="filled"]').inner_text() == "24,034"

    # the first window, shown again, has the node of the second; a bar kept there shows in the second
    shown_again(first)
    first.wait_for_selector(do.board(stats_id))
    hist_id, hist = do.add_view(first, app, case_id, "n1", "histogram", "histogram")
    do.pick_column(first, hist, "Column", "service_level")
    express = do.until(lambda: do.bars(first, hist).get("Express"))
    first.click(f'{hist} .bh-bar[data-label="Express"]')
    first.click(f'{hist} [data-act="keep"]')
    save_as_step(first)
    do.shows(first, f"{express:,} × 15")
    shown_again(second)
    second.wait_for_selector(do.board(hist_id))
    do.to_end(second)
    do.shows(second, f"{express:,} × 15", "End")
    assert do.ops(second) == do.ops(first) == ["set_types", "text", "dedupe", "view.stats", "view.histogram", "filter"]
    first_bars = do.bars(first, do.select(first, hist_id))
    assert do.bars(second, do.select(second, hist_id)) == first_bars


# ---- the dark theme ---------------------------------------------------------------------------------------

def test_the_dark_theme_draws_every_kind_of_board(app, new_page, case_id):
    made = [step(app, case_id, "filter", SUMMIT)] + [view(app, case_id, kind) for kind in ("chart", "histogram", "pivot", "stats", "table")]
    page = new_page(dark=True)
    do.open_case(page, app, case_id, "n1")
    assert page.evaluate("getComputedStyle(document.documentElement).colorScheme.includes('dark') || document.documentElement.dataset.theme === 'dark'")
    chart = drawn(page, made[1])
    page.wait_for_selector(f"{chart} .cp-stage canvas, {chart} .cp-stage svg")
    for found in made[2:]:
        drawn(page, found)   # the table view last: its cells are read below
    # dark grounds and light words on the page, the nodes, the view in the editor and the preview
    shades = page.evaluate("""() => {
      const light = (color) => { const [r, g, b] = color.match(/[\\d.]+/g).map(Number); return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255; };
      const ground = (el) => { for (let at = el; at; at = at.parentElement) { const c = getComputedStyle(at).backgroundColor; if (!/, 0\\)$/.test(c) && c !== 'transparent') return light(c); } return 1; };
      return [...document.querySelectorAll('body, .dv-bar, li.pb .pb-head, aside.fe .fe-head, .bd-table td, .dv-preview .ag-cell, .dv-list-item')]
        .map((el) => [el.className || el.tagName, ground(el), light(getComputedStyle(el).color)]);
    }""")
    assert len(shades) > 20 and all(ground < 0.25 and words > 0.5 for _, ground, words in shades), [s for s in shades if not (s[1] < 0.25 and s[2] > 0.5)][:5]
    do.preview_in_view(page)
    # the light theme and back, by the button
    page.get_by_role("button", name="Light theme").click()
    page.wait_for_function("document.documentElement.dataset.theme === 'light'")
    page.get_by_role("button", name="Dark theme").click()
    page.wait_for_function("document.documentElement.dataset.theme !== 'light'")
    drawn(page, made[1])


# ---- the palette ------------------------------------------------------------------------------------------

def palette(page, text: str, title: str | None = None) -> None:
    """Cmd+K, type, take the line with this title (the text typed, when no other is given)."""
    blur(page)
    page.keyboard.press("ControlOrMeta+k")
    field = page.locator("dialog.palette input")
    field.wait_for()
    field.fill(text)
    page.locator(".palette-row", has=page.locator(".palette-title", has_text=re.compile(f"^{title or re.escape(text)}$"))).first.click()
    page.wait_for_selector("dialog.palette[open]", state="detached")


def test_the_palette_adds_boards_opens_tables_and_saves_files(app, page, case_id, tmp_path):
    table = do.open_case(page, app, case_id, "n1")
    n = len(do.steps_of(app, case_id, table))

    palette(page, "Histogram")  # a view, at the end of the pipeline: selected, its body in the editor
    page.wait_for_selector('li.pb[data-op="view.histogram"].is-selected')
    page.wait_for_selector('aside.fe[data-op="view.histogram"] .pb-body')
    palette(page, "Deduplicate")  # an operation: its form opens after the selected node
    do.form(page, "Deduplicate")
    do.says(page, "36 of 24,070 rows removed")
    do.apply(page)
    do.shows(page, "24,034 × 15")
    assert [made["op"] for made in do.steps_of(app, case_id, table)[n:]] == ["view", "dedupe"]

    page.locator(do.BOARD).nth(0).locator(".pb-title").click()
    page.wait_for_selector(".dt-readonly")
    palette(page, "Last node")
    do.shows(page, "24,034 × 15", "End")

    palette(page, "lanes")
    do.named(page, "lanes")
    do.shows(page, "21 × 4", "End")
    with page.expect_download() as saved:
        palette(page, "Save lanes as a CSV", r"Save lanes as a CSV file \(\.csv\)")
    out = tmp_path / saved.value.suggested_filename
    saved.value.save_as(out)
    lines = out.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0] == "origin_dc,dest_region,std_transit_days,cost_per_kg_usd" and len(lines) == 22

    palette(page, "Undo", "Undo: .+")
    do.until(lambda: len(do.steps_of(app, case_id, table)) == n + 1)


# ---- Map and Flow: one pipeline, one selection, one table below ------------------------------------------

def to_view(page, name: str) -> None:
    page.locator(".dv-bar .dv-view-switch").get_by_role("radio", name=name).click()
    page.wait_for_selector(f'section.dv-path[data-view="{name.lower()}"]')


def test_map_and_flow_are_one_pipeline_with_one_selection(app, page, case_id):
    keep = step(app, case_id, "filter", SUMMIT)
    hist = view(app, case_id, "histogram")
    table = do.open_case(page, app, case_id, "n1")
    assert page.locator('section.dv-path[data-view="flow"]').count() == 1
    n = len(do.steps_of(app, case_id, table))

    # a node selected in Flow is the cell selected in Map; the table below reads there in both
    do.select(page, keep)
    do.shows(page, "8,882 × 15", f"after {n - 1} · Filter")
    to_view(page, "Map")
    page.wait_for_selector(f'li.mc[data-id="{keep["id"]}"].is-selected')
    do.shows(page, "8,882 × 15", f"after {n - 1} · Filter")
    assert page.locator("li.mc").count() == n   # every step a cell, the start too; the view stays a small node
    assert page.locator(f'li.mc-view [data-act="open-flow"]').count() == 1
    do.preview_in_view(page)

    # the start, chosen in Map, is the start in Flow
    page.locator('li.mc[data-id="start"] .mc-title').click()
    do.shows(page, "24,070 × 15", "Start")
    to_view(page, "Flow")
    page.wait_for_selector('li.pb-source[data-id="start"].is-selected')
    do.shows(page, "24,070 × 15", "Start")

    # unsaved code survives Flow and a reload, and the view is kept
    to_view(page, "Map")
    area = f'li.mc[data-id="{keep["id"]}"] .ce'
    code_box.wait_code(page, area, "Summit Parcel")
    code_box.set_code(page, area, code_box.code_in(page, area).replace("Summit Parcel", "Ironwood Freight"))
    page.wait_for_selector(".mp-bar .mp-unsaved")
    to_view(page, "Flow")
    to_view(page, "Map")
    page.wait_for_selector(f'li.mc[data-id="{keep["id"]}"].is-unsaved')
    page.wait_for_timeout(300)   # drafts are written 200 ms after the last key
    page.reload()
    page.wait_for_selector('section.dv-path[data-view="map"]')
    page.wait_for_selector(f'li.mc[data-id="{keep["id"]}"].is-unsaved')
    code_box.wait_code(page, area, "Ironwood Freight")
    assert do.steps_of(app, case_id, table)[n - 2]["op"] == "filter"   # nothing saved
    page.locator(f'li.mc[data-id="{keep["id"]}"] [data-act="discard"]').click()
    page.wait_for_selector(".mp-bar .mp-unsaved", state="detached")

    # a view picked in Map opens in Flow
    page.locator(f'li.mc-view[data-id="{hist["id"]}"] [data-act="open-flow"]').click()
    page.wait_for_selector('section.dv-path[data-view="flow"]')
    page.wait_for_selector(f'{do.board(hist)}.is-selected')
    page.wait_for_selector(f'{do.editor(hist)} .bd-hist[data-ready="true"]')
    do.preview_in_view(page)


# ---- a second, made-up EDA: nothing in the app assumes the practice data ----------------------------------

CLINICS = [("C01", "Harbor", "Coast"), ("C02", "Hillside", "Inland"), ("C03", "Midtown", "Inland"), ("C04", "Pier", "Coast")]
FIRST_DAY = datetime.date(2025, 9, 1)


def visits() -> list[dict]:
    """Visits to clinics: 600 rows over 12 weeks; the Harbor clinic's waits jump by 25 minutes from week 7."""
    rows = []
    for n in range(600):
        code = CLINICS[n % 4][0]
        day = FIRST_DAY + datetime.timedelta(days=(n * 84) // 600)
        wait = 20 + (n * 7) % 11 + (25 if code == "C01" and day >= FIRST_DAY + datetime.timedelta(weeks=6) else 0)
        rows.append({"visit_id": f"V{n + 1:04d}", "clinic": code, "visit_day": day, "kind": "Walk-in" if n % 3 else "Booked", "wait_minutes": wait, "fee": 40 + (n % 5) * 5})
    return rows


def test_a_made_up_case_goes_from_two_files_to_a_pivot_a_kept_row_and_a_chart(app, page, tmp_path):
    rows = visits()
    (tmp_path / "clinics.csv").write_text("clinic_code,clinic_name,district\n" + "".join(",".join(clinic) + "\n" for clinic in CLINICS))
    (tmp_path / "visits.csv").write_text("visit_id,clinic,visit_day,kind,wait_minutes,fee\n" + "".join(
        f"{row['visit_id']},{row['clinic']},{row['visit_day'].isoformat()},{row['kind']},{row['wait_minutes']},{row['fee']}\n" for row in rows))
    case_id = do.new_case(page, app.base)
    do.add_files(page, [str(tmp_path / "visits.csv"), str(tmp_path / "clinics.csv")], count=2)
    table = do.open_table(page, "visits")
    do.shows(page, "600 × 6", "End")

    # the clinics joined on: the key is named differently in the two tables
    do.add(page, "join")
    form = page.locator('.pb-draft form.tf-form[data-kind="join"]')
    form.wait_for()
    page.wait_for_function("document.querySelectorAll('.tf-pair').length === 1")
    do.pick_column(page, ".pb-draft", "Key 1", "clinic")
    do.pick_column(page, ".pb-draft", "Key 1 right", "clinic_code")
    page.wait_for_function("document.querySelector('.tf-fact[data-fact=matched] b')?.textContent === '600'")
    assert page.locator('.tf-fact[data-fact="unmatched"] b').inner_text() == "0" and page.locator('.tf-fact[data-fact="rows"] b').inner_text() == "600"
    form.get_by_role("button", name="Join").click()
    page.wait_for_function("document.querySelector('.dv-bar .dt-name')?.textContent.trim() !== 'visits'")
    joined = page.url.rsplit("/", 1)[1]
    do.shows(page, "600 × 8", "End")
    assert do.state(app, case_id)["recipe"]["nodes"][joined]["inputs"][0] == table

    # the average wait by clinic: Harbor stands out; its row kept
    pivot_id, pivot = do.add_view(page, app, case_id, joined, "pivot table", "pivot")
    do.pick_column(page, pivot, "Rows", "clinic_name")
    page.click(f"{pivot} .fe-title")
    page.select_option(f'{pivot} select[aria-label="Value 1: calculation"]', label="Mean")
    do.pick_column(page, pivot, "Value 1", "wait_minutes")
    do.until(lambda: len(do.pivot_grid(page, pivot)[0]) == 2 and len(do.pivot_grid(page, pivot)[1]) == 4)
    want = {name: [row["wait_minutes"] for row in rows if row["clinic"] == code] for code, name, _ in CLINICS}
    shown = {cells[0]: float(cells[1]) for cells in do.pivot_grid(page, pivot)[1]}
    assert set(shown) == set(want) and all(abs(shown[name] - sum(waits) / len(waits)) < 0.06 for name, waits in want.items()), shown
    assert max(shown, key=shown.get) == "Harbor"
    page.locator(f"{pivot} th.bp-row", has_text="Harbor").click()
    page.click(f'{pivot} [data-act="keep"]')
    save_as_step(page)   # Keep is a preview filter chip (SPEC 37); the node comes on request
    do.shows(page, "150 × 8")
    assert do.steps_of(app, case_id, joined)[-1]["params"] == {"where": {"col": "clinic_name", "op": "=", "value": "Harbor"}, "mode": "keep"}

    # the wait by week: the jump is in the chart's data
    _, chart = do.add_view(page, app, case_id, joined, "chart", "chart")
    page.click(f'{chart} .cp-type[data-type="line"]')
    do.pick_column(page, chart, "X", "visit_day")
    page.select_option(f'{chart} select[aria-label="Y 1: calculation"]', label="Mean")
    do.pick_column(page, chart, "Y 1", "wait_minutes")
    page.click(f'{chart} [data-act="options"]')
    page.get_by_label("Dates by").select_option(label="Week")
    page.keyboard.press("Escape")
    page.wait_for_selector(f'{chart} .cp[data-ready="true"]')
    weeks = do.until(lambda: (data := do.chart_data(page, chart)) and len(data) == 12 and data)
    harbor = [row for row in rows if row["clinic"] == "C01"]
    by_week = [[row["wait_minutes"] for row in harbor if (row["visit_day"] - FIRST_DAY).days // 7 == week] for week in range(12)]
    assert [round(float(value), 4) for _, value in weeks] == [round(sum(waits) / len(waits), 4) for waits in by_week]
    assert max(float(value) for _, value in weeks[:6]) < 30 < 45 < min(float(value) for _, value in weeks[6:])
    assert weeks[6][0] == "Oct 13, 2025"
    do.preview_in_view(page)

    # nothing of the practice EDA leaks into another EDA
    said = page.locator("body").inner_text()
    for word in ("Kestrel", "Reno", "shipment", "carrier", "late"):
        assert word not in said, word

    # the pipeline as a script, run on its own next to the two files: the app's table, cell by cell
    to_view(page, "Map")
    with page.expect_download() as got:
        page.click('.mp-bar [data-act="script"]')
    script = tmp_path / "joined.py"
    got.value.save_as(script)
    shipped = plain.Http(app.base).send("GET", f"/api/cases/{case_id}/nodes/{joined}/export?format=csv")
    exported = list(csv.DictReader(io.StringIO(shipped.decode("utf-8-sig"), newline="")))
    assert len(exported) == 150 and plain.same_cells(plain.run_script(script.read_bytes(), tmp_path, sys.executable), exported) == 150 * 8


# ---- a long path ------------------------------------------------------------------------------------------

def test_a_path_of_forty_boards_scrolls_and_is_edited_without_lag(app, page, case_id, capsys):
    made = [step(app, case_id, "filter", {"where": {"col": "units", "op": ">", "value": 0}, "mode": "keep"})]
    made.append(view(app, case_id, "pivot"))
    for i in range(17):
        made.append(step(app, case_id, "sort", {"by": [{"col": "units", "dir": "asc" if i % 2 else "desc"}]}))
    middle = step(app, case_id, "filter", {"where": {"col": "weight", "op": ">", "value": 1}, "mode": "keep"})
    made += [middle, view(app, case_id, "histogram")]
    for i in range(15):
        made.append(step(app, case_id, "sort", {"by": [{"col": "weight", "dir": "asc" if i % 2 else "desc"}]}))
    made += [view(app, case_id, "chart"), view(app, case_id, "stats")]
    top, hist, chart = made[1], made[20], made[36]
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url.rsplit("/", 1)[1]) if request.method == "POST" and request.url.rsplit("/", 1)[1] in ("pivot", "histogram", "data", "stats") else None)
    clock = do.Clock()

    with clock.stage("open a path of 40 boards"):
        with clock.wait("the path and the rows"):
            table = do.open_case(page, app, case_id, "n1")
            page.wait_for_function("document.querySelectorAll('li.pb[data-op]').length === 40")
        rows = rows_at_end(app, case_id, table)
        do.shows(page, f"{rows:,} × 15", "End")
        do.preview_in_view(page)

    def in_view(card: str) -> bool:
        return page.evaluate("""(card) => { const r = document.querySelector(card).getBoundingClientRect(), p = document.querySelector('.fg-view').getBoundingClientRect();
            return r.left < p.right && r.right > p.left; }""", card)

    with clock.stage("scroll"):
        with clock.wait("the last board, drawn"):
            drawn(page, made[-1])
        with clock.wait("the chart, drawn"):
            drawn(page, chart)
        with clock.wait("the first display board, drawn"):
            drawn(page, top)
        with clock.wait("the histogram in the middle, drawn"):
            bars = do.bars(page, drawn(page, hist))
        assert in_view(do.board(hist)) and not in_view(do.board(made[-1]))
        # the wheel moves along the graph (nothing above or below it), and the preview stays where it is
        before = page.evaluate("document.querySelector('.fg-view').scrollLeft")
        at = box(page, ".fg-view")
        page.mouse.move(at["x"] + at["width"] / 3, at["y"] + at["height"] / 3)
        with clock.wait("the graph after the wheel"):
            page.mouse.wheel(0, 600)
            page.wait_for_function("(before) => document.querySelector('.fg-view').scrollLeft > before + 300", arg=before)
        do.preview_in_view(page)

    with clock.stage("edit a node in the middle"):
        seen = len(asked)
        card = do.board(middle)
        page.click(f"{card} .pb-title")
        page.keyboard.press("Enter")   # into its form in the editor
        form = page.locator(f"{do.editor(middle)} .pb-body .dp-form")
        form.wait_for()
        form.get_by_label("Condition 1: value").fill("5")
        with clock.wait("the changed board and its rows"):
            form.get_by_role("button", name=re.compile("^Save")).click()
            form.wait_for(state="detached")
            fewer = do.until(lambda: (now := rows_at_end(app, case_id, table)) < rows and now)
            do.to_end(page)
            do.shows(page, f"{fewer:,} × 15", "End")
        with clock.wait("the histogram below it, drawn again"):
            do.until(lambda: (now := do.bars(page, drawn(page, hist))) != bars and sum(now.values()) == fewer)
        # only the boards below the change asked again: not the pivot above it
        page.wait_for_timeout(500)
        assert "pivot" not in asked[seen:] and "histogram" in asked[seen:], asked[seen:]

    with clock.stage("add, switch off, delete"):
        seen = len(asked)
        do.add(page, "filter rows", at="39")  # on the link before the last node
        form = do.form(page, "Filter")
        do.pick_column(page, ".pb-draft", "Condition 1: column", "carrier")
        form.get_by_label("Condition 1: value").fill("Summit Parcel")
        with clock.wait("the new board and its rows"):
            do.apply(page)
            page.wait_for_function("document.querySelectorAll('li.pb[data-op]').length === 41")
            do.to_end(page)
            least = rows_at_end(app, case_id, table)
            do.shows(page, f"{least:,} × 15", "End")
        new = do.steps_of(app, case_id, table)[39]
        assert new["op"] == "filter" and 0 < least < fewer
        with clock.wait("the board switched off"):
            page.click(f"{do.board(new)} .pb-tools .ui-switch")
            page.wait_for_selector(f"{do.board(new)}.is-off")
            do.shows(page, f"{fewer:,} × 15", "End")
        with clock.wait("the node deleted"):
            page.click(f'{do.select(page, new)} [data-act="delete"]')
            page.wait_for_function("document.querySelectorAll('li.pb[data-op]').length === 40")
            do.shows(page, f"{fewer:,} × 15", "End")
        page.wait_for_timeout(500)
        # the boards above the place of the change were not asked again
        assert not {"pivot", "histogram", "data"} & set(asked[seen:]), asked[seen:]
        do.preview_in_view(page)

    with capsys.disabled():
        print("\n\nA PATH OF 40 BOARDS, timed (a person's waits)\n" + clock.table())
    assert not clock.slow(), clock.slow()
