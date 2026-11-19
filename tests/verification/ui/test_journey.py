"""THE JOURNEY: the definition of done for the product, by clicking, in the order a person would work.

The practice EDA from four files to an answer, first in Flow (point and click), then in Map (Python):

  Flow   an empty EDA -> the four files dropped in -> shipments: Deduplicate; a Histogram whose spellings of Kestrel,
         Summit and Delivered are selected and merged (Map values); an early node, then End -> a Left join with
         carriers, picked in the row of Venn pictures (Inner join tried first: it drops the carrier that is not in
         the list) -> on the joined table: Computed column late, Filter Delivered, Stats (8.8% late of 23,493),
         Pivot table of mean late by carrier and origin_dc, its cell Kestrel Logistics x Reno NV selected and kept,
         a Chart of late by week (the jump at the week of 2026-03-09), Filter since 2026-03-09, Stats (47.2% of
         1,334) -> Group by carrier and origin_dc: the answer, one row.
  Map    the joined table in Map: the since-filter's cell edited to a later date, run (the table below shows the
         trial), saved; back in Flow it is a Python node; Reset to form brings the Filter and its rows back.
  Files  the joined table exported as CSV and opened again; "Download .py" run on its own: its output is the
         app's table, cell by cell.

On the way the table at the bottom is in view after every stage and shows the rows leaving the selected node; the
numbers are those of tests/fixtures/late_deliveries/truth.json, or worked out here from the files in plain Python. Every
stage is timed; the table is printed, and a single wait over 2 s fails the test.
"""

from __future__ import annotations

import csv
import json
import sys

from tests.verification.container import journey as plain
from tests.verification.ui import code_box
from tests.verification.ui import steps as do
from tests.verification.ui.chips import save_as_step
from tests.verification.ui.conftest import SAMPLE, SAMPLE_FILES

TRUTH = json.loads((SAMPLE / "truth.json").read_text())
FILE = TRUTH["files"]["shipments.csv"]
SEGMENT = TRUTH["planted_segment"]
CHANGE = TRUTH["period"]["change_date"]
WANT = plain.from_the_file(SAMPLE, CHANGE)
KESTREL = ("Kestrel Logistics", "KESTREL LOGISTICS", "Kestrel Logisitcs")
SUMMIT = ("Summit Parcel", "Summit parcel")
DELIVERED = ("Delivered", "delivered", "DELIVERED")
LATE = plain.LATE
MOD = "ControlOrMeta"


def spellings() -> dict:
    """The rows of each spelling the histogram shows before the merges, from shipments.csv without the app."""
    with open(SAMPLE / "shipments.csv", newline="", encoding="utf-8") as file:
        header, *lines = list(csv.reader(file))
    rows = [dict(zip(header, line)) for line in dict.fromkeys(tuple(line) for line in lines)]
    trim = lambda text: " ".join(text.split())  # noqa: E731
    return {
        "kestrel": {name: sum(trim(row["carrier"]) == name for row in rows) for name in KESTREL},
        "summit": sum(trim(row["carrier"]) in SUMMIT for row in rows),
        "delivered": {name: sum(trim(row["status"]) == name for row in rows) for name in DELIVERED},
    }


def test_the_journey(app, page, tmp_path, capsys):
    clock = do.Clock()
    want = spellings()
    rows_in = WANT["rows"]
    assert rows_in == FILE["rows_in_file"] - FILE["exact_duplicate_rows"] == 24034
    assert (WANT["delivered"], round(100 * WANT["late_delivered"] / WANT["delivered"], 1)) == (23493, 8.8)
    assert (WANT["since"], round(100 * WANT["late_since"] / WANT["since"], 1)) == (1334, 47.2)
    assert 0 < WANT["since_later"] < WANT["since"]

    def last_step(table: str, op: str) -> dict:
        """The node that was just made: selected on the page, of this operation on the server."""
        chosen = page.locator("li.pb.is-selected").get_attribute("data-id")
        step = do.until(lambda: next((step for step in do.steps_of(app, case_id, table) if step["id"] == chosen), None))
        assert step["op"] == op, step
        return step

    def stats_of(scope: str, col: str) -> tuple[str, str]:
        """(mean, non-null count) of a column, as a Stats view shows them."""
        page.wait_for_selector(f'{scope} .bd-stats[data-ready="true"]')
        line = f'{scope} tr.bs-row[data-col="{col}"]'
        return page.locator(f'{line} td[data-stat="average"]').inner_text(), page.locator(f'{line} td[data-stat="filled"]').inner_text()

    # ---- 1. an empty EDA, the four files dropped in ---------------------------------------------------
    with clock.stage("new EDA"):
        with clock.wait("the empty EDA to open"):
            case_id = do.new_case(page, app.base)
    with clock.stage("four files in"):
        with clock.wait("four tables, the rows of one on screen"):
            do.add_files(page, [str(SAMPLE / name) for name in SAMPLE_FILES], count=4)
        ids = do.tables(app, case_id)
        assert sorted(ids) == ["carriers", "dc_daily", "lanes", "shipments"]
    with clock.stage("open shipments"):
        with clock.wait("the graph and the rows of shipments"):
            ships = do.open_table(page, "shipments")
            do.shows(page, f"{FILE['rows_in_file']:,} × 15", "End")
        assert ships == ids["shipments"]
        assert page.locator('section.dv-path[data-view="flow"]').count() == 1   # Flow is where an EDA starts
        do.preview_in_view(page)

    # ---- 2. shipments, cleaned in Flow ---------------------------------------------------------------
    with clock.stage("Deduplicate"):
        do.add(page, "exact copies")   # an older name of the operation still finds it
        do.form(page, "Deduplicate")
        with clock.wait("the count of copies in the form"):
            do.says(page, f"{FILE['exact_duplicate_rows']} of {FILE['rows_in_file']:,} rows removed")
        with clock.wait("the table without the copies"):
            do.apply(page)
            do.shows(page, f"{rows_in:,} × 15")
        copies = last_step(ships, "dedupe")
        assert page.locator(f"{do.board(copies)} .pb-title").inner_text() == "Deduplicate"
        do.preview_in_view(page)

    def merge(names: tuple, wait: str) -> dict:
        """Select the bars of these spellings, merge them into the first: the node made right after the histogram."""
        before = page.locator("li.pb.is-selected").get_attribute("data-id")
        for name in names:
            page.click(f'{hist} .bh-bar[data-label="{name}"]')
        assert page.locator(f"{hist} .bd-mark-name").inner_text() == f"{len(names)} bars · {sum(do.bars(page, hist)[name] for name in names):,} rows"
        page.click(f'{hist} [data-act="merge"]')
        page.fill(f"{hist} .bh-merge input", names[0])
        with clock.wait(wait):
            page.click(f'{hist} [data-act="merge-apply"]')
            page.wait_for_function("(id) => document.querySelector('li.pb[data-op=map_values].is-selected') && document.querySelector('li.pb.is-selected').dataset.id !== id", arg=before)
            do.shows(page, f"{rows_in:,} × 15")
        made = last_step(ships, "map_values")
        assert made["params"]["map"] == {name: names[0] for name in names[1:]}
        order = [step["id"] for step in do.steps_of(app, case_id, ships)]
        assert order.index(made["id"]) == order.index(hist_id) + 1
        do.select(page, hist_id)   # the new node was selected: back to the histogram, drawn in the editor again
        page.wait_for_selector(f'{hist} .bd-hist[data-ready="true"]')
        return made

    with clock.stage("Histogram: merge spellings"):
        with clock.wait("the histogram node"):
            hist_id, hist = do.add_view(page, app, case_id, ships, "histogram", "histogram")
        with clock.wait("the bars of carrier"):
            do.pick_column(page, hist, "Column", "carrier")
            do.until(lambda: len(do.bars(page, hist)) == 8)
        assert {name: do.bars(page, hist)[name] for name in KESTREL} == want["kestrel"]
        merge(KESTREL, "the three spellings of Kestrel as one")
        merge(SUMMIT, "the two spellings of Summit as one")
        for name, rows in (("Kestrel Logistics", sum(want["kestrel"].values())), ("Summit Parcel", want["summit"])):
            found = do.read(app, case_id, ships, "rows", {"offset": 0, "limit": 0, "filter": {"col": "carrier", "op": "=", "value": name}})
            assert found["matched"] == rows, name
        with clock.wait("the bars of status"):
            do.pick_column(page, hist, "Column", "status")
            do.until(lambda: set(DELIVERED) <= set(do.bars(page, hist)))
        assert {name: do.bars(page, hist)[name] for name in DELIVERED} == want["delivered"]
        merge(DELIVERED, "the three spellings of Delivered as one")
        assert sum(want["delivered"].values()) == TRUTH["delivered_shipments"]
        do.preview_in_view(page)

    with clock.stage("an early node, then End"):
        with clock.wait("the rows as they were before the copies went"):
            page.locator(do.BOARD).nth(1).locator(".pb-title").click()
            do.shows(page, f"{FILE['rows_in_file']:,} × 15", "after 2 · Trim / case")
        assert page.locator(".dt-readonly").inner_text() == "Read only"
        with clock.wait("the rows after the copies went"):
            page.click(f"{do.board(copies)} .pb-title")
            do.shows(page, f"{rows_in:,} × 15", "after 3 · Deduplicate")
        with clock.wait("the end of the pipeline"):
            do.to_end(page)
            do.shows(page, f"{rows_in:,} × 15", "End")
        assert page.locator(".dt-readonly").count() == 0
        do.preview_in_view(page)

    # ---- 3. a Left join with carriers, picked from the Venn pictures --------------------------------------
    fact = lambda key: page.locator(f'.tf-fact[data-fact="{key}"] b').inner_text()  # noqa: E731
    venn = lambda name: page.locator('.pb-draft .vj-row[role="radiogroup"]').get_by_role("radio", name=name, exact=True)  # noqa: E731

    with clock.stage("Left join carriers"):
        do.add(page, "join")
        form = page.locator('.pb-draft form.tf-form[data-kind="join"]')
        form.wait_for()
        assert page.locator(".pb-draft .fe-title").inner_text() == "Join"
        form.get_by_label("Table", exact=True).select_option(label="carriers")
        page.wait_for_function("document.querySelectorAll('.tf-pair').length === 1")  # the one pair of columns that match, filled in
        assert [page.input_value(f'.tf-pair input >> nth={i}') for i in (0, 1)] == ["carrier", "Carrier Name"]
        with clock.wait("an Inner join and its rows"):
            venn("Inner join").click()
            page.wait_for_function("(n) => document.querySelector('.tf-fact[data-fact=rows] b')?.textContent === n", arg=f"{rows_in - WANT['unmatched_carrier']:,}")
        assert form.locator(".vj-name").inner_text() == "Inner join"
        with clock.wait("a Left join and its rows"):
            venn("Left join").click()
            page.wait_for_function("(n) => document.querySelector('.tf-fact[data-fact=rows] b')?.textContent === n", arg=f"{rows_in:,}")
        assert form.locator(".vj-name").inner_text() == "Left join"
        assert form.locator('.vj-row [aria-checked="true"]').get_attribute("data-venn") == "left"
        # every shipment but those of the one carrier that is not in the list matches; nothing is repeated
        assert fact("matched") == f"{rows_in - WANT['unmatched_carrier']:,}" and fact("unmatched") == f"{WANT['unmatched_carrier']:,}"
        counts = form.locator(".vj-row .vj-btn").evaluate_all("els => Object.fromEntries(els.map((el) => [el.dataset.venn, el.querySelector('.vj-count')?.textContent.trim()]))")
        assert (counts["left"], counts["inner"], counts["left_anti"]) == (f"{rows_in:,}", f"{rows_in - WANT['unmatched_carrier']:,}", f"{WANT['unmatched_carrier']:,}"), counts
        with clock.wait("the joined table"):
            form.get_by_role("button", name="Join", exact=True).click()
            do.named(page, "shipments_carriers")
            do.shows(page, f"{rows_in:,} × 19", "End")
        table = page.url.rsplit("/", 1)[1]
        assert page.locator("li.fg-in .pb-title").all_inner_texts() == ["shipments", "carriers"]   # two lines come together
        node = do.state(app, case_id)["recipe"]["nodes"][table]
        assert node["kind"] == "join" and node["params"]["how"] == "left" and node["inputs"] == [ships, ids["carriers"]]
        do.preview_in_view(page)

    # ---- 4. late, delivered only: the overall rate -------------------------------------------------------
    with clock.stage("Computed column late"):
        do.add(page, "calculated column")
        form = do.form(page, "Computed column")
        form.get_by_label("New name").fill("late")
        code_box.Box(form.locator('.ce[data-label="Expression"]')).fill(LATE)   # the formula box: a code editor
        with clock.wait("the new column"):
            page.wait_for_selector(".pb-draft .dp-preview-head")
            do.apply(page)
            do.shows(page, f"{rows_in:,} × 20", "after 1 · Computed column")
        assert last_step(table, "formula")["params"]["expr"] == LATE
        do.preview_in_view(page)

    with clock.stage("Filter: status is Delivered"):
        do.add(page, "filter rows")
        form = do.form(page, "Filter")
        do.pick_column(page, ".pb-draft", "Condition 1: column", "status")
        form.get_by_label("Condition 1: value").fill("Delivered")
        with clock.wait("the count in the form"):
            do.says(page, f"{rows_in - WANT['delivered']:,} of {rows_in:,} rows removed")
        with clock.wait("the delivered shipments"):
            do.apply(page)
            do.shows(page, f"{WANT['delivered']:,} × 20", "after 2 · Filter")
        last_step(table, "filter")
        do.preview_in_view(page)

    with clock.stage("Stats: late overall"):
        with clock.wait("the stats view"):
            _, stats = do.add_view(page, app, case_id, table, "stats", "stats")
            mean, filled = stats_of(stats, "late")
        assert filled == f"{WANT['delivered']:,}" and f"{float(mean):.1f}" == "8.8", (mean, filled)   # 8.8% late of 23,493
        assert abs(float(mean) - 100 * WANT["late_delivered"] / WANT["delivered"]) < 0.06
        do.preview_in_view(page)

    # ---- 5. the pivot and its cell, kept ---------------------------------------------------------------
    with clock.stage("Pivot table: mean late"):
        with clock.wait("the pivot view"):
            pivot_id, pivot = do.add_view(page, app, case_id, table, "pivot table", "pivot")
        do.pick_column(page, pivot, "Rows", "carrier")
        page.click(f"{pivot} .fe-title")
        do.pick_column(page, pivot, "Across", "origin_dc")
        page.select_option(f'{pivot} select[aria-label="Value 1: calculation"]', label="Mean")
        with clock.wait("the grid"):
            do.pick_column(page, pivot, "Value 1", "late")
            do.until(lambda: do.pivot_grid(page, pivot)[0] == ["carrier", "Columbus OH", "Dallas TX", "Memphis TN", "Reno NV"])
        spec = {"rows": [{"col": "carrier"}], "across": {"col": "origin_dc"}, "values": [{"agg": "avg", "col": "late"}],
                "show": "value", "total_row": False, "total_col": False}
        asked = do.read(app, case_id, table, "pivot", {"spec": spec, "at": pivot_id})
        header, body = do.pivot_grid(page, pivot)
        assert [row[0] for row in body] == [row[1] for row in asked["rows"]]
        row = next(row for row in asked["rows"] if row[1] == SEGMENT["carrier"])
        shown = float(next(cells for cells in body if cells[0] == SEGMENT["carrier"])[header.index(SEGMENT["origin_dc"])])
        assert abs(shown - row[1 + header.index(SEGMENT["origin_dc"])]) < 0.06 and shown == max(float(cell) for cells in body for cell in cells[1:] if cell)
        page.click(f'{pivot} td.bp-cell[data-row="{row[0]}"][data-col="{SEGMENT["origin_dc"]}"]')
        assert page.locator(f"{pivot} .bd-mark-name").inner_text() == "1 selected"
        with clock.wait("the rows of the cell"):
            page.click(f'{pivot} [data-act="keep"]')   # a preview filter chip (SPEC 37): only the table below
            page.wait_for_function("(n) => (document.querySelector('.dt-filters .dt-filters-n b')?.textContent || '') === n", arg=f"{WANT['cell']:,}")
            save_as_step(page)   # the Filter node, on request
            page.wait_for_selector('li.pb[data-op="filter"].is-selected')
            do.shows(page, f"{WANT['cell']:,} × 20", "after 5 · Filter")
        cell = {"all": [{"col": "carrier", "op": "=", "value": SEGMENT["carrier"]}, {"col": "origin_dc", "op": "=", "value": SEGMENT["origin_dc"]}]}
        assert last_step(table, "filter")["params"] == {"where": cell, "mode": "keep"}
        assert do.pivot_grid(page, do.select(page, pivot_id))[1] == body  # selected again: the pivot reads the rows before the new node
        do.preview_in_view(page)

    # ---- 6. the chart ----------------------------------------------------------------------------------
    with clock.stage("Chart: late by week"):
        with clock.wait("the chart view"):
            chart_id, chart = do.add_view(page, app, case_id, table, "chart", "chart")
        page.click(f'{chart} .cp-type[data-type="line"]')
        do.pick_column(page, chart, "X", "promised_date")
        page.select_option(f'{chart} select[aria-label="Y 1: calculation"]', label="Mean")
        do.pick_column(page, chart, "Y 1", "late")
        page.click(f'{chart} [data-act="options"]')
        page.get_by_label("Dates by").select_option(label="Week")
        page.keyboard.press("Escape")
        with clock.wait("the line"):
            page.wait_for_selector(f'{chart} .cp[data-ready="true"]')
            weeks = do.until(lambda: (rows := do.chart_data(page, chart)) and len(rows) >= 8 and rows)
        by_week = {label: float(value) for label, value in weeks}
        assert list(by_week)[:6] == ["Feb 2, 2026", "Feb 9, 2026", "Feb 16, 2026", "Feb 23, 2026", "Mar 2, 2026", "Mar 9, 2026"]
        before, after = [by_week[label] for label in list(by_week)[:5]], [by_week[label] for label in list(by_week)[5:8]]
        assert max(before) < 10 and min(after) > 40, by_week  # the jump at the week of 2026-03-09
        asked = app.call("POST", f"/api/cases/{case_id}/charts/data", {"at": chart_id, "spec": {**plain.BY_WEEK, "node": table}})
        assert [cat["key"] for cat in asked["cats"]][5] == CHANGE
        assert all(abs(a - b) < 1e-6 for a, b in zip(by_week.values(), asked["series"][0]["values"]))
        do.preview_in_view(page)

    # ---- 7. since the change date, and the answer as a Group by table -----------------------------------
    with clock.stage("Filter: from 2026-03-09"):
        do.add(page, "filter rows")
        form = do.form(page, "Filter")
        do.pick_column(page, ".pb-draft", "Condition 1: column", "ship_date")
        form.get_by_label("Condition 1: how to compare").select_option(label="≥")
        form.get_by_label("Condition 1: value").fill(CHANGE)
        with clock.wait("the count in the form"):
            do.says(page, f"{WANT['cell'] - WANT['since']:,} of {WANT['cell']:,} rows removed")
        with clock.wait("the shipments since the change"):
            do.apply(page)
            do.shows(page, f"{WANT['since']:,} × 20", "after 7 · Filter")
        since = last_step(table, "filter")
        do.preview_in_view(page)

    with clock.stage("Stats: late since the change"):
        with clock.wait("the stats view"):
            _, stats = do.add_view(page, app, case_id, table, "stats", "stats")
            mean, filled = stats_of(stats, "late")
        assert filled == f"{SEGMENT['delivered_after']:,}" and f"{float(mean):.1f}" == "47.2", (mean, filled)  # 47.2% late of 1,334
        assert abs(float(mean) - 100 * WANT["late_since"] / WANT["since"]) < 0.06
        do.preview_in_view(page)

    with clock.stage("Group by: the answer"):
        do.add(page, "group by")
        form = page.locator('.pb-draft form.tf-form[data-kind="group"]')
        form.wait_for()
        assert page.locator(".pb-draft .fe-title").inner_text() == "Group by"
        do.pick_column(page, ".pb-draft", "Group by", "carrier")
        do.pick_column(page, ".pb-draft", "Group by", "origin_dc")
        page.click(".pb-draft .fe-title")   # closes the list of columns
        form.get_by_role("button", name="Aggregation", exact=True).click()
        form.get_by_label("Aggregation 2: calculation").select_option(label="Mean")
        do.pick_column(page, ".pb-draft", "Aggregation 2", "late")
        with clock.wait("the count in the form"):
            page.wait_for_function("document.querySelector('.tf-fact[data-fact=rows] b')?.textContent === '1'")
        with clock.wait("the answer"):
            form.get_by_role("button", name="Group by", exact=True).click()
            page.wait_for_function("document.querySelector('.dv-bar .dt-name')?.textContent.trim() !== 'shipments_carriers'")
            do.shows(page, "1 × 4", "End")
        answer = page.url.rsplit("/", 1)[1]
        node = do.state(app, case_id)["recipe"]["nodes"][answer]
        assert node["kind"] == "group" and node["inputs"] == [table] and node["params"]["by"] == [{"col": "carrier"}, {"col": "origin_dc"}]
        assert [part["agg"] for part in node["params"]["aggs"]] == ["count", "avg"]
        page.wait_for_function("(name) => document.querySelector('.dv-preview .ag-center-cols-container .ag-row')?.innerText.includes(name)", arg=SEGMENT["carrier"])
        cells = page.evaluate("""() => [...document.querySelector('.dv-preview .ag-center-cols-container .ag-row').querySelectorAll('.ag-cell')]
          .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left).map((cell) => cell.innerText.trim())""")
        assert cells[:3] == [SEGMENT["carrier"], SEGMENT["origin_dc"], f"{SEGMENT['delivered_after']:,}"], cells
        assert abs(float(cells[3]) - 100 * WANT["late_since"] / WANT["since"]) < 0.01, cells
        do.preview_in_view(page)

    # ---- 8. Map: the since-filter as Python, edited, run, saved; back in Flow, reset -----------------------
    code_cell = f'li.mc[data-id="{since["id"]}"]'
    later = "datetime.date({}, {}, {})".format(*(int(part) for part in plain.LATER.split("-")))   # in code of our own: the generated pandas may be written otherwise
    with clock.stage("Map: edit, run, save"):
        with clock.wait("the joined table again"):
            page.locator(f'li.fg-in[data-table="{table}"]').click()   # the node of the table the answer reads
            do.named(page, "shipments_carriers")
            do.shows(page, f"{WANT['since']:,} × 20", "End")
        with clock.wait("the cells"):
            page.locator(".dv-bar .dv-view-switch").get_by_role("radio", name="Map").click()
            page.wait_for_selector('section.dv-path[data-view="map"]')
            code_box.wait_code(page, code_cell + " .ce", "# From Filter")
        assert page.locator(code_cell + " .mc-title").inner_text() == "Filter"
        assert page.locator(".dv-path .pb-body .dp-form").count() == 0   # no forms in Map
        page.locator(code_cell + " .mc-title").click()
        with clock.wait("the rows leaving the cell"):
            do.shows(page, f"{WANT['since']:,} × 20", "after 7 · Filter")
        do.preview_in_view(page)
        code = code_box.code_in(page, code_cell + " .ce")
        assert code.startswith("def node(df):") and "sql(" not in code   # pandas, no SQL inside
        code_box.set_code(page, code_cell + " .ce", f'def node(df):\n    # since the later date\n    import datetime\n    return df[df["ship_date"].ge({later}).fillna(False)]\n')
        page.wait_for_selector(code_cell + ".is-unsaved")
        with clock.wait("the trial in the table below"):
            page.locator(code_cell + " .ce-input").press(f"{MOD}+Enter")
            page.wait_for_selector('.dt-at[data-at="run"]')
            # a run shows its first rows (all of them, or "N of <total>") and the total it found
            page.wait_for_function("(end) => (document.querySelector('.dv-preview .dt-size')?.textContent || '').replace(/^[\\d,]+ of /, '') === end",
                                   arg=f"{WANT['since_later']:,} × 20")
        assert page.locator(".dv-preview .dt-at").inner_text() == "Run · Filter"
        assert next(step for step in do.steps_of(app, case_id, table) if step["id"] == since["id"])["op"] == "filter"  # a run saves nothing
        do.preview_in_view(page)
        with clock.wait("the code saved"):
            page.locator(code_cell + " .ce-input").press(f"{MOD}+s")
            page.wait_for_selector(code_cell + '[data-op="python"]:not(.is-unsaved)')
            page.wait_for_selector('.dv-preview .dt-at:not([data-at="run"])')
            do.shows(page, f"{WANT['since_later']:,} × 20")
        saved = next(step for step in do.steps_of(app, case_id, table) if step["id"] == since["id"])
        assert saved["op"] == "python" and saved["from"]["op"] == "filter" and later in saved["params"]["code"]
        assert page.locator(code_cell + " .mc-edited").inner_text() == "pandas"   # the language badge of code the user wrote
        assert do.state(app, case_id)["nodes"][table]["rows"] == WANT["since_later"]
        assert do.read(app, case_id, answer, "rows", {"offset": 0, "limit": 5})["rows"][0][3] == WANT["since_later"]   # the answer follows
        do.preview_in_view(page)

    with clock.stage("Flow: a Python node, reset"):
        with clock.wait("the graph again"):
            page.locator(".dv-bar .dv-view-switch").get_by_role("radio", name="Flow").click()
            page.wait_for_selector(f'{do.board(since["id"])}[data-op="python"]')
        assert page.locator(f'{do.board(since["id"])} .pb-title').inner_text() == "pandas"   # a node edited from a form: its language
        assert page.locator(".dv-path textarea, .dv-path .ce").count() == 0   # no code anywhere in Flow
        page.locator(f'{do.board(since["id"])} .pb-title').click()
        page.wait_for_selector(f'aside.fe[data-id="{since["id"]}"] [data-act="reset-form"]')
        assert page.locator("aside.fe textarea").count() == 0 and page.locator("aside.fe .dp-form").count() == 0
        with clock.wait("the Filter and its rows back"):
            page.locator(f'{do.board(since["id"])} [data-act="reset"]').click()
            page.wait_for_selector(f'{do.board(since["id"])}[data-op="filter"]')
            do.to_end(page)
            do.shows(page, f"{WANT['since']:,} × 20", "End")
        back = next(step for step in do.steps_of(app, case_id, table) if step["id"] == since["id"])
        assert back["op"] == "filter" and "from" not in back and back["params"] == since["params"]
        do.preview_in_view(page)

    # ---- 9. the table as a file, and the pipeline as a script ------------------------------------------------
    with clock.stage("export CSV"):
        page.locator(".dv-bar").get_by_role("button", name="Export").click()
        with clock.wait("the CSV file"):
            with page.expect_download() as saved:
                page.get_by_role("menuitem", name="CSV file (.csv)").first.click()
            out = tmp_path / saved.value.suggested_filename
            saved.value.save_as(out)
    with open(out, newline="", encoding="utf-8-sig") as file:
        exported = list(csv.DictReader(file))
    assert out.suffix == ".csv" and len(exported[0]) == 20
    plain.check_table(exported, TRUTH)

    with clock.stage("Download .py"):
        page.locator(".dv-bar .dv-view-switch").get_by_role("radio", name="Map").click()
        page.wait_for_selector('.mp-bar [data-act="script"]')
        with clock.wait("the script"):
            with page.expect_download() as got:
                page.click('.mp-bar [data-act="script"]')
            script = tmp_path / "script.py"
            got.value.save_as(script)
    assert got.value.suggested_filename == "shipments_carriers.py"   # named after the table
    ran = plain.run_script(script.read_bytes(), SAMPLE, sys.executable)   # pandas, pyarrow, duckdb: this Python's own
    assert plain.same_cells(ran, exported) == WANT["since"] * 20

    # the pipelines, as they were built
    page.locator(".dv-bar .dv-view-switch").get_by_role("radio", name="Flow").click()
    page.wait_for_selector('section.dv-path[data-view="flow"]')
    assert do.ops(page) == ["formula", "filter", "view.stats", "view.pivot", "filter", "view.chart", "filter", "view.stats"]
    assert [step["op"] for step in do.steps_of(app, case_id, ships)] == ["set_types", "text", "dedupe", "view", "map_values", "map_values", "map_values"]
    nodes = do.state(app, case_id)["recipe"]["nodes"]
    assert nodes[table]["inputs"] == [ships, ids["carriers"]] and nodes[answer]["inputs"] == [table]

    with capsys.disabled():
        print("\n\nTHE JOURNEY, timed (a person's waits)\n" + clock.table())
    assert not clock.slow(), clock.slow()
