"""Free positions, Auto arrange, the layout per view and node names in the browser (agent drag, SPEC 39).

Made-up tables: Turkish orders (siparisler) joined to their customers (musteriler), with a Filter, a Sort and a
Histogram on the join; every count is worked out here from the rows. What a person does is done with the mouse and
the keys; what is saved is read back from the server.

- Flow opens Vertical and Map Horizontal in a fresh browser; each keeps its own choice; the Vertical layout is fixed (no
  drag, no Auto arrange).
- In the Horizontal layout of Flow a node is dragged: it lands on the 8 px grid, its links and "+" follow while it moves,
  the place is saved (one undo step, nothing built) and is there after a reload; several picked nodes move together;
  Auto arrange (button, L, palette) goes back to the automatic layout, one undo step; a node added between moved ones
  stands beside them over no other; Fit covers a node dragged far away. The same in Map, with its own places.
- 200 nodes stay smooth while one is dragged (frame times measured).
- Names: double click, F2, the node's menu and the palette rename a node; the name shows in Flow (both layouts), Map,
  the editor and the bottom table, survives a reload, is one undo step, and heads the blocks of script.py / script.sql.
Screenshots with ARRANGE_SHOTS=<folder>."""

from __future__ import annotations

import os
import re
import statistics
import time
import urllib.request

import pytest

from tests.verification.ui.conftest import App
from tests.verification.ui.steps import until
from tests.verification.ui.test_layout import HORIZONTAL, VERTICAL, add_step, recipe, steps_of, upload

ORDERS = ("no,musteri,urun,adet,tutar\n1,ayse,çay,3,45\n2,mehmet,simit,10,50\n3,ayse,börek,2,90\n4,zeynep,çay,1,15\n"
          "5,mehmet,ayran,4,40\n6,can,börek,5,225\n7,zeynep,simit,6,30\n8,ayse,ayran,2,20\n")
CUSTOMERS = "musteri,sehir\nayse,İzmir\nmehmet,Ankara\nzeynep,İzmir\ncan,Bursa\n"
SHOTS = os.environ.get("ARRANGE_SHOTS")
NODE = 'li.fg-node[data-id="{}"]'


@pytest.fixture
def eda(app):
    """siparisler joined to musteriler; Filter adet >= 2 (6 rows: 1, 2, 3, 5, 6, 7, 8 less 4 -> 7? see below), Sort, Histogram."""
    case_id = app.new_case("Siparişler")
    upload(app, case_id, {"siparisler.csv": ORDERS, "musteriler.csv": CUSTOMERS})
    names = {node["name"]: nid for nid, node in recipe(app, case_id)["nodes"].items()}
    orders, customers = names["siparisler"], names["musteriler"]
    joined = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "join", "inputs": [orders, customers],
                                                               "params": {"on": [{"left": "musteri", "right": "musteri"}], "how": "left", "match": "exact"}})["id"]
    # adet >= 2: orders 1, 2, 3, 5, 6, 7, 8 (order 4 has 1) -> 7 rows
    first = add_step(app, case_id, joined, "filter", {"where": {"col": "adet", "op": ">=", "value": 2}, "mode": "keep"})
    second = add_step(app, case_id, joined, "sort", {"by": [{"col": "tutar", "dir": "desc"}]})
    view = add_step(app, case_id, joined, "view", {"type": "histogram", "title": "", "spec": {"col": "urun"}, "height": None})
    return {"case": case_id, "orders": orders, "customers": customers, "joined": joined, "filter": first, "sort": second, "view": view}


def open_table(page, app: App, case_id: str, table: str) -> None:
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".ag-row .ag-cell")
    page.wait_for_selector(".fg-node")


def node_at(page, node_id: str) -> tuple[float, float]:
    """Where a node stands on the canvas (its transform), in canvas px."""
    style = page.get_attribute(NODE.format(node_id), "style")
    found = re.search(r"translate\((-?[\d.]+)px, (-?[\d.]+)px\)", style)
    return float(found[1]), float(found[2])


def places(app: App, case_id: str, table: str, view: str = "flow") -> dict:
    return (recipe(app, case_id)["nodes"][table].get("positions") or {}).get(view) or {}


def drag(page, selector: str, dx: float, dy: float, steps: int = 12, mods: list[str] | None = None) -> None:
    page.locator(selector).scroll_into_view_if_needed()
    box = page.locator(selector).bounding_box()
    x, y = box["x"] + min(40, box["width"] / 2), box["y"] + min(14, box["height"] / 2)
    page.mouse.move(x, y)
    page.mouse.down()
    for i in range(1, steps + 1):
        page.mouse.move(x + dx * i / steps, y + dy * i / steps)
    page.mouse.up()


def snap(v: float) -> int:
    return int(round(v / 8) * 8)


def at_full_size(page) -> None:
    page.click('.fg-tools [data-act="zoom-reset"]')
    page.wait_for_function("() => document.querySelector('.fg-tools [data-act=\"zoom-reset\"]').textContent.trim() === '100%'")


def boxes(page) -> list[dict]:
    return page.evaluate("""() => [...document.querySelectorAll('.fg-nodes > li.fg-node')].map((el) => {
      const r = el.getBoundingClientRect(); return { id: el.dataset.id, x: r.left, y: r.top, w: r.width, h: r.height }; })""")


def no_overlap(page) -> None:
    seen = boxes(page)
    for a in seen:
        for b in seen:
            if a is not b:
                apart = a["x"] + a["w"] <= b["x"] or b["x"] + b["w"] <= a["x"] or a["y"] + a["h"] <= b["y"] or b["y"] + b["h"] <= a["y"]
                assert apart, f"{a['id']} over {b['id']}"


def shot(page, name: str) -> None:
    if not SHOTS:
        return
    os.makedirs(SHOTS, exist_ok=True)
    page.wait_for_timeout(300)
    page.screenshot(path=os.path.join(SHOTS, f"{name}.png"))


# ---------------------------------------------------------------- the layout per view


def test_flow_opens_vertical_and_map_horizontal_and_each_keeps_its_own(app, new_page, eda):
    page = new_page(fresh=True)   # a browser that never chose
    case_id, joined = eda["case"], eda["joined"]
    open_table(page, app, case_id, joined)
    page.wait_for_selector('.fg[data-dir="down"] li.fv-card')
    assert page.get_attribute(VERTICAL, "aria-checked") == "true"
    # the Vertical layout is fixed: nothing drags, no Auto arrange
    assert page.locator(".fg[data-drag]").count() == 0 and page.locator('[data-act="arrange"]').count() == 0
    before = page.locator(f'li.fv-card[data-id="{eda["sort"]}"]').bounding_box()
    drag(page, f'li.fv-card[data-id="{eda["sort"]}"] .pb-n', 160, 120)
    after = page.locator(f'li.fv-card[data-id="{eda["sort"]}"]').bounding_box()
    assert (before["x"], before["y"]) == (after["x"], after["y"])
    assert [s["id"] for s in steps_of(app, case_id, joined)] == [eda["filter"], eda["sort"], eda["view"]]
    assert "positions" not in recipe(app, case_id)["nodes"][joined]
    # Map opens Horizontal
    page.click('.dv-view-switch [role="radio"]:has-text("Map")')
    page.wait_for_selector('.mp-graph[data-dir="right"] li.mc')
    assert page.get_attribute(HORIZONTAL, "aria-checked") == "true"
    assert page.locator(".fg[data-drag]").count() == 1 and page.locator('[data-act="arrange"]').count() == 1
    # the switch changes the view that shows only
    page.click(VERTICAL)
    page.wait_for_selector('.mp-graph[data-dir="down"]')
    page.click('.dv-view-switch [role="radio"]:has-text("Flow")')
    page.wait_for_selector('.fg[data-dir="down"] li.fv-card')
    page.click(HORIZONTAL)
    page.wait_for_selector('.fg[data-dir="right"] li.pb')
    page.click('.dv-view-switch [role="radio"]:has-text("Map")')
    page.wait_for_selector('.mp-graph[data-dir="down"]')
    # each kept in this browser
    page.reload()
    page.wait_for_selector('.mp-graph[data-dir="down"]')
    page.click('.dv-view-switch [role="radio"]:has-text("Flow")')
    page.wait_for_selector('.fg[data-dir="right"] li.pb')
    assert page.evaluate("() => [localStorage.getItem('auger.data.layout.flow'), localStorage.getItem('auger.data.layout.map')]") == ["horizontal", "vertical"]


# ---------------------------------------------------------------- Flow, Horizontal


def test_drag_a_node_save_reload_undo_several_and_auto_arrange(app, page, eda):
    case_id, joined, sort, first = eda["case"], eda["joined"], eda["sort"], eda["filter"]
    open_table(page, app, case_id, joined)
    page.wait_for_selector('.fg[data-dir="right"][data-drag]')
    at_full_size(page)
    assert page.locator('[data-act="arrange"]').is_disabled()  # nothing moved yet
    x0, y0 = node_at(page, sort)
    # while it moves, the node, its two links and their "+" follow the pointer
    box = page.locator(NODE.format(sort)).bounding_box()
    page.mouse.move(box["x"] + 30, box["y"] + 12)
    page.mouse.down()
    for i in range(1, 11):
        page.mouse.move(box["x"] + 30 + 15 * i, box["y"] + 12 + 13 * i)
    page.wait_for_function("(id) => document.querySelector(`li.fg-node[data-id='${id}']`).classList.contains('is-dragging')", arg=sort)
    mid = node_at(page, sort)
    assert mid == (snap(x0 + 150), snap(y0 + 130))
    into = page.get_attribute(f'path.fg-edge[data-edge="chain:{sort}"]', "d")
    assert into.endswith(f"{mid[0]:g},{mid[1] + 30:g}"), into   # enters the left side 30 px under the top
    during = page.locator(NODE.format(sort)).bounding_box()
    page.mouse.up()
    until(lambda: places(app, case_id, joined).get(sort) == {"x": snap(x0 + 150), "y": snap(y0 + 130)})
    # it stays on screen where it was let go: the graph, less tall than the room, does not jump to its new middle
    page.wait_for_timeout(100)
    landed = page.locator(NODE.format(sort)).bounding_box()
    assert abs(landed["x"] - during["x"]) < 1 and abs(landed["y"] - during["y"]) < 1, (during, landed)
    saved = places(app, case_id, joined)
    assert set(saved) == {"in:0", "in:1", "start", first, sort, eda["view"], "end"}  # every node is kept where it stands
    assert node_at(page, sort) == (snap(x0 + 150), snap(y0 + 130))
    assert page.locator(NODE.format(sort)).get_attribute("aria-current") is None  # a drag selects nothing
    plus = page.get_attribute(f'[data-edge-at="chain:{sort}"]', "style")
    assert "translate(" in plus
    hashes = recipe(app, case_id)  # nothing was built: the table's hash is the same
    assert app.get(case_id, "/state")["nodes"][joined]["hash"] == app.get(case_id, "/state?wait=1")["nodes"][joined]["hash"]
    assert not page.locator('[data-act="arrange"]').is_disabled()
    # after a reload it is there
    page.reload()
    page.wait_for_selector(NODE.format(sort))
    assert node_at(page, sort) == (snap(x0 + 150), snap(y0 + 130))
    # one undo step
    page.locator(".fg-view").click(position={"x": 5, "y": 5})
    page.keyboard.press("ControlOrMeta+z")
    until(lambda: places(app, case_id, joined) == {})
    page.wait_for_function("([id, x]) => document.querySelector(`li.fg-node[data-id='${id}']`).style.transform.startsWith(`translate(${x}px`)", arg=[sort, x0])
    page.keyboard.press("ControlOrMeta+Shift+z")
    until(lambda: places(app, case_id, joined).get(sort) == {"x": snap(x0 + 150), "y": snap(y0 + 130)})
    page.wait_for_function("([id, x]) => document.querySelector(`li.fg-node[data-id='${id}']`).style.transform.startsWith(`translate(${x}px`)", arg=[sort, snap(x0 + 150)])

    # several picked nodes move together
    at_full_size(page)
    fx, fy = node_at(page, first)
    sx, sy = node_at(page, sort)
    page.click(NODE.format(first) + " .pb-title", modifiers=["ControlOrMeta"])
    page.click(NODE.format(sort) + " .pb-title", modifiers=["ControlOrMeta"])
    page.wait_for_selector(NODE.format(sort) + ".is-picked")
    drag(page, NODE.format(first) + " .pb-n", 0, 200)
    until(lambda: places(app, case_id, joined).get(first) == {"x": fx, "y": snap(fy + 200)})
    assert places(app, case_id, joined)[sort] == {"x": sx, "y": snap(sy + 200)}
    undo_label = app.get(case_id, "/state")["history"]["undo_label"]
    assert undo_label.endswith("Moved 2 nodes (Flow)"), undo_label

    # Auto arrange: the button
    page.keyboard.press("Escape")
    page.click('[data-act="arrange"]')
    until(lambda: places(app, case_id, joined) == {})
    page.wait_for_function("([id, x]) => document.querySelector(`li.fg-node[data-id='${id}']`).style.transform.startsWith(`translate(${x}px`)", arg=[sort, x0])
    assert page.locator('[data-act="arrange"]').is_disabled()
    # one undo step: the places come back
    page.keyboard.press("ControlOrMeta+z")
    until(lambda: places(app, case_id, joined).get(first) == {"x": fx, "y": snap(fy + 200)})
    # the key L
    page.locator(".fg-view").click(position={"x": 5, "y": 5})
    page.keyboard.press("l")
    until(lambda: places(app, case_id, joined) == {})
    page.keyboard.press("ControlOrMeta+z")
    until(lambda: places(app, case_id, joined) != {})
    # the palette
    page.keyboard.press("ControlOrMeta+k")
    page.keyboard.type("Auto arrange")
    page.wait_for_selector('[role="option"]:has-text("Auto arrange")')
    page.keyboard.press("Enter")
    until(lambda: places(app, case_id, joined) == {})


def test_new_and_deleted_nodes_among_moved_ones_and_fit(app, page, eda):
    case_id, joined, first, sort = eda["case"], eda["joined"], eda["filter"], eda["sort"]
    open_table(page, app, case_id, joined)
    page.wait_for_selector('.fg[data-dir="right"][data-drag]')
    at_full_size(page)
    # pull the sort and everything after it apart from the filter: room between them
    sx, sy = node_at(page, sort)
    page.click(NODE.format(sort) + " .pb-title", modifiers=["ControlOrMeta"])
    page.click(NODE.format(eda["view"]) + " .pb-title", modifiers=["ControlOrMeta"])
    drag(page, NODE.format(sort) + " .pb-n", 320, 0)
    until(lambda: (places(app, case_id, joined).get(sort) or {}).get("x") == snap(sx + 320))
    page.keyboard.press("Escape")
    ex, _ = node_at(page, "end")   # End is no step to pick: dragged on its own
    drag(page, 'li.fg-node[data-id="end"] .pb-title', 320, 0)
    until(lambda: (places(app, case_id, joined).get("end") or {}).get("x") == snap(ex + 320))
    # a node added between the filter and the sort stands between them, over no other
    added = app.call("POST", f"/api/cases/{case_id}/nodes/{joined}/steps",
                     {"op": "dedupe", "params": {"cols": ["musteri"]}, "at": 1})["step_id"]
    page.reload()   # a change made through the API reaches the page on its next read
    page.wait_for_selector(NODE.format(added))
    at_full_size(page)
    ax, ay = node_at(page, added)
    fx, _ = node_at(page, first)
    nx, _ = node_at(page, sort)
    assert fx + 208 < ax and ax + 208 < nx, (fx, ax, nx)
    no_overlap(page)
    # a deleted node leaves the others where they are
    before = {b["id"]: node_at(page, b["id"]) for b in boxes(page) if b["id"] != added}
    page.click(NODE.format(added) + " .pb-title")
    page.keyboard.press("Delete")
    page.wait_for_selector(NODE.format(added), state="detached")
    after = {b["id"]: node_at(page, b["id"]) for b in boxes(page)}
    assert after == before
    # a node dragged far away: Fit shows every node
    drag(page, 'li.fg-node[data-id="end"] .pb-title', 900, 300)
    until(lambda: (places(app, case_id, joined).get("end") or {}).get("y", 0) > 200)
    page.click('[data-act="fit"]')
    view = page.locator(".fg-view").bounding_box()
    for b in boxes(page):
        assert view["x"] <= b["x"] and b["x"] + b["w"] <= view["x"] + view["width"] + 1, b
        assert view["y"] <= b["y"] and b["y"] + b["h"] <= view["y"] + view["height"] + 1, b


# ---------------------------------------------------------------- Map, Horizontal


def test_map_cells_drag_by_their_head_and_keep_their_own_places(app, page, eda):
    case_id, joined, first, sort = eda["case"], eda["joined"], eda["filter"], eda["sort"]
    open_table(page, app, case_id, joined)
    page.click('.dv-view-switch [role="radio"]:has-text("Map")')
    page.wait_for_selector('.mp-graph[data-dir="right"][data-drag] li.mc .ce')
    at_full_size(page)
    cell = f'li.mc[data-id="{first}"]'
    x0, y0 = node_at(page, first)
    # a press in the code selects text, it drags nothing
    drag(page, cell + " .ce", 120, 60)
    time.sleep(0.3)
    assert node_at(page, first) == (x0, y0) and places(app, case_id, joined, "map") == {}
    # the head drags the cell
    drag(page, cell + " .mc-n", 40, 400)
    until(lambda: places(app, case_id, joined, "map").get(first) == {"x": snap(x0 + 40), "y": snap(y0 + 400)})
    assert places(app, case_id, joined, "flow") == {}  # Flow keeps its own
    assert node_at(page, first) == (snap(x0 + 40), snap(y0 + 400))
    page.reload()
    page.wait_for_selector('.mp-graph li.mc .ce')
    assert node_at(page, first) == (snap(x0 + 40), snap(y0 + 400))
    page.click('[data-act="arrange"]')
    until(lambda: places(app, case_id, joined, "map") == {})
    page.wait_for_function("([id, x]) => document.querySelector(`li.fg-node[data-id='${id}']`).style.transform.startsWith(`translate(${x}px`)", arg=[first, x0])


# ---------------------------------------------------------------- 200 nodes


def test_two_hundred_nodes_stay_smooth_while_one_is_dragged(app, page):
    case_id = app.new_case("Büyük")
    upload(app, case_id, {"buyuk.csv": ORDERS})
    table = next(iter(recipe(app, case_id)["nodes"]))
    for i in range(198):   # the file comes with its Cast type: 199 steps, 200 nodes with the start and the end (no inputs)
        add_step(app, case_id, table, "sort", {"by": [{"col": "tutar" if i % 2 else "adet", "dir": "desc"}]})
    assert len(steps_of(app, case_id, table)) == 199
    open_table(page, app, case_id, table)
    page.wait_for_function("() => document.querySelectorAll('.fg-nodes > li.fg-node').length === 201")
    at_full_size(page)
    target = steps_of(app, case_id, table)[2]["id"]
    page.evaluate("(id) => document.querySelector(`li.fg-node[data-id='${id}']`).scrollIntoView({block: 'center', inline: 'center'})", target)
    box = page.locator(NODE.format(target)).bounding_box()
    page.evaluate("""() => { window.__frames = []; let last = performance.now();
      const tick = (now) => { window.__frames.push(now - last); last = now; if (window.__frames.length < 400) requestAnimationFrame(tick); };
      requestAnimationFrame(tick); }""")
    page.mouse.move(box["x"] + 30, box["y"] + 12)
    page.mouse.down()
    began = time.perf_counter()
    for i in range(1, 61):
        page.mouse.move(box["x"] + 30 + 4 * i, box["y"] + 12 + 3 * i)
    page.mouse.up()
    took = time.perf_counter() - began
    frames = page.evaluate("() => window.__frames.slice(2)")
    until(lambda: (places(app, case_id, table).get(target) or {}).get("y") is not None)
    median, worst = statistics.median(frames), max(frames)
    p95 = sorted(frames)[int(len(frames) * 0.95) - 1]
    print(f"\n200 nodes, one dragged in 60 moves ({took:.2f} s): frame median {median:.1f} ms, 95th {p95:.1f} ms, worst {worst:.1f} ms over {len(frames)} frames")
    assert median < 34 and p95 < 60


# ---------------------------------------------------------------- names


def name_of(app: App, case_id: str, table: str, step: str) -> str | None:
    return next(s for s in steps_of(app, case_id, table) if s["id"] == step).get("name")


def rename_in_box(page, text: str) -> None:
    box = page.locator("input.nn-edit")
    box.wait_for()
    box.fill(text)
    box.press("Enter")
    page.wait_for_selector("input.nn-edit", state="detached")


def test_name_nodes_everywhere_reload_undo_and_scripts(app, page, eda):
    case_id, joined, first, sort, view = eda["case"], eda["joined"], eda["filter"], eda["sort"], eda["view"]
    open_table(page, app, case_id, joined)
    hash_before = app.get(case_id, "/state?wait=1")["nodes"][joined]["hash"]
    # a double click on the title
    page.dblclick(NODE.format(sort) + " .pb-title")
    rename_in_box(page, "Büyük tutarlar")
    until(lambda: name_of(app, case_id, joined, sort) == "Büyük tutarlar")
    page.wait_for_selector(NODE.format(sort) + ' .pb-title:text-is("Büyük tutarlar")')
    assert page.inner_text(NODE.format(sort) + " .nn-formal") == "Sort"
    assert app.get(case_id, "/state?wait=1")["nodes"][joined]["hash"] == hash_before  # renaming builds nothing
    # the editor and the bottom table say it too
    page.click(NODE.format(sort) + " .pb-n")
    page.wait_for_function("() => document.querySelector('.dt-at')?.textContent === 'after 2 · Büyük tutarlar'")
    page.wait_for_selector('aside.fe .fe-title:text-is("Büyük tutarlar")')
    assert page.inner_text("aside.fe .nn-formal") == "Sort"
    # F2 on the selected node
    page.click(NODE.format(first) + " .pb-n")
    page.keyboard.press("F2")
    rename_in_box(page, "İki ve üstü")
    until(lambda: name_of(app, case_id, joined, first) == "İki ve üstü")
    # the node's menu: a right click
    page.click(NODE.format(view) + " .pb-n", button="right")
    page.wait_for_selector('[role="menu"] [data-act="rename"]')
    assert page.locator('[role="menu"] [data-act="delete"]').count() == 1
    page.click('[role="menu"] [data-act="rename"]')
    rename_in_box(page, "Ürünler")
    until(lambda: name_of(app, case_id, joined, view) == "Ürünler")
    assert page.inner_text(NODE.format(view) + " .nn-formal") == "Histogram"
    # the palette, an empty name: back to the formal name; Escape in the box keeps the old one
    page.click(NODE.format(first) + " .pb-n")
    page.keyboard.press("ControlOrMeta+k")
    page.keyboard.type("Rename node")
    page.wait_for_selector('[role="option"]:has-text("Rename node")')
    page.keyboard.press("Enter")
    box = page.locator("input.nn-edit")
    box.wait_for()
    box.fill("x")
    box.press("Escape")
    page.wait_for_selector("input.nn-edit", state="detached")
    assert name_of(app, case_id, joined, first) == "İki ve üstü"
    page.keyboard.press("F2")
    rename_in_box(page, "")
    until(lambda: name_of(app, case_id, joined, first) is None)
    page.wait_for_selector(NODE.format(first) + ' .pb-title:text-is("Filter")')
    assert page.locator(NODE.format(first) + " .nn-formal").count() == 0
    # one undo step
    page.keyboard.press("ControlOrMeta+z")
    until(lambda: name_of(app, case_id, joined, first) == "İki ve üstü")
    page.wait_for_selector(NODE.format(first) + ' .pb-title:text-is("İki ve üstü")')
    # after a reload, in both layouts of Flow and in Map
    page.reload()
    page.wait_for_selector(NODE.format(sort) + ' .pb-title:text-is("Büyük tutarlar")')
    shot(page, "names-flow-horizontal")
    page.click(VERTICAL)
    page.wait_for_selector(f'li.fv-card[data-id="{sort}"] .pb-title:text-is("Büyük tutarlar")')
    assert page.inner_text(f'li.fv-card[data-id="{view}"] .nn-formal') == "Histogram"
    # a double click on a card's title renames, it does not open the form
    page.dblclick(f'li.fv-card[data-id="{first}"] .pb-title')
    rename_in_box(page, "Adet ≥ 2")
    until(lambda: name_of(app, case_id, joined, first) == "Adet ≥ 2")
    assert page.locator(f'li.fv-card[data-id="{first}"] .fv-form').count() == 0
    page.click('.dv-view-switch [role="radio"]:has-text("Map")')
    page.wait_for_selector(f'li.mc[data-id="{sort}"] .mc-title:text-is("Büyük tutarlar")')
    assert page.inner_text(f'li.mc[data-id="{sort}"] .nn-formal') == "Sort"
    # once the code is there (a cell selected from elsewhere takes the keyboard into its code as it arrives)
    page.wait_for_function("() => [...document.querySelectorAll('li.mc .ce')].every((el) => !!el.ceApi && el.ceApi.value().length > 0)")
    page.wait_for_timeout(200)
    page.dblclick(f'li.mc[data-id="{sort}"] .mc-title')
    rename_in_box(page, "Tutar sırası")
    until(lambda: name_of(app, case_id, joined, sort) == "Tutar sırası")
    # the scripts
    table_name = recipe(app, case_id)["nodes"][joined]["name"]
    with urllib.request.urlopen(f"{app.base}/api/cases/{case_id}/nodes/{joined}/script.py") as answer:
        script = answer.read().decode()
    assert f"# ---- {table_name}, step 1: Adet ≥ 2 (Filter)\ndef adet_2(df):" in script, script[-3000:]
    assert f"# ---- {table_name}, step 2: Tutar sırası (Sort)\ndef tutar_sırası(df):" in script
    with urllib.request.urlopen(f"{app.base}/api/cases/{case_id}/nodes/{joined}/script.sql") as answer:
        sql = answer.read().decode()
    assert f'"{table_name}: adet_2" AS (\n    -- Adet ≥ 2\n' in sql, sql[-3000:]


@pytest.mark.skipif(not SHOTS, reason="screenshots only when ARRANGE_SHOTS names a folder")
@pytest.mark.parametrize("width,dark", [(1440, False), (1440, True), (1100, False), (1100, True)])
def test_screenshots(app, new_page, eda, width, dark):
    """A join pipeline arranged by hand with named nodes, in Flow and Map, then after Auto arrange."""
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": 900})
    case_id, joined = eda["case"], eda["joined"]
    look = f"{width}-{'dark' if dark else 'light'}"
    for step, name in ((eda["filter"], "İki ve üstü"), (eda["sort"], "Büyük tutarlar"), (eda["view"], "Ürünler")):
        app.call("PUT", f"/api/cases/{case_id}/nodes/{joined}/steps/{step}/name", {"name": name})
    # by hand: the inputs stacked on the left, the chain running down and to the right, End far right
    flow = {"in:0": {"x": 0, "y": 0}, "in:1": {"x": 0, "y": 160}, "start": {"x": 288, "y": 80}, eda["filter"]: {"x": 560, "y": 0},
            eda["sort"]: {"x": 560, "y": 160}, eda["view"]: {"x": 832, "y": 160}, "end": {"x": 1104, "y": 80}}
    app.call("PUT", f"/api/cases/{case_id}/nodes/{joined}/positions", {"view": "flow", "positions": flow})
    open_table(page, app, case_id, joined)
    page.click(NODE.format(eda["sort"]) + " .pb-n")
    page.wait_for_function("() => document.querySelector('.dt-at')?.textContent === 'after 2 · Büyük tutarlar'")
    shot(page, f"flow-arranged-{look}")
    page.click('[data-act="arrange"]')
    until(lambda: places(app, case_id, joined) == {})
    page.wait_for_timeout(200)
    shot(page, f"flow-auto-{look}")
    page.click(VERTICAL)
    page.wait_for_selector('.fg[data-dir="down"] li.fv-card')
    shot(page, f"flow-vertical-named-{look}")
    page.click(HORIZONTAL)
    page.wait_for_selector('.fg[data-dir="right"]')
    page.click('.dv-view-switch [role="radio"]:has-text("Map")')
    page.wait_for_selector('.mp-graph[data-dir="right"] li.mc .ce')
    page.wait_for_function("() => [...document.querySelectorAll('li.mc .ce')].every((el) => !!el.ceApi && el.ceApi.value().length > 0)")
    page.wait_for_timeout(300)
    tall = page.evaluate("(id) => document.querySelector(`li.fg-node[data-id='${id}']`).offsetHeight", eda["filter"])
    # the inputs and the view in a column on the left, the join beside them, the filter and the sort one under the other
    mapped = {"in:0": {"x": 0, "y": 0}, "in:1": {"x": 0, "y": 96}, eda["view"]: {"x": 0, "y": 296}, "start": {"x": 264, "y": 0},
              eda["filter"]: {"x": 800, "y": 0}, eda["sort"]: {"x": 800, "y": snap(tall + 64)}, "end": {"x": 1336, "y": snap(tall + 64)}}
    app.call("PUT", f"/api/cases/{case_id}/nodes/{joined}/positions", {"view": "map", "positions": mapped})
    page.reload()
    page.wait_for_selector('.mp-graph[data-dir="right"] li.mc .ce')
    page.click('[data-act="fit"]')
    shot(page, f"map-arranged-{look}")
