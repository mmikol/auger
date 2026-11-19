"""The preview filter chips (SPEC 37) in browser tests, for every test that filters from the data.

Keep / Remove on what is picked in the data (a view's bars or cells, the column filter, the cell menu ...) adds a CHIP to
the bar under the table preview's head: it narrows only the rows of the table below; the pipeline does not change.
Save as step makes ONE Filter step of the chips that apply, right after the selected node, which is then selected.

    chips(page)                      the chips' words, in order ("ciudad In (Vigo, Bilbao)")
    has_chip(page)                   wait for at least one chip
    chip_count(page, n, total)       the bar says "n of total" (the rows shown of the rows at the node)
    save_as_step(page)               press Save as step; wait for the chips it was made of to go
    kept_as_chip(page, read, before) Keep / Remove was pressed: a chip shows, and read() (the steps) is still `before`
"""

from __future__ import annotations

import re
import time

CHIPS = ".dt-filters"
SAVE = '.dt-filters [data-act="save-step"]'


def chips(page) -> list[str]:
    return [re.sub(r"\s+", " ", text).strip() for text in page.locator(f"{CHIPS} .dt-chip .ui-chip-label").all_inner_texts()]


def has_chip(page) -> None:
    page.wait_for_selector(f"{CHIPS} .dt-chip")


def chip_count(page, n: int, total: int) -> None:
    page.wait_for_function(
        "(want) => (document.querySelector('.dt-filters .dt-filters-n')?.textContent || '').replace(/\\s+/g, ' ').trim() === want",
        arg=f"{n:,} of {total:,}")


def save_as_step(page) -> None:
    page.click(SAVE)
    page.wait_for_selector(CHIPS, state="detached")


def kept_as_chip(page, read, before, settle: float = 0.4) -> None:
    """A chip shows and nothing was written: read() (the steps, the recipe ...) still equals `before`."""
    has_chip(page)
    time.sleep(settle)
    now = read()
    assert now == before, "a preview filter changed the pipeline"
