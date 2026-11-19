"""The Map view's language switch "pandas | SQL" (SPEC 24.6; contract .build/code-contract.md).

Two small German files of our own (a library's loans and its members), so every number below is worked out by hand:

ausleihen  nr  mitglied  titel            tage  datum
           1   Anna      Faust            12    2024-01-05
           2   Bernd     Der Process      3     2024-01-09
           3   Anna      Effi Briest      21    2024-02-01
           4   Cem       "Faust, Teil 2"  -     2024-02-11
           5   Dörte     Der Process      8     2024-03-02
           6   Cem       Faust            30    2024-03-15
           7   Anna      Der Zauberberg   5     -
mitglieder: Anna Köln, Bernd Bonn, Cem Köln, Dörte (no city).

Filter tage > 7 keeps nr 1, 3, 5, 6 (12, 21, 8, 30; the blank is not more than 7). Written in SQL as tage > 10 it keeps
1, 3, 6; written in pandas as tage > 20 it keeps 3, 6. A left join of the loans with the members, grouped by city:
Köln 5 loans (Anna 3, Cem 2), Bonn 1, no city 1 (Dörte); the sum of tage: Köln 12+21+5+30 = 68 (Cem's blank adds
nothing), Bonn 3, none 8.

What is checked: the switch shows every cell of a form in the chosen language and is kept per EDA after a reload; a
cell edited and saved in SQL (and in pandas) keeps its language when the switch shows the other one, with a badge,
and Flow shows it as an "SQL" (or "pandas") node with Reset to form; a run error marks its line in both languages;
drafts are kept per language; both downloads; a SQL step from the add menu. Screenshots of both languages, light and
dark at 1440, go to the scratch folder named by MAPLANG_SHOTS."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.verification.ui.conftest import App
from tests.verification.ui.steps import until
from tests.verification.ui.test_map import add_step, cell, code_of, coloured, css_colour, first_column, put_code, recipe, rows, to_view, trial, upload, wait_code

LOANS = ('nr,mitglied,titel,tage,datum\n1,Anna,Faust,12,2024-01-05\n2,Bernd,Der Process,3,2024-01-09\n3,Anna,Effi Briest,21,2024-02-01\n'
         '4,Cem,"Faust, Teil 2",,2024-02-11\n5,Dörte,Der Process,8,2024-03-02\n6,Cem,Faust,30,2024-03-15\n7,Anna,Der Zauberberg,5,\n')
MEMBERS = 'mitglied,stadt\nAnna,Köln\nBernd,Bonn\nCem,Köln\nDörte,\n'
MOD = "ControlOrMeta"
SHOTS = os.environ.get("MAPLANG_SHOTS")
SQL_TEN = "-- tage über 10\nSELECT *\nFROM input\nWHERE tage > 10\n"  # input holds the table's own columns (SPEC 35.8)
PANDAS_TWENTY = 'def node(df):\n    # tage über 20\n    return df[df["tage"].gt(20).fillna(False)]\n'


def make_eda(app: App, name: str = "Bibliothek") -> tuple[str, dict[str, str]]:
    case_id = app.new_case(name)
    upload(app, case_id, {"ausleihen.csv": LOANS, "mitglieder.csv": MEMBERS})
    nodes = app.get(case_id, "/state?wait=1")["recipe"]["nodes"]
    return case_id, {node["name"]: nid for nid, node in nodes.items()}


def open_map(page, app: App, case_id: str, table: str) -> None:
    page.goto(f"{app.base}/#/c/{case_id}/t/{table}")
    page.wait_for_selector(".ag-row .ag-cell")
    to_view(page, "Map")
    page.wait_for_selector('li.mc[data-id="start"] .ce')


def lang_radio(page, name: str):
    return page.locator(".mp-bar .mp-lang").get_by_role("radio", name=name)


def choose(page, name: str) -> None:
    lang_radio(page, name).click()
    page.wait_for_selector(f'.mp[data-lang="{"sql" if name == "SQL" else "pandas"}"]')


def wait_sql(page, step: str, part: str) -> None:
    """The cell's code is SQL now (it starts with its "-- " comment, not a stale pandas cell) and holds `part`."""
    page.wait_for_function("([sel, part]) => { const el = document.querySelector(sel); const v = el && el.ceApi ? el.ceApi.value() : ''; return v.startsWith('--') && v.includes(part); }",
                           arg=[cell(step) + " .ce", part])


def numbers(app: App, case_id: str, table: str) -> list[str]:
    return [str(row[1]) for row in rows(app, case_id, table)]  # the first column after the row id: nr


def shot(page, name: str) -> None:
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / f"{name}.png"))


@pytest.fixture
def eda(app):
    return make_eda(app)


def test_the_switch_writes_every_form_cell_in_its_language_and_is_kept_per_eda_after_a_reload(app, page, eda, new_page):
    case_id, ids = eda
    loans = ids["ausleihen"]
    keep = add_step(app, case_id, loans, "filter", {"where": {"col": "tage", "op": ">", "value": 7}})
    assert numbers(app, case_id, loans) == ["1", "3", "5", "6"]
    open_map(page, app, case_id, loans)
    # pandas first, by default
    assert lang_radio(page, "pandas").get_attribute("aria-checked") == "true"
    wait_code(page, keep, "def node(df)")
    assert page.locator(cell(keep)).get_attribute("data-lang") == "pandas"
    assert page.locator(cell(keep) + " .ce").get_attribute("data-lang") == "pandas"
    assert "sql(" not in code_of(page, keep) and page.locator(cell(keep) + " .mc-lang").count() == 0  # a form: no badge

    choose(page, "SQL")
    wait_code(page, keep, "FROM input")
    sql = code_of(page, keep)
    assert sql.startswith("-- From Filter") and "def node" not in sql
    assert page.locator(cell(keep)).get_attribute("data-lang") == "sql"
    assert coloured(page, keep, "SELECT") == css_colour(page, "--tk-k")   # Monaco, in the app's colours
    page.wait_for_function("""([sel, want]) => { const span = [...document.querySelectorAll(sel + ' .view-line span span')]
      .find((el) => el.textContent.replace(/\\u00a0/g, ' ').startsWith('-- From Filter')); return !!span && getComputedStyle(span).color === want; }""",
                           arg=[cell(keep) + " .ce", css_colour(page, "--tk-c")])   # the comment in the comments' colour
    assert page.locator(cell(keep) + " .mc-title").inner_text() == "Filter"
    # the table's start too: a file is read in SQL
    wait_sql(page, "start", "read_csv(")
    assert page.locator(cell("start")).get_attribute("data-lang") == "sql"
    shot(page, "map-sql-filter")

    page.reload()
    page.wait_for_selector(f'{cell(keep)} .ce')
    wait_code(page, keep, "FROM input")
    assert lang_radio(page, "SQL").get_attribute("aria-checked") == "true"
    assert page.evaluate(f"() => localStorage.getItem('auger.map.lang.{case_id}')") == "sql"

    # another EDA in the same browser has a switch of its own
    other_id, other_ids = make_eda(app, "Zweite")
    other = page.context.new_page()
    open_map(other, app, other_id, other_ids["ausleihen"])
    assert lang_radio(other, "pandas").get_attribute("aria-checked") == "true"
    other.close()


def test_a_cell_saved_in_sql_stays_sql_with_a_badge_and_flow_shows_an_sql_node_with_reset(app, page, eda):
    case_id, ids = eda
    loans = ids["ausleihen"]
    keep = add_step(app, case_id, loans, "filter", {"where": {"col": "tage", "op": ">", "value": 7}})
    before = rows(app, case_id, loans)
    open_map(page, app, case_id, loans)
    choose(page, "SQL")
    wait_code(page, keep, "FROM input")
    put_code(page, keep, SQL_TEN)
    page.wait_for_selector(cell(keep) + ".is-unsaved .mc-unsaved")
    assert page.locator(".mp-unsaved").inner_text() == "● 1 unsaved"
    page.locator(cell(keep) + " .ce-input").press(f"{MOD}+Enter")
    assert trial(page) == "3 × 5"  # tried on the 7 rows before the filter: 12, 21, 30
    assert first_column(page, 3) == ["1", "3", "6"]
    assert recipe(app, case_id)["nodes"][loans]["steps"][-1]["op"] == "filter"  # a run saves nothing

    page.locator(cell(keep) + " .ce-input").press(f"{MOD}+s")
    page.wait_for_selector(cell(keep) + '[data-op="sql"]:not(.is-unsaved)')
    saved = recipe(app, case_id)["nodes"][loans]["steps"][-1]
    assert saved["op"] == "sql" and saved["from"]["op"] == "filter" and "tage > 10" in saved["params"]["sql"]
    assert numbers(app, case_id, loans) == ["1", "3", "6"]
    badge = page.locator(cell(keep) + " .mc-lang")
    assert badge.inner_text() == "SQL" and "is-other" not in (badge.get_attribute("class") or "")
    assert page.locator(cell(keep) + " .mc-title").inner_text() == "Filter"  # the form it came from
    assert page.locator(".mp-unsaved").count() == 0

    # the switch shows pandas: the cell keeps its SQL, and says so
    choose(page, "pandas")
    wait_code(page, "start", "def node")
    assert page.locator(cell(keep)).get_attribute("data-lang") == "sql" and code_of(page, keep) == SQL_TEN
    page.wait_for_selector(cell(keep) + " .mc-lang.is-other")
    assert page.locator(cell(keep) + " .mc-lang").inner_text() == "SQL"

    to_view(page, "Flow")
    node = f'li.pb[data-id="{keep}"]'
    page.wait_for_selector(node + '[data-op="sql"]')
    assert page.locator(node + " .pb-title").inner_text() == "SQL"
    assert page.locator(node + " .pb-sum").inner_text() == "tage über 10"
    assert page.locator(".dv-path .ce, .dv-path textarea").count() == 0  # no code anywhere in Flow
    page.locator(node + " .pb-title").click()
    page.wait_for_selector(f'aside.fe[data-id="{keep}"] [data-act="reset-form"]')
    assert page.locator(f'aside.fe[data-id="{keep}"] [data-act="open-map"]').count() == 1
    assert page.locator("aside.fe .dp-form").count() == 0
    page.locator(node + ' [data-act="reset"]').click()
    page.wait_for_selector(node + '[data-op="filter"]')
    assert rows(app, case_id, loans) == before  # the same rows, identities and order
    last = recipe(app, case_id)["nodes"][loans]["steps"][-1]
    assert last["op"] == "filter" and "from" not in last


def test_a_cell_saved_in_pandas_stays_pandas_in_sql_and_reset_in_map_brings_the_form_back(app, page, eda):
    case_id, ids = eda
    loans = ids["ausleihen"]
    keep = add_step(app, case_id, loans, "filter", {"where": {"col": "tage", "op": ">", "value": 7}})
    before = rows(app, case_id, loans)
    open_map(page, app, case_id, loans)
    wait_code(page, keep, "def node(df)")
    put_code(page, keep, PANDAS_TWENTY)
    page.locator(cell(keep) + ' [data-act="save"]').click()
    page.wait_for_selector(cell(keep) + '[data-op="python"]:not(.is-unsaved)')
    saved = recipe(app, case_id)["nodes"][loans]["steps"][-1]
    assert saved["op"] == "python" and saved["from"]["op"] == "filter" and "gt(20)" in saved["params"]["code"]
    assert numbers(app, case_id, loans) == ["3", "6"]
    assert page.locator(cell(keep) + " .mc-lang").inner_text() == "pandas"

    choose(page, "SQL")
    wait_sql(page, "start", "read_csv(")
    assert page.locator(cell(keep)).get_attribute("data-lang") == "pandas" and code_of(page, keep) == PANDAS_TWENTY
    page.wait_for_selector(cell(keep) + " .mc-lang.is-other")
    assert coloured(page, keep, "def") == css_colour(page, "--tk-k")  # coloured as Python: def, return

    to_view(page, "Flow")
    node = f'li.pb[data-id="{keep}"]'
    page.wait_for_selector(node + '[data-op="python"]')
    assert page.locator(node + " .pb-title").inner_text() == "pandas"
    assert page.locator(node + " .pb-sum").inner_text() == "tage über 20"
    assert page.locator(node + ' [data-act="reset"]').count() == 1

    to_view(page, "Map")
    page.wait_for_selector(cell(keep) + ' [data-act="reset"]')
    page.locator(cell(keep) + ' [data-act="reset"]').click()
    page.wait_for_selector(cell(keep) + '[data-op="filter"]')
    assert rows(app, case_id, loans) == before
    wait_code(page, keep, "FROM input")  # back to a form: it follows the switch again
    assert page.locator(cell(keep) + " .mc-lang").count() == 0


def test_a_run_error_marks_its_line_in_both_languages(app, page, eda, watch):
    case_id, ids = eda
    watch.allow(r"http 400: PUT .*/steps/s\d+/code$")  # Save refuses code that fails, on purpose below
    loans = ids["ausleihen"]
    keep = add_step(app, case_id, loans, "filter", {"where": {"col": "tage", "op": ">", "value": 7}})
    open_map(page, app, case_id, loans)
    wait_code(page, keep, "def node(df)")
    put_code(page, keep, "def node(df):\n    print('Zeilen', len(df))\n    return df['nope']\n")
    page.locator(cell(keep) + ' [data-act="run"]').click()
    page.wait_for_selector(cell(keep) + " .mc-error")
    said = page.locator(cell(keep) + " .mc-error").inner_text()
    assert said.startswith("Line 3: KeyError") and "did not run" not in said
    page.wait_for_selector(cell(keep) + ' .ce[data-error-line="3"] .ce-mark')
    assert page.locator(cell(keep) + " .mc-out").inner_text() == "Zeilen 7"

    choose(page, "SQL")
    wait_code(page, keep, "FROM input")
    put_code(page, keep, "SELECT *\nFROM input\nWHERE nope > 1\n")
    page.locator(cell(keep) + " .ce-input").press(f"{MOD}+Enter")
    page.wait_for_function("sel => (document.querySelector(sel)?.textContent || '').startsWith('Line 3:')", arg=cell(keep) + " .mc-error")
    said = page.locator(cell(keep) + " .mc-error").inner_text()
    assert "nope" in said and "did not run" not in said
    page.wait_for_selector(cell(keep) + ' .ce[data-error-line="3"] .ce-mark')
    shot(page, "map-sql-error")
    # Save refuses it with the same line; nothing is saved
    page.locator(cell(keep) + ' [data-act="save"]').click()
    page.wait_for_function("sel => (document.querySelector(sel)?.textContent || '').startsWith('Line 3:')", arg=cell(keep) + " .mc-error")
    assert recipe(app, case_id)["nodes"][loans]["steps"][-1]["op"] == "filter"


def test_drafts_are_kept_per_language_through_a_reload_and_discarded_one_by_one(app, page, eda):
    case_id, ids = eda
    loans = ids["ausleihen"]
    keep = add_step(app, case_id, loans, "filter", {"where": {"col": "tage", "op": ">", "value": 7}})
    open_map(page, app, case_id, loans)
    wait_code(page, keep, "def node(df)")
    put_code(page, keep, PANDAS_TWENTY)
    page.wait_for_selector(cell(keep) + ".is-unsaved")

    choose(page, "SQL")
    wait_code(page, keep, "-- From Filter")  # the generated SQL: the pandas draft waits for its language
    page.wait_for_selector(cell(keep) + ":not(.is-unsaved)")
    assert page.locator(".mp-unsaved").count() == 0
    put_code(page, keep, SQL_TEN)
    page.wait_for_selector(cell(keep) + ".is-unsaved")

    page.wait_for_timeout(400)  # drafts are written 200 ms after the last key
    page.reload()
    page.wait_for_selector(cell(keep) + " .ce")
    wait_code(page, keep, "tage > 10")
    assert code_of(page, keep) == SQL_TEN
    choose(page, "pandas")
    wait_code(page, keep, "gt(20)")
    assert code_of(page, keep) == PANDAS_TWENTY
    page.locator(cell(keep) + ' [data-act="discard"]').click()
    wait_code(page, keep, "# From Filter")
    choose(page, "SQL")
    wait_code(page, keep, "tage > 10")  # the SQL draft is still there
    assert recipe(app, case_id)["nodes"][loans]["steps"][-1]["op"] == "filter"  # nothing was saved


def test_both_downloads_and_a_sql_step_from_the_add_menu(app, page, eda):
    case_id, ids = eda
    loans = ids["ausleihen"]
    add_step(app, case_id, loans, "filter", {"where": {"col": "tage", "op": ">", "value": 7}})
    open_map(page, app, case_id, loans)
    with page.expect_download() as got:
        page.click('.mp-bar [data-act="script"]')
    assert got.value.suggested_filename == "ausleihen.py"
    script = Path(got.value.path()).read_text(encoding="utf-8")
    assert "def node(df)" in script and "ausleihen.csv" in script
    with page.expect_download() as got:
        page.click('.mp-bar [data-act="script-sql"]')
    assert got.value.suggested_filename == "ausleihen.sql"
    script = Path(got.value.path()).read_text(encoding="utf-8")
    assert "SELECT" in script and "ausleihen.csv" in script and "def node" not in script

    page.click('.pp-add[data-at="end"]')
    page.locator(".dv-ops-body input").fill("sql")
    page.locator('.dv-ops-item[data-entry="op.sql"]').click()
    step = until(lambda: next((s["id"] for s in recipe(app, case_id)["nodes"][loans]["steps"] if s["op"] == "sql"), None))
    page.wait_for_selector(cell(step) + ".is-selected")
    wait_code(page, step, "FROM input")
    assert page.locator(cell(step)).get_attribute("data-lang") == "sql" and code_of(page, step) == "SELECT *\nFROM input\n"
    assert numbers(app, case_id, loans) == ["1", "3", "5", "6"]  # its rows passed on
    put_code(page, step, "-- only Köln\nSELECT *\nFROM input\nWHERE mitglied IN ('Anna', 'Cem')\n")
    page.locator(cell(step) + " .ce-input").press(f"{MOD}+s")
    page.wait_for_selector(cell(step) + ":not(.is-unsaved)")
    assert numbers(app, case_id, loans) == ["1", "3", "6"]


def join_and_group(app: App, case_id: str, ids: dict[str, str]) -> tuple[str, str]:
    on = [{"left": "mitglied", "right": "mitglied"}]
    joined = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "join", "inputs": [ids["ausleihen"], ids["mitglieder"]],
                                                              "params": {"on": on, "how": "left", "match": "exact"}})["id"]
    add_step(app, case_id, joined, "filter", {"where": {"col": "tage", "op": ">", "value": 7}})
    grouped = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "group", "inputs": [joined], "params": {
        "by": [{"col": "stadt"}], "aggs": [{"agg": "count"}, {"agg": "sum", "col": "tage"}]}})["id"]
    return joined, grouped


def test_a_join_and_a_group_by_in_both_languages(app, page, eda):
    case_id, ids = eda
    joined, grouped = join_and_group(app, case_id, ids)
    # after the filter (tage > 7: nr 1, 3, 5, 6): Köln 3 loans (Anna 12 + 21, Cem 30) = 63, no city 1 (Dörte 8)
    got = sorted((tuple(row[1:]) for row in rows(app, case_id, grouped)), key=repr)
    assert got == sorted([("Köln", 3, 63), (None, 1, 8)], key=repr)
    open_map(page, app, case_id, joined)
    wait_code(page, "start", "def node(left, right)")
    assert page.locator(cell("start") + " .mc-title").inner_text() == "Join"
    choose(page, "SQL")
    wait_sql(page, "start", "JOIN")
    joined_sql = code_of(page, "start")
    assert '"ausleihen"' in joined_sql and '"mitglieder"' in joined_sql
    page.locator(cell("start") + ' [data-act="run"]').click()
    assert trial(page) == "7 × 6"  # every loan, the members' city beside it
    open_map(page, app, case_id, grouped)
    wait_sql(page, "start", "GROUP BY")
    page.locator(cell("start") + ' [data-act="run"]').click()
    assert trial(page).startswith("2 ×")


def test_a_join_saved_as_sql_becomes_an_sql_table_that_keeps_its_language_and_resets_to_the_join(app, page, eda):
    case_id, ids = eda
    on = [{"left": "mitglied", "right": "mitglied"}]
    joined = app.call("POST", f"/api/cases/{case_id}/nodes", {"kind": "join", "inputs": [ids["ausleihen"], ids["mitglieder"]],
                                                              "params": {"on": on, "how": "left", "match": "exact"}})["id"]
    before = rows(app, case_id, joined)
    assert sorted(str(row[1]) for row in before) == ["1", "2", "3", "4", "5", "6", "7"]
    open_map(page, app, case_id, joined)
    choose(page, "SQL")
    wait_sql(page, "start", "JOIN")
    generated = code_of(page, "start")
    assert "__" not in generated and "ORDER BY " in generated  # no hidden name; the join's order by the rows' places (SPEC 35.8)
    head, order = generated.rstrip().rsplit("ORDER BY ", 1)
    # only the loans of members from Köln: Anna (1, 3, 7) and Cem (4, 6)
    put_code(page, "start", head + "WHERE r.\"stadt\" = 'Köln'\nORDER BY " + order + "\n")
    page.locator(cell("start") + " .ce-input").press(f"{MOD}+s")
    page.wait_for_selector(cell("start") + '[data-op="sql"]:not(.is-unsaved)')
    node = recipe(app, case_id)["nodes"][joined]
    assert node["kind"] == "sql" and node["from"]["kind"] == "join"
    assert [str(row[1]) for row in rows(app, case_id, joined)] == ["1", "3", "4", "6", "7"]
    assert page.locator(cell("start") + " .mc-title").inner_text() == "Join"  # the form it came from, its language beside it
    assert page.locator(cell("start") + " .mc-lang").inner_text() == "SQL"

    choose(page, "pandas")
    page.wait_for_selector(cell("start") + " .mc-lang.is-other")
    assert page.locator(cell("start")).get_attribute("data-lang") == "sql" and "WHERE r.\"stadt\" = 'Köln'" in code_of(page, "start")

    to_view(page, "Flow")
    page.wait_for_selector("li.pb-source .pb-title")
    assert page.locator("li.pb-source .pb-title").inner_text() == "SQL"
    to_view(page, "Map")
    page.locator(cell("start") + ' [data-act="reset"]').click()
    page.wait_for_selector(cell("start") + '[data-op="join"]')
    assert recipe(app, case_id)["nodes"][joined]["kind"] == "join" and rows(app, case_id, joined) == before
    wait_code(page, "start", "def node(left, right)")  # a form again: it follows the switch
    assert page.locator(cell("start") + " .mc-lang").count() == 0


@pytest.mark.parametrize("dark", [False, True])
def test_screenshots_of_both_languages(app, new_page, eda, dark):
    case_id, ids = eda
    joined, grouped = join_and_group(app, case_id, ids)
    page = new_page(dark=dark)
    page.set_viewport_size({"width": 1440, "height": 900})
    theme = "dark" if dark else "light"
    open_map(page, app, case_id, joined)
    for name in ("pandas", "SQL"):
        choose(page, name)
        (wait_code(page, "start", "def node(left, right)") if name == "pandas" else wait_sql(page, "start", "JOIN"))
        page.locator(cell("start") + " .mc-title").click()
        page.wait_for_timeout(300)
        shot(page, f"join-{name.lower()}-1440-{theme}")
        head = page.evaluate("sel => { const h = document.querySelector(sel); return h.scrollWidth <= h.clientWidth + 1; }", cell("start") + " .mc-head")
        assert head  # the head of a cell fits
    open_map(page, app, case_id, grouped)
    for name in ("pandas", "SQL"):
        choose(page, name)
        (wait_code(page, "start", "def node(df)") if name == "pandas" else wait_sql(page, "start", "GROUP BY"))
        page.wait_for_timeout(300)
        shot(page, f"group-{name.lower()}-1440-{theme}")
