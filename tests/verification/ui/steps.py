"""What a person does in the workspace, as small functions the journey and the flows share.

Every function waits for the result a person would see (never a fixed pause), so a `Clock` around it
measures what the person waits for.
"""

from __future__ import annotations

import re
import time
from contextlib import contextmanager

WAIT_LIMIT_S = 2.0  # anything a person waits longer for is a finding
BOARD = "li.pb[data-op]"
UNDO = "ControlOrMeta+z"
REDO = "ControlOrMeta+Shift+z"


class Clock:
    """Times the stages of a flow and the single waits inside them."""

    def __init__(self):
        self.rows: list[dict] = []
        self._stage: dict | None = None

    @contextmanager
    def stage(self, name: str):
        self._stage = {"stage": name, "total": 0.0, "longest": 0.0, "what": "", "waits": 0}
        start = time.perf_counter()
        try:
            yield
        finally:
            self._stage["total"] = time.perf_counter() - start
            self.rows.append(self._stage)
            self._stage = None

    @contextmanager
    def wait(self, what: str):
        """One action and the wait for its result."""
        start = time.perf_counter()
        yield
        took = time.perf_counter() - start
        stage = self._stage
        if stage is not None:
            stage["waits"] += 1
            if took > stage["longest"]:
                stage["longest"], stage["what"] = took, what

    def table(self) -> str:
        lines = [f"{'stage':<34}{'total s':>8}{'waits':>7}{'longest s':>11}  the longest wait",
                 "-" * 96]
        for r in self.rows:
            lines.append(f"{r['stage']:<34}{r['total']:>8.2f}{r['waits']:>7}{r['longest']:>11.2f}  {r['what']}")
        lines.append(f"{'whole journey':<34}{sum(r['total'] for r in self.rows):>8.2f}")
        return "\n".join(lines)

    def slow(self, limit: float = WAIT_LIMIT_S) -> list[str]:
        return [f"{r['stage']}: {r['what']} took {r['longest']:.2f} s" for r in self.rows if r["longest"] > limit]


def until(check, timeout: float = 15.0, every: float = 0.05):
    """Poll a Python check (an API read, say) until it returns something true; return that."""
    end = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError("still not true after %.0f s" % timeout)
        time.sleep(every)


# ---- what the server holds ------------------------------------------------------------------------------------

def state(app, case_id: str) -> dict:
    return app.get(case_id, "/state?wait=1")


def steps_of(app, case_id: str, table: str) -> list[dict]:
    return state(app, case_id)["recipe"]["nodes"][table]["steps"]


def tables(app, case_id: str) -> dict[str, str]:
    """{name: id} of the case's tables."""
    return {node["name"]: nid for nid, node in state(app, case_id)["recipe"]["nodes"].items()}


def read(app, case_id: str, table: str, what: str, body: dict) -> dict:
    """A read of a table (rows, pivot, stats, histogram), at a step when the body says `at`."""
    return app.call("POST", f"/api/cases/{case_id}/nodes/{table}/{what}", body)


# ---- cases and tables -----------------------------------------------------------------------------------------

def new_case(page, base: str) -> str:
    page.goto(base + "/")
    page.get_by_role("button", name="New EDA").click()
    page.wait_for_selector(".app-case")
    page.wait_for_selector("input.dv-file", state="attached")
    return page.evaluate("location.hash").split("/")[2]


def add_files(page, paths: list[str], count: int) -> None:
    """The hidden file input is the same road as a drop on the window."""
    page.set_input_files("input.dv-file", paths)
    page.wait_for_function("n => document.querySelectorAll('.dv-list-item').length === n", arg=count)
    page.wait_for_selector(".ag-row .ag-cell")


def open_case(page, app, case_id: str, table: str = "") -> str:
    """Open the case (on a table, or where it opens by itself): the id of the table on screen."""
    page.goto(f"{app.base}/#/c/{case_id}" + (f"/t/{table}" if table else ""))
    page.wait_for_selector(".ag-row .ag-cell")
    return page.url.rsplit("/", 1)[1]


def table_name(page) -> str:
    return page.locator(".dv-bar .dt-name").inner_text().strip()


def named(page, name: str) -> None:
    page.wait_for_function("n => document.querySelector('.dv-bar .dt-name')?.textContent.trim() === n", arg=name)


def open_table(page, name: str) -> str:
    """Click a table in the list on the left: its id, once its path and its rows are on screen."""
    page.locator(".dv-list-item", has=page.get_by_text(name, exact=True)).click()
    named(page, name)
    page.wait_for_selector(".ag-row .ag-cell")
    return page.url.rsplit("/", 1)[1]


# ---- the graph of the Flow view, its nodes and the editor beside it --------------------------------------------
# A node of the graph is `li.pb[data-id=<step id>][data-op]` (BOARD): icon, name, one line, rows, the switch.
# What the selected node holds (its form, chart or view) is drawn in the editor: `aside.fe[data-id=<step id>]`.

def ops(page) -> list[str]:
    return page.locator(BOARD).evaluate_all("els => els.map((el) => el.dataset.op)")


def board(step: dict | str) -> str:
    """The node of a step in the graph."""
    return f'li.pb[data-id="{step if isinstance(step, str) else step["id"]}"]'


def editor(step: dict | str) -> str:
    """The editor beside the graph while that step is selected: the scope of its form or its view."""
    return f'aside.fe[data-id="{step if isinstance(step, str) else step["id"]}"]'


def select(page, step: dict | str) -> str:
    """Click a node: it is selected and its editor is open. Returns the editor's selector."""
    page.locator(board(step) + " .pb-title").click()
    page.wait_for_selector(board(step) + ".is-selected")
    page.wait_for_selector(editor(step))
    return editor(step)


def shows(page, rows: str, at: str | None = None) -> None:
    """Wait for the preview's header: its "rows × columns" (or the start of it) and, when given, the place."""
    page.wait_for_function(
        "([rows, at]) => document.querySelector('.dt-size')?.textContent.startsWith(rows) && (at === null || document.querySelector('.dt-at')?.textContent === at)",
        arg=[rows, at])


def preview_in_view(page) -> None:
    """The table preview is on screen, inside the window, with its column names and rows."""
    seen = page.evaluate("""() => {
      const pane = document.querySelector('.dv-preview');
      if (!pane) return null;
      const box = pane.getBoundingClientRect();
      return { inside: box.top >= 0 && box.left >= 0 && box.bottom <= innerHeight + 1 && box.right <= innerWidth + 1, height: box.height,
               heads: pane.querySelectorAll('.ag-header-cell').length, rows: pane.querySelectorAll('.ag-center-cols-container .ag-row').length };
    }""")
    assert seen and seen["inside"] and seen["height"] >= 190 and seen["heads"] >= 1 and seen["rows"] >= 1, seen


def add(page, word: str, at: str = "end") -> None:
    """Open the add menu at a place, type, take the first match."""
    page.click(f'.pp-add[data-at="{at}"]')
    box = page.locator(".dv-ops-body input")
    box.fill(word)
    page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
    box.press("Enter")


def add_view(page, app, case_id: str, table: str, word: str, kind: str) -> tuple[str, str]:
    """Add a view node at the end: (its step id, the selector of its editor, where its body is drawn)."""
    before = len(steps_of(app, case_id, table))
    add(page, word)
    page.wait_for_selector(f'{BOARD}[data-op="view.{kind}"].is-selected')
    page.wait_for_selector(f'aside.fe[data-op="view.{kind}"] .pb-body')
    listed = until(lambda: (now := steps_of(app, case_id, table)) and len(now) == before + 1 and now)
    assert listed[-1]["op"] == "view" and listed[-1]["params"]["type"] == kind
    return listed[-1]["id"], editor(listed[-1])


def form(page, label: str):
    """The form of a new node, open in the editor."""
    found = page.locator(f'.pb-draft form[aria-label="{label}"]')
    found.wait_for()
    return found


def pick_column(page, scope: str, label: str, name: str) -> None:
    page.click(f'{scope} input[aria-label="{label}"]')
    page.keyboard.type(name)
    page.locator(".ui-option", has=page.locator(".ui-option-label", has_text=re.compile(f"^{re.escape(name)}$"))).click()


def says(page, text: str) -> None:
    """The one line of a form that says what it would do."""
    page.wait_for_function("(text) => document.querySelector('.dp-preview-head')?.textContent === text", arg=text)


def apply(page) -> None:
    """Apply the open form: the new node is in the graph, selected."""
    page.locator(".pb-draft .dp-form").get_by_role("button", name=re.compile("^Apply")).click()
    page.wait_for_selector(".pb-draft", state="detached")
    page.wait_for_selector("li.pb.is-selected")


def to_end(page) -> None:
    page.locator(".pp-end").click()
    page.wait_for_selector(".pp-end.is-selected")


def bars(page, scope: str) -> dict[str, int]:
    """The bars of a histogram view: {label: rows}. scope: its editor."""
    page.wait_for_selector(f'{scope} .bd-hist[data-ready="true"]')
    found = page.locator(f"{scope} .bh-bar").evaluate_all("els => els.map((el) => [el.dataset.label, el.querySelector('.bh-n').textContent])")
    return {label: int(n.replace(",", "")) for label, n in found}


def pivot_grid(page, scope: str) -> tuple[list[str], list[list[str]]]:
    """The grid of a pivot view as it reads: (column names, rows of cells). scope: its editor."""
    page.wait_for_selector(f'{scope} .bd-pivot[data-ready="true"]')
    return page.evaluate("""(scope) => {
      const grid = document.querySelector(`${scope} .bp-grid`);
      return [[...grid.querySelectorAll('thead th')].map((th) => th.textContent.replace(/ [↑↓]$/, '')),
              [...grid.querySelectorAll('tbody tr')].map((tr) => [...tr.children].map((cell) => cell.textContent))];
    }""", scope)


def chart_data(page, scope: str) -> list[list[str]]:
    """The Data grid of a chart view, numbers in full: rows of [label, value, ...]. scope: its editor."""
    if page.get_attribute(f'{scope} [data-act="data"]', "aria-pressed") != "true":
        page.click(f'{scope} [data-act="data"]')
    page.wait_for_selector(f"{scope} .cp-grid tbody tr")
    return page.evaluate("""(scope) => [...document.querySelectorAll(`${scope} .cp-grid tbody tr`)].map((tr) =>
      [...tr.children].map((td) => td.dataset.v ?? td.textContent))""", scope)


def drag(page, selector: str, dx: int, dy: int) -> None:
    at = page.locator(selector).bounding_box()
    x, y = at["x"] + at["width"] / 2, at["y"] + at["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx / 2, y + dy / 2)
    page.mouse.move(x + dx, y + dy)
    page.mouse.up()
