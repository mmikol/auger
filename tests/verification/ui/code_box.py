"""The code editors in browser tests (app/static/js/views/data/code-editor.js: Monaco, the editor of VS Code).

Every place code is shown or typed is a `.ce` element: a Map cell (`li.mc[data-id=...] .ce`), the dock's Code tab
(`.dk-code .ce`), the SQL sheet, the formula boxes of the forms (`.ce.is-single[data-label="Expression"]`). Before
Monaco makes the editor it is coloured text (`data-engine="static"`); the `.ce` element carries `ceApi`
{value(), set(text), focus(), live(), editor()} for tests and tools.

    box(scope, label)            the selector of the formula box labelled so inside `scope` (a selector)
    code_in(page, sel)           the text of the editor `sel` (a `.ce` selector)
    wait_code(page, sel, part)   until its text holds `part`;  wait_code_is(page, sel, text): until it is `text`
    set_code(page, sel, text)    the whole text replaced as one edit (as a paste would; it can be undone)
    focus_code(page, sel)        the keyboard into it (the editor is made first when it is not yet)
    press_code(page, sel, keys)  the keyboard into it, then keys
    caret_to_end(page, sel)      the keyboard into it, the caret after its last character (Cmd+End is not the end of
                                 the text on a Mac: Monaco takes the keys of the platform, as VS Code does)
    caret_at(page, sel, line, column)   the keyboard into it, the caret there (1-based)
    type_code(page, sel, text)   the keyboard into it, then typed key by key, as a person types (auto-closing and
                                 indentation apply: type what a person would type)
    close_suggestions(page)      Escape, only when a list of suggestions is open (with none open, Escape leaves the
                                 code: a Map cell gives the keyboard back to the graph)
    has_focus(page, sel)         the editor holds the keyboard
    Box(locator)                 an editor found by a Locator, read and set the way the old text fields were:
                                 input_value(), fill(text), select(start, end), selected_text()
    wait_all_code(page, sel)     every editor matching `sel` holds some text
"""

from __future__ import annotations

TYPE_DELAY_MS = 25   # a person's pace: Monaco's colouring keeps up, so brackets and quotes close as they do for a person


def box(scope: str, label: str) -> str:
    return f'{scope} .ce[data-label="{label}"]'


def code_in(page, sel: str) -> str:
    return page.locator(sel).first.evaluate("el => el.ceApi.value()")


def wait_code(page, sel: str, part: str, timeout: float = 15000) -> None:
    page.wait_for_function(
        "([sel, part]) => { const el = document.querySelector(sel); return !!el && !!el.ceApi && el.ceApi.value().includes(part); }",
        arg=[sel, part], timeout=timeout)


def wait_code_is(page, sel: str, text: str, timeout: float = 15000) -> None:
    page.wait_for_function(
        "([sel, text]) => { const el = document.querySelector(sel); return !!el && !!el.ceApi && el.ceApi.value() === text; }",
        arg=[sel, text], timeout=timeout)


def wait_all_code(page, sel: str, count: int | None = None, timeout: float = 30000) -> None:
    page.wait_for_function(
        """([sel, count]) => { const els = [...document.querySelectorAll(sel)];
             return els.length > 0 && (count === null || els.length === count) && els.every((el) => !!el.ceApi && el.ceApi.value().length > 0); }""",
        arg=[sel, count], timeout=timeout)


def set_code(page, sel: str, text: str) -> None:
    page.locator(sel).first.evaluate("(el, text) => el.ceApi.set(text)", text)


def has_focus(page, sel: str) -> bool:
    return page.evaluate(
        "sel => { const el = document.querySelector(sel); const at = document.activeElement; return !!el && !!at && el.contains(at) && at.tagName === 'TEXTAREA'; }", sel)


def focus_code(page, sel: str) -> None:
    page.locator(sel).first.scroll_into_view_if_needed()
    page.locator(sel).first.evaluate("el => el.ceApi.focus()")
    page.wait_for_function(
        "sel => { const el = document.querySelector(sel); const at = document.activeElement; return !!el && !!at && el.contains(at) && at.tagName === 'TEXTAREA'; }",
        arg=sel)


def press_code(page, sel: str, keys: str) -> None:
    focus_code(page, sel)
    page.keyboard.press(keys)


def type_code(page, sel: str, text: str) -> None:
    focus_code(page, sel)
    page.keyboard.type(text, delay=TYPE_DELAY_MS)


def caret_at(page, sel: str, line: int, column: int) -> None:
    focus_code(page, sel)
    page.locator(sel).first.evaluate("(el, at) => el.ceApi.editor().setPosition({ lineNumber: at[0], column: at[1] })", [line, column])


def caret_to_end(page, sel: str) -> None:
    focus_code(page, sel)
    page.locator(sel).first.evaluate("""el => { const ed = el.ceApi.editor(); const m = ed.getModel(); const n = m.getLineCount();
      ed.setPosition({ lineNumber: n, column: m.getLineMaxColumn(n) }); }""")


def close_suggestions(page) -> None:
    page.wait_for_timeout(120)   # a list asked for by the last key shows within a frame or two
    if page.locator(".suggest-widget.visible").count():
        page.keyboard.press("Escape")
        page.wait_for_selector(".suggest-widget.visible", state="detached")


class Box:
    """A code editor (a `.ce` Locator) with the few calls tests made on the textarea it replaced."""

    def __init__(self, locator):
        self.locator = locator

    def input_value(self) -> str:
        return self.locator.evaluate("el => el.ceApi.value()")

    def fill(self, text: str) -> None:
        self.locator.evaluate("(el, text) => el.ceApi.set(text)", text)

    def select(self, start: int, end: int | None = None) -> None:
        self.locator.evaluate("(el, at) => el.ceApi.select(at[0], at[1])", [start, start if end is None else end])

    def selected_text(self) -> str:
        return self.locator.evaluate("el => { const [a, b] = el.ceApi.selection(); return el.ceApi.value().slice(a, b); }")
