"""The import's notes reach the screen once (agent finish2, wave 16; SPEC 14: "notes: plain sentences worth showing
once"). Files dropped on the page came in with notes (an encoding that is not UTF-8, the header found below a title,
a limit hit with its setting) that nothing showed: the page now says the first in a toast that keeps the import's
Undo, and lists them all under Show all. A made-up Czech payroll written in Windows-1250 (a title line above the
header), and the same rows in UTF-8 with the header on line 1, which come in without a note."""

from __future__ import annotations

from tests.verification.ui.steps import new_case

ROWS = [
    ("Jméno", "Oddělení", "Mzda"),
    ("Šárka Dvořáková", "Účetnictví", "45200,50"),
    ("Jiří Novák", "Výroba", "38900,00"),
    ("Žaneta Křížová", "Obchod", "52100,75"),
    ("Ondřej Čermák", "Výroba", "36450,00"),
    ("Věra Šťastná", "Obchod", "49950,00"),
]


def _text(title: bool) -> str:
    lines = ["Mzdy za březen 2026", ""] if title else []
    return "\r\n".join(lines + [";".join(row) for row in ROWS]) + "\r\n"


def test_the_notes_of_a_dropped_file_show_once_with_undo_and_all_of_them_under_show_all(app, page, tmp_path):
    path = tmp_path / "mzdy.csv"
    path.write_bytes(_text(title=True).encode("cp1250"))
    new_case(page, app.base)
    page.set_input_files("input.dv-file", [str(path)])
    page.wait_for_selector(".ag-row .ag-cell")
    toast = page.locator(".ui-toast", has_text="mzdy.csv:")
    toast.wait_for()
    assert toast.get_by_role("button", name="Undo").count() == 1
    hint = toast.locator(".ui-toast-hint")
    more = int(hint.inner_text().split()[0]) if hint.count() else 0
    said = toast.locator(".ui-toast-text").inner_text()
    assert more >= 1   # the header found on line 3 is a note too
    toast.get_by_role("button", name="Show all").click()
    dialog = page.get_by_role("dialog", name="Import")
    dialog.wait_for()
    items = dialog.locator("ul.dv-report li").all_inner_texts()
    assert len(items) == more + 1
    assert "mzdy.csv: encoding Windows-1250" in items
    assert said.startswith(items[0])   # the toast said the first of them
    # the rows are read in that code page
    dialog.locator(".ui-btn-primary", has_text="Close").click()
    assert page.locator(".ag-cell", has_text="Šárka Dvořáková").count() == 1


def test_a_file_with_nothing_to_note_says_nothing_more(app, page, tmp_path):
    path = tmp_path / "mzdy.csv"
    path.write_text(_text(title=False), encoding="utf-8")
    new_case(page, app.base)
    page.set_input_files("input.dv-file", [str(path)])
    page.wait_for_selector(".ag-row .ag-cell")
    page.wait_for_timeout(600)
    assert page.locator(".ui-toast", has_text="encoding").count() == 0
    assert page.get_by_role("button", name="Show all").count() == 0
