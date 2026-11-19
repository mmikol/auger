"""Rows that need a decision (blank cells, rows that may be out of scope), columns that say
nothing (empty, constant), and the "explained by" finder (SPEC 6)."""

from __future__ import annotations

import pytest

from app import checks
from tests.verification.checks.test_checks_kit import (
    apply_fix,
    cur,  # noqa: F401 - fixture
    find,
    ids,
    make,
    run,
    scalar,
    shown,
    visible,
    well_formed,
)

SHIPMENTS = {"shipment": "VARCHAR", "status": "VARCHAR", "site": "VARCHAR", "delivered": "DATE", "units": "BIGINT"}


def _shipments(in_transit: int = 12, cancelled: int = 8, delivered: int = 380) -> list[tuple]:
    rows = [(f"S{i:04d}", "Delivered", ("Reno", "Dallas", "Memphis")[i % 3], f"2026-03-{1 + i % 28:02d}", 5) for i in range(delivered)]
    rows += [(f"T{i:04d}", "In Transit", ("Reno", "Dallas", "Memphis")[i % 3], None, 5) for i in range(in_transit)]
    return rows + [(f"C{i:04d}", "Cancelled", ("Reno", "Dallas", "Memphis")[i % 3], None, 10) for i in range(cancelled)]


# ---------------------------------------------------------------- blank cells


def test_blank_cells_explained_by_a_label_are_unfinished_not_missing(cur):
    rows = _shipments()
    make(cur, "shipments", SHIPMENTS, rows)
    result = run(cur, "shipments")
    check = find(result, "blanks:delivered")
    units = sum(row[4] for row in rows)
    assert check["level"] == "amber" and check["rows"] == 20 and check["columns"] == ["delivered"]
    assert check["title"] == "delivered is blank on 20 rows"
    assert check["says"] == "5% of rows" and check["impact"]["text"] == f"{140 / units:.1%} of units"
    assert check["explained_by"] == {
        "col": "status",
        "values": ["In Transit", "Cancelled"],
        "text": "all status = In Transit or Cancelled",
    }
    assert check["impact"] == {"measure": "units", "share": round(140 / units, 6), "text": f"{140 / units:.1%} of units"}
    assert check["show"] == {"col": "delivered", "op": "is_blank", "value": None} and shown(cur, "shipments", check) == 20
    fix = check["fixes"][0]
    assert fix["label"] == "Remove these 20 rows"
    assert fix["step"] == {"op": "filter", "params": {"where": check["show"], "mode": "remove"}}
    assert fix["assumption"] == f"Removed 20 rows where delivered is blank ({140 / units:.1%} of units)"
    well_formed(cur, "shipments", result)
    apply_fix(cur, "shipments", check)
    assert scalar(cur, "SELECT count(*) FROM shipments") == 380
    assert not ids(run(cur, "shipments"), "blanks")


def test_blank_text_is_empty_or_white_space_and_scattered_blanks_have_no_explanation(cur):
    rows = [(f"S{i:04d}", "Delivered", ("Reno", "", "  ", None, " ")[i % 5] if i < 20 else "Reno", "2026-03-01", 5) for i in range(200)]
    make(cur, "shipments", SHIPMENTS, rows)
    check = find(run(cur, "shipments"), "blanks:site")
    assert check["rows"] == 16 and check["explained_by"] is None and shown(cur, "shipments", check) == 16
    assert check["says"] == "8% of rows" and check["impact"]["text"] == "8% of units"


def test_too_few_or_too_many_blanks_are_not_a_decision(cur):
    rows = _shipments(in_transit=1, cancelled=0, delivered=399)
    make(cur, "shipments", SHIPMENTS, rows)
    assert not ids(run(cur, "shipments"), "blanks"), "1 blank in 400 rows is under half a percent"
    make(cur, "shipments", SHIPMENTS, _shipments(in_transit=300, cancelled=0, delivered=100))
    assert not ids(run(cur, "shipments"), "blanks"), "a column that is mostly blank is optional, not incomplete"


def test_blanks_in_the_main_measure_are_weighed_in_rows(cur):
    rows = [(f"S{i:04d}", "Delivered", "Reno", "2026-03-01", None if i < 10 else 5) for i in range(100)]
    make(cur, "shipments", SHIPMENTS, rows)
    check = find(run(cur, "shipments"), "blanks:units")
    assert check["impact"] == {"measure": None, "share": 0.1, "text": "10% of rows"}
    assert check["says"] == "10% of rows"


# ---------------------------------------------------------------- out of scope


def test_cancelled_void_test_deleted_and_draft_rows_may_be_out_of_scope(cur):
    rows = _shipments(in_transit=0, cancelled=8)
    rows += [("V1", "VOID", "Reno", None, 3), ("V2", "Test order", "Reno", None, 3), ("V3", "deleted", "Reno", None, 3)]
    rows += [("V4", "Draft", "Reno", None, 3), ("V5", "Latest", "Reno", "2026-03-02", 3), ("V6", "Contested", "Reno", "2026-03-02", 3)]
    make(cur, "shipments", SHIPMENTS, rows)
    result = run(cur, "shipments")
    check = find(result, "out_of_scope:status")
    units = sum(row[4] for row in rows)
    assert check["level"] == "amber" and check["rows"] == 12 and check["columns"] == ["status"]
    assert check["title"] == 'status = "Cancelled", "VOID", "Test order", "deleted" and 1 more may be out of scope'
    assert check["says"] == f"12 rows, {92 / units:.1%} of units"
    assert check["examples"] == ['"Cancelled"', '"VOID"', '"Test order"', '"deleted"', '"Draft"']
    assert check["impact"]["share"] == pytest.approx(92 / units, abs=1e-6)
    assert sorted(check["show"]["value"]) == ["Cancelled", "Draft", "Test order", "VOID", "deleted"]
    assert shown(cur, "shipments", check) == 12
    well_formed(cur, "shipments", result)
    apply_fix(cur, "shipments", check)
    assert dict(cur.execute("SELECT status, count(*) FROM shipments GROUP BY 1").fetchall()) == {
        "Delivered": 380,
        "Latest": 1,
        "Contested": 1,
    }
    assert not ids(run(cur, "shipments"), "out_of_scope")


def test_out_of_scope_rows_at_one_site_are_explained_by_it(cur):
    rows = _shipments(in_transit=0, cancelled=0) + [(f"C{i}", "Cancelled", "Laredo", None, 10) for i in range(8)]
    make(cur, "shipments", SHIPMENTS, rows)
    check = find(run(cur, "shipments"), "out_of_scope:status")
    assert check["explained_by"] == {"col": "site", "values": ["Laredo"], "text": "all site = Laredo"}


def test_a_value_on_most_rows_is_the_scope(cur):
    make(cur, "shipments", SHIPMENTS, _shipments(in_transit=0, cancelled=300, delivered=100))
    assert not ids(run(cur, "shipments"), "out_of_scope")


# ---------------------------------------------------------------- empty and constant columns


def test_empty_and_constant_columns_are_notes_with_a_remove_fix(cur):
    kinds = {"order": "VARCHAR", "currency": "VARCHAR", "notes": "VARCHAR", "tax": "DOUBLE", "year": "BIGINT"}
    kinds |= {"batch": "DATE", "units": "BIGINT"}
    rows = [(f"O{i:03d}", "USD", ("", None, "  ")[i % 3], None, 2026, "2026-03-01", 1 + i % 9) for i in range(60)]
    make(cur, "orders", kinds, rows)
    result = run(cur, "orders")
    assert ids(result, "empty") == ["empty:notes", "empty:tax"]
    assert ids(result, "constant") == ["constant:batch", "constant:currency", "constant:year"]
    assert find(result, "empty:notes")["says"] == "Blank on every row"
    assert find(result, "constant:currency")["says"] == '"USD" on every row'
    assert find(result, "constant:year")["says"] == "2026 on every row"
    assert find(result, "constant:batch")["says"] == "2026-03-01 on every row"
    for ident in ("empty:notes", "constant:currency"):
        check = find(result, ident)
        assert check["level"] == "note" and check["rows"] == 0 and check["impact"] is None and check["show"] is None
        assert check["fixes"][0]["label"] == "Remove column"
        assert check["fixes"][0]["step"] == {"op": "drop_columns", "params": {"cols": [ident.split(":")[1]]}}
    assert not ids(result, "blanks"), "an empty column is not reported a second time as blank cells"
    well_formed(cur, "orders", result)
    for ident in ("empty:notes", "empty:tax", "constant:batch", "constant:currency", "constant:year"):
        apply_fix(cur, "orders", find(result, ident))
    assert [column["name"] for column in visible(cur, "orders")] == ["order", "units"]
    after = run(cur, "orders")
    assert not ids(after, "empty") and not ids(after, "constant")


def test_the_only_column_of_a_table_is_not_offered_for_removal(cur):
    make(cur, "one", {"currency": "VARCHAR"}, [("USD",)] * 30)
    check = find(run(cur, "one"), "constant:currency")
    assert check["says"] == '"USD" on every row' and check["fixes"] == []


def test_a_column_with_two_values_or_with_blanks_is_not_constant(cur):
    rows = [(f"O{i:03d}", "USD" if i else "EUR", "x" if i % 2 else None) for i in range(60)]
    make(cur, "orders", {"order": "VARCHAR", "currency": "VARCHAR", "flag": "VARCHAR"}, rows)
    result = run(cur, "orders")
    assert not ids(result, "constant") and not ids(result, "empty")


# ---------------------------------------------------------------- explained by

MOVES = {"move": "VARCHAR", "kind": "VARCHAR", "site": "VARCHAR", "clerk": "VARCHAR", "units": "BIGINT"}


def _moves(returns_at: dict[str, int], sales: int = 300) -> list[tuple]:
    """Sales with positive units at three sites, and returns (negative units) per site as given."""
    rows = [(f"M{i:04d}", "Sale", ("Reno", "Dallas", "Memphis")[i % 3], f"clerk {i % 7}", 5) for i in range(sales)]
    for site, times in returns_at.items():
        rows += [(f"R{len(rows) + i}", "Return", site, f"clerk {i % 7}", -2) for i in range(times)]
    return rows


def _explain(cur, odd: str = '"units" < 0', roles: dict | None = None) -> dict | None:
    return checks.explain(cur, "moves", visible(cur, "moves"), odd, roles)


def test_explain_names_the_label_whose_rows_are_the_odd_rows(cur):
    make(cur, "moves", MOVES, _moves({"Reno": 4, "Dallas": 4}))
    assert _explain(cur) == {"col": "kind", "values": ["Return"], "text": "all kind = Return"}
    roles = {"move": "id", "kind": "dimension", "site": "dimension", "clerk": "dimension", "units": "measure"}
    assert _explain(cur, roles=roles) == _explain(cur)
    assert _explain(cur, roles={**roles, "kind": "text"}) is None, "only label columns explain"
    assert _explain(cur, '"kind" = \'Return\'') is None, "a column named in the condition explains nothing"


def test_a_value_explains_when_95_percent_of_its_rows_are_odd(cur):
    rows = _moves({"Laredo": 96})
    rows += [(f"L{i}", "Sale", "Laredo", "clerk 1", 5) for i in range(4)]  # 96 of Laredo's 100 rows are returns
    make(cur, "moves", {**MOVES}, [(*row[:1], "x", *row[2:]) for row in rows])
    assert _explain(cur) == {"col": "site", "values": ["Laredo"], "text": "all site = Laredo"}
    rows += [(f"K{i}", "Sale", "Laredo", "clerk 1", 5) for i in range(2)]  # now 96 of 102: under 95%
    make(cur, "moves", MOVES, [(*row[:1], "x", *row[2:]) for row in rows])
    assert _explain(cur) is None


def test_the_telling_values_must_hold_90_percent_of_the_odd_rows(cur):
    make(cur, "moves", MOVES, [(*row[:1], "x", *row[2:]) for row in _moves({"Laredo": 45, "Reno": 5})])
    assert _explain(cur) == {"col": "site", "values": ["Laredo"], "text": "45 of 50 are site = Laredo"}
    make(cur, "moves", MOVES, [(*row[:1], "x", *row[2:]) for row in _moves({"Laredo": 44, "Reno": 6})])
    assert _explain(cur) is None, "44 of 50 is under 90%"


def test_several_values_can_explain_together_but_not_more_than_five(cur):
    make(cur, "moves", MOVES, [(*row[:1], "x", *row[2:]) for row in _moves({"Laredo": 30, "El Paso": 20, "Tucson": 10})])
    assert _explain(cur) == {
        "col": "site",
        "values": ["Laredo", "El Paso", "Tucson"],
        "text": "all site = Laredo, El Paso or Tucson",
    }
    make(cur, "moves", MOVES, [(*row[:1], "x", *row[2:]) for row in _moves({f"Depot {i}": 10 for i in range(6)})])
    assert _explain(cur) is None, "six values is a list, not an explanation"


def test_label_values_that_occur_once_explain_nothing(cur):
    rows = _moves({})
    rows += [(f"R{i}", "x", "Reno", f"temp {i}", -2) for i in range(5)]  # five returns, each by a clerk seen only once
    make(cur, "moves", MOVES, [(*row[:1], "x", *row[2:]) for row in rows])
    assert _explain(cur) is None


def test_the_explanation_with_the_fewest_values_wins(cur):
    rows = [(*row[:3], "temp" if row[1] == "Return" else row[3], row[4]) for row in _moves({"Laredo": 30, "El Paso": 20})]
    make(cur, "moves", MOVES, [(*row[:1], "x", *row[2:]) for row in rows])
    assert _explain(cur) == {"col": "clerk", "values": ["temp"], "text": "all clerk = temp"}


def test_a_handful_of_odd_rows_no_odd_rows_or_no_rows_explain_nothing(cur):
    make(cur, "moves", MOVES, _moves({"Laredo": 4}))
    assert _explain(cur) is None, "four rows are too few to call a pattern"
    assert _explain(cur, '"units" > 1000') is None
    make(cur, "moves", MOVES, [])
    assert _explain(cur) is None


def test_a_long_label_or_one_with_line_breaks_is_said_on_one_line_and_kept_whole_in_the_values(cur):
    long = "Returned to sender\nafter three\tfailed delivery attempts at the customer's address (see carrier notes)"
    make(cur, "moves", MOVES, [(row[0], long if row[1] == "Return" else "Sale", *row[2:]) for row in _moves({"Reno": 6})])
    found = _explain(cur)
    assert found["values"] == [long]
    assert found["text"] == "all kind = Returned to sender after three failed delivery attempts a..."
    told = find(run(cur, "moves"), "negatives:units")["explained_by"]["text"]
    assert "\n" not in told and "\t" not in told
    assert told == "all kind = Returned to sender after three failed delivery attempts a..."


def test_blank_labels_and_yes_no_columns_can_explain(cur):
    rows = [(f"M{i:03d}", None if i < 10 else "Sale", "Reno", "c", -1 if i < 10 else 5, i < 10) for i in range(200)]
    make(cur, "moves", {**MOVES, "flagged": "BOOLEAN"}, rows)
    assert _explain(cur) == {"col": "kind", "values": [None], "text": "all kind = (blank)"}
    make(cur, "moves", {**MOVES, "flagged": "BOOLEAN"}, [(row[0], "x", *row[2:]) for row in rows])
    assert _explain(cur) == {"col": "flagged", "values": [True], "text": "all flagged = yes"}
