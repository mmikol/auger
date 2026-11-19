"""The layout switch: Horizontal (the graph left to right) or Vertical (top to bottom) for Flow and Map (layout.js,
flow-column.js, SPEC 34).

Two small files of our own, in Portuguese (a library's loans and its readers), so every number below is worked out
by hand:

emprestimos  id  leitor  livro          dias  devolvido        leitores  leitor  bairro
             1   ana     Dom Casmurro   12    sim                        ana     Centro
             2   bruno   Iracema        30    não                        bruno   Lapa
             3   ana     O Cortiço      7     sim                        carla   Centro
             4   carla   Iracema        45    não                        davi    Moema
             5   davi    Dom Casmurro   3     sim
             6   bruno   Memórias       21    sim
             7   eva     O Cortiço      60    não
             8   ana     Memórias       14    sim

The join (left, on leitor) has 8 rows; Filter dias > 10 keeps 1, 2, 4, 6, 7, 8 (6 rows); Sort dias descending; a
Histogram of livro then has Iracema 2, Memórias 2, Dom Casmurro 1, O Cortiço 1. Two tables are made at the filter (a
split on devolvido = sim: 4 and 2 rows) and one from the whole join (a Group by bairro).

Flow and Map are switched to Vertical and back: the nodes stand in one column with straight links and a "+" on each,
the tables read and made are chips on their cards, the selection and the table below stay, and the choice is kept
after a reload. In the column a view's body shows inline, its grip drags its height (saved), Keep on a bar makes a
preview filter chip and Save as step adds a Filter card right below it; a step's form opens inline under its card; the arrow keys walk the column and its
chips. 200 Flow cards and 60 Map cells stay smooth top to bottom (measured). Screenshots at 1440 and 1100, light and
dark, both layouts, both views, go to the folder named by LAYOUT_SHOTS."""

from __future__ import annotations

import os
import time
import urllib.request
import uuid

import pytest

from tests.verification.ui.conftest import App
from tests.verification.ui.steps import until

LOANS = ("id,leitor,livro,dias,devolvido\n1,ana,Dom Casmurro,12,sim\n2,bruno,Iracema,30,não\n3,ana,O Cortiço,7,sim\n"
         "4,carla,Iracema,45,não\n5,davi,Dom Casmurro,3,sim\n6,bruno,Memórias,21,sim\n7,eva,O Cortiço,60,não\n8,ana,Memórias,14,sim\n")
READERS = "leitor,bairro\nana,Centro\nbruno,Lapa\ncarla,Centro\ndavi,Moema\n"
SHOTS = os.environ.get("LAYOUT_SHOTS")
VERTICAL = '.dv-layout-switch [role="radio"][aria-label="Vertical"]'
HORIZONTAL = '.dv-layout-switch [role="radio"][aria-label="Horizontal"]'


def upload(app: App, case_id: str, files: dict[str, str]) -> None:
    boundary = f"----layout{uuid.uuid4().hex}"
    body = b""
    for name, text in files.items():
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
                 "Content-Type: text/csv\r\n\r\n").encode() + text.encode() + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    request = urllib.request.Request(app.base + f"/api/cases/{case_id}/files", data=body, method="POST",
                                     headers={"X-Auger": "1", "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        assert answer.status == 200


def recipe(app: App, case_id: str) -> dict:
    return app.get(case_id, "/state?wait=1")["recipe"]


def steps_of(app: App, case_id: str, table: str) -> list[dict]:
    return recipe(app, case_id)["nodes"][table]["steps"]


def add_step(app: App, case_id: str, table: str, op: str, params: dict) -> str:
    return app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": op, "params": params})["step_id"]


@pytest.fixture
def eda(app):
    """The loans joined to the readers, three steps and a view, a split at the filter and a Group by of the whole."""
    case_id = app.new_case("Empréstimos")
    upload(app, case_id, {"emprestimos.csv": LOANS, "leitores.csv": READERS})
    names = {node["name"]: nid for nid, node in recipe(app, case_id)["nodes"].items()}
    loans, readers = names["emprestimos"], names["leitores"]
    joined = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "join", "inputs": [loans, readers],
                                                               "params": {"on": [{"left": "leitor", "right": "leitor"}], "how": "left", "match": "exact"}})["id"]
    first = add_step(app, case_id, joined, "filter", {"where": {"col": "dias", "op": ">", "value": 10}, "mode": "keep"})
    second = add_step(app, case_id, joined, "sort", {"by": [{"col": "dias", "dir": "desc"}]})
    view = add_step(app, case_id, joined, "view", {"type": "histogram", "title": "", "spec": {"col": "livro"}, "height": None})
    yes, no = app.call("POST", f"/api/cases/{case_id}/nodes/{joined}/branch", {"where": {"col": "devolvido", "op": "=", "value": "sim"}, "at": first})["ids"]
    grouped = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "group", "inputs": [joined],
                                                                "params": {"by": [{"col": "bairro"}], "aggs": [{"name": "Rows", "agg": "count"}]}})["id"]
    recipe(app, case_id)
    return {"case": case_id, "loans": loans, "readers": readers, "joined": joined, "filter": first, "sort": second, "view": view,
            "yes": yes, "no": no, "grouped": grouped}


def open_table(page, app: App, case_id: str, table: str) -> None:
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".ag-row .ag-cell")
    page.wait_for_selector(".fg-node")


def layout_of(page) -> dict:
    """Where the nodes, links and "+" of the view are, in page pixels."""
    return page.evaluate("""() => {
      const box = (el) => { const r = el.getBoundingClientRect(); return { x: Math.round(r.left), y: Math.round(r.top), w: Math.round(r.width), h: Math.round(r.height) }; };
      return {
        dir: document.querySelector('.fg')?.dataset.dir,
        chain: [...document.querySelectorAll('.fg-nodes > li.fg-node:not(.fg-table)')].map((el) => ({ id: el.dataset.id, ...box(el) })),
        tables: [...document.querySelectorAll('.fg-nodes > li.fg-table')].map((el) => ({ table: el.dataset.table, ...box(el) })),
        chips: [...document.querySelectorAll('.fv-chip')].map((el) => ({ table: el.dataset.table, side: el.dataset.side,
          card: (el.closest('li.fg-node') || el.closest('li.fv-chip-row'))?.dataset.id || el.closest('li.fv-chip-row')?.dataset.for })),
        links: [...document.querySelectorAll('path.fg-edge')].map((p) => ({ key: p.dataset.edge, d: p.getAttribute('d') })),
        plus: [...document.querySelectorAll('.pp-add')].map((b) => ({ at: b.dataset.at, ...box(b) })),
      };
    }""")


def switch_to(page, which: str) -> None:
    page.click(VERTICAL if which == "vertical" else HORIZONTAL)
    page.wait_for_selector(f'.fg[data-dir="{"down" if which == "vertical" else "right"}"]')


def shows(page, at: str, rows: str) -> None:
    page.wait_for_function("([at, rows]) => document.querySelector('.dt-at')?.textContent === at && document.querySelector('.dt-size')?.textContent.startsWith(rows)",
                           arg=[at, rows])


def test_flow_and_map_turn_top_to_bottom_and_back_and_the_choice_is_kept(app, page, eda):
    case_id, joined = eda["case"], eda["joined"]
    chain_ids = ["start", eda["filter"], eda["sort"], eda["view"], "end"]
    open_table(page, app, case_id, joined)
    assert page.get_attribute(HORIZONTAL, "aria-checked") == "true"  # Flow as chosen before (conftest FLOW_HORIZONTAL)
    seen = layout_of(page)
    assert seen["dir"] == "right" and [n["id"] for n in seen["chain"]] == chain_ids
    assert len({n["y"] for n in seen["chain"]}) == 1  # one line, left to right

    # select the sort: the table below shows the rows leaving it, in either layout
    page.click(f'li.fg-node[data-id="{eda["sort"]}"] .pb-title')
    shows(page, "after 2 · Sort", "6 ×")
    switch_to(page, "vertical")
    page.wait_for_selector(f'li.fv-card[data-id="{eda["sort"]}"].is-selected')
    shows(page, "after 2 · Sort", "6 ×")
    assert page.get_attribute(VERTICAL, "aria-checked") == "true"
    assert page.locator("aside.fe").count() == 0  # no editor beside the column: forms open in their cards
    seen = layout_of(page)
    chain = seen["chain"]
    assert [n["id"] for n in chain] == chain_ids
    assert len({n["x"] for n in chain}) == 1 and len({n["w"] for n in chain}) == 1  # one column, every card as wide
    assert all(a["y"] + a["h"] < b["y"] for a, b in zip(chain, chain[1:]))  # top to bottom, a gap between two cards
    graph = page.locator(".fg-view").bounding_box()
    assert chain[0]["w"] <= 880 and chain[0]["x"] >= graph["x"] and chain[0]["x"] + chain[0]["w"] <= graph["x"] + graph["width"]
    assert seen["tables"] == []  # the tables read and made are chips, not nodes
    chips = {(c["table"], c["side"]): c["card"] for c in seen["chips"]}
    assert chips == {(eda["loans"], "in"): "start", (eda["readers"], "in"): "start", (eda["yes"], "out"): eda["filter"],
                     (eda["no"], "out"): eda["filter"], (eda["grouped"], "out"): "end"}
    # one straight link down between two cards, a "+" in the middle of each
    assert sorted(link["key"] for link in seen["links"]) == sorted(f"chain:{i}" for i in chain_ids[1:])
    assert all(" V " in link["d"] and " C " not in link["d"] for link in seen["links"])
    assert [p["at"] for p in seen["plus"]] == ["0", "1", "2", "end"]
    middle = chain[0]["x"] + chain[0]["w"] / 2
    for plus, (above, below) in zip(seen["plus"], zip(chain, chain[1:])):
        assert abs(plus["x"] + plus["w"] / 2 - middle) <= 1 and above["y"] + above["h"] < plus["y"] < below["y"]
    # the table preview is still docked under the view
    assert page.locator(".dv-preview").bounding_box()["y"] >= graph["y"] + graph["height"] - 1

    # a chip selects its table
    page.click(f'.fv-chip[data-table="{eda["readers"]}"]')
    page.wait_for_function("(id) => location.hash.endsWith(`/t/${id}`)", arg=eda["readers"])
    open_table(page, app, case_id, joined)

    # Map has its own choice (agent drag: the layout is per view; Map opens Horizontal): switched to the same column,
    # cells as wide as the room, the tables as rows of chips
    page.click('.dv-view-switch [role="radio"]:has-text("Map")')
    page.wait_for_selector("li.mc")
    page.wait_for_selector('.mp-graph[data-dir="right"]')
    assert page.get_attribute(HORIZONTAL, "aria-checked") == "true"
    switch_to(page, "vertical")
    page.wait_for_selector('.mp-graph[data-dir="down"]')
    seen = layout_of(page)
    chain = seen["chain"]
    assert [n["id"] for n in chain] == chain_ids
    assert len({n["x"] for n in chain}) == 1 and all(a["y"] + a["h"] < b["y"] for a, b in zip(chain, chain[1:]))
    assert chain[1]["w"] <= 960 and chain[1]["w"] > 480  # wider than a cell of the graph (480), at most the column's max
    rows = {(c["table"], c["side"]) for c in seen["chips"]}
    assert rows == {(eda["loans"], "in"), (eda["readers"], "in"), (eda["yes"], "out"), (eda["no"], "out"), (eda["grouped"], "out")}
    assert all(" V " in link["d"] for link in seen["links"])
    # Down walks the cells
    page.click(f'li.mc[data-id="{eda["filter"]}"] .mc-title')
    page.wait_for_selector(f'li.mc[data-id="{eda["filter"]}"].is-selected')
    page.keyboard.press("ArrowDown")
    page.wait_for_selector(f'li.mc[data-id="{eda["sort"]}"].is-selected')
    shows(page, "after 2 · Sort", "6 ×")
    # Up again, then Right goes across to the chips of the tables made at the filter
    page.keyboard.press("ArrowUp")
    page.wait_for_selector(f'li.mc[data-id="{eda["filter"]}"].is-selected')
    page.wait_for_function("(id) => document.activeElement?.matches(`li.mc[data-id='${id}']`)", arg=eda["filter"])  # the keyboard follows a frame later
    page.keyboard.press("ArrowRight")
    page.wait_for_function("(id) => document.activeElement?.closest(`li.fv-chip-row[data-for='${id}']`) && document.activeElement.dataset.side === 'out'",
                           arg=eda["filter"])
    page.keyboard.press("ArrowLeft")  # back to the cell
    page.wait_for_function("(id) => document.activeElement?.matches(`li.mc[data-id='${id}']`)", arg=eda["filter"])

    # the choice is kept after a reload, for both views
    page.reload()
    page.wait_for_selector('.mp-graph[data-dir="down"]')
    page.click('.dv-view-switch [role="radio"]:has-text("Flow")')
    page.wait_for_selector('.fg[data-dir="down"] li.fv-card')
    # and back to Horizontal: the graph left to right again, the inputs and outputs as nodes
    switch_to(page, "horizontal")
    seen = layout_of(page)
    assert {t["table"] for t in seen["tables"]} == {eda["loans"], eda["readers"], eda["yes"], eda["no"], eda["grouped"]}
    assert len({n["y"] for n in seen["chain"]}) == 1
    page.reload()
    page.wait_for_selector('.fg[data-dir="right"]')


def card(sid: str) -> str:
    return f'li.fv-card[data-id="{sid}"]'


def top(page, selector: str) -> float:
    return page.locator(selector).bounding_box()["y"]


def test_the_column_shows_views_inline_opens_forms_in_their_cards_and_walks_with_the_keys(app, page, eda):
    case_id, joined = eda["case"], eda["joined"]
    open_table(page, app, case_id, joined)
    # Horizontal: Right / Left walk the row of nodes
    page.click(f'li.fg-node[data-id="start"] .pb-title')
    page.keyboard.press("ArrowRight")
    page.wait_for_selector(f'li.fg-node[data-id="{eda["filter"]}"].is-selected')
    page.keyboard.press("ArrowLeft")
    page.wait_for_selector('li.fg-node[data-id="start"].is-selected')
    switch_to(page, "vertical")

    # the histogram stands inline in its card, as tall as its kind's height (260 px) while none is saved
    view = card(eda["view"])
    page.wait_for_selector(view + ' .fv-body .bd-hist[data-ready="true"]')
    bars = dict(page.eval_on_selector_all(view + " .bh-bar", "els => els.map((el) => [el.dataset.label, el.querySelector('.bh-n').textContent])"))
    assert bars == {"Iracema": "2", "Memórias": "2", "Dom Casmurro": "1", "O Cortiço": "1"}
    assert round(page.locator(view + " .fv-body").bounding_box()["height"]) == 260

    # its grip drags the height: 100 px more is saved as the view's height and pushes the cards under it down
    page.locator(view + " .fv-grip").scroll_into_view_if_needed()
    end_was = top(page, card("end"))
    grip = page.locator(view + " .fv-grip").bounding_box()
    x, y = grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x, y + 50, steps=4)
    page.mouse.move(x, y + 100, steps=4)
    page.mouse.up()
    until(lambda: next(s for s in steps_of(app, case_id, joined) if s["id"] == eda["view"])["params"].get("height") == 360)
    page.wait_for_function("(sel) => Math.round(document.querySelector(sel).getBoundingClientRect().height) === 360", arg=view + " .fv-body")
    page.wait_for_function("([sel, y]) => Math.round(document.querySelector(sel).getBoundingClientRect().top) === Math.round(y + 100)",
                           arg=[card("end"), end_was])
    # Up / Down on the grip: 16 px a press
    page.focus(view + " .fv-grip")
    page.keyboard.press("ArrowUp")
    until(lambda: next(s for s in steps_of(app, case_id, joined) if s["id"] == eda["view"])["params"].get("height") == 344)

    # a pick inside the view adds nothing; Keep (pressed) adds a preview filter chip (SPEC 37: only the table below,
    # 2 of the 6 rows leaving the view); Save as step adds one Filter card right under the view
    page.click(view + ' .bh-bar[data-label="Iracema"]')
    page.wait_for_selector(view + " .bd-mark")
    time.sleep(0.8)
    assert [s["op"] for s in steps_of(app, case_id, joined)] == ["filter", "sort", "view"]
    page.click(view + ' .bd-mark [data-act="keep"]')
    page.wait_for_selector(".dt-filters .dt-chip")
    page.wait_for_function("() => (document.querySelector('.dt-filters .dt-filters-n')?.textContent || '').replace(/\\s+/g, ' ').trim() === '2 of 6'")
    time.sleep(0.4)
    assert [s["op"] for s in steps_of(app, case_id, joined)] == ["filter", "sort", "view"]
    page.click('.dt-filters [data-act="save-step"]')
    until(lambda: len(steps_of(app, case_id, joined)) == 4)
    steps = steps_of(app, case_id, joined)
    assert [s["op"] for s in steps] == ["filter", "sort", "view", "filter"]
    added = steps[3]["id"]
    page.wait_for_selector(card(added) + ".is-selected")
    shows(page, "after 4 · Filter", "2 ×")
    assert top(page, view) < top(page, card(added)) < top(page, card("end"))

    # Enter on a selected step opens its form inside its card (no editor beside); the cards under it move down;
    # Escape closes it
    page.click(card(eda["filter"]) + " .pb-title")
    page.wait_for_selector(card(eda["filter"]) + ".is-selected")
    below = top(page, card(eda["sort"]))
    page.keyboard.press("Enter")
    page.wait_for_selector(card(eda["filter"]) + " .fv-form form.dp-form")
    assert page.locator("aside.fe").count() == 0
    page.wait_for_function("([sel, y]) => document.querySelector(sel).getBoundingClientRect().top > y + 40", arg=[card(eda["sort"]), below])
    page.keyboard.press("Escape")
    page.wait_for_selector(card(eda["filter"]) + " .fv-form", state="detached")
    # a double click opens it too
    page.dblclick(card(eda["sort"]) + " .pb-sum")
    page.wait_for_selector(card(eda["sort"]) + " .fv-form form.dp-form")
    page.keyboard.press("Escape")
    page.wait_for_selector(card(eda["sort"]) + " .fv-form", state="detached")

    # Up / Down walk the column; Right goes across to the chips of the selected card, Enter selects that table
    page.click(card("start") + " .pb-title")
    page.wait_for_selector(card("start") + ".is-selected")
    page.keyboard.press("ArrowDown")
    page.wait_for_selector(card(eda["filter"]) + ".is-selected")
    shows(page, "after 1 · Filter", "6 ×")
    page.keyboard.press("ArrowDown")
    page.wait_for_selector(card(eda["sort"]) + ".is-selected")
    page.keyboard.press("ArrowUp")
    page.wait_for_selector(card(eda["filter"]) + ".is-selected")
    page.keyboard.press("ArrowRight")
    page.wait_for_function("() => document.activeElement?.classList.contains('fv-chip') && document.activeElement.dataset.side === 'out'")
    page.keyboard.press("ArrowRight")
    second = page.evaluate("() => document.activeElement.dataset.table")
    first = page.eval_on_selector(card(eda["filter"]) + " .fv-chip", "el => el.dataset.table")
    assert {first, second} == {eda["yes"], eda["no"]}
    page.keyboard.press("Enter")
    page.wait_for_function("(id) => location.hash.endsWith(`/t/${id}`)", arg=second)


def frames_of(page, axis: str) -> list[float]:
    return page.evaluate("""async (axis) => {
      const el = document.querySelector('.fg-view');
      const out = [];
      let last = performance.now();
      for (let i = 0; i < 40; i++) {
        if (axis === 'y') el.scrollTop += 160; else el.scrollLeft += 160;
        await new Promise((r) => requestAnimationFrame(() => r()));
        const now = performance.now();
        out.push(now - last);
        last = now;
      }
      return out;
    }""", axis)


def picks_of(page, selector: str, title: str) -> list[float]:
    return page.evaluate("""async ([selector, title]) => {
      const out = [];
      const cards = [...document.querySelectorAll(selector)];
      for (let i = 0; i < 9; i++) {
        const el = cards[(i * 17) % cards.length];
        el.scrollIntoView({ block: 'nearest', inline: 'nearest' });
        await new Promise((r) => requestAnimationFrame(() => r()));
        const t = performance.now();
        el.querySelector(title).click();
        await new Promise((r) => { const tick = () => (el.classList.contains('is-selected') ? r() : requestAnimationFrame(tick)); tick(); });
        await new Promise((r) => requestAnimationFrame(() => r()));
        out.push(performance.now() - t);
      }
      return out;
    }""", [selector, title])


def median(xs: list[float]) -> float:
    return sorted(xs)[len(xs) // 2]


def test_two_hundred_cards_and_sixty_cells_stay_smooth_in_both_layouts(app, page):
    """Measured, with generous limits: open, switch the layout, select, walk with a key and scroll."""
    case_id = app.new_case("Medições")
    upload(app, case_id, {"medidas.csv": "n,valor,lugar\n" + "".join(f"{i},{(i * 37) % 101},{'abc'[i % 3]}\n" for i in range(40))})
    table = next(iter(recipe(app, case_id)["nodes"]))
    for i in range(198):   # the file comes with its Cast type: 199 steps, 201 nodes with the start and the end
        add_step(app, case_id, table, "sort", {"by": [{"col": "valor" if i % 2 else "n", "dir": "asc" if i % 3 else "desc"}]})
    assert len(steps_of(app, case_id, table)) == 199
    # and a table of its own for Map: 58 steps, 60 nodes with the start and the end, 59 of them cells
    small = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "group", "inputs": [table],
                                                              "params": {"by": [{"col": "lugar"}], "aggs": [{"name": "Linhas", "agg": "count"}]}})["id"]
    for i in range(58):
        add_step(app, case_id, small, "sort", {"by": [{"col": "Linhas" if i % 2 else "lugar", "dir": "asc" if i % 3 else "desc"}]})
    recipe(app, case_id)
    said = []

    # Flow, Horizontal then Vertical: 201 nodes (start, 199 steps, end)
    open_table(page, app, case_id, table)
    began = time.perf_counter()
    switch_to(page, "vertical")
    page.wait_for_function("() => document.querySelectorAll('li.fv-card').length === 201")
    switched = time.perf_counter() - began
    picks = picks_of(page, "li.fv-card[data-op=sort]", ".pb-title")
    walk = page.evaluate("""async () => {
      const out = [];
      for (let i = 0; i < 12; i++) {
        const was = document.querySelector('li.fv-card.is-selected');
        const t = performance.now();
        document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
        await new Promise((r) => { const tick = () => (document.querySelector('li.fv-card.is-selected') !== was ? r() : requestAnimationFrame(tick)); tick(); });
        await new Promise((r) => requestAnimationFrame(() => r()));
        out.push(performance.now() - t);
      }
      return out;
    }""")
    page.evaluate("() => { document.querySelector('.fg-view').scrollTop = 0; }")
    down = frames_of(page, "y")
    said.append(f"Flow vertical: switch {switched:.2f} s; select median {median(picks):.1f} ms, worst {max(picks):.1f} ms; "
                f"Down median {median(walk):.1f} ms, worst {max(walk):.1f} ms; scroll frame median {median(down):.1f} ms, worst {max(down):.1f} ms")
    assert switched < 8 and median(picks) < 80 and max(picks) < 300 and median(walk) < 80 and median(down) < 34

    began = time.perf_counter()
    switch_to(page, "horizontal")
    page.wait_for_function("() => document.querySelectorAll('.fg-nodes > li.fg-node').length === 202")   # and the small table as a node
    back = time.perf_counter() - began
    picks = picks_of(page, "li.fg-node[data-op=sort]", ".pb-title")
    across = frames_of(page, "x")
    said.append(f"Flow horizontal: switch {back:.2f} s; select median {median(picks):.1f} ms, worst {max(picks):.1f} ms; "
                f"pan frame median {median(across):.1f} ms, worst {max(across):.1f} ms")
    assert back < 8 and median(picks) < 80 and median(across) < 34

    # Map: 60 nodes (start, 58 steps, end) of the small table, in both layouts
    open_table(page, app, case_id, small)
    page.click('.dv-view-switch [role="radio"]:has-text("Map")')
    page.wait_for_selector('.mp-graph[data-dir="right"]')
    page.wait_for_function("() => document.querySelectorAll('li.mc').length === 59")
    for which, axis in (("vertical", "y"), ("horizontal", "x")):
        began = time.perf_counter()
        switch_to(page, which)
        page.wait_for_function("() => document.querySelectorAll('li.mc').length === 59 && [...document.querySelectorAll('li.mc .ce')].every((el) => !!el.ceApi && el.ceApi.value().length > 0)")
        took = time.perf_counter() - began
        picks = picks_of(page, "li.mc[data-op=sort]", ".mc-title")
        page.evaluate("() => { const el = document.querySelector('.fg-view'); el.scrollTop = 0; el.scrollLeft = 0; }")
        frames = frames_of(page, axis)
        said.append(f"Map {which}: switch {took:.2f} s; select median {median(picks):.1f} ms, worst {max(picks):.1f} ms; "
                    f"scroll frame median {median(frames):.1f} ms, worst {max(frames):.1f} ms")
        assert took < 8 and median(picks) < 80 and median(frames) < 34
    print("\n" + "\n".join(said))


def shot(page, name: str) -> None:
    os.makedirs(SHOTS, exist_ok=True)
    page.wait_for_timeout(300)
    page.screenshot(path=os.path.join(SHOTS, f"{name}.png"))


@pytest.mark.skipif(not SHOTS, reason="screenshots only when LAYOUT_SHOTS names a folder")
@pytest.mark.parametrize("width,dark", [(1440, False), (1440, True), (1100, False), (1100, True)])
def test_screenshots(app, new_page, eda, width, dark):
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": 900})
    case_id, joined = eda["case"], eda["joined"]
    look = "dark" if dark else "light"
    open_table(page, app, case_id, joined)
    page.click(f'li.fg-node[data-id="{eda["filter"]}"] .pb-title')
    shows(page, "after 1 · Filter", "6 ×")
    shot(page, f"flow-horizontal-{width}-{look}")
    switch_to(page, "vertical")
    page.wait_for_selector(card(eda["view"]) + ' .bd-hist[data-ready="true"]')
    shot(page, f"flow-vertical-{width}-{look}")
    page.click(card(eda["filter"]) + " .pb-title")
    page.keyboard.press("Enter")
    page.wait_for_selector(card(eda["filter"]) + " .fv-form form.dp-form")
    shot(page, f"flow-vertical-form-{width}-{look}")
    page.keyboard.press("Escape")
    page.evaluate("() => { document.querySelector('.fg-view').scrollTop = 1e6; }")
    shot(page, f"flow-vertical-end-{width}-{look}")
    page.click('.dv-view-switch [role="radio"]:has-text("Map")')
    page.wait_for_selector('.mp-graph[data-dir="right"] li.mc .ce')   # Map has its own layout (agent drag)
    shot(page, f"map-horizontal-{width}-{look}")
    switch_to(page, "vertical")
    page.wait_for_selector('.mp-graph[data-dir="down"] li.mc')
    shot(page, f"map-vertical-{width}-{look}")


def test_adding_in_the_column_opens_its_form_in_a_dashed_card_and_a_new_view_shows_inline(app, page, eda):
    from tests.verification.ui.steps import add
    case_id, joined = eda["case"], eda["joined"]
    open_table(page, app, case_id, joined)
    switch_to(page, "vertical")
    # "+" between the filter and the sort: a dashed card at that place, its form inside it
    add(page, "Deduplicate", at="1")
    ghost = 'li.fv-card.fg-ghost[data-id="new"]'
    page.wait_for_selector(ghost + ' .fv-form form.dp-form')
    assert top(page, card(eda["filter"])) < top(page, ghost) < top(page, card(eda["sort"]))
    assert page.locator("aside.fe").count() == 0
    page.click(ghost + ' .fv-form button[type="submit"]')
    until(lambda: [s["op"] for s in steps_of(app, case_id, joined)] == ["filter", "dedupe", "sort", "view"])
    added = steps_of(app, case_id, joined)[1]["id"]
    page.wait_for_selector(card(added) + ".is-selected")
    page.wait_for_selector(ghost, state="detached")
    # the six rows after the filter are all different: 6 rows leave it
    shows(page, "after 2 · Deduplicate", "6 ×")
    # a Chart added at the end shows its body inline in its card
    add(page, "Chart", at="end")
    until(lambda: len(steps_of(app, case_id, joined)) == 5)
    chart = steps_of(app, case_id, joined)[4]
    assert chart["op"] == "view" and chart["params"]["type"] == "chart"
    page.wait_for_selector(card(chart["id"]) + " .fv-body")
    assert top(page, card(eda["view"])) < top(page, card(chart["id"])) < top(page, card("end"))
