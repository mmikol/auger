"""The join type picker: a row of Venn buttons in the join form and in the join sheet, each type chosen once.

Two small made-up tables; every expected number is counted here by hand from the rows below.

    orders (6 rows)            customers (4 rows)
    id  cust  day              cust  name   since
    1   A     5                A     Ann    3
    2   A     1                B     Bob    2
    3   B     7                B     Bobby  6
    4   C     3                E     Eve    1
    5   D     9
    6   (blank) 2

On cust = cust: orders 1 and 2 find Ann (2 rows), order 3 finds Bob and Bobby (2 rows); orders 4, 5 and 6 find
nothing (a blank key matches nothing); Eve is found by nobody.
    inner 2 + 2 = 4      left 4 + 3 = 7      right 4 + 1 = 5      full outer 4 + 3 + 1 = 8
    left anti 3 (orders 4, 5, 6)             left semi 3 (orders 1, 2, 3)             cross 6 x 4 = 24
As-of on (cust = cust, day as-of since): the latest `since` not after `day` for the same cust:
    order 1 (A, 5) -> Ann (3); order 2 (A, 1) -> none; order 3 (B, 7) -> Bobby (6); the rest none: 2 matched of 6.

The form is opened through the page's own state module (openStepForm / openSheet), so the test does not depend on
where the graph puts its "+"; everything after that is clicks and keys.
"""

from __future__ import annotations

import csv
import io
import time
import urllib.request
import uuid
from pathlib import Path

import pytest

from app import setting_names  # AUGER_SHOTS (or its old name)

ORDERS = "id,cust,day\n1,A,5\n2,A,1\n3,B,7\n4,C,3\n5,D,9\n6,,2\n"
CUSTOMERS = "cust,name,since\nA,Ann,3\nB,Bob,2\nB,Bobby,6\nE,Eve,1\n"

# value of `how`, picture, formal name, rows on cust = cust
TYPES = [
    ("inner", "inner", "Inner join", 4),
    ("left", "left", "Left join", 7),
    ("right", "right", "Right join", 5),
    ("full", "full", "Full outer join", 8),
    ("left_only", "left_anti", "Left anti join", 3),
    ("left_match", "left_semi", "Left semi join", 3),
    ("cross", "cross", "Cross join", 24),
]
SHOTS = setting_names.get("SHOTS")   # a folder: the join form and the main screen are saved as pictures there


def until(check, timeout: float = 15.0, every: float = 0.05):
    end = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError("still not true after %.0f s" % timeout)
        time.sleep(every)


def upload(app, case_id: str, files: dict[str, str]) -> None:
    mark = uuid.uuid4().hex
    body = b""
    for name, text in files.items():
        body += (f'--{mark}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\nContent-Type: text/csv\r\n\r\n{text}\r\n').encode()
    body += f"--{mark}--\r\n".encode()
    request = urllib.request.Request(f"{app.base}/api/cases/{case_id}/files", data=body, method="POST",
                                     headers={"X-Auger": "1", "Content-Type": f"multipart/form-data; boundary={mark}"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        assert answer.status == 200


def nodes(app, case_id: str) -> dict:
    return app.get(case_id, "/state?wait=1")["recipe"]["nodes"]


def export(app, case_id: str, table: str) -> list[dict]:
    request = urllib.request.Request(f"{app.base}/api/cases/{case_id}/nodes/{table}/export?format=csv", headers={"X-Auger": "1"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return list(csv.DictReader(io.StringIO(answer.read().decode("utf-8-sig"))))


@pytest.fixture
def pair(app):
    case_id = app.new_case("Venn")
    upload(app, case_id, {"orders.csv": ORDERS, "customers.csv": CUSTOMERS})
    ids = {node["name"]: nid for nid, node in nodes(app, case_id).items()}
    assert set(ids) == {"orders", "customers"}
    return case_id, ids


def open_orders(page, app, case_id: str, ids: dict) -> None:
    page.goto(f"{app.base}/#/c/{case_id}/t/{ids['orders']}")
    page.wait_for_selector(".ag-row .ag-cell")


def state_call(page, call: str) -> None:
    page.evaluate(f"import('/js/views/data/state.js').then((m) => {{ m.{call}; }})")


def pick(page, scope, label: str, name: str) -> None:
    scope.locator(f'input[aria-label="{label}"]').click()
    page.keyboard.press("ControlOrMeta+a")
    page.keyboard.type(name)
    page.locator(".ui-option", has=page.locator(".ui-option-label", has_text=name)).first.click()


def fact(form, key: str) -> int | None:
    text = form.locator(f'.tf-fact[data-fact="{key}"] b').inner_text().replace(",", "").strip()
    return int(text) if text else None


def chosen(form, label: str) -> str:
    """The text of the option a dropdown shows."""
    return form.get_by_label(label, exact=True).evaluate("el => el.selectedOptions[0]?.textContent")


def counts(scope) -> dict[str, str]:
    return scope.locator(".vj-row .vj-btn").evaluate_all("els => Object.fromEntries(els.map((el) => [el.dataset.how, el.querySelector('.vj-count')?.textContent.trim() ?? null]))")


def join_form(page, table: str = "customers"):
    state_call(page, "openStepForm({ kind: 'join' })")
    form = page.locator('form.tf-form[data-kind="join"]')
    form.wait_for()
    other = form.get_by_label("Table", exact=True)
    if other.evaluate("el => el.selectedOptions[0]?.textContent") != table:   # the only other table is chosen already
        other.select_option(label=table)
    page.wait_for_function("document.querySelectorAll('.tf-pair').length >= 1")
    pick(page, form, "Key 1", "cust")
    pick(page, form, "Key 1 right", "cust")
    return form


def shot(page, name: str) -> None:
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def test_the_join_form_offers_seven_pictures_and_each_gives_its_rows(app, page, pair):
    case_id, ids = pair
    open_orders(page, app, case_id, ids)
    form = join_form(page)
    row = form.locator('.vj-row[role="radiogroup"]')

    # the row replaces the dropdown: seven radio buttons, each a picture with its formal name as accessible name and tooltip
    assert form.locator("select").evaluate_all("els => els.map((el) => el.getAttribute('aria-label'))").count("Join type") == 0
    buttons = row.locator('button.vj-btn[role="radio"]')
    assert buttons.evaluate_all("els => els.map((el) => [el.dataset.how, el.dataset.venn, el.getAttribute('aria-label'), el.dataset.tip])") == [
        [how, venn, name, name] for how, venn, name, _ in TYPES]
    assert buttons.evaluate_all("els => els.every((el) => el.querySelector('svg.vj-icon') && !el.querySelector('img'))")
    assert row.locator('[aria-checked="true"]').get_attribute("data-how") == "left"   # the form starts on a left join

    # each type chosen once: the form's row count, and the pressed picture
    for how, venn, name, rows in TYPES:
        row.get_by_role("radio", name=name, exact=True).click()
        assert row.locator('[aria-checked="true"]').evaluate_all("els => els.map((el) => el.dataset.how)") == [how]
        until(lambda: fact(form, "rows") == rows)
        assert form.locator(".vj-name").inner_text() == name
        assert form.locator(".tf-pair").count() == (0 if how == "cross" else 1)   # a cross join asks for no keys
        if how == "left":
            assert fact(form, "matched") == 3 and fact(form, "unmatched") == 3
    shot(page, "venn-form-cross")

    # under each picture the rows that type would give
    row.get_by_role("radio", name="Inner join", exact=True).click()
    until(lambda: fact(form, "rows") == 4)
    until(lambda: counts(form) == {how: str(rows) for how, _, _, rows in TYPES})

    # arrow keys walk the row
    row.get_by_role("radio", name="Inner join", exact=True).focus()
    page.keyboard.press("ArrowRight")
    assert row.locator('[aria-checked="true"]').get_attribute("data-how") == "left"
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")
    assert row.locator('[aria-checked="true"]').get_attribute("data-how") == "cross"

    # a left anti join, applied: the three orders that find no customer, with no column of customers
    row.get_by_role("radio", name="Left anti join", exact=True).click()
    until(lambda: fact(form, "rows") == 3)
    shot(page, "venn-form-anti")
    before = set(nodes(app, case_id))
    form.locator('button[type="submit"]').click()
    made = until(lambda: next(iter(set(nodes(app, case_id)) - before), None))
    node = nodes(app, case_id)[made]
    assert node["kind"] == "join" and node["params"]["how"] == "left_only" and node["params"]["on"] == [{"left": "cust", "right": "cust"}]
    got = export(app, case_id, made)
    assert [row_["id"] for row_ in got] == ["4", "5", "6"] and list(got[0]) == ["id", "cust", "day"]


def test_as_of_is_a_switch_on_the_last_key(app, page, pair):
    case_id, ids = pair
    open_orders(page, app, case_id, ids)
    form = join_form(page)
    form.get_by_role("button", name="Key", exact=True).click()
    pick(page, form, "Key 2", "day")
    pick(page, form, "Key 2 right", "since")
    switch = form.locator("button.vj-btn[data-asof]")
    assert switch.get_attribute("aria-label") == "As-of" and switch.get_attribute("aria-pressed") == "false"
    assert form.locator('.vj-row [role="radio"]').count() == 7   # as-of is not an eighth type
    assert chosen(form, "Key 2 operator") == "="

    switch.click()
    assert switch.get_attribute("aria-pressed") == "true"
    assert chosen(form, "Key 2 operator") == "As-of"
    assert chosen(form, "Key 1 operator") == "="
    until(lambda: fact(form, "rows") == 6 and fact(form, "matched") == 2)
    assert fact(form, "unmatched") == 4
    assert form.locator(".vj-name").inner_text() == "Left join · As-of"
    shot(page, "venn-form-asof")

    # off again: the key is compared by equality (no order has day = since of its customer)
    switch.click()
    assert switch.get_attribute("aria-pressed") == "false" and chosen(form, "Key 2 operator") == "="
    until(lambda: fact(form, "matched") == 0)

    # a type that cannot be as-of switches it off and greys the switch
    switch.click()
    form.get_by_role("radio", name="Left semi join", exact=True).click()
    assert switch.is_disabled() and chosen(form, "Key 2 operator") == "="
    form.get_by_role("radio", name="Inner join", exact=True).click()
    assert not switch.is_disabled() and switch.get_attribute("aria-pressed") == "false"

    # an inner as-of join, applied: orders 1 and 3 with Ann and Bobby
    switch.click()
    until(lambda: fact(form, "rows") == 2)
    before = set(nodes(app, case_id))
    form.locator('button[type="submit"]').click()
    made = until(lambda: next(iter(set(nodes(app, case_id)) - before), None))
    assert nodes(app, case_id)[made]["params"]["on"] == [{"left": "cust", "right": "cust"}, {"left": "day", "right": "since", "op": "nearest_before"}]
    got = export(app, case_id, made)
    assert [(row["id"], row["name"]) for row in got] == [("1", "Ann"), ("3", "Bobby")]


def test_the_join_sheet_has_the_same_row_with_the_rows_of_each_type(app, page, pair):
    case_id, ids = pair
    open_orders(page, app, case_id, ids)
    state_call(page, f"openSheet('join', {{ left: '{ids['orders']}', right: '{ids['customers']}', on: [{{ left: 'cust', right: 'cust' }}] }})")
    sheet = page.locator("dialog.ds-dialog")
    sheet.wait_for()
    row = sheet.locator('.vj-row[role="radiogroup"]')
    assert row.locator('[role="radio"]').evaluate_all("els => els.map((el) => el.getAttribute('aria-label'))") == [name for _, _, name, _ in TYPES]
    assert sheet.locator(".ds-card").count() == 0
    until(lambda: counts(sheet) == {how: str(rows) for how, _, _, rows in TYPES})
    for how, _, name, rows in TYPES:
        row.get_by_role("radio", name=name, exact=True).click()
        assert row.locator('[aria-checked="true"]').get_attribute("data-how") == how
        page.wait_for_function("(rows) => document.querySelector('dialog.ds-dialog .ds-result b')?.textContent.startsWith(`${rows} row`)", arg=rows)
    shot(page, "venn-sheet-cross")
    row.get_by_role("radio", name="Full outer join", exact=True).click()
    page.wait_for_function("document.querySelector('dialog.ds-dialog .ds-result b')?.textContent.startsWith('8 rows')")
    shot(page, "venn-sheet-full")
    before = set(nodes(app, case_id))
    sheet.get_by_role("button", name="Join", exact=True).click()
    sheet.wait_for(state="detached")
    made = until(lambda: next(iter(set(nodes(app, case_id)) - before), None))
    assert nodes(app, case_id)[made]["params"]["how"] == "full"
    assert len(export(app, case_id, made)) == 8


@pytest.mark.parametrize("width", [1440, 1100])
@pytest.mark.parametrize("dark", [False, True])
def test_the_picture_reads_in_both_themes_and_widths(app, new_page, pair, width, dark):
    """The picker in the form at 1440 and 1100, light and dark: the chosen picture is filled with the accent, the
    others with the quiet tone, and the row stays inside the form. Pictures are saved when AUGER_SHOTS is set."""
    case_id, ids = pair
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": 900})
    page.goto(f"{app.base}/#/")
    page.wait_for_selector(".home-list, .home-none")
    shot(page, f"home-{width}-{'dark' if dark else 'light'}")
    open_orders(page, app, case_id, ids)
    page.wait_for_function("[...document.querySelectorAll('.ag-row .ag-cell')].some((cell) => cell.textContent.trim() === 'A')")
    shot(page, f"main-{width}-{'dark' if dark else 'light'}")
    form = join_form(page)
    until(lambda: fact(form, "rows") == 7)
    seen = form.evaluate("""(form) => {
      const css = (el, name) => getComputedStyle(el)[name];
      const on = form.querySelector('.vj-btn[aria-checked="true"]'), off = form.querySelector('.vj-btn[aria-checked="false"]');
      const box = form.getBoundingClientRect(), row = form.querySelector('.vj').getBoundingClientRect();
      const accent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim();
      const probe = document.createElement('i'); probe.style.color = accent; document.body.append(probe);
      const accentRgb = getComputedStyle(probe).color; probe.remove();
      return { on: css(on.querySelector('.vj-fill'), 'fill'), off: css(off.querySelector('.vj-fill'), 'fill'), accent: accentRgb,
               inside: row.left >= box.left - 1 && row.right <= box.right + 1, icon: on.querySelector('svg').getBoundingClientRect().width };
    }""")
    assert seen["on"] == seen["accent"] and seen["off"] != seen["accent"], seen
    assert seen["inside"] and seen["icon"] == 34, seen
    assert seen["accent"] == ("rgb(13, 156, 168)" if dark else "rgb(6, 122, 132)")   # #0d9ca8 / #067a84
    shot(page, f"join-{width}-{'dark' if dark else 'light'}")
