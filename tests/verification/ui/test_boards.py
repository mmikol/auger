"""The view nodes of the Flow graph, each built by clicking on the sample case (shipments), with the numbers on
screen checked against the API read at the same step. A view node is drawn in the graph (`li.pb[data-id]`); its
body (chart, histogram, pivot, stats, table) is drawn in the editor beside the graph while it is selected
(`aside.fe[data-id]`). Keep / Remove inside it add a preview filter chip (SPEC 37: only the table below changes);
Save as step then adds the Filter node right after it, which is then the selected one.

Histogram: bands of a number, bars per value of a text, several bars selected by clicks and by a drag, Keep,
and two spellings merged into one. Pivot table: rows, across, two numbers, totals, a sort, shading, a cell
kept, Copy, CSV and "Continue with this table". Stats: the numbers of every column, a histogram offered by
a column's name, columns removed. Table: a few columns in place, a value kept. Chart: all nine types draw,
and a bar is kept. The add menu: its groups, its search words, the boards used last, and what a column's
header offers by type."""

from __future__ import annotations

import re
import time

import pytest

from tests.verification.ui.chips import chip_count, kept_as_chip, save_as_step

BOARD = "li.pb[data-op]"
UNDO = "ControlOrMeta+z"
ROWS = 24070


@pytest.fixture
def case_id(app):
    return app.sample_case()


def until(check, timeout: float = 15.0, every: float = 0.05):
    end = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError("still not true after %.0f s" % timeout)
        time.sleep(every)


def open_path(page, app, case_id: str) -> str:
    page.goto(f"{app.base}/#/c/{case_id}")
    page.wait_for_selector(".ag-row .ag-cell")
    assert page.locator(".dv-bar .dt-name").inner_text().strip() == "shipments"
    return page.url.rsplit("/", 1)[1]


def steps(app, case_id: str, table: str) -> list[dict]:
    return app.get(case_id, "/state?wait=1")["recipe"]["nodes"][table]["steps"]


def read(app, case_id: str, table: str, what: str, body: dict) -> dict:
    return app.call("POST", f"/api/cases/{case_id}/nodes/{table}/{what}", body)


def matched(app, case_id: str, table: str, where: dict, at: str | None = None) -> int:
    return read(app, case_id, table, "rows", {"offset": 0, "limit": 0, "filter": where, "at": at})["matched"]


def ops(page) -> list[str]:
    return page.locator(BOARD).evaluate_all("els => els.map((el) => el.dataset.op)")


def shows(page, at: str, rows: str) -> None:
    page.wait_for_function("([at, rows]) => document.querySelector('.dt-at')?.textContent === at && document.querySelector('.dt-size')?.textContent.startsWith(rows)",
                           arg=[at, rows])


def add(page, word: str, at: str = "end") -> None:
    """Open the add menu at a place, type, take the first match."""
    page.click(f'.pp-add[data-at="{at}"]')
    box = page.locator(".dv-ops-body input")
    box.fill(word)
    page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
    box.press("Enter")


def editor(step_id: str) -> str:
    """The editor beside the graph while that node is selected: where a view's body is drawn."""
    return f'aside.fe[data-id="{step_id}"]'


def view(page, step_id: str) -> str:
    """Select a view node in the graph (a click on its name): the selector of its body's scope, the editor."""
    page.locator(f'li.pb[data-id="{step_id}"] .pb-title').click()
    page.wait_for_selector(f'li.pb[data-id="{step_id}"].is-selected')
    page.wait_for_selector(f"{editor(step_id)} .pb-body")
    return editor(step_id)


def add_board(page, app, case_id: str, table: str, word: str, kind: str) -> tuple[str, str]:
    """Add a view node at the end of the graph: (its step id, the selector of its editor)."""
    before = len(steps(app, case_id, table))
    add(page, word)
    page.wait_for_selector(f'{BOARD}[data-op="view.{kind}"].is-selected')
    page.wait_for_selector(f'aside.fe[data-op="view.{kind}"] .pb-body')
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == before + 1 and now)
    assert listed[-1]["op"] == "view" and listed[-1]["params"]["type"] == kind
    return listed[-1]["id"], editor(listed[-1]["id"])


def undo_to(page, app, case_id: str, table: str, count: int, step_id: str) -> None:
    """Undo the node a view just added and select the view again (the selection let go of the node that went).
    The new node's form, open beside the graph, has had its preview first: one sent while the Undo is on its way
    reads a step that is gone (a 404 nobody sees, .build/defects-close.md 5)."""
    page.wait_for_load_state("networkidle")
    page.keyboard.press(UNDO)
    until(lambda: len(steps(app, case_id, table)) == count)
    view(page, step_id)


def pick_column(page, scope: str, label: str, name: str) -> None:
    page.click(f'{scope} input[aria-label="{label}"]')
    page.keyboard.type(name)
    page.locator(".ui-option", has=page.locator(".ui-option-label", has_text=re.compile(f"^{re.escape(name)}$"))).click()


def saved_spec(app, case_id: str, table: str, step_id: str) -> dict:
    return next(step for step in steps(app, case_id, table) if step["id"] == step_id)["params"]["spec"]


def bars(page, board: str) -> list[tuple[str, int]]:
    page.wait_for_selector(f'{board} .bd-hist[data-ready="true"]')
    found = page.locator(f"{board} .bh-bar").evaluate_all("els => els.map((el) => [el.dataset.label, el.querySelector('.bh-n').textContent])")
    return [(label, int(n.replace(",", ""))) for label, n in found]


def number(text: str) -> float | None:
    return float(text.replace(",", "")) if text.strip() else None


def test_a_histogram_of_a_number_and_of_a_text_selects_bars_keeps_them_and_merges_two_spellings(app, page, case_id):
    table = open_path(page, app, case_id)
    n = len(steps(app, case_id, table))
    hist_id, hist = add_board(page, app, case_id, table, "histogram", "histogram")
    assert page.locator(f"{hist} .bd-note").inner_text() == "Pick a column"

    # a number: bands, as many as asked for
    pick_column(page, hist, "Column", "weight")
    want = read(app, case_id, table, "histogram", {"col": "weight", "bins": 20, "at": hist_id})
    assert want["kind"] == "bands" and sum(bar["n"] for bar in want["bars"]) + want["blank"] == ROWS
    until(lambda: bars(page, hist) == [(bar["label"], bar["n"]) for bar in want["bars"]])
    assert page.locator(f"{hist} .bd-count").inner_text() == "24,070 rows"
    page.fill(f'{hist} input[aria-label="Bands"]', "6")
    six = read(app, case_id, table, "histogram", {"col": "weight", "bins": 6, "at": hist_id})
    until(lambda: bars(page, hist) == [(bar["label"], bar["n"]) for bar in six["bars"]])
    assert len(six["bars"]) < len(want["bars"])
    until(lambda: saved_spec(app, case_id, table, hist_id).get("bins") == 6)

    # a drag across three bars selects the three; Keep puts a filter board right below
    first, third = page.locator(f"{hist} .bh-bar").nth(0).bounding_box(), page.locator(f"{hist} .bh-bar").nth(2).bounding_box()
    page.mouse.move(first["x"] + first["width"] / 2, first["y"] + first["height"] / 2)
    page.mouse.down()
    page.mouse.move(third["x"] + 2, third["y"] + third["height"] / 2)
    page.mouse.move(third["x"] + third["width"] / 2, third["y"] + third["height"] / 2)
    page.mouse.up()
    page.wait_for_function("document.querySelectorAll('.bh-bar.is-picked').length === 3")
    kept = sum(bar["n"] for bar in six["bars"][:3])
    assert page.locator(f"{hist} .bd-mark-name").inner_text() == f"3 bars · {kept:,} rows"
    page.click(f'{hist} [data-act="keep"]')
    kept_as_chip(page, lambda: len(steps(app, case_id, table)), n + 1)   # only the table below: no node yet
    chip_count(page, kept, ROWS)
    save_as_step(page)
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 2 and now)
    assert [step["op"] for step in listed[-2:]] == ["view", "filter"]
    # three neighbouring bands are one band, [lo of the first, hi of the third): the same rows (chip-logic.js mergeBands)
    assert listed[-1]["params"] == {"where": {"all": [six["bars"][0]["filter"]["all"][0], six["bars"][2]["filter"]["all"][1]]}, "mode": "keep"}
    shows(page, f"after {n + 2} · Filter", f"{kept:,} × 15")
    # the filter is the selected node now, right after the histogram: the editor shows it, its form one click away
    assert page.locator(BOARD).evaluate_all("els => els.map((el) => el.dataset.id)")[-2:] == [hist_id, listed[-1]["id"]]
    page.wait_for_selector(f'{editor(listed[-1]["id"])} [data-act="edit"]')
    assert page.locator(f'{editor(listed[-1]["id"])} form').count() == 0
    view(page, hist_id)
    assert bars(page, hist) == [(bar["label"], bar["n"]) for bar in six["bars"]]   # the view before reads the rows before the filter
    undo_to(page, app, case_id, table, n + 1, hist_id)

    # a text: one bar per value, the most common first; the rest as "Other"
    pick_column(page, hist, "Column", "carrier")
    values = read(app, case_id, table, "histogram", {"col": "carrier", "how": "values", "top": 20, "at": hist_id})
    assert values["kind"] == "values"
    until(lambda: bars(page, hist) == [(bar["label"], bar["n"]) for bar in values["bars"]])
    page.fill(f'{hist} input[aria-label="Top"]', "3")
    until(lambda: [label for label, _ in bars(page, hist)] == [bar["label"] for bar in values["bars"][:3]] + ["Other"])
    page.fill(f'{hist} input[aria-label="Top"]', "20")
    until(lambda: len(bars(page, hist)) == len(values["bars"]))

    # two spellings, clicked one after the other: Keep them, then merge them
    count = dict(bars(page, hist))
    for name in ("Summit Parcel", "Summit parcel"):
        page.click(f'{hist} .bh-bar[data-label="{name}"]')
    both = count["Summit Parcel"] + count["Summit parcel"]
    assert page.locator(f"{hist} .bd-mark-name").inner_text() == f"2 bars · {both:,} rows"
    page.click(f'{hist} [data-act="keep"]')
    kept_as_chip(page, lambda: len(steps(app, case_id, table)), n + 1)
    chip_count(page, both, ROWS)
    save_as_step(page)
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 2 and now)
    assert listed[-1]["params"] == {"where": {"col": "carrier", "op": "in", "value": ["Summit Parcel", "Summit parcel"]}, "mode": "keep"}
    shows(page, f"after {n + 2} · Filter", f"{both:,} × 15")
    undo_to(page, app, case_id, table, n + 1, hist_id)

    for name in ("Summit Parcel", "Summit parcel"):
        page.click(f'{hist} .bh-bar[data-label="{name}"]')
    page.click(f'{hist} [data-act="merge"]')
    assert page.input_value(f'{hist} .bh-merge input') == "Summit Parcel"
    page.click(f'{hist} [data-act="merge-apply"]')
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 2 and now)
    assert listed[-1]["op"] == "map_values" and listed[-1]["params"] == {"col": "carrier", "map": {"Summit parcel": "Summit Parcel"}}
    assert matched(app, case_id, table, {"col": "carrier", "op": "=", "value": "Summit Parcel"}) == both
    shows(page, f"after {n + 2} · Map values", "24,070 × 15")
    undo_to(page, app, case_id, table, n + 1, hist_id)

    # dates: one bar per week, or per month
    pick_column(page, hist, "Column", "ship_date")
    weeks = read(app, case_id, table, "histogram", {"col": "ship_date", "at": hist_id})
    assert weeks["kind"] == "dates"
    until(lambda: bars(page, hist) == [(bar["label"], bar["n"]) for bar in weeks["bars"]])
    page.select_option(f'{hist} select[aria-label="Dates by"]', label="Month")
    months = read(app, case_id, table, "histogram", {"col": "ship_date", "grain": "month", "at": hist_id})
    until(lambda: bars(page, hist) == [(bar["label"], bar["n"]) for bar in months["bars"]])
    # a reload brings the view back as it was left
    until(lambda: saved_spec(app, case_id, table, hist_id).get("grain") == "month")
    page.reload()
    page.wait_for_selector(".ag-row .ag-cell")
    view(page, hist_id)
    until(lambda: bars(page, hist) == [(bar["label"], bar["n"]) for bar in months["bars"]])


def grid_of(page, board: str) -> tuple[list[str], list[list[str]]]:
    page.wait_for_selector(f'{board} .bd-pivot[data-ready="true"]')
    return page.evaluate("""(board) => {
      const grid = document.querySelector(`${board} .bp-grid`);
      return [[...grid.querySelectorAll('thead th')].map((th) => th.textContent.replace(/ [↑↓]$/, '')),
              [...grid.querySelectorAll('tbody tr')].map((tr) => [...tr.children].map((cell) => cell.textContent))];
    }""", board)


def test_a_pivot_board_is_built_sorted_shaded_a_cell_is_kept_and_it_continues_as_a_table(app, page, case_id):
    page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    table = open_path(page, app, case_id)
    n = len(steps(app, case_id, table))
    pivot_id, pivot = add_board(page, app, case_id, table, "pivot table", "pivot")
    assert grid_of(page, pivot) == [["count"], [["24,070"]]]   # nothing picked yet: the count of the rows (SPEC 31 names)

    pick_column(page, pivot, "Rows", "carrier")
    page.click(f"{pivot} .fe-title")   # closes the list
    pick_column(page, pivot, "Across", "service_level")
    page.click(f'{pivot} [data-act="add-value"]')
    pick_column(page, pivot, "Value 2", "units")
    page.get_by_label("Total row").check()
    page.get_by_label("Total column").check()
    spec = {"rows": [{"col": "carrier"}], "across": {"col": "service_level"}, "values": [{"agg": "count"}, {"agg": "sum", "col": "units"}],
            "show": "value", "total_row": True, "total_col": True}
    want = read(app, case_id, table, "pivot", {"spec": spec, "at": pivot_id})
    assert want["count"] == 8 and want["total_row"] and want["rows"][-1][1:4] == ["Total", 7198, 16872]

    def same_numbers() -> bool:
        _, body = grid_of(page, pivot)
        return [[row[0], *[number(cell) for cell in row[1:]]] for row in body] == [[row[1], *row[2:]] for row in want["rows"]]

    until(same_numbers)
    header, body = grid_of(page, pivot)
    assert header == ["carrier", "Express · count", "Ground · count", "Total · count", "Express · sum_units", "Ground · sum_units", "Total · sum_units"]
    assert page.locator(f"{pivot} .bd-count").inner_text() == "8 × 7"
    assert page.locator(f"{pivot} tr.is-total").count() == 1
    until(lambda: saved_spec(app, case_id, table, pivot_id).get("total_col") is True)
    assert {key: saved_spec(app, case_id, table, pivot_id)[key] for key in ("rows", "across")} == {"rows": spec["rows"], "across": spec["across"]}

    # a click on a column's name sorts by it: largest first, then smallest first; the total row stays last
    page.click(f'{pivot} th.bp-head[data-name="Express - count"] button')
    by_express = sorted((row for row in want["rows"][:-1]), key=lambda row: -row[2])
    until(lambda: [row[0] for row in grid_of(page, pivot)[1]] == [row[1] for row in by_express] + ["Total"])
    page.click(f'{pivot} th.bp-head[data-name="Express - count"] button')
    until(lambda: [row[0] for row in grid_of(page, pivot)[1]] == [row[1] for row in reversed(by_express)] + ["Total"])

    # shading: the largest count is the darkest, the totals have none
    page.locator(f"{pivot} .bp-wells").get_by_label("Shading").check()
    page.wait_for_function("(board) => [...document.querySelectorAll(`${board} td.bp-cell`)].some((td) => td.style.background)", arg=pivot)
    shaded = page.evaluate("(board) => [...document.querySelectorAll(`${board} tr.is-total td`)].filter((td) => td.style.background).length", pivot)
    assert shaded == 0

    # a cell: BlueLine Express by Express, Keep
    blue = next(row for row in want["rows"] if row[1] == "BlueLine Express")
    page.click(f'{pivot} td.bp-cell[data-row="{blue[0]}"][data-col="Express - count"]')
    page.wait_for_selector(f"{pivot} td.bp-cell.is-picked")
    assert page.locator(f"{pivot} .bd-mark-name").inner_text() == "1 selected"
    page.click(f'{pivot} [data-act="keep"]')
    kept_as_chip(page, lambda: len(steps(app, case_id, table)), n + 1)
    chip_count(page, blue[2], ROWS)
    save_as_step(page)
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 2 and now)
    cell = {"all": [{"col": "carrier", "op": "=", "value": "BlueLine Express"}, {"col": "service_level", "op": "=", "value": "Express"}]}
    assert listed[-1]["op"] == "filter" and listed[-1]["params"] == {"where": cell, "mode": "keep"}
    shows(page, f"after {n + 2} · Filter", f"{blue[2]:,} × 15")
    assert blue[2] == 1901
    undo_to(page, app, case_id, table, n + 1, pivot_id)

    # Copy and CSV hand out the grid as it stands
    header, body = grid_of(page, pivot)
    page.click(f'{pivot} [data-act="copy"]')
    copied = until(lambda: page.evaluate("navigator.clipboard.readText()"))
    lines = [line.split("\t") for line in copied.split("\n")]
    assert lines[0] == header and len(lines) == 10 and [line[0] for line in lines[1:]] == [row[0] for row in body]
    assert [int(cell) for cell in lines[-1][1:]] == want["rows"][-1][2:]
    with page.expect_download() as saved:
        page.click(f'{pivot} [data-act="csv"]')
    assert saved.value.suggested_filename == "carrier × service_level.csv"
    raw = open(saved.value.path(), "rb").read()
    assert raw.startswith(b"\xef\xbb\xbf")  # a byte-order mark: a spreadsheet reads every script (H39)
    text = raw.decode("utf-8-sig")
    assert text.split("\r\n")[0] == ",".join(header) and text.split("\r\n")[-2] == "Total," + ",".join(str(value) for value in want["rows"][-1][2:])

    # Continue with this table: the pivot is a table of its own, made from the rows at this board
    page.click(f'{pivot} [data-act="continue"]')
    page.wait_for_function("document.querySelector('.dv-bar .dt-name')?.textContent.trim() !== 'shipments'")
    made = page.url.rsplit("/", 1)[1]
    node = app.get(case_id, "/state?wait=1")["recipe"]["nodes"][made]
    assert node["kind"] == "pivot" and node["inputs"] == [table] and node["at"] == [pivot_id] and node["params"] == want["table"]["params"]
    shows(page, "End", "9 × 7")
    # in the graph of the new table the table it reads stands before its start; a click on it goes there
    page.click(f'li.fg-table.fg-in[data-table="{table}"]')
    page.wait_for_function("document.querySelector('.dv-bar .dt-name')?.textContent.trim() === 'shipments'")
    # there the new table hangs from the pivot node (one column to its right, under the chain)
    link = page.locator(f'li.fg-table.fg-out[data-table="{made}"]')
    link.wait_for()
    hangs = page.evaluate("""([pivot, made]) => {
      const box = (s) => document.querySelector(s).getBoundingClientRect();
      const p = box(`li.pb[data-id="${pivot}"]`), o = box(`li.fg-table.fg-out[data-table="${made}"]`), e = box('li.pp-end');
      return { right: o.left > p.right, under: o.top > p.bottom, column: Math.round(o.left) === Math.round(e.left) };
    }""", [pivot_id, made])
    assert hangs == {"right": True, "under": True, "column": True}
    link.click()
    page.wait_for_function("(name) => document.querySelector('.dv-bar .dt-name')?.textContent.trim() === name", arg=node["name"])
    page.keyboard.press(UNDO)
    until(lambda: made not in app.get(case_id, "/state?wait=1")["recipe"]["nodes"])


def test_a_pivot_shows_percentages_and_dates_by_month(app, page, case_id):
    table = open_path(page, app, case_id)
    pivot_id, pivot = add_board(page, app, case_id, table, "pivot table", "pivot")
    pick_column(page, pivot, "Rows", "ship_date")
    page.click(f"{pivot} .fe-title")
    pick_column(page, pivot, "Across", "service_level")
    page.select_option(f'{pivot} select[aria-label="Show as"]', label="% of row")
    spec = {"rows": [{"col": "ship_date", "grain": "month"}], "across": {"col": "service_level"}, "values": [{"agg": "count"}], "show": "row",
            "total_row": False, "total_col": False}
    want = read(app, case_id, table, "pivot", {"spec": spec, "at": pivot_id})
    assert len(want["rows"]) == 2 and all(abs(row[2] + row[3] - 100) < 1e-9 for row in want["rows"])

    def percents() -> bool:
        _, body = grid_of(page, pivot)
        return len(body) == 2 and all(cell.endswith("%") for row in body for cell in row[1:]) and \
            [[float(cell.rstrip("%")) for cell in row[1:]] for row in body] == [[round(value, 1) for value in row[2:]] for row in want["rows"]]

    until(percents)
    page.select_option(f'{pivot} select[aria-label="Dates by"]', label="Week")
    until(lambda: len(grid_of(page, pivot)[1]) == 8)
    assert saved_spec(app, case_id, table, pivot_id)["rows"] == [{"col": "ship_date", "grain": "week"}] or \
        until(lambda: saved_spec(app, case_id, table, pivot_id)["rows"] == [{"col": "ship_date", "grain": "week"}])


def test_stats_show_the_numbers_of_each_column_offer_a_histogram_and_remove_columns(app, page, case_id):
    table = open_path(page, app, case_id)
    n = len(steps(app, case_id, table))
    stats_id, stats = add_board(page, app, case_id, table, "stats", "stats")
    page.wait_for_selector(f'{stats} .bd-stats[data-ready="true"]')
    want = read(app, case_id, table, "stats", {"columns": None, "at": stats_id})
    assert len(want["rows"]) == 15
    found = page.evaluate("""(board) => [...document.querySelectorAll(`${board} tr.bs-row`)].map((tr) =>
      [tr.dataset.col, ...[...tr.querySelectorAll('td[data-stat]')].map((td) => td.textContent)])""", stats)
    assert [row[0] for row in found] == [row[1] for row in want["rows"]]
    assert page.locator(f"{stats} thead th").all_inner_texts() == ["Column", "Type", "Non-null", "Null", "Distinct", "Min", "Max", "Mean", "Q1",
                                                                  "Median", "Q3", "Mode"]
    for shown, row in zip(found, want["rows"]):
        assert [number(cell) for cell in shown[1:4]] == row[3:6], row[1]             # filled, blank, different values
        for cell, value in zip(shown[4:], row[6:]):
            if value is None:
                assert cell == "", row[1]
            elif isinstance(value, (int, float)):
                assert abs(number(cell) - value) <= max(0.01, abs(value) * 0.01), (row[1], cell, value)
            else:
                assert cell == str(value), row[1]
    weight = next(row for row in want["rows"] if row[1] == "weight")
    assert weight[3] == ROWS and weight[8] is not None and weight[10] is not None

    # a column's name: a histogram of it right below
    page.click(f'{stats} tr.bs-row[data-col="units"] .bs-name')
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 2 and now)
    assert listed[-1]["params"]["type"] == "histogram" and listed[-1]["params"]["spec"] == {"col": "units"}
    hist = editor(listed[-1]["id"])   # the new view is the selected node
    page.wait_for_selector(f'li.pb[data-id="{listed[-1]["id"]}"].is-selected')
    drawn = read(app, case_id, table, "histogram", {"col": "units", "bins": 20, "at": listed[-1]["id"]})
    until(lambda: bars(page, hist) == [(bar["label"], bar["n"]) for bar in drawn["bars"]])
    undo_to(page, app, case_id, table, n + 1, stats_id)

    # two columns selected, Remove: a Drop columns node right after it
    page.wait_for_selector(f'{stats} .bd-stats[data-ready="true"]')
    page.click(f'{stats} tr.bs-row[data-col="weight_uom"] td[data-stat="filled"]')
    page.click(f'{stats} tr.bs-row[data-col="status"] td[data-stat="filled"]')
    assert page.locator(f"{stats} .bd-mark-name").inner_text() == "2 columns"
    page.click(f'{stats} [data-act="remove"]')
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 2 and now)
    assert listed[-1]["op"] == "drop_columns" and listed[-1]["params"] == {"cols": ["weight_uom", "status"]}
    shows(page, f"after {n + 2} · Drop columns", "24,070 × 13")
    view(page, stats_id)
    page.wait_for_selector(f'{stats} .bd-stats[data-ready="true"]')
    assert page.locator(f"{stats} tr.bs-row").count() == 15   # the view reads the rows before the node after it
    undo_to(page, app, case_id, table, n + 1, stats_id)

    # only some columns
    pick_column(page, stats, "Columns", "units")
    page.wait_for_function("(board) => document.querySelectorAll(`${board} tr.bs-row`).length === 1", arg=stats)
    until(lambda: saved_spec(app, case_id, table, stats_id) == {"columns": ["units"]})


def test_a_table_board_shows_a_few_columns_in_place_and_keeps_a_value(app, page, case_id):
    table = open_path(page, app, case_id)
    n = len(steps(app, case_id, table))
    board_id, board = add_board(page, app, case_id, table, "table", "table")
    page.wait_for_selector(f'{board} .bd-rows[data-ready="true"]')
    assert page.locator(f"{board} .bt-grid thead th").count() == 15 and page.locator(f"{board} .bt-grid tbody tr").count() == 20
    assert page.locator(f"{board} .bd-count").inner_text() == "20 of 24,070"
    for name in ("carrier", "units"):
        pick_column(page, board, "Columns", name)
    page.click(f"{board} .fe-title")
    page.wait_for_function("(board) => document.querySelectorAll(`${board} .bt-grid thead th`).length === 2", arg=board)
    want = read(app, case_id, table, "rows", {"offset": 0, "limit": 20, "at": board_id})
    names = [column["name"] for column in want["columns"]]
    at = [names.index("carrier") + 1, names.index("units") + 1]
    shown = page.evaluate("(board) => [...document.querySelectorAll(`${board} .bt-grid tbody tr`)].map((tr) => [...tr.children].map((td) => td.textContent))", board)
    assert shown == [[str(row[at[0]]), str(row[at[1]])] for row in want["rows"]]
    page.fill(f'{board} input[aria-label="Rows"]', "5")
    page.wait_for_function("(board) => document.querySelectorAll(`${board} .bt-grid tbody tr`).length === 5", arg=board)

    first = want["rows"][0][at[0]]
    page.locator(f'{board} td.bt-cell[data-col="carrier"]').first.click()
    assert page.locator(f"{board} .bd-mark-name").inner_text() == "1 selected"
    page.click(f'{board} [data-act="keep"]')
    kept_as_chip(page, lambda: len(steps(app, case_id, table)), n + 1)
    save_as_step(page)
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 2 and now)
    assert listed[-1]["params"] == {"where": {"col": "carrier", "op": "=", "value": first}, "mode": "keep"}
    rows = matched(app, case_id, table, {"col": "carrier", "op": "=", "value": first}, at=board_id)
    shows(page, f"after {n + 2} · Filter", f"{rows:,} × 15")
    page.keyboard.press(UNDO)
    until(lambda: len(steps(app, case_id, table)) == n + 1)


def test_all_nine_chart_types_draw_in_a_board_and_a_bar_is_kept(app, page, case_id):
    table = open_path(page, app, case_id)
    n = len(steps(app, case_id, table))
    # two columns selected in the preview fill the new chart: a text and a number make a bar chart
    header = lambda name: page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile(f"^{name}$")))  # noqa: E731
    header("carrier").click()
    header("units").click(modifiers=["ControlOrMeta"])
    chart_id, chart = add_board(page, app, case_id, table, "chart", "chart")
    page.wait_for_selector(f'{chart} .cp[data-ready="true"]')
    assert page.get_attribute(f'{chart} .cp-type[data-type="bar"]', "aria-pressed") == "true"
    assert page.input_value(f'{chart} input[aria-label="X"]') == "carrier" and page.input_value(f'{chart} input[aria-label="Y 1"]') == "units"

    types = page.locator(f"{chart} .cp-type").evaluate_all("els => els.map((el) => el.dataset.type)")
    assert types == ["bar", "stacked", "line", "area", "scatter", "hist", "box", "pie", "heatmap"]
    for kind in types[1:] + ["bar"]:
        page.click(f'{chart} .cp-type[data-type="{kind}"]')
        if kind == "scatter":
            pick_column(page, chart, "X", "weight")
        if kind == "heatmap":
            pick_column(page, chart, "X", "carrier")
            pick_column(page, chart, "Split", "service_level")
        page.wait_for_selector(f'{chart} .cp-type[data-type="{kind}"][aria-pressed="true"]')
        page.wait_for_function("""(chart) => document.querySelector(`${chart} .cp[data-ready="true"]`) && !document.querySelector(`${chart} .cp-note`)
          && document.querySelector(`${chart} .cp-stage canvas, ${chart} .cp-stage svg`)""", arg=chart)
        assert page.locator(f"{chart} .cp-well").count() >= 1, kind

    page.click(f'{chart} [data-act="clear"]')   # Start over: the chart of the two selected columns again
    page.wait_for_function("(chart) => document.querySelector(`${chart} input[aria-label=X]`).value === 'carrier' && !document.querySelector(`${chart} input[aria-label=Split]`).value", arg=chart)
    page.wait_for_selector(f'{chart} .cp[data-ready="true"]')
    page.focus(f"{chart} .cp-stage .cd-echart-canvas")
    page.keyboard.press("Home")
    page.keyboard.press("Enter")
    page.wait_for_selector(f"{chart} .cp-mark")
    carrier = page.inner_text(f"{chart} .cp-mark-name").split(": ", 1)[1]
    page.click(f'{chart} [data-act="keep"]')
    kept_as_chip(page, lambda: len(steps(app, case_id, table)), n + 1)
    save_as_step(page)
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 2 and now)
    assert listed[-1]["params"] == {"where": {"col": "carrier", "op": "=", "value": carrier}, "mode": "keep"}
    rows = matched(app, case_id, table, {"col": "carrier", "op": "=", "value": carrier}, at=chart_id)
    shows(page, f"after {n + 2} · Filter", f"{rows:,} × 15")
    page.keyboard.press(UNDO)
    until(lambda: len(steps(app, case_id, table)) == n + 1)


def test_the_add_menu_has_its_groups_finds_boards_by_other_words_and_keeps_the_ones_used_last(app, page, case_id):
    table = open_path(page, app, case_id)
    n = len(steps(app, case_id, table))
    page.click('.pp-add[data-at="end"]')
    page.wait_for_selector(".dv-ops-group")
    page.wait_for_selector(".ui-popover.dv-ops[data-side]")   # placed (a frame after it opened)
    groups = page.locator(".dv-ops-group").evaluate_all("els => els.map((el) => el.dataset.group)")
    assert groups == ["Show", "Rows", "Columns", "Text", "Clean", "Calculate", "Dates", "Across rows", "Reshape", "Combine", "Code"]   # the long groups are cut
    # the menu opens next to the + that was clicked, inside the window; the search box stays put while the list
    # under it scrolls, so the last group is reached whatever room the menu got (.build/defects-close.md 1)
    seen = page.evaluate("""() => {
      const plus = document.querySelector('.pp-add[data-at="end"]').getBoundingClientRect();
      const menu = document.querySelector('.ui-popover.dv-ops:popover-open').getBoundingClientRect();
      const list = document.querySelector('.dv-ops-list');
      const search = () => document.querySelector('.dv-ops-body input').getBoundingClientRect().top;
      const before = search();
      const code = document.querySelector('.dv-ops-group[data-group="Code"]');
      code.scrollIntoView({ block: 'nearest' });   // each group stands whole in one column (SPEC 31): the last one too
      const last = code.getBoundingClientRect(), shown = list.getBoundingClientRect();
      const bar = document.querySelector('.dv-bar').getBoundingClientRect();
      // beside the row of nodes the + sits on (SPEC 31): right under or over it, never over it
      const mid = (plus.top + plus.bottom) / 2;
      const row = [...document.querySelectorAll('.fg-node')].map((el) => el.getBoundingClientRect())
        .filter((r) => r.top <= mid && r.bottom >= mid && r.right >= menu.left && r.left <= menu.right);
      const top = Math.min(plus.top, ...row.map((r) => r.top)), bottom = Math.max(plus.bottom, ...row.map((r) => r.bottom));
      return { inside: menu.top >= 0 && menu.bottom <= innerHeight && menu.left >= 0 && menu.right <= innerWidth,
               near: row.every((r) => r.bottom <= menu.top || r.top >= menu.bottom) && (Math.abs(menu.top - bottom) <= 8 || Math.abs(menu.bottom - top) <= 8),
               below_bar: menu.top >= bar.bottom || menu.bottom <= plus.top,
               search_stays: Math.abs(search() - before) < 1,
               last_reached: last.top >= shown.top - 1 && last.bottom <= shown.bottom + 1 };
    }""")
    assert seen == {"inside": True, "near": True, "below_bar": True, "search_stays": True, "last_reached": True}, seen
    assert page.locator('.dv-ops-group[data-group="Show"] .dv-ops-name').all_inner_texts() == ["Chart", "Histogram", "Pivot table", "Stats", "Table", "Checks", "Note", "Metric"]
    assert page.locator(".dv-ops-name").evaluate_all("els => els.filter((el) => el.textContent.trim().split(/[\\s/]+/).length > 3).map((el) => el.textContent)") == []
    box = page.locator(".dv-ops-body input")
    words = {"rank": "op.rank", "lag": "op.shift", "percent": "op.share", "bin": "op.bands", "zscore": "op.scale", "dedupe": "op.dedupe",
             "vlookup": "kind.join", "pivot": "view.pivot", "group by": "kind.group"}
    for word, entry in words.items():
        box.fill(word)
        page.wait_for_function("(entry) => document.querySelectorAll('.dv-ops-group').length === 0 && document.querySelector('.dv-ops-item')?.dataset.entry === entry", arg=entry)
    box.fill("zscore")
    box.press("Enter")   # Enter adds the first match: its form opens where the + was
    page.wait_for_selector('.pb-draft form[aria-label="Normalize"]')
    assert page.locator("li.pb").evaluate_all("els => els.map((el) => el.dataset.id)")[-1] == "new"   # drawn where the + was
    page.click(".pb-draft .dp-form-foot >> text=Cancel")
    page.wait_for_selector(".pb-draft", state="detached")
    add(page, "stats")
    until(lambda: len(steps(app, case_id, table)) == n + 1)
    page.click('.pp-add[data-at="end"]')
    page.wait_for_selector('.dv-ops-group[data-group="Recent"]')
    assert page.locator(".dv-ops-group").first.get_attribute("data-group") == "Recent"
    assert page.locator('.dv-ops-group[data-group="Recent"] .dv-ops-name').all_inner_texts() == ["Stats", "Normalize"]
    page.keyboard.press("Escape")


def menu_of(page, name: str) -> list[str]:
    head = page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile(f"^{name}$")))
    page.wait_for_selector(".dt-grid .ag-header-cell")
    # The grid draws only the columns in sight, and a focused header (the one whose menu just closed) keeps itself in
    # sight: let go of it, scroll the grid sideways through its own scroll bar until the header is drawn, right-click it.
    for attempt in range(8):
        page.evaluate("document.activeElement && document.activeElement.blur()")
        if not head.count():
            page.evaluate("(left) => { for (const el of document.querySelectorAll('.dt-grid .ag-body-horizontal-scroll-viewport, .dt-grid .ag-center-cols-viewport')) el.scrollLeft = left; }",
                          0 if attempt % 2 == 0 else 99999)
        try:
            head.wait_for(timeout=1500)
            head.click(button="right", timeout=3000)
            break
        except Exception:   # not drawn on this side, or scrolled away again: the other side, or once more
            continue
    menu = page.locator(f'.ui-menu[aria-label="Column {name}"]')
    menu.wait_for()
    return [text.strip() for text in menu.locator("[role^=menuitem]").all_inner_texts()]


def test_a_column_header_offers_the_boards_that_fit_its_type_and_puts_them_below_the_selected_board(app, page, case_id):
    table = open_path(page, app, case_id)
    n = len(steps(app, case_id, table))
    common = ["Filter", "Rename columns", "Cast type", "Fill nulls", "Pivot table", "Computed column", "Remove"]
    number = menu_of(page, "units")
    assert number[2:] == ["Histogram", "Chart", "Bin", "Rank", "Cumulative sum", "Percent of total", "Round", *common]
    page.keyboard.press("Escape")
    assert menu_of(page, "ship_date")[2:] == ["Histogram", "Date part", "Date difference", "Chart", *common]   # agent page: dates too
    page.keyboard.press("Escape")
    assert menu_of(page, "carrier")[2:] == ["Histogram", "Chart", "Map values", "Replace", "Split column", "Substring", *common]

    # a histogram of the column, at once, at the end of the path
    page.get_by_role("menuitem", name="Histogram").click()
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 1 and now)
    assert listed[-1]["params"]["type"] == "histogram" and listed[-1]["params"]["spec"] == {"col": "carrier"}
    hist = editor(listed[-1]["id"])   # the new view is selected, its body in the editor
    assert len(bars(page, hist)) == 8

    # with the first node selected, a step from a header goes right after it, filled in for the column
    first = steps(app, case_id, table)[0]["id"]
    page.click(f'li.pb[data-id="{first}"] .pb-title')
    page.wait_for_selector(f'li.pb[data-id="{first}"].is-selected')
    menu_of(page, "units")
    page.get_by_role("menuitem", name="Rank").click()
    form = page.locator(".pb-draft .dp-form")
    form.wait_for()
    assert page.locator("li.pb").evaluate_all("els => els.map((el) => el.dataset.id)").index("new") == 2   # source, first board, the new one
    assert page.input_value('.pb-draft input[aria-label="By"]') == "units"
    page.wait_for_function("document.querySelector('.dp-preview-head')?.textContent.startsWith('Adds ')")
    form.get_by_role("button", name=re.compile("^Apply")).click()
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 2 and now)
    assert [step["op"] for step in listed[:2]] == [listed[0]["op"], "rank"]
    page.wait_for_load_state("networkidle")   # the rows of the new board have arrived: an Undo sent before them leaves a read of a step that is gone
    page.keyboard.press(UNDO)
    until(lambda: len(steps(app, case_id, table)) == n + 1)

    # a chart over time from a date's header
    page.click(".pp-end")
    menu_of(page, "ship_date")
    page.get_by_role("menuitem", name="Chart", exact=True).click()
    listed = until(lambda: (now := steps(app, case_id, table)) and len(now) == n + 2 and now)
    assert listed[-1]["params"]["type"] == "chart"
    chart = editor(listed[-1]["id"])
    page.wait_for_selector(f'{chart} .cp[data-ready="true"]')
    assert page.input_value(f'{chart} input[aria-label="X"]') == "ship_date"
