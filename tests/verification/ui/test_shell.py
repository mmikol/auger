"""The shell around the one workspace: the list of cases, the address of a case, the top bar (case menu,
undo / redo, theme, keys), the palette and the status line. No tabs, no clock, no notes."""

from __future__ import annotations

import re

import pytest


@pytest.fixture
def case_id(app):
    return app.sample_case()


def address(page) -> str:
    return page.evaluate("location.hash")


def open_case(page, app, case_id: str, tail: str = "") -> None:
    page.goto(f"{app.base}/#/c/{case_id}{tail}")
    page.wait_for_selector(".ag-row .ag-cell")


def fits_the_window(page) -> bool:
    return page.evaluate("document.documentElement.scrollWidth <= innerWidth && document.documentElement.scrollHeight <= innerHeight")


def test_from_the_list_of_cases_to_a_new_case_and_back(app, page):
    page.goto(app.base)
    page.wait_for_selector(".home-head")
    assert page.locator(".home-none").inner_text() == "No EDAs"
    # the gear opens Settings (agent settings, SPEC 44): an icon button, named by its label
    assert [b.inner_text() or b.get_attribute("aria-label") for b in page.locator(".home-head .ui-btn").all()] == ["Import", "New EDA", "Settings"]
    assert page.get_by_role("button", name=re.compile("practice|sample", re.I)).count() == 0  # the app ships no data
    assert page.locator(".app-undo, .app-redo, .app-case").count() == 0

    page.get_by_role("button", name="New EDA").click()
    page.wait_for_selector(".app-case")
    made = app.call("GET", "/api/cases")["cases"]
    assert len(made) == 1 and address(page) == f"#/c/{made[0]['id']}"
    assert page.locator(".app-case").inner_text() == made[0]["name"]
    # one workspace: nothing to switch between, no clock, no notes
    assert page.locator(".app-top nav, .app-top .ui-seg, .clock-chip").count() == 0
    assert page.locator(".app-top").get_by_role("button", name="Notes").count() == 0

    page.locator(".app-brand").click()
    page.wait_for_selector(".home-list")
    assert address(page) == "#/"
    row = page.locator(".home-row:not(.home-cols)")
    assert row.count() == 1
    assert [cell.strip() for cell in row.locator("a, span").all_inner_texts()][:3] == [made[0]["name"], "0", "0"]


def test_the_list_is_a_name_tables_rows_and_a_date_and_a_name_opens_the_case(app, page, case_id):
    page.goto(app.base)
    page.wait_for_selector(".home-list")
    assert page.locator(".home-cols").inner_text().split() == ["NAME", "TABLES", "ROWS", "CHANGED"]
    listed = app.call("GET", "/api/cases")["cases"][0]
    row = page.locator(".home-row:not(.home-cols)")
    assert row.locator(".home-num").all_inner_texts() == [str(listed["tables"]), f"{listed['rows']:,}"]
    assert listed["tables"] == 4 and listed["rows"] > 20000
    assert row.locator(".home-when").inner_text().strip()
    # a list and its buttons: no sentences on the page
    assert page.locator(".home p, .home-drop").count() == 0

    row.locator(".home-name").click()
    page.wait_for_selector(".ag-row .ag-cell")
    assert re.fullmatch(rf"#/c/{case_id}(/t/n\d+)?", address(page))

    page.go_back()
    page.wait_for_selector(".home-list")
    page.get_by_role("button", name="New EDA").click()
    page.wait_for_selector(".app-case")
    assert len(app.call("GET", "/api/cases")["cases"]) == 2


@pytest.mark.parametrize("old, new", [
    ("/data", r"(/t/n\d+)?"), ("/data/n2", "/t/n2"), ("/explore", r"(/t/n\d+)?"), ("/charts?table=n1&x=carrier", r"(/t/n\d+)?"),
    ("/deck", r"(/t/n\d+)?"), ("/deck/sl1", r"(/t/n\d+)?"), ("/present/1", r"(/t/n\d+)?"),
])
def test_an_address_of_an_earlier_version_opens_the_workspace(app, page, case_id, old, new):
    open_case(page, app, case_id, old)
    page.wait_for_function("!/(data|explore|charts|deck|present)/.test(location.hash)")
    assert re.fullmatch(rf"#/c/{case_id}{new}", address(page)), address(page)
    assert page.locator(".app-case").inner_text() == "Late deliveries (sample)"
    assert page.locator(".ui-error").count() == 0


def test_undo_and_redo_buttons(app, page, case_id):
    state = app.get(case_id, "/state")
    app.call("POST", f"/api/cases/{case_id}/nodes?rev={state['rev']}", {
        "kind": "group", "inputs": ["n1"], "name": "by carrier",
        "params": {"by": [{"col": "carrier"}], "aggs": [
            {"name": "delivered", "kind": "share", "where": {"col": "status", "op": "=", "value": "Delivered"}, "format": "percent"}]}})
    tables = lambda: sorted(node["name"] for node in app.get(case_id, "/state?wait=1")["recipe"]["nodes"].values())  # noqa: E731
    assert "by carrier" in tables()

    open_case(page, app, case_id)
    undo, redo = page.locator(".app-undo"), page.locator(".app-redo")
    assert undo.is_enabled() and redo.is_disabled()
    assert undo.get_attribute("aria-label").startswith("Undo: ")
    undo.click()
    page.locator(".ui-toast", has_text="Undone").wait_for()
    assert "by carrier" not in tables()
    assert redo.is_enabled() and redo.get_attribute("aria-label").startswith("Redo: ")
    redo.click()
    page.locator(".ui-toast", has_text="Redone").wait_for()
    assert "by carrier" in tables()
    assert undo.is_enabled() and redo.is_disabled()


def test_the_theme_button_switches_and_the_choice_is_kept(app, page, case_id):
    open_case(page, app, case_id)
    ground = "getComputedStyle(document.body).backgroundColor"
    light = page.evaluate(ground)
    page.get_by_role("button", name="Dark theme").click()
    page.wait_for_function("document.documentElement.dataset.theme === 'dark'")
    assert page.evaluate(ground) != light
    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    assert page.evaluate("document.documentElement.dataset.theme") == "dark"
    page.get_by_role("button", name="Light theme").click()
    page.wait_for_function("!document.documentElement.dataset.theme")
    assert page.evaluate(ground) == light and page.get_by_role("button", name="Dark theme").count() == 1


def test_the_palette_does_what_the_workspace_can_do(app, page, case_id):
    open_case(page, app, case_id)
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.keyboard.press("ControlOrMeta+k")
    field = page.locator("dialog.palette input")
    field.wait_for()
    titles = lambda: page.locator(".palette-title").all_inner_texts()  # noqa: E731
    for gone in ("deck", "notes", "explore", "present", "clock"):
        field.fill(gone)
        page.wait_for_timeout(50)
        assert not [title for title in titles() if gone in title.lower()], (gone, titles())

    field.fill("carriers")
    page.wait_for_function("[...document.querySelectorAll('.palette-title')].some((el) => el.textContent === 'carriers')")
    assert titles().count("carriers") == 1
    page.locator(".palette-row", has=page.locator(".palette-title", has_text=re.compile("^carriers$"))).click()
    carriers = next(node["id"] for node in app.get(case_id, "/state")["recipe"]["nodes"].values() if node["name"] == "carriers")
    page.wait_for_function("hash => location.hash === hash", arg=f"#/c/{case_id}/t/{carriers}")
    assert page.locator("dialog.palette[open]").count() == 0

    page.keyboard.press("ControlOrMeta+k")
    field.fill("dark")
    page.wait_for_function("document.querySelector('.palette-title')?.textContent === 'Dark theme'")
    page.keyboard.press("Enter")
    page.wait_for_function("document.documentElement.dataset.theme === 'dark'")

    page.keyboard.press("ControlOrMeta+k")
    field.fill("edas")
    page.wait_for_function("document.querySelector('.palette-title')?.textContent === 'EDAs'")
    page.keyboard.press("Enter")
    page.wait_for_selector(".home-list")
    assert address(page) == "#/"


def test_a_reload_keeps_the_case_and_its_table_and_the_status_line_says_when_it_was_saved(app, page, case_id):
    open_case(page, app, case_id, "/t/n2")
    assert address(page) == f"#/c/{case_id}/t/n2"
    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    assert address(page) == f"#/c/{case_id}/t/n2"
    assert page.locator(".app-case").inner_text() == "Late deliveries (sample)"
    assert page.title() == "Late deliveries (sample) - Auger"
    assert re.fullmatch(r"Saved \S.*", page.locator(".app-status").inner_text().strip())
    assert page.locator(".app-status-line").inner_text() == ""


def test_the_case_menu_renames_exports_and_goes_back(app, page, case_id):
    open_case(page, app, case_id)
    page.locator(".app-case").click()
    assert page.get_by_role("menuitem").all_inner_texts() == ["Rename", "Duplicate", "Export as zip", "EDAs", "Delete"]  # agent crud: Duplicate, Delete
    page.get_by_role("menuitem", name="Rename").click()
    field = page.locator(".app-case-edit input")
    field.fill("Carrier review")
    field.press("Enter")
    page.wait_for_function("document.querySelector('.app-case')?.innerText === 'Carrier review'")
    assert app.get(case_id, "/state")["case"]["name"] == "Carrier review"

    page.locator(".app-case").click()
    with page.expect_download() as saved:
        page.get_by_role("menuitem", name="Export as zip").click()
    assert saved.value.suggested_filename.endswith(".zip")

    page.locator(".app-case").click()
    page.get_by_role("menuitem", name="EDAs").click()
    page.wait_for_selector(".home-list")
    assert address(page) == "#/" and page.locator(".home-name").inner_text() == "Carrier review"


def test_the_question_mark_lists_keys_and_nothing_else(app, page, case_id):
    open_case(page, app, case_id)
    page.get_by_role("button", name="Keys").click()
    sheet = page.locator("dialog.ui-dialog[open]")
    sheet.wait_for()
    assert sheet.locator("h2").inner_text() == "Keys"
    rows = sheet.locator(".keys-row")
    assert rows.count() >= 4 and rows.locator(".ui-kbd").count() == rows.count()
    labels = rows.locator("span:not(.ui-kbd)").all_inner_texts()
    assert {"Undo", "Redo", "Search actions", "Keys"} <= set(labels)
    assert not {"Notes", "Data", "Charts", "Deck"} & set(labels)
    assert sheet.locator("p").count() == 0
    page.keyboard.press("Escape")
    sheet.wait_for(state="detached")


@pytest.mark.parametrize("width, height, dark", [(1100, 700, False), (1100, 700, True), (1440, 900, False), (1440, 900, True)],
                         ids=["1100-light", "1100-dark", "1440-light", "1440-dark"])
def test_the_frame_fits_the_window(app, new_page, case_id, width, height, dark):
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": height})
    open_case(page, app, case_id)
    assert fits_the_window(page)
    top, status, view = (page.locator(css).bounding_box() for css in (".app-top", ".app-status", ".app-view"))
    assert top["y"] == 0 and top["width"] == width and status["y"] + status["height"] == height
    assert view["y"] == top["height"] and view["y"] + view["height"] == status["y"] and view["width"] == width
    inside = page.evaluate("""() => [...document.querySelectorAll('.app-top > *, .app-top-group > *')].every((el) => {
        const box = el.getBoundingClientRect();
        return box.left >= 0 && box.right <= innerWidth && box.top >= 0 && box.bottom <= document.querySelector('.app-top').offsetHeight;
    })""")
    assert inside
    ground = sum(int(part) for part in re.findall(r"\d+", page.evaluate("getComputedStyle(document.body).backgroundColor"))[:3])
    assert ground < 150 if dark else ground > 600
    page.goto(f"{app.base}/#/")
    page.wait_for_selector(".home-list")
    assert fits_the_window(page)
    name = page.locator(".home-name").bounding_box()
    assert name["x"] >= 0 and name["x"] + name["width"] <= width
