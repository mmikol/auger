"""CRUD everywhere in the browser (agent crud, SPEC 38): the start page's EDAs ticked, duplicated and deleted
several at once, the trash (Undo, Restore, Delete permanently), sort, search and rename; the EDA menu of the
top bar. Made-up EDAs in several languages; every expected name and count is worked out here.

Screenshots of the start page (1440, light and dark, the bar of ticked rows and Deleted open) go to the folder
named by CRUD_SHOTS."""

from __future__ import annotations

import os
import re

import pytest

MOD = "ControlOrMeta"
SHOTS = os.environ.get("CRUD_SHOTS")
NAMES = ["Ernte 2026", "Biblioteca municipal", "Πωλήσεις Αθήνα"]


def make(app, names=NAMES) -> dict[str, str]:
    return {name: app.new_case(name) for name in names}


def home(page, app):
    page.goto(app.base)
    page.wait_for_selector(".home-list[aria-label=EDAs]")


def rows(page, deleted=False):
    return page.locator(f"{'.home-trash' if deleted else '.home-list[aria-label=EDAs]'} li.home-row:not(.home-cols):not(.home-nomatch)")


def names(page, deleted=False) -> list[str]:
    return [text.strip() for text in rows(page, deleted).locator(".home-name").all_inner_texts()]


def listed(app) -> list[str]:
    return sorted(item["name"] for item in app.call("GET", "/api/cases")["cases"])


def trashed(app) -> list[str]:
    return sorted(item["name"] for item in app.call("GET", "/api/trash")["cases"])


def tick(page, name, **kwargs):
    rows(page).filter(has=page.locator(".home-name", has_text=re.compile(f"^{re.escape(name)}$"))).locator(".home-check input").click(**kwargs)


def test_select_all_duplicate_and_delete_several_with_one_confirm_and_undo(app, page):
    make(app)
    home(page, app)
    assert len(names(page)) == 3 and page.locator(".home-tools .crud-bar").count() == 0
    page.locator(".home-cols .crud-all input").click()
    assert rows(page).and_(page.locator(".is-picked")).count() == 3
    bar = page.locator(".home-tools .crud-bar")
    assert bar.locator(".crud-count").inner_text() == "3 selected"
    bar.locator("[data-act=duplicate]").click()
    page.locator(".ui-toast", has_text="Duplicated 3 EDAs").wait_for()
    page.wait_for_function("document.querySelectorAll('.home-list[aria-label=EDAs] li.home-row:not(.home-cols)').length === 6")
    assert listed(app) == sorted(NAMES + [f"{name} copy" for name in NAMES])
    assert page.locator(".home-tools .crud-bar").count() == 0  # a finished action lets go of the rows

    # the copies alone: search, then Cmd/Ctrl+A in the list ticks every row shown
    page.locator(".home-search input").fill("copy")
    page.wait_for_function("document.querySelectorAll('.home-list[aria-label=EDAs] li.home-row:not(.home-cols)').length === 3")
    rows(page).first.locator(".home-check input").focus()
    page.keyboard.press(f"{MOD}+a")
    assert bar.locator(".crud-count").inner_text() == "3 selected"
    page.keyboard.press("Delete")
    dialog = page.locator("dialog.crud-confirm")
    dialog.wait_for()
    assert dialog.locator("h2").inner_text() == "Delete 3 EDAs"
    assert sorted(dialog.locator(".crud-name").all_inner_texts()) == sorted(f"{name} copy" for name in NAMES)
    dialog.locator("[data-act=confirm]").click()
    page.locator(".ui-toast", has_text="Deleted 3 EDAs").wait_for()
    page.locator(".home-search input").fill("")
    page.wait_for_function("document.querySelectorAll('.home-list[aria-label=EDAs] li.home-row:not(.home-cols)').length === 3")
    assert listed(app) == sorted(NAMES) and trashed(app) == sorted(f"{name} copy" for name in NAMES)
    assert page.locator(".home-deleted-n").inner_text() == "3"

    page.locator(".ui-toast").get_by_role("button", name="Undo").click()
    page.locator(".ui-toast", has_text="Restored 3 EDAs").wait_for()
    page.wait_for_function("document.querySelectorAll('.home-list[aria-label=EDAs] li.home-row:not(.home-cols)').length === 6")
    assert trashed(app) == [] and page.locator(".home-deleted").count() == 0


def test_shift_click_ticks_a_run_and_a_row_deleted_alone_asks_nothing(app, page):
    make(app, ["a1", "a2", "a3", "a4"])
    home(page, app)
    page.locator("button.home-sort[data-sort=name]").click()
    assert names(page) == ["a1", "a2", "a3", "a4"]
    tick(page, "a1")
    tick(page, "a3", modifiers=["Shift"])
    assert page.locator(".home-tools .crud-count").inner_text() == "3 selected"
    tick(page, "a2")
    assert page.locator(".home-tools .crud-count").inner_text() == "2 selected"
    page.keyboard.press("Escape")
    assert page.locator(".home-tools .crud-bar").count() == 0
    # a row's own Delete, with nothing ticked: no question, the toast's Undo (and Cmd/Ctrl+Z) bring it back
    rows(page).nth(3).locator(".home-name").focus()
    page.keyboard.press("Delete")
    page.locator(".ui-toast", has_text='Deleted "a4"').wait_for()
    assert page.locator("dialog.crud-confirm").count() == 0 or not page.locator("dialog.crud-confirm").is_visible()
    page.wait_for_function("document.querySelectorAll('.home-list[aria-label=EDAs] li.home-row:not(.home-cols)').length === 3")
    page.locator(".home-cols").click(position={"x": 400, "y": 5})  # the keyboard leaves the list
    page.keyboard.press(f"{MOD}+z")
    page.locator(".ui-toast", has_text='Restored "a4"').wait_for()
    assert listed(app) == ["a1", "a2", "a3", "a4"]


def test_deleted_lists_the_trash_with_restore_and_delete_permanently(app, page):
    made = make(app)
    app.call("POST", "/api/cases/delete", {"ids": [made[NAMES[0]], made[NAMES[2]]]})
    home(page, app)
    assert names(page) == [NAMES[1]]
    head = page.locator(".home-deleted-head")
    assert head.get_attribute("aria-expanded") == "false" and page.locator(".home-deleted-n").inner_text() == "2"
    head.click()
    page.wait_for_selector(".home-trash")
    assert sorted(names(page, deleted=True)) == sorted([NAMES[0], NAMES[2]])
    when = rows(page, True).first.locator(".home-when")
    assert when.inner_text().startswith("today") and "AUGER_TRASH_DAYS 30" in when.get_attribute("data-tip")

    rows(page, True).filter(has_text=NAMES[0]).locator("[data-act=restore]").click()
    page.locator(".ui-toast", has_text=f'Restored "{NAMES[0]}"').wait_for()
    page.wait_for_function("document.querySelectorAll('.home-list[aria-label=EDAs] li.home-row:not(.home-cols)').length === 2")
    assert listed(app) == sorted(NAMES[:2]) and trashed(app) == [NAMES[2]]

    page.locator(".home-trash .home-cols .crud-all input").click()
    bar = page.locator(".home-deleted .crud-bar")
    assert bar.locator(".crud-count").inner_text() == "1 selected"
    bar.locator("[data-act=forever]").click()
    dialog = page.locator("dialog.crud-confirm")
    dialog.wait_for()
    assert dialog.locator("h2").inner_text() == "Delete 1 EDA permanently"
    assert dialog.locator(".crud-name").all_inner_texts() == [NAMES[2]]
    dialog.locator("[data-act=confirm]").click()
    page.locator(".ui-toast", has_text=f'Deleted "{NAMES[2]}" permanently').wait_for()
    page.wait_for_selector(".home-deleted", state="detached")
    assert trashed(app) == [] and listed(app) == sorted(NAMES[:2])
    # the choice to show Deleted is kept in this browser
    app.call("POST", "/api/cases/delete", {"ids": [made[NAMES[1]]]})
    page.reload()
    page.wait_for_selector(".home-trash")


def test_sort_search_rename_and_duplicate_one(app, page):
    make(app, ["Kirjasto", "Äänestys", "obras públicas"])
    home(page, app)
    sort = page.locator("button.home-sort[data-sort=name]")
    sort.click()
    assert names(page) == ["Äänestys", "Kirjasto", "obras públicas"]
    assert page.locator(".home-cols [aria-sort=ascending] [data-sort=name]").count() == 1
    sort.click()
    assert names(page) == ["obras públicas", "Kirjasto", "Äänestys"]
    page.locator(".home-search input").fill("PUBLICAS")
    assert names(page) == ["obras públicas"]
    page.locator(".home-search input").fill("zzz")
    assert page.locator(".home-nomatch").inner_text() == "No match"
    page.locator(".home-search input").fill("")
    rows(page).filter(has_text="Kirjasto").locator(".home-name").focus()
    page.keyboard.press("F2")
    box = rows(page).locator("input[type=text], input:not([type])").first
    box.fill("Kirjasto 2026")
    box.press("Enter")
    page.wait_for_function("[...document.querySelectorAll('.home-name')].some((el) => el.textContent === 'Kirjasto 2026')")
    assert "Kirjasto 2026" in listed(app)
    rows(page).filter(has_text="Kirjasto 2026").locator(".home-more").click()
    page.get_by_role("menuitem", name="Duplicate").click()
    page.locator(".ui-toast", has_text='Duplicated "Kirjasto 2026" as "Kirjasto 2026 copy"').wait_for()
    assert "Kirjasto 2026 copy" in listed(app)
    # the sort is kept in this browser
    page.reload()
    page.wait_for_selector(".home-list[aria-label=EDAs]")
    assert page.locator(".home-cols [aria-sort=descending] [data-sort=name]").count() == 1


def test_the_eda_menu_duplicates_and_deletes_the_open_eda(app, page):
    case_id = app.new_case("Vendas Lisboa")
    page.goto(f"{app.base}/#/c/{case_id}")
    page.wait_for_selector(".app-case")
    page.locator(".app-case").click()
    page.locator("[data-act=eda-duplicate]").click()
    page.wait_for_function(f"!location.hash.includes('{case_id}') && location.hash.startsWith('#/c/')")
    page.wait_for_function("document.querySelector('.app-case') && document.querySelector('.app-case').textContent.includes('Vendas Lisboa copy')")
    assert listed(app) == ["Vendas Lisboa", "Vendas Lisboa copy"]
    page.locator(".app-case").click()
    page.locator("[data-act=eda-delete]").click()
    page.wait_for_selector(".home-list[aria-label=EDAs]")
    page.locator(".ui-toast", has_text='Deleted "Vendas Lisboa copy"').wait_for()
    assert listed(app) == ["Vendas Lisboa"] and trashed(app) == ["Vendas Lisboa copy"]


def _shot(page, name):
    os.makedirs(SHOTS, exist_ok=True)
    page.screenshot(path=os.path.join(SHOTS, f"{name}.png"))


@pytest.mark.skipif(not SHOTS, reason="screenshots only when CRUD_SHOTS names a folder")
@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_screenshots_of_the_start_page(app, new_page, dark):
    made = make(app, NAMES + ["Lagerbestand Q3", "Encuesta clientes", "倉庫 在庫"])
    app.call("POST", "/api/cases/delete", {"ids": [made["Lagerbestand Q3"], made["倉庫 在庫"]]})
    page = new_page(dark=dark)
    home(page, app)
    page.locator(".home-deleted-head").click()
    page.wait_for_selector(".home-trash")
    tick(page, NAMES[0])
    tick(page, NAMES[2])
    page.locator(".home-trash li.home-row:not(.home-cols) .home-check input").first.click()
    _shot(page, f"home-bulk-1440-{'dark' if dark else 'light'}")
    page.locator(".home-tools .crud-bar [data-act=delete]").click()
    page.locator("dialog.crud-confirm h2").wait_for()
    page.wait_for_timeout(400)  # the dialog fades in
    _shot(page, f"home-confirm-1440-{'dark' if dark else 'light'}")


# ---------------------------------------------------------------- inside an EDA: the list of tables, the graph

BOOKS = "nimi,sivut,laji\nKalevala,389,runo\nSinuhe,778,romaani\nKevät,96,runo\nSeitsemän veljestä,432,romaani\n"
LOANS = "nimi,lainaaja\nKalevala,Aino\nSinuhe,Eero\nKalevala,Liisa\n"
HARVEST = "quinta,kg\nVale Fundo,1200\nMonte Alto,860\n"


def library(app):
    from tests.verification.ui.test_map import upload

    case_id = app.new_case("Kirjasto")
    upload(app, case_id, {"kirjat.csv": BOOKS, "lainat.csv": LOANS, "colheita.csv": HARVEST})
    nodes = app.get(case_id, "/state?wait=1")["recipe"]["nodes"]
    ids = {node["name"]: nid for nid, node in nodes.items()}
    joined = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "join", "inputs": [ids["lainat"], ids["kirjat"]], "name": "lainat_kirjat",
                                                              "params": {"on": [{"left": "nimi", "right": "nimi"}], "how": "inner"}})["id"]
    ids["lainat_kirjat"] = joined
    return case_id, ids


def tables_of(app, case_id) -> list[str]:
    return sorted(node["name"] for node in app.get(case_id, "/state")["recipe"]["nodes"].values())


def undo_label(app, case_id) -> str:
    return app.get(case_id, "/state")["history"]["undo_label"]


def list_row(page, name):
    return page.locator("li.dv-list-row").filter(has=page.locator(".dv-list-name", has_text=re.compile(f"^{re.escape(name)}$")))


def test_tables_are_ticked_duplicated_and_deleted_together_as_one_undo_step(app, page):
    case_id, ids = library(app)
    page.goto(f"{app.base}/#/c/{case_id}/t/{ids['colheita']}")
    page.wait_for_selector(".dv-list .dv-list-item")
    assert page.locator(".dv-tables-top .crud-bar").count() == 0
    list_row(page, "kirjat").hover()
    assert list_row(page, "kirjat").locator(".dv-list-tick").is_visible()
    list_row(page, "kirjat").locator(".dv-list-tick input").click()
    list_row(page, "lainat").locator(".dv-list-item").click(modifiers=[MOD])  # a Cmd/Ctrl+click ticks, it does not open
    assert page.evaluate("location.hash").endswith(ids["colheita"])
    bar = page.locator(".dv-tables-top .crud-bar")
    assert bar.locator(".crud-count").inner_text() == "2 selected"
    assert page.locator(".dv-list.is-ticking").count() == 1 and page.locator("li.dv-list-row.is-picked").count() == 2
    bar.locator("[data-act=duplicate]").click()
    list_row(page, "kirjat_copy").wait_for()
    assert tables_of(app, case_id) == sorted(["kirjat", "lainat", "colheita", "lainat_kirjat", "kirjat_copy", "lainat_copy"])
    assert undo_label(app, case_id) == "Duplicated 2 tables"
    assert page.locator(".dv-tables-top .crud-bar").count() == 0
    assert page.locator(".dv-list-item.is-selected .dv-list-name").inner_text() == "kirjat_copy"  # the first copy is opened
    list_row(page, "colheita").locator(".dv-list-item").click()  # a table Undo keeps, so no read is left asking for a copy
    page.wait_for_function(f"location.hash.endsWith('{ids['colheita']}')")
    page.keyboard.press(f"{MOD}+z")
    list_row(page, "kirjat_copy").wait_for(state="detached")
    assert tables_of(app, case_id) == sorted(["kirjat", "lainat", "colheita", "lainat_kirjat"])

    # the join is built from both: deleting them asks, naming the three tables that go
    list_row(page, "kirjat").locator(".dv-list-item").click(modifiers=[MOD])
    list_row(page, "lainat").locator(".dv-list-item").click(modifiers=[MOD])
    page.locator(".dv-tables-top .crud-bar [data-act=delete]").click()
    dialog = page.locator("dialog.crud-confirm")
    dialog.locator("h2").wait_for()
    assert dialog.locator("h2").inner_text() == "Delete 3 tables"
    assert sorted(dialog.locator(".crud-name").all_inner_texts()) == ["kirjat", "lainat", "lainat_kirjat"]
    dialog.locator("[data-act=confirm]").click()
    list_row(page, "kirjat").wait_for(state="detached")
    assert tables_of(app, case_id) == ["colheita"]
    assert undo_label(app, case_id) == "Deleted 2 tables and 1 table built from them"
    page.locator(".app-undo").click()
    list_row(page, "lainat_kirjat").wait_for()
    assert tables_of(app, case_id) == sorted(["kirjat", "lainat", "colheita", "lainat_kirjat"])


def test_the_keys_of_the_list_of_tables(app, page):
    case_id, ids = library(app)
    page.goto(f"{app.base}/#/c/{case_id}/t/{ids['kirjat']}")
    page.wait_for_selector(".dv-list .dv-list-item")
    list_row(page, "colheita").locator(".dv-list-item").focus()
    page.keyboard.press(f"{MOD}+a")
    assert page.locator(".dv-tables-top .crud-count").inner_text() == "4 selected"
    assert page.locator(".dv-tables-top .crud-all input").evaluate("el => el.checked")
    page.keyboard.press("Escape")
    assert page.locator(".dv-tables-top .crud-bar").count() == 0
    # nothing ticked: the keys act on the table the keyboard is on; a table nothing is built from goes without a question
    list_row(page, "colheita").locator(".dv-list-item").focus()
    page.keyboard.press(f"{MOD}+d")
    list_row(page, "colheita_copy").wait_for()
    list_row(page, "colheita_copy").locator(".dv-list-item").focus()
    page.keyboard.press("Delete")
    list_row(page, "colheita_copy").wait_for(state="detached")
    assert page.locator("dialog.crud-confirm[open]").count() == 0
    assert "colheita_copy" not in tables_of(app, case_id)


def flow_nodes(page):
    return page.locator(".dv-graph li.pb[data-id]:not([data-id=start])")


def test_nodes_of_the_graph_are_picked_duplicated_and_deleted_together(app, page):
    from tests.verification.ui.test_map import add_step

    case_id, ids = library(app)
    table = ids["kirjat"]
    path = f"/api/cases/{case_id}/nodes/{table}"
    before = len(app.get(case_id, "/state")["recipe"]["nodes"][table]["steps"])
    add_step(app, case_id, table, "filter", {"where": {"col": "laji", "op": "=", "value": "runo"}})
    add_step(app, case_id, table, "sort", {"by": [{"col": "nimi", "dir": "asc"}]})
    add_step(app, case_id, table, "view", {"type": "text", "title": "", "spec": {"text": "huom"}, "height": None})
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".dv-graph li.pb[data-op=sort]")
    steps = lambda: app.get(case_id, "/state")["recipe"]["nodes"][table]["steps"]  # noqa: E731
    count = before + 3

    page.locator(".dv-graph li.pb[data-op=filter]").click()
    page.locator(".dv-graph li.pb[data-op=sort]").click(modifiers=[MOD])
    bar = page.locator(".crud-graph-bar")
    bar.wait_for()
    assert bar.locator(".crud-count").inner_text() == "2 selected"
    bar.locator("[data-act=duplicate]").click()
    page.wait_for_function(f"document.querySelectorAll('.dv-graph li.pb[data-op=sort]').length === 2")
    assert [step["op"] for step in steps()][before:] == ["filter", "sort", "filter", "sort", "view"]
    assert undo_label(app, case_id) == "kirjat: Duplicated 2 steps"
    assert page.locator(".dv-graph li.pb.is-picked").count() == 2  # the copies are picked

    # Cmd/Ctrl+A picks every node; Delete removes all of them as one undo step
    page.locator(".dv-graph li.pb[data-op^=view]").click()
    page.keyboard.press(f"{MOD}+a")
    assert bar.locator(".crud-count").inner_text() == f"{count + 2} selected"
    page.keyboard.press("Delete")
    page.wait_for_selector(".dv-graph li.pb[data-op=filter]", state="detached")
    assert steps() == [] and undo_label(app, case_id) == f"kirjat: Removed {count + 2} steps"
    page.locator(".app-undo").click()
    page.wait_for_function(f"document.querySelectorAll('.dv-graph li.pb[data-op=sort]').length === 2")
    assert len(steps()) == count + 2

    # one node: Cmd/Ctrl+D copies it right after itself
    page.locator(".dv-graph li.pb[data-op^=view]").click()
    page.keyboard.press(f"{MOD}+d")
    page.wait_for_function("document.querySelectorAll('.dv-graph li.pb[data-op^=view]').length === 2")
    assert [step["op"] for step in steps()][-2:] == ["view", "view"]
    assert undo_label(app, case_id).startswith("kirjat: Duplicated the step - ")
    assert app.call("GET", f"{path}/rows")["total"] == sum(1 for line in BOOKS.splitlines()[1:] if line.endswith("runo"))


@pytest.mark.skipif(not SHOTS, reason="screenshots only when CRUD_SHOTS names a folder")
@pytest.mark.parametrize("width", [1440, 1100])
@pytest.mark.parametrize("dark", [False, True], ids=["light", "dark"])
def test_screenshots_inside_an_eda(app, new_page, dark, width):
    from tests.verification.ui.test_map import add_step

    case_id, ids = library(app)
    table = ids["kirjat"]
    add_step(app, case_id, table, "filter", {"where": {"col": "laji", "op": "=", "value": "runo"}})
    add_step(app, case_id, table, "sort", {"by": [{"col": "nimi", "dir": "asc"}]})
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".dv-graph li.pb[data-op=sort]")
    list_row(page, "lainat").locator(".dv-list-item").click(modifiers=[MOD])
    list_row(page, "colheita").locator(".dv-list-item").click(modifiers=[MOD])
    page.locator(".dv-graph li.pb[data-op=filter]").click()
    page.locator(".dv-graph li.pb[data-op=sort]").click(modifiers=[MOD])
    page.locator(".crud-graph-bar").wait_for()
    _shot(page, f"eda-bulk-{width}-{'dark' if dark else 'light'}")


def tools(page, which):
    page.locator("[data-act=tools]").click()
    page.locator(f".ui-menu-item[data-tool={which}]").click()


def test_values_and_saved_formulas_are_ticked_duplicated_renamed_and_deleted(app, page):
    case_id, ids = library(app)
    for name, value in (("vahintaan", 100), ("enintaan", 500), ("raja", 300)):
        app.call("PUT", f"/api/cases/{case_id}/values/{name}", {"kind": "number", "value": value})
    app.call("PUT", f"/api/cases/{case_id}/functions/tuplat", {"args": ["x"], "expr": "x * 2", "note": ""})
    app.call("PUT", f"/api/cases/{case_id}/functions/puolet", {"args": ["x"], "expr": "tuplat(x) / 4", "note": ""})
    page.goto(f"{app.base}/#/c/{case_id}/t/{ids['kirjat']}")
    page.wait_for_selector(".dv-graph")
    recipe = lambda: app.get(case_id, "/state")["recipe"]  # noqa: E731

    tools(page, "values")
    dialog = page.locator("dialog.nv[open]")
    dialog.locator(".nv-row").first.wait_for()
    dialog.locator('.nv-row[data-name="raja"] [data-act="value-duplicate"]').click()
    dialog.locator('.nv-row[data-name="raja_copy"]').wait_for()
    dialog.locator(".crud-tools .crud-all input").click()
    assert dialog.locator(".crud-tools .crud-count").inner_text() == "4 selected"
    if SHOTS:
        _shot(page, "values-ticked-1440-light")
    dialog.locator('.nv-row[data-name="raja"] .crud-tick input').click()
    dialog.locator(".crud-tools [data-act=duplicate]").click()
    dialog.locator('.nv-row[data-name="enintaan_copy"]').wait_for()
    assert sorted(recipe()["values"]) == sorted(["vahintaan", "enintaan", "raja", "raja_copy", "vahintaan_copy", "enintaan_copy", "raja_copy_copy"])
    assert app.get(case_id, "/state")["history"]["undo_label"] == "Duplicated 3 values"
    dialog.locator('.nv-row[data-name="raja_copy"] .crud-tick input').click()
    dialog.locator('.nv-row[data-name="raja_copy_copy"] .crud-tick input').click()
    dialog.locator('.nv-row[data-name="raja_copy_copy"] .crud-tick input').press("Delete")
    dialog.locator('.nv-row[data-name="raja_copy"]').wait_for(state="detached")
    assert "raja_copy_copy" not in recipe()["values"] and app.get(case_id, "/state")["history"]["undo_label"] == "Removed 2 values"
    page.keyboard.press("Escape")

    tools(page, "formulas")
    dialog = page.locator("dialog.sf[open]")
    dialog.locator('.sf-row[data-name="tuplat"]').wait_for()
    dialog.locator('.sf-row[data-name="tuplat"] [data-act="formula-edit"]').click()
    name = dialog.locator(".sf-form").get_by_label("Name", exact=True)
    name.fill("kaksinkertainen")
    dialog.locator('[data-act="formula-save"]').click()
    dialog.locator('.sf-row[data-name="kaksinkertainen"]').wait_for()
    assert recipe()["functions"]["puolet"]["expr"] == "kaksinkertainen(x) / 4"  # the call moved with the name
    dialog.locator('.sf-row[data-name="puolet"] [data-act="formula-duplicate"]').click()
    dialog.locator('.sf-row[data-name="puolet_copy"]').wait_for()
    dialog.locator('.sf-row[data-name="puolet"] .crud-tick input').click()
    dialog.locator('.sf-row[data-name="puolet_copy"] .crud-tick input').click()
    if SHOTS:
        _shot(page, "formulas-ticked-1440-light")
    dialog.locator(".crud-tools [data-act=delete]").click()
    dialog.locator('.sf-row[data-name="puolet_copy"]').wait_for(state="detached")
    assert list(recipe()["functions"]) == ["kaksinkertainen"]


def test_saved_steps_and_checks_are_renamed_and_duplicated(app, page):
    from tests.verification.ui.test_map import add_step

    case_id, ids = library(app)
    table = ids["kirjat"]
    sid = add_step(app, case_id, table, "filter", {"where": {"col": "laji", "op": "=", "value": "runo"}})
    app.call("POST", f"/api/cases/{case_id}/saved-steps", {"name": "vain runot", "node": table, "steps": [sid]})
    app.call("POST", f"/api/cases/{case_id}/nodes/{table}/user-checks", {"kind": "no_blanks", "cols": ["nimi"]})
    add_step(app, case_id, table, "view", {"type": "checks", "title": "", "spec": {}, "height": None})
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".dv-graph")
    recipe = lambda: app.get(case_id, "/state")["recipe"]  # noqa: E731

    tools(page, "apply-steps")
    dialog = page.locator("dialog.ss[open]")
    dialog.locator('[data-act="steps-duplicate"]').click()
    page.wait_for_function("() => { const s = document.querySelector('dialog.ss[open] select'); return !!s && s.options[s.selectedIndex].text === 'vain runot copy'; }")
    dialog.locator('[data-act="steps-rename"]').click()
    box = dialog.locator(".ss-pick input")
    box.fill("runot")
    box.press("Enter")
    page.wait_for_function("() => { const s = document.querySelector('dialog.ss[open] select'); return !!s && s.options[s.selectedIndex].text === 'runot'; }")
    assert list(recipe()["saved_steps"]) == ["vain runot", "runot"]
    page.keyboard.press("Escape")

    page.locator(".dv-graph li.pb[data-op^=view]").click()
    row = page.locator(".ck-row").first
    row.wait_for()
    row.locator('[data-act="check-duplicate"]').click()
    page.wait_for_function("document.querySelectorAll('.ck-row').length === 2")
    assert [check["kind"] for check in recipe()["nodes"][table]["checks"]] == ["no_blanks", "no_blanks"]
    assert app.get(case_id, "/state")["history"]["undo_label"].startswith("kirjat: Duplicated the check - ")
