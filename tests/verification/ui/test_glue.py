"""The glue between the views and the server, in the real app: answers that are asked again, the server's own
words reaching the screen, and the Data view's wording of a "% of rows where" column and of a type change
that rounds. Answers the server would only give under rare conditions (another window's read replacing this
one, a damaged working copy, a full disk, a second running Auger) are put in its place for one address."""

from __future__ import annotations

import json
import re

import pytest

HELD = {"code": "bad_request", "message": "This case is open in another Auger that is running on this computer.",
        "hint": "Use that one, or stop it first: two at once would overwrite each other's work."}
DAMAGED = {"code": "damaged",
           "message": "The working copy of this case on the disk was damaged, so Auger threw it away. Nothing is lost.",
           "hint": "Do that again: the tables are built again from your files, which takes a moment."}
FULL = {"code": "disk", "message": "The disk is full, so nothing more can be saved.",
        "hint": "Free some space, then do that again. Nothing saved before is lost."}


@pytest.fixture
def case_id(app):
    return app.sample_case()


def answer_with(page, address: str, status: int, error: dict, times: int | None = None) -> list[str]:
    """Answer requests to an address with an error instead of the server (the first `times`, or all). Returns the calls seen."""
    seen: list[str] = []

    def handle(route):
        seen.append(route.request.method)
        if times is None or len(seen) <= times:
            route.fulfill(status=status, content_type="application/json", body=json.dumps({"error": error}))
        else:
            route.continue_()

    page.route(address, handle)
    return seen


ROWS_ARRIVED = "[...document.querySelectorAll('.ag-row .ag-cell')].some((cell) => cell.textContent.trim())"


def test_a_read_replaced_by_another_window_is_asked_again(app, page, case_id):
    seen = answer_with(page, "**/nodes/*/rows*", 499, {"code": "cancelled", "message": "", "hint": None}, times=1)
    page.goto(f"{app.base}/#/c/{case_id}/t/n2")
    page.wait_for_function(ROWS_ARRIVED)
    assert len(seen) >= 2
    assert page.locator(".ui-error").count() == 0


def test_two_windows_reading_at_once_both_end_up_with_their_rows(app, new_page, case_id):
    first = new_page()
    second = new_page(context=first.context)
    for _ in range(3):
        for window in (first, second):
            window.goto(f"{app.base}/#/c/{case_id}/t/n2", wait_until="commit")
        for window in (first, second):
            window.wait_for_function(ROWS_ARRIVED)
            assert window.locator(".ui-error").count() == 0
            window.goto("about:blank")


def test_a_damaged_working_copy_is_asked_for_again_and_the_case_opens(app, page, watch, case_id):
    watch.allow(r"http 503: GET .*/state")
    seen = answer_with(page, "**/api/cases/*/state*", 503, DAMAGED, times=1)
    page.goto(f"{app.base}/#/c/{case_id}")
    page.wait_for_selector(".ag-row .ag-cell")
    assert len(seen) >= 2
    assert page.locator(".ui-error").count() == 0


def test_a_case_held_by_another_auger_says_so_in_the_servers_words(app, page, watch, case_id):
    watch.allow(r"http 409: GET .*/state")
    answer_with(page, "**/api/cases/*/state*", 409, HELD)
    page.goto(f"{app.base}/#/c/{case_id}")
    box = page.locator(".ui-error")
    box.wait_for()
    shown = box.inner_text()
    assert "This EDA could not be opened." in shown
    assert HELD["message"] in shown and HELD["hint"] in shown
    assert "Code" not in shown and "bad_request" not in shown and box.locator("details").count() == 0


def test_a_full_disk_is_said_in_the_servers_words_where_the_rows_would_be(app, page, watch, case_id):
    watch.allow(r"http 507: POST .*/rows")
    answer_with(page, "**/nodes/*/rows*", 507, FULL)
    page.goto(f"{app.base}/#/c/{case_id}/t/n2")
    bar = page.locator(".cd-bar")
    bar.wait_for(state="visible")
    assert FULL["message"] in bar.inner_text()
    assert bar.get_by_role("button", name="Try again").is_visible()


def test_a_full_disk_on_a_change_is_said_in_the_servers_words(app, page, watch, case_id):
    watch.allow(r"http 507: POST .*/undo")
    watch.allow(r"pageerror: The disk is full")  # the shortcut does not wait for the undo; the toast is what the person reads
    page.goto(f"{app.base}/#/c/{case_id}/t/n2")
    page.wait_for_selector(".ag-row .ag-cell")
    answer_with(page, "**/api/cases/*/undo*", 507, FULL)
    page.evaluate("document.activeElement && document.activeElement.blur()")
    page.keyboard.press("ControlOrMeta+z")
    toast = page.locator(".ui-toast", has_text=FULL["message"])
    toast.wait_for()
    assert FULL["hint"] in toast.inner_text()


def test_the_column_tab_of_a_percent_column_reads_as_percentages(app, page, case_id):
    rev = app.get(case_id, "/state")["rev"]
    before = set(app.get(case_id, "/state")["recipe"]["nodes"])
    app.call("POST", f"/api/cases/{case_id}/nodes?rev={rev}", {
        "kind": "group", "inputs": ["n1"], "name": "by carrier",
        "params": {"by": [{"col": "carrier"}], "aggs": [
            {"name": "delivered", "kind": "share", "where": {"col": "status", "op": "=", "value": "Delivered"}, "format": "percent"}]}})
    state = app.get(case_id, "/state?wait=1")
    (made,) = set(state["recipe"]["nodes"]) - before
    page.goto(f"{app.base}/#/c/{case_id}/t/{made}")
    page.click('.dt-head [data-act="facts"]')  # the column facts beside the preview
    page.locator(".cd-head", has=page.locator(".cd-head-name", has_text="delivered")).click()
    page.wait_for_selector(".dp-value-text")
    percent = re.compile(r"^\d+\.\d%$")
    values = page.locator(".dp-value-text").all_inner_texts()
    assert len(values) == 8 and all(percent.match(text) for text in values), values
    axis = page.locator(".dp-hist-axis span").all_inner_texts()
    assert len(axis) == 2 and all(percent.match(text) for text in axis), axis
    bars = page.locator(".dp-hist-bar").evaluate_all("bars => bars.map((bar) => bar.getAttribute('aria-label'))")
    assert bars and all(re.match(r"^\d+\.\d% to \d+\.\d%: \d+ rows?$", label) for label in bars), bars[:3]
    stats = page.locator(".dp-stats").inner_text()
    assert re.search(r"Min\s+\d+\.\d%", stats) and re.search(r"Mean\s+\d+\.\d%", stats), stats


def test_a_type_change_from_decimal_to_whole_number_says_it_rounds(app, page, case_id):
    page.goto(f"{app.base}/#/c/{case_id}/t/n2")
    page.click('.dt-head [data-act="facts"]')
    page.locator(".cd-head", has=page.locator(".cd-head-name", has_text="cost_per_kg_usd")).click()
    page.locator(".dp-col-type select").select_option(label="Whole number")
    note = page.locator(".dp-preview-note", has_text="rounded")
    note.wait_for()
    assert note.inner_text() == "cost_per_kg_usd: rounded to whole numbers"
    # a change that does not round says nothing of the kind
    page.keyboard.press("Escape")
    page.locator(".cd-head", has=page.locator(".cd-head-name", has_text="std_transit_days")).click()
    page.locator(".dp-col-type select").select_option(label="Decimal")
    page.wait_for_selector(".dp-preview-head")
    page.wait_for_function("!document.querySelector('.dp-preview.is-stale')")
    assert page.locator(".dp-preview-note", has_text="rounded").count() == 0
