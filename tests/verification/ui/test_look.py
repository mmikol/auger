"""Lists that used to be cut (defects of the operations wave): a Checks node with more lines than fit says how many
are under the fold, and no example in the function list ends in an ellipsis.

The practice EDA's shipments table gets seven checks through the API and a Checks node; the window is made short so
the list cannot show them all. The expected number of hidden lines is worked out from the measured heights
(7 - whole lines that fit), not with the page's own rule (lines whose bottom edge is under the list's).
"""

from __future__ import annotations

import pytest

CHECKS = [
    {"kind": "no_blanks", "cols": ["carrier"]}, {"kind": "no_repeats", "cols": ["shipment_id"]}, {"kind": "key", "cols": ["shipment_id"]},
    {"kind": "row_count", "min": 1, "max": 10}, {"kind": "no_blanks", "cols": ["origin_dc"]}, {"kind": "no_blanks", "cols": ["dest_region"]},
    {"kind": "row_count", "min": 5},
]


@pytest.fixture
def shipments(app):
    case_id = app.sample_case()
    nodes = app.get(case_id, "/state?wait=1")["recipe"]["nodes"]
    return case_id, next(nid for nid, node in nodes.items() if node["name"] == "shipments")


def state_call(page, call: str) -> None:
    page.evaluate(f"import('/js/views/data/state.js').then((m) => {{ m.{call}; }})")


def test_a_checks_list_longer_than_its_place_says_how_many_lines_are_below(app, page, shipments):
    case_id, table = shipments
    for check in CHECKS:
        app.call("POST", f"/api/cases/{case_id}/nodes/{table}/user-checks", check)
    step = app.call("POST", f"/api/cases/{case_id}/nodes/{table}/steps", {"op": "view", "params": {"type": "checks", "title": "", "spec": {}, "height": None}})["step_id"]
    page.set_viewport_size({"width": 1440, "height": 560})
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".ag-row .ag-cell")
    state_call(page, f"selectBoard('{step}')")
    page.wait_for_selector('.bd-checks[data-ready="true"]')
    page.wait_for_function("document.querySelectorAll('.bd-checks .ck-row').length === 7")
    assert page.locator(".ck-count").inner_text().split() == ["4", "pass", "3", "fail"]   # 108 repeated ids fail two checks, 24,070 rows is not 1 to 10

    more = page.locator(".bd-checks .ck-more")
    more.wait_for()
    sizes = page.evaluate("""() => {
      const stage = document.querySelector('.bd-checks .bd-stage'), row = stage.querySelector('.ck-row');
      return { stage: stage.clientHeight, row: row.getBoundingClientRect().height, top: stage.scrollTop };
    }""")
    assert sizes["top"] == 0 and sizes["row"] >= 30
    hidden = 7 - int((sizes["stage"] + 1) // sizes["row"])
    assert 1 <= hidden <= 6, sizes
    assert more.inner_text() == f"{hidden} more"

    # the button scrolls on; at the end every line has been on screen and the button is gone
    for _ in range(7):
        if more.count() == 0:
            break
        more.click()
        page.wait_for_timeout(150)
    assert more.count() == 0
    last = page.evaluate("""() => {
      const stage = document.querySelector('.bd-checks .bd-stage').getBoundingClientRect();
      const rows = document.querySelectorAll('.bd-checks .ck-row');
      return rows[rows.length - 1].getBoundingClientRect().bottom <= stage.bottom + 1;
    }""")
    assert last


def test_no_example_of_the_function_list_is_cut(app, page, shipments):
    case_id, table = shipments
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".ag-row .ag-cell")
    state_call(page, "openStepForm({ op: 'formula' })")
    page.locator('[data-act="functions"]').first.click()
    page.wait_for_function("document.querySelectorAll('.fx-item').length > 200")
    seen = page.evaluate("""() => {
      const examples = [...document.querySelectorAll('.fx-example')];
      const list = document.querySelector('.fx-list').getBoundingClientRect();
      return { n: examples.length,
               cut: examples.filter((el) => el.scrollWidth > el.clientWidth + 1 || getComputedStyle(el).textOverflow === 'ellipsis' && getComputedStyle(el).whiteSpace === 'nowrap').map((el) => el.textContent),
               wide: examples.filter((el) => el.getBoundingClientRect().right > list.right + 1).length,
               wrapped: examples.filter((el) => el.getBoundingClientRect().height > 24).length };
    }""")
    assert seen["n"] > 200 and seen["cut"] == [] and seen["wide"] == 0, seen
    assert seen["wrapped"] >= 1   # the long ones (time zones, regular expressions) take a second line
