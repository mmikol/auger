"""The Map view: the pipeline's graph with every node a Python cell (SPEC 21, 24).

Two small files of our own (orders: 6 rows, customers: 3) so every number below is worked out by hand:
orders  id  cust        amount  when
        1   acme        10.5    2024-01-02
        2   Bolt, Inc   -       2024-02-03
        3   ACME        7       -
        4   zed         3       2023-12-31
        5   acme        20      2024-03-01
        6   cora        0.5     2024-03-02
customers: acme North, "Bolt, Inc" South, cora (no region).

The generated code of a filter is edited, tried out (the rows go to the table below), saved (Flow shows a Python
node with Reset to form and no code), reset (the form is back with the very same rows). An error marks its line,
print() output shows under the code, a run that takes too long says so. A Python node is added from the add menu in
both views and typed with Tab, Shift+Tab and Enter; a Python table reads two tables; a Group by saved as code goes
back to its form. Unsaved code survives Flow and a reload. 60 cells open, select, take keys and pan smoothly
(measured). Screenshots at 1440 and 1100, light and dark, go to the scratch folder named by MAP_SHOTS."""

from __future__ import annotations

import json
import os
import time
import urllib.request
import uuid
from pathlib import Path

import pytest

from tests.verification.ui import code_box
from tests.verification.ui.conftest import App
from tests.verification.ui.steps import until

ORDERS = 'id,cust,amount,when\n1,acme,10.5,2024-01-02\n2,"Bolt, Inc",,2024-02-03\n3,ACME,7,\n4,zed,3,2023-12-31\n5,acme,20,2024-03-01\n6,cora,0.5,2024-03-02\n'
CUSTOMERS = 'cust,region\nacme,North\n"Bolt, Inc",South\ncora,\n'
MOD = "ControlOrMeta"
SHOTS = os.environ.get("MAP_SHOTS")


def upload(app: App, case_id: str, files: dict[str, str]) -> None:
    boundary = f"----map{uuid.uuid4().hex}"
    body = b""
    for name, text in files.items():
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
                 "Content-Type: text/csv\r\n\r\n").encode() + text.encode() + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    request = urllib.request.Request(app.base + f"/api/cases/{case_id}/files", data=body, method="POST",
                                     headers={"X-Auger": "1", "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        assert answer.status == 200


def make_eda(app: App) -> tuple[str, dict[str, str]]:
    case_id = app.new_case("Map")
    upload(app, case_id, {"orders.csv": ORDERS, "customers.csv": CUSTOMERS})
    nodes = app.get(case_id, "/state?wait=1")["recipe"]["nodes"]
    return case_id, {node["name"]: nid for nid, node in nodes.items()}


def recipe(app: App, case_id: str) -> dict:
    return app.get(case_id, "/state?wait=1")["recipe"]


def rows(app: App, case_id: str, table: str) -> list[list]:
    return app.get(case_id, f"/nodes/{table}/rows?limit=100")["rows"]


def add_step(app: App, case_id: str, table: str, op: str, params: dict) -> str:
    return app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": op, "params": params})["step_id"]


def open_map(page, app: App, case_id: str, table: str) -> None:
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".ag-row .ag-cell")
    to_view(page, "Map")
    page.wait_for_selector('li.mc[data-id="start"] .ce')


def to_view(page, name: str) -> None:
    page.locator(".dv-bar .dv-view-switch").get_by_role("radio", name=name).click()
    page.wait_for_selector(f'section.dv-path[data-view="{name.lower()}"]')


def cell(step: str) -> str:
    return f'li.mc[data-id="{step}"]'


def code_of(page, step: str) -> str:
    return code_box.code_in(page, cell(step) + " .ce")


def wait_code(page, step: str, part: str) -> None:
    code_box.wait_code(page, cell(step) + " .ce", part)


def put_code(page, step: str, text: str) -> None:
    """What a paste of the whole code does: the text is replaced (one edit of the editor), the cell is told."""
    code_box.set_code(page, cell(step) + " .ce", text)


def trial(page) -> str:
    page.wait_for_selector('.dt-at[data-at="run"]')
    return " ".join(page.locator(".dv-preview .dt-size").inner_text().split())


def first_column(page, count: int) -> list[str]:
    """The first column of the rows in the table below, once `count` rows are drawn."""
    rows_of = ".dv-preview .ag-center-cols-container .ag-row"
    page.wait_for_function("([sel, n]) => [...document.querySelectorAll(sel)].filter((r) => r.innerText.trim()).length === n", arg=[rows_of, count])
    return page.locator(rows_of).evaluate_all("els => els.sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top).map((r) => r.querySelector('.ag-cell').innerText.trim())")


def size(page) -> str:
    return " ".join(page.locator(".dv-preview .dt-size").inner_text().split())


def css_colour(page, variable: str) -> str:
    """What a CSS variable of the app resolves to, written as the browser writes a colour."""
    return page.evaluate("""name => { const el = document.createElement('span'); el.style.color = `var(${name})`; document.body.appendChild(el);
      const c = getComputedStyle(el).color; el.remove(); return c; }""", variable)


def coloured(page, step: str, word: str) -> str:
    """The colour the cell's editor (Monaco, once it is made) draws a word of the code in."""
    return page.wait_for_function("""([sel, word]) => { const el = document.querySelector(sel);
      const span = el && el.dataset.engine === 'monaco' && [...el.querySelectorAll('.view-line span span')].find((s) => s.textContent.replace(/\\u00a0/g, ' ').trim() === word);
      return span ? getComputedStyle(span).color : null; }""", arg=[cell(step) + " .ce", word]).json_value()


def shot(page, name: str) -> None:
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


@pytest.fixture
def eda(app):
    return make_eda(app)


def test_edited_code_changes_the_rows_flow_shows_a_python_node_and_reset_brings_the_form_back(app, page, eda):
    case_id, ids = eda
    orders = ids["orders"]
    keep = add_step(app, case_id, orders, "filter", {"where": {"col": "amount", "op": ">", "value": 1}})
    before = rows(app, case_id, orders)
    assert [row[1] for row in before] == ["1", "3", "4", "5"]  # 10.5, 7, 3, 20 are above 1
    open_map(page, app, case_id, orders)
    wait_code(page, keep, "# From Filter")
    generated = code_of(page, keep)
    assert generated.startswith("def node(df):\n    # From Filter") and page.locator(cell(keep) + " .mc-title").inner_text() == "Filter"
    assert page.locator(cell(keep) + " .mc-unsaved").count() == 0 and page.locator(cell(keep) + ' [data-act="save"]').is_disabled()
    assert coloured(page, keep, "def") == css_colour(page, "--tk-k") and coloured(page, keep, '"amount"') == css_colour(page, "--tk-s")

    put_code(page, keep, 'def node(df):\n    # amount over 5\n    return df[df["amount"].gt(5).fillna(False)]\n')  # code of our own: the generated pandas may be written otherwise
    page.wait_for_selector(cell(keep) + ".is-unsaved .mc-unsaved")
    page.locator(cell(keep) + " .ce-input").press(f"{MOD}+Enter")
    # tried on the 6 rows before the filter: 10.5, 7 and 20 are above 5
    assert trial(page) == "3 × 4"
    assert first_column(page, 3) == ["1", "3", "5"]
    assert page.locator(".dv-preview .dt-at").inner_text() == "Run · Filter"
    assert recipe(app, case_id)["nodes"][orders]["steps"][-1]["op"] == "filter"  # a run saves nothing
    shot(page, "map-run-1440")

    page.locator(cell(keep) + " .ce-input").press(f"{MOD}+s")
    page.wait_for_selector(cell(keep) + '[data-op="python"]')
    page.wait_for_selector(cell(keep) + ":not(.is-unsaved)")
    saved = recipe(app, case_id)["nodes"][orders]["steps"][-1]
    assert saved["op"] == "python" and saved["from"]["op"] == "filter" and "gt(5)" in saved["params"]["code"]
    assert [row[1] for row in rows(app, case_id, orders)] == ["1", "3", "5"]
    assert page.locator(cell(keep) + " .mc-title").inner_text() == "Filter" and page.locator(cell(keep) + " .mc-edited").inner_text() == "pandas"
    page.wait_for_selector('.dv-preview .dt-at:not([data-at="run"])')  # a save puts the table back

    to_view(page, "Flow")
    node = f'li.pb[data-id="{keep}"]'
    page.wait_for_selector(node + '[data-op="python"]')
    assert page.locator(node + " .pb-title").inner_text() == "pandas"
    assert page.locator(".dv-path .ce, .dv-path textarea").count() == 0  # no code anywhere in Flow
    page.locator(node + " .pb-title").click()
    page.wait_for_selector(f'aside.fe[data-id="{keep}"] [data-act="reset-form"]')
    assert page.locator("aside.fe textarea").count() == 0 and page.locator("aside.fe .dp-form").count() == 0
    shot(page, "flow-python-node-1440")
    page.locator(node + ' [data-act="reset"]').click()
    page.wait_for_selector(node + '[data-op="filter"]')
    assert rows(app, case_id, orders) == before  # the same rows, identities and order
    last = recipe(app, case_id)["nodes"][orders]["steps"][-1]
    assert last["op"] == "filter" and "from" not in last
    page.locator(node + " .pb-title").click()
    page.wait_for_selector(f'aside.fe[data-id="{keep}"] .dp-form')  # the form is back


def test_an_error_marks_its_line_print_output_shows_and_the_fix_runs(app, page, eda, watch):
    case_id, ids = eda
    watch.allow(r"http 400: PUT .*/steps/s\d+/code$")  # Save refuses code that fails, on purpose below
    orders = ids["orders"]
    keep = add_step(app, case_id, orders, "filter", {"where": {"col": "amount", "op": ">", "value": 1}})
    open_map(page, app, case_id, orders)
    wait_code(page, keep, "def node(df)")
    put_code(page, keep, "def node(df):\n    print('rows', len(df))\n    return df['nope']\n")
    page.locator(cell(keep) + ' [data-act="run"]').click()
    page.wait_for_selector(cell(keep) + " .mc-error")
    said = page.locator(cell(keep) + " .mc-error").inner_text()
    assert said.startswith("Line 3: KeyError") and "did not run" not in said
    page.wait_for_selector(cell(keep) + ' .ce[data-error-line="3"] .ce-mark')
    assert page.locator(cell(keep) + " .ce-mark").count() == 1 and page.locator(cell(keep) + " .ce-gmark").count() == 1
    assert page.locator(cell(keep) + " .mc-out").inner_text() == "rows 6"  # the rows before the filter
    shot(page, "map-error-1440")
    # Save refuses code that fails, with the same line; nothing is saved
    page.locator(cell(keep) + ' [data-act="save"]').click()
    page.wait_for_function("sel => document.querySelector(sel)?.textContent.startsWith('Line 3:')", arg=cell(keep) + " .mc-error")
    assert recipe(app, case_id)["nodes"][orders]["steps"][-1]["op"] == "filter"

    put_code(page, keep, "def node(df):\n    print('kept', int((df['amount'] > 5).sum()))\n    return df[df['amount'] > 5]\n")
    page.locator(cell(keep) + " .ce-input").press(f"{MOD}+Enter")
    assert trial(page) == "3 × 4"
    page.wait_for_function("sel => document.querySelector(sel)?.textContent === 'kept 3'", arg=cell(keep) + " .mc-out")
    assert page.locator(cell(keep) + " .mc-error").count() == 0 and page.locator(cell(keep) + " .ce-mark").count() == 0
    page.locator('[data-act="clear-run"]').click()
    page.wait_for_selector('.dv-preview .dt-at:not([data-at="run"])')


def test_a_run_that_takes_too_long_says_so(browser, new_page, tmp_path, monkeypatch):
    monkeypatch.setenv("AUGER_PY_SECONDS", "2")
    app = App(tmp_path / "slow").start()
    try:
        case_id, ids = make_eda(app)
        orders = ids["orders"]
        keep = add_step(app, case_id, orders, "filter", {"where": {"col": "amount", "op": ">", "value": 1}})
        page = new_page()
        open_map(page, app, case_id, orders)
        wait_code(page, keep, "def node(df)")
        put_code(page, keep, "import time\n\ndef node(df):\n    time.sleep(30)\n    return df\n")
        began = time.perf_counter()
        page.locator(cell(keep) + " .ce-input").press(f"{MOD}+Enter")
        page.wait_for_selector(cell(keep) + " .mc-error", timeout=20000)
        assert time.perf_counter() - began < 12
        assert page.locator(cell(keep) + " .mc-error").inner_text() == "It ran longer than 2 seconds (AUGER_PY_SECONDS) and was stopped."
        assert page.locator(".dv-preview .dt-at").get_attribute("data-at") != "run"
    finally:
        app.stop()


def test_a_python_node_is_added_from_the_add_menu_in_both_views_and_typed_with_tab_and_enter(app, page, eda):
    case_id, ids = eda
    orders = ids["orders"]
    page.goto(f"{app.base}/#/c/{case_id}/t/{orders}")
    page.wait_for_selector(".ag-row .ag-cell")
    to_view(page, "Flow")
    page.click('.pp-add[data-at="end"]')
    page.locator(".dv-ops-body input").fill("python")
    page.locator('.dv-ops-item[data-entry="op.python"]').click()
    page.wait_for_selector('section.dv-path[data-view="map"]')  # the new node opens in Map
    step = until(lambda: next((s["id"] for s in recipe(app, case_id)["nodes"][orders]["steps"] if s["op"] == "python"), None))
    page.wait_for_selector(cell(step) + ".is-selected")
    assert code_of(page, step) == "def node(df):\n    return df\n"
    page.wait_for_function("sel => document.activeElement === document.querySelector(sel)", arg=cell(step) + " .ce-input")  # Monaco's own input

    sel = cell(step) + " .ce"
    page.keyboard.press(f"{MOD}+a")
    page.keyboard.press("Backspace")
    slow = lambda text: page.keyboard.type(text, delay=code_box.TYPE_DELAY_MS)   # a person's pace (brackets close as they do for one)
    slow("def node(df):")
    page.keyboard.press("Enter")  # one stop in after the colon
    slow("# Big amounts")
    page.keyboard.press("Enter")
    slow("if True:")
    page.keyboard.press("Enter")
    slow("big = df['amount'] > 5")
    code_box.close_suggestions(page)  # no suggestion is taken by the Enter below
    page.keyboard.press("Enter")
    page.keyboard.press("Shift+Tab")  # back out of the if
    slow("return df[big]")
    code_box.close_suggestions(page)
    code_box.wait_code_is(page, sel, "def node(df):\n    # Big amounts\n    if True:\n        big = df['amount'] > 5\n    return df[big]")
    code_box.caret_at(page, sel, 5, 1)  # the start of the last line
    page.keyboard.press("Tab")
    code_box.wait_code(page, sel, "\n        return df[big]")
    page.keyboard.press("Shift+Tab")
    code_box.wait_code(page, sel, "\n    return df[big]")
    page.keyboard.press(f"{MOD}+z")  # the editor's undo takes the last indent change back
    code_box.wait_code(page, sel, "\n        return df[big]")
    page.keyboard.press(f"{MOD}+Shift+z")
    code_box.wait_code(page, sel, "\n    return df[big]")
    page.keyboard.press(f"{MOD}+s")
    until(lambda: "return df[big]" in next(s for s in recipe(app, case_id)["nodes"][orders]["steps"] if s["id"] == step)["params"]["code"])
    assert [row[1] for row in rows(app, case_id, orders)] == ["1", "3", "5"]

    to_view(page, "Flow")
    page.wait_for_selector(f'li.pb[data-id="{step}"][data-op="python"]')
    page.wait_for_function("sel => document.querySelector(sel)?.textContent === 'Big amounts'", arg=f'li.pb[data-id="{step}"] .pb-sum')  # under the name "Python" (node-words.js)
    assert page.locator(f'li.pb[data-id="{step}"] [data-act="reset"]').count() == 0  # written as code from the start

    to_view(page, "Map")
    page.click('li.mc[data-id="start"] .mc-title')
    page.click('.pp-add[data-at="0"]')
    page.locator(".dv-ops-body input").fill("python")
    page.locator('.dv-ops-item[data-entry="op.python"]').click()
    until(lambda: len(recipe(app, case_id)["nodes"][orders]["steps"]) == 3)  # before the Cast type the file came with
    first = recipe(app, case_id)["nodes"][orders]["steps"][0]
    assert first["op"] == "python" and first["id"] != step
    page.wait_for_selector(cell(first["id"]) + ".is-selected")
    assert page.get_attribute("section.dv-path", "data-view") == "map"
    # any other operation picked in Map opens its form, which is Flow's
    page.click('.pp-add[data-at="end"]')
    page.locator(".dv-ops-body input").fill("filter")
    page.locator('.dv-ops-item[data-entry="op.filter"]').click()
    page.wait_for_selector('section.dv-path[data-view="flow"] aside.fe.pb-draft .dp-form')


def test_a_python_table_reads_two_tables(app, page, eda):
    case_id, ids = eda
    orders, customers = ids["orders"], ids["customers"]
    open_map(page, app, case_id, orders)
    page.click('.pp-add[data-at="end"]')
    page.locator(".dv-ops-body input").fill("python table")
    page.locator('.dv-ops-item[data-entry="kind.python"]').click()
    made = until(lambda: next((nid for nid, n in recipe(app, case_id)["nodes"].items() if n["kind"] == "python"), None))
    page.wait_for_function("id => location.hash.endsWith('/t/' + id)", arg=made)
    page.wait_for_selector('li.mc[data-id="start"] .mc-inputs')
    assert page.locator('li.mc[data-id="start"] .mc-title').inner_text() == "Python table"
    assert page.locator(".mc-input-name").all_inner_texts() == ["orders"]
    wait_code(page, "start", "def node(df)")
    assert code_of(page, "start") == "def node(df):\n    return df\n"
    page.locator('li.mc[data-id="start"] .mc-add-input select').select_option(label="customers")
    page.wait_for_function("() => document.querySelectorAll('.mc-input-name').length === 2")
    assert code_of(page, "start") == "def node(left, right):\n    return left\n"
    page.wait_for_selector('li.mc[data-id="start"].is-unsaved')
    joined = ('def node(left, right):\n    # Orders with a customer\n'
              '    return sql("SELECT l.__rid, l.__ord, l.id, r.region FROM t1 l JOIN t2 r ON l.cust = r.cust", t1=left, t2=right)\n')
    put_code(page, "start", joined)
    page.locator(cell("start") + " .ce-input").press(f"{MOD}+Enter")
    # acme (1, 5), Bolt, Inc (2) and cora (6) have a customer
    assert trial(page) == "4 × 2"
    page.locator(cell("start") + " .ce-input").press(f"{MOD}+s")
    until(lambda: recipe(app, case_id)["nodes"][made]["inputs"] == [orders, customers])
    assert [row[1:] for row in rows(app, case_id, made)] == [["1", "North"], ["2", "South"], ["5", "North"], ["6", None]]
    page.wait_for_selector(cell("start") + ":not(.is-unsaved)")
    shot(page, "map-python-table-1440")
    to_view(page, "Flow")
    page.wait_for_function("() => document.querySelectorAll('li.fg-table.fg-in').length === 2")
    assert sorted(page.locator("li.fg-table.fg-in .pb-title").all_inner_texts()) == ["customers", "orders"]


def test_a_group_by_saved_as_code_goes_back_to_its_form_with_the_same_rows(app, page, eda):
    case_id, ids = eda
    orders = ids["orders"]
    grouped = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "group", "inputs": [orders], "params": {"by": [{"col": "cust"}], "aggs": [{"agg": "count"}]}})["id"]
    before = rows(app, case_id, grouped)
    open_map(page, app, case_id, grouped)
    wait_code(page, "start", "def node(df):")
    assert page.locator(cell("start") + " .mc-title").inner_text() == "Group by"
    put_code(page, "start", "def node(df):\n    return df.groupby('cust', sort=False).size().reset_index(name='n').sort_values(['n', 'cust'], ascending=[False, True])\n")
    page.locator(cell("start") + ' [data-act="save"]').click()
    until(lambda: recipe(app, case_id)["nodes"][grouped]["kind"] == "python")
    # acme twice, then ACME, "Bolt, Inc", cora, zed once each
    assert [row[1:] for row in rows(app, case_id, grouped)] == [["acme", 2], ["ACME", 1], ["Bolt, Inc", 1], ["cora", 1], ["zed", 1]]
    page.wait_for_selector(cell("start") + ' [data-act="reset"]')
    assert page.locator(cell("start") + " .mc-edited").inner_text() == "pandas"
    to_view(page, "Flow")
    page.locator('li.pb-source[data-id="start"] .pb-title').click()
    page.wait_for_selector('aside.fe[data-id="start"] [data-act="reset-form"]')
    page.click('aside.fe[data-id="start"] [data-act="reset-form"]')
    until(lambda: recipe(app, case_id)["nodes"][grouped]["kind"] == "group")
    assert rows(app, case_id, grouped) == before


def test_unsaved_code_survives_flow_and_a_reload_and_is_discarded(app, page, eda):
    case_id, ids = eda
    orders = ids["orders"]
    keep = add_step(app, case_id, orders, "filter", {"where": {"col": "amount", "op": ">", "value": 1}})
    open_map(page, app, case_id, orders)
    wait_code(page, keep, "# From Filter")
    generated = code_of(page, keep)
    draft = 'def node(df):\n    # amount over 2\n    return df[df["amount"].gt(2).fillna(False)]\n'
    put_code(page, keep, draft)
    page.wait_for_selector(cell(keep) + ".is-unsaved")
    assert page.locator(".mp-unsaved").inner_text() == "● 1 unsaved"
    to_view(page, "Flow")
    to_view(page, "Map")
    wait_code(page, keep, "gt(2)")
    page.wait_for_selector(cell(keep) + ".is-unsaved .mc-unsaved")
    page.wait_for_timeout(300)  # drafts are written 200 ms after the last key
    page.reload()
    page.wait_for_selector(cell(keep) + " .ce")
    wait_code(page, keep, "gt(2)")
    assert code_of(page, keep) == draft and page.locator(cell(keep) + ".is-unsaved").count() == 1
    assert recipe(app, case_id)["nodes"][orders]["steps"][-1]["op"] == "filter"  # nothing was saved
    shot(page, "map-unsaved-1440")
    page.locator(cell(keep) + ' [data-act="discard"]').click()
    wait_code(page, keep, "# From Filter")
    assert code_of(page, keep) == generated and page.locator(".mp-unsaved").count() == 0
    page.reload()
    page.wait_for_selector(cell(keep) + " .ce")
    wait_code(page, keep, "# From Filter")
    assert page.locator(cell(keep) + ".is-unsaved").count() == 0


def test_the_table_below_follows_the_selected_cell_and_the_whole_pipeline_downloads(app, page, eda):
    case_id, ids = eda
    orders = ids["orders"]
    keep = add_step(app, case_id, orders, "filter", {"where": {"col": "amount", "op": ">", "value": 1}})
    add_step(app, case_id, orders, "sort", {"by": [{"col": "amount", "dir": "desc"}]})
    open_map(page, app, case_id, orders)
    page.locator(cell(keep) + " .mc-title").click()
    page.wait_for_selector(cell(keep) + ".is-selected")
    page.wait_for_function("sel => document.querySelector(sel)?.textContent.startsWith('4 ×')", arg=".dv-preview .dt-size")
    page.locator(cell("start") + " .mc-title").click()
    page.wait_for_function("() => document.querySelector('.dv-preview .dt-at')?.textContent === 'Start'")
    assert size(page).startswith("6 ×")
    focused = "sel => document.activeElement === document.querySelector(sel)"
    page.keyboard.press("ArrowRight")  # the keys walk the cells: the Cast type a file gets, then the filter
    page.wait_for_function(focused, arg=cell("s1") + ".is-selected")
    page.keyboard.press("ArrowRight")
    page.wait_for_function(focused, arg=cell(keep) + ".is-selected")
    page.keyboard.press("Enter")  # into the code
    page.wait_for_function("sel => document.activeElement === document.querySelector(sel)", arg=cell(keep) + " .ce-input")
    page.keyboard.press("Escape")  # and out again
    page.wait_for_function("sel => document.activeElement === document.querySelector(sel)", arg=cell(keep))
    with page.expect_download() as got:
        page.click('.mp-bar [data-act="script"]')
    text = Path(got.value.path()).read_text(encoding="utf-8")
    assert "read_cells('orders.csv')" in text and text.count("orders = node(orders)") == 3 and "result = orders" in text


def test_sixty_cells_stay_smooth(app, page, eda):
    """Measured, with generous limits: open 60 cells, select one, type in one, pan a frame."""
    case_id, ids = eda
    orders = ids["orders"]
    for i in range(59):
        add_step(app, case_id, orders, "sort", {"by": [{"col": "amount" if i % 2 else "id", "dir": "asc" if i % 3 else "desc"}]})
    began = time.perf_counter()
    open_map(page, app, case_id, orders)
    page.wait_for_function("() => [...document.querySelectorAll('li.mc .ce')].filter((el) => el.ceApi && el.ceApi.value().startsWith('def node')).length === 61")
    opened = time.perf_counter() - began
    view = page.locator(".fg-view")
    # selecting a cell: from the click to the next frame with it selected, in the page
    picks = page.evaluate("""async () => {
      const out = [];
      const cells = [...document.querySelectorAll('li.mc[data-id^="s"]')];
      for (let i = 0; i < 9; i++) {
        const el = cells[(i * 7) % cells.length];
        el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        await new Promise((r) => requestAnimationFrame(() => r()));
        const t = performance.now();
        el.querySelector('.mc-title').click();
        await new Promise((r) => { const tick = () => (el.classList.contains('is-selected') ? r() : requestAnimationFrame(tick)); tick(); });
        await new Promise((r) => requestAnimationFrame(() => r()));
        out.push(performance.now() - t);
      }
      return out;
    }""")
    # a key typed into the code (Monaco, made when the cell came into sight): from the key to the frame after it is drawn
    typed = page.evaluate("""async () => {
      const el = document.querySelectorAll('li.mc .ce')[30];
      el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      el.ceApi.focus();
      await new Promise((r) => { const tick = () => (el.ceApi.editor() ? r() : requestAnimationFrame(tick)); tick(); });
      const ed = el.ceApi.editor();
      const end = ed.getModel().getLineCount();
      ed.setPosition({ lineNumber: end, column: ed.getModel().getLineMaxColumn(end) });
      const out = [];
      for (let i = 0; i < 12; i++) {
        const t = performance.now();
        ed.trigger('keyboard', 'type', { text: i % 2 ? '1' : '#' });
        const want = ed.getModel().getLineContent(end);
        await new Promise((r) => { const tick = () => ([...el.querySelectorAll('.view-line')].some((l) => l.textContent.replace(/\\u00a0/g, ' ') === want) ? r() : requestAnimationFrame(tick)); tick(); });
        await new Promise((r) => requestAnimationFrame(() => r()));
        out.push(performance.now() - t);
      }
      return out;
    }""")
    frames = page.evaluate("""async () => {
      const el = document.querySelector('.fg-view');
      const out = [];
      let last = performance.now();
      for (let i = 0; i < 40; i++) {
        el.scrollLeft += 120;
        await new Promise((r) => requestAnimationFrame(() => r()));
        const now = performance.now();
        out.push(now - last);
        last = now;
      }
      return out;
    }""")
    median = lambda xs: sorted(xs)[len(xs) // 2]
    print(f"\n60 cells: open {opened:.2f} s; select median {median(picks):.1f} ms, worst {max(picks):.1f} ms; "
          f"key median {median(typed):.1f} ms, worst {max(typed):.1f} ms; pan frame median {median(frames):.1f} ms, worst {max(frames):.1f} ms")
    assert opened < 8 and median(picks) < 60 and max(picks) < 200 and median(typed) < 50 and median(frames) < 34
    assert view.count() == 1


@pytest.mark.parametrize("width,dark", [(1440, False), (1440, True), (1100, False), (1100, True)])
def test_screenshots_light_and_dark(app, new_page, eda, width, dark):
    case_id, ids = eda
    orders = ids["orders"]
    keep = add_step(app, case_id, orders, "filter", {"where": {"col": "amount", "op": ">", "value": 1}})
    add_step(app, case_id, orders, "view", {"type": "chart", "title": "", "spec": {}, "height": None})
    add_step(app, case_id, orders, "python", {"code": "def node(df):\n    # Doubled amounts\n    print(len(df))\n    return df.assign(double=df['amount'] * 2)\n"})
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": 900})
    open_map(page, app, case_id, orders)
    wait_code(page, keep, "def node(df)")
    page.locator(cell(keep) + " .mc-title").click()
    put_code(page, keep, 'def node(df):\n    # From Filter: where amount is more than nope\n    return df[df["amount"] > nope]\n')
    page.locator(cell(keep) + " .ce-input").press(f"{MOD}+Enter")
    page.wait_for_selector(cell(keep) + " .mc-error")
    shot(page, f"map-{width}-{'dark' if dark else 'light'}")
    box = page.locator(cell(keep)).bounding_box()
    assert box and box["width"] == 480
    head = page.evaluate("sel => { const h = document.querySelector(sel); return h.scrollWidth <= h.clientWidth + 1; }", cell(keep) + " .mc-head")
    assert head  # the head of a cell fits
