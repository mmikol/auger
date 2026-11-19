"""The tools around operations, used by clicking on the sample case (shipments): the function list of a
formula box, named values, saved formulas, the Checks and Note boards, copying boards to another table and
saved steps applied with other columns.

Every number on screen is checked against the sample files read here in plain Python (csv), never against the
same SQL: 542 shipments have no delivered date, 54 shipment ids are used twice, and so on."""

from __future__ import annotations

import csv
import re
from collections import Counter
from pathlib import Path

import pytest

from tests.verification.ui import code_box
from tests.verification.ui import steps as do
from tests.verification.ui.chips import save_as_step
from tests.verification.ui.conftest import FLOW_HORIZONTAL

ROOT = Path(__file__).resolve().parents[3]
SHOTS = ROOT / "test-results" / "tools"
MOD = "ControlOrMeta"


def read_csv(name: str) -> list[dict]:
    with open(ROOT / "tests" / "fixtures" / "late_deliveries" / name, newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


SHIPMENTS = read_csv("shipments.csv")
DAILY = [row for row in read_csv("dc_daily.csv") if row["date"]]     # the file ends with a TOTAL line, which the sample case drops


@pytest.fixture
def case_id(app):
    return app.sample_case()


def column(app, case_id: str, table: str, name: str, limit: int = 300, where: dict | None = None) -> list:
    got = app.call("POST", f"/api/cases/{case_id}/nodes/{table}/rows", {"offset": 0, "limit": limit, "filter": where})
    at = [col["name"] for col in got["columns"]].index(name) + 1
    return [row[at] for row in got["rows"]]


def row_count(app, case_id: str, table: str) -> int:
    return app.call("POST", f"/api/cases/{case_id}/nodes/{table}/rows", {"offset": 0, "limit": 0})["total"]


def own(app, case_id: str, table: str) -> list[dict]:
    """The steps the user added: the sample case starts every table with a few steps of its own (types, tidy text)."""
    return [step for step in do.steps_of(app, case_id, table) if not step.get("auto")]


def recipe(app, case_id: str) -> dict:
    return do.state(app, case_id)["recipe"]


def formula_box(form):
    return code_box.Box(form.locator('.ce[data-label="Expression"]'))   # a code editor (Monaco), one line


def selected_text(box) -> str:
    return box.selected_text()


def tool(page, name: str) -> None:
    """Pick an entry of the Tools menu of the path bar."""
    page.click('.dv-bar [data-act="tools"]')
    page.click(f'.ui-menu-item[data-tool="{name}"]')


def close_dialog(page) -> None:
    page.locator("dialog[open] .ui-dialog-close").click()
    page.wait_for_selector("dialog[open]", state="detached")


def starred(app, case_id: str) -> None:
    """The page marks the default table 300 ms after it opens; a short test waits for that save before the server goes."""
    do.until(lambda: isinstance(app.get(case_id, "/docs/ui").get("starred"), str))


def toast_says(page, text: str) -> None:
    page.wait_for_function("(text) => [...document.querySelectorAll('.ui-toast')].some((el) => el.textContent.includes(text))", arg=text)


# ---- the function list ----------------------------------------------------------------------------------------

def test_a_function_is_searched_and_lands_at_the_caret_with_its_argument_selected(page, app, case_id):
    table = do.open_case(page, app, case_id)
    do.add(page, "calculated column")
    form = do.form(page, "Computed column")
    form.locator('input[aria-label="New name"]').fill("loud")
    box = formula_box(form)
    box.fill(" || '!'")
    box.select(0, 0)

    form.locator('[data-act="functions"]').click()
    page.wait_for_selector(".fx-pop .fx-item")
    # Grouped, every row with one example, and no line of prose.
    groups = page.locator(".fx-pop .fx-group").evaluate_all("els => els.map((el) => el.dataset.group)")
    assert groups[:4] == ["Text", "Number", "Date and time", "Logic"], groups
    assert page.locator(".fx-pop .fx-item").count() >= 200
    assert page.locator(".fx-pop .fx-item .fx-example").count() == page.locator(".fx-pop .fx-item").count()
    assert page.locator(".fx-pop p").count() == 0

    search = page.locator(".fx-pop input")
    search.fill("upper")
    page.wait_for_function("document.querySelectorAll('.fx-pop .fx-group').length === 0 && document.querySelectorAll('.fx-pop .fx-item').length > 0")
    first = page.locator(".fx-pop .fx-item").first
    assert first.get_attribute("data-fn") == "upper" and first.locator(".fx-words").inner_text() == "Upper case"
    assert first.locator(".fx-example").inner_text() == "upper('hello')" and first.locator(".fx-result").inner_text() == "→ HELLO"
    search.press("Enter")

    # It went in where the caret was, the list is closed, and the argument is selected: the next click replaces it.
    page.wait_for_selector(".fx-pop .fx-item", state="detached")
    page.wait_for_function("document.activeElement?.getAttribute('aria-label') === 'Expression'")
    assert box.input_value() == "upper(text) || '!'"
    assert selected_text(box) == "text"
    form.locator(".dp-expr-col", has_text=re.compile("^carrier$")).click()
    assert box.input_value() == "upper(\"carrier\") || '!'"

    do.apply(page)
    step = do.steps_of(app, case_id, table)[-1]
    assert step["op"] == "formula" and step["params"]["expr"] == "upper(\"carrier\") || '!'"
    assert column(app, case_id, table, "loud") == [row["carrier"].upper() + "!" for row in SHIPMENTS[:300]]


def test_escape_in_the_function_list_closes_the_list_and_not_the_form(page, app, case_id):
    do.open_case(page, app, case_id)
    do.add(page, "calculated column")
    form = do.form(page, "Computed column")
    form.locator('[data-act="functions"]').click()
    search = page.locator(".fx-pop input")
    search.fill("zzzz")
    page.wait_for_selector(".fx-pop .dv-ops-none")
    search.press("Enter")          # nothing matches: Enter does nothing, and does not apply the form
    search.press("Escape")
    page.wait_for_selector(".fx-pop .fx-body", state="detached")
    assert form.is_visible() and page.locator(".pb-draft").count() == 1
    # Down walks into the list, Enter on a line takes it.
    form.locator('[data-act="functions"]').click()
    page.locator(".fx-pop input").press("ArrowDown")
    assert page.evaluate("document.activeElement.classList.contains('fx-item')")
    name = page.evaluate("document.activeElement.dataset.fn")
    page.keyboard.press("Enter")
    page.wait_for_selector(".fx-pop .fx-item", state="detached")
    assert formula_box(form).input_value().startswith(name + "(")
    starred(app, case_id)


# ---- named values ---------------------------------------------------------------------------------------------

def add_value(page, name: str, kind: str, text: str) -> None:
    page.fill('.nv-form input[aria-label="Name"]', name)
    page.select_option('.nv-form select[aria-label="Kind"]', label=kind)
    page.fill('.nv-form input[aria-label="Value"]', text)
    page.click('.nv-form [data-act="value-add"]')
    page.wait_for_selector(f'.nv-row[data-name="{name}"]')


def test_a_named_value_is_added_used_in_a_formula_a_filter_and_a_number_field_and_changed_in_one_place(page, app, case_id):
    table = do.open_case(page, app, case_id)
    # Before any value exists, the forms show no value button at all.
    do.add(page, "calculated column")
    form = do.form(page, "Computed column")
    assert form.locator('[data-act="values"]').count() == 0
    page.keyboard.press("Escape")
    page.wait_for_selector(".pb-draft", state="detached")

    tool(page, "values")
    page.wait_for_selector("dialog.nv[open]")
    add_value(page, "big", "Number", "40")
    add_value(page, "top", "Number", "5")
    assert recipe(app, case_id)["values"] == {"big": {"kind": "number", "value": 40}, "top": {"kind": "number", "value": 5}}
    close_dialog(page)

    # In a formula: the Values button puts {big} in at the caret.
    do.add(page, "calculated column")
    form = do.form(page, "Computed column")
    form.locator('input[aria-label="New name"]').fill("over")
    box = formula_box(form)
    box.fill("units - ")
    form.locator('.fx-bar [data-act="values"]').click()
    page.click('.ui-menu-item[data-value="big"]')
    page.wait_for_function("document.activeElement?.getAttribute('aria-label') === 'Expression'")
    assert box.input_value() == "units - {big}"
    do.apply(page)
    assert column(app, case_id, table, "over") == [int(row["units"]) - 40 for row in SHIPMENTS[:300]]

    # In a filter: the value of a condition is picked, and shows as a chip.
    do.add(page, "filter rows")
    form = do.form(page, "Filter")
    do.pick_column(page, ".pb-draft", "Condition 1: column", "units")
    form.locator('select[aria-label="Condition 1: how to compare"]').select_option(label="≥")
    form.locator('.dp-cond [data-act="values"]').click()
    page.click('.ui-menu-item[data-value="big"]')
    assert form.locator(".nv-chip").inner_text().strip() == "big"
    do.apply(page)
    step = do.steps_of(app, case_id, table)[-1]
    assert step["op"] == "filter" and step["params"]["where"] == {"col": "units", "op": ">=", "value": "{big}"}
    assert row_count(app, case_id, table) == sum(1 for row in SHIPMENTS if int(row["units"]) >= 40)

    # In a number field: Top / bottom rows takes {top} for its number of rows.
    do.add(page, "top / bottom rows")
    form = do.form(page, "Top N")
    do.pick_column(page, ".pb-draft", "Sort column 1", "units")
    form.locator('.nv-with [data-act="values"]').click()
    page.click('.ui-menu-item[data-value="top"]')
    assert form.locator(".nv-chip").inner_text().strip() == "top"
    do.apply(page)
    assert do.steps_of(app, case_id, table)[-1]["params"]["n"] == "{top}"
    assert row_count(app, case_id, table) == 5

    # One change in the Values dialog moves every table that uses it; a value in use cannot be deleted.
    tool(page, "values")
    row = page.locator('.nv-row[data-name="big"]')
    page.wait_for_function("document.querySelector('.nv-row[data-name=\"big\"] td.bd-num')?.textContent === '2'")
    assert row.locator('[data-act="value-delete"]').is_disabled()
    row.locator('[data-act="value-edit"]').click()
    page.fill('.nv-form input[aria-label="Value"]', "12")
    page.click('.nv-form [data-act="value-save"]')
    do.until(lambda: recipe(app, case_id)["values"]["big"]["value"] == 12)
    page.locator('.nv-row[data-name="top"] [data-act="value-edit"]').click()
    page.fill('.nv-form input[aria-label="Name"]', "first_n")
    page.fill('.nv-form input[aria-label="Value"]', "7")
    page.click('.nv-form [data-act="value-save"]')
    page.wait_for_selector('.nv-row[data-name="first_n"]')
    close_dialog(page)
    kept = sorted(int(row["units"]) for row in SHIPMENTS if int(row["units"]) >= 12)[:7]       # smallest first, the form's default
    listed = do.steps_of(app, case_id, table)
    assert listed[-1]["params"]["n"] == "{first_n}"            # the new name followed into the step
    assert sorted(column(app, case_id, table, "units")) == kept
    assert sorted(column(app, case_id, table, "over")) == [units - 12 for units in kept]


# ---- saved formulas -------------------------------------------------------------------------------------------

def test_a_saved_formula_is_added_found_in_the_function_list_changed_and_deleted(page, app, case_id, watch):
    watch.allow(r"http 400: DELETE .*/functions/per_unit")      # deleting it while a column uses it is refused, on purpose
    table = do.open_case(page, app, case_id)
    tool(page, "formulas")
    page.wait_for_selector("dialog.sf[open]")
    page.fill('.sf-form input[aria-label="Name"]', "per_unit")
    page.fill('.sf-form input[aria-label="Arguments"]', "cost, n")
    box = code_box.Box(page.locator('.sf-form .ce[data-label="Formula"]'))
    box.fill(" / n")
    box.select(0, 0)
    page.locator(".sf-form .dp-expr-col", has_text=re.compile("^cost$")).click()      # an argument, one click away
    assert box.input_value() == "cost / n"
    page.fill('.sf-form input[aria-label="Label"]', "Cost per unit")
    page.click('.sf-form [data-act="formula-add"]')
    page.wait_for_selector('.sf-row[data-name="per_unit"]')
    assert recipe(app, case_id)["functions"] == {"per_unit": {"args": ["cost", "n"], "expr": "cost / n", "note": "Cost per unit"}}
    close_dialog(page)

    do.add(page, "calculated column")
    form = do.form(page, "Computed column")
    form.locator('input[aria-label="New name"]').fill("each")
    form.locator('[data-act="functions"]').click()
    page.wait_for_selector('.fx-pop .fx-group[data-group="Saved"] .fx-item[data-fn="per_unit"]')
    page.locator(".fx-pop input").fill("cost per")
    page.wait_for_function("document.querySelectorAll('.fx-pop .fx-group').length === 0 && document.querySelectorAll('.fx-pop .fx-item').length > 0")
    assert page.locator(".fx-pop .fx-item").first.get_attribute("data-fn") == "per_unit"
    page.locator(".fx-pop input").press("Enter")
    box = formula_box(form)
    page.wait_for_function("document.activeElement?.getAttribute('aria-label') === 'Expression'")
    assert box.input_value() == "per_unit(cost, n)" and selected_text(box) == "cost"
    box.fill('per_unit("freight_cost", "units")')
    do.apply(page)
    got = column(app, case_id, table, "each", limit=100)
    want = [float(row["freight_cost"].replace("$", "").replace(",", "")) / int(row["units"]) for row in SHIPMENTS[:100]]
    assert got == pytest.approx(want, abs=1e-9)

    # Changing the formula changes the column; while a table uses it, it cannot be deleted.
    tool(page, "formulas")
    page.locator('.sf-row[data-name="per_unit"] [data-act="formula-edit"]').click()
    box = code_box.Box(page.locator('.sf-form .ce[data-label="Formula"]'))
    assert box.input_value() == "cost / n"
    box.fill("cost / n * 100")
    page.click('.sf-form [data-act="formula-save"]')
    do.until(lambda: recipe(app, case_id)["functions"]["per_unit"]["expr"] == "cost / n * 100")
    assert column(app, case_id, table, "each", limit=100) == pytest.approx([value * 100 for value in want], abs=1e-7)
    page.locator('.sf-row[data-name="per_unit"] [data-act="formula-delete"]').click()
    page.wait_for_selector("dialog.sf .ui-error")
    assert "per_unit" in recipe(app, case_id)["functions"]
    close_dialog(page)
    page.keyboard.press(do.UNDO)       # the change to the formula
    page.keyboard.press(do.UNDO)       # the column that uses it
    do.until(lambda: len(own(app, case_id, table)) == 0)
    tool(page, "formulas")
    page.locator('.sf-row[data-name="per_unit"] [data-act="formula-delete"]').click()
    page.wait_for_selector('.sf-row[data-name="per_unit"]', state="detached")
    assert not recipe(app, case_id).get("functions")


# ---- the Checks board -----------------------------------------------------------------------------------------

def check_lines(page, scope: str) -> dict[str, tuple[str, str]]:
    """{label: (status, the text at the end of the line)} of a Checks board."""
    page.wait_for_selector(f'{scope} .bd-checks[data-ready="true"]')
    found = page.locator(f"{scope} .ck-row").evaluate_all(
        "els => els.map((el) => [el.querySelector('.ck-label').textContent, el.dataset.status, el.querySelector('.ck-n').textContent])")
    return {label: (status, text) for label, status, text in found}


def test_checks_are_added_through_the_form_and_a_failing_line_is_kept_as_a_filter_board(page, app, case_id, watch):
    table = do.open_case(page, app, case_id)
    step_id, scope = do.add_view(page, app, case_id, table, "checks", "checks")
    # A new Checks board on a table without checks opens its form at once.
    form = page.locator(f"{scope} form.ck-form")
    form.wait_for()
    kinds = form.locator('select[aria-label="Check"] option').all_inner_texts()
    assert kinds == ["Primary key", "Unique", "Not null", "Accepted values", "Between", "Row count", "Row condition"]

    def add_check(kind: str, fill) -> None:
        if not page.locator(f"{scope} form.ck-form").count():
            page.click(f'{scope} [data-act="check-add"]')
        page.locator(f"{scope} form.ck-form").wait_for()
        before = len(recipe(app, case_id)["nodes"][table].get("checks") or [])
        page.select_option(f'{scope} form.ck-form select[aria-label="Check"]', label=kind)
        fill()
        page.click(f'{scope} form.ck-form [data-act="check-save"]')
        do.until(lambda: len(recipe(app, case_id)["nodes"][table].get("checks") or []) == before + 1)
        page.wait_for_selector(f"{scope} form.ck-form", state="detached")

    def pick_columns(*names: str) -> None:
        for name in names:
            do.pick_column(page, f"{scope} form.ck-form", "Columns", name)
        page.keyboard.press("Escape")

    add_check("Not null", lambda: pick_columns("delivered_date"))
    add_check("Primary key", lambda: pick_columns("shipment_id"))
    add_check("Not null", lambda: pick_columns("carrier", "units"))
    add_check("Row count", lambda: page.fill(f'{scope} form.ck-form input[aria-label="Min rows"]', "30000"))

    def one_of() -> None:
        do.pick_column(page, f"{scope} form.ck-form", "Column", "weight_uom")
        page.fill(f'{scope} form.ck-form input[aria-label="Values"]', "kg, lb")
    add_check("Accepted values", one_of)

    blank = sum(1 for row in SHIPMENTS if not row["delivered_date"].strip())
    seen = Counter(row["shipment_id"] for row in SHIPMENTS)
    repeated = sum(1 for row in SHIPMENTS if seen[row["shipment_id"]] > 1)
    assert (blank, repeated) == (542, 108)
    lines = check_lines(page, scope)
    assert lines == {
        "Not null: delivered_date": ("fail", "542 rows"),
        "Primary key: shipment_id": ("fail", "108 rows"),
        "Not null: carrier, units": ("pass", "Pass"),
        "Row count: >= 30000": ("fail", "Fail"),
        'Accepted values: weight_uom in ("kg", "lb")': ("pass", "Pass"),
    }, lines
    assert page.locator(f"{scope} .ck-count").inner_text().split() == ["2", "pass", "3", "fail"]

    # A passing line and a row count offer nothing; a failing line with rows is selected by a click.
    page.locator(f"{scope} .ck-row", has_text="Row count: >= 30000").locator(".ck-label").click()
    page.locator(f"{scope} .ck-row", has_text="Not null: carrier").locator(".ck-label").click()
    assert page.locator(f"{scope} .bd-mark").count() == 0
    page.locator(f"{scope} .ck-row", has_text="Primary key: shipment_id").locator(".ck-label").click()
    page.wait_for_selector(f"{scope} .bd-mark")
    assert page.locator(f"{scope} .bd-mark-name").inner_text() == "Primary key: shipment_id · 108 rows"
    page.click(f'{scope} .bd-mark [data-act="keep"]')   # a preview filter chip (SPEC 37); Save as step makes the node
    save_as_step(page)
    listed = do.until(lambda: (now := own(app, case_id, table)) and len(now) == 2 and now)
    assert [step["op"] for step in listed] == ["view", "filter"] and listed[0]["id"] == step_id      # right below the board
    assert row_count(app, case_id, table) == 108
    assert sorted(set(column(app, case_id, table, "shipment_id"))) == sorted(key for key, n in seen.items() if n > 1)
    # The checks are read on the table as it now stands: only the repeated ids are left, none of them blank.
    do.select(page, step_id)   # Save as step selected the new filter node: the Checks view again
    do.until(lambda: check_lines(page, scope).get("Row count: >= 30000") == ("fail", "Fail") and check_lines(page, scope)["Primary key: shipment_id"] == ("fail", "108 rows"))
    left_blank = sum(1 for row in SHIPMENTS if seen[row["shipment_id"]] > 1 and not row["delivered_date"].strip())
    assert check_lines(page, scope)["Not null: delivered_date"] == (("fail", f"{left_blank} rows") if left_blank else ("pass", "Pass"))

    # One Undo takes the filter board back; a check is changed in the same form, and deleted.
    page.keyboard.press(do.UNDO)
    do.until(lambda: len(own(app, case_id, table)) == 1)
    row = page.locator(f"{scope} .ck-row", has_text="Row count: >= 30000")
    row.locator('[data-act="check-edit"]').click()
    page.fill(f'{scope} form.ck-form input[aria-label="Min rows"]', "24070")
    page.click(f'{scope} form.ck-form [data-act="check-save"]')
    do.until(lambda: check_lines(page, scope).get("Row count: >= 24070") == ("pass", "Pass"))
    page.locator(f"{scope} .ck-row", has_text="Not null: delivered_date").locator('[data-act="check-delete"]').click()
    do.until(lambda: len(recipe(app, case_id)["nodes"][table]["checks"]) == 4)
    do.until(lambda: "Not null: delivered_date" not in check_lines(page, scope))

    # A check that cannot be read on the table is refused inside the form.
    watch.allow(r"http 400: POST .*/user-checks")
    page.click(f'{scope} [data-act="check-add"]')
    page.select_option(f'{scope} form.ck-form select[aria-label="Check"]', label="Between")
    do.pick_column(page, f"{scope} form.ck-form", "Column", "units")
    page.fill(f'{scope} form.ck-form input[aria-label="Min"]', "abc")
    page.click(f'{scope} form.ck-form [data-act="check-save"]')
    page.wait_for_selector(f"{scope} form.ck-form .ui-error")
    assert len(recipe(app, case_id)["nodes"][table]["checks"]) == 4


# ---- the Note board -------------------------------------------------------------------------------------------

def test_a_note_is_typed_into_the_path_and_stays(page, app, case_id):
    table = do.open_case(page, app, case_id)
    step_id, scope = do.add_view(page, app, case_id, table, "note", "text")
    page.locator(f"{scope} textarea.bn-text").fill("Late shipments only\nask ops about Reno")
    do.until(lambda: own(app, case_id, table)[0]["params"]["spec"] == {"text": "Late shipments only\nask ops about Reno"})
    # Backspace inside the note deletes a letter, not the board.
    page.locator(f"{scope} textarea.bn-text").press("Backspace")
    do.until(lambda: own(app, case_id, table)[0]["params"]["spec"]["text"].endswith("Ren"))
    assert len(own(app, case_id, table)) == 1
    assert row_count(app, case_id, table) == len(SHIPMENTS)            # a note changes no row
    node = do.board(step_id)   # the node in the graph says the note's first line
    page.wait_for_function("(node) => document.querySelector(`${node} .pb-sum`)?.textContent === 'Late shipments only'", arg=node)
    page.reload()
    page.wait_for_selector(node)
    scope = do.select(page, step_id)
    page.wait_for_selector(f"{scope} textarea.bn-text")
    assert page.locator(f"{scope} textarea.bn-text").input_value() == "Late shipments only\nask ops about Ren"
    do.to_end(page)   # let go: the editor closes, the node keeps the line
    page.wait_for_selector("textarea.bn-text", state="detached")
    assert page.locator(f"{node} .pb-sum").inner_text() == "Late shipments only"
    starred(app, case_id)
    assert step_id == own(app, case_id, table)[0]["id"]


# ---- copying boards -------------------------------------------------------------------------------------------

def add_step(app, case_id: str, table: str, op: str, params: dict) -> str:
    return app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": op, "params": params})["step_id"]


def test_boards_are_picked_copied_and_pasted_onto_another_table_as_one_undo_step(page, app, case_id):
    names = do.tables(app, case_id)
    ships, daily = names["shipments"], names["dc_daily"]
    one = add_step(app, case_id, ships, "filter", {"where": {"col": "units", "op": ">=", "value": 100}, "mode": "keep"})
    two = add_step(app, case_id, ships, "sort", {"by": [{"col": "units", "dir": "desc"}]})
    three = add_step(app, case_id, ships, "filter", {"where": {"col": "dest_region", "op": "=", "value": "US West"}, "mode": "keep"})
    do.open_case(page, app, case_id, ships)
    page.wait_for_selector(do.board(three))

    # Cmd+click two boards, Shift+click extends, a plain click lets go.
    page.click(f"{do.board(one)} .pb-title", modifiers=[MOD])
    page.click(f"{do.board(three)} .pb-title", modifiers=[MOD])
    assert page.locator("li.pb.is-picked").evaluate_all("els => els.map((el) => el.dataset.id)") == [one, three]
    page.click(f"{do.board(two)} .pb-title")
    assert page.locator("li.pb.is-picked").count() == 0
    page.click(f"{do.board(one)} .pb-title")
    page.click(f"{do.board(three)} .pb-title", modifiers=["Shift"])
    assert page.locator("li.pb.is-picked").evaluate_all("els => els.map((el) => el.dataset.id)") == [one, two, three]

    page.keyboard.press(f"{MOD}+c")
    toast_says(page, "Copied 3 nodes")
    do.open_table(page, "dc_daily")
    page.locator(".pp-end").click()
    page.keyboard.press(f"{MOD}+v")
    # dc_daily has no units and no dest_region: none of the three fits there, which is said; nothing changes.
    toast_says(page, "Nothing pasted")
    assert own(app, case_id, daily) == []

    # The same three onto a copy of shipments: all land, in order, and one Undo takes all three back.
    copy = app.call("POST", f"/api/cases/{case_id}/nodes/{ships}/duplicate")["id"]
    for step in own(app, case_id, copy):
        app.call("DELETE", f"/api/cases/{case_id}/nodes/{copy}/steps/{step['id']}")
    name = {nid: label for label, nid in do.tables(app, case_id).items()}[copy]
    do.open_case(page, app, case_id, ships)
    page.reload()
    page.wait_for_selector(do.board(three))
    page.click(f"{do.board(two)} .pb-title")
    page.click(f"{do.board(three)} .pb-title", modifiers=[MOD])
    tool(page, "copy")
    toast_says(page, "Copied 2 nodes")
    assert do.open_table(page, name) == copy
    tool(page, "paste")
    pasted = do.until(lambda: (now := own(app, case_id, copy)) and len(now) == 2 and now)
    assert [(step["op"], step["params"]) for step in pasted] == [
        ("sort", {"by": [{"col": "units", "dir": "desc"}]}),
        ("filter", {"where": {"col": "dest_region", "op": "=", "value": "US West"}, "mode": "keep"})]
    assert row_count(app, case_id, copy) == sum(1 for row in SHIPMENTS if row["dest_region"] == "US West")
    assert [step["id"] for step in own(app, case_id, ships)] == [one, two, three]         # the source is untouched

    # Pasted again below the first of them: they land right there.
    page.click(f"{do.board(pasted[0])} .pb-title")
    page.keyboard.press(f"{MOD}+v")
    again = do.until(lambda: (now := own(app, case_id, copy)) and len(now) == 4 and now)
    assert [step["op"] for step in again] == ["sort", "sort", "filter", "filter"] and again[0]["id"] == pasted[0]["id"]
    page.locator(".pp-end").click()
    page.keyboard.press(do.UNDO)
    do.until(lambda: len(own(app, case_id, copy)) == 2)
    page.keyboard.press(do.UNDO)
    do.until(lambda: len(own(app, case_id, copy)) == 0)


def test_copy_and_paste_stay_the_browsers_own_inside_a_text_box(page, app, case_id):
    names = do.tables(app, case_id)
    ships = names["shipments"]
    one = add_step(app, case_id, ships, "sort", {"by": [{"col": "units", "dir": "desc"}]})
    do.open_case(page, app, case_id, ships)
    page.click(f"{do.board(one)} .pb-title")
    page.keyboard.press(f"{MOD}+c")
    toast_says(page, "Copied 1 node")
    # In the search box of the preview Cmd+V is a paste of text: no board is added.
    page.locator(".dv-preview input").first.click()
    page.keyboard.press(f"{MOD}+v")
    page.wait_for_timeout(300)
    assert len(own(app, case_id, ships)) == 1
    starred(app, case_id)


# ---- saved steps ----------------------------------------------------------------------------------------------

def test_steps_are_saved_and_applied_to_another_table_with_its_own_columns(page, app, case_id, watch):
    names = do.tables(app, case_id)
    ships, daily = names["shipments"], names["dc_daily"]
    one = add_step(app, case_id, ships, "filter", {"where": {"col": "units", "op": ">=", "value": 1000}, "mode": "keep"})
    two = add_step(app, case_id, ships, "formula", {"name": "double", "expr": "units * 2"})
    add_step(app, case_id, ships, "sort", {"by": [{"col": "carrier", "dir": "asc"}]})
    do.open_case(page, app, case_id, ships)
    page.click(f"{do.board(one)} .pb-title")
    page.click(f"{do.board(two)} .pb-title", modifiers=["Shift"])
    tool(page, "save-steps")
    page.wait_for_selector("dialog.ss[open]")
    assert page.locator("dialog.ss[open] .ss-step").count() == 2          # the two picked boards, not the third
    page.fill('dialog.ss[open] input[aria-label="Name"]', "big ones")
    page.click('dialog.ss[open] [data-act="steps-save"]')
    page.wait_for_selector("dialog.ss[open]", state="detached")
    saved = recipe(app, case_id)["saved_steps"]["big ones"]
    assert [step["op"] for step in saved["steps"]] == ["filter", "formula"] and saved["columns"] == ["units"]

    do.open_table(page, "dc_daily")
    tool(page, "apply-steps")
    page.wait_for_selector("dialog.ss[open] .ss-map-row")
    assert page.locator("dialog.ss[open] .ss-map-row").evaluate_all("els => els.map((el) => el.dataset.slot)") == ["units"]
    # dc_daily has no column called units: nothing can be applied until one is picked for it.
    assert page.locator('dialog.ss[open] [data-act="steps-apply"]').is_disabled()
    do.pick_column(page, "dialog.ss[open]", "Column for units", "units_shipped")
    page.wait_for_function("document.querySelectorAll('dialog.ss[open] .ss-step[data-ok=\"true\"]').length === 2")
    page.click('dialog.ss[open] [data-act="steps-apply"]')
    page.wait_for_selector("dialog.ss[open]", state="detached")
    applied = do.until(lambda: (now := own(app, case_id, daily)) and len(now) == 2 and now)
    assert applied[0]["params"]["where"] == {"col": "units_shipped", "op": ">=", "value": 1000}
    assert applied[1]["params"]["expr"] == '"units_shipped" * 2'         # the name moved inside the formula too
    want = [int(row["units_shipped"]) * 2 for row in DAILY if int(row["units_shipped"]) >= 1000]
    assert row_count(app, case_id, daily) == len(want) and len(want) > 0
    assert column(app, case_id, daily, "double", limit=len(want)) == want
    page.keyboard.press(do.UNDO)                       # one undo step for both
    do.until(lambda: own(app, case_id, daily) == [])

    # The saved steps are deleted from the same dialog.
    tool(page, "apply-steps")
    page.click('dialog.ss[open] [data-act="steps-delete"]')
    do.until(lambda: not recipe(app, case_id).get("saved_steps"))
    page.wait_for_selector("dialog.ss[open] .ss-pick", state="detached")


# ---- how it looks ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("width", [1440, 1100])
@pytest.mark.parametrize("dark", [False, True])
def test_the_tools_fit_the_window_light_and_dark(browser, app, case_id, watch, width, dark):
    names = do.tables(app, case_id)
    ships = names["shipments"]
    C = f"/api/cases/{case_id}"
    app.call("PUT", f"{C}/values/big", {"kind": "number", "value": 40})
    app.call("PUT", f"{C}/values/regions", {"kind": "list", "value": ["US West", "US Central"]})
    app.call("PUT", f"{C}/functions/per_unit", {"args": ["cost", "n"], "expr": "cost / n", "note": "Cost per unit"})
    for check in ({"kind": "no_blanks", "cols": ["delivered_date"]}, {"kind": "key", "cols": ["shipment_id"]}, {"kind": "no_blanks", "cols": ["carrier"]}):
        app.call("POST", f"{C}/nodes/{ships}/user-checks", check)
    add_step(app, case_id, ships, "view", {"type": "text", "title": "", "spec": {"text": "Late shipments only\nask ops about Reno"}, "height": None})
    add_step(app, case_id, ships, "filter", {"where": {"col": "units", "op": ">=", "value": "{big}"}, "mode": "keep"})
    add_step(app, case_id, ships, "view", {"type": "checks", "title": "", "spec": {}, "height": None})
    add_step(app, case_id, ships, "sort", {"by": [{"col": "units", "dir": "desc"}]})

    ctx = browser.new_context(viewport={"width": width, "height": 860}, color_scheme="dark" if dark else "light")
    ctx.add_init_script(FLOW_HORIZONTAL)   # Flow's graph with the editor beside it (Flow opens Vertical in a fresh browser)
    ctx.set_default_timeout(15000)
    page = ctx.new_page()
    watch.attach(page)
    SHOTS.mkdir(parents=True, exist_ok=True)
    tag = f"{width}-{'dark' if dark else 'light'}"
    try:
        do.open_case(page, app, case_id, ships)
        boards = own(app, case_id, ships)
        do.select(page, boards[2])   # the Checks view, drawn in the editor
        page.wait_for_selector('aside.fe .bd-checks[data-ready="true"]')
        page.screenshot(path=str(SHOTS / f"checks-{tag}.png"))
        page.click(f"{do.board(boards[1])} .pb-title")
        page.click(f"{do.board(boards[3])} .pb-title", modifiers=[MOD])
        page.screenshot(path=str(SHOTS / f"path-{tag}.png"))

        def inside(selector: str) -> None:
            box = page.locator(selector).first.bounding_box()
            assert box and box["x"] >= 0 and box["y"] >= 0 and box["x"] + box["width"] <= width + 1 and box["y"] + box["height"] <= 861, (selector, box)

        inside('.dv-bar [data-act="tools"]')
        # Nothing in the path bar is pushed out of it.
        assert page.evaluate("(() => { const bar = document.querySelector('.dv-bar'); return bar.scrollWidth <= bar.clientWidth + 1; })()")
        page.click('.dv-bar [data-act="tools"]')
        page.wait_for_selector('.ui-menu-item[data-tool="values"]')
        inside('.ui-menu-item[data-tool="apply-steps"]')
        page.screenshot(path=str(SHOTS / f"menu-{tag}.png"))
        page.click('.ui-menu-item[data-tool="values"]')
        page.wait_for_selector("dialog.nv[open] .nv-row")
        inside("dialog.nv[open] .ui-dialog-box")
        page.wait_for_timeout(300)      # the dialog fades in
        page.screenshot(path=str(SHOTS / f"values-{tag}.png"))
        close_dialog(page)
        tool(page, "formulas")
        page.wait_for_selector("dialog.sf[open] .sf-row")
        inside("dialog.sf[open] .ui-dialog-box")
        page.wait_for_timeout(300)
        page.screenshot(path=str(SHOTS / f"formulas-{tag}.png"))
        close_dialog(page)

        page.locator(".pp-end").click()
        do.add(page, "calculated column")
        form = do.form(page, "Computed column")
        form.locator('[data-act="functions"]').click()
        page.wait_for_selector(".fx-pop .fx-item")
        inside(".fx-pop")
        assert page.locator(".fx-pop").bounding_box()["height"] >= 300      # a list to read, not a slit
        page.screenshot(path=str(SHOTS / f"functions-{tag}.png"))
        page.locator(".fx-pop input").fill("days")
        page.wait_for_function("document.querySelectorAll('.fx-pop .fx-group').length === 0")
        page.screenshot(path=str(SHOTS / f"functions-search-{tag}.png"))
        page.keyboard.press("Escape")
        page.keyboard.press("Escape")
        page.wait_for_selector(".pb-draft", state="detached")
    finally:
        ctx.close()
    assert not watch.problems, watch.problems[:10]
