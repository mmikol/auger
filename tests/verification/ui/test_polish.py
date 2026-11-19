"""Page polish of the clean-up wave (SPEC 31): typing into the table right after it opens, the first open of a graph
wider than the room, the add menu beside its row of nodes, the list of tables, a view picked in Map, and the rows
going into a node being added. Made-up tables of their own (a garden log, a library); every expected value is
worked out here."""

from __future__ import annotations

import urllib.request
import uuid

from tests.verification.ui.conftest import App
from tests.verification.ui.steps import until

GARDEN = (
    "bed,plant,height_cm,sown\n"
    "B1,Tomato,40,2026-03-02\n"
    "B2,Basil,12,2026-03-05\n"
    "B3,Pepper,30,2026-03-09\n"
    "B4,Lettuce,15,2026-03-12\n"
    "B5,Squash,55,2026-03-15\n"
)


def upload(app: App, case_id: str, name: str, text: str) -> None:
    mark = f"----polish{uuid.uuid4().hex}"
    body = (f'--{mark}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\nContent-Type: text/csv\r\n\r\n').encode()
    body += text.encode() + f"\r\n--{mark}--\r\n".encode()
    request = urllib.request.Request(app.base + f"/api/cases/{case_id}/files", data=body, method="POST",
                                     headers={"X-Auger": "1", "Content-Type": f"multipart/form-data; boundary={mark}"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        assert answer.status == 200


def garden(app: App) -> tuple[str, str]:
    case_id = app.new_case("Garden")
    upload(app, case_id, "garden.csv", GARDEN)
    table = next(iter(app.get(case_id, "/state?wait=1")["recipe"]["nodes"]))
    return case_id, table


def cell_text(page, row: int, col: int) -> str:
    return page.locator(f'.dv-preview .ag-center-cols-container .ag-row[row-index="{row}"] [col-id="c{col}"]').inner_text().strip()


# ---------------------------------------------------------------- (5) typing right after the table opens


def test_typing_into_a_cell_the_moment_the_table_shows_is_kept(app, page):
    case_id, table = garden(app)
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    cell = page.locator('.dv-preview .ag-center-cols-container .ag-row[row-index="1"] [col-id="c1"]')
    cell.wait_for()   # no wait for the network: the first rows are drawn, the rest of the page is still arriving
    cell.click()
    page.keyboard.type("Thyme")
    page.keyboard.press("Enter")
    edited = until(lambda: next((s for s in app.get(case_id, "/state")["recipe"]["nodes"][table]["steps"] if s["op"] == "edit_cells"), None), timeout=10)
    assert [(edit["col"], edit["value"]) for edit in edited["params"]["edits"]] == [("plant", "Thyme")]
    until(lambda: cell_text(page, 1, 1) == "Thyme")


# ---------------------------------------------------------------- (1) the first open of a wide graph

BEDS = "bed,soil,sun\nB1,loam,full\nB2,clay,half\nB3,sand,full\nB4,loam,shade\nB5,peat,full\n"


def joined(app: App, steps: int) -> tuple[str, str]:
    """garden x beds (left join on bed) with `steps` sort steps: (case id, the join's id)."""
    case_id, garden_id = garden(app)
    upload(app, case_id, "beds.csv", BEDS)
    nodes = app.get(case_id, "/state?wait=1")["recipe"]["nodes"]
    beds_id = next(nid for nid in nodes if nid != garden_id)
    made = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "join", "inputs": [garden_id, beds_id],
                    "params": {"on": [{"left": "bed", "right": "bed"}], "how": "left", "match": "exact"}})["id"]
    for i in range(steps):
        app.call("POST", f"/api/cases/{case_id}/nodes/{made}/steps", {"op": "sort", "params": {"by": [{"col": "height_cm", "dir": "asc" if i % 2 else "desc"}]}})
    app.get(case_id, "/state?wait=1")
    return case_id, made


def in_view(page, selector: str) -> bool:
    return page.evaluate("""s => { const el = document.querySelector(s); if (!el) return false;
        const r = el.getBoundingClientRect(), v = el.closest('.fg-view').getBoundingClientRect();
        return r.left >= v.left - 1 && r.right <= v.right + 1 && r.top >= v.top - 1 && r.bottom <= v.bottom + 1; }""", selector)


def zoom(page) -> int:
    return int(page.locator(".fg-zoom").inner_text().rstrip("%"))


def test_a_join_wider_than_the_room_opens_fitted_with_both_inputs_in_sight(app, page):
    # 1440 wide, tables 240: room 1151 px; six columns (inputs, start, 3 sorts, End) = 6 * 208 + 5 * 56 = 1528 px -> 75 %
    case_id, made = joined(app, 3)
    page.goto(f"{app.base}/#/c/{case_id}/t/{made}")
    page.wait_for_selector(".pp-end")
    page.wait_for_function("document.querySelector('.fg-zoom') && document.querySelector('.fg-zoom').textContent !== '100%'")
    assert 60 <= zoom(page) < 100 and abs(zoom(page) - round(100 * 1151 / 1528)) <= 2, zoom(page)
    for node in ('.fg-node[data-id="in:0"]', '.fg-node[data-id="in:1"]', '.fg-node[data-id="start"]', ".pp-end"):
        assert in_view(page, node), node


def test_a_longer_one_opens_at_100_with_its_first_input_in_sight_in_flow_and_in_map(app, page):
    case_id, made = joined(app, 8)   # eleven columns: 11 * 208 + 10 * 56 = 2848 px, 40 % of the room: no fit
    page.goto(f"{app.base}/#/c/{case_id}/t/{made}")
    page.wait_for_selector(".pp-end")
    page.wait_for_selector('.fg-node[data-id="in:0"]')
    assert zoom(page) == 100
    until(lambda: in_view(page, '.fg-node[data-id="in:0"]'))
    assert not in_view(page, ".pp-end")
    page.locator(".pp-end").focus()   # the selection is reachable: brought into sight
    until(lambda: in_view(page, ".pp-end"))
    page.get_by_role("radio", name="Map").click()
    page.wait_for_selector('section.dv-path[data-view="map"] .fg-node[data-id="in:0"]')
    assert zoom(page) == 100
    until(lambda: in_view(page, 'section.dv-path[data-view="map"] .fg-node[data-id="in:0"]'))


# ---------------------------------------------------------------- (3) the add menu beside its row

def overlaps(a: dict, b: dict) -> bool:
    return a["x"] < b["x"] + b["width"] and b["x"] < a["x"] + a["width"] and a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"]


def test_the_add_menu_covers_neither_its_row_of_nodes_nor_the_view_bar_and_stands_whole_at_1100_by_700(app, new_page):
    case_id, made = joined(app, 2)
    page = new_page(dark=True)
    page.set_viewport_size({"width": 1100, "height": 700})
    page.goto(f"{app.base}/#/c/{case_id}/t/{made}")
    page.wait_for_selector(".pp-end")
    plus = page.locator('.pp-add[data-at="1"]')
    plus.click()
    menu = page.locator(".ui-popover.dv-ops")
    menu.wait_for()
    page.wait_for_selector(".dv-ops-item")
    box, table = menu.bounding_box(), page.locator(".dv-preview").bounding_box()
    at = plus.bounding_box()
    row = [b for b in (page.locator(".fg-node").nth(i).bounding_box() for i in range(page.locator(".fg-node").count()))
           if b and b["y"] <= at["y"] + at["height"] / 2 <= b["y"] + b["height"]]
    assert row and not any(overlaps(box, node) for node in row), (box, row)
    # agent page (SPEC 47.2): never over the view's bar; over the table below only when the room above that table
    # cannot hold the whole menu (here, 700 px high, it cannot: the menu takes the roomier side down to the window's
    # edge and its list scrolls, never over its row)
    bar = page.locator(".dv-bar").bounding_box()
    assert box["y"] >= bar["y"] + bar["height"], (box, bar)
    assert box["y"] + box["height"] <= page.viewport_size["height"]
    whole = page.locator(".dv-ops-list").evaluate("(el) => el.scrollHeight - el.clientHeight") + box["height"]
    room = max(min(r["y"] for r in row) - (bar["y"] + bar["height"]), table["y"] - max(r["y"] + r["height"] for r in row))
    assert box["y"] + box["height"] <= table["y"] + 1 or whole > room, (box, table, whole, room)
    # every group can be reached inside the menu: the last entry of the last group scrolls into it
    last = page.locator(".dv-ops-group").last.locator(".dv-ops-item").last
    last.scroll_into_view_if_needed()
    item, inner = last.bounding_box(), page.locator(".dv-ops-list").bounding_box()
    assert inner["y"] - 1 <= item["y"] and item["y"] + item["height"] <= inner["y"] + inner["height"] + 1


# ---------------------------------------------------------------- (2) the list of tables

def test_the_list_of_tables_shows_a_made_table_s_name_whole_and_says_it_in_full_on_hover(app, page):
    case_id, made = joined(app, 0)
    page.goto(f"{app.base}/#/c/{case_id}/t/{made}")
    page.wait_for_selector(".dv-list-item")
    name = app.get(case_id, "/state")["recipe"]["nodes"][made]["name"]
    assert name == "garden_beds"   # the join's own name: both inputs
    item = page.locator(f'.dv-list-item[data-table="{made}"]')
    assert item.get_attribute("title").startswith(name)
    assert page.locator(".dv-tables").bounding_box()["width"] == 240   # 1440 / 6
    whole = item.locator(".dv-list-name").evaluate("el => el.scrollWidth <= el.clientWidth")
    assert whole and item.locator(".dv-list-name").inner_text() == name


# ---------------------------------------------------------------- (7) a view picked in Map, rows going into a new node

def test_a_view_picked_in_map_is_shown_in_flow_and_a_node_added_in_the_middle_shows_its_input_below(app, page):
    case_id, table = garden(app)
    app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": "filter", "params": {"where": {"col": "height_cm", "op": ">", "value": 20}, "mode": "keep"}})
    app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": "sort", "params": {"by": [{"col": "plant", "dir": "asc"}]}})
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".pp-end")
    steps = app.get(case_id, "/state")["recipe"]["nodes"][table]["steps"]
    n = len(steps)   # the Cast type made at import, the filter, the sort

    # a step added right after the filter: the table below shows the filter's rows, 3 of 5 (heights 40, 30, 55 > 20)
    page.click(f'.pp-add[data-at="{n - 1}"]')
    page.locator(".dv-ops-body input").fill("rank")
    page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
    page.locator(".dv-ops-body input").press("Enter")
    page.wait_for_selector(".pb-draft .dp-form")
    page.wait_for_function("n => document.querySelector('.dt-at')?.textContent === `after ${n} · Filter`", arg=n - 1)
    page.wait_for_function("document.querySelector('.dt-size')?.textContent.startsWith('3 ×')")
    page.keyboard.press("Escape")
    page.wait_for_selector(".pb-draft", state="detached")

    # in Map, a Histogram from the add menu: Flow shows at once, the new view selected with its bars
    page.get_by_role("radio", name="Map").click()
    page.wait_for_selector('section.dv-path[data-view="map"] .pp-add[data-at="end"]')
    page.click('section.dv-path[data-view="map"] .pp-add[data-at="end"]')
    page.locator(".dv-ops-body input").fill("histogram")
    page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
    page.locator(".dv-ops-body input").press("Enter")
    page.wait_for_selector('section.dv-path[data-view="flow"]')
    page.wait_for_selector('li.pb[data-op="view.histogram"].is-selected')
    page.wait_for_selector('aside.fe[data-op="view.histogram"] .pb-body')
    assert until(lambda: len(app.get(case_id, "/state")["recipe"]["nodes"][table]["steps"]) == n + 1)
