"""Standardize units in the browser (SPEC 15.8): from the add menu and from a column's menu in Flow, the target picked
from the units found in the column, the unit map listing what the table cannot read, and the table below showing the
rows that leave the new node. A made-up lab sheet with German headers; every number is worked out here by hand."""

from __future__ import annotations

import re
import urllib.request
import uuid

from tests.verification.ui.conftest import App
from tests.verification.ui.steps import BOARD, apply, form, pick_column, shows, steps_of, until

LAB = (
    "Probe,Masse,Temperatur\n"
    "A1,12 kg,100 °C\n"
    "A2,26.4 lb,212 °F\n"
    "A3,500 g,32 F\n"
    "A4,16 oz,300 K\n"
    "A5,5 ton,20 C\n"
    "A6,abc,\n"
)
# as the grid prints them (at most 8 decimals; a blank cell says "blank"): 26.4 lb = 26.4 * 0.45359237 = 11.974838568 kg;
# 16 oz = 1 lb; "5 ton" is ambiguous and "abc" holds no number
KG = ["12", "11.97483857", "0.5", "0.45359237", "blank", "blank"]
CELSIUS = ["100", "100", "0", "26.85", "20", "blank"]  # 212 °F, 32 °F, 300 K - 273.15; an empty cell stays blank


def upload(app: App, case_id: str, name: str, text: str) -> None:
    mark = f"----units{uuid.uuid4().hex}"
    body = (f'--{mark}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\nContent-Type: text/csv\r\n\r\n').encode()
    body += text.encode() + f"\r\n--{mark}--\r\n".encode()
    request = urllib.request.Request(app.base + f"/api/cases/{case_id}/files", data=body, method="POST",
                                     headers={"X-Auger": "1", "Content-Type": f"multipart/form-data; boundary={mark}"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        assert answer.status == 200


def open_lab(page, app: App) -> tuple[str, str]:
    case_id = app.new_case("Lab")
    upload(app, case_id, "lab.csv", LAB)
    table = next(iter(app.get(case_id, "/state?wait=1")["recipe"]["nodes"]))
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".ag-row .ag-cell")
    page.wait_for_selector(".pp-end")
    return case_id, table


def bottom_column(page, index: int, count: int = 6) -> list[str]:
    """One column of the table docked below, top to bottom, once `count` rows are drawn."""
    rows = ".dv-preview .ag-center-cols-container .ag-row"
    page.wait_for_function("([sel, n]) => [...document.querySelectorAll(sel)].filter((r) => r.innerText.trim()).length === n", arg=[rows, count])
    return page.locator(rows).evaluate_all(
        "(els, i) => els.sort((a, b) => a.getBoundingClientRect().top - b.getBoundingClientRect().top)"
        ".map((r) => (r.querySelector(`[col-id=\"c${i}\"]`) || {}).innerText?.trim() ?? null)", index)


def becomes(page, index: int, expected: list[str]) -> None:
    """Wait until that column of the table below reads `expected` (the grid redraws after the node is selected)."""
    seen: list = []

    def check() -> bool:
        seen[:] = [plain(cell or "") for cell in bottom_column(page, index)]
        return seen == expected

    try:
        until(check, timeout=10)
    except AssertionError:
        raise AssertionError(f"the table below shows {seen}, not {expected}") from None


def plain(text: str) -> str:
    """A number as the grid prints it, without its group marks: "1,234.5" -> "1234.5"."""
    return text.replace(",", "").replace(" ", "").replace(" ", "")


def menu_of(page, name: str):
    head = page.locator(".dv-preview .ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile(f"^{name}$")))
    head.wait_for()
    head.click(button="right")
    menu = page.locator(f'.ui-menu[aria-label="Column {name}"]')
    menu.wait_for()
    return menu


def test_from_the_add_menu_the_target_is_picked_from_the_units_found(app, page):
    case_id, table = open_lab(page, app)
    page.click('.pp-add[data-at="end"]')
    box = page.locator(".dv-ops-body input")
    box.fill("uom")  # one of the step's other names
    page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
    assert page.locator(".dv-ops-item").first.inner_text().strip().startswith("Standardize units")
    box.press("Enter")
    scope = ".pb-draft"
    draft = form(page, "Standardize units")
    pick_column(page, scope, "Column", "Masse")
    # the target picker offers the units of the families found in the column, the ones found first
    page.click(f'{scope} input[aria-label="Target unit"]')
    options = page.locator(".ui-option .ui-option-label")
    until(lambda: options.count() > 3)
    shown = options.all_inner_texts()
    assert shown[:4] == ["kg · kilogram", "g · gram", "lb · pound", "oz · ounce"] or set(shown[:4]) == {"kg · kilogram", "g · gram", "lb · pound", "oz · ounce"}
    assert not any("°C" in text or "km" in text for text in shown)  # only the family found: mass
    page.keyboard.type("kg")
    page.locator(".ui-option", has=page.locator(".ui-option-label", has_text=re.compile("^kg · kilogram$"))).click()
    # the unit map lists what the table cannot decide ("ton") or read ("abc" holds no unit and no number: not listed)
    page.wait_for_selector(f'{scope} .dp-units-map .dp-map-row[data-token="ton"]')
    assert page.locator(f'{scope} .dp-units-map input[aria-label="ton becomes"]').get_attribute("placeholder") == "t / short ton / long ton"
    page.wait_for_function("() => /change/.test(document.querySelector('.dp-preview-head')?.textContent || '')")
    assert "2 cells in Masse become blank" in draft.inner_text()
    apply(page)
    made = until(lambda: (found := steps_of(app, case_id, table)) and found[-1]["op"] == "units" and found[-1])
    assert made["params"]["col"] == "Masse" and made["params"]["to"] == "kg"
    shows(page, "6 × 3")
    becomes(page, 1, KG)
    node = page.locator(f'{BOARD}[data-id="{made["id"]}"]')
    assert "Masse to kg" in node.inner_text()

    # mapping "ton" to the short ton fills the last number in: 5 * 2000 lb = 4,535.9237 kg
    page.locator(f'{BOARD}[data-id="{made["id"]}"] .pb-title').click()
    page.wait_for_selector(f'aside.fe[data-id="{made["id"]}"] .dp-units-map')
    page.locator(f'aside.fe[data-id="{made["id"]}"] input[aria-label="ton becomes"]').fill("short_ton")
    page.locator(f'aside.fe[data-id="{made["id"]}"] .dp-form').get_by_role("button", name=re.compile("^Save")).click()
    until(lambda: steps_of(app, case_id, table)[-1]["params"].get("map") == {"ton": "short_ton"})
    page.locator(f'{BOARD}[data-id="{made["id"]}"] .pb-title').click()
    becomes(page, 1, KG[:4] + ["4535.9237", "blank"])


def test_from_a_columns_menu_on_values_that_look_like_numbers_with_units(app, page):
    case_id, table = open_lab(page, app)
    menu = menu_of(page, "Probe")
    page.wait_for_timeout(400)  # the read behind the menu has answered by now: "A1" is no number with a unit
    assert "Standardize units" not in menu.inner_text()
    page.keyboard.press("Escape")
    menu = menu_of(page, "Temperatur")
    item = menu.get_by_role("menuitem", name="Standardize units")
    item.wait_for()
    item.click()
    draft = form(page, "Standardize units")
    # opened for the column, the target the unit most rows have (°C: "100 °C" and "20 C"; °F ties, °C comes first)
    assert draft.locator('input[aria-label="Column"]').input_value() == "Temperatur"
    assert draft.locator('input[aria-label="Target unit"]').input_value() == "°C · degree Celsius"
    page.wait_for_function("() => /change/.test(document.querySelector('.dp-preview-head')?.textContent || '')")
    apply(page)
    made = until(lambda: (found := steps_of(app, case_id, table)) and found[-1]["op"] == "units" and found[-1])
    assert made["params"] == {"col": "Temperatur", "to": "degC", "mode": "convert", "units_from": "cell", "decimal": "auto"}
    shows(page, "6 × 3")
    becomes(page, 2, CELSIUS)
