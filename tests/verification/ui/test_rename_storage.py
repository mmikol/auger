"""The browser's kept choices after the rename (SPEC 43, js/storage-names.js): a browser that used the app under its
old name keeps its theme, its Flow layout and its filter chips' store; on the first load every crossdock.* key becomes
auger.* and the old keys are gone. A made-up table of our own (Icelandic weather)."""

from __future__ import annotations

OLD = {"crossdock.theme": "dark", "crossdock.data.layout.flow": "horizontal", "crossdock.data.dock": "code"}


def test_old_keys_move_once_and_their_choices_hold(app, new_page):
    case_id = app.new_case("Veður")
    state = app.call("POST", f"/api/cases/{case_id}/paste", {"text": "stöð\thiti\nReykjavík\t-3.5\nAkureyri\t-7.25\n", "name": "vedur"})
    table = next(iter(state["nodes"]))
    page = new_page(fresh=True)
    page.goto(f"{app.base}/")
    page.wait_for_selector(".home")
    page.evaluate("(old) => { for (const [k, v] of Object.entries(old)) localStorage.setItem(k, v); "
                  "sessionStorage.setItem('crossdock.preview.filters', '{}'); }", OLD)  # fmt: skip
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.reload()
    page.wait_for_selector('.dk-pane[data-tab="code"]:not([hidden]) .dk-code')  # the dock's Code tab, chosen under the old name
    kept = page.evaluate("() => [Object.keys(localStorage).sort(), Object.keys(sessionStorage).sort()]")
    assert not [key for key in kept[0] + kept[1] if key.startswith("crossdock.")], kept
    assert {"auger.theme", "auger.data.layout.flow", "auger.data.dock"} <= set(kept[0]) and "auger.preview.filters" in kept[1]
    assert page.evaluate("() => [localStorage.getItem('auger.theme'), localStorage.getItem('auger.data.layout.flow')]") == ["dark", "horizontal"]
    assert page.evaluate("() => document.documentElement.dataset.theme") == "dark"
    page.wait_for_selector('.fg[data-dir="right"]')  # Flow Horizontal, the choice kept under the old name
    page.reload()
    page.wait_for_selector('.dk-pane[data-tab="code"]:not([hidden]) .dk-code')
    assert page.evaluate("() => document.documentElement.dataset.theme") == "dark"
    page.wait_for_selector('.fg[data-dir="right"]')
    page.get_by_role("tab", name="Table", exact=True).first.click()
    page.wait_for_selector(".ag-row .ag-cell")
    assert page.evaluate("() => localStorage.getItem('auger.data.dock')") == "table"
