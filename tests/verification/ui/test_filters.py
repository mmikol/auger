"""Filtering from the data in the browser (SPEC 32, 37): every filter made from the data narrows ONLY the table below.

The owner (2026-11-18 16:40): "make sure the filters applied in the table preview are only for the preview, there should
be an option to save to transforms above, but that should NOT be automatic". So every entry point ends in a preview
filter CHIP in the bar under the table's head: the pipeline, the recipe and the undo history do not change (checked
after every filter), and the bar counts the rows shown ("12 of 64"). One action, Save as step, makes ONE Filter step of
the chips that apply, right after the selected node; Undo takes it back like any step.

A made-up table of its own (not the practice EDA): Spanish market stalls, with a city whose name holds a comma, one with
quotes, blanks in every column, a date, a date and time, a yes / no column (sí / no) and a decimal column. Every expected
count is worked out here from ROWS in plain Python.

Entry points: the header's filter button (text, number, date, date-time, yes / no; editing a chip; search; Null), the
column menu's Filter, Alt+Down, the bars of a header's small chart (click, Shift+click, drag), the Histogram view
(Shift+click, a date column), cells of the table below (Cmd+click, Shift+click, drag; several columns), the cell menu's
Keep / Remove, the column facts, the Map view; chips that follow the selected node (greyed where a column is missing).
"""

from __future__ import annotations

import csv
import io
import json
import os
import re
import urllib.request
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from tests.verification.ui.conftest import App
from tests.verification.ui.steps import BOARD, UNDO, add_view, pick_column, steps_of, until

CITIES = ["Málaga", "Bilbao", "Córdoba, Andalucía", 'Cádiz "centro"', "Vigo", "Málaga", "Bilbao", ""]
N = 64


def _row(i: int) -> dict:
    city = CITIES[i % len(CITIES)]
    weight = None if i % 9 == 4 else round((i * 7 % 41) * 0.5 + 0.25, 2)
    day = None if i % 13 == 6 else date(2026, 1, 1) + timedelta(days=i * 3)
    moment = datetime(2026, 3, 1, 8, 0, 0) + timedelta(hours=i * 7, minutes=i)
    active = None if i % 11 == 5 else i % 3 != 0
    return {"mesa": i % 7 + 1, "ciudad": city, "peso": weight, "fecha": day, "hora": moment, "activo": active}


ROWS = [_row(i) for i in range(N)]
COLUMNS = ["mesa", "ciudad", "peso", "fecha", "hora", "activo"]
SHOTS = Path(os.environ.get("FILTER_SHOTS", "")) if os.environ.get("FILTER_SHOTS") else None


def _csv() -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(COLUMNS)
    for row in ROWS:
        writer.writerow([
            row["mesa"], row["ciudad"], "" if row["peso"] is None else row["peso"],
            "" if row["fecha"] is None else row["fecha"].isoformat(), row["hora"].strftime("%Y-%m-%d %H:%M:%S"),
            "" if row["activo"] is None else ("sí" if row["activo"] else "no"),
        ])
    return out.getvalue()


def count(test) -> int:
    return sum(1 for row in ROWS if test(row))


def upload(app: App, case_id: str, name: str, text: str) -> None:
    mark = f"----filters{uuid.uuid4().hex}"
    body = (f'--{mark}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\nContent-Type: text/csv\r\n\r\n').encode()
    body += text.encode() + f"\r\n--{mark}--\r\n".encode()
    request = urllib.request.Request(app.base + f"/api/cases/{case_id}/files", data=body, method="POST",
                                     headers={"X-Auger": "1", "Content-Type": f"multipart/form-data; boundary={mark}"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        assert answer.status == 200


def open_market(app, page) -> tuple[str, str, int]:
    case_id = app.new_case("Mercado")
    upload(app, case_id, "puestos.csv", _csv())
    state = app.get(case_id, "/state?wait=1")
    table = next(iter(state["recipe"]["nodes"]))
    families = {col["name"]: col["family"] for col in state["nodes"][table]["columns"]}
    assert families == {"mesa": "int", "ciudad": "text", "peso": "decimal", "fecha": "date", "hora": "datetime", "activo": "bool"}, families
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".dv-preview .ag-row .ag-cell")
    page.wait_for_selector(".pp-end")
    rows_shown(page, N)
    # the first rows are read again once the table's profile is in: a click lands on rows that hold their data
    page.wait_for_load_state("networkidle")
    page.wait_for_function("() => !document.querySelector('.dv-preview .cd-row-loading')")
    return case_id, table, len(state["recipe"]["nodes"][table]["steps"])


@pytest.fixture
def market(app, page):
    """The table open in Flow, End selected: (case id, table id, how many steps it has: the import's Cast type)."""
    return open_market(app, page)


# ---- what the page shows, what must not change ---------------------------------------------------------------------

def rows_shown(page, n: int) -> None:
    """The table below says the rows leaving the selected node are n (its "rows × columns": chips do not change it)."""
    page.wait_for_function("(n) => (document.querySelector('.dt-size')?.textContent || '').replace(/[^0-9×]/g, '').startsWith(n + '×')", arg=n)


def shown(page, n: int, total: int = N) -> None:
    """The chips' bar counts the rows the table below shows: "n of total"."""
    page.wait_for_function(
        "(want) => (document.querySelector('.dt-filters .dt-filters-n')?.textContent || '').replace(/\\s+/g, ' ').trim() === want",
        arg=f"{n:,} of {total:,}")


def every_row(page, n: int = N) -> None:
    """No preview filter: the footer counts every row of the node."""
    page.wait_for_function("(want) => (document.querySelector('.dv-footer > span')?.textContent || '').replace(/\\s+/g, ' ').trim() === want",
                           arg=f"{n:,} rows")


def chips(page) -> list[str]:
    return [re.sub(r"\s+", " ", text).strip() for text in page.locator(".dt-filters .dt-chip .ui-chip-label").all_inner_texts()]


def has_chips(page, *texts: str) -> None:
    until(lambda: chips(page) == list(texts), timeout=8)


def pipeline(app, case_id: str) -> tuple:
    """What a preview filter must never change: the recipe, the undo history and the log of committed actions."""
    state = app.get(case_id, "/state")
    return json.dumps(state["recipe"], sort_keys=True), state["history"], len(app.get(case_id, "/log")["log"])


def header(page, name: str):
    return page.locator(".dv-preview .ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile(f"^{re.escape(name)}$")))


def open_filter(page, name: str):
    head = header(page, name)
    head.hover()
    head.locator(".cd-head-filter").click()
    pop = page.locator(f'.cf-pop[aria-label="Filter {name}"]')
    pop.wait_for()
    return pop


def value_row(pop, text: str):
    return pop.locator(".cf-value", has=pop.page.locator(".cf-value-text", has_text=re.compile(f"^{re.escape(text)}$")))


def new_step(app, case_id: str, table: str, before: list[dict]) -> dict:
    known = {step["id"] for step in before}
    return next(step for step in steps_of(app, case_id, table) if step["id"] not in known)


def save(page, app, case_id: str, table: str) -> dict:
    """Press Save as step: one Filter step more, the chips it was made of gone."""
    before = steps_of(app, case_id, table)
    page.locator('.dt-filters [data-act="save-step"]').click()
    until(lambda: len(steps_of(app, case_id, table)) == len(before) + 1)
    made = new_step(app, case_id, table, before)
    assert made["op"] == "filter"
    page.locator(".dt-filters").wait_for(state="detached")   # the chips it was made of are gone
    return made


def undo(page, app, case_id: str, table: str, count_after: int, rows: int) -> None:
    page.locator(".dv-graph").click(position={"x": 5, "y": 5})   # the keyboard on the graph, not in a box
    page.keyboard.press(UNDO)
    until(lambda: len(steps_of(app, case_id, table)) == count_after)
    rows_shown(page, rows)


def shot(page, name: str) -> None:
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(SHOTS / f"{name}.png"))


# ---- the column filter --------------------------------------------------------------------------------------------

def test_a_text_column_filters_only_the_preview_and_its_chip_is_edited(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    pop = open_filter(page, "ciudad")
    # every value with its rows, Null first; the comma and the quotes are part of the values
    value_row(pop, "Córdoba, Andalucía").wait_for()
    listed = {pop.locator(".cf-value-text").nth(i).inner_text(): pop.locator(".cf-value-n").nth(i).inner_text()
              for i in range(pop.locator(".cf-value").count())}
    expected = {("Null" if not city else city): str(count(lambda r, c=city: r["ciudad"] == c)) for city in set(CITIES)}
    assert listed == expected, listed
    value_row(pop, "Córdoba, Andalucía").locator("input").check()
    value_row(pop, 'Cádiz "centro"').locator("input").check()
    pop.locator('[data-act="keep"]').click()
    pop.wait_for(state="detached")
    has_chips(page, """ciudad In ('Córdoba, Andalucía', 'Cádiz "centro"')""")
    kept = count(lambda r: r["ciudad"] in ("Córdoba, Andalucía", 'Cádiz "centro"'))
    shown(page, kept)
    page.wait_for_function("(n) => document.querySelectorAll('.dv-preview .ag-center-cols-container .ag-row').length === n", arg=kept)
    # only the preview: the table is as big as before, End is still the node selected, nothing was written
    rows_shown(page, N)
    page.wait_for_selector(".pp-end.is-selected")
    assert pipeline(app, case_id) == before
    # the header's button is filled; the popover starts from the chip and changes it
    head = header(page, "ciudad")
    page.wait_for_function("(el) => el.querySelector('.cd-head-filter')?.getAttribute('aria-pressed') === 'true'", arg=head.element_handle())
    chip_id = page.locator(".dt-filters .dt-chip").get_attribute("data-chip")
    pop = open_filter(page, "ciudad")
    assert pop.get_attribute("data-edits") == chip_id
    value_row(pop, "Málaga").wait_for()
    assert value_row(pop, "Córdoba, Andalucía").locator("input").is_checked()
    assert not value_row(pop, "Málaga").locator("input").is_checked()
    assert pop.locator(".cf-value").count() == len(set(CITIES))   # the values of the rows at the node: every city
    value_row(pop, "Null").locator("input").check()
    pop.locator('[data-act="remove"]').click()
    pop.wait_for(state="detached")
    has_chips(page, """ciudad Not in ('Córdoba, Andalucía', 'Cádiz "centro"', Null)""")
    shown(page, N - count(lambda r: r["ciudad"] in ("Córdoba, Andalucía", 'Cádiz "centro"', "")))
    assert pipeline(app, case_id) == before
    # the chips belong to this browser tab: a reload keeps them
    page.reload()
    page.wait_for_selector(".dv-preview .ag-row .ag-cell")
    has_chips(page, """ciudad Not in ('Córdoba, Andalucía', 'Cádiz "centro"', Null)""")
    shown(page, N - count(lambda r: r["ciudad"] in ("Córdoba, Andalucía", 'Cádiz "centro"', "")))
    # the chip's x takes it away: every row again
    page.locator(".dt-filters .dt-chip .ui-chip-x").click()
    page.locator(".dt-filters").wait_for(state="detached")
    every_row(page)
    assert pipeline(app, case_id) == before


def test_save_as_step_makes_one_filter_of_the_chips_and_undo_takes_it_back(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    pop = open_filter(page, "ciudad")
    value_row(pop, "Málaga").locator("input").check()
    value_row(pop, "Vigo").locator("input").check()
    pop.locator('[data-act="keep"]').click()
    pop = open_filter(page, "peso")
    pop.locator(".cf-bars .cf-bar").first.wait_for()
    pop.locator('input[aria-label="Min"]').fill("5")
    pop.locator('[data-act="keep"]').click()
    pop = open_filter(page, "activo")
    value_row(pop, "No").locator("input").check()
    pop.locator('[data-act="remove"]').click()
    has_chips(page, "ciudad In (Málaga, Vigo)", "peso ≥ 5", "activo Not in (No)")
    kept = count(lambda r: r["ciudad"] in ("Málaga", "Vigo") and r["peso"] is not None and r["peso"] >= 5 and r["activo"] is not False)
    shown(page, kept)
    assert pipeline(app, case_id) == before
    shot(page, "chips-three")
    made = save(page, app, case_id, table)
    assert made["params"] == {"where": {"all": [
        {"col": "ciudad", "op": "in", "value": ["Málaga", "Vigo"]},
        {"col": "peso", "op": "between", "value": [5, None]},
        {"col": "activo", "op": "not_in", "value": [False]},
    ]}, "mode": "keep"}
    steps = steps_of(app, case_id, table)
    assert len(steps) == base + 1 and steps[-1]["id"] == made["id"]   # right after End's node: at the end
    page.wait_for_selector(f'{BOARD}[data-id="{made["id"]}"].is-selected')
    rows_shown(page, kept)   # the table itself now holds those rows
    # Undo: the step goes, the recipe is the one before; the chips stay gone (they were saved)
    undo(page, app, case_id, table, base, N)
    assert json.loads(pipeline(app, case_id)[0])["nodes"] == json.loads(before[0])["nodes"]   # (the id counter moved on)
    assert page.locator(".dt-filters").count() == 0


def test_a_search_reaches_values_and_all_ticks_what_it_found(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    pop = open_filter(page, "ciudad")
    pop.locator('input[aria-label="Search ciudad"]').fill("ál")   # Málaga only (Córdoba has "o", Cádiz "á" without "l")
    page.wait_for_function("() => document.querySelectorAll('.cf-pop .cf-value').length === 1")
    assert pop.locator(".cf-value-text").all_inner_texts() == ["Málaga"]
    pop.locator(".cf-all input").check()
    pop.locator('input[aria-label="Search ciudad"]').fill("")
    page.wait_for_function("() => document.querySelectorAll('.cf-pop .cf-value').length > 1")
    assert pop.locator(".cf-all input").evaluate("(el) => el.indeterminate")
    pop.locator('[data-act="remove"]').click()
    has_chips(page, "ciudad Not in (Málaga)")
    shown(page, N - count(lambda r: r["ciudad"] == "Málaga"))
    assert pipeline(app, case_id) == before


def test_a_number_column_takes_min_and_max_and_null(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    pop = open_filter(page, "peso")
    pop.locator(".cf-bars .cf-bar").first.wait_for()
    pop.locator('input[aria-label="Min"]').fill("5")
    pop.locator('input[aria-label="Max"]').fill("12.5")
    pop.locator(".cf-null input").check()
    pop.locator('[data-act="keep"]').click()
    has_chips(page, "peso Between 5 AND 12.5 OR Is null")
    shown(page, count(lambda r: r["peso"] is None or 5 <= r["peso"] <= 12.5))
    assert pipeline(app, case_id) == before
    made = save(page, app, case_id, table)
    assert made["params"] == {"where": {"any": [{"col": "peso", "op": "between", "value": [5, 12.5]}, {"col": "peso", "op": "is_blank"}]}, "mode": "keep"}
    rows_shown(page, count(lambda r: r["peso"] is None or 5 <= r["peso"] <= 12.5))
    undo(page, app, case_id, table, base, N)


def test_a_number_column_takes_a_drag_across_its_bars(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    pop = open_filter(page, "peso")
    bars = pop.locator(".cf-bars .cf-bar")
    bars.first.wait_for()
    histogram = app.call("POST", f"/api/cases/{case_id}/nodes/{table}/histogram", {"col": "peso", "bins": 20})
    edges = [(bar["lo"], bar["hi"]) for bar in histogram["bars"]]
    assert bars.count() == len(edges)
    one, three = bars.nth(1).bounding_box(), bars.nth(3).bounding_box()
    page.mouse.move(one["x"] + one["width"] / 2, one["y"] + one["height"] - 2)
    page.mouse.down()
    page.mouse.move(three["x"] + three["width"] / 2, three["y"] + three["height"] - 2, steps=4)
    page.mouse.up()
    assert pop.locator(".cf-bar.is-picked").count() == 3
    low, high = edges[1][0], edges[3][1]
    pop.locator('[data-act="keep"]').click()
    kept = count(lambda r: r["peso"] is not None and low <= r["peso"] < high)
    shown(page, kept)
    assert pipeline(app, case_id) == before
    made = save(page, app, case_id, table)
    where = made["params"]["where"]
    assert where == {"all": [{"col": "peso", "op": ">=", "value": pytest.approx(low)}, {"col": "peso", "op": "<", "value": pytest.approx(high)}]}
    assert made["params"]["mode"] == "keep"
    rows_shown(page, kept)


def test_a_date_and_a_date_time_column_take_a_range(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    pop = open_filter(page, "fecha")
    pop.locator(".cf-bars .cf-bar").first.wait_for()
    pop.locator('input[aria-label="Min"]').fill("2026-02-01")
    pop.locator('input[aria-label="Max"]').fill("2026-03-15")
    pop.locator('[data-act="keep"]').click()
    in_dates = lambda r: r["fecha"] is not None and date(2026, 2, 1) <= r["fecha"] <= date(2026, 3, 15)   # noqa: E731
    shown(page, count(in_dates))
    pop = open_filter(page, "hora")
    pop.locator(".cf-bars .cf-bar").first.wait_for()
    pop.locator('input[aria-label="Min"]').fill("2026-03-05T06:30:00")
    pop.locator('[data-act="remove"]').click()
    until(lambda: len(chips(page)) == 2)
    assert chips(page)[0].startswith("fecha Between ") and chips(page)[1].startswith("hora NOT (≥ ")
    both = count(lambda r: in_dates(r) and not r["hora"] >= datetime(2026, 3, 5, 6, 30))
    shown(page, both)
    assert pipeline(app, case_id) == before
    # one Filter holds both: a Remove among Keeps is its NOT
    made = save(page, app, case_id, table)
    assert made["params"] == {"where": {"all": [
        {"col": "fecha", "op": "between", "value": ["2026-02-01", "2026-03-15"]},
        {"not": {"col": "hora", "op": "between", "value": ["2026-03-05 06:30:00", None]}},
    ]}, "mode": "keep"}
    rows_shown(page, both)
    undo(page, app, case_id, table, base, N)


def test_a_number_column_can_be_filtered_by_its_values(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    pop = open_filter(page, "mesa")
    page.wait_for_function("() => document.activeElement?.matches('.cf-pop input[aria-label=Min]')")   # typing goes to Min
    pop.locator(".ui-seg-item", has_text="Values").click()
    value_row(pop, "7").wait_for()
    assert sorted(int(t.replace(",", "")) for t in pop.locator(".cf-value-text").all_inner_texts() if t != "Null") == list(range(1, 8))
    value_row(pop, "2").locator("input").check()
    value_row(pop, "6").locator("input").check()
    pop.locator('[data-act="remove"]').click()
    has_chips(page, "mesa Not in (2, 6)")
    shown(page, count(lambda r: r["mesa"] not in (2, 6)))
    assert pipeline(app, case_id) == before
    # back in the popover, the chip opens in Values with those two ticked
    chip_id = page.locator(".dt-filters .dt-chip").get_attribute("data-chip")
    pop = open_filter(page, "mesa")
    assert pop.get_attribute("data-edits") == chip_id
    value_row(pop, "2").wait_for()
    assert value_row(pop, "2").locator("input").is_checked() and value_row(pop, "6").locator("input").is_checked()
    # Delete filter takes the chip away
    pop.locator('[data-act="delete"]').click()
    page.locator(".dt-filters").wait_for(state="detached")
    assert pipeline(app, case_id) == before


def test_a_yes_no_column_lists_yes_no_and_null(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    pop = open_filter(page, "activo")
    value_row(pop, "Yes").wait_for()
    assert sorted(pop.locator(".cf-value-text").all_inner_texts()) == ["No", "Null", "Yes"]
    assert value_row(pop, "Null").locator(".cf-value-n").inner_text() == str(count(lambda r: r["activo"] is None))
    value_row(pop, "No").locator("input").check()
    value_row(pop, "Null").locator("input").check()
    pop.locator('[data-act="keep"]').click()
    until(lambda: chips(page) in (["activo In (No, Null)"], ["activo In (Null, No)"]))
    shown(page, count(lambda r: r["activo"] is not True))
    assert pipeline(app, case_id) == before
    made = save(page, app, case_id, table)
    assert made["params"]["where"]["col"] == "activo" and made["params"]["where"]["op"] == "in" and made["params"]["mode"] == "keep"
    assert sorted(made["params"]["where"]["value"], key=json.dumps) == sorted([False, None], key=json.dumps)


# ---- the column menu, the key, Escape -------------------------------------------------------------------------------

def test_the_column_menu_and_alt_down_open_the_filter_and_escape_closes_it(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    header(page, "ciudad").click(button="right")
    menu = page.locator('.ui-menu[aria-label="Column ciudad"]')
    menu.wait_for()
    menu.get_by_role("menuitem", name="Filter", exact=True).click()
    pop = page.locator('.cf-pop[aria-label="Filter ciudad"]')
    pop.wait_for()
    page.wait_for_function("() => document.activeElement?.matches('.cf-pop input')")
    page.keyboard.press("Escape")
    pop.wait_for(state="detached")
    page.wait_for_selector(".pp-end.is-selected")   # Escape stayed in the popover: End is still the node selected
    cell(page, 2, "fecha").click()
    page.keyboard.press("Alt+ArrowDown")
    page.locator('.cf-pop[aria-label="Filter fecha"]').wait_for()
    page.keyboard.press("Escape")
    page.locator(".cf-pop").wait_for(state="detached")
    assert page.locator(".dt-filters").count() == 0
    assert pipeline(app, case_id) == before


# ---- the bars of a header's small chart -------------------------------------------------------------------------------

def mini_bars(app, case_id: str, table: str, col: str, shown_rows: dict | None = None) -> list[dict]:
    """The header chart's bars as grid.js miniBars draws them from the profile of the rows shown (the preview filters
    that apply: shown_rows): up to 12 groups of the profile's bars."""
    profile = app.call("POST", f"/api/cases/{case_id}/nodes/{table}/profile", {"filter": shown_rows} if shown_rows else {})
    hist = next(c for c in profile["columns"] if c["name"] == col)["hist"]
    step = -(-len(hist) // 12)
    groups = [hist[i:i + step] for i in range(0, len(hist), step)]
    width = min(9, (64 - 2 * (len(groups) - 1)) / len(groups))
    return [{"lo": g[0]["lo"], "hi": g[-1]["hi"], "n": sum(b["n"] for b in g), "x": i * (width + 2) + width / 2} for i, g in enumerate(groups)]


def click_bar(page, col: str, bar: dict, **kw) -> None:
    chart = header(page, col).locator("svg.cd-mini")
    box = chart.bounding_box()
    page.mouse.move(box["x"] + bar["x"] * box["width"] / 64, box["y"] + box["height"] - 2)
    if kw.get("modifiers"):
        for key in kw["modifiers"]:
            page.keyboard.down(key)
    page.mouse.down()
    page.mouse.up()
    for key in kw.get("modifiers", []):
        page.keyboard.up(key)


def test_header_bars_are_picked_by_click_shift_click_and_drag(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    bars = mini_bars(app, case_id, table, "peso")
    assert len(bars) >= 5
    click_bar(page, "peso", bars[1])
    mark = page.locator('.cf-mark[aria-label="Picked bars of peso"]')
    mark.wait_for()
    assert mark.locator(".cf-mark-n").inner_text() == str(bars[1]["n"])
    assert header(page, "ciudad").get_attribute("aria-sort") in (None, "none")   # a bar is no sort
    click_bar(page, "peso", bars[3], modifiers=["Shift"])
    page.wait_for_function("(n) => document.querySelector('.cf-mark .cf-mark-n')?.textContent === String(n)", arg=sum(b["n"] for b in bars[1:4]))
    mark.locator('[data-act="keep"]').click()
    mark.wait_for(state="detached")
    low, high = bars[1]["lo"], bars[3]["hi"]
    in_band = lambda r: r["peso"] is not None and low <= r["peso"] < high   # noqa: E731
    shown(page, count(in_band))
    until(lambda: len(chips(page)) == 1 and chips(page)[0].startswith("peso ≥ "))
    assert pipeline(app, case_id) == before

    # a drag across the bars of a date column (drawn from the rows shown), then Remove: a second chip, both apply
    band = {"all": [{"col": "peso", "op": ">=", "value": low}, {"col": "peso", "op": "<", "value": high}]}
    days = mini_bars(app, case_id, table, "fecha", band)
    page.wait_for_load_state("networkidle")
    chart = header(page, "fecha").locator("svg.cd-mini")
    box = chart.bounding_box()
    y = box["y"] + box["height"] - 2
    page.mouse.move(box["x"] + days[0]["x"] * box["width"] / 64, y)
    page.mouse.down()
    page.mouse.move(box["x"] + days[1]["x"] * box["width"] / 64, y, steps=3)
    page.mouse.move(box["x"] + days[2]["x"] * box["width"] / 64, y, steps=3)
    page.mouse.up()
    page.wait_for_function("(n) => document.querySelector('.cf-mark .cf-mark-n')?.textContent === String(n)", arg=sum(b["n"] for b in days[:3]))
    page.locator('.cf-mark [data-act="remove"]').click()
    start, end = date.fromisoformat(days[0]["lo"][:10]), date.fromisoformat(days[2]["hi"][:10])
    shown(page, count(lambda r: in_band(r) and not (r["fecha"] is not None and start <= r["fecha"] < end)))
    until(lambda: len(chips(page)) == 2)
    assert pipeline(app, case_id) == before
    made = save(page, app, case_id, table)
    assert made["params"] == {"where": {"all": [
        {"col": "peso", "op": ">=", "value": low}, {"col": "peso", "op": "<", "value": high},
        {"not": {"all": [{"col": "fecha", "op": ">=", "value": days[0]["lo"]}, {"col": "fecha", "op": "<", "value": days[2]["hi"]}]}},
    ]}, "mode": "keep"}


# ---- cells of the table below -----------------------------------------------------------------------------------------

def cell(page, row: int, col: str):
    index = COLUMNS.index(col)
    return page.locator(f'.dv-preview .ag-center-cols-container .ag-row[row-index="{row}"] .ag-cell[col-id="c{index}"]')


def clear_all(page) -> None:
    page.locator('.dt-filters [data-act="clear-filters"]').click()
    page.locator(".dt-filters").wait_for(state="detached")
    page.wait_for_function("() => !document.querySelector('.dv-preview .cd-row-loading')")


def test_cells_are_picked_in_several_columns_and_kept_as_in_lists(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    cell(page, 0, "ciudad").click()
    assert page.locator(".dt-picks").count() == 0   # one plain click: the grid's focus, no bar
    cell(page, 2, "ciudad").click(modifiers=["ControlOrMeta"])
    cell(page, 0, "activo").click(modifiers=["ControlOrMeta"])
    picks = page.locator(".dt-picks")
    picks.wait_for()
    assert picks.locator(".dt-picks-n").inner_text() == "3 cells"
    assert page.locator(".dv-preview .ag-cell.cd-cellpick").count() == 3
    picks.locator('[data-act="keep"]').click()
    cities, active = [ROWS[0]["ciudad"], ROWS[2]["ciudad"]], [ROWS[0]["activo"]]
    # Keep of cells in two columns: one chip per column, each removable alone
    has_chips(page, "ciudad In (Málaga, 'Córdoba, Andalucía')", "activo In (No)")
    shown(page, count(lambda r: r["ciudad"] in cities and r["activo"] in active))
    assert pipeline(app, case_id) == before
    page.locator(".dt-filters .dt-chip").nth(1).locator(".ui-chip-x").click()
    has_chips(page, "ciudad In (Málaga, 'Córdoba, Andalucía')")
    shown(page, count(lambda r: r["ciudad"] in cities))
    clear_all(page)

    # Shift+click: the block between two cells (rows 1 to 3 of mesa and ciudad); Remove: one chip, NOT of both
    cell(page, 1, "mesa").click()
    cell(page, 3, "ciudad").click(modifiers=["Shift"])
    page.wait_for_function("() => document.querySelector('.dt-picks .dt-picks-n')?.textContent === '6 cells'")
    page.locator('.dt-picks [data-act="remove"]').click()
    tables, cities = [ROWS[i]["mesa"] for i in (1, 2, 3)], [ROWS[i]["ciudad"] for i in (1, 2, 3)]
    shown(page, N - count(lambda r: r["mesa"] in tables and r["ciudad"] in cities))
    until(lambda: len(chips(page)) == 1 and chips(page)[0].startswith("NOT (mesa In ("))
    assert pipeline(app, case_id) == before
    made = save(page, app, case_id, table)
    assert made["params"] == {"where": {"all": [{"col": "mesa", "op": "in", "value": tables}, {"col": "ciudad", "op": "in", "value": cities}]}, "mode": "remove"}
    undo(page, app, case_id, table, base, N)
    page.wait_for_function("() => !document.querySelector('.dv-preview .cd-row-loading')")

    # a drag down one column, a blank among the cells (row 4 has no peso)
    first, last = cell(page, 3, "peso").bounding_box(), cell(page, 5, "peso").bounding_box()
    page.mouse.move(first["x"] + 10, first["y"] + first["height"] / 2)
    page.mouse.down()
    page.mouse.move(last["x"] + 10, last["y"] + last["height"] / 2, steps=5)
    page.mouse.up()
    page.wait_for_function("() => document.querySelector('.dt-picks .dt-picks-n')?.textContent === '3 cells'")
    page.locator('.dt-picks [data-act="keep"]').click()
    weights = [ROWS[i]["peso"] for i in (3, 4, 5)]
    assert None in weights
    shown(page, count(lambda r: r["peso"] in weights))
    until(lambda: len(chips(page)) == 1 and chips(page)[0].startswith("peso In (") and "Null" in chips(page)[0])


def test_the_cell_menu_keeps_or_removes_a_value_or_the_picked_cells(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    cell(page, 4, "peso").click(button="right")   # a blank cell
    menu = page.locator('.ui-menu[aria-label="Cell"]')
    menu.get_by_role("menuitem", name="Keep blank").click()
    has_chips(page, "peso In (Null)")
    shown(page, count(lambda r: r["peso"] is None))
    assert pipeline(app, case_id) == before
    clear_all(page)

    cell(page, 0, "ciudad").click()
    cell(page, 1, "ciudad").click(modifiers=["ControlOrMeta"])
    page.locator(".dt-picks").wait_for()
    cell(page, 1, "ciudad").click(button="right")
    page.locator('.ui-menu[aria-label="Cell"]').get_by_role("menuitem", name="Remove 2 cells").click()
    has_chips(page, "ciudad Not in (Málaga, Bilbao)")
    shown(page, N - count(lambda r: r["ciudad"] in (ROWS[0]["ciudad"], ROWS[1]["ciudad"])))
    assert pipeline(app, case_id) == before


# ---- the Histogram view -----------------------------------------------------------------------------------------------

def test_the_histogram_view_takes_a_shift_click_range_of_dates(app, page, market):
    case_id, table, base = market
    view_id, scope = add_view(page, app, case_id, table, "histogram", "histogram")
    pick_column(page, scope, "Column", "fecha")
    until(lambda: steps_of(app, case_id, table)[-1]["params"]["spec"].get("col") == "fecha")
    page.wait_for_selector(f'{scope} .bd-hist[data-ready="true"] .bh-bar')
    weeks = app.call("POST", f"/api/cases/{case_id}/nodes/{table}/histogram", {"col": "fecha", "at": view_id})
    assert weeks["kind"] == "dates" and weeks["grain"] == "week"
    page.wait_for_load_state("networkidle")
    before = pipeline(app, case_id)
    bars = page.locator(f"{scope} .bh-bar")
    bars.nth(1).click()
    bars.nth(4).click(modifiers=["Shift"])
    assert page.locator(f"{scope} .bh-bar.is-picked").count() == 4
    shot(page, "histogram-pick")
    page.locator(f'{scope} .bd-mark [data-act="keep"]').click()
    first = date.fromisoformat(weeks["bars"][1]["key"][:10])
    end = date.fromisoformat(weeks["bars"][4]["key"][:10]) + timedelta(days=7)
    kept = count(lambda r: r["fecha"] is not None and first <= r["fecha"] < end)
    assert kept == sum(bar["n"] for bar in weeks["bars"][1:5])
    shown(page, kept)
    until(lambda: len(chips(page)) == 1 and chips(page)[0].startswith("fecha ≥ "))
    page.wait_for_selector(f'{BOARD}[data-id="{view_id}"].is-selected')   # the view's node: the rows leaving it
    assert pipeline(app, case_id) == before
    # Save as step: one Filter right after the view
    made = save(page, app, case_id, table)
    assert made["params"] == {"where": {"all": [{"col": "fecha", "op": ">=", "value": first.isoformat()}, {"col": "fecha", "op": "<", "value": end.isoformat()}]}, "mode": "keep"}
    steps = steps_of(app, case_id, table)
    assert [s["id"] for s in steps[-2:]] == [view_id, made["id"]]
    page.wait_for_selector(f'{BOARD}[data-id="{made["id"]}"].is-selected')
    rows_shown(page, kept)
    undo(page, app, case_id, table, base + 1, N)
    # Remove of the same bars: the other rows
    page.locator(f'{BOARD}[data-id="{view_id}"] .pb-title').click()
    page.wait_for_selector(f'{scope} .bd-hist[data-ready="true"]')
    bars.nth(1).click()
    bars.nth(4).click(modifiers=["Shift"])
    page.locator(f'{scope} .bd-mark [data-act="remove"]').click()
    shown(page, N - kept)
    assert len(steps_of(app, case_id, table)) == base + 1


# ---- the column facts -------------------------------------------------------------------------------------------------

def test_the_column_facts_keep_ticked_values_and_a_picked_range(app, page, market):
    case_id, table, base = market
    before = pipeline(app, case_id)
    page.click('.dt-head [data-act="facts"]')
    header(page, "ciudad").locator(".cd-head-name").click()
    facts = page.locator("aside.dt-facts")
    for city in ("Vigo", "Bilbao"):
        facts.locator(".dp-value-main", has=page.locator(".dp-value-text", has_text=re.compile(f"^{city}$"))).click()
    facts.locator('.dp-values-bar [data-act="keep"]').click()
    has_chips(page, "ciudad In (Vigo, Bilbao)")
    shown(page, count(lambda r: r["ciudad"] in ("Vigo", "Bilbao")))
    assert pipeline(app, case_id) == before

    # the histogram of a number column, of the rows shown: a drag picks bars, Remove takes them out too
    header(page, "peso").locator(".cd-head-name").click()
    hist = facts.locator(".dp-hist")
    hist.wait_for()
    shown_rows = {"col": "ciudad", "op": "in", "value": ["Vigo", "Bilbao"]}
    after = app.call("POST", f"/api/cases/{case_id}/nodes/{table}/profile", {"filter": shown_rows})
    bins = next(c for c in after["columns"] if c["name"] == "peso")["hist"]
    assert len(bins) >= 3
    page.wait_for_function("(n) => document.querySelectorAll('aside.dt-facts .dp-hist-bar').length === n", arg=len(bins))
    bar = facts.locator(".dp-hist-bar")
    one, two = bar.nth(0).bounding_box(), bar.nth(1).bounding_box()
    page.mouse.move(one["x"] + one["width"] / 2, one["y"] + one["height"] - 2)
    page.mouse.down()
    page.mouse.move(two["x"] + two["width"] / 2, two["y"] + two["height"] - 2, steps=3)
    page.mouse.up()
    facts.locator('.dp-hist-mark [data-act="remove"]').click()
    low, high = bins[0]["lo"], bins[1]["hi"]
    shown(page, count(lambda r: r["ciudad"] in ("Vigo", "Bilbao") and not (r["peso"] is not None and low <= r["peso"] < high)))
    until(lambda: len(chips(page)) == 2)
    assert pipeline(app, case_id) == before


# ---- the chips follow the selected node -----------------------------------------------------------------------------

def test_chips_follow_the_selected_node_and_grey_out_where_a_column_is_missing(app, page, market):
    case_id, table, base = market
    # a step that drops ciudad, added by the API (the pipeline is the test's own here)
    app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": "drop_columns", "params": {"cols": ["ciudad"]}})
    dropped = steps_of(app, case_id, table)[-1]["id"]
    page.reload()
    page.wait_for_selector(".dv-preview .ag-row .ag-cell")
    page.wait_for_function("() => ![...document.querySelectorAll('.dv-preview .cd-head-name')].some((el) => el.textContent === 'ciudad')")
    # the node before the drop: ciudad is there
    if base:
        page.locator(f'{BOARD}[data-id="{steps_of(app, case_id, table)[base - 1]["id"]}"] .pb-title').click()
    else:
        page.locator('.pp-start .pb-title, li.fg-node[data-id="start"] .pb-title').first.click()
    header(page, "ciudad").wait_for()
    page.wait_for_load_state("networkidle")
    before = pipeline(app, case_id)
    pop = open_filter(page, "ciudad")
    value_row(pop, "Vigo").locator("input").check()
    pop.locator('[data-act="keep"]').click()
    pop = open_filter(page, "mesa")
    pop.locator(".cf-bars .cf-bar").first.wait_for()
    pop.locator('input[aria-label="Max"]').fill("3")
    pop.locator('[data-act="keep"]').click()
    has_chips(page, "ciudad In (Vigo)", "mesa ≤ 3")
    shown(page, count(lambda r: r["ciudad"] == "Vigo" and r["mesa"] <= 3))
    # End: no ciudad there; its chip is greyed and left out, the other one applies
    page.locator(f'{BOARD}[data-id="{dropped}"] .pb-title').click()
    page.wait_for_selector('.dt-filters .dt-chip.is-off[aria-disabled="true"][data-col="ciudad"]')
    assert page.locator('.dt-filters .dt-chip[data-col="mesa"]').get_attribute("class").split().count("is-off") == 0
    assert "No column ciudad here" in page.locator('.dt-filters .dt-chip[data-col="ciudad"]').get_attribute("title")
    shown(page, count(lambda r: r["mesa"] <= 3))
    shot(page, "chips-greyed")
    # Save as step here takes only the chip that applies; the greyed one stays
    steps_before = steps_of(app, case_id, table)
    page.locator('.dt-filters [data-act="save-step"]').click()
    until(lambda: len(steps_of(app, case_id, table)) == len(steps_before) + 1)
    made = new_step(app, case_id, table, steps_before)
    assert made["params"] == {"where": {"col": "mesa", "op": "between", "value": [None, 3]}, "mode": "keep"}
    assert [s["id"] for s in steps_of(app, case_id, table)][-2:] == [dropped, made["id"]]
    has_chips(page, "ciudad In (Vigo)")
    page.wait_for_selector('.dt-filters .dt-chip.is-off[data-col="ciudad"]')
    assert page.locator('.dt-filters [data-act="save-step"]').is_disabled()
    # back before the drop, it applies again
    if base:
        page.locator(f'{BOARD}[data-id="{steps_of(app, case_id, table)[base - 1]["id"]}"] .pb-title').click()
    else:
        page.locator('li.fg-node[data-id="start"] .pb-title').first.click()
    page.wait_for_selector('.dt-filters .dt-chip[data-col="ciudad"]:not(.is-off)')
    shown(page, count(lambda r: r["ciudad"] == "Vigo"))
    assert pipeline(app, case_id)[0] != before[0]   # (the saved step changed it, once)


# ---- the Map view -----------------------------------------------------------------------------------------------------

def test_the_column_filter_works_in_the_map_view(app, page, market):
    case_id, table, base = market
    page.locator('.dv-bar .ui-seg-item[aria-label="Map"], .dv-bar button:has-text("Map")').first.click()
    page.wait_for_selector('section.dv-path[data-view="map"]')
    page.wait_for_load_state("networkidle")
    before = pipeline(app, case_id)
    pop = open_filter(page, "mesa")
    pop.locator(".cf-bars .cf-bar").first.wait_for()
    pop.locator('input[aria-label="Max"]').fill("3")
    pop.locator('[data-act="keep"]').click()
    has_chips(page, "mesa ≤ 3")
    shown(page, count(lambda r: r["mesa"] <= 3))
    # the rows drawn are those rows: every mesa shown is 3 or less
    page.wait_for_function("""() => {
      const cells = [...document.querySelectorAll('.dv-preview .ag-center-cols-container .ag-row .ag-cell[col-id="c0"]')];
      return cells.length > 0 && cells.every((el) => Number(el.textContent) <= 3);
    }""")
    assert pipeline(app, case_id) == before
    page.wait_for_selector('section.dv-path[data-view="map"]')
    shot(page, "map-filter")
    made = save(page, app, case_id, table)
    assert made["params"] == {"where": {"col": "mesa", "op": "between", "value": [None, 3]}, "mode": "keep"}
    page.wait_for_selector(f'li.mc[data-id="{made["id"]}"]')   # the step shows as a cell
    page.wait_for_selector('section.dv-path[data-view="map"]')
    rows_shown(page, count(lambda r: r["mesa"] <= 3))
    page.locator(".dv-graph").click(position={"x": 5, "y": 5})
    page.keyboard.press(UNDO)
    until(lambda: len(steps_of(app, case_id, table)) == base)
    page.wait_for_selector(f'li.mc[data-id="{made["id"]}"]', state="detached")


# ---- screenshots (only with FILTER_SHOTS=<folder>) ------------------------------------------------------------------

@pytest.mark.skipif(not SHOTS, reason="screenshots only with FILTER_SHOTS=<folder>")
@pytest.mark.parametrize("width,dark", [(1440, False), (1440, True), (1100, False), (1100, True)])
def test_screenshots(app, browser, new_page, width, dark):
    context = browser.new_context(viewport={"width": width, "height": 860}, color_scheme="dark" if dark else "light")
    try:
        page = new_page(dark, context=context)
        case_id, table, base = open_market(app, page)
        tag = f"{width}-{'dark' if dark else 'light'}"
        # the popover, then three chips
        pop = open_filter(page, "ciudad")
        value_row(pop, "Málaga").locator("input").check()
        value_row(pop, "Córdoba, Andalucía").locator("input").check()
        page.wait_for_timeout(150)
        page.screenshot(path=str(SHOTS / f"popover-ciudad-{tag}.png"))
        pop.locator('[data-act="keep"]').click()
        pop = open_filter(page, "peso")
        bars = pop.locator(".cf-bar")
        bars.first.wait_for()
        bars.nth(2).click()
        bars.nth(9).click(modifiers=["Shift"])
        page.wait_for_timeout(150)
        page.screenshot(path=str(SHOTS / f"popover-peso-{tag}.png"))
        pop.locator('[data-act="keep"]').click()
        pop = open_filter(page, "activo")
        value_row(pop, "No").locator("input").check()
        pop.locator('[data-act="remove"]').click()
        until(lambda: len(chips(page)) == 3)
        page.wait_for_selector(".dt-filters .dt-filters-n b")
        page.wait_for_timeout(200)
        page.screenshot(path=str(SHOTS / f"chips-{tag}.png"))
        # a histogram selection in both layouts
        view_id, scope = add_view(page, app, case_id, table, "histogram", "histogram")
        pick_column(page, scope, "Column", "peso")
        page.wait_for_selector(f'{scope} .bd-hist[data-ready="true"] .bh-bar')
        hbars = page.locator(f"{scope} .bh-bar")
        hbars.nth(1).click()
        hbars.nth(3).click(modifiers=["Shift"])
        page.wait_for_timeout(200)
        page.screenshot(path=str(SHOTS / f"histogram-horizontal-{tag}.png"))
        page.locator(f'{scope} .bd-mark [data-act="keep"]').click()
        until(lambda: len(chips(page)) == 4)
        page.wait_for_timeout(200)
        page.screenshot(path=str(SHOTS / f"histogram-chip-horizontal-{tag}.png"))
        page.click('.dv-layout-switch [role="radio"][aria-label="Vertical"]')
        card = f'li.fv-card[data-id="{view_id}"]'
        page.wait_for_selector(f'{card} .bd-hist[data-ready="true"] .bh-bar')
        vbars = page.locator(f"{card} .bh-bar")
        vbars.nth(5).click()
        vbars.nth(7).click(modifiers=["Shift"])
        page.wait_for_timeout(250)
        page.screenshot(path=str(SHOTS / f"histogram-vertical-{tag}.png"))
        page.locator(f'{card} .bd-mark [data-act="keep"]').click()
        until(lambda: len(chips(page)) == 5)
        page.wait_for_timeout(250)
        page.screenshot(path=str(SHOTS / f"histogram-chip-vertical-{tag}.png"))
        page.click('.dv-layout-switch [role="radio"][aria-label="Horizontal"]')
    finally:
        context.close()
