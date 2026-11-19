"""GET C/nodes/{nid}/checks, leaving a check as it is, and the badge counts (SPEC 6, 14), on the
practice case as a drop of its files leaves it: the planted traps of truth.json must show up, with
numbers that Python's csv module confirms, and every "Show rows" filter must work in the grid.
"""

from __future__ import annotations

import time
from collections import Counter
from urllib.parse import quote

import pytest

from app import cases, checks, engine, nodes, rows, steps
from tests.helpers import add_step, add_table
from tests.verification.rows_api.test_rows_kit import TRUTH, ask, get, keep, post, read_csv, refused, sample, use

HEADER, LINES = read_csv("shipments.csv")
AT = {name: position for position, name in enumerate(HEADER)}
CHECK_KEYS = {"id", "kind", "level", "title", "says", "columns", "rows", "impact", "explained_by", "examples", "show", "fixes", "more"}


def cell(line: list[str], name: str) -> str:
    return line[AT[name]]


@pytest.fixture(scope="module")
def kept(tmp_path_factory):
    return keep(tmp_path_factory, sample)


@pytest.fixture
def practice(kept, monkeypatch, client):
    use(kept, monkeypatch)
    return client, kept


def checks_of(practice, table: str) -> dict:
    client, kept = practice
    return get(client, kept.case_id, f"nodes/{kept[table]}/checks")


def by_id(found: dict) -> dict:
    return {check["id"]: check for check in found["checks"]}


def shown(practice, table: str, check: dict) -> dict:
    """The page the grid gets for a check's "Show rows"."""
    client, kept = practice
    return post(client, kept.case_id, f"nodes/{kept[table]}/rows", {"filter": check["show"], "limit": 1000})


def test_the_answer_has_the_shape_of_the_spec(practice):
    found = checks_of(practice, "shipments")
    assert set(found) == {"grain", "receipt", "read_this", "checks", "dismissed"}
    assert found["dismissed"] == [] and found["read_this"] == []
    levels = [check["level"] for check in found["checks"]]
    assert levels == sorted(levels, key=["red", "amber", "note"].index) and len(levels) >= 10
    for check in found["checks"]:
        assert CHECK_KEYS <= set(check) and check["says"] and check["title"], check["id"]
        for fix in check["fixes"]:
            assert {"label", "step", "assumption", "columns", "by_row", "open_form"} <= set(fix)
    receipt = found["receipt"]
    assert (receipt["rows_in_file"], receipt["header_rows"], receipt["data_rows"]) == (len(LINES) + 1, 1, len(LINES))
    assert receipt["sentence"].startswith("24,071 rows = 1 header + 24,070 data.")


def test_one_answer_to_what_one_row_is(practice):
    client, kept = practice
    for table in ("shipments", "lanes", "carriers", "dc_daily"):
        grain = checks_of(practice, table)["grain"]
        profiled = get(client, kept.case_id, f"nodes/{kept[table]}/profile")["grain"]
        assert {key: grain[key] for key in profiled} == profiled, table  # the sentence on screen is the profile's, word for word
        assert set(grain) == set(profiled) | {"checks_keys", "checks_repeats"}
    shipments = checks_of(practice, "shipments")["grain"]
    assert shipments["sentence"].startswith("shipment_id almost identifies a row: 18 values repeat")
    assert shipments["checks_keys"] == ["shipment_id"] and shipments["checks_repeats"] == 54  # the checks count copies in


def test_the_traps_planted_in_shipments_show_up(practice):
    truth = TRUTH["files"]["shipments.csv"]
    found = by_id(checks_of(practice, "shipments"))
    whole = Counter(tuple(line) for line in LINES)
    copies = found["exact_copies"]
    assert copies["level"] == "red" and copies["rows"] == truth["exact_duplicate_rows"] == sum(count - 1 for count in whole.values())
    assert copies["fixes"][0]["step"] == {"op": "dedupe", "params": {"keys": None, "keep": "first"}}
    assert shown(practice, "shipments", copies)["matched"] == sum(count for count in whole.values() if count > 1)

    ids = Counter(cell(line, "shipment_id") for line in whole)
    repeated = found["repeated_key:shipment_id"]
    assert repeated["rows"] == truth["stale_in_transit_copies"] == sum(1 for count in ids.values() if count > 1)
    assert [fix["step"]["params"]["keep"] for fix in repeated["fixes"]] == ["last", "first"]
    pairs = shown(practice, "shipments", repeated)
    assert pairs["matched"] == 2 * repeated["rows"] and {line[1] for line in pairs["rows"]} == {name for name, count in ids.items() if count > 1}

    units = found["mixed_units:weight_uom"]
    pounds = [line for line in LINES if cell(line, "weight_uom") == "lb"]
    assert units["level"] == "red" and units["rows"] == len(pounds) and {cell(line, "origin_dc") for line in pounds} == {"Columbus OH"}
    assert units["explained_by"] == {"col": "origin_dc", "values": ["Columbus OH"], "text": "all origin_dc = Columbus OH"}
    assert units["fixes"][0]["label"] == "Convert lb to kg" and shown(practice, "shipments", units)["matched"] == len(pounds)

    carriers = Counter(" ".join(cell(line, "carrier").split()) for line in LINES)
    assert found["spellings:carrier"]["rows"] == carriers["Summit parcel"] + carriers["KESTREL LOGISTICS"]
    close = found["spellings:carrier:close"]
    assert close["rows"] == carriers["Kestrel Logisitcs"] and '"Kestrel Logisitcs"' in close["title"]
    assert close["fixes"][0]["step"]["params"] == {"col": "carrier", "map": {"Kestrel Logisitcs": "Kestrel Logistics"}}
    statuses = Counter(" ".join(cell(line, "status").split()) for line in LINES)
    assert found["spellings:status"]["rows"] == statuses["delivered"] + statuses["DELIVERED"]
    scope = found["out_of_scope:status"]
    assert scope["rows"] == statuses["Cancelled"] and shown(practice, "shipments", scope)["matched"] == statuses["Cancelled"]

    far = shown(practice, "shipments", found["far_out:units"])
    assert found["far_out:units"]["rows"] == far["matched"] == 1
    assert far["rows"][0][1] == truth["fat_finger_units_row_shipment_id"] and far["rows"][0][11] == 4000
    negative = found["negatives:units"]
    assert negative["rows"] == truth["negative_units_rows"] == sum(int(cell(line, "units")) < 0 for line in LINES)
    assert shown(practice, "shipments", negative)["matched"] == truth["negative_units_rows"]
    blank = found["blanks:delivered_date"]
    assert blank["rows"] == sum(cell(line, "delivered_date") == "" for line in LINES) == shown(practice, "shipments", blank)["matched"]


def test_every_show_rows_filter_works_in_the_grid(practice):
    client, kept = practice
    for table in ("shipments", "lanes", "carriers", "dc_daily"):
        for check in checks_of(practice, table)["checks"]:
            if check["show"] is None:
                continue
            page = shown(practice, table, check)
            assert page["matched"] >= max(check["rows"], 1), (table, check["id"])
            footer = post(client, kept.case_id, f"nodes/{kept[table]}/aggregates", {"col": page["columns"][0]["name"], "filter": check["show"]})
            assert footer["rows"] == page["matched"]
            assert post(client, kept.case_id, f"nodes/{kept[table]}/profile", {"filter": check["show"]})["rows"] == page["matched"]


def test_the_traps_in_the_other_files_show_up(practice):
    lanes = checks_of(practice, "lanes")
    twice = by_id(lanes)["repeated_key:origin_dc+dest_region"]
    listed = shown(practice, "lanes", twice)
    assert twice["rows"] == 1 and [line[1:3] for line in listed["rows"]] == [["Memphis TN", "US East"]] * 2

    carriers = checks_of(practice, "carriers")
    assert carriers["read_this"] == [
        "Carrier master - exported 2026-04-02",
        "Source: Transportation Procurement. Penalty = credit owed to the customer per late shipment.",
        "Notes: Kestrel was added as the overflow carrier for Reno on 2026-03-09.",
        "Notes: Targets are measured on delivered shipments only (cancelled orders excluded).",
        "Notes: Local couriers are paid per stop and are not in this master.",
    ]
    receipt = carriers["receipt"]
    assert (receipt["title_rows"], receipt["blank_rows_dropped"], receipt["data_rows"]) == (2, 1, 4)

    daily = checks_of(practice, "dc_daily")
    cartons = by_id(daily)["mixed_units:capacity_uom"]
    in_cartons = [line for line in read_csv("dc_daily.csv")[1] if line[3].startswith("cartons")]
    assert cartons["level"] == "red" and cartons["rows"] == len(in_cartons) == 56 and {line[0] for line in in_cartons} == {"Columbus OH"}
    assert cartons["explained_by"]["text"] == "all dc = Columbus OH" and "cartons (10 units)" in cartons["says"]
    assert daily["receipt"]["totals_rows"] == 1 and "totals_row" not in {check["kind"] for check in daily["checks"]}  # removed at import


# ---------------------------------------------------------------- leaving a check as it is


@pytest.fixture
def own():
    """A practice case of its own for a test that changes things: (case, {"shipments": nid, ...})."""
    made = sample()
    return made.pop("case"), made


def dismiss(client, case, nid: str, check_id: str, word: str = "dismiss"):
    return client.post(f"/api/cases/{case.id}/nodes/{nid}/checks/{quote(check_id, safe='')}/{word}")


def test_a_check_left_as_it_is_stays_listed_and_is_named_as_dismissed(client, own):
    case, tables = own
    nid, rev = tables["shipments"], case.rev
    before = get(client, case.id, f"nodes/{nid}/checks")
    assert dismiss(client, case, nid, "negatives:units").json() == {"dismissed": ["negatives:units"]}
    assert dismiss(client, case, nid, "spellings:carrier:close").json() == {"dismissed": ["negatives:units", "spellings:carrier:close"]}
    assert dismiss(client, case, nid, "negatives:units").json() == {"dismissed": ["spellings:carrier:close", "negatives:units"]}
    after = get(client, case.id, f"nodes/{nid}/checks")
    assert after["dismissed"] == ["spellings:carrier:close", "negatives:units"] and after["checks"] == before["checks"]
    assert get(client, case.id, f"nodes/{tables['lanes']}/checks")["dismissed"] == []  # per table
    assert case.get_doc("ui")["dismissed"] == {nid: ["spellings:carrier:close", "negatives:units"]}
    assert case.rev == rev and case.history_info()["can_undo"] is (rev > 0)  # not a change to the recipe: nothing to undo, nobody stale
    assert dismiss(client, case, nid, "negatives:units", "restore").json() == {"dismissed": ["spellings:carrier:close"]}
    assert dismiss(client, case, nid, "never dismissed", "restore").json() == {"dismissed": ["spellings:carrier:close"]}
    assert dismiss(client, case, nid, "spellings:carrier:close", "restore").json() == {"dismissed": []}
    assert get(client, case.id, f"nodes/{nid}/checks")["dismissed"] == [] and "dismissed" not in case.get_doc("ui") or case.get_doc("ui")["dismissed"] == {}


def test_dismissing_keeps_the_rest_of_the_ui_document_and_survives_a_restart(client, own):
    case, tables = own
    case.put_doc("ui", {"starred": tables["shipments"], "panel": {"tab": "issues"}, "dismissed": {"gone": ["x"], "junk": "no list"}})
    assert dismiss(client, case, tables["lanes"], "repeated_key:origin_dc+dest_region").status_code == 200
    stored = case.get_doc("ui")
    assert stored["starred"] == tables["shipments"] and stored["panel"] == {"tab": "issues"}
    assert stored["dismissed"] == {"gone": ["x"], tables["lanes"]: ["repeated_key:origin_dc+dest_region"]}
    case_id = case.id
    cases.close_all()
    assert get(client, case_id, f"nodes/{tables['lanes']}/checks")["dismissed"] == ["repeated_key:origin_dc+dest_region"]


def test_a_check_id_may_hold_any_character_a_column_name_can(client, case):
    nid = add_table(case, "odd names", ["a/b c", "100% #1?", "né"], [["", "x", "1"], ["y", "", "2"], ["z", "w", "3"], ["z", "w", "4"]])
    listed = [check["id"] for check in get(client, case.id, f"nodes/{nid}/checks")["checks"]]
    assert "blanks:a/b c" in listed and "blanks:100% #1?" in listed
    for check_id in ("blanks:a/b c", "blanks:100% #1?", "anything:né+a/b c:close"):
        assert dismiss(client, case, nid, check_id).json()["dismissed"][-1] == check_id
    assert get(client, case.id, f"nodes/{nid}/checks")["dismissed"] == ["blanks:a/b c", "blanks:100% #1?", "anything:né+a/b c:close"]
    assert dismiss(client, case, nid, "blanks:a/b c", "restore").json() == {"dismissed": ["blanks:100% #1?", "anything:né+a/b c:close"]}


def test_what_cannot_be_dismissed(client, own):
    case, tables = own
    nid = tables["shipments"]
    assert "table no longer exists" in refused(dismiss(client, case, "n77", "exact_copies"), 404)
    assert "not one of this table's issues" in refused(dismiss(client, case, nid, "x" * 401))
    assert "not one of this table's issues" in refused(dismiss(client, case, nid, "   "))
    assert client.post(f"/api/cases/{case.id}/nodes/{nid}/checks//dismiss").status_code in (400, 404)
    stale = client.post(f"/api/cases/{case.id}/nodes/{nid}/checks/exact_copies/dismiss", headers={"X-Rev": str(case.rev - 1)})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale"
    current = client.post(f"/api/cases/{case.id}/nodes/{nid}/checks/exact_copies/dismiss", headers={"X-Rev": str(case.rev)})
    assert current.json() == {"dismissed": ["exact_copies"]}
    assert client.get(f"/api/cases/{case.id}/nodes/{nid}/checks/exact_copies/dismiss").status_code == 404  # only a POST dismisses


# ---------------------------------------------------------------- the badges on the canvas


def levels(found: dict, left_alone=()) -> dict:
    counted = Counter(check["level"] for check in found["checks"] if check["id"] not in left_alone)
    return {level: counted[level] for level in ("red", "amber", "note")}


def test_the_summary_counts_what_has_not_been_left_as_it_is(client, own):
    case, tables = own
    summary = get(client, case.id, "checks/summary")
    assert set(summary) == {"nodes"} and set(summary["nodes"]) == set(tables.values())
    for name, nid in tables.items():
        assert summary["nodes"][nid] == levels(get(client, case.id, f"nodes/{nid}/checks")), name
    assert summary["nodes"][tables["shipments"]] == {"red": 2, "amber": 10, "note": 0}
    dismiss(client, case, tables["shipments"], "exact_copies")
    dismiss(client, case, tables["shipments"], "negatives:units")
    dismiss(client, case, tables["carriers"], "constant:Penalty per Late Shipment")
    dismiss(client, case, tables["dc_daily"], "no such check")
    again = get(client, case.id, "checks/summary")["nodes"]
    assert again[tables["shipments"]] == {"red": 1, "amber": 9, "note": 0}
    assert again[tables["carriers"]] == {"red": 0, "amber": 0, "note": 0} and again[tables["dc_daily"]] == summary["nodes"][tables["dc_daily"]]


def test_the_summary_is_time_boxed_and_never_builds_a_table(client, own, monkeypatch):
    case, tables = own
    assert rows.checks_summary(case, budget_s=0) == {"nodes": {}}  # nothing remembered yet, no time to look
    opened = get(client, case.id, f"nodes/{tables['lanes']}/checks")  # opening the Issues of a table remembers them
    only_lanes = {"nodes": {tables["lanes"]: levels(opened)}}
    assert rows.checks_summary(case, budget_s=0) == only_lanes

    params = {"how": "left", "on": [{"left": "carrier", "right": "Carrier Name"}], "match": "exact", "take": None}
    joined = nodes.add_node(case, "join", [tables["shipments"], tables["carriers"]], params)
    assert engine.statuses(case, 0)[joined]["status"] == "pending"

    run_checks, calls = checks.run_checks, []

    def slow(cur, table, columns, **settings):
        calls.append(table)
        cur.execute("SELECT count(*) FROM range(60000) a, range(60000) b WHERE (a.range * 31 + b.range) % 1000003 = 7")
        return run_checks(cur, table, columns, **settings)

    monkeypatch.setattr(checks, "run_checks", slow)
    started = time.monotonic()
    assert rows.checks_summary(case, budget_s=0.2) == only_lanes and len(calls) == 1  # the smallest table was tried and stopped
    assert time.monotonic() - started < 2.0
    assert calls == [engine.ensure(case, tables["carriers"])] and calls[0] in case.memo["rows"].slow
    for tried in (2, 3, 3, 3):  # a table that had the whole budget and did not fit is not tried again
        assert rows.checks_summary(case, budget_s=0.2) == only_lanes and len(calls) == tried
    monkeypatch.setattr(checks, "run_checks", run_checks)
    assert rows.checks_summary(case) == only_lanes  # not even with time: these wait for their Issues to be opened
    listed = get(client, case.id, f"nodes/{tables['carriers']}/checks")
    assert rows.checks_summary(case, budget_s=0)["nodes"] == {**only_lanes["nodes"], tables["carriers"]: levels(listed)}
    assert engine.statuses(case, 0)[joined]["status"] == "pending"  # and nothing was built to count badges


def test_a_table_that_only_ran_out_of_shared_time_is_tried_again(own, monkeypatch):
    case, tables = own
    run_checks = checks.run_checks

    def slow_for_shipments(cur, table, columns, **settings):
        if len(columns) == 15:
            cur.execute("SELECT count(*) FROM range(60000) a, range(60000) b WHERE (a.range * 31 + b.range) % 1000003 = 7")
        return run_checks(cur, table, columns, **settings)

    monkeypatch.setattr(checks, "run_checks", slow_for_shipments)
    first = rows.checks_summary(case, budget_s=1.0)
    assert set(first["nodes"]) == {tables["carriers"], tables["lanes"], tables["dc_daily"]}
    assert not case.memo["rows"].slow  # shipments was stopped after the others had used part of the time: no verdict
    monkeypatch.setattr(checks, "run_checks", run_checks)
    assert set(rows.checks_summary(case)["nodes"]) == set(tables.values())


# ---------------------------------------------------------------- memory, and following the data


def test_the_checks_of_a_table_run_once_and_follow_the_data(client, own, monkeypatch):
    case, tables = own
    nid = tables["shipments"]
    run_checks, calls = checks.run_checks, []

    def counted(cur, table, columns, **settings):
        calls.append(table)
        return run_checks(cur, table, columns, **settings)

    monkeypatch.setattr(checks, "run_checks", counted)
    first = get(client, case.id, f"nodes/{nid}/checks")
    assert get(client, case.id, f"nodes/{nid}/checks") == first and len(calls) == 1
    assert get(client, case.id, "checks/summary")["nodes"][nid] == levels(first) and calls.count(calls[0]) == 1

    fix = by_id(first)["exact_copies"]["fixes"][0]["step"]
    steps.add_step(case, nid, fix["op"], fix["params"])
    second = get(client, case.id, f"nodes/{nid}/checks")
    assert "exact_copies" not in by_id(second) and "repeated_key:shipment_id" in by_id(second)
    assert second["grain"]["sentence"] == "shipment_id almost identifies a row: 18 values repeat."
    assert get(client, case.id, f"nodes/{nid}/rows", limit=0)["total"] == len(LINES) - TRUTH["files"]["shipments.csv"]["exact_duplicate_rows"]

    keep_last = by_id(second)["repeated_key:shipment_id"]["fixes"][0]["step"]
    steps.add_step(case, nid, keep_last["op"], keep_last["params"])
    third = get(client, case.id, f"nodes/{nid}/checks")
    assert third["grain"]["sentence"] == "One row = one shipment_id." and third["grain"]["checks_repeats"] == 0
    assert get(client, case.id, f"nodes/{nid}/rows", limit=0)["total"] == TRUTH["files"]["shipments.csv"]["true_shipments"]
    assert get(client, case.id, "checks/summary")["nodes"][nid] == levels(third)

    case.undo()
    assert get(client, case.id, f"nodes/{nid}/checks") == second and len(set(calls)) == len(calls)  # from memory: no table was checked twice


def test_each_fix_offered_for_shipments_removes_its_check(own):
    case, tables = own
    nid = tables["shipments"]
    for check_id in ("mixed_units:weight_uom", "negatives:units", "out_of_scope:status", "spellings:carrier:close", "spellings:status"):
        check = by_id(rows.table_checks(case, nid))[check_id]
        step = check["fixes"][0]["step"]
        steps.add_step(case, nid, step["op"], step["params"])
        assert check_id not in by_id(rows.table_checks(case, nid)), check_id
    assert engine.node_status(case, nid)["status"] == "ok"


# ---------------------------------------------------------------- the file's own text


STRAY_HEADER = ["item", "qty", "when"]
STRAY_CELLS = [["bolt", "120 units", "2026-03-01"], ["nut", "7", "soon"], ["gear", "15", "2026-03-03"], ["cog", "abt 9", "2026-03-04"], ["pin", "3", "2026-03-05"]]


@pytest.fixture
def stray(case):
    return case, add_table(case, "parts", STRAY_HEADER, STRAY_CELLS, {"qty": "int", "when": "date"})


def strays(case, nid) -> dict:
    return {check["id"]: check for check in rows.table_checks(case, nid)["checks"] if check["kind"] == "stray_cells"}


def test_cells_the_types_could_not_read_are_found_from_the_files_text(stray):
    case, nid = stray
    found = strays(case, nid)
    assert set(found) == {"stray_cells:qty", "stray_cells:when"}
    assert found["stray_cells:qty"]["rows"] == 2 and '"120 units"' in found["stray_cells:qty"]["says"]
    assert found["stray_cells:qty"]["show"] == {"col": "__rid", "op": "in", "value": ["2", "5"]}
    assert [line[1] for line in rows.page(case, nid, filter=found["stray_cells:qty"]["show"])["rows"]] == ["bolt", "cog"]
    assert rows.table_checks(case, nid)["receipt"] is None and rows.table_checks(case, nid)["read_this"] == []  # no reader's notes for these rows


def test_the_text_follows_a_column_through_a_rename_and_stops_when_it_is_replaced(stray):
    case, nid = stray
    add_step(case, nid, "rename", map={"qty": "Quantity"})
    assert set(strays(case, nid)) == {"stray_cells:Quantity", "stray_cells:when"}
    add_step(case, nid, "formula", name="when", expr="DATE '2026-01-01'")  # a calculated column has no text in the file
    assert set(strays(case, nid)) == {"stray_cells:Quantity"}
    add_step(case, nid, "drop_columns", cols=["Quantity"])
    assert strays(case, nid) == {}


def test_the_fix_for_a_stray_cell_takes_it_off_the_list(stray):
    case, nid = stray
    fix = next(fix for fix in strays(case, nid)["stray_cells:qty"]["fixes"] if fix["step"]["op"] == "edit_cells")
    steps.add_step(case, nid, fix["step"]["op"], fix["step"]["params"])
    left = strays(case, nid)["stray_cells:qty"]
    assert left["rows"] == 1 and '"abt 9"' in left["says"] and "120" not in left["says"]
    assert rows.page(case, nid)["rows"][0][2] == 120 and rows.page(case, nid)["edited"] == {"2": ["qty"]}


def test_a_cell_the_user_emptied_is_not_reported_as_unreadable(stray):
    case, nid = stray
    steps.apply_edits(case, nid, [{"rid": "4", "col": "qty", "value": None}, {"rid": "6", "col": "when", "value": ""}])
    found = strays(case, nid)
    assert found["stray_cells:qty"]["rows"] == 2 and found["stray_cells:when"]["rows"] == 1  # the same cells as before the edit
    assert "15" not in found["stray_cells:qty"]["says"] and "2026-03-05" not in found["stray_cells:when"]["says"]
    steps.apply_edits(case, nid, [{"rid": "2", "col": "qty", "value": None}])  # an unreadable cell, emptied on purpose
    assert strays(case, nid)["stray_cells:qty"]["rows"] == 1


def test_a_column_blanked_by_rule_is_the_users_doing_too(stray):
    case, nid = stray
    add_step(case, nid, "update", set=[{"col": "qty", "expr": " NULL "}], where={"col": "qty", "op": ">", "value": 10})
    assert set(strays(case, nid)) == {"stray_cells:when"}
    assert [line[2] for line in rows.page(case, nid)["rows"]] == [None, 7, None, None, 3]
    add_step(case, nid, "update", set=[{"col": "when", "expr": "\"when\" + 1"}], where=None)  # a calculation is not a blanking
    assert set(strays(case, nid)) == {"stray_cells:when"}


def test_a_table_built_from_other_tables_has_no_file_text(case):
    left = add_table(case, "parts", STRAY_HEADER, STRAY_CELLS, {"qty": "int", "when": "date"})
    right = add_table(case, "bins", ["item", "bin"], [["bolt", "A1"], ["nut", "B2"]])
    params = {"how": "left", "on": [{"left": "item", "right": "item"}], "match": "exact", "take": None}
    joined = nodes.add_node(case, "join", [left, right], params)
    found = rows.table_checks(case, joined)
    assert not any(check["kind"] == "stray_cells" for check in found["checks"])
    assert found["receipt"] is None and found["read_this"] == [] and found["grain"]["sentence"] == "One row = one item."
