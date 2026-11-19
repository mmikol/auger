"""Values written in other scripts show the way the browser's language writes them (agent scripts, SPEC 48).

A made-up Japanese-and-Persian stock list of its own (no word of any battery): dates written 2026年3月25日 and as ISO
week dates, quantities in Persian digits, はい / いいえ. Uploaded through the API; each test opens the table in a browser
context of one locale (Playwright's `locale` sets navigator.language) and reads the grid. The expected texts are written
out by hand from SPEC 28's display rules (dates in the locale, numbers with its group mark).

Screenshots (1440 and 1100 wide, light and dark) are written when SCRIPTS_SHOTS names a folder.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from .steps import open_case
from .test_locale import _upload

PERSIAN = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
ROWS = [  # (date, ISO week, quantity, in stock)
    ("2026年3月25日", "2026-W13-3", 1234, True),
    ("2026年12月1日", "2026-W49-2", 56, False),
    ("2025年1月9日", "2025-W02-4", 7890, True),
]


def _csv() -> bytes:
    lines = ["入荷日,週,数量,在庫"] + [f"{day},{week},{str(qty).translate(PERSIAN)},{'はい' if ok else 'いいえ'}" for day, week, qty, ok in ROWS]
    return ("\n".join(lines) + "\n").encode()


@pytest.fixture
def stock(app):
    return _upload(app.base, "入荷.csv", _csv())


def _column(page, header: str) -> list[str]:
    """The texts of a column of the table below, top down, found by its header's name, once all three are filled."""
    script = """header => {
      const head = [...document.querySelectorAll('.dv-preview .ag-header-cell')]
        .find((cell) => (cell.querySelector('.cd-head-name') || {}).textContent?.trim() === header);
      const id = head && head.getAttribute('col-id');
      const rows = [...document.querySelectorAll('.dv-preview .ag-center-cols-container .ag-row')]
        .sort((a, b) => Number(a.getAttribute('row-index')) - Number(b.getAttribute('row-index')));
      const texts = rows.map((row) => ((row.querySelector(`.ag-cell[col-id="${id}"]`) || {}).innerText || '').trim());
      return id && texts.length >= 3 && texts.every((text) => text) ? texts : null;
    }"""
    page.wait_for_function(script, arg=header)
    return page.evaluate(script, header)


EXPECTED = {  # locale: (the three dates, the three Mondays-or-days of the weeks, the three quantities)
    "ja-JP": (["2026年3月25日", "2026年12月1日", "2025年1月9日"], ["2026年3月25日", "2026年12月1日", "2025年1月9日"],
              ["1,234", "56", "7,890"]),
    "de-DE": (["25. März 2026", "1. Dez. 2026", "9. Jan. 2025"], ["25. März 2026", "1. Dez. 2026", "9. Jan. 2025"],
              ["1.234", "56", "7.890"]),
    "en-US": (["Mar 25, 2026", "Dec 1, 2026", "Jan 9, 2025"], ["Mar 25, 2026", "Dec 1, 2026", "Jan 9, 2025"],
              ["1,234", "56", "7,890"]),
}  # fmt: skip


@pytest.mark.parametrize("locale", sorted(EXPECTED))
def test_dates_and_numbers_of_other_scripts_show_in_the_browser_locale(app, browser, new_page, stock, locale):
    case_id, table = stock
    context = browser.new_context(viewport={"width": 1440, "height": 900}, locale=locale)
    try:
        page = new_page(context=context)
        open_case(page, app, case_id, table)
        page.wait_for_function("() => document.querySelectorAll('.ag-center-cols-container .ag-row').length >= 3")
        dates, weeks, quantities = EXPECTED[locale]
        assert _column(page, "入荷日") == dates
        assert _column(page, "週") == weeks  # 2026-W13-3 is Wednesday 25 March 2026: the same days, by construction
        assert _column(page, "数量") == quantities
        flags = _column(page, "在庫")
        assert len(set(flags)) == 2 and flags[0] == flags[2] != flags[1]  # read as yes / no: two values, as written
        _shots(page, locale)
    finally:
        context.close()


def _shots(page, locale: str) -> None:
    folder = os.environ.get("SCRIPTS_SHOTS")
    if not folder:
        return
    Path(folder).mkdir(parents=True, exist_ok=True)
    for width, height in ((1440, 900), (1100, 800)):
        for scheme in ("light", "dark"):
            page.set_viewport_size({"width": width, "height": height})
            page.emulate_media(color_scheme=scheme)
            page.wait_for_timeout(300)
            page.screenshot(path=str(Path(folder) / f"scripts-{locale}-{width}-{scheme}.png"))
