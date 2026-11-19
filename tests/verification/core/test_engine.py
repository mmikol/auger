"""engine: content hashes and the table cache, partial builds, blocked and pending tables, the
views named after the tables, row identities that survive upstream changes, effects and previews
(SPEC 3.3, 1.3, 1.4)."""

import re
from datetime import date

import pytest

from app import cases, engine, nodes, steps
from app.errors import NotFound, UserError
from tests.helpers import add_step, add_table, column, rids, status, table

SHIPMENTS = [
    ["S1", "Kestrel", "5", "2026-03-09"],
    ["S2", "Kestrel", "7", "2026-03-10"],
    ["S3", "Summit", "1", "2026-03-16"],
    ["S4", "Summit", "2", "2026-03-17"],
    ["S5", "Ghost", "3", None],
]
CARRIERS = [["Kestrel", "LTL"], ["Summit", "Parcel"]]
ON = [{"left": "carrier", "right": "Carrier Name"}]
MORE_THAN_ONE = {"col": "units", "op": ">", "value": 1}


@pytest.fixture
def shipments(case) -> str:
    return add_table(case, "shipments", ["id", "carrier", "units", "ship_date"], SHIPMENTS, types={"units": "int", "ship_date": "date"})


@pytest.fixture
def carriers(case) -> str:
    return add_table(case, "carriers", ["Carrier Name", "mode"], CARRIERS)


@pytest.fixture
def builds(monkeypatch) -> list[str]:
    """The names of the tables the engine builds, in order. A table found in the cache is not built."""
    built: list[str] = []
    real = engine._materialize

    def counting(case, cur, state, node, node_hash, inputs):
        built.append(node["name"])
        return real(case, cur, state, node, node_hash, inputs)

    monkeypatch.setattr(engine, "_materialize", counting)
    return built


def views(case) -> set[str]:
    return {row[0] for row in case.query("SELECT view_name FROM duckdb_views() WHERE schema_name = 'main' AND NOT internal")[1]}


def stored(case) -> set[str]:
    """The materialized tables in the cache, as "x.m_<hash>"."""
    found = case.query("SELECT table_name FROM duckdb_tables() WHERE schema_name = 'x' AND starts_with(table_name, 'm_')")[1]
    return {f"x.{row[0]}" for row in found}


# ---------------------------------------------------------------- hashes


def test_a_hash_is_stable_and_names_the_table(case, shipments):
    first = engine.hashes(case)
    assert engine.hashes(case) == first and re.fullmatch(r"[0-9a-f]{40}", first[shipments])
    assert engine.ensure(case, shipments) == f"x.m_{first[shipments][:16]}"
    assert status(case, shipments)["hash"] == first[shipments]
    cases.close_all()  # the same recipe read again from disk, as after a restart
    assert engine.hashes(cases.get(case.id)) == first


def test_the_hash_follows_the_steps_and_travels_downstream(case, shipments, carriers):
    joined = nodes.add_node(case, "join", [shipments, carriers], {"on": ON})
    summary = nodes.add_node(case, "group", [joined], {"by": ["mode"], "aggs": [{"agg": "count"}]})
    before = engine.hashes(case)
    sid = add_step(case, shipments, "filter", where=MORE_THAN_ONE)
    after = engine.hashes(case)
    assert after[carriers] == before[carriers]
    assert all(after[nid] != before[nid] for nid in (shipments, joined, summary))
    steps.update_step(case, shipments, sid, enabled=False)
    assert engine.hashes(case) == before  # a step that is switched off is not part of the table
    steps.update_step(case, shipments, sid, enabled=True)
    assert engine.hashes(case) == after
    steps.update_step(case, shipments, sid, params={"where": {"col": "units", "op": ">", "value": 2}})
    assert engine.hashes(case)[shipments] not in (before[shipments], after[shipments])
    steps.delete_step(case, shipments, sid)
    assert engine.hashes(case) == before


def test_layout_notes_and_a_tables_own_name_do_not_change_its_hash(case, shipments, carriers):
    joined = nodes.add_node(case, "join", [shipments, carriers], {"on": ON})
    summary = nodes.add_node(case, "group", [shipments], {"by": ["carrier"], "aggs": [{"agg": "count"}]})
    before = engine.hashes(case)
    nodes.update_node(case, shipments, {"pos": {"x": 5, "y": 6}, "note": "the raw export"})
    nodes.update_node(case, joined, {"name": "matched"})
    assert engine.hashes(case) == before
    nodes.update_node(case, carriers, {"name": "haulers"})
    after = engine.hashes(case)
    assert after[carriers] == before[carriers] and after[summary] == before[summary]
    assert after[joined] != before[joined]  # a join can show the name of its right table in a column name


def test_the_hash_of_a_source_follows_its_file_and_its_layout(case, shipments):
    before = engine.hashes(case)[shipments]
    nodes.update_node(case, shipments, {"params": {**case.recipe["nodes"][shipments]["params"], "last_row": 4}})
    trimmed = engine.hashes(case)[shipments]
    assert trimmed != before and status(case, shipments)["rows"] == 3
    case.update_files(lambda registry: registry["files"]["f1"].update(sha256="0" * 64))  # the file was read again
    assert engine.hashes(case)[shipments] not in (before, trimmed)


# ---------------------------------------------------------------- the cache


def test_nothing_is_built_twice_and_undo_finds_the_old_table(case, shipments, builds):
    assert builds == []  # adding a table and a step only checks them
    assert status(case, shipments)["rows"] == 5 and builds == ["shipments"]
    old = engine.ensure(case, shipments)
    engine.statuses(case), engine.columns(case, shipments), status(case, shipments)
    assert builds == ["shipments"]
    add_step(case, shipments, "filter", where=MORE_THAN_ONE)
    assert status(case, shipments)["rows"] == 4 and builds == ["shipments", "shipments"]
    new = engine.ensure(case, shipments)
    assert new != old and stored(case) == {old, new}
    assert case.undo() and engine.ensure(case, shipments) == old and status(case, shipments)["rows"] == 5
    assert case.redo() and engine.ensure(case, shipments) == new and status(case, shipments)["rows"] == 4
    assert builds == ["shipments", "shipments"]  # undo and redo built nothing


def test_tables_are_stored_in_display_order_with_the_hidden_columns(case, shipments):
    add_step(case, shipments, "sort", by=[{"col": "units", "dir": "desc"}])
    names, rows = case.query(f"SELECT * FROM {engine.ensure(case, shipments)}")  # no ORDER BY: the stored order
    assert names == ["id", "carrier", "units", "ship_date", "__rid", "__ord"]
    assert [(row[0], row[4], row[5]) for row in rows] == [("S2", "3", 1), ("S1", "2", 2), ("S5", "6", 3), ("S4", "5", 4), ("S3", "4", 5)]
    described = dict(row[:2] for row in case.query(f"DESCRIBE {engine.ensure(case, shipments)}")[1])
    assert described["__rid"] == "VARCHAR" and described["__ord"] == "BIGINT"
    assert engine.columns(case, shipments) == [
        {"name": "id", "type": "VARCHAR", "family": "text"},
        {"name": "carrier", "type": "VARCHAR", "family": "text"},
        {"name": "units", "type": "BIGINT", "family": "int"},
        {"name": "ship_date", "type": "DATE", "family": "date"},
    ]
    assert status(case, shipments)["columns"] == engine.columns(case, shipments)


def test_a_reopened_case_finds_its_tables_without_rebuilding(case, shipments, carriers, builds):
    joined = nodes.add_node(case, "join", [shipments, carriers], {"on": ON})
    first = engine.statuses(case)
    assert builds == ["shipments", "carriers", "shipments_carriers"]
    case.query("CREATE TABLE x.m_0123456789abcdef AS SELECT 1 AS left_behind")  # a table nothing knows about
    cases.close_all()
    again = cases.get(case.id)
    assert again is not case and engine.statuses(again) == first and builds == ["shipments", "carriers", "shipments_carriers"]
    assert views(again) == {"shipments", "carriers", "shipments_carriers"}
    assert stored(again) == {engine.ensure(again, nid) for nid in (shipments, carriers, joined)}


def test_the_least_recently_used_tables_are_dropped_beyond_the_limit(case, shipments, monkeypatch, builds):
    monkeypatch.setattr(engine, "TABLE_LIMIT", 3)
    seen = []
    for least in range(5):
        add_step(case, shipments, "filter", where={"col": "units", "op": ">", "value": least})
        engine.statuses(case)
        seen.append(engine.ensure(case, shipments))
    assert stored(case) == set(seen[-3:])  # the three used last, the current one among them
    assert case.undo() and engine.statuses(case) and len(builds) == 5  # one step back is still there
    for _ in range(3):
        case.undo()
    assert engine.statuses(case)[shipments]["rows"] == 5 and len(builds) == 6  # further back was dropped: it is built again
    assert len(stored(case)) == 3 and engine.ensure(case, shipments) in stored(case)


def test_tables_of_the_current_recipe_are_never_dropped(case, monkeypatch):
    monkeypatch.setattr(engine, "TABLE_LIMIT", 2)
    made = [add_table(case, f"t{n}", ["a"], [[str(n)]]) for n in range(4)]
    assert all(found["status"] == "ok" for found in engine.statuses(case).values())
    assert stored(case) == {engine.ensure(case, nid) for nid in made}


def test_a_table_that_a_view_still_shows_is_not_dropped(case, shipments, carriers, monkeypatch):
    monkeypatch.setattr(engine, "TABLE_LIMIT", 1)
    engine.statuses(case)
    old = engine.ensure(case, shipments)
    add_step(case, shipments, "filter", where=MORE_THAN_ONE)
    assert engine.statuses(case, budget_s=0)[shipments]["status"] == "pending"  # the new table is not built yet ...
    assert old in stored(case) and case.query("SELECT count(*) FROM shipments")[1] == [(5,)]  # ... so the view shows the old one
    assert engine.statuses(case)[shipments]["rows"] == 4 and old not in stored(case)
    assert case.query("SELECT count(*) FROM shipments")[1] == [(4,)]


# ---------------------------------------------------------------- partial builds


def test_a_step_that_no_longer_fits_stops_the_build_there(case, shipments):
    keep = add_step(case, shipments, "filter", where=MORE_THAN_ONE)
    double = add_step(case, shipments, "formula", name="double", expr="units * 2")
    order = add_step(case, shipments, "sort", by=[{"col": "double", "dir": "desc"}])
    assert status(case, shipments)["rows"] == 4
    drop = steps.add_step(case, shipments, "drop_columns", {"cols": ["units"]}, at=1)  # fine where it stands, fatal for what follows
    result = status(case, shipments)
    assert result["status"] == "error" and result["skipped_steps"] == [double, order]
    assert result["error"] == {
        "message": 'The column "units" no longer exists in shipments.',
        "step_id": keep,
    }
    assert result["rows"] == 5 and [c["name"] for c in result["columns"]] == ["id", "carrier", "ship_date"]  # up to the last good step
    assert table(case, shipments)[0] == ("S1", "Kestrel", date(2026, 3, 9)) and len(table(case, shipments)) == 5
    assert set(engine.effects(case, shipments)) == {case.recipe["nodes"][shipments]["steps"][0]["id"], drop}  # only what ran
    steps.delete_step(case, shipments, drop)
    assert status(case, shipments)["status"] == "ok" and status(case, shipments)["rows"] == 4


def test_a_step_that_breaks_on_the_data_keeps_the_steps_before_it(case, shipments, builds):
    keep = add_step(case, shipments, "filter", where=MORE_THAN_ONE)
    broken = add_step(case, shipments, "formula", name="n", expr="CAST(carrier AS INTEGER)")  # reads fine, fails on "Kestrel"
    upper = add_step(case, shipments, "text", cols=["carrier"], fn="upper")
    order = add_step(case, shipments, "sort", by=[{"col": "units"}])
    result = status(case, shipments)
    assert result["status"] == "error" and result["error"]["step_id"] == broken and result["skipped_steps"] == [upper, order]
    assert result["error"]["message"].startswith('The formula "CAST(carrier AS INTEGER)" does not work: the value "')
    assert result["rows"] == 4 and [c["name"] for c in result["columns"]] == ["id", "carrier", "units", "ship_date"]
    assert column(case, shipments, "carrier") == ["Kestrel", "Kestrel", "Summit", "Ghost"]  # filtered, not yet upper case
    assert set(engine.effects(case, shipments)) == {case.recipe["nodes"][shipments]["steps"][0]["id"], keep}
    built = len(builds)
    assert status(case, shipments) == result and len(builds) == built  # the outcome is remembered, not tried again
    steps.update_step(case, shipments, broken, params={"name": "n", "expr": "TRY_CAST(carrier AS INTEGER)"})
    assert status(case, shipments)["status"] == "ok" and column(case, shipments, "carrier")[0] == "SUMMIT"


def test_a_table_is_built_from_the_partial_table_of_a_broken_input(case, shipments, carriers):
    add_step(case, shipments, "filter", where={"col": "carrier", "op": "=", "value": "Kestrel"})
    steps.add_step(case, shipments, "drop_columns", {"cols": ["carrier"]}, at=1)
    joined = nodes.add_node(case, "join", [shipments, carriers], {"on": [{"left": "id", "right": "mode"}]})
    found = engine.statuses(case)
    assert found[shipments]["status"] == "error" and found[joined]["status"] == "ok" and found[joined]["rows"] == 5
    assert [c["name"] for c in found[joined]["columns"]] == ["id", "units", "ship_date", "Carrier Name"]
    assert views(case) == {"shipments", "carriers", "shipments_carriers"}  # a partial table is still shown
    assert case.query("SELECT count(*) FROM shipments")[1] == [(5,)]


# ---------------------------------------------------------------- blocked and pending


def test_a_table_whose_input_cannot_be_built_is_blocked(case, shipments, carriers):
    joined = nodes.add_node(case, "join", [shipments, carriers], {"on": ON})
    summary = nodes.add_node(case, "group", [joined], {"by": ["mode"], "aggs": [{"agg": "count"}]})
    assert {found["status"] for found in engine.statuses(case).values()} == {"ok"}
    case.query("DROP TABLE x.raw_f1_0")  # the data of shipments.csv is gone from the cache
    add_step(case, shipments, "sort", by=[{"col": "units"}])  # ... and the table has to be built again
    found = engine.statuses(case)
    assert list(found) == [shipments, carriers, joined, summary]
    assert found[shipments]["status"] == "error" and found[shipments]["rows"] is None and found[shipments]["columns"] is None
    assert found[shipments]["error"]["step_id"] is None and "is not loaded" in found[shipments]["error"]["message"]
    assert found[carriers]["status"] == "ok"
    for nid, upstream in ((joined, "shipments"), (summary, "shipments_carriers")):
        assert found[nid]["status"] == "blocked" and found[nid]["rows"] is None and found[nid]["columns"] is None
        assert found[nid]["error"] == {"message": f"{upstream} has a problem, so this table cannot be built. Fix {upstream} first.", "step_id": None}
        assert found[nid]["skipped_steps"] == [] and re.fullmatch(r"[0-9a-f]{40}", found[nid]["hash"])
    for call in (engine.ensure, engine.columns, engine.effects):
        if call is engine.effects:
            assert call(case, joined) == {}
            continue
        with pytest.raises(UserError) as caught:
            call(case, joined)
        assert caught.value.message == "shipments has a problem, so this table cannot be built. Fix shipments first."
    assert views(case) == {"carriers"}  # nothing to show for the others
    assert case.undo() and {found["status"] for found in engine.statuses(case).values()} == {"ok"}  # the old tables are still cached


def test_without_time_nothing_is_started_and_a_later_call_finishes(case, shipments, carriers, builds):
    joined = nodes.add_node(case, "join", [shipments, carriers], {"on": ON})
    assert builds == ["shipments", "carriers"]  # checking the join needed its inputs
    found = engine.statuses(case, budget_s=0)
    assert found[shipments]["status"] == "ok" and found[carriers]["status"] == "ok"  # built already: costs no time
    assert found[joined] == {"status": "pending", "rows": None, "columns": None, "hash": engine.hashes(case)[joined], "error": None, "skipped_steps": [], "sentences": {}}
    assert builds == ["shipments", "carriers"] and views(case) == {"shipments", "carriers"}
    found = engine.statuses(case)
    assert found[joined]["status"] == "ok" and found[joined]["rows"] == 5 and builds[2:] == ["shipments_carriers"]
    assert engine.statuses(case, budget_s=0) == found


def test_a_pending_input_makes_what_is_built_from_it_pending(case, shipments, carriers, builds):
    joined = nodes.add_node(case, "join", [shipments, carriers], {"on": ON})
    engine.statuses(case)
    add_step(case, shipments, "filter", where=MORE_THAN_ONE)
    built = len(builds)
    found = engine.statuses(case, budget_s=0)
    assert [found[nid]["status"] for nid in (shipments, carriers, joined)] == ["pending", "ok", "pending"]
    assert len(builds) == built
    assert status(case, joined)["rows"] == 4  # asking for one table builds it and what it needs, whatever the budget was


def test_the_budget_stops_new_builds_but_not_the_one_that_is_running(case, shipments, carriers, builds, monkeypatch):
    clock = iter(range(0, 1000, 10))  # every look at the clock is ten seconds later
    monkeypatch.setattr(engine.time, "monotonic", lambda: next(clock))
    found = engine.statuses(case, budget_s=15)
    assert [found[nid]["status"] for nid in (shipments, carriers)] == ["ok", "pending"] and builds == ["shipments"]


def test_asking_for_a_table_that_is_gone_is_not_found(case, shipments):
    for call in (engine.node_status, engine.ensure, engine.columns, engine.effects):
        with pytest.raises(NotFound):
            call(case, "n99")
    with pytest.raises(NotFound):
        engine.preview(case, "n99", "sort", {"by": [{"col": "units"}]})


# ---------------------------------------------------------------- views


def test_every_table_has_a_view_under_its_own_name(case, shipments):
    odd = add_table(case, 'we"ird \'name\' select', ["a b", "from"], [["1", "2"]])
    add_step(case, shipments, "sort", by=[{"col": "units", "dir": "desc"}])
    assert views(case) == set()  # views appear when the tables are built
    engine.statuses(case)
    assert views(case) == {"shipments", case.recipe["nodes"][odd]["name"]}
    names, rows = case.query("SELECT * FROM shipments")
    assert names == ["id", "carrier", "units", "ship_date"]  # the visible columns only
    assert [row[0] for row in rows] == ["S2", "S1", "S5", "S4", "S3"]  # in display order
    assert case.query('SELECT "a b", "from" FROM "we""ird \'name\' select"')[1] == [("1", "2")]
    assert case.query("SELECT count(*) FROM ShipMents")[1] == [(5,)]  # names are matched ignoring case


def test_views_follow_changes_renames_deletes_and_undo(case, shipments, carriers):
    engine.statuses(case)
    add_step(case, shipments, "filter", where=MORE_THAN_ONE)
    assert case.query("SELECT count(*) FROM shipments")[1] == [(5,)]  # nothing asked for the new table yet
    engine.statuses(case)
    assert case.query("SELECT count(*) FROM shipments")[1] == [(4,)]
    nodes.update_node(case, shipments, {"name": "Deliveries"})
    engine.statuses(case)
    assert views(case) == {"Deliveries", "carriers"}
    nodes.update_node(case, shipments, {"name": "DELIVERIES"})  # only the spelling changes
    engine.statuses(case)
    assert views(case) == {"DELIVERIES", "carriers"}
    nodes.delete_node(case, carriers)
    engine.statuses(case)
    assert views(case) == {"DELIVERIES"}
    assert case.undo() and engine.statuses(case) and views(case) == {"DELIVERIES", "carriers"}
    nodes.update_node(case, carriers, {"name": "shipments"})  # a name that was used before is free again
    engine.statuses(case)
    assert views(case) == {"DELIVERIES", "shipments"} and case.query("SELECT mode FROM shipments")[1] == [("LTL",), ("Parcel",)]


def test_a_query_reads_the_tables_it_names_now_never_a_view_left_from_before(case, shipments, carriers):
    query = nodes.add_node(case, "sql", [], {"sql": "select id from shipments where units > 2"})
    engine.statuses(case)
    assert column(case, query, "id") == ["S1", "S2", "S5"]
    nodes.update_node(case, shipments, {"name": "deliveries"})
    assert "shipments" in views(case)  # the old view is still there until the tables are looked at again
    broken = status(case, query)
    assert broken["status"] == "error" and broken["error"]["message"] == 'The SQL does not work: there is no table called "shipments".'
    assert engine.statuses(case)[query]["status"] == "error" and views(case) == {"deliveries", "carriers"}
    nodes.update_node(case, shipments, {"name": "shipments"})
    add_step(case, shipments, "filter", where={"col": "id", "op": "!=", "value": "S1"})
    assert "shipments" not in views(case)
    assert column(case, query, "id") == ["S2", "S5"]  # built from the new table of shipments although no view shows it yet


def test_a_query_can_be_added_on_tables_that_were_never_built(case, shipments, carriers, builds):
    assert builds == [] and views(case) == set()
    query = nodes.add_node(case, "sql", [], {"sql": 'select s.id, c.mode from shipments s left join carriers c on s.carrier = c."Carrier Name"'})
    assert case.recipe["nodes"][query]["inputs"] == [shipments, carriers] and builds == ["shipments", "carriers"]
    assert table(case, query)[-1] == ("S5", None) and views(case) == {"shipments", "carriers", "sql_1"}


# ---------------------------------------------------------------- row identities


def test_an_edit_downstream_survives_a_filter_upstream(case, shipments, carriers):
    joined = nodes.add_node(case, "join", [shipments, carriers], {"on": ON})
    assert rids(case, joined) == ["2-2", "3-2", "4-3", "5-3", "6-"]
    saved = steps.apply_edits(case, joined, [{"rid": "5-3", "col": "mode", "value": "Air"}, {"rid": "2-2", "col": "units", "value": "50"}])
    assert saved["applied"] == 2
    assert table(case, joined, "id", "units", "mode")[::3] == [("S1", 50, "LTL"), ("S4", 2, "Air")]
    add_step(case, shipments, "filter", where={"col": "id", "op": "not_in", "value": ["S1", "S2"]})  # rows go, the rest move up
    assert table(case, joined, "id", "units", "mode") == [("S3", 1, "Parcel"), ("S4", 2, "Air"), ("S5", 3, None)]
    assert rids(case, joined) == ["4-3", "5-3", "6-"]
    assert status(case, joined)["status"] == "ok"  # the edit whose row is gone is not an error ...
    assert engine.effects(case, joined)[saved["step_id"]] == {"rows_before": 3, "rows_after": 3, "not_applied": 1, "sentence": "Edit 2 cells", "cells": 1}  # ... it is counted
    add_step(case, shipments, "sort", by=[{"col": "units", "dir": "desc"}])
    assert table(case, joined, "id", "mode") == [("S5", None), ("S4", "Air"), ("S3", "Parcel")]  # the edit follows its row
    case.undo(), case.undo()
    assert table(case, joined, "id", "units")[0] == ("S1", 50)  # the row is back, and so is its edit


def test_deleted_rows_stay_deleted_when_the_table_changes_before_them(case, shipments):
    deleted = steps.remove_rows(case, shipments, ["3", "6"])
    assert column(case, shipments, "id") == ["S1", "S3", "S4"]
    steps.add_step(case, shipments, "sort", {"by": [{"col": "id", "dir": "desc"}]}, at=1)
    steps.add_step(case, shipments, "filter", {"where": {"col": "id", "op": "!=", "value": "S5"}}, at=2)
    assert column(case, shipments, "id") == ["S4", "S3", "S1"] and rids(case, shipments) == ["5", "4", "2"]
    assert engine.effects(case, shipments)[deleted] == {"rows_before": 4, "rows_after": 3, "not_applied": 1, "sentence": "Delete 2 rows"}


# ---------------------------------------------------------------- effects and previews


def test_effects_count_the_rows_before_and_after_every_step(case, shipments):
    types = case.recipe["nodes"][shipments]["steps"][0]["id"]
    keep = add_step(case, shipments, "filter", where=MORE_THAN_ONE)
    upper = add_step(case, shipments, "text", cols=["carrier"], fn="upper")
    once = add_step(case, shipments, "dedupe", keys=["carrier"], keep="first")
    gone = steps.remove_rows(case, shipments, ["6", "99"])
    found = engine.effects(case, shipments)
    assert found == {
        types: {"rows_before": 5, "rows_after": 5, "lost": {}, "sentence": "Cast type: units to integer, ship_date to date", "cells": 0},
        keep: {"rows_before": 5, "rows_after": 4, "sentence": "Filter: units > 1"},
        upper: {"rows_before": 4, "rows_after": 4, "sentence": "Upper case carrier", "cells": 4},
        once: {"rows_before": 4, "rows_after": 3, "sentence": "Deduplicate on carrier, keep first: 1 row dropped"},
        gone: {"rows_before": 3, "rows_after": 2, "not_applied": 1, "sentence": "Delete 2 rows"},
    }
    assert engine.effects(case, shipments) is found  # kept per hash
    dedupe = steps.get_step(case.recipe["nodes"][shipments], once)
    assert steps.describe(dedupe, found[once]) == "Deduplicate on carrier, keep first: 1 row dropped"
    steps.update_step(case, shipments, upper, enabled=False)
    assert upper not in engine.effects(case, shipments)  # a step that is switched off does nothing


def test_preview_shows_what_a_step_would_do_and_saves_nothing(case, shipments):
    before, entries = case.recipe, len(case.log())
    seen = engine.preview(case, shipments, "filter", {"where": {"col": "carrier", "op": "=", "value": "Kestrel"}})
    assert seen == {
        "ok": True,
        "rows_before": 5,
        "rows_after": 2,
        "columns": engine.columns(case, shipments),
        "sample": [["2", "S1", "Kestrel", 5, "2026-03-09"], ["3", "S2", "Kestrel", 7, "2026-03-10"]],
        "changed": 0,  # a filter removes rows; the rows it keeps read as before
        "examples": [],
    }
    added = engine.preview(case, shipments, "formula", {"name": "double", "expr": "units * 2", "after": "units"})
    assert [c["name"] for c in added["columns"]] == ["id", "carrier", "units", "double", "ship_date"] and added["sample"][0][3:5] == [5, 10]
    assert case.recipe is before and len(case.log()) == entries and status(case, shipments)["rows"] == 5


@pytest.mark.parametrize(
    "op, params, words",
    [
        ("formula", {"name": "x", "expr": "nope + 1"}, 'The formula "nope + 1" does not work: there is no column called "nope".'),
        ("formula", {"name": "x", "expr": "CAST(carrier AS INTEGER)"}, "cannot be read as a whole number"),
        ("filter", {"where": {"col": "gone", "op": "=", "value": 1}}, 'The column "gone" no longer exists in shipments.'),
        ("filter", {"where": {"col": "units", "op": ">", "value": "many"}}, "units"),
        ("wobble", {}, '"wobble" is not a step Auger knows.'),
    ],
)
def test_a_preview_that_cannot_work_says_why(case, shipments, op, params, words):
    seen = engine.preview(case, shipments, op, params)
    assert seen["ok"] is False and words in seen["error"]
    assert (seen["rows_before"], seen["rows_after"], seen["columns"], seen["sample"]) == (5, None, None, [])


def test_a_preview_shows_at_most_twenty_rows(case):
    many = add_table(case, "many", ["n"], [[str(n)] for n in range(50)], types={"n": "int"})
    seen = engine.preview(case, many, "sort", {"by": [{"col": "n", "dir": "desc"}]})
    assert seen["rows_after"] == 50 and [row[1] for row in seen["sample"]] == list(range(49, 29, -1))


# ---------------------------------------------------------------- awkward results


def test_awkward_types_are_stored_as_plain_ones(case):
    query = "select TIMESTAMPTZ '2026-03-09 10:00:00+02' as seen, CAST('b' AS ENUM ('a', 'b')) as grade, 12345678901234567890 as big"
    nid = nodes.add_node(case, "sql", [], {"sql": query})
    assert [(c["name"], c["type"], c["family"]) for c in engine.columns(case, nid)] == [
        ("seen", "TIMESTAMP", "datetime"),  # in UTC, without a zone
        ("grade", "VARCHAR", "text"),
        ("big", "HUGEINT", "int"),
    ]
    assert [str(value) for value in table(case, nid)[0]] == ["2026-03-09 08:00:00", "b", "12345678901234567890"]


def test_a_build_that_takes_too_long_is_stopped_and_not_tried_again(case, monkeypatch, builds):
    monkeypatch.setattr(engine, "BUILD_LIMIT_S", 0.05)
    slow = nodes.add_node(case, "sql", [], {"sql": "select sum(a.range * b.range) as total from range(100000) a, range(100000) b"})
    assert builds == []  # adding it only checked that the query can be read
    after = nodes.add_node(case, "group", [slow], {"aggs": [{"agg": "count"}]})  # accepted: its input may yet be fixed
    found = engine.statuses(case)
    assert found[slow]["status"] == "error" and found[slow]["rows"] is None
    assert found[slow]["error"]["message"] == "The SQL does not work: that took longer than 0.1 seconds (AUGER_BUILD_SECONDS). Narrow it down with a filter first."
    assert found[after]["status"] == "blocked"
    assert engine.statuses(case) == found and builds == ["sql_1"]
