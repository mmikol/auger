"""Every entry of GET /api/catalog driven once through the graph of the Flow view, on the practice EDA, the way a
person does it: from the "+" of the graph's add menu (each entry is reached inside the window), its form filled
in the editor beside the graph (the form's buttons in sight), applied, then - for a step - edited, switched off,
deleted and brought back with Undo; for a table - opened, its settings opened from its start node, deleted from
the bar and brought back with Undo. The steps made by hand (cells typed in the grid, rows ticked and deleted)
and a branch ("Split in two" on a filter node) go their own roads.

Expected row counts of the steps that change the number of rows are worked out here from the table as the app
exports it, with the csv module; never from the SQL under test. The rows shown on a node must be the rows the
server says leave it.

One server and one practice EDA serve the whole file; every test puts the EDA back as it found it (API).
The table of results is .build/flow-coverage.md.
"""

from __future__ import annotations

import csv
import io
import json
import re
import time
import urllib.request
from collections import Counter

import pytest

from app import setting_names  # AUGER_COVERAGE (or its old name)
from tests.verification.ui import code_box
from tests.verification.ui.conftest import App
from tests.verification.ui.steps import UNDO, until

CODE = "def node(df):\n    return df"
COVERAGE = setting_names.get("COVERAGE")   # a file: one JSON line per entry (what was shown), for .build/flow-coverage.md
SEEN: dict = {}


def note(**facts) -> None:
    SEEN.update(facts)


# ---- one server, one practice EDA ----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def served(browser, tmp_path_factory):
    server = App(tmp_path_factory.mktemp("catalog") / "data").start()
    case_id = server.sample_case()
    yield server, case_id
    server.stop()


@pytest.fixture(scope="module")
def catalog(served):
    server, _ = served
    return server.call("GET", "/api/catalog")


@pytest.fixture(scope="module")
def shipments_csv(served):
    """The practice table shipments as the app exports it, before anything here touched it."""
    server, case_id = served
    request = urllib.request.Request(f"{server.base}/api/cases/{case_id}/nodes/{ids(server, case_id)['shipments']}/export?format=csv",
                                     headers={"X-Auger": "1"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return list(csv.DictReader(io.StringIO(answer.read().decode("utf-8-sig"))))


def state(server, case_id) -> dict:
    return server.get(case_id, "/state?wait=1")


def ids(server, case_id) -> dict[str, str]:
    return {node["name"]: nid for nid, node in state(server, case_id)["recipe"]["nodes"].items()}


def steps_of(server, case_id, table) -> list[dict]:
    return state(server, case_id)["recipe"]["nodes"][table]["steps"]


def call(server, method, path, body=None):
    request = urllib.request.Request(server.base + path, method=method, data=json.dumps(body or {}).encode() if method != "GET" else None,
                                     headers={"X-Auger": "1", "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=120) as answer:
        return json.loads(answer.read() or b"{}")


@pytest.fixture
def eda(served):
    """(server, case id, {name: table id}); afterwards every table and step this test made is taken away again."""
    server, case_id = served
    before = state(server, case_id)["recipe"]["nodes"]
    kept = {nid: [step["id"] for step in node["steps"]] for nid, node in before.items()}
    yield server, case_id, {node["name"]: nid for nid, node in before.items()}
    now = state(server, case_id)["recipe"]["nodes"]
    for nid in [nid for nid in now if nid not in kept]:
        if nid in state(server, case_id)["recipe"]["nodes"]:
            call(server, "DELETE", f"/api/cases/{case_id}/nodes/{nid}?cascade=1")
    for nid, old in kept.items():
        for step in steps_of(server, case_id, nid):
            if step["id"] not in old:
                call(server, "DELETE", f"/api/cases/{case_id}/nodes/{nid}/steps/{step['id']}")
    assert {nid: [s["id"] for s in node["steps"]] for nid, node in state(server, case_id)["recipe"]["nodes"].items()} == kept


# ---- the catalog: one test per entry ---------------------------------------------------------------------------

def _entries() -> list[str]:
    from app import catalog as cat  # the same list GET /api/catalog answers
    whole = cat.catalog()
    return ([f"op.{s['op']}" for s in whole["steps"]] + [f"kind.{n['kind']}" for n in whole["nodes"]]
            + [f"view.{v['params']['type']}" for v in whole["views"]])


def brief(label: str) -> str:
    """The label a form shows for a catalog field (panel-logic.js briefField: the bracket goes to a note)."""
    cut = re.match(r"^([^()]+) \(([^()]+)\)$", label or "")
    return cut.group(1) if cut else label


def entry_of(catalog, eid: str) -> dict:
    kind, key = eid.split(".", 1)
    if kind == "op":
        return next(s for s in catalog["steps"] if s["op"] == key)
    if kind == "kind":
        return next(n for n in catalog["nodes"] if n["kind"] == key)
    return next(v for v in catalog["views"] if v["params"]["type"] == key)


def label(entry: dict, name: str) -> str:
    return brief(next(f for f in entry["fields"] if f["name"] == name)["label"])


# ---- what a person does in a form ------------------------------------------------------------------------------

class Form:
    """A form in the editor (or in a sheet), driven by the labels the catalog gives its fields."""

    def __init__(self, page, scope: str, entry: dict):
        self.page, self.scope, self.entry = page, scope, entry
        self.root = page.locator(scope)

    def field(self, name):
        return label(self.entry, name)

    def pick(self, aria: str, value: str) -> None:
        """A picker (one column, several columns, a table): type the name and take the option of exactly that name."""
        box = self.root.locator(f'input[aria-label="{aria}"]').first
        box.click()
        box.fill(value)
        self.page.locator(".ui-option", has=self.page.locator(".ui-option-label", has_text=re.compile(f"^{re.escape(value)}$"))).first.click()
        if self.page.locator(".ui-option:visible").count():   # a list of several picks stays open: Escape closes only the list
            box.press("Escape")

    def col(self, name, value):
        self.pick(self.field(name), value)

    def cols(self, name, *values):
        for value in values:
            self.pick(self.field(name), value)

    def text(self, aria, value):
        self.root.locator(f'input[aria-label="{aria}"], textarea[aria-label="{aria}"]').first.fill(value)

    def number(self, name, value):
        self.text(self.field(name), str(value))

    def choice(self, aria, label_text):
        self.root.locator(f'select[aria-label="{aria}"]').first.select_option(label=label_text)

    def condition(self, col, value, n=1):
        self.pick(f"Condition {n}: column", col)
        self.text(f"Condition {n}: value", value)


def visible_in_window(page, selector: str) -> bool:
    return page.evaluate("""(s) => { const el = document.querySelector(s); if (!el) return false; const b = el.getBoundingClientRect();
      return b.width > 0 && b.height > 0 && b.top >= 0 && b.left >= 0 && b.bottom <= innerHeight + 1 && b.right <= innerWidth + 1; }""", selector)


def open_table(page, server, case_id, table) -> None:
    page.goto("about:blank")
    page.goto(f"{server.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".pp-end")
    page.wait_for_selector(".ag-row .ag-cell")


def from_menu(page, eid: str) -> None:
    """The "+" before the end, then the entry: it can be brought into the window inside the menu, and is picked."""
    page.click('.pp-add[data-at="end"]')
    item = page.locator(f'.dv-ops-item[data-entry="{eid}"]')
    item.wait_for()
    item.scroll_into_view_if_needed()
    assert visible_in_window(page, f'.dv-ops-item[data-entry="{eid}"]'), f"{eid} cannot be brought into the window"
    item.click()


def rows_label(n: int) -> str:
    return f"{n:,} rows"


# ---- the steps: how each form is filled, and the rows expected to leave the node -------------------------------

def collapse(text: str) -> str:
    return " ".join((text or "").split())


def fill_step(form: Form, op: str) -> None:
    f = form
    if op == "set_types":
        f.pick("Column 1", "units")
        f.choice("Type", "Decimal")
    elif op == "rename":
        f.pick("Column 1", "status")
        f.text("New name", "state")
    elif op in ("drop_columns",):
        f.cols("cols", "weight_uom")
    elif op == "keep_columns":
        f.cols("cols", "shipment_id", "units")
    elif op == "reorder_columns":
        f.cols("order", "units")
    elif op == "add_rows":
        f.text("Row 1: shipment_id", "SH999999")
        f.text("Row 1: units", "7")
    elif op == "filter":
        f.condition("carrier", "Summit Parcel")
    elif op == "replace":
        f.cols("cols", "service_level")
        f.text(f.field("find"), "Ground")
        f.text(f.field("with"), "Surface")
    elif op == "map_values":
        f.col("col", "service_level")
        f.text("Ground becomes", "Surface")
    elif op == "text":
        f.cols("cols", "carrier")
    elif op == "fill":
        f.cols("cols", "status")
        f.text(f.field("value"), "unknown")
    elif op == "split":
        f.col("col", "order_id")
        f.text(f.field("by"), "-")
        f.text("Name 1", "ord_a")
        f.text("Name 2", "ord_b")
    elif op == "json_fields":
        f.col("col", "js")
        f.root.locator('.dp-map-row[data-path="a"] input[type="checkbox"]').check()
    elif op == "merge_columns":
        f.cols("cols", "origin_dc", "dest_region")
        f.text(f.field("name"), "lane_name")
    elif op == "extract":
        f.col("col", "order_id")
        f.text(f.field("find"), "-")
    elif op == "text_flag":
        f.col("col", "carrier")
        f.text(f.field("find"), "Parcel")
    elif op == "text_length":
        f.cols("cols", "carrier")
    elif op == "pad":
        f.cols("cols", "shipment_id")
        f.number("width", 12)
    elif op == "encode":
        f.cols("cols", "carrier")
    elif op == "similar":
        f.col("col", "origin_dc")
        f.col("to", "dest_region")
    elif op == "number_text":
        f.cols("cols", "freight_cost")
    elif op == "formula":
        f.text(f.field("name"), "double_units")
        code_box.Box(f.root.locator(".dp-form-fields .ce").first).fill("units * 2")   # the formula box: a code editor
    elif op == "update":
        f.pick("Column 1", "status")
        f.text("New value", "x")
    elif op == "dedupe":
        f.cols("keys", "order_id")
    elif op == "sort":
        f.pick("Sort column 1", "units")
    elif op in ("running", "shift", "change", "rank", "share", "scale", "flag_unusual", "bands"):
        f.col("col", "units")
    elif op == "moving":
        f.col("col", "units")
        f.number("n", 3)
    elif op == "top_rows":
        f.pick("Sort column 1", "units")
        f.number("n", 5)
    elif op == "sample":
        f.number("n", 100)
    elif op == "keep_frequent":
        f.col("col", "carrier")
        f.number("n", 2)
    elif op == "date_part":
        f.cols("cols", "ship_date")
    elif op == "date_diff":
        f.col("col", "ship_date")
        f.col("to", "delivered_date")
    elif op == "date_add":
        f.col("col", "ship_date")
        f.number("n", 3)
    elif op == "date_text":
        f.col("col", "ship_date")
    elif op == "time_zone":
        f.col("col", "ship_moment")
    elif op == "if_else":
        f.text(f.field("name"), "size")
        f.condition("carrier", "Summit Parcel")
        f.text("Then 1", "summit")
    elif op == "math":
        f.col("col", "units")
        f.number("n", 1)
    elif op in ("round",):
        f.cols("cols", "weight")
    elif op == "clip":
        f.cols("cols", "units")
        f.number("high", 10)
    elif op == "across":
        f.cols("cols", "units", "weight")
    elif op == "units":
        f.col("col", "weight")
        f.choice(f.field("units_from"), "Unit column")
        f.col("unit_col", "weight_uom")
        f.pick(f.field("to"), "kg · kilogram")
    elif op == "tidy_names":
        f.choice(f.field("style"), "Upper case")   # the practice names are snake_case already: that one changes nothing
    # number_rows, random, make_id: nothing is required


def setup_step(server, case_id, table, op) -> None:
    """A column the form needs that the practice table does not have: JSON text, a date and time."""
    if op == "json_fields":
        call(server, "POST", f"/api/cases/{case_id}/nodes/{table}/steps",
             {"op": "formula", "params": {"to": "one", "name": "js", "expr": "'{\"a\": ' || units || '}'"}})
    if op == "time_zone":
        call(server, "POST", f"/api/cases/{case_id}/nodes/{table}/steps",
             {"op": "formula", "params": {"to": "one", "name": "ship_moment", "expr": "CAST(ship_date AS TIMESTAMP)"}})


def expected_rows(op: str, rows: list[dict]) -> int:
    """The rows that leave the new node, worked out from the exported table (24,070 for a step that keeps them)."""
    if op == "filter":
        return sum(1 for row in rows if collapse(row["carrier"]) == "Summit Parcel")
    if op == "add_rows":
        return len(rows) + 1
    if op == "dedupe":
        return len({row["order_id"] for row in rows})
    if op == "top_rows":
        return 5
    if op == "sample":
        return 100
    if op == "keep_frequent":
        top = Counter(collapse(row["carrier"]) for row in rows).most_common()
        least = top[1][1]
        return sum(n for _, n in top if n >= least)
    return len(rows)


BY_HAND = {"edit_cells", "delete_rows"}


CODE_OPS = ("python", "sql")   # steps of code (pandas, SQL): added at once and written in the Map view, no form in Flow


def _step_cycle(page, server, case_id, table, entry, rows, rename_entry=None):
    op = entry["op"]
    setup_step(server, case_id, table, op)
    before = [s["id"] for s in steps_of(server, case_id, table)]
    open_table(page, server, case_id, table)
    from_menu(page, f"op.{op}")
    if op in CODE_OPS:
        # added at once with code that returns the rows as they are; its code is written in the Map view (pandas or SQL)
        page.wait_for_selector('section.dv-path[data-view="map"]')
        page.locator(".dv-view-switch").get_by_role("radio", name="Flow").click()
        page.wait_for_selector('section.dv-path[data-view="flow"] .pp-end')
    else:
        form = Form(page, f'.pb-draft form[aria-label="{entry["label"]}"]', entry)
        form.root.wait_for()
        assert visible_in_window(page, ".pb-draft .dp-form-foot"), "the form's buttons are out of sight"
        fill_step(form, op)
        form.root.get_by_role("button", name=re.compile("^Apply")).click()
        page.wait_for_selector(".pb-draft", state="detached")
    listed = until(lambda: (now := steps_of(server, case_id, table)) and len(now) == len(before) + 1 and now)
    step = listed[-1]
    if op == "tidy_names":
        # kept as the rename it comes to, so that the new names follow like any rename (steps.py): from here on
        # the node is a Rename columns node
        assert step["op"] == "rename" and set(step["params"]["map"].values()) >= {"SHIPMENT_ID", "UNITS"}
        op, entry = "rename", rename_entry
    assert step["op"] == op
    node = f'li.pb[data-id="{step["id"]}"]'
    if op in CODE_OPS:
        page.locator(f"{node} .pb-title").click()
    page.wait_for_selector(f"{node}.is-selected")
    # the rows leaving the node: as the server says, and as worked out here
    effects = server.get(case_id, f"/nodes/{table}/steps/effects")["effects"]
    want = expected_rows(op, rows)
    assert effects[step["id"]]["rows_after"] == want, (op, effects[step["id"]])
    page.wait_for_function("([sel, text]) => document.querySelector(sel + ' .pb-rows')?.textContent === text", arg=[node, rows_label(want)])
    # a terse line under the name: the settings, never the name again
    title = page.locator(f"{node} .pb-title").inner_text()
    summary = page.locator(f"{node} .pb-sum").get_attribute("title") or page.locator(f"{node} .pb-sum").inner_text()
    assert title == entry["label"] and not summary.lower().startswith(title.lower() + ":"), (title, summary)
    note(road=f"{op}: Map" if op in CODE_OPS else "form in the editor", node=title, summary=summary, rows=want)

    # edit: the form opens in the editor with the step's settings; a new name for the column it makes is saved
    if op not in CODE_OPS:
        page.click(f'aside.fe[data-id="{step["id"]}"] [data-act="edit"]')
        editing = Form(page, f'aside.fe[data-id="{step["id"]}"] form.dp-form', entry)
        editing.root.wait_for()
        assert visible_in_window(page, f'aside.fe[data-id="{step["id"]}"] .dp-form-foot')
        named = any(f["name"] == "name" and f["kind"] == "text" for f in entry["fields"]) and editing.root.locator(
            f'input[aria-label="{label(entry, "name")}"]').count() > 0
        if op == "add_rows":
            editing.text("Row 1: units", "8")
        elif named:
            editing.text(label(entry, "name"), "edited_col")
        editing.root.get_by_role("button", name=re.compile("^Save")).click()
        page.wait_for_selector(f'aside.fe[data-id="{step["id"]}"] form.dp-form', state="detached")
        saved = until(lambda: next(s for s in steps_of(server, case_id, table) if s["id"] == step["id"]))
        if op == "add_rows":
            until(lambda: next(s for s in steps_of(server, case_id, table) if s["id"] == step["id"])["params"]["rows"][0][10] == "8")
        elif named:
            until(lambda: next(s for s in steps_of(server, case_id, table) if s["id"] == step["id"])["params"].get("name") == "edited_col")
        assert saved["op"] == op
        note(edit="rows" if op == "add_rows" else "new name" if named else "saved as is")
    else:
        note(edit="code in Map")

    # off: the node is struck through and passes on the rows it gets
    page.click(f"{node} .pb-tools .ui-switch")
    page.wait_for_selector(f"{node}.is-off")
    until(lambda: next(s for s in steps_of(server, case_id, table) if s["id"] == step["id"]).get("enabled") is False)
    page.wait_for_function("([sel, text]) => document.querySelector(sel + ' .pb-rows')?.textContent === text", arg=[node, rows_label(len(rows))])

    # delete from the editor, then Undo brings it back (still off)
    page.locator(f"{node} .pb-title").click()
    page.click(f'aside.fe[data-id="{step["id"]}"] [data-act="delete"]')
    page.wait_for_selector(node, state="detached")
    until(lambda: step["id"] not in [s["id"] for s in steps_of(server, case_id, table)])
    page.locator(".fg-view").click(position={"x": 5, "y": 5})
    page.keyboard.press(UNDO)
    page.wait_for_selector(f"{node}.is-off")
    until(lambda: step["id"] in [s["id"] for s in steps_of(server, case_id, table)])
    page.wait_for_selector(".ag-row .ag-cell")
    note(off="yes", delete="yes", undo="yes")


# ---- the kinds of table ---------------------------------------------------------------------------------------

TABLE_FORMS = {"join", "group", "append", "lookup", "sequence", "blank"}
SHEETS = {"sql", "unpivot", "count_values", "explode"}
AT_ONCE = {"relate", "transpose", "python"}   # a Python table is made at once and its code written in the Map view
HIDDEN = {"source", "branch", "describe", "pivot"}   # a file, Split in two, and the two kinds the Stats and Pivot table views stand for


def made_table(page, was: str) -> str:
    page.wait_for_function("(was) => !location.hash.endsWith('/' + was)", arg=was)
    page.wait_for_selector(".pp-end")
    return page.url.rsplit("/", 1)[1]


def fill_table_form(form: Form, kind: str, names: dict) -> None:
    f = form
    if kind == "join":
        f.choice("Table", "carriers")
        f.page.wait_for_function("(scope) => document.querySelector(scope + ' .tf-fact[data-fact=\"rows\"] b')?.textContent.trim()", arg=f.scope)
    elif kind == "group":
        f.pick("Group by", "carrier")
    elif kind == "append":
        f.pick("Tables", "lanes")
    elif kind == "lookup":
        f.choice("Table", "carriers")
        f.cols("cols", "carrier")
        f.col("key", "Carrier Name")
        f.col("value", "Carrier Code")
    elif kind == "sequence":
        f.text(f.field("from"), "1")
        f.text(f.field("to"), "10")
    elif kind == "blank":
        f.text(f.field("columns"), "a, b")
    f.page.wait_for_function("(scope) => /\\d/.test(document.querySelector(scope + ' .tf-fact[data-fact=\"rows\"] b')?.textContent || '')", arg=f.scope)


def fill_sheet(page, kind: str, entry: dict) -> None:
    dialog = "dialog[open]"
    page.wait_for_selector(dialog)
    f = Form(page, dialog, entry)
    if kind == "sql":
        page.get_by_role("button", name="Save as table").click()
        return
    if kind == "unpivot":
        page.locator(dialog).get_by_role("button", name=re.compile("^All \\d+ numbers$")).click()
        page.locator(dialog).get_by_role("button", name=re.compile("^Create")).click()
        return
    if kind == "count_values":
        f.cols("columns", "carrier")
    elif kind == "explode":
        f.col("col", "carrier")
    page.locator(dialog).get_by_role("button", name="Build").click()


def _table_cycle(page, server, case_id, names, entry):
    kind = entry["kind"]
    source = names["carriers"] if kind == "transpose" else names["shipments"]
    tables_before = set(ids(server, case_id).values())
    open_table(page, server, case_id, source)
    from_menu(page, f"kind.{kind}")
    if kind in TABLE_FORMS:
        form = Form(page, f'.pb-draft form.tf-form[data-kind="{kind}"]', entry)
        form.root.wait_for()
        assert visible_in_window(page, ".pb-draft .dp-form-foot"), "the form's buttons are out of sight"
        fill_table_form(form, kind, names)
        form.root.get_by_role("button", name=entry["label"], exact=True).click()
    elif kind in SHEETS:
        fill_sheet(page, kind, entry)
    if kind == "python":
        page.wait_for_selector('section.dv-path[data-view="map"]')
        made = until(lambda: next((nid for nid in ids(server, case_id).values() if nid not in tables_before), None))
        page.locator(".dv-view-switch").get_by_role("radio", name="Flow").click()
        page.click(f'.dv-list-item[data-table="{made}"]')
    made = made_table(page, source)
    assert made not in tables_before
    node = state(server, case_id)["recipe"]["nodes"][made]
    assert node["kind"] == kind
    # its graph: the start says the kind; the tables it reads come in from the left
    start = page.locator("li.pb-source")
    assert start.locator(".pb-title").inner_text() == entry["label"]
    for input_id in node["inputs"]:
        page.wait_for_selector(f'li.fg-in[data-table="{input_id}"]')
    status = state(server, case_id)["nodes"][made]
    page.wait_for_function("(text) => document.querySelector('.pp-end .pb-rows')?.textContent.startsWith(text)", arg=f"{status['rows']:,} ×")
    note(road={"form": "form in the editor", "sheet": "sheet", "at once": "made at once"}[
        "form" if kind in TABLE_FORMS else "sheet" if kind in SHEETS else "at once"] + (" (code in Map)" if kind == "python" else ""),
         node=entry["label"], summary=start.locator(".pb-sum").get_attribute("title") or "", rows=status["rows"])
    # in the list of tables it stands under the table it reads, with its kind
    assert page.locator(f'.dv-list-item[data-table="{made}"][data-kind="{kind}"]').count() == 1
    # its settings open from its start node (a Python table: its code is the Map's)
    if kind != "python":
        start.locator('[data-act="edit"]').click()
        page.wait_for_selector("dialog[open]")
        page.keyboard.press("Escape")
        page.wait_for_selector("dialog[open]", state="detached")
    # delete it from the bar, then Undo brings it back
    name = node["name"]
    page.locator(".dv-bar").get_by_role("button", name=f"More for {name}").click()
    page.get_by_role("menuitem", name="Delete").click()
    until(lambda: made not in ids(server, case_id).values())
    page.wait_for_selector(f'.dv-list-item[data-table="{made}"]', state="detached")
    page.keyboard.press(UNDO)
    page.wait_for_selector(f'.dv-list-item[data-table="{made}"]')
    page.click(f'.dv-list-item[data-table="{made}"]')
    page.wait_for_function("(n) => document.querySelector('.dv-bar .dt-name')?.textContent.trim() === n", arg=name)
    page.wait_for_selector("li.pb-source")
    note(edit="code in Map" if kind == "python" else "sheet opens", off="-", delete="yes (table)", undo="yes")


# ---- the views -------------------------------------------------------------------------------------------------

def fill_view(page, kind: str, scope: str) -> None:
    f = Form(page, scope, {"fields": []})
    if kind == "chart":
        f.pick("X", "carrier")
        page.wait_for_selector(f'{scope} .cp[data-ready="true"]')
    elif kind == "histogram":
        f.pick("Column", "units")
        page.wait_for_selector(f'{scope} .bd-hist[data-ready="true"] .bh-bar')
    elif kind == "pivot":
        f.pick("Rows", "carrier")
        page.wait_for_selector(f'{scope} .bd-pivot[data-ready="true"] .bp-grid tbody tr')
    elif kind == "stats":
        page.wait_for_selector(f'{scope} .bd-stats[data-ready="true"] tr.bs-row')
    elif kind == "table":
        page.wait_for_selector(f'{scope} .bd-rows[data-ready="true"] td')
    elif kind == "checks":
        page.wait_for_selector(f'{scope} .bd-checks[data-ready="true"]')
    elif kind == "text":
        page.locator(f'{scope} textarea[aria-label="Note"]').fill("A note")


def _view_cycle(page, server, case_id, table, entry, rows):
    kind = entry["params"]["type"]
    before = len(steps_of(server, case_id, table))
    open_table(page, server, case_id, table)
    from_menu(page, f"view.{kind}")
    page.wait_for_selector(f'li.pb[data-op="view.{kind}"].is-selected')
    step = until(lambda: (now := steps_of(server, case_id, table)) and len(now) == before + 1 and now)[-1]
    scope = f'aside.fe[data-id="{step["id"]}"]'
    page.wait_for_selector(f"{scope} .pb-body")
    fill_view(page, kind, scope)
    if kind == "text":
        until(lambda: next(s for s in steps_of(server, case_id, table) if s["id"] == step["id"])["params"]["spec"].get("text") == "A note")
    node = f'li.pb[data-id="{step["id"]}"]'
    assert page.locator(f"{node} .pb-title").inner_text() == entry["label"]
    page.click(f"{node} .pb-tools .ui-switch")
    page.wait_for_selector(f"{node}.is-off")
    until(lambda: next(s for s in steps_of(server, case_id, table) if s["id"] == step["id"]).get("enabled") is False)
    page.locator(f"{node} .pb-title").click()
    page.click(f'{scope} [data-act="delete"]')
    page.wait_for_selector(node, state="detached")
    page.locator(".fg-view").click(position={"x": 5, "y": 5})
    page.keyboard.press(UNDO)
    page.wait_for_selector(f"{node}.is-off")
    page.wait_for_selector(".ag-row .ag-cell")
    note(road="added at once", node=entry["label"], summary="", rows=len(rows), edit="its own body", off="yes", delete="yes", undo="yes")


# ---- by hand ---------------------------------------------------------------------------------------------------

def _by_hand_cycle(page, server, case_id, names, op):
    table = names["lanes"]
    before = [s["id"] for s in steps_of(server, case_id, table)]
    open_table(page, server, case_id, table)
    page.wait_for_load_state("networkidle")   # the grid takes typing once its rows and columns have settled
    if op == "edit_cells":
        col_id = page.locator(".ag-header-cell", has=page.locator(".cd-head-name", has_text=re.compile("^dest_region$"))).get_attribute("col-id")
        page.locator(f'.ag-center-cols-container .ag-row[row-index="0"] .ag-cell[col-id="{col_id}"]').click()
        page.keyboard.type("Somewhere")
        page.keyboard.press("Enter")
        page.wait_for_function("(c) => document.querySelector(`.ag-center-cols-container .ag-row[row-index=\"0\"] .ag-cell[col-id=\"${c}\"]`)?.textContent === 'Somewhere'", arg=col_id)
    else:
        page.locator('.ag-row[row-index="0"] .cd-tick').click()
        page.wait_for_selector(".dt-ticked")
        page.locator(".dt-ticked").get_by_role("button", name=re.compile("^Delete")).click()
    step = until(lambda: (now := steps_of(server, case_id, table)) and len(now) == len(before) + 1 and now)[-1]
    assert step["op"] == op
    node = f'li.pb[data-id="{step["id"]}"]'
    page.wait_for_selector(node)
    assert page.locator(f'aside.fe[data-id="{step["id"]}"] [data-act="edit"]').count() == 0  # made in the grid: no form
    page.click(f"{node} .pb-tools .ui-switch")
    page.wait_for_selector(f"{node}.is-off")
    page.locator(f"{node} .pb-title").click()
    page.click(f'aside.fe[data-id="{step["id"]}"] [data-act="delete"]')
    page.wait_for_selector(node, state="detached")
    page.locator(".fg-view").click(position={"x": 5, "y": 5})
    page.keyboard.press(UNDO)
    page.wait_for_selector(f"{node}.is-off")
    page.wait_for_selector(".ag-row .ag-cell")
    note(road="typed in the grid" if op == "edit_cells" else "rows ticked in the grid", node=page.locator(f"{node} .pb-title").inner_text(),
         summary=page.locator(f"{node} .pb-sum").inner_text(), rows=None, edit="- (made in the grid)", off="yes", delete="yes", undo="yes")


def _branch_cycle(page, server, case_id, names):
    table = names["shipments"]
    call(server, "POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": "filter", "params": {"where": {"col": "units", "op": ">", "value": 10}}})
    step = steps_of(server, case_id, table)[-1]
    open_table(page, server, case_id, table)
    page.locator(f'li.pb[data-id="{step["id"]}"] .pb-title').click()
    page.click(f'aside.fe[data-id="{step["id"]}"] [data-act="split"]')
    made = made_table(page, table)
    halves = [nid for nid, node in state(server, case_id)["recipe"]["nodes"].items() if node["kind"] == "branch"]
    assert made in halves and len(halves) == 2
    for half in halves:
        page.wait_for_selector(f'.dv-list-item[data-table="{half}"][data-kind="branch"] .dv-list-icon')
    # both halves stand one level in, right under the table they split
    listed = page.locator(".dv-list > li").evaluate_all("els => els.map((el) => [el.querySelector('button').dataset.table, el.dataset.depth])")
    at = [t for t, _ in listed].index(table)
    assert sorted(listed[at + 1:at + 3]) == sorted([[h, "1"] for h in halves])
    # choosing the other half moves the graph to it: its start reads the split table
    other = next(h for h in halves if h != made)
    page.click(f'.dv-list-item[data-table="{other}"]')
    page.wait_for_function("(t) => location.hash.endsWith('/' + t)", arg=other)
    page.wait_for_selector(f'li.fg-in[data-table="{table}"]')
    assert page.locator("li.pb-source .pb-title").inner_text() == "Branch"
    note(road="Split in two on a filter node", node="Branch", summary=page.locator("li.pb-source .pb-sum").get_attribute("title") or "",
         rows=state(server, case_id)["nodes"][other]["rows"], edit="-", off="-", delete="-", undo="-")


@pytest.fixture
def record(request):
    SEEN.clear()
    yield
    if COVERAGE:
        with open(COVERAGE, "a", encoding="utf-8") as out:
            out.write(json.dumps({"eid": request.node.callspec.params["eid"], **SEEN}) + "\n")


@pytest.mark.parametrize("eid", _entries())
def test_every_catalog_entry_through_the_graph(eid, eda, catalog, page, shipments_csv, record):
    server, case_id, names = eda
    entry = entry_of(catalog, eid)
    kind, key = eid.split(".", 1)
    if kind == "op" and key in BY_HAND:
        _by_hand_cycle(page, server, case_id, names, key)
    elif kind == "op":
        _step_cycle(page, server, case_id, names["shipments"], entry, shipments_csv, entry_of(catalog, "op.rename"))
    elif kind == "view":
        _view_cycle(page, server, case_id, names["shipments"], entry, shipments_csv)
    elif key == "branch":
        _branch_cycle(page, server, case_id, names)
    elif key in HIDDEN:
        # not in the add menu: the file is read by a drop or "Add files", the Stats and Pivot table views stand for
        # describe and pivot (their words find the view)
        open_table(page, server, case_id, names["shipments"])
        page.click('.pp-add[data-at="end"]')
        page.wait_for_selector(".dv-ops-item")
        assert page.locator(f'.dv-ops-item[data-entry="kind.{key}"]').count() == 0
        if key in ("describe", "pivot"):
            page.locator(".dv-ops-body input").fill(entry["synonyms"][0])
            page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
            assert page.locator(".dv-ops-item").first.get_attribute("data-entry") == {"describe": "view.stats", "pivot": "view.pivot"}[key]
        note(road={"source": "a file: drop or Add files", "describe": "the Stats view", "pivot": "the Pivot table view"}[key], node=entry["label"])
    else:
        _table_cycle(page, server, case_id, names, entry)
