"""The page defects of wave 16 and Branch in the browser (agent page, SPEC 47). A made-up Portuguese harvest list with
narrow columns, a long table name and a mass column in mixed units; every count is worked out here from the rows.

- the header's filter and menu buttons stand beside the name and the small chart, never over them; every bar is a bar
- bars picked while the rows change (Clear all) stay picked on the new chart; Escape lets go of them anywhere
- the add menu low in the Vertical column at 1100 x 760 stands whole under the view's bar, no list to scroll
- the Map bar stands over no cell at 1100 px
- a column made a number by a step gets the width of its numbers
- a long table name goes on to the next line after a "_", not inside a word
- Branch from the node's menu, the key B, the add menu and the palette, in Flow Vertical, Flow Horizontal and Map; the
  question before deleting the step a branch hangs on
Screenshots with PAGE_SHOTS=<folder>."""

from __future__ import annotations

import os
import re

import pytest

from tests.verification.ui.conftest import App
from tests.verification.ui.steps import until
from tests.verification.ui.test_layout import HORIZONTAL, VERTICAL, add_step, recipe, steps_of, upload

HARVEST = (
    "id,zona,kg,ok,massa,colhido\n"
    "1,Norte,120,sim,12 kg,2026-03-02\n"
    "2,Sul,85,não,26.4 lb,2026-03-04\n"
    "3,Norte,64,sim,500 g,2026-03-09\n"
    "4,Leste,230,sim,16 oz,2026-03-11\n"
    "5,Sul,41,não,1.25 kg,2026-03-15\n"
    "6,Oeste,99,sim,750 g,2026-03-20\n"
    "7,Norte,150,sim,2 lb,2026-03-21\n"
    "8,Leste,12,não,750 g,2026-03-28\n"
)
NAME = "colheita_por_regiao_e_produtor"
PRODUCERS = "zona,responsavel\nNorte,Quinta do Vale\nSul,Herdade Alta\nLeste,Casal Novo\nOeste,Monte Branco\n"
SHOTS = os.environ.get("PAGE_SHOTS")
MAP = '.dv-view-switch [role="radio"]:has-text("Map")'
FLOW = '.dv-view-switch [role="radio"]:has-text("Flow")'


@pytest.fixture
def eda(app):
    case_id = app.new_case("Colheita")
    upload(app, case_id, {f"{NAME}.csv": HARVEST, "produtores.csv": PRODUCERS})
    names = {node["name"]: nid for nid, node in recipe(app, case_id)["nodes"].items()}
    table = names[NAME]
    kept = add_step(app, case_id, table, "filter", {"where": {"col": "kg", "op": ">=", "value": 40}, "mode": "keep"})   # 7 rows: all but 12
    sort = add_step(app, case_id, table, "sort", {"by": [{"col": "kg", "dir": "desc"}]})
    units = add_step(app, case_id, table, "units", {"col": "massa", "mode": "convert", "to": "kg"})
    view = add_step(app, case_id, table, "view", {"type": "histogram", "title": "", "spec": {"col": "zona"}, "height": None})
    return {"case": case_id, "table": table, "producers": names["produtores"], "filter": kept, "sort": sort, "units": units, "view": view}


def open_table(page, app: App, case_id: str, table: str) -> None:
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".dv-preview .ag-row .ag-cell")
    page.wait_for_selector(".fg-node")


def header(page, name: str):
    return page.locator(".dv-preview .ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile(f"^{re.escape(name)}$")))


def shot(page, name: str) -> None:
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        page.wait_for_timeout(300)
        page.screenshot(path=os.path.join(SHOTS, f"{name}.png"))


def card(sid: str) -> str:
    return f'li.fv-card[data-id="{sid}"]'


# ---------------------------------------------------------------- the header of a column

HEADER_ROOM = """(cell) => {
  const r = (el) => el ? el.getBoundingClientRect() : null;
  const name = r(cell.querySelector('.cd-head-name')), filter = r(cell.querySelector('.cd-head-filter')), menu = r(cell.querySelector('.cd-head-menu'));
  const chart = cell.querySelector('svg.cd-mini');
  const box = r(chart);
  const width = Number(chart.getAttribute('width'));
  // the middle of every bar drawn (the paths' rectangles), in the page's pixels: what is there?
  const hits = [...chart.querySelectorAll('path')].flatMap((path) => (path.getAttribute('d').match(/M[\\d.]+ /g) || []).map((m) => Number(m.slice(1))))
    .map((x) => document.elementFromPoint(box.left + (x + 2) * box.width / width, box.bottom - 1))
    .map((el) => (el && el.closest('svg.cd-mini') === chart ? 'bar' : el ? el.className.baseVal ?? el.className : 'none'));
  return { nameEnd: name.right, filterStart: filter.left, chartEnd: box.right, menuStart: menu.left, hits,
           shown: getComputedStyle(cell.querySelector('.cd-head-filter')).opacity === '1' && getComputedStyle(cell.querySelector('.cd-head-menu')).opacity === '1' };
}"""


def test_the_header_buttons_stand_beside_the_name_and_the_chart_and_every_bar_is_clickable(app, page, eda):
    page.set_viewport_size({"width": 1100, "height": 760})
    open_table(page, app, eda["case"], eda["table"])
    page.wait_for_load_state("networkidle")
    names = page.locator(".dv-preview .cd-head-name").all_inner_texts()
    assert names == ["id", "zona", "kg", "ok", "massa", "colhido"]
    for name in names:
        cell = header(page, name)
        cell.hover()
        seen = cell.evaluate(HEADER_ROOM)
        assert seen["shown"], name
        assert seen["nameEnd"] <= seen["filterStart"] + 0.5, (name, seen)
        assert seen["chartEnd"] <= seen["menuStart"] + 0.5, (name, seen)
        assert seen["hits"] and set(seen["hits"]) == {"bar"}, (name, seen)
    # not pointed at, every name shows whole at the width its column opens with
    page.mouse.move(5, 300)
    page.wait_for_timeout(200)
    assert page.locator(".dv-preview .cd-head-name").evaluate_all("els => els.filter((el) => el.scrollWidth > el.clientWidth).map((el) => el.textContent)") == []
    # made as narrow as it goes by hand: the chart gets narrower beside the menu button, its bars stay bars
    cell = header(page, "id")
    handle = cell.locator(".ag-header-cell-resize").bounding_box()
    page.mouse.move(handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2)
    page.mouse.down()
    page.mouse.move(handle["x"] - 200, handle["y"] + handle["height"] / 2, steps=8)
    page.mouse.up()
    cell.hover()
    seen = cell.evaluate(HEADER_ROOM)
    assert seen["chartEnd"] <= seen["menuStart"] + 0.5 and set(seen["hits"]) == {"bar"}, seen
    assert seen["nameEnd"] <= seen["filterStart"] + 0.5, seen
    shot(page, "header-narrow-1100")


# ---------------------------------------------------------------- picked bars while the rows change

def settled(page) -> None:
    """The table below shows rows and the header charts of its newest profile (no stale charts, no read on its way)."""
    page.wait_for_function("""() => document.querySelector('.dv-preview .dt-body:not(.is-stale) svg.cd-mini path')
      && !document.querySelector('.dv-preview .ui-progress, .dv-preview .cd-row-loading')""")
    page.wait_for_timeout(300)


def test_bars_picked_right_after_clear_all_stay_picked_and_escape_lets_go_anywhere(app, page, eda):
    open_table(page, app, eda["case"], eda["table"])
    settled(page)
    # a chip: the bar of "Norte" (the most common zona: the first bar), kept
    zona = header(page, "zona").locator("svg.cd-mini")
    box = zona.bounding_box()
    page.mouse.click(box["x"] + 4 * box["width"] / 64, box["y"] + box["height"] - 1)
    page.locator('.cf-mark[aria-label="Picked bars of zona"] [data-act="keep"]').click()
    page.wait_for_selector(".dt-filters .dt-chip")
    settled(page)
    # the profile of the rows shown after Clear all comes late (800 ms); a bar of kg is picked meanwhile, on the chart
    # of the rows before: its pick goes over to the new chart's bars of the same values
    page.evaluate("""() => { const f = window.fetch; window.fetch = (u, o) => (String(u).includes('/profile')
      ? new Promise((r) => setTimeout(r, 800)).then(() => f(u, o)) : f(u, o)); }""")
    page.click('[data-act="clear-filters"]')
    kg = header(page, "kg").locator("svg.cd-mini")
    box = kg.bounding_box()
    page.mouse.click(box["x"] + 4 * box["width"] / 64, box["y"] + box["height"] - 1)
    mark = page.locator('.cf-mark[aria-label="Picked bars of kg"]')
    mark.wait_for()
    page.wait_for_timeout(1300)   # the new profile is there, the charts drawn again
    settled(page)
    assert mark.is_visible()
    assert int(mark.locator(".cf-mark-n").inner_text()) >= 1
    assert header(page, "kg").locator("svg.cd-mini .cd-mini-on").count() == 1
    # Escape with the keyboard on nothing, then on the list of tables: the picked bars go
    page.evaluate("() => document.activeElement && document.activeElement.blur()")
    page.keyboard.press("Escape")
    mark.wait_for(state="detached")
    page.mouse.click(box["x"] + 4 * box["width"] / 64, box["y"] + box["height"] - 1)
    mark.wait_for()
    page.locator(f'.dv-list-item[data-table="{eda["producers"]}"]').focus()
    page.keyboard.press("Escape")
    mark.wait_for(state="detached")
    assert page.url.endswith(eda["table"])   # Escape went no further: the list did not move


# ---------------------------------------------------------------- the add menu, the Map bar, a retyped column, names

def test_the_add_menu_low_in_the_vertical_column_stands_whole_under_the_view_bar(app, new_page, eda):
    page = new_page(fresh=True)   # Flow opens Vertical
    page.set_viewport_size({"width": 1100, "height": 760})
    open_table(page, app, eda["case"], eda["table"])
    plus = page.locator(".pp-add").last
    plus.scroll_into_view_if_needed()
    plus.click()
    page.wait_for_selector(".ui-popover.dv-ops[data-side]")
    seen = page.evaluate("""() => {
      const menu = document.querySelector('.ui-popover.dv-ops:popover-open').getBoundingClientRect();
      const bar = document.querySelector('.dv-bar').getBoundingClientRect();
      const list = document.querySelector('.dv-ops-list');
      const groups = [...document.querySelectorAll('.dv-ops-group')].map((el) => el.getBoundingClientRect());
      return { under_bar: menu.top >= bar.bottom, inside: menu.bottom <= innerHeight && menu.left >= 0 && menu.right <= innerWidth,
               no_scroll: list.scrollHeight <= list.clientHeight + 1,
               every_group_in_sight: groups.every((g) => g.top >= menu.top && g.bottom <= menu.bottom + 1) };
    }""")
    assert seen == {"under_bar": True, "inside": True, "no_scroll": True, "every_group_in_sight": True}, seen
    shot(page, "add-menu-vertical-1100x760")


def test_the_map_bar_stands_over_no_cell_at_1100(app, page, eda):
    page.set_viewport_size({"width": 1100, "height": 760})
    open_table(page, app, eda["case"], eda["table"])
    page.click(MAP)
    page.wait_for_selector(".mp-graph li.mc")
    page.wait_for_timeout(300)
    over = page.evaluate("""() => {
      const bar = document.querySelector('.mp-bar').getBoundingClientRect();
      return [...document.querySelectorAll('.mp-graph li.mc')].map((el) => el.getBoundingClientRect())
        .filter((r) => r.left < bar.right && r.right > bar.left && r.top < bar.bottom && r.bottom > bar.top).length;
    }""")
    assert over == 0


def test_a_column_made_a_number_by_a_step_gets_the_width_of_its_numbers(app, new_page, eda):
    page = new_page(fresh=True)
    base = f"/api/cases/{eda['case']}/nodes/{eda['table']}/steps/{eda['units']}"
    app.call("PATCH", base, {"enabled": False})
    open_table(page, app, eda["case"], eda["table"])
    massa = header(page, "massa")
    page.wait_for_function("(el) => el.querySelector('.cd-sr')?.textContent.includes('Text')", arg=massa.element_handle())
    # End is selected; the step is switched on in the page: the same grid now shows numbers (26.4 lb = 11.97483857 kg)
    page.locator(f'{card(eda["units"])} [role="switch"]').click()
    page.wait_for_function("(el) => !el.querySelector('.cd-sr')?.textContent.includes('Text')", arg=massa.element_handle())
    col = massa.get_attribute("col-id")
    page.wait_for_function("""(col) => [...document.querySelectorAll(`.dv-preview .ag-row .ag-cell[col-id="${col}"]`)]
      .some((el) => el.textContent.trim() === '11.97483857')""", arg=col)
    page.wait_for_timeout(400)
    cut = page.evaluate("""(col) => [...document.querySelectorAll(`.dv-preview .ag-row .ag-cell[col-id="${col}"]`)]
      .filter((el) => el.scrollWidth > el.clientWidth).map((el) => el.textContent)""", col)
    assert cut == []


def test_a_long_table_name_goes_on_after_its_underscores_not_inside_a_word(app, page, eda):
    page.set_viewport_size({"width": 1100, "height": 760})
    open_table(page, app, eda["case"], eda["table"])
    breaks = page.locator(f'.dv-list-item[data-table="{eda["table"]}"] .dv-list-name').evaluate("""(el) => {
      const text = el.textContent, out = [];
      const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
      let node, at = 0, last = null;
      while ((node = walker.nextNode())) {
        for (let i = 0; i < node.length; i++) {
          const range = document.createRange(); range.setStart(node, i); range.setEnd(node, i + 1);
          const top = Math.round(range.getBoundingClientRect().top);
          if (last !== null && top > last + 2) out.push(text[at + i - 1]);
          last = top;
        }
        at += node.length;
      }
      return { text, before: out };
    }""")
    assert breaks["text"] == NAME
    assert breaks["before"] and set(breaks["before"]) == {"_"}, breaks


# ---------------------------------------------------------------- Branch

def branches(app: App, case_id: str, source: str) -> dict:
    """{branch id: (name, at)} of the branches of `source`."""
    nodes = recipe(app, case_id)["nodes"]
    return {nid: (node["name"], (node.get("at") or [None])[0]) for nid, node in nodes.items() if node["kind"] == "branch" and node["inputs"] == [source]}


def rows_of(app: App, case_id: str, table: str) -> list:
    page = app.call("GET", f"/api/cases/{case_id}/nodes/{table}/rows?offset=0&limit=100")
    at = [column["name"] for column in page["columns"]].index("id")
    return [row[at + 1] for row in page["rows"]]


def test_branch_in_the_vertical_column_from_the_node_menu_and_the_key_b(app, new_page, eda):
    page = new_page(fresh=True)
    case_id, table = eda["case"], eda["table"]
    open_table(page, app, case_id, table)
    # the node's menu of the Filter card: Branch -> a new table reading the rows after the filter, selected, its name to type
    page.click(f'{card(eda["filter"])} .pb-n', button="right")
    page.click('[role="menu"][aria-label="Node"] [data-act="branch"]')
    box = page.locator(".dv-bar input")
    box.wait_for()
    assert box.input_value() == f"{NAME}_branch"
    assert page.evaluate("() => document.activeElement === document.querySelector('.dv-bar input')")
    made = until(lambda: branches(app, case_id, table))
    (first, (name, at)), = made.items()
    assert (name, at) == (f"{NAME}_branch", eda["filter"])
    assert page.url.endswith(first)
    box.fill("acima_de_40")
    box.press("Enter")
    until(lambda: branches(app, case_id, table)[first][0] == "acima_de_40")
    # kg >= 40 keeps every row but id 8, in the file's order
    assert rows_of(app, case_id, first) == ["1", "2", "3", "4", "5", "6", "7"]
    # back on the source: a chip under the Filter card opens the branch
    open_table(page, app, case_id, table)
    chip = page.locator(f'{card(eda["filter"])} .fv-chips[data-side="out"] button.fv-chip[data-table="{first}"]')
    chip.wait_for()
    assert "acima_de_40" in chip.inner_text()
    # the key B on the selected Sort card: the default name kept with Escape
    page.click(f'{card(eda["sort"])} .pb-n')
    page.keyboard.press("b")
    page.locator(".dv-bar input").wait_for()
    page.keyboard.press("Escape")
    second = until(lambda: [nid for nid, (_, at) in branches(app, case_id, table).items() if at == eda["sort"]])[0]
    assert branches(app, case_id, table)[second][0] == f"{NAME}_branch"
    assert rows_of(app, case_id, second) == ["4", "7", "1", "6", "2", "3", "5"]   # by kg falling: 230, 150, 120, 99, 85, 64, 41
    # one undo step each: Undo takes the second branch back
    page.keyboard.press("ControlOrMeta+z")
    until(lambda: second not in branches(app, case_id, table))
    page.keyboard.press("ControlOrMeta+Shift+z")
    until(lambda: second in branches(app, case_id, table))
    # the list of tables: both under their source
    page.wait_for_selector(f'.dv-list-item[data-table="{second}"]')
    page.wait_for_selector(f'.dv-list-item[data-table="{first}"]')
    rows = page.locator("li.dv-list-row[data-depth]").evaluate_all("els => els.map((el) => [el.querySelector('.dv-list-item').dataset.table, el.dataset.depth])")
    order = [tid for tid, _ in rows]
    assert order.index(first) > order.index(table) and order.index(second) > order.index(table)
    assert dict(rows)[first] == dict(rows)[second] == "1"


def test_branch_from_the_add_menu_and_the_palette_in_flow_horizontal_and_map(app, page, eda):
    case_id, table = eda["case"], eda["table"]
    open_table(page, app, case_id, table)
    page.wait_for_selector('.fg[data-dir="right"]')
    # the + after the Sort: Branch in the add menu's Combine group reads the rows after the Sort
    plus = page.locator('.pp-add[data-at="3"]')
    plus.scroll_into_view_if_needed()
    plus.click()
    page.locator('.dv-ops-group[data-group="Combine"] .dv-ops-item[data-entry="kind.branch"]').click()
    page.locator(".dv-bar input").wait_for()
    page.keyboard.press("Enter")
    made = until(lambda: branches(app, case_id, table))
    (first, (_, at)), = made.items()
    assert at == eda["sort"]
    # the source's graph: the branch hangs from the Sort, a line from it to the branch's table
    open_table(page, app, case_id, table)
    out = page.locator(f'li.fg-out[data-table="{first}"]')
    out.wait_for()
    assert page.locator(f'.fg-edges path[data-key^="out:{first}:"], .fg-edges [data-key^="out:{first}:"]').count() in (0, 1)
    edge = page.evaluate("""(sort) => { const n = document.querySelector(`li.fg-node[data-id="${sort}"]`).getBoundingClientRect();
      return n.right; }""", eda["sort"])
    assert out.bounding_box()["x"] >= edge   # placed after the step it hangs from
    # Map: the palette's Branch on the selected Filter cell
    page.click(MAP)
    page.wait_for_selector(f'li.mc[data-id="{eda["filter"]}"]')
    page.click(f'li.mc[data-id="{eda["filter"]}"] .mc-title')
    page.keyboard.press("Escape")
    page.keyboard.press("ControlOrMeta+k")
    page.keyboard.type("Branch")
    page.wait_for_selector('[role="option"]:has-text("Branch")')
    page.keyboard.press("Enter")
    page.locator(".dv-bar input").wait_for()
    page.keyboard.press("Enter")
    second = until(lambda: [nid for nid, (_, at) in branches(app, case_id, table).items() if at == eda["filter"]])[0]
    open_table(page, app, case_id, table)
    page.wait_for_selector(f'.mp-graph li.fg-out[data-table="{second}"], li.fg-out[data-table="{second}"]')
    assert page.locator(f'li.fg-out[data-table="{first}"]').count() == 1
    page.click(FLOW)


def test_deleting_the_step_a_branch_hangs_on_asks_re_hang_or_delete_with_it(app, new_page, eda):
    page = new_page(fresh=True)
    case_id, table = eda["case"], eda["table"]
    made = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "branch", "inputs": [{"table": table, "at": eda["sort"]}], "params": {}})["id"]
    open_table(page, app, case_id, table)
    page.click(f'{card(eda["sort"])} .pb-n')
    page.keyboard.press("Delete")
    ask = page.locator("dialog.br-ask")
    ask.wait_for()
    n = [step["id"] for step in steps_of(app, case_id, table)].index(eda["sort"]) + 1
    assert ask.locator("h2").inner_text() == f"Delete step {n} · Sort"
    assert ask.locator(".br-count").inner_text() == "1 table reads here"
    assert ask.locator("li.crud-name").all_inner_texts() == [f"{NAME}_branch"]
    assert ask.locator('[data-act="rehang"]').inner_text().startswith(f"Re-hang on step {n - 1}")
    shot(page, "branch-ask")
    # Cancel: nothing changes
    ask.locator('[data-act="cancel"]').click()
    ask.wait_for(state="detached")
    assert eda["sort"] in [step["id"] for step in steps_of(app, case_id, table)]
    # Re-hang: the step goes, the branch reads the Filter's rows
    page.click(f'{card(eda["sort"])} .pb-n')
    page.keyboard.press("Delete")
    ask.locator('[data-act="rehang"]').click()
    until(lambda: eda["sort"] not in [step["id"] for step in steps_of(app, case_id, table)])
    assert recipe(app, case_id)["nodes"][made]["at"] == [eda["filter"]]
    assert rows_of(app, case_id, made) == ["1", "2", "3", "4", "5", "6", "7"]
    page.keyboard.press("ControlOrMeta+z")
    until(lambda: recipe(app, case_id)["nodes"][made]["at"] == [eda["sort"]])
    # Delete with the table: both go as ONE undo step
    page.locator(card(eda["sort"])).wait_for()
    page.click(f'{card(eda["sort"])} .pb-n')
    page.keyboard.press("Delete")
    ask.locator('[data-act="delete-tables"]').click()
    until(lambda: made not in recipe(app, case_id)["nodes"])
    assert eda["sort"] not in [step["id"] for step in steps_of(app, case_id, table)]
    page.keyboard.press("ControlOrMeta+z")
    until(lambda: made in recipe(app, case_id)["nodes"] and eda["sort"] in [step["id"] for step in steps_of(app, case_id, table)])


@pytest.mark.skipif(not SHOTS, reason="screenshots only when PAGE_SHOTS names a folder")
@pytest.mark.parametrize("width,dark", [(1440, False), (1440, True), (1100, False)])
def test_screenshots_of_a_table_with_two_branches(app, new_page, eda, width, dark):
    case_id, table = eda["case"], eda["table"]
    for at, name in ((eda["filter"], "acima_de_40"), (eda["sort"], None)):
        app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "branch", "inputs": [{"table": table, "at": at}], "params": {}, **({"name": name} if name else {})})
    page = new_page(dark=dark, fresh=True)
    page.set_viewport_size({"width": width, "height": 900})
    look = f"{width}-{'dark' if dark else 'light'}"
    open_table(page, app, case_id, table)
    page.wait_for_selector(".fv-chips[data-side='out'] .fv-chip")
    shot(page, f"branches-vertical-{look}")
    page.click(HORIZONTAL)
    page.wait_for_selector('.fg[data-dir="right"] li.fg-out')
    page.keyboard.press("0")
    shot(page, f"branches-horizontal-{look}")
    page.click(MAP)
    page.wait_for_selector(".mp-graph li.fg-out")
    page.click('.fg-tools [data-act="fit"]')
    shot(page, f"branches-map-{look}")
    page.click(VERTICAL)


# ---------------------------------------------------------------- the two races under load (defects-finish 18)

def test_reads_of_a_table_deleted_while_they_are_on_their_way_are_never_answered(app, page, eda):
    """test_crud's keys test met 404s at its end under load: reads of the open table were still on their way when it
    was deleted, the server took the delete first and answered them 404. Here they are held on their way, the server
    deletes the table, then they go on: the delete has stopped them first, so none is answered (the fixture fails the
    test on any 404)."""
    case_id = eda["case"]
    copy = app.call("POST", f"/api/cases/{case_id}/nodes/{eda['producers']}/duplicate")["id"]
    page.goto(f"{app.base}/#/c/{case_id}/t/{eda['producers']}")
    page.wait_for_selector(".dv-preview .ag-row .ag-cell")
    held, deletes = [], []
    page.route(re.compile(rf"/nodes/{copy}/(rows|profile|columns|steps/effects|values|aggregates)"), lambda route: held.append(route))
    page.route(re.compile(r"/nodes/delete$"), lambda route: deletes.append(route))
    page.locator(f'.dv-list-item[data-table="{copy}"]').click()   # its reads go out, and are held
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(50)
    assert held
    page.locator(f'.dv-list-item[data-table="{copy}"]').focus()
    page.keyboard.press("Delete")
    for _ in range(100):
        if deletes:
            break
        page.wait_for_timeout(50)
    answer = deletes[0].fetch()   # the server deletes the copy now; the page does not know yet
    for route in held:            # the reads reach the server after the delete
        try:
            route.continue_()
        except Exception:         # stopped by the page meanwhile
            pass
    page.wait_for_timeout(600)
    deletes[0].fulfill(response=answer)
    until(lambda: copy not in recipe(app, case_id)["nodes"])
    page.wait_for_timeout(800)
    assert not page.url.endswith(copy)


def test_f2_right_after_escape_keeps_its_box(app, page, eda):
    """test_arrange's names test lost its F2 box under load: Escape in a name box gives the keyboard back to the node a
    frame later, and that frame came after F2 had opened the next box, which then lost the keyboard and closed. Here
    every frame comes 400 ms late."""
    case_id, table = eda["case"], eda["table"]
    open_table(page, app, case_id, table)
    node = f'li.fg-node[data-id="{eda["sort"]}"]'
    page.click(f"{node} .pb-n")
    page.keyboard.press("F2")
    page.wait_for_function("() => document.activeElement && document.activeElement.matches('input.nn-edit')")
    page.evaluate("() => { const raf = window.requestAnimationFrame.bind(window); window.requestAnimationFrame = (cb) => setTimeout(() => raf(cb), 400); }")
    page.keyboard.press("Escape")
    page.wait_for_selector("input.nn-edit", state="detached")
    page.keyboard.press("F2")
    box = page.locator("input.nn-edit")
    box.wait_for()
    page.wait_for_timeout(900)   # the late frame of the first box has come and gone
    assert box.count() == 1 and box.evaluate("(el) => el === document.activeElement")
    page.keyboard.type("Maior primeiro")
    page.keyboard.press("Enter")
    until(lambda: next(s for s in steps_of(app, case_id, table) if s["id"] == eda["sort"]).get("name") == "Maior primeiro")
