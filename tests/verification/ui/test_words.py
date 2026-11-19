"""Browser: the screens say little. Labels, numbers and buttons; no sentence where a label does (owner, 2026-11-18).

A made-up Polish warehouse EDA (a messy semicolon file with title lines, a total row, a footnote, decimal commas
and day-first dates; a second table of regions) is opened on six screens: the start page, Flow with a join and
the editor open, Map, the vertical layout, the import settings of the messy file, and a node that failed.
On each, every visible text line, and every aria-label / title / placeholder of a visible element, is read.
User data (grid cells, column names in the grid header, code cells) is not the app speaking and is left out.

    test_every_line_on_screen_is_short     no visible line over WORDS words, unless ALLOWED names it with a reason
    test_screenshots                       WORDS_SHOTS=<folder>: the six screens at 1440 light (also 1100 / dark)
    WORDS_DUMP=<file>                      writes every line read, with its screen and word count (the inventory)
"""

from __future__ import annotations

import json
import os
import re
import uuid
import urllib.request

import pytest

from tests.verification.ui.conftest import App

WORDS = 8  # a visible line longer than this is a sentence; the page has labels, numbers and buttons
ERROR_WORDS = 16  # a refusal names its cause in one line
LINE_WORDS = 16  # a node's settings line (.pb-sum, the editor's head) and a file's row census (.ds-note): settings, no prose
LINES = ("pb-sum", "fe-sentence", "ds-note")
ALLOWED: dict[str, str] = {  # line (with digits as #) -> why it may be longer
}
SHOTS = os.environ.get("WORDS_SHOTS")
DUMP = os.environ.get("WORDS_DUMP")

RAPORT = (
    "Raport magazynowy\n"
    "Stan na 31.01.2026\n"
    "\n"
    "magazyn;data;ilosc;waga;jedn;cena;aktywny\n"
    "Kraków;03.01.2026;12;1,5;kg;12,50;tak\n"
    "Gdańsk;04.01.2026;7;3,2;lb;8,00;nie\n"
    "Poznań;13.01.2026;;2,0;kg;;tak\n"
    "Kraków;14.01.2026;5;0,8;g;1200,00;\n"
    "Łódź;15.01.2026;9;4,4;kg;30,10;tak\n"
    "Gdańsk;20.01.2026;3;1,1;kg;5,25;nie\n"
    "Razem;;36;;;1255,85;\n"
    "\n"
    "Źródło: dział logistyki\n"
)
REGIONY = "magazyn,region\nKraków,Południe\nGdańsk,Północ\nPoznań,Zachód\nŁódź,Centrum\n"
UWAGI = "kod,opis,liczba\nA1,pierwsza,4\nB2,druga,8\nC3,trzecia,15\n"


def upload(app: App, case_id: str, files: dict[str, bytes]) -> dict:
    boundary = f"----words{uuid.uuid4().hex}"
    body = b""
    for name, data in files.items():
        body += (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
                 "Content-Type: text/csv\r\n\r\n").encode() + data + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    request = urllib.request.Request(app.base + f"/api/cases/{case_id}/files", data=body, method="POST",
                                     headers={"X-Auger": "1", "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        return json.loads(answer.read())


def step(app: App, case_id: str, table: str, op: str, params: dict) -> str:
    return app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": op, "params": params})["step_id"]


@pytest.fixture
def eda(app):
    """The raport joined to the regions (Filter, Sort, a histogram), a Group by, and a table whose last step fails."""
    case_id = app.new_case("Magazyn styczeń")
    upload(app, case_id, {"raport.csv": RAPORT.encode(), "regiony.csv": REGIONY.encode(), "uwagi.csv": UWAGI.encode()})
    names = {node["name"]: nid for nid, node in app.get(case_id, "/state?wait=1")["recipe"]["nodes"].items()}
    raport, regiony, uwagi = names["raport"], names["regiony"], names["uwagi"]
    joined = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "join", "inputs": [raport, regiony],
                                                               "params": {"on": [{"left": "magazyn", "right": "magazyn"}], "how": "left"}})["id"]
    keep = step(app, case_id, joined, "filter", {"where": {"col": "magazyn", "op": "in", "value": ["Kraków", "Gdańsk", "Łódź"]}})
    step(app, case_id, joined, "sort", {"by": [{"col": "data", "dir": "desc"}]})
    step(app, case_id, joined, "view", {"type": "histogram", "title": "", "spec": {"col": "region"}, "height": None})
    app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "group", "inputs": [joined],
                                                     "params": {"by": [{"col": "region"}], "aggs": [{"agg": "sum", "col": "ilosc"}]}})
    step(app, case_id, uwagi, "formula", {"name": "podwojona", "expr": "liczba * 2"})
    broken = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "group", "inputs": [uwagi],
                                                               "params": {"by": [{"col": "kod"}], "aggs": [{"agg": "sum", "col": "podwojona"}]}})["id"]
    step(app, case_id, uwagi, "drop_columns", {"cols": ["podwojona"]})  # the Group by now reads a column that is gone
    assert app.get(case_id, "/state?wait=1")["nodes"][broken]["status"] == "error"
    return {"case": case_id, "raport": raport, "joined": joined, "filter": keep, "broken": broken}


def open_table(page, app: App, case_id: str, table: str) -> None:
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".fg-node")


# Everything the app writes on screen: text lines grouped by their block, plus the attributes read aloud or shown on
# hover. User data is left out: grid cells and headers, code cells, inputs, chart labels.
READ = """() => {
  const userData = '.ag-cell, .ag-header-cell, .ag-header-group-cell, .ce, .mc-code, textarea, input, select option, pre, code, svg, canvas, .ds-table td, .bd-table td, .bd-table th, .fe-sentence-user';
  const visible = (el) => el && el.checkVisibility && el.checkVisibility({ checkOpacity: true, checkVisibilityCSS: true });
  const blockOf = (el) => {
    while (el && el !== document.body) {
      const d = getComputedStyle(el).display;
      if (!d.startsWith('inline') && d !== 'contents') return el;
      el = el.parentElement;
    }
    return document.body;
  };
  const lines = new Map();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const el = node.parentElement;
    if (!node.textContent.trim() || !visible(el) || el.closest(userData) || el.closest('script, style, template')) continue;
    const block = blockOf(el);
    if (!lines.has(block)) lines.set(block, block);
  }
  const out = [];
  for (const block of lines.keys()) {
    // the block's own text: its text and inline children, not the blocks inside it
    let text = '';
    const take = (el) => {
      for (const child of el.childNodes) {
        if (child.nodeType === 3) text += child.textContent;
        else if (child.nodeType === 1 && !child.closest(userData) && visible(child)) {
          const d = getComputedStyle(child).display;
          if (d.startsWith('inline') || d === 'contents') take(child); else text += '\\n';
        }
      }
    };
    take(block);
    for (const piece of text.split('\\n')) {
      const clean = piece.replace(/\\s+/g, ' ').trim();
      if (/[A-Za-zÀ-ž]{2}/.test(clean)) out.push({ kind: block.closest('[role=alert], .is-error, .pb-error, .ui-banner-error') ? 'error' : 'text', text: clean, cls: block.className && String(block.className).slice(0, 60) });
    }
  }
  for (const el of document.querySelectorAll('[aria-label], [title], [placeholder], [data-tip]')) {
    if (!visible(el) || el.closest('.ag-cell, .ag-header-cell')) continue;
    for (const name of ['aria-label', 'title', 'placeholder', 'data-tip']) {
      const value = (el.getAttribute(name) || '').replace(/\\s+/g, ' ').trim();
      if (/[A-Za-zÀ-ž]{2}/.test(value)) out.push({ kind: name, text: value, cls: String(el.className || '').slice(0, 60) });
    }
  }
  return out;
}"""


def words(text: str) -> int:
    """Runs holding a letter: numbers are not words (tests/qa/test_word_limits.py counts the same way)."""
    return len([run for run in text.split() if re.search(r"[^\W\d_]", run)])


def limit(line: dict) -> int:
    if line["kind"] == "error":
        return ERROR_WORDS
    return LINE_WORDS if any(name in (line.get("cls") or "").split() for name in LINES) else WORDS


def screens(page, app: App, eda: dict):
    """(name, page at that screen) for each of the six screens, in order."""
    case_id = eda["case"]
    page.goto(f"{app.base}/#/")
    page.wait_for_selector("li.home-row")
    yield "start"
    open_table(page, app, case_id, eda["joined"])
    page.click(f'li.fg-node[data-id="{eda["filter"]}"] .pb-title')
    page.keyboard.press("Enter")
    page.wait_for_selector(f'aside.fe[data-id="{eda["filter"]}"] .dp-form')
    page.wait_for_selector(".ag-row .ag-cell")
    yield "flow-editor"
    page.keyboard.press("Escape")
    page.click('.dv-view-switch [role="radio"]:has-text("Map")')
    page.wait_for_selector("li.mc .ce")
    yield "map"
    page.click('.dv-view-switch [role="radio"]:has-text("Flow")')
    page.wait_for_selector(".fg-node")
    page.click('.dv-layout-switch [role="radio"][aria-label="Vertical"]')
    page.wait_for_selector('.fg[data-dir="down"]')
    yield "vertical"
    page.click('.dv-layout-switch [role="radio"][aria-label="Horizontal"]')
    page.wait_for_selector('.fg[data-dir="right"]')
    open_table(page, app, case_id, eda["raport"])
    page.locator('.pb-source [data-act="edit"]').click()
    page.wait_for_selector("dialog.ds-dialog .ds-table")
    yield "import"
    page.keyboard.press("Escape")
    open_table(page, app, case_id, eda["broken"])
    page.wait_for_selector(".pb-error")
    yield "error"


def read_all(page, app: App, eda: dict, shoot: str | None = None) -> list[dict]:
    seen = []
    for name in screens(page, app, eda):
        page.wait_for_timeout(400)
        if shoot:
            os.makedirs(os.path.dirname(shoot), exist_ok=True)
            page.screenshot(path=shoot.replace("{screen}", name))
        seen += [{"screen": name, **line, "words": words(line["text"])} for line in page.evaluate(READ)]
    return seen


def test_every_line_on_screen_is_short(app, page, eda, watch):
    watch.allow(r"http 400: POST .*/nodes/\w+/profile")  # the column facts of the table that fails: refused, by design
    seen = read_all(page, app, eda)
    if DUMP:
        with open(DUMP, "w", encoding="utf-8") as out:
            json.dump(seen, out, ensure_ascii=False, indent=1)
    assert {line["screen"] for line in seen} == {"start", "flow-editor", "map", "vertical", "import", "error"}
    long = sorted({
        f'{line["screen"]} [{line["kind"]}] {line["words"]} words: {line["text"]!r}'
        for line in seen
        if line["words"] > limit(line) and re.sub(r"\d+", "#", line["text"]) not in ALLOWED
    })
    assert not long, "\n".join(long)


@pytest.mark.skipif(not SHOTS, reason="screenshots only when WORDS_SHOTS names a folder")
@pytest.mark.parametrize("width,dark", [(1440, False), (1440, True), (1100, False)])
def test_screenshots(app, new_page, eda, width, dark, watch):
    watch.allow(r"http 400: POST .*/nodes/\w+/profile")
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": 900})
    read_all(page, app, eda, shoot=os.path.join(SHOTS, f"{{screen}}-{width}-{'dark' if dark else 'light'}.png"))
