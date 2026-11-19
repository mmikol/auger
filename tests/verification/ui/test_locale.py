"""The page reads what a person types the way their browser's language writes numbers (H36, H37, H40, H45).

A made-up table of its own (a Swedish shop's orders: town, amount, time, year; nothing of the practice EDA), uploaded
through the API; each test runs in a browser context of one locale (Playwright's `locale` option sets
navigator.language) and checks what the SERVER received in the step it saved. Expected values are written out by hand.

Screenshots of the forms (1440 wide, light and dark) are written when LOCALE_SHOTS names a folder.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
import uuid
from pathlib import Path

import pytest

from .steps import add, apply, form, open_case, pick_column, steps_of, until

TOWNS = [f"Ort {i:03d}" for i in range(1, 261)] + ["Malmö, centrum"]


def _orders_csv() -> bytes:
    """261 towns (the first 200 three times each, so "Ort 250" is outside the 200 most common), amounts with a
    decimal point, a time with seconds, a year."""
    lines = ["Ort,Belopp,Tid,År"]
    n = 0
    for i, town in enumerate(TOWNS):
        for _ in range(3 if i < 200 else 1):
            n += 1
            amount = [0.5, 2.5, 2.75, 1234.5, 1500.25][n % 5]
            lines.append(f'"{town}",{amount},2026-03-09 {n % 24:02d}:{n % 60:02d}:{(n * 7) % 60:02d},{2019 + n % 8}')
    return ("\n".join(lines) + "\n").encode()


def _upload(base: str, name: str, content: bytes) -> tuple[str, str]:
    """A new EDA holding one uploaded table: (case id, table id)."""
    headers = {"X-Auger": "1"}

    def call(method: str, path: str, body: bytes | None, kind: str | None) -> dict:
        request = urllib.request.Request(base + path, data=body, method=method, headers={**headers, **({"Content-Type": kind} if kind else {})})
        with urllib.request.urlopen(request, timeout=60) as answer:
            return json.loads(answer.read() or b"{}")

    case_id = call("POST", "/api/cases", json.dumps({"name": "Ordrar"}).encode(), "application/json")["case"]["id"]
    boundary = "----locale" + uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
            "Content-Type: text/csv\r\n\r\n").encode() + content + f"\r\n--{boundary}--\r\n".encode()
    added = call("POST", f"/api/cases/{case_id}/files", body, f"multipart/form-data; boundary={boundary}")
    assert not added.get("failed"), added
    nodes = call("GET", f"/api/cases/{case_id}/state?wait=1", None, None)["recipe"]["nodes"]
    return case_id, next(iter(nodes))


@pytest.fixture
def orders(app):
    return _upload(app.base, "ordrar.csv", _orders_csv())


def _page_in(browser, new_page, locale: str, dark: bool = False):
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale=locale, color_scheme="dark" if dark else "light",
                                  accept_downloads=True)
    return context, new_page(context=context)


def _shot(page, name: str) -> None:
    folder = os.environ.get("LOCALE_SHOTS")
    if folder:
        Path(folder).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(folder) / f"{name}.png"))


def _found(where, key: str, want_col: str):
    """The condition on `want_col` inside a saved filter (any nesting)."""
    if isinstance(where, dict):
        if where.get("col") == want_col:
            return where
        for part in where.get("all", []) + where.get("any", []):
            hit = _found(part, key, want_col)
            if hit:
                return hit
    return None


@pytest.mark.parametrize("locale", ["de-DE", "en-US", "fr-FR"])
def test_numbers_typed_in_a_number_field_reach_the_server_as_meant(app, browser, new_page, orders, locale):
    case_id, table = orders
    context, page = _page_in(browser, new_page, locale)
    try:
        assert page.evaluate("navigator.language") == locale
        open_case(page, app, case_id, table)
        before = len(steps_of(app, case_id, table))
        add(page, "Clip")
        scope = ".pb-draft"
        form(page, "Clip")
        pick_column(page, scope, "Columns", "Belopp")
        page.fill(f'{scope} input[aria-label="Lower"]', "2,5")
        page.fill(f'{scope} input[aria-label="Upper"]', "1.234,5")
        page.press(f'{scope} input[aria-label="Upper"]', "Tab")
        # the boxes keep what was typed, read the locale's way (no group marks added, nothing turned into 25)
        assert page.input_value(f'{scope} input[aria-label="Lower"]') in ("2,5", "2.5")
        _shot(page, f"clip-{locale}-light")
        apply(page)
        saved = until(lambda: (now := steps_of(app, case_id, table)) and len(now) == before + 1 and now[-1])
        assert saved["op"] == "clip" and saved["params"]["low"] == 2.5 and saved["params"]["high"] == 1234.5, saved
    finally:
        context.close()


@pytest.mark.parametrize("locale", ["de-DE", "en-US"])
def test_a_filter_on_an_amount_reads_2_comma_5_as_two_and_a_half(app, browser, new_page, orders, locale):
    case_id, table = orders
    context, page = _page_in(browser, new_page, locale)
    try:
        open_case(page, app, case_id, table)
        for typed, meant in (("2,5", 2.5), ("1.234,5", 1234.5)):
            before = len(steps_of(app, case_id, table))
            add(page, "Filter")
            scope = ".pb-draft"
            form(page, "Filter")
            pick_column(page, scope, "Condition 1: column", "Belopp")
            page.select_option(f'{scope} select[aria-label="Condition 1: how to compare"]', label=">")
            page.fill(f'{scope} input[aria-label="Condition 1: value"]', typed)
            apply(page)
            saved = until(lambda: (now := steps_of(app, case_id, table)) and len(now) == before + 1 and now[-1])
            assert _found(saved["params"]["where"], "value", "Belopp") == {"col": "Belopp", "op": ">", "value": meant}, saved
    finally:
        context.close()


def test_a_number_that_reads_two_ways_is_refused_with_both_readings(app, browser, new_page, orders):
    case_id, table = orders
    context, page = _page_in(browser, new_page, "fr-FR")
    try:
        open_case(page, app, case_id, table)
        before = len(steps_of(app, case_id, table))
        add(page, "Filter")
        scope = ".pb-draft"
        form(page, "Filter")
        pick_column(page, scope, "Condition 1: column", "Belopp")
        page.select_option(f'{scope} select[aria-label="Condition 1: how to compare"]', label=">")
        page.fill(f'{scope} input[aria-label="Condition 1: value"]', "1.234")
        note = page.locator(f"{scope} .ui-input-note")
        note.wait_for()
        assert note.inner_text() == "Ambiguous: 1234 or 1,234"
        _shot(page, "filter-ambiguous-fr-FR-light")
        page.locator(".pb-draft .dp-form").get_by_role("button", name=re.compile("^Apply")).click()
        assert page.locator(".pb-draft .ui-error .ui-error-title").inner_text() == "Required: Where"   # the condition is not filled in
        assert len(steps_of(app, case_id, table)) == before   # nothing was guessed and saved
        # typed the French way it goes through: 1 234,5 (narrow no-break space) and 1,234
        page.fill(f'{scope} input[aria-label="Condition 1: value"]', "1 234,5")
        apply(page)
        saved = until(lambda: (now := steps_of(app, case_id, table)) and len(now) == before + 1 and now[-1])
        assert _found(saved["params"]["where"], "value", "Belopp")["value"] == 1234.5
    finally:
        context.close()


def test_is_one_of_searches_every_value_and_takes_a_typed_one(app, page, orders):
    case_id, table = orders
    open_case(page, app, case_id, table)
    before = len(steps_of(app, case_id, table))
    add(page, "Filter")
    scope = ".pb-draft"
    form(page, "Filter")
    pick_column(page, scope, "Condition 1: column", "Ort")
    page.select_option(f'{scope} select[aria-label="Condition 1: how to compare"]', label="In")
    box = page.locator(f'{scope} input[aria-label="Condition 1: values"]')
    # 261 values, the list starts with the 200 most common: "Ort 250" is only found by the server's search
    page.wait_for_selector(f"{scope} .lc-values-note")
    assert page.locator(f"{scope} .lc-values-note").inner_text() == "200 of 261"
    box.click()
    box.type("Ort 25")
    option = page.locator(".ui-option", has=page.locator(".ui-option-label", has_text=re.compile("^Ort 250$")))
    option.wait_for()
    _shot(page, "filter-is-one-of-search-en-US-light")
    box.press("Enter")   # the first value found, not the typed "Ort 25" (its "Add" row stays above it)
    # a value with a comma, found by the search; and one typed that is in no row, added as it is
    box.type("malmö")
    page.locator(".ui-option", has=page.locator(".ui-option-label", has_text=re.compile("^Malmö, centrum$"))).click()
    box.type('Nirgendwo "x"')
    page.wait_for_selector('.ui-option:has(.ui-option-hint:text-is("Add"))')
    box.press("Enter")
    _shot(page, "filter-is-one-of-en-US-light")
    apply(page)
    saved = until(lambda: (now := steps_of(app, case_id, table)) and len(now) == before + 1 and now[-1])
    assert _found(saved["params"]["where"], "value", "Ort") == {"col": "Ort", "op": "in", "value": ["Ort 250", "Malmö, centrum", 'Nirgendwo "x"']}


def test_a_date_time_condition_keeps_its_time(app, page, orders):
    case_id, table = orders
    open_case(page, app, case_id, table)
    before = len(steps_of(app, case_id, table))
    add(page, "Filter")
    scope = ".pb-draft"
    form(page, "Filter")
    pick_column(page, scope, "Condition 1: column", "Tid")
    page.select_option(f'{scope} select[aria-label="Condition 1: how to compare"]', label="≥")
    box = page.locator(f'{scope} input[aria-label="Condition 1: value"]')
    assert box.get_attribute("type") == "datetime-local"
    box.fill("2026-03-09T14:05:30")
    apply(page)
    saved = until(lambda: (now := steps_of(app, case_id, table)) and len(now) == before + 1 and now[-1])
    assert _found(saved["params"]["where"], "value", "Tid") == {"col": "Tid", "op": ">=", "value": "2026-03-09 14:05:30"}


@pytest.mark.skipif(not os.environ.get("LOCALE_SHOTS"), reason="screenshots only: set LOCALE_SHOTS to a folder")
@pytest.mark.parametrize("dark", [False, True])
def test_screenshots_of_the_changed_forms(app, browser, new_page, orders, dark):
    case_id, table = orders
    theme = "dark" if dark else "light"
    context, page = _page_in(browser, new_page, "de-DE", dark=dark)
    try:
        open_case(page, app, case_id, table)
        add(page, "Filter")
        scope = ".pb-draft"
        form(page, "Filter")
        pick_column(page, scope, "Condition 1: column", "Belopp")
        page.select_option(f'{scope} select[aria-label="Condition 1: how to compare"]', label=">")
        page.fill(f'{scope} input[aria-label="Condition 1: value"]', "1,2,3")
        page.press(f'{scope} input[aria-label="Condition 1: value"]', "Tab")
        _shot(page, f"filter-number-de-DE-{theme}")
        page.keyboard.press("Escape")
        add(page, "Filter")
        form(page, "Filter")
        pick_column(page, scope, "Condition 1: column", "Ort")
        page.select_option(f'{scope} select[aria-label="Condition 1: how to compare"]', label="In")
        box = page.locator(f'{scope} input[aria-label="Condition 1: values"]')
        box.click()
        box.type("Ort 25")
        page.locator(".ui-option-label", has_text=re.compile("^Ort 250$")).wait_for()
        _shot(page, f"filter-values-de-DE-{theme}")
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        add(page, "Cast type")
        form(page, "Cast type")
        pick_column(page, scope, "Column 1", "Belopp")
        page.select_option(f'{scope} select[aria-label="Type"]', label="Decimal")
        _shot(page, f"cast-type-de-DE-{theme}")
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        # a chart's number format: Currency (no "$"), the currency typed or the column's own
        add(page, "Chart")
        panel = "aside.fe .cp"
        page.wait_for_selector(f"{panel} .cp-wells")
        pick_column(page, panel, "X", "Ort")
        page.click(f'{panel} [data-act="options"]')
        page.wait_for_selector(".cp-options")
        page.select_option('.cp-options select[aria-label="Number format"]', label="Currency")
        page.fill('.cp-options input[aria-label="Currency"]', "EUR")
        page.wait_for_selector('aside.fe .cp[data-ready="true"]')
        _shot(page, f"chart-currency-de-DE-{theme}")
    finally:
        context.close()
