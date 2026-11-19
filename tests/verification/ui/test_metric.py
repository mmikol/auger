"""The Metric view in the browser (SPEC 45): a node of cards, one number each, in Flow Vertical (the cards inline),
Flow Horizontal (the cards in the editor beside the graph) and Map (its pandas and SQL, read only), light and dark.

A made-up market table in Swahili (product, price, quantity, customer, day); every expected number is worked out
here in plain Python from the same rows. The editor is driven the way a person would: add from the add menu, Edit,
add an aggregation and a formula, rename, duplicate, reorder by dragging the grip and with Alt+Down, remove, format,
copy a card's value."""

from __future__ import annotations

import re
import time
import uuid
import urllib.request

from tests.verification.ui.steps import pick_column

HEAD = ["bidhaa", "bei", "idadi", "mteja", "siku"]
ROWS = [
    ["mchele", "2.5", "4", "k1", "2026-03-02"],
    ["maharage", "3.75", "2", "k2", "2026-03-03"],
    ["mchele", "2.5", "7", "k3", "2026-03-05"],
    ["sukari", "1.2", "10", "k1", "2026-03-06"],
    ["unga", "0.95", "", "k4", "2026-03-08"],
    ["maharage", "3.6", "3", "k2", "2026-03-09"],
]
COUNT = len(ROWS)
QTY = sum(int(row[2]) for row in ROWS if row[2])
PER_CUSTOMER = sum(float(row[1]) * int(row[2]) for row in ROWS if row[2]) / len({row[3] for row in ROWS})


def until(check, timeout: float = 15.0, every: float = 0.05):
    end = time.monotonic() + timeout
    while True:
        value = check()
        if value:
            return value
        if time.monotonic() > end:
            raise AssertionError("still not true after %.0f s" % timeout)
        time.sleep(every)


def type_into(page, scope: str, text: str) -> None:
    """Type into the formula editor once it takes the keyboard (Monaco is live: its textarea is the .ce-input)."""
    page.locator(f"{scope} .ce-input").first.click()
    page.wait_for_selector(f"{scope} .ce.is-live textarea.ce-input")
    page.locator(f"{scope} textarea.ce-input").first.focus()
    page.keyboard.type(text)


def _seed(app) -> tuple[str, str]:
    cid = app.new_case("Soko")
    boundary = f"----metric{uuid.uuid4().hex}"
    text = "\n".join(",".join(row) for row in [HEAD, *ROWS]) + "\n"
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="soko.csv"\r\nContent-Type: text/csv\r\n\r\n'
            ).encode() + text.encode() + f"\r\n--{boundary}--\r\n".encode()
    request = urllib.request.Request(app.base + f"/api/cases/{cid}/files", data=body, method="POST",
                                     headers={"X-Auger": "1", "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(request, timeout=60) as answer:
        assert answer.status == 200
    state = app.get(cid, "/state?wait=1")
    nid = next(iter(state["recipe"]["nodes"]))
    assert {column["name"]: column["family"] for column in state["nodes"][nid]["columns"]} == {
        "bidhaa": "text", "bei": "decimal", "idadi": "int", "mteja": "text", "siku": "date"}
    return cid, nid


def _steps(app, cid: str, nid: str) -> list[dict]:
    return app.get(cid, "/state?wait=1")["recipe"]["nodes"][nid]["steps"]


def _metric_spec(app, cid: str, nid: str) -> dict:
    return next(step for step in _steps(app, cid, nid) if step["op"] == "view")["params"]["spec"]


def _cards(page, scope: str = ".bd-metric") -> list[tuple[str, str]]:
    return [tuple(pair) for pair in page.locator(f"{scope} .mt-card").evaluate_all(
        "els => els.map((el) => [el.dataset.name, (el.querySelector('.mt-value') || el.querySelector('.mt-error')).textContent.trim()])")]


def _card_is(page, name: str, text: str, scope: str = ".bd-metric") -> None:
    try:
        until(lambda: (name, text) in _cards(page, scope), timeout=20)
    except AssertionError:
        notes = page.locator(f"{scope} .bd-note").all_inner_texts()
        raise AssertionError(f"no card {name} = {text!r}: {_cards(page, scope)} {notes}") from None


def test_a_metric_node_is_added_edited_and_copied_in_the_vertical_flow(app, new_page):
    cid, nid = _seed(app)
    page = new_page(fresh=True)   # Flow opens Vertical: the cards are drawn inline, in the node
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=app.base)
    page.goto(f"{app.base}/#/c/{cid}")
    page.wait_for_selector(".ag-row .ag-cell")
    # the add menu finds the view by another word for it
    page.click('.pp-add[data-at="end"]')
    page.locator(".dv-ops-body input").fill("kpi")
    page.locator(".dv-ops-item", has=page.locator(".dv-ops-name", has_text=re.compile("^Metric$"))).click()
    page.wait_for_selector('li.fv-card[data-op="view.metric"] .bd-metric[data-ready="true"]')
    _card_is(page, "count", str(COUNT))
    assert _metric_spec(app, cid, nid) == {"metrics": [{"id": "m1", "agg": "count"}]}

    page.click('[data-act="edit-metrics"]')
    page.click('[data-act="metric-add"]')
    row = '.mt-row[data-id="m2"]'
    page.wait_for_selector(row)
    page.select_option(f'{row} select[aria-label="Metric 2: aggregation"]', label="Sum")
    pick_column(page, row, "Metric 2: column", "idadi")
    _card_is(page, "sum_idadi", f"{QTY:,}")
    page.fill(f'{row} input[aria-label="Metric 2: name"]', "jumla")
    _card_is(page, "jumla", f"{QTY:,}")

    page.click('[data-act="metric-add-formula"]')
    formula = '.mt-row[data-id="m3"]'
    page.wait_for_selector(formula)
    type_into(page, f"{formula} .mt-formula", "sum(bei * idadi) / count(DISTINCT mteja)")
    page.fill(f'{formula} input[aria-label="Metric 3: name"]', "kwa_mteja")
    page.select_option(f'{formula} select[aria-label="Metric 3: format"]', label="Number")
    page.fill(f'{formula} input[aria-label="Metric 3: decimals"]', "2")
    _card_is(page, "kwa_mteja", f"{PER_CUSTOMER:,.2f}")

    # duplicate the count from its row's menu, then drag the formula's grip onto the first row, then Alt+Down
    page.click('.mt-row[data-id="m1"] .mt-row-menu')
    page.click('[data-act="metric-duplicate"]')
    page.wait_for_selector('.mt-row[data-id="m4"]')
    _card_is(page, "count_2", str(COUNT))
    page.drag_and_drop(f"{formula} .mt-grip", '.mt-row[data-id="m1"]')
    until(lambda: page.locator(".mt-row").evaluate_all("els => els.map((el) => el.dataset.id)") == ["m3", "m1", "m4", "m2"])
    page.focus('.mt-row[data-id="m1"] .mt-grip')
    page.keyboard.press("Alt+ArrowDown")
    until(lambda: page.locator(".mt-row").evaluate_all("els => els.map((el) => el.dataset.id)") == ["m3", "m4", "m1", "m2"])
    page.click('.mt-row[data-id="m4"] .mt-row-menu')
    page.click('[data-act="metric-remove"]')
    until(lambda: [name for name, _ in _cards(page)] == ["kwa_mteja", "count", "jumla"])
    until(lambda: [metric.get("name") or metric.get("agg") for metric in _metric_spec(app, cid, nid)["metrics"]] == ["kwa_mteja", "count", "jumla"])
    saved = _metric_spec(app, cid, nid)["metrics"]
    assert saved[0] == {"id": "m3", "name": "kwa_mteja", "formula": "sum(bei * idadi) / count(DISTINCT mteja)", "format": {"style": "number", "decimals": 2}}
    assert saved[2] == {"id": "m2", "name": "jumla", "agg": "sum", "col": "idadi"}

    # a condition, then Copy value of that card
    page.click('.mt-row[data-id="m1"] [data-act="metric-where"]')
    type_into(page, '.mt-row[data-id="m1"] .mt-where', "bidhaa = 'mchele'")
    _card_is(page, "count", str(sum(1 for row in ROWS if row[0] == "mchele")))
    card = page.locator('.mt-card[data-name="kwa_mteja"]')
    card.hover()
    card.locator(".mt-card-menu").click()
    page.click('[data-act="copy-value"]')
    copied = until(lambda: page.evaluate("navigator.clipboard.readText()"))
    assert float(copied) == PER_CUSTOMER


def _seed_view(app, cid: str, nid: str) -> str:
    spec = {"metrics": [
        {"id": "m1", "agg": "count"},
        {"id": "m2", "agg": "sum", "col": "idadi", "format": {"style": "compact"}},
        {"id": "m3", "name": "share_mchele", "formula": "count(*) FILTER (WHERE bidhaa = 'mchele') / count(*)", "format": {"style": "percent", "decimals": 1}},
        {"id": "m4", "agg": "avg", "col": "uzito"},
    ]}
    return app.call("POST", f"/api/cases/{cid}/nodes/{nid}/steps", {"op": "view", "params": {"type": "metric", "spec": spec}})["step_id"]


def test_the_cards_show_beside_the_horizontal_graph_and_map_shows_the_code_in_the_dark(app, new_page):
    cid, nid = _seed(app)
    sid = _seed_view(app, cid, nid)
    page = new_page(dark=True)   # Flow Horizontal (the fixture's choice)
    page.goto(f"{app.base}/#/c/{cid}")
    page.wait_for_selector(".ag-row .ag-cell")
    node = page.locator(f'li.pb[data-id="{sid}"]')
    assert node.get_attribute("data-op") == "view.metric"
    assert "count, sum_idadi, share_mchele, mean_uzito" in node.locator(".pb-sum").inner_text()
    node.locator(".pb-head").click()
    scope = f'aside.fe[data-id="{sid}"] .bd-metric'
    page.wait_for_selector(f'{scope}[data-ready="true"]')
    share = sum(1 for row in ROWS if row[0] == "mchele") / COUNT
    _card_is(page, "count", str(COUNT), scope)
    _card_is(page, "sum_idadi", str(QTY), scope)
    _card_is(page, "share_mchele", f"{share * 100:.1f}%", scope)
    error = page.locator(f'{scope} .mt-card.is-error[data-name="mean_uzito"] .mt-error').inner_text()
    assert error.startswith('The column "uzito" no longer exists')
    colours = page.locator(f"{scope} .mt-value").evaluate_all("els => [...new Set(els.map((el) => getComputedStyle(el).color))]")
    assert len(colours) == 1, colours   # no colour judges a value

    page.click('.dv-view-switch [role="radio"]:has-text("Map")')
    cell = page.locator(f'li.mc[data-id="{sid}"]')
    cell.wait_for()
    assert cell.get_attribute("data-op") == "view.metric" and "is-readonly" in cell.get_attribute("class")
    code = lambda: cell.locator(".ce-input").first.evaluate("el => el.value ?? el.innerText")  # noqa: E731  before Monaco: the text itself
    until(lambda: "return pd.Series({" in code())
    assert '"count": len(df),' in code() and "# mean_uzito: The column" in code()
    with page.expect_download() as got:
        cell.locator('[data-act="metric-script"]').click()
    assert "metrics = node(" in got.value.path().read_text(encoding="utf-8")
    page.click('.mp-lang [role="radio"]:has-text("SQL")')
    until(lambda: code().lstrip().startswith("-- Metric") and "FROM input" in code())
    assert 'count(*) AS "count"' in code()
