"""The chart board (js/views/chart/panel.js inside a board of the path), driven by clicking in the workspace on
the practice case. A bar, a line by week with a split, a scatter and a histogram are built from the wells, and
the numbers on screen (the Data grid under the chart) are compared with a plain-Python group-by over the rows of
the table as the app exports them. The selected columns draw a first chart; the chart is saved in its board and
shows the rows at its place in the path; a clicked mark is kept or removed by a filter board right below and
Undo takes it back; the board fits a narrow and a wide window, in light and in dark.
"""

from __future__ import annotations

import csv
import io
import re
import time
import urllib.request
from collections import Counter, defaultdict
from datetime import date, timedelta

import pytest

from tests.verification.ui.chips import chip_count, kept_as_chip, save_as_step

PANEL = "aside.fe .cp"   # the chart of the selected view node, drawn in the editor beside the graph
READY = 'aside.fe .cp[data-ready="true"]'


def reselect(page, step_id: str) -> None:
    """Select the chart node again: Keep, Remove or a new node select the node they add."""
    page.locator(f'li.pb[data-id="{step_id}"] .pb-title').click()
    page.wait_for_selector(f'aside.fe[data-id="{step_id}"] .cp')


def until(check, timeout: float = 15.0, every: float = 0.05):
    end = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError("still not true after %.0f s" % timeout)
        time.sleep(every)


@pytest.fixture
def case(app):
    return app.sample_case()


@pytest.fixture
def rows(app, case) -> list[dict]:
    """The shipments table as the app exports it, read with the csv module."""
    request = urllib.request.Request(f"{app.base}/api/cases/{case}/nodes/n1/export?format=csv", headers={"X-Auger": "1"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return list(csv.DictReader(io.StringIO(answer.read().decode("utf-8-sig"))))


def open_panel(page, app, case: str, columns: str = "", width: int = 1440, height: int = 900) -> None:
    """The workspace on shipments with a new chart board at the end of its path, started from these columns."""
    page.set_viewport_size({"width": width, "height": height})
    page.goto(f"{app.base}/#/c/{case}/t/n1")
    page.wait_for_selector(".ag-row .ag-cell")
    for i, name in enumerate(filter(None, columns.split(","))):
        header = page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile(f"^{re.escape(name)}$")))
        header.click(modifiers=["ControlOrMeta"] if i else [])
    page.click('.pp-add[data-at="end"]')
    page.locator(".dv-ops-body input").fill("chart")
    page.locator(".dv-ops-body input").press("Enter")
    page.wait_for_selector(f"{PANEL} .cp-wells")


def chart_step(app, case: str) -> dict:
    return [step for step in app.get(case, "/state?wait=1")["recipe"]["nodes"]["n1"]["steps"] if step["op"] == "view"][-1]


def pick_type(page, kind: str) -> None:
    page.click(f'{PANEL} .cp-type[data-type="{kind}"]')


def pick_column(page, label: str, name: str, scope: str = PANEL) -> None:
    """Type into a column picker and take the option with exactly that name."""
    page.click(f'{scope} input[aria-label="{label}"]')
    page.keyboard.type(name)
    page.locator(".ui-option", has=page.locator(".ui-option-label", has_text=re.compile(f"^{re.escape(name)}$"))).click()


def pick(page, label: str, option: str) -> None:
    page.select_option(f'select[aria-label="{label}"]', label=option)


def options(page) -> None:
    """Open the options behind "..."."""
    if not page.locator(".cp-options").is_visible():
        page.click(f'{PANEL} [data-act="options"]')
    page.wait_for_selector(".cp-options")


def grid(page) -> tuple[list[str], list[list]]:
    """(column names, rows) of the Data grid once the chart on screen is the one that was asked for. A number
    is read from the cell's data-v (the number in full), a label from its text."""
    page.wait_for_selector(READY)
    if page.locator(".cp-grid").count() == 0:
        page.click(f'{PANEL} [data-act="data"]')
    page.wait_for_selector(f"{READY} .cp-grid")
    return page.evaluate("""() => {
        const table = document.querySelector('.cp-grid table');
        const cell = (td) => (td.dataset.v === undefined ? td.textContent : td.dataset.v === '' ? null : Number(td.dataset.v));
        return [[...table.querySelectorAll('thead th')].map((th) => th.textContent),
                [...table.querySelectorAll('tbody tr')].map((tr) => [...tr.children].map(cell))];
    }""")


def units_by_carrier(rows: list[dict]) -> list[list]:
    totals: dict[str, int] = defaultdict(int)
    for row in rows:
        totals[row["carrier"]] += int(row["units"])
    return [[name, value] for name, value in sorted(totals.items(), key=lambda item: -item[1])]


def table_rows(app, case: str, table: str = "n1") -> int:
    return app.get(case, "/state?wait=1")["nodes"][table]["rows"]


def test_a_bar_built_by_clicking_shows_the_group_by(app, case, rows, page):
    open_panel(page, app, case)
    assert page.locator(f"{PANEL} .cp-type").count() == 9 and page.inner_text(".cp-note") == "Pick X"
    pick_column(page, "X", "carrier")
    pick(page, "Y 1: calculation", "Sum")
    pick_column(page, "Y 1", "units")
    columns, found = grid(page)
    expected = units_by_carrier(rows)
    assert columns == ["carrier", "Sum units"] and found == expected
    assert page.inner_text(".cp-title") == "Sum units by carrier"
    assert page.locator(".cp-stage canvas").count() == 1

    options(page)
    page.fill('input[aria-label="Top"]', "3")
    until(lambda: len(grid(page)[1]) == 4)
    assert grid(page)[1] == [*expected[:3], ["Other", sum(value for _, value in expected[3:])]]
    options(page)
    page.uncheck(".cp-options .ui-check input")
    until(lambda: len(grid(page)[1]) == 3)
    options(page)
    page.click('.cp-options .ui-switch:has-text("Horizontal") button')
    page.click('.cp-options .ui-switch:has-text("Value labels") button')
    page.fill('input[aria-label="Title"]', "Units moved")
    until(lambda: page.inner_text(".cp-title") == "Units moved")
    assert grid(page)[1] == expected[:3]  # how it is drawn changes no number


def test_a_line_by_week_with_a_split(app, case, rows, page):
    open_panel(page, app, case)
    pick_type(page, "line")
    pick_column(page, "X", "ship_date")
    options(page)
    pick(page, "Dates by", "Week")
    page.keyboard.press("Escape")
    pick_column(page, "Split", "service_level")
    columns, found = grid(page)
    counted: Counter = Counter()
    for row in rows:
        day = date.fromisoformat(row["ship_date"][:10])
        counted[day - timedelta(days=day.weekday()), row["service_level"]] += 1
    weeks = sorted({week for week, _ in counted})
    levels = sorted({level for _, level in counted})
    assert columns == ["week of ship_date", *levels] and len(found) == len(weeks)
    assert [row[1:] for row in found] == [[counted[week, level] for level in levels] for week in weeks]
    assert found[0][0] == f"{weeks[0]:%b} {weeks[0].day}, {weeks[0].year}"
    assert page.inner_text(".cp-title") == "Rows by ship_date and service_level"


def test_a_scatter_and_a_histogram(app, case, rows, page):
    open_panel(page, app, case)
    pick_type(page, "scatter")
    assert page.inner_text(".cp-note") == "Pick X" and page.locator('select[aria-label="Y 1: calculation"]').count() == 0
    pick_column(page, "X", "weight")
    pick_column(page, "Y 1", "units")
    columns, found = grid(page)
    have = Counter((float(row["weight"]), float(row["units"])) for row in rows)
    assert columns == ["weight", "units"] and len(found) == 2000
    assert all(have[x, y] >= times for (x, y), times in Counter(map(tuple, found)).items())

    pick_type(page, "hist")
    until(lambda: grid(page)[0] == ["From", "To", "Rows"])
    bars = grid(page)[1]
    weights = [float(row["weight"]) for row in rows]
    assert sum(bar[2] for bar in bars) == len(weights)
    assert all(sum(1 for value in weights if low <= value < high) == n for low, high, n in bars)
    assert page.locator(f'{PANEL} [data-well="y"]').count() == 0
    options(page)
    page.fill('input[aria-label="Bars"]', "5")
    until(lambda: len(grid(page)[1]) < len(bars))
    assert sum(bar[2] for bar in grid(page)[1]) == len(weights)


def test_the_selected_columns_draw_the_first_chart_and_the_board_keeps_it(app, case, rows, page):
    open_panel(page, app, case, columns="carrier,units")
    columns, found = grid(page)  # no click was needed
    assert columns == ["carrier", "Sum units"] and found == units_by_carrier(rows)
    assert page.get_attribute(f'{PANEL} .cp-type[data-type="bar"]', "aria-pressed") == "true"
    page.click(f'{PANEL} input[aria-label="X"]')
    assert page.locator(".ui-option .ui-option-label").all_inner_texts()[:2] == ["carrier", "units"]  # offered first
    page.keyboard.press("Escape")

    pick_type(page, "area")  # changed by hand: saved in the board
    until(lambda: chart_step(app, case)["params"]["spec"]["type"] == "area")
    assert chart_step(app, case)["params"]["spec"]["x"] == "carrier" and chart_step(app, case)["params"]["type"] == "chart"
    page.keyboard.press("ControlOrMeta+z")  # Undo takes the change back, on screen too
    until(lambda: chart_step(app, case)["params"]["spec"]["type"] == "bar")
    page.wait_for_selector(f'{PANEL} .cp-type[data-type="bar"][aria-pressed="true"]')
    pick_type(page, "area")
    until(lambda: chart_step(app, case)["params"]["spec"]["type"] == "area")

    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    reselect(page, chart_step(app, case)["id"])
    page.wait_for_selector(READY)
    assert page.get_attribute(f'{PANEL} .cp-type[data-type="area"]', "aria-pressed") == "true"
    assert page.input_value(f'{PANEL} input[aria-label="X"]') == "carrier"
    assert grid(page) == [columns, found]
    page.click(f'{PANEL} [data-act="clear"]')  # start over: nothing is selected in the grid now
    until(lambda: page.locator(".cp-note").count() == 1 and page.inner_text(".cp-note") == "Pick X")


def test_a_chart_shows_the_rows_at_its_place_in_the_path(app, case, rows, page):
    open_panel(page, app, case, columns="carrier")
    everything = grid(page)[1]
    assert sum(row[1] for row in everything) == len(rows)
    chart = chart_step(app, case)
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url) if request.url.endswith("/charts/data") else None)

    # a filter board above the chart narrows it
    at = page.locator("li.pb[data-op]").evaluate_all("(els, id) => els.findIndex((el) => el.dataset.id === id)", chart["id"])
    page.click(f'.pp-add[data-at="{at}"]')
    page.locator(".dv-ops-body input").fill("filter rows")
    page.locator(".dv-ops-body input").press("Enter")
    form = page.locator(".pb-draft .dp-form")
    pick_column(page, "Condition 1: column", "service_level", scope=".pb-draft")
    form.get_by_label("Condition 1: value").fill("Express")
    form.get_by_role("button", name=re.compile("^Apply")).click()
    page.wait_for_selector(".pb-draft", state="detached")
    express = Counter(row["carrier"] for row in rows if row["service_level"] == "Express")
    reselect(page, chart["id"])
    until(lambda: grid(page)[1] != everything)
    assert sorted(map(tuple, grid(page)[1])) == sorted(express.items())
    steps = app.get(case, "/state?wait=1")["recipe"]["nodes"]["n1"]["steps"]
    assert [step["op"] for step in steps[-2:]] == ["filter", "view"]

    # a board below the chart does not: the chart is not even asked for again
    narrowed, drawn = grid(page)[1], len(asked)
    page.click('.pp-add[data-at="end"]')
    page.locator(".dv-ops-body input").fill("filter rows")
    page.locator(".dv-ops-body input").press("Enter")
    form = page.locator(".pb-draft .dp-form")
    pick_column(page, "Condition 1: column", "carrier", scope=".pb-draft")
    form.get_by_label("Condition 1: value").fill("Summit Parcel")
    form.get_by_role("button", name=re.compile("^Apply")).click()
    until(lambda: table_rows(app, case) == express["Summit Parcel"])
    page.wait_for_selector(".pb-draft", state="detached")
    reselect(page, chart["id"])
    page.wait_for_timeout(600)
    assert grid(page)[1] == narrowed and len(asked) == drawn


def steady(page) -> None:
    """Wait until the chart stays where it is: a new board is scrolled into view, and a click aimed before that misses."""
    page.wait_for_function("""() => new Promise((done) => {
        const at = () => { const box = document.querySelector('.cp-stage .cd-echart-canvas')?.getBoundingClientRect(); return box ? `${box.left},${box.top},${box.width},${box.height}` : ''; };
        const was = at();
        setTimeout(() => done(was !== '' && was === at()), 250);
    })""")


def test_a_clicked_bar_is_kept_or_removed_by_a_board_below_and_undo_takes_it_back(app, case, rows, page):
    open_panel(page, app, case, columns="carrier")
    found = grid(page)[1]
    assert page.locator(".cp-mark").count() == 0
    steady(page)
    at = page.evaluate("""() => {
        const host = document.querySelector('.cp-stage .cd-echart-canvas');
        const [x, y] = echarts.getInstanceByDom(host).convertToPixel({ seriesIndex: 0 }, [1, 0]);
        const box = host.getBoundingClientRect();
        return [box.left + x, box.top + y - 12];
    }""")
    page.mouse.click(*at)  # the second bar
    page.wait_for_selector(".cp-mark")
    assert page.inner_text(".cp-mark-name") == f"carrier: {found[1][0]}"
    assert grid(page)[1] == found  # selecting changes no number
    page.click(f'{PANEL} [data-act="unpick"]')
    assert page.locator(".cp-mark").count() == 0

    page.focus(".cp-stage .cd-echart-canvas")  # the same with the keyboard: the first bar
    page.keyboard.press("Home")
    page.keyboard.press("Enter")
    page.wait_for_selector(".cp-mark")
    assert page.inner_text(".cp-mark-name") == f"carrier: {found[0][0]}"
    assert page.locator(".cp-mark button").all_inner_texts()[:2] == ["Keep", "Remove"]
    before = table_rows(app, case)
    assert before == len(rows)
    page.click(f'{PANEL} [data-act="keep"]')
    page.wait_for_selector(".cp-mark", state="detached")
    kept_as_chip(page, lambda: table_rows(app, case), before)   # a preview filter: only the table below changes
    chip_count(page, found[0][1], before)
    save_as_step(page)   # the Filter node, on request
    until(lambda: table_rows(app, case) == found[0][1])
    steps = app.get(case, "/state?wait=1")["recipe"]["nodes"]["n1"]["steps"]
    assert [step["op"] for step in steps[-2:]] == ["view", "filter"]  # right below the chart
    assert steps[-1]["params"] == {"where": {"col": "carrier", "op": "=", "value": found[0][0]}, "mode": "keep"}
    chart = steps[-2]["id"]
    page.wait_for_selector('aside.fe[data-op="filter"]')   # the new node is selected: the editor shows it
    reselect(page, chart)
    assert grid(page)[1] == found  # the chart stands before the new node: it shows what flows into it
    page.click('.ui-toast button:has-text("Undo")')
    until(lambda: table_rows(app, case) == before)
    reselect(page, chart)

    page.focus(".cp-stage .cd-echart-canvas")
    page.keyboard.press("Home")
    page.keyboard.press("Enter")
    page.click(f'{PANEL} [data-act="remove"]')
    kept_as_chip(page, lambda: table_rows(app, case), before)
    chip_count(page, before - found[0][1], before)
    save_as_step(page)
    until(lambda: table_rows(app, case) == before - found[0][1])
    last = app.get(case, "/state?wait=1")["recipe"]["nodes"]["n1"]["steps"][-1]
    assert last["params"] == {"where": {"col": "carrier", "op": "=", "value": found[0][0]}, "mode": "remove"}
    page.wait_for_selector('aside.fe[data-op="filter"]')
    page.keyboard.press("ControlOrMeta+z")
    until(lambda: table_rows(app, case) == before)


def test_the_image_and_the_numbers(app, case, page):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    open_panel(page, app, case, columns="origin_dc")
    columns, found = grid(page)
    page.click(f'{PANEL} [data-act="copy"]')
    copied = until(lambda: page.evaluate("navigator.clipboard.readText()"))
    assert copied.split("\n") == ["\t".join(columns), *("\t".join(str(value) for value in row) for row in found)]
    with page.expect_download() as saved:
        page.click(f'{PANEL} [data-act="image"]')
    assert saved.value.suggested_filename == "Rows by origin_dc.png"
    page.click(f'{PANEL} [data-act="copy-image"]')
    until(lambda: page.evaluate("navigator.clipboard.read().then((items) => items.flatMap((item) => [...item.types]))") == ["image/png"])

    for label, act in (("Save image", "image"), ("Copy image", "copy-image"), ("Data", "data"), ("Options", "options"), ("Start over", "clear")):
        assert page.get_attribute(f'{PANEL} [data-act="{act}"]', "aria-label") == label
    assert page.locator(f'{PANEL} [data-act="table"], {PANEL} [data-act="close"]').count() == 0


def test_every_control_is_reached_with_the_keyboard(app, case, page):
    open_panel(page, app, case, columns="carrier")
    page.wait_for_selector(READY)
    controls = page.evaluate(f"""() => [...document.querySelectorAll('{PANEL} button, {PANEL} select, {PANEL} input, {PANEL} .cd-echart-canvas')]
        .filter((el) => !el.disabled).map((el) => el.tabIndex)""")
    assert len(controls) >= 18 and all(index >= 0 for index in controls)
    page.focus(f'{PANEL} .cp-type[data-type="area"]')
    page.keyboard.press("Enter")
    assert page.get_attribute(f'{PANEL} .cp-type[data-type="area"]', "aria-pressed") == "true"
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.dataset.type") == "scatter"
    grid(page)
    tall = page.locator(".cp-data").bounding_box()["height"]
    page.focus(f"{PANEL} .ui-pane-handle")  # the divider above the numbers
    page.keyboard.press("ArrowDown")
    assert page.locator(".cp-data").bounding_box()["height"] <= tall - 15


@pytest.mark.parametrize("dark, width, height", [(False, 1440, 900), (True, 1100, 700), (False, 760, 700), (True, 760, 700)])
def test_it_fits_its_board_in_a_wide_and_a_narrow_window(app, case, new_page, dark, width, height):
    page = new_page(dark=dark)
    open_panel(page, app, case, columns="ship_date", width=width, height=height)
    # the chart fills the editor beside the graph, inside the window, above the table
    page.wait_for_selector(f"{READY} .cp-stage canvas")
    box, card = page.locator(PANEL).bounding_box(), page.locator("aside.fe .fe-view").bounding_box()
    under = page.locator(".dv-preview").bounding_box()
    assert box["x"] >= card["x"] - 0.5 and box["x"] + box["width"] <= card["x"] + card["width"] + 0.5
    assert abs(box["height"] - card["height"]) <= 1 and box["height"] >= 200 and box["y"] + box["height"] <= under["y"] + 0.5
    assert page.evaluate(f"(() => {{ const el = document.querySelector('{PANEL}'); return el.scrollWidth <= el.clientWidth && el.scrollHeight <= el.clientHeight; }})()")
    for selector in (".cp-type", "[data-act]", ".cp-wells input", ".cp-stage canvas"):
        for item in page.locator(f"{PANEL} {selector}").all():
            at = item.bounding_box()
            assert at and at["x"] >= box["x"] and at["x"] + at["width"] <= box["x"] + box["width"] + 0.5, selector
            assert at["y"] >= box["y"] and at["y"] + at["height"] <= box["y"] + box["height"] + 0.5, selector
    canvas = page.locator(f"{PANEL} .cp-stage canvas").bounding_box()
    assert canvas["width"] >= 200 and canvas["height"] >= 100
    beside = page.evaluate("getComputedStyle(document.querySelector('.cp-body')).flexDirection")
    assert beside == ("row" if box["width"] >= 600 else "column")
    ink, paper = page.evaluate("[getComputedStyle(document.querySelector('.cp-title')).color, getComputedStyle(document.querySelector('.cp')).backgroundColor]")
    assert ink != paper and (paper == "rgb(26, 26, 25)") == dark

    # the tables are hidden and the editor is dragged wider (the graph gives way): the chart follows
    page.locator('.ui-pane-tab[aria-label="Hide the tables"]').click()
    handle = page.locator('.ui-pane-handle[aria-label="Resize the editor"]').bounding_box()
    x, y = handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x - 60, y)
    page.mouse.move(x - 120, y)
    page.mouse.up()
    until(lambda: abs(page.locator(f"{PANEL} .cp-stage canvas").bounding_box()["width"] - canvas["width"]) > 40)
    assert page.evaluate(f"(() => {{ const el = document.querySelector('{PANEL}'); return el.scrollWidth <= el.clientWidth; }})()")
