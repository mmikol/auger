"""The code editors are Monaco, the editor of VS Code (agent editor; the owner, 2026-11-18 22:40: "make ALL code block
IDEs like viz code, not like a word doc").

A small Portuguese file of our own, so every number below is worked out by hand (column names with accents and spaces,
to be quoted in each language):

vendas  código  produto        preço unitário  quantidade  data
        1       café           3.5             10          2025-05-01
        2       chá            2.25            4           2025-05-02
        3       pão de queijo  1.8             25          2025-05-02
        4       café           3.5             -           2025-05-03

quantidade > 5 keeps 1 and 3; "preço unitário" * "quantidade" is 35, 9, 45 and blank.

What is checked: a Map cell becomes Monaco and types like VS Code (brackets and quotes close, a column is completed in
quotes, Cmd+/ comments, Cmd+Enter runs, Cmd+S saves); a draft typed in the cell shows in the dock's Code tab and back;
an SQL cell completes quoted names and DuckDB's functions and explains a function on hover; the last error's line is
marked with its message on hover; a formula box of a form is one line, completes a column and Enter applies the form;
the theme follows the app's light and dark; without Monaco's files every editor is the textarea editor; a Map of 200
cells opens at once and makes its editors as they come into sight (measured). Screenshots (1440 light / dark, 1100
light: a Map cell, the dock's Code tab with suggestions open, a formula box) go to the folder named by EDITOR_SHOTS."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from tests.verification.ui.code_box import box, caret_at, caret_to_end, code_in, focus_code, set_code, wait_code, wait_code_is
from tests.verification.ui.conftest import App
from tests.verification.ui.steps import until
from tests.verification.ui.test_map import add_step, recipe, rows, to_view, upload

SALES = ('código,produto,preço unitário,quantidade,data\n1,café,3.5,10,2025-05-01\n2,chá,2.25,4,2025-05-02\n'
         '3,pão de queijo,1.8,25,2025-05-02\n4,café,3.5,,2025-05-03\n')
MOD = "ControlOrMeta"
SHOTS = os.environ.get("EDITOR_SHOTS")
OVER_5 = 'def node(df):\n    # quantidade acima de 5\n    return df[df["quantidade"].gt(5).fillna(False)]\n'


def make_eda(app: App) -> tuple[str, str]:
    case_id = app.new_case("Vendas")
    upload(app, case_id, {"vendas.csv": SALES})
    nodes = app.get(case_id, "/state?wait=1")["recipe"]["nodes"]
    return case_id, next(nid for nid, node in nodes.items() if node["name"] == "vendas")


@pytest.fixture
def eda(app):
    return make_eda(app)


def cell(step: str) -> str:
    return f'li.mc[data-id="{step}"] .ce'


def open_map(page, app: App, case_id: str, table: str) -> None:
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".ag-row .ag-cell")
    to_view(page, "Map")
    page.wait_for_selector('li.mc[data-id="start"] .ce')


def live(page, sel: str, part: str | None = None) -> None:
    """The editor is Monaco (and holds `part`: a cell's code comes from the server after the cell is drawn)."""
    page.wait_for_selector(f'{sel}[data-engine="monaco"]')
    if part is not None:
        wait_code(page, sel, part)


def suggestions(page) -> list[str]:
    page.wait_for_selector(".suggest-widget.visible .monaco-list-row")
    return page.locator(".suggest-widget.visible .monaco-list-row .label-name").all_inner_texts()


def css_colour(page, variable: str) -> str:
    """What a CSS variable of the app resolves to, as the browser writes a colour (rgb(...))."""
    return page.evaluate("""name => { const el = document.createElement('span'); el.style.color = `var(${name})`; document.body.appendChild(el);
      const c = getComputedStyle(el).color; el.remove(); return c; }""", variable)


def word_colour(page, sel: str, word: str) -> str:
    """The colour Monaco draws a word of the code in (once the line is drawn)."""
    return page.wait_for_function("""([sel, word]) => { const el = document.querySelector(sel);
      const span = el && [...el.querySelectorAll('.view-line span span')].find((s) => s.textContent.replace(/\u00a0/g, ' ').trim() === word);
      return span ? getComputedStyle(span).color : null; }""", arg=[sel, word]).json_value()


def shot(page, name: str) -> None:
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


def test_a_map_cell_types_like_vs_code_brackets_close_a_column_is_completed_and_cmd_slash_comments(app, page, eda):
    case_id, sales = eda
    step = add_step(app, case_id, sales, "python", {"code": "def node(df):\n    return df\n"})
    open_map(page, app, case_id, sales)
    live(page, cell(step))                                   # in sight: Monaco, made without a click
    assert page.locator(f"{cell(step)} .monaco-editor .line-numbers").count() >= 2
    # the colours are the app's: a keyword in --tk-k, the background --code-bg
    assert word_colour(page, cell(step), "def") == css_colour(page, "--tk-k")
    assert word_colour(page, cell(step), "return") == css_colour(page, "--tk-k")

    caret_at(page, cell(step), 2, len("    return df") + 1)   # after "return df"
    page.keyboard.type("[", delay=25)
    wait_code(page, cell(step), "return df[]")              # the bracket closed itself
    page.keyboard.type('"', delay=25)
    wait_code(page, cell(step), 'return df[""]')
    listed = suggestions(page)                               # the quote asks for the columns coming in
    assert {"código", "produto", "preço unitário", "quantidade", "data"} <= set(listed)
    page.keyboard.type("quan", delay=25)
    page.wait_for_function("() => [...document.querySelectorAll('.suggest-widget.visible .monaco-list-row .label-name')].map((e) => e.textContent).join() === 'quantidade'")
    page.keyboard.press("Enter")
    wait_code(page, cell(step), '    return df["quantidade"]\n')   # in quotes, the auto-closed quote and bracket kept once

    page.keyboard.press(f"{MOD}+/")
    wait_code(page, cell(step), '    # return df["quantidade"]\n')
    page.keyboard.press(f"{MOD}+/")
    wait_code(page, cell(step), '    return df["quantidade"]\n')
    lines = lambda: [line.strip() for line in code_in(page, cell(step)).split("\n") if line.strip()]
    page.keyboard.press("Alt+ArrowUp")                       # move the line up (its indent follows the lines around, as in VS Code)
    until(lambda: lines() == ['return df["quantidade"]', "def node(df):"])
    page.keyboard.press("Alt+ArrowDown")
    until(lambda: lines() == ["def node(df):", 'return df["quantidade"]'])
    page.keyboard.press("Shift+Alt+ArrowDown")               # copy the line down
    until(lambda: lines() == ["def node(df):", 'return df["quantidade"]', 'return df["quantidade"]'])
    page.keyboard.press(f"{MOD}+z")
    until(lambda: lines() == ["def node(df):", 'return df["quantidade"]'])
    wait_code(page, cell(step), '\n    return df["quantidade"]\n')
    page.wait_for_selector(f'li.mc[data-id="{step}"].is-unsaved')   # the draft is the cell's, as before
    shot(page, "map-cell-1440-light")


def test_cmd_enter_runs_and_cmd_s_saves_from_the_code(app, page, eda):
    case_id, sales = eda
    step = add_step(app, case_id, sales, "python", {"code": "def node(df):\n    return df\n"})
    open_map(page, app, case_id, sales)
    live(page, cell(step), "def node")
    set_code(page, cell(step), OVER_5)
    focus_code(page, cell(step))
    page.keyboard.press(f"{MOD}+Enter")
    page.wait_for_selector('.dt-at[data-at="run"]')
    assert " ".join(page.locator(".dv-preview .dt-size").inner_text().split()) == "2 × 5"
    assert recipe(app, case_id)["nodes"][sales]["steps"][-1]["params"]["code"] == "def node(df):\n    return df\n"   # a run saves nothing
    page.keyboard.press(f"{MOD}+s")
    until(lambda: recipe(app, case_id)["nodes"][sales]["steps"][-1]["params"]["code"] == OVER_5)
    assert [str(row[1]) for row in rows(app, case_id, sales)] == ["1", "3"]
    page.wait_for_selector(f'li.mc[data-id="{step}"]:not(.is-unsaved)')


def test_a_draft_typed_in_the_map_cell_shows_in_the_dock_and_back(app, page, eda):
    case_id, sales = eda
    step = add_step(app, case_id, sales, "python", {"code": "def node(df):\n    return df\n"})
    open_map(page, app, case_id, sales)
    live(page, cell(step), "def node")
    page.locator(f'li.mc[data-id="{step}"] .mc-title').click()
    caret_to_end(page, cell(step))
    page.keyboard.type("# olá", delay=25)
    wait_code(page, cell(step), "# olá")
    page.locator('.dk-pane:not([hidden]) .dk-tabs').get_by_role("tab", name="Code", exact=True).click()
    dock = f'.dk-code[data-id="{step}"] .ce'
    page.wait_for_selector(f'{dock}[data-engine="monaco"]')
    wait_code_is(page, dock, code_in(page, cell(step)))
    caret_to_end(page, dock)
    page.keyboard.type(" e tchau", delay=25)
    wait_code(page, cell(step), "# olá e tchau")              # typed in the dock, shown in the cell
    assert code_in(page, dock) == code_in(page, cell(step))
    page.locator('.dk-code [data-act="discard"]').click()
    wait_code_is(page, cell(step), "def node(df):\n    return df\n")
    wait_code_is(page, dock, "def node(df):\n    return df\n")
    # the dock's minimap: off, turned on from the editor's own menu (F1 lists it too), kept in this browser; cells have none
    assert page.locator(f"{dock} .minimap").count() == 0 or not page.locator(f"{dock} .minimap").is_visible()
    page.locator(dock).evaluate("el => el.ceApi.editor().getAction('auger.minimap').run()")
    page.wait_for_selector(f"{dock} .minimap", state="visible")
    assert page.evaluate("() => localStorage.getItem('auger.editor.minimap')") == "on"
    assert page.locator(f"{cell(step)} .minimap:visible").count() == 0


def test_an_sql_cell_completes_quoted_names_and_duckdb_functions_and_explains_them_on_hover(app, page, eda):
    case_id, sales = eda
    step = add_step(app, case_id, sales, "sql", {"sql": "SELECT *\nFROM input\n"})
    open_map(page, app, case_id, sales)
    live(page, cell(step), "FROM input")
    assert page.locator(cell(step)).get_attribute("data-lang") == "sql"
    assert word_colour(page, cell(step), "SELECT") == css_colour(page, "--tk-k")
    caret_to_end(page, cell(step))
    page.keyboard.type('WHERE "', delay=25)
    assert "preço unitário" in suggestions(page)
    page.keyboard.type("preço", delay=25)
    page.keyboard.press("Enter")
    wait_code(page, cell(step), 'WHERE "preço unitário"')
    assert code_in(page, cell(step)).count('"') == 2           # the quote typed and its closing one were replaced, not doubled
    page.keyboard.type(" > 2 AND strf", delay=25)
    assert "strftime" in suggestions(page)
    page.keyboard.press("Escape")                              # the suggestions close; the keyboard stays in the code
    page.wait_for_selector(".suggest-widget.visible", state="hidden")
    assert page.evaluate("() => document.activeElement.classList.contains('ce-input')")
    page.keyboard.type("time", delay=25)
    page.keyboard.press("Escape")
    # hover over the function: its forms
    target = page.locator(f'{cell(step)} .view-line span span', has_text="strftime").first
    target.hover()
    page.wait_for_selector(".monaco-hover:not(.hidden)")
    page.wait_for_function("() => [...document.querySelectorAll('.monaco-hover')].some((el) => el.textContent.includes('strftime(') && el.textContent.includes('VARCHAR'))")


def test_the_last_error_marks_its_line_and_says_its_message_on_hover(app, page, eda):
    case_id, sales = eda
    step = add_step(app, case_id, sales, "python", {"code": "def node(df):\n    return df\n"})
    open_map(page, app, case_id, sales)
    live(page, cell(step), "def node")
    set_code(page, cell(step), 'def node(df):\n    # sem coluna\n    return df["nenhuma"]\n')
    focus_code(page, cell(step))
    page.keyboard.press(f"{MOD}+Enter")
    page.wait_for_selector(f'{cell(step)}[data-error-line="3"]')
    page.wait_for_selector(f"{cell(step)} .ce-mark")
    message = page.locator(f'li.mc[data-id="{step}"] .mc-error').inner_text()
    assert "nenhuma" in message
    page.locator(f'{cell(step)} .view-line span span', has_text='"nenhuma"').first.hover()
    page.wait_for_function("() => [...document.querySelectorAll('.monaco-hover')].some((el) => el.offsetParent !== null && el.textContent.includes('nenhuma'))")
    set_code(page, cell(step), OVER_5)
    focus_code(page, cell(step))
    page.keyboard.press(f"{MOD}+Enter")
    page.wait_for_selector('.dt-at[data-at="run"]')
    page.wait_for_selector(f"{cell(step)}:not([data-error-line])")
    assert page.locator(f"{cell(step)} .ce-mark").count() == 0


def add(page, word: str, at: str = "end") -> None:
    page.click(f'.pp-add[data-at="{at}"]')
    field = page.locator(".dv-ops-body input")
    field.fill(word)
    page.wait_for_function("document.querySelectorAll('.dv-ops-item').length > 0 && document.querySelectorAll('.dv-ops-group').length === 0")
    field.press("Enter")


def test_a_formula_box_is_one_line_that_completes_a_column_and_enter_applies_the_form(app, page, eda):
    case_id, sales = eda
    page.goto(f"{app.base}/#/c/{case_id}/t/{sales}")
    page.wait_for_selector(".ag-row .ag-cell")
    add(page, "Computed column")
    form = '.pb-draft form[aria-label="Computed column"]'
    page.wait_for_selector(form)
    page.locator(form).get_by_label("New name", exact=True).fill("total")
    expr = box(form, "Expression")
    page.wait_for_selector(f'{expr}.is-single')
    assert page.locator(f"{expr} .line-numbers, {expr} .ce-gutter").count() == 0   # no line numbers
    height = page.locator(expr).bounding_box()["height"]
    assert 26 <= height <= 32                                    # one line, as high as the form's other fields
    shot(page, "formula-box-static-1440-light")
    page.locator(expr).click()
    live(page, expr)
    page.keyboard.type('"pre', delay=25)
    assert suggestions(page)[0] == "preço unitário"
    page.keyboard.press("Enter")                                  # takes the suggestion, does not apply the form
    wait_code_is(page, expr, '"preço unitário"')
    page.keyboard.type(' * "quan', delay=25)
    assert suggestions(page)[0] == "quantidade"
    shot(page, "formula-box-suggest-1440-light")
    page.keyboard.press("Enter")
    wait_code_is(page, expr, '"preço unitário" * "quantidade"')
    assert page.locator(form).count() == 1
    page.keyboard.press("Enter")                                  # nothing open: Enter applies the form
    step = until(lambda: next((s for s in recipe(app, case_id)["nodes"][sales]["steps"] if s["op"] == "formula"), None))
    assert step["params"]["expr"] == '"preço unitário" * "quantidade"' and step["params"]["name"] == "total"
    table = app.get(case_id, f"/nodes/{sales}/rows?limit=10")
    at = 1 + [column["name"] for column in table["columns"]].index("total")   # each row starts with its id
    assert [row[at] for row in table["rows"]] == [35.0, 9.0, 45.0, None]


def test_the_sql_sheet_is_an_editor_its_tables_columns_complete_cmd_enter_runs_and_escape_closes(app, page, eda):
    case_id, sales = eda
    page.goto(f"{app.base}/#/c/{case_id}/t/{sales}")
    page.wait_for_selector(".ag-row .ag-cell")
    page.click('.pp-add[data-at="end"]')
    page.locator(".dv-ops-body input").fill("SQL table")
    page.locator('.dv-ops-item[data-entry="kind.sql"]').click()
    sheet = "dialog[open] .ds-sql-box .ce"
    page.wait_for_selector(f'{sheet}[data-engine="monaco"]')
    wait_code_is(page, sheet, "SELECT *\nFROM vendas\n")
    page.wait_for_function("sel => document.querySelector(sel).contains(document.activeElement)", arg=sheet)   # the keyboard is in it
    caret_to_end(page, sheet)
    page.keyboard.type('WHERE "', delay=25)
    assert {"quantidade", "preço unitário"} <= set(suggestions(page))
    page.keyboard.type("quan", delay=25)
    page.keyboard.press("Enter")
    page.keyboard.type(" > 5", delay=25)
    wait_code_is(page, sheet, 'SELECT *\nFROM vendas\nWHERE "quantidade" > 5')
    page.keyboard.press(f"{MOD}+Enter")
    page.wait_for_function("() => (document.querySelector('dialog[open] .ds-sql-bar .muted')?.textContent || '').startsWith('2 rows')")
    page.keyboard.press("Escape")                                   # nothing of the editor's own is open: the sheet closes
    page.wait_for_selector("dialog[open]", state="detached")
    assert not any(node["kind"] == "sql" for node in recipe(app, case_id)["nodes"].values())   # nothing was saved


def test_the_theme_follows_the_apps_light_and_dark(app, page, eda):
    case_id, sales = eda
    step = add_step(app, case_id, sales, "python", {"code": "def node(df):\n    return df\n"})
    open_map(page, app, case_id, sales)
    live(page, cell(step), "def node")
    background = lambda: page.locator(f"{cell(step)} .monaco-editor .lines-content").evaluate("el => getComputedStyle(el).backgroundColor")
    light = background()
    assert light == page.evaluate("() => { const el = document.createElement('div'); el.style.background = 'var(--code-bg)'; document.body.appendChild(el); const c = getComputedStyle(el).backgroundColor; el.remove(); return c; }")
    page.click(".app-theme")
    page.wait_for_function("() => document.documentElement.dataset.theme === 'dark'")
    page.wait_for_function("([sel, was]) => getComputedStyle(document.querySelector(sel + ' .monaco-editor .lines-content')).backgroundColor !== was", arg=[cell(step), light])
    assert background() == page.evaluate("() => { const el = document.createElement('div'); el.style.background = 'var(--code-bg)'; document.body.appendChild(el); const c = getComputedStyle(el).backgroundColor; el.remove(); return c; }")
    page.wait_for_function("""([sel, want]) => { const span = [...document.querySelectorAll(sel + ' .view-line span span')].find((s) => s.textContent === 'def');
      return !!span && getComputedStyle(span).color === want; }""", arg=[cell(step), css_colour(page, "--tk-k")])
    shot(page, "map-cell-1440-dark")


def test_without_monacos_files_every_editor_is_the_textarea_editor(app, page, eda, watch):
    case_id, sales = eda
    step = add_step(app, case_id, sales, "python", {"code": "def node(df):\n    return df\n"})
    watch.allow(r"vendor/monaco")
    page.route("**/vendor/monaco/**", lambda route: route.abort())
    open_map(page, app, case_id, sales)
    page.wait_for_selector(f'{cell(step)}[data-engine="plain"] textarea.ce-input')
    area = page.locator(f"{cell(step)} textarea.ce-input")
    area.fill(OVER_5)
    page.wait_for_selector(f'li.mc[data-id="{step}"].is-unsaved')
    area.press(f"{MOD}+s")
    until(lambda: recipe(app, case_id)["nodes"][sales]["steps"][-1]["params"]["code"] == OVER_5)


def test_two_hundred_cells_open_at_once_and_their_editors_are_made_as_they_come_into_sight(app, page, eda):
    """Measured, with generous limits: 200 cells open; the cells in sight become editors; a key typed in one is
    drawn within a frame or two; scrolling makes the next ones; ten formula boxes of a form open as fast as plain text."""
    case_id, sales = eda
    for i in range(199):
        add_step(app, case_id, sales, "sort", {"by": [{"col": "quantidade" if i % 2 else "código", "dir": "asc" if i % 3 else "desc"}]})
    began = time.perf_counter()
    open_map(page, app, case_id, sales)
    page.wait_for_function("() => document.querySelectorAll('li.mc .ce').length === 201 && [...document.querySelectorAll('li.mc .ce')].every((el) => el.ceApi && el.ceApi.value().startsWith('def node'))", timeout=60000)
    opened = time.perf_counter() - began
    page.wait_for_function("() => document.querySelectorAll('li.mc .ce[data-engine=\"monaco\"]').length > 0")
    page.wait_for_timeout(600)
    made = page.locator('li.mc .ce[data-engine="monaco"]').count()
    assert 0 < made < 60                                          # only the cells in sight (and a margin) are editors
    typed = page.evaluate("""async () => {
      const el = [...document.querySelectorAll('li.mc .ce[data-engine="monaco"]')].pop();
      const ed = el.ceApi.editor();
      ed.focus();
      ed.setPosition({ lineNumber: 1, column: 1 });
      const out = [];
      for (let i = 0; i < 12; i++) {
        const t = performance.now();
        ed.trigger('keyboard', 'type', { text: i % 2 ? '1' : '#' });
        await new Promise((r) => requestAnimationFrame(() => r()));
        await new Promise((r) => requestAnimationFrame(() => r()));
        out.push(performance.now() - t);
      }
      return out;
    }""")
    frames = page.evaluate("""async () => {
      const el = document.querySelector('.fg-view');
      const out = [];
      let last = performance.now();
      for (let i = 0; i < 60; i++) {
        el.scrollLeft += 160;
        await new Promise((r) => requestAnimationFrame(() => r()));
        const now = performance.now();
        out.push(now - last);
        last = now;
      }
      return out;
    }""")
    page.wait_for_timeout(800)
    later = page.locator('li.mc .ce[data-engine="monaco"]').count()
    median = lambda xs: sorted(xs)[len(xs) // 2]
    print(f"\n200 cells: open {opened:.2f} s, {made} editors made in sight; key median {median(typed):.1f} ms, worst {max(typed):.1f} ms; "
          f"scroll frame median {median(frames):.1f} ms, worst {max(frames):.1f} ms; {later} editors after scrolling")
    assert opened < 20 and median(typed) < 50 and median(frames) < 50 and later < 120


def test_ten_formula_boxes_make_their_editors_only_when_used(app, page, eda):
    case_id, sales = eda
    page.goto(f"{app.base}/#/c/{case_id}/t/{sales}")
    page.wait_for_selector(".ag-row .ag-cell")
    add(page, "Computed column")
    form = '.pb-draft form[aria-label="Computed column"]'
    page.wait_for_selector(form)
    for _ in range(9):
        page.locator(form).get_by_role("button", name="Column", exact=True).click()
    page.wait_for_function("sel => document.querySelectorAll(sel + ' .ce.is-single').length === 10", arg=form)
    assert page.locator(f'{form} .ce.is-single[data-engine="monaco"]').count() == 0   # plain coloured text until used
    began = time.perf_counter()
    page.locator(box(form, "Formula 5")).click()
    live(page, box(form, "Formula 5"))
    first = time.perf_counter() - began
    page.keyboard.type('"quantidade" + 1', delay=10)
    wait_code(page, box(form, "Formula 5"), '"quantidade" + 1')
    assert page.locator(f'{form} .ce.is-single[data-engine="monaco"]').count() == 1
    print(f"\nten formula boxes: the one clicked became an editor in {first * 1000:.0f} ms")
    assert first < 2.0


@pytest.mark.parametrize("width,dark", [(1440, False), (1440, True), (1100, False)])
def test_screenshots_of_a_cell_the_dock_with_suggestions_and_a_formula_box(app, new_page, eda, width, dark):
    if not SHOTS:
        pytest.skip("EDITOR_SHOTS names no folder")
    case_id, sales = eda
    page = new_page(dark=dark)
    page.set_viewport_size({"width": width, "height": 860})
    step = add_step(app, case_id, sales, "python", {"code": OVER_5})
    open_map(page, app, case_id, sales)
    page.locator(f'li.mc[data-id="{step}"] .mc-title').click()   # selected: brought into sight, made an editor
    live(page, cell(step), "def node")
    shot(page, f"map-{width}-{'dark' if dark else 'light'}")
    page.locator('.dk-pane:not([hidden]) .dk-tabs').get_by_role("tab", name="Code", exact=True).click()
    dock = f'.dk-code[data-id="{step}"] .ce'
    live(page, dock)
    caret_to_end(page, dock)
    page.keyboard.type('    df["', delay=25)
    suggestions(page)
    shot(page, f"dock-suggest-{width}-{'dark' if dark else 'light'}")
    page.keyboard.press("Escape")
    page.locator('.dk-code [data-act="discard"]').click()
    to_view(page, "Flow")
    add(page, "Computed column")
    form = '.pb-draft form[aria-label="Computed column"]'
    page.wait_for_selector(form)
    page.locator(box(form, "Expression")).click()
    live(page, box(form, "Expression"))
    page.keyboard.type('round("preço unitário" * "qua', delay=25)
    suggestions(page)
    shot(page, f"formula-{width}-{'dark' if dark else 'light'}")
