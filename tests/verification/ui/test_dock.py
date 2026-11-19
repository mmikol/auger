"""The bottom dock's two tabs, Table and Code (views/data/dock.js; the owner, 2026-11-18 18:50: "for the code nodes
there should be a way to open it in the bottom tab where the preview table is, perhaps a tab between code and table?").

Two small Polish files of our own (a bakery's sales and its products), so every number below is worked out by hand:

sprzedaz  nr  produkt  sztuki  cena  dzien
          1   chleb    12      4.5   2025-03-03
          2   bułka    40      0.9   2025-03-03
          3   rogal    7       3.2   2025-03-04
          4   chleb    -       4.5   2025-03-04
          5   pączek   25      2.8   2025-03-05
          6   bułka    18      0.9   2025-03-05
produkty: chleb pieczywo, bułka pieczywo, rogal słodkie, pączek słodkie.

sztuki > 10 keeps nr 1, 2, 5, 6 (12, 40, 25, 18; the blank is not more than 10); sztuki > 20 keeps 2 and 5 (40, 25);
sztuki > 15 keeps 2, 5, 6. A table of 6 rows and 5 columns; the runs below show 2 rows of the 5 columns.

What is checked, in pandas and in SQL: a code node selected in Flow opens in the Code tab ("Open code"), is edited,
run (its rows in the Table tab, under "Run · <name>"), saved, and the Map cell shows the same code; a draft typed in
the dock shows in the Map cell and back. A form node edited in the Code tab becomes a code node (Flow names it
"pandas" / "SQL"), and Reset to form brings the form back with the very same rows, in both layouts. A file's start is
read only, a view has no code, End shows the whole code read only; the tab is kept after a reload, the dock keeps
its height, Escape gives the keyboard back to the graph. Screenshots of the Code tab in Flow (vertical) and Map, 1440
light and dark and 1100, go to the scratch folder named by DOCK_SHOTS."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.verification.ui import code_box
from tests.verification.ui.conftest import App
from tests.verification.ui.test_map import add_step, first_column, recipe, rows, to_view, upload

SALES = ('nr,produkt,sztuki,cena,dzien\n1,chleb,12,4.5,2025-03-03\n2,bułka,40,0.9,2025-03-03\n3,rogal,7,3.2,2025-03-04\n'
         '4,chleb,,4.5,2025-03-04\n5,pączek,25,2.8,2025-03-05\n6,bułka,18,0.9,2025-03-05\n')
PRODUCTS = 'produkt,kategoria\nchleb,pieczywo\nbułka,pieczywo\nrogal,słodkie\npączek,słodkie\n'
MOD = "ControlOrMeta"
SHOTS = os.environ.get("DOCK_SHOTS")
VERTICAL = '.dv-layout-switch [role="radio"][aria-label="Vertical"]'
HORIZONTAL = '.dv-layout-switch [role="radio"][aria-label="Horizontal"]'

STARTS = {"pandas": ("python", {"code": "def node(df):\n    return df\n"}),
          "sql": ("sql", {"sql": "SELECT *\nFROM input\n"})}
OVER_20 = {"pandas": 'def node(df):\n    # sztuki ponad 20\n    return df[df["sztuki"].gt(20).fillna(False)]\n',
           "sql": "-- sztuki ponad 20\nSELECT *\nFROM input\nWHERE sztuki > 20\nORDER BY nr\n"}
OVER_15 = {"pandas": 'def node(df):\n    # sztuki ponad 15\n    return df[df["sztuki"].gt(15).fillna(False)]\n',
           "sql": "-- sztuki ponad 15\nSELECT *\nFROM input\nWHERE sztuki > 15\nORDER BY nr\n"}
LABEL = {"pandas": "pandas", "sql": "SQL"}
DRAFTS = {"pandas": "", "sql": ".sql"}


def make_eda(app: App, name: str = "Piekarnia") -> tuple[str, dict[str, str]]:
    case_id = app.new_case(name)
    upload(app, case_id, {"sprzedaz.csv": SALES, "produkty.csv": PRODUCTS})
    nodes = app.get(case_id, "/state?wait=1")["recipe"]["nodes"]
    return case_id, {node["name"]: nid for nid, node in nodes.items()}


@pytest.fixture
def eda(app):
    return make_eda(app)


def open_table(page, app: App, case_id: str, table: str) -> None:
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".ag-row .ag-cell")
    page.wait_for_selector(".fg-node")


def layout(page, which: str) -> None:
    radio = page.locator(VERTICAL if which == "vertical" else HORIZONTAL)
    if radio.get_attribute("aria-checked") != "true":
        radio.click()
    page.wait_for_selector(f'.fg[data-dir="{"down" if which == "vertical" else "right"}"]')


def node(step: str) -> str:
    return f'.dv-graph .fg-node[data-id="{step}"]'


def select(page, step: str) -> None:
    page.locator(node(step) + " .pb-title").first.click()
    page.wait_for_selector(node(step) + ".is-selected")


def tab(page, name: str):
    """The tab in the head of the tab that shows (the other one's head is hidden)."""
    return page.locator('.dk-pane:not([hidden]) .dk-tabs').get_by_role("tab", name=name, exact=True)


def to_tab(page, name: str) -> None:
    tab(page, name).click()
    page.wait_for_selector(f'.dk-pane[data-tab="{name.lower()}"]:not([hidden])')


def dock_code(page) -> str:
    return code_box.code_in(page, ".dk-code .ce")


def wait_dock(page, step: str, part: str, show: str | None = None) -> None:
    """The Code tab shows that node, its code holding `part` (and of that kind: code, form, file, view, end)."""
    sel = f'.dk-code[data-id="{step}"]' + (f'[data-show="{show}"]' if show else "")
    page.wait_for_selector(sel)
    code_box.wait_code(page, sel + " .ce", part)


def map_code(page, step: str) -> str:
    return code_box.code_in(page, f'li.mc[data-id="{step}"] .ce')


def run_rows(page) -> tuple[str, str]:
    """The Table tab shows the rows of a run: its head and its size."""
    page.wait_for_selector('.dk-pane[data-tab="table"]:not([hidden]) .dt-at[data-at="run"]')
    head = page.locator('.dk-pane[data-tab="table"] .dt-at').inner_text()
    return head, " ".join(page.locator('.dk-pane[data-tab="table"] .dt-size').inner_text().split())


def focused_node(page) -> str | None:
    return page.evaluate("() => document.activeElement?.closest('.fg-node')?.dataset.id || null")


def numbers(app: App, case_id: str, table: str) -> list[str]:
    return [str(row[1]) for row in rows(app, case_id, table)]  # the first column after the row id: nr


def shot(page, name: str) -> None:
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


@pytest.mark.parametrize("lang", ["pandas", "sql"])
def test_a_code_node_opened_from_flow_is_edited_run_and_saved_in_the_dock_and_the_map_cell_shows_the_same_code(app, page, eda, lang):
    case_id, ids = eda
    sales = ids["sprzedaz"]
    op, params = STARTS[lang]
    step = add_step(app, case_id, sales, op, params)
    assert numbers(app, case_id, sales) == ["1", "2", "3", "4", "5", "6"]
    open_table(page, app, case_id, sales)
    layout(page, "horizontal")
    assert tab(page, "Table").get_attribute("aria-selected") == "true"  # the Table tab by default
    select(page, step)
    page.locator(f'aside.fe[data-id="{step}"] [data-act="open-code"]').click()

    # the Code tab, the node's code in its own language, the keyboard in it
    wait_dock(page, step, "FROM input" if lang == "sql" else "def node(df)", show="code")
    assert tab(page, "Code").get_attribute("aria-selected") == "true"
    assert page.locator(".dk-code").get_attribute("data-lang") == lang
    assert page.locator(".dk-code .ce").get_attribute("data-lang") == lang
    assert dock_code(page) == next(iter(params.values()))
    assert page.locator(".dk-title").inner_text() == ("Python" if lang == "pandas" else "SQL")
    page.wait_for_function("() => document.activeElement?.matches('.dk-code .ce-input')")
    assert page.locator('.dk-pane[data-tab="table"]').get_attribute("hidden") is not None
    width = page.locator(".dk-code .ce").bounding_box()["width"]
    assert width >= page.locator(".dv-preview").bounding_box()["width"] - 2  # the code in the dock's whole width

    code_box.set_code(page, ".dk-code .ce", OVER_20[lang])
    page.wait_for_selector(".dk-code .dk-unsaved")
    assert page.locator('.dk-code [data-act="save"]').is_enabled()
    page.locator(".dk-code .ce-input").press(f"{MOD}+Enter")
    # the rows of the run in the Table tab: 40 and 25 are over 20
    head, size = run_rows(page)
    assert head == f"Run · {'Python' if lang == 'pandas' else 'SQL'}" and size == "2 × 5"
    assert tab(page, "Table").get_attribute("aria-selected") == "true"
    assert first_column(page, 2) == ["2", "5"]
    assert recipe(app, case_id)["nodes"][sales]["steps"][-1]["params"] == params  # a run saves nothing
    shot(page, f"dock-run-{lang}-horizontal")

    to_tab(page, "Code")
    assert dock_code(page) == OVER_20[lang]  # the draft is still there
    page.locator(".dk-code .ce-input").press(f"{MOD}+s")
    page.wait_for_function("() => !document.querySelector('.dk-code .dk-unsaved')")
    saved = recipe(app, case_id)["nodes"][sales]["steps"][-1]
    assert saved["op"] == op and next(iter(saved["params"].values())) == OVER_20[lang]
    assert numbers(app, case_id, sales) == ["2", "5"]

    # Map: the cell shows the same code; a draft typed in either shows in the other
    to_view(page, "Map")
    page.wait_for_selector(f'li.mc[data-id="{step}"] .ce')
    code_box.wait_code_is(page, f'li.mc[data-id="{step}"] .ce', OVER_20[lang])
    assert dock_code(page) == OVER_20[lang]
    code_box.set_code(page, f'li.mc[data-id="{step}"] .ce', OVER_15[lang])
    code_box.wait_code_is(page, ".dk-code .ce", OVER_15[lang])
    page.wait_for_selector(".dk-code .dk-unsaved")
    code_box.set_code(page, ".dk-code .ce", OVER_20[lang] + ("# bez zmian\n" if lang == "pandas" else "-- bez zmian\n"))
    code_box.wait_code_is(page, f'li.mc[data-id="{step}"] .ce', OVER_20[lang] + ("# bez zmian\n" if lang == "pandas" else "-- bez zmian\n"))
    page.wait_for_function("([key, part]) => (localStorage.getItem(key) || '').includes(part)",
                           arg=[f"auger.map.drafts.{case_id}{DRAFTS[lang]}", "bez zmian"])
    page.locator('.dk-code [data-act="discard"]').click()
    code_box.wait_code_is(page, f'li.mc[data-id="{step}"] .ce', OVER_20[lang])
    assert dock_code(page) == OVER_20[lang]

    # a run from the Map cell brings the Table tab forward with its rows too
    page.locator(f'li.mc[data-id="{step}"] .ce-input').press(f"{MOD}+Enter")
    head, size = run_rows(page)
    assert size == "2 × 5" and tab(page, "Table").get_attribute("aria-selected") == "true"
    to_tab(page, "Code")

    # Escape in the code: the keyboard goes back to the graph, on the selected node
    page.locator(".dk-code .ce-input").focus()
    page.keyboard.press("Escape")
    page.wait_for_function("id => document.activeElement?.closest('.fg-node')?.dataset.id === id", arg=step)


@pytest.mark.parametrize("lang,flow", [("pandas", "horizontal"), ("sql", "vertical")])
def test_a_form_node_edited_in_the_code_tab_becomes_a_code_node_and_reset_to_form_brings_it_back(app, page, eda, lang, flow):
    case_id, ids = eda
    sales = ids["sprzedaz"]
    keep = add_step(app, case_id, sales, "filter", {"where": {"col": "sztuki", "op": ">", "value": 10}})
    before = rows(app, case_id, sales)
    assert [str(row[1]) for row in before] == ["1", "2", "5", "6"]
    open_table(page, app, case_id, sales)
    layout(page, flow)
    select(page, keep)
    to_tab(page, "Code")
    page.locator(".dk-switch").get_by_role("radio", name=LABEL[lang]).click()
    wait_dock(page, keep, "FROM input" if lang == "sql" else "def node(df)", show="form")
    assert page.locator(".dk-code").get_attribute("data-lang") == lang
    assert page.locator(".dk-title").inner_text() == "Filter" and page.locator(".dk-code .dk-lang").count() == 0  # a form: no badge
    assert page.locator('.dk-code [data-act="reset"]').count() == 0 and page.locator('.dk-code [data-act="save"]').is_disabled()
    generated = dock_code(page)
    assert "sztuki" in generated
    # the Map's switch: one per EDA (pandas by default, so nothing is kept until another is chosen)
    assert page.locator(".dk-switch").get_by_role("radio", name=LABEL[lang]).get_attribute("aria-checked") == "true"
    assert page.evaluate(f"() => localStorage.getItem('auger.map.lang.{case_id}')") == (None if lang == "pandas" else lang)

    code_box.set_code(page, ".dk-code .ce", OVER_20[lang])
    page.locator('.dk-code [data-act="run"]').click()
    head, size = run_rows(page)
    assert head == "Run · Filter" and size == "2 × 5"
    assert first_column(page, 2) == ["2", "5"]
    to_tab(page, "Code")
    page.locator('.dk-code [data-act="save"]').click()
    page.wait_for_selector(node(keep) + f'[data-op="{STARTS[lang][0]}"]')
    saved = recipe(app, case_id)["nodes"][sales]["steps"][-1]
    assert saved["op"] == STARTS[lang][0] and saved["from"]["op"] == "filter"
    assert numbers(app, case_id, sales) == ["2", "5"]
    # Flow names it by its language; the dock keeps the form's name with the language as a badge, and Reset
    assert page.locator(node(keep) + " .pb-title").inner_text() == LABEL[lang]
    page.wait_for_selector(f'.dk-code[data-id="{keep}"][data-show="code"]')
    assert page.locator(".dk-title").inner_text() == "Filter" and page.locator(".dk-code .dk-lang").inner_text() == LABEL[lang]
    assert dock_code(page) == OVER_20[lang]
    if flow == "horizontal":
        assert page.locator("aside.fe .dp-form").count() == 0  # the form beside closed: the node is code now
    shot(page, f"dock-saved-{lang}-{flow}")

    page.locator('.dk-code [data-act="reset"]').click()
    page.wait_for_selector(node(keep) + '[data-op="filter"]')
    wait_dock(page, keep, "sztuki", show="form")
    assert rows(app, case_id, sales) == before  # the same rows, identities and order
    last = recipe(app, case_id)["nodes"][sales]["steps"][-1]
    assert last["op"] == "filter" and "from" not in last
    assert page.locator(node(keep) + " .pb-title").inner_text() == "Filter"
    for suffix in ("", ".sql"):  # no draft of it is left in either language (drafts are written 200 ms after the last change)
        page.wait_for_function("([key, step]) => !(localStorage.getItem(key) || '').includes(`\"${step}\"`)",
                               arg=[f"auger.map.drafts.{case_id}{suffix}", keep])


def test_a_file_reads_only_a_view_has_no_code_end_shows_it_all_the_tab_and_the_height_are_kept(app, page, eda):
    case_id, ids = eda
    sales = ids["sprzedaz"]
    keep = add_step(app, case_id, sales, "filter", {"where": {"col": "sztuki", "op": ">", "value": 10}})
    chart = add_step(app, case_id, sales, "view", {"type": "chart", "title": "", "spec": {}, "height": None})
    open_table(page, app, case_id, sales)
    layout(page, "vertical")
    height = page.locator(".dv-preview").bounding_box()["height"]
    select(page, "start")
    to_tab(page, "Code")
    wait_dock(page, "start", "sprzedaz", show="file")
    assert page.locator(".dk-code .ce.is-readonly").count() == 1 and page.locator(".dk-code .dk-readonly").inner_text() == "Read only"
    assert page.locator('.dk-code [data-act="save"], .dk-code [data-act="run"]').count() == 0
    assert page.locator(".dk-title").inner_text() == "File"
    assert abs(page.locator(".dv-preview").bounding_box()["height"] - height) <= 1  # the dock keeps its height

    select(page, chart)
    page.wait_for_selector(f'.dk-code[data-id="{chart}"][data-show="view"]')
    assert page.locator(".dk-code .ce").count() == 0 and page.locator(".dk-code .ui-empty-title").inner_text() == "No code"

    page.locator(".dv-graph .fg-node[data-id=\"end\"]").click()
    wait_dock(page, "end", "sztuki", show="end")
    assert page.locator(".dk-code .ce.is-readonly").count() == 1 and page.locator(".dk-title").inner_text() == "End"
    assert page.locator(".dk-rows").inner_text() == "4 rows"

    # kept after a reload; Escape on the tabs gives the keyboard back to the graph
    app.call("PUT", f"/api/cases/{case_id}/nodes/{sales}/steps/{keep}/name", {"name": "duże partie"})
    page.reload()
    page.wait_for_selector('.dk-pane[data-tab="code"]:not([hidden]) .dk-code')
    assert page.evaluate("() => localStorage.getItem('auger.data.dock')") == "code"
    select(page, keep)
    wait_dock(page, keep, "sztuki", show="form")
    # a node the person named (agent drag's names, named here before the reload) is shown by its name, the formal
    # name small beside it
    assert page.locator(".dk-title").inner_text() == "duże partie" and page.locator(".dk-formal").inner_text() == "Filter"
    tab(page, "Code").focus()
    page.keyboard.press("Escape")
    page.wait_for_function("id => document.activeElement?.closest('.fg-node')?.dataset.id === id", arg=keep)
    # the grip still sets the dock's height, and the Table tab has the same height
    grip = page.locator('.ui-pane-handle[aria-label="Resize the table"]')
    box = grip.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2 - 80, steps=4)
    page.mouse.up()
    taller = page.locator(".dv-preview").bounding_box()["height"]
    assert taller > height + 60
    code_box = page.locator(".dk-code .ce").bounding_box()
    assert code_box["height"] > taller - 120  # the code fills the dock, less its head
    to_tab(page, "Table")
    assert abs(page.locator(".dv-preview").bounding_box()["height"] - taller) <= 1
    page.reload()
    page.wait_for_selector('.dk-pane[data-tab="table"]:not([hidden]) .ag-row .ag-cell')
    assert page.locator(".dk-code").count() == 0
    shot(page, "dock-table-tab-vertical-1440")


@pytest.mark.parametrize("width,dark", [(1440, False), (1440, True), (1100, False)])
def test_screenshots_of_the_code_tab_in_flow_and_map(app, new_page, eda, width, dark):
    case_id, ids = eda
    sales = ids["sprzedaz"]
    keep = add_step(app, case_id, sales, "filter", {"where": {"col": "sztuki", "op": ">", "value": 10}})
    add_step(app, case_id, sales, "view", {"type": "chart", "title": "", "spec": {}, "height": None})
    code = add_step(app, case_id, sales, "python", {"code": OVER_15["pandas"]})
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": 900})
    open_table(page, app, case_id, sales)
    layout(page, "vertical")
    select(page, code)
    page.locator(f'{node(code)} [data-act="open-code"]').click()
    wait_dock(page, code, "gt(15)", show="code")
    code_box.set_code(page, ".dk-code .ce", OVER_15["pandas"].replace("gt(15)", "gt(nope)"))
    page.locator('.dk-code [data-act="run"]').click()
    page.wait_for_selector(".dk-code .dk-error")
    page.wait_for_selector(".dk-code .ce[data-error-line] .ce-mark")  # the error's line is marked
    assert page.locator(".dk-code .ce-mark").count() == 1
    head = page.evaluate("() => { const h = document.querySelector('.dk-head'); return h.scrollWidth <= h.clientWidth + 1; }")
    assert head  # the head fits
    assert page.evaluate("document.documentElement.scrollWidth") == width
    shot(page, f"dock-flow-vertical-{width}-{'dark' if dark else 'light'}")

    to_view(page, "Map")
    page.wait_for_selector(f'li.mc[data-id="{keep}"] .ce')
    page.locator(f'li.mc[data-id="{keep}"] .mc-title').click()
    wait_dock(page, keep, "sztuki", show="form")
    page.wait_for_function("() => document.querySelectorAll('.dk-code .dk-error, .dk-code .ce-mark').length === 0")  # the error belongs to the other cell (Monaco draws its marks a frame later)
    page.locator(f'li.mc[data-id="{code}"] .mc-title').click()
    page.wait_for_selector(f'.dk-code[data-id="{code}"] .dk-error')  # and is back with it
    page.locator(f'li.mc[data-id="{keep}"] .mc-title').click()
    wait_dock(page, keep, "sztuki", show="form")
    shot(page, f"dock-map-{width}-{'dark' if dark else 'light'}")
