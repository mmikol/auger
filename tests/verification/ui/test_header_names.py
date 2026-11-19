"""Column names show whole at the width their column opens with, whatever their letters (agent finish2, wave 16).

The width a column opens with is worked out from the number of letters of its name and values (grid.js columnWidth,
8 px a letter). Wide letters (m, w, W), the decimal type's glyph "0.0" and other scripts need more than that: at the
close of wave 16 "member" opened as "mem..." and "sum_fee" as "sum_f...". The page now measures a name the worked-out
width cuts and gives its column the room it needs, once; a column the user sized by hand keeps the width given it.
A made-up table of a small orchard co-op: names in English, Japanese and Arabic, values short."""

from __future__ import annotations

from tests.verification.ui.test_layout import recipe, upload

NAMES = ["member", "WWWWWW", "sum_fee", "収穫量合計", "المجموع", "ok"]
ROWS = [
    ["K-02", "x", "1.25", "12", "نعم", "1"],
    ["K-07", "y", "0.5", "7", "لا", "0"],
    ["K-11", "x", "3.75", "30", "نعم", "1"],
    ["K-19", "z", "2", "4", "لا", "1"],
]
CSV = "\n".join(",".join(row) for row in [NAMES, *ROWS]) + "\n"

CUT = """() => [...document.querySelectorAll('.dv-preview .ag-header-cell')].flatMap((cell) => {
  const name = cell.querySelector('.cd-head-name');
  return name && name.scrollWidth > name.clientWidth + 0.5 ? [name.textContent] : [];
})"""


def open_table(page, app, case_id: str, table: str) -> None:
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".dv-preview .ag-row .ag-cell")
    # the header charts of the profile are drawn: the widths worked out from it are set
    page.wait_for_function("() => document.querySelectorAll('.dv-preview svg.cd-mini path').length > 0")
    page.mouse.move(5, 300)   # nothing pointed at: no button keeps room in a header
    page.wait_for_timeout(400)


def width_of(page, name: str) -> float:
    return page.evaluate("""(name) => {
      const cell = [...document.querySelectorAll('.dv-preview .ag-header-cell')]
        .find((el) => el.querySelector('.cd-head-name')?.textContent === name);
      return cell ? cell.getBoundingClientRect().width : -1;
    }""", name)


def test_every_name_shows_whole_at_the_width_its_column_opens_with(app, page):
    page.set_viewport_size({"width": 1440, "height": 900})
    case_id = app.new_case("Pomar")
    upload(app, case_id, {"colheita.csv": CSV})
    table = next(iter(recipe(app, case_id)["nodes"]))
    open_table(page, app, case_id, table)
    shown = page.locator(".dv-preview .cd-head-name").all_inner_texts()
    assert shown == NAMES
    assert page.evaluate(CUT) == []
    # the room is kept: a reload opens the columns as wide again, and still nothing is cut
    widths = [width_of(page, name) for name in NAMES]
    page.reload()
    open_table(page, app, case_id, table)
    assert page.evaluate(CUT) == []
    assert all(abs(a - b) <= 1 for a, b in zip(widths, [width_of(page, name) for name in NAMES])), widths


def test_a_column_sized_by_hand_keeps_its_width(app, page):
    page.set_viewport_size({"width": 1100, "height": 760})
    case_id = app.new_case("Pomar")
    upload(app, case_id, {"colheita.csv": CSV})
    table = next(iter(recipe(app, case_id)["nodes"]))
    open_table(page, app, case_id, table)
    before = width_of(page, "member")
    cell = page.locator(".dv-preview .ag-header-cell", has=page.locator(".cd-head-name", has_text="member"))
    handle = cell.locator(".ag-header-cell-resize").bounding_box()
    page.mouse.move(handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2)
    page.mouse.down()
    page.mouse.move(handle["x"] - 30, handle["y"] + handle["height"] / 2, steps=6)
    page.mouse.up()
    page.mouse.move(5, 300)
    page.wait_for_timeout(500)
    narrowed = width_of(page, "member")
    assert narrowed < before - 20, (before, narrowed)
    # the name is cut now, as the person made it; the page does not widen it again
    assert "member" in page.evaluate(CUT)
    page.wait_for_timeout(500)
    assert abs(width_of(page, "member") - narrowed) <= 1
