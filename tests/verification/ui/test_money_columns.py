"""The currency a column's type names, in the table below (agent infer; G13 of .build/generality-blind.md).

A made-up expense sheet (';', decimal commas): "Kosten" writes one currency (€, after the number), so the import types it
as a number whose Cast type names "€" and the table shows the sign where the browser's locale puts it; "Spesen" writes
three ($, €, £), so it stays text, exactly as written. Expected cells worked out by hand per locale."""

from __future__ import annotations

from tests.verification.ui.conftest import App
from tests.verification.ui.test_units import bottom_column, upload

ROWS = 6
CSV = "Posten;Kosten;Spesen\n" + "".join(
    f"Posten {i};{i * 37},{i:02d} €;{['$12.00', '€9.50', '£4.25'][i % 3]}\n" for i in range(1, ROWS + 1)
)
SPESEN = [["$12.00", "€9.50", "£4.25"][i % 3] for i in range(1, ROWS + 1)]


def open_sheet(page, app: App) -> None:
    case_id = app.new_case("Spesen")
    upload(app, case_id, "spesen.csv", CSV)
    state = app.get(case_id, "/state?wait=1")
    table = next(iter(state["recipe"]["nodes"]))
    cast = next(step for step in state["recipe"]["nodes"][table]["steps"] if step["op"] == "set_types")
    assert cast["params"]["columns"]["Kosten"]["currency"] == "€" and "Spesen" not in cast["params"]["columns"]
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".dv-preview .ag-row .ag-cell")


def test_one_currency_shows_its_sign_the_locales_way_and_several_stay_text(page, app, new_page, browser):
    open_sheet(page, app)
    assert bottom_column(page, 1, ROWS) == [f"€{i * 37}.{i:02d}" for i in range(1, ROWS + 1)]  # en-US: € in front
    assert bottom_column(page, 2, ROWS) == SPESEN
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="de-DE")
    try:
        german = new_page(context=context)
        open_sheet(german, app)
        kosten = [text.replace(" ", " ") for text in bottom_column(german, 1, ROWS)]
        assert kosten == [f"{i * 37},{i:02d} €" for i in range(1, ROWS + 1)]  # de-DE: after, with a space
        assert bottom_column(german, 2, ROWS) == SPESEN
    finally:
        context.close()
