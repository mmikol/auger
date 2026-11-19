"""What one row is: exact copies, repeated keys, the grain, and totals rows (SPEC 6)."""

from __future__ import annotations

import pytest

from tests.verification.checks.test_checks_kit import (
    apply_fix,
    cur,  # noqa: F401 - fixture
    find,
    ids,
    make,
    run,
    scalar,
    shown,
    well_formed,
)

ORDERS = {"order_id": "VARCHAR", "site": "VARCHAR", "units": "BIGINT"}


def _orders(n: int = 60) -> list[tuple]:
    return [(f"O{i:04d}", ("Reno", "Dallas", "Memphis")[i % 3], 5 + i % 7) for i in range(1, n + 1)]


# ---------------------------------------------------------------- exact copies


def test_exact_copies_are_counted_weighed_shown_and_removed(cur):
    rows = _orders()
    rows += [rows[4], rows[4], rows[10]]  # one row three times, one twice: 3 extra rows
    make(cur, "orders", ORDERS, rows)
    result = run(cur, "orders")
    check = find(result, "exact_copies")
    extra_units = 2 * rows[4][2] + rows[10][2]
    assert check["level"] == "red" and check["rows"] == 3 and check["columns"] == []
    assert check["title"] == "3 exact copies"
    assert check["says"] == f"Adds {extra_units} to units ({extra_units / sum(row[2] for row in rows):.1%})"
    assert check["impact"]["measure"] == "units"
    assert check["impact"]["share"] == pytest.approx(extra_units / sum(row[2] for row in rows), abs=1e-6)
    assert check["show"] == {"col": "__rid", "op": "in", "value": ["5", "11", "61", "62", "63"]}
    assert shown(cur, "orders", check) == 5
    well_formed(cur, "orders", result)
    apply_fix(cur, "orders", check)
    assert scalar(cur, "SELECT count(*) FROM orders") == 60
    after = run(cur, "orders")
    assert "exact_copies" not in ids(after)
    assert after["grain"] == {"keys": ["order_id"], "sentence": "One row = one order_id", "repeats": 0}


def test_one_exact_copy_reads_in_the_singular(cur):
    rows = _orders(30)
    make(cur, "orders", ORDERS, rows + [rows[0]])
    check = find(run(cur, "orders"), "exact_copies")
    assert check["title"] == "1 exact copy" and check["fixes"][0]["label"] == "Remove copies"
    assert check["fixes"][0]["assumption"].startswith("Removed 1 row that was an exact copy of another row")


def test_rows_with_the_same_blanks_are_copies_and_near_copies_are_not(cur):
    rows = [("a", None, 1), ("a", None, 1), ("b", "x", 2), ("b", "X", 2), ("c", "y", 3), ("c", "y ", 3), ("d", "", 4)]
    rows += [(f"k{i}", "z", i) for i in range(40)] + [("d", None, 4)]
    make(cur, "t", {"k": "VARCHAR", "label": "VARCHAR", "n": "BIGINT"}, rows)
    check = find(run(cur, "t"), "exact_copies")
    assert check["rows"] == 1, "only the two rows that are blank in the same place are copies"
    assert check["show"]["value"] == ["1", "2"]


def test_no_copies_no_check_and_without_a_measure_the_words_say_so(cur):
    make(cur, "t", {"a": "VARCHAR", "b": "VARCHAR"}, [("x", "1"), ("y", "2"), ("x", "2"), ("y", "1")])
    assert "exact_copies" not in ids(run(cur, "t"))
    make(cur, "t", {"a": "VARCHAR", "b": "VARCHAR"}, [("x", "1"), ("y", "2"), ("x", "1"), ("y", "1")])
    check = find(run(cur, "t"), "exact_copies")
    assert check["says"] == "Counted twice in every total"
    assert check["impact"] == {"measure": None, "share": 0.25, "text": "25% of rows"}


# ---------------------------------------------------------------- the grain and repeated keys


def test_grain_is_one_column_when_one_column_is_different_on_every_row(cur):
    make(cur, "orders", ORDERS, _orders())
    result = run(cur, "orders")
    assert result["grain"] == {"keys": ["order_id"], "sentence": "One row = one order_id", "repeats": 0}
    assert not ids(result, "repeated_key")


def test_grain_is_a_pair_when_no_single_column_identifies_a_row(cur):
    rows = [(f"O{order:03d}", line, "widget", 3 + (order + line) % 5) for order in range(1, 41) for line in (1, 2, 3)]
    make(cur, "lines", {"order_id": "VARCHAR", "line": "BIGINT", "product": "VARCHAR", "units": "BIGINT"}, rows)
    result = run(cur, "lines")
    assert result["grain"] == {"keys": ["order_id", "line"], "sentence": "One row = one order_id + line", "repeats": 0}
    assert not ids(result, "repeated_key")


def test_a_key_that_repeats_with_different_details(cur):
    rows = _orders(100)
    rows[9] = ("O0010", "Reno", None)  # an older version of O0010 with units still blank ...
    rows.insert(60, ("O0010", "Reno", 9))  # ... and its later, complete version
    rows.append(("O0020", "Dallas", 99))  # O0020 a second time with other units
    make(cur, "orders", ORDERS, rows)
    result = run(cur, "orders")
    assert result["grain"] == {
        "keys": ["order_id"],
        "sentence": "One row = one order_id, but 2 of them repeat",
        "repeats": 2,
    }
    check = find(result, "repeated_key:order_id")
    assert check["level"] == "amber" and check["rows"] == 2 and check["columns"] == ["order_id"]
    assert check["title"] == "2 order_id values repeat"
    assert check["says"].startswith("Rows differ in units")
    assert check["examples"] == ["O0010", "O0020"]
    assert shown(cur, "orders", check) == 4
    assert [fix["step"] for fix in check["fixes"]] == [
        {"op": "dedupe", "params": {"keys": ["order_id"], "keep": "last"}},  # the later rows are the fuller ones
        {"op": "dedupe", "params": {"keys": ["order_id"], "keep": "first"}},
    ]
    assert check["fixes"][0]["assumption"] == "Kept the last row for each order_id; removed 2 repeated rows"
    well_formed(cur, "orders", result)
    apply_fix(cur, "orders", check)
    assert cur.execute("SELECT units FROM orders WHERE order_id IN ('O0010', 'O0020') ORDER BY 1").fetchall() == [(9,), (99,)]
    after = run(cur, "orders")
    assert not ids(after, "repeated_key") and after["grain"]["repeats"] == 0


def test_the_first_row_is_offered_first_when_it_is_the_fuller_one(cur):
    rows = _orders(100)
    rows.append(("O0010", None, None))
    make(cur, "orders", ORDERS, rows)
    check = find(run(cur, "orders"), "repeated_key:order_id")
    assert [fix["step"]["params"]["keep"] for fix in check["fixes"]] == ["first", "last"]


def test_nothing_identifies_a_row(cur):
    rows = [(("Reno", "Dallas")[i % 2], ("Ground", "Air", "Sea")[i % 3], 1 + i % 4) for i in range(120)]
    make(cur, "t", {"site": "VARCHAR", "mode": "VARCHAR", "units": "BIGINT"}, rows)
    grain = run(cur, "t")["grain"]
    assert grain["keys"] is None and grain["sentence"].startswith("Nothing identifies a row")
    assert grain["repeats"] == 120 - 12  # 12 different rows, the rest are copies


def test_tables_with_no_rows_one_row_and_no_columns(cur):
    make(cur, "none", ORDERS, [])
    assert run(cur, "none") == {"grain": {"keys": None, "sentence": "The table has no rows", "repeats": 0}, "checks": []}
    make(cur, "one", ORDERS, [("O1", "Reno", 5)])
    result = run(cur, "one")
    assert result["grain"] == {"keys": None, "sentence": "The table has one row", "repeats": 0}
    well_formed(cur, "one", result)
    cur.execute("CREATE TABLE bare (__rid VARCHAR, __ord BIGINT)")
    cur.execute("INSERT INTO bare VALUES ('1', 1)")
    assert run(cur, "bare") == {"grain": {"keys": None, "sentence": "The table has no columns", "repeats": 0}, "checks": []}


# ---------------------------------------------------------------- totals rows

DAILY = {"site": "VARCHAR", "day": "DATE", "capacity": "BIGINT", "units": "BIGINT"}


def _daily() -> list[tuple]:
    return [
        (site, f"2026-03-{day:02d}", 500 + 10 * day + 100 * s, 300 + 7 * day + 50 * s)
        for day in range(1, 21)
        for s, site in enumerate(("Reno", "Dallas", "Memphis"))
    ]


def test_a_labelled_totals_row_is_red_and_its_fix_removes_exactly_that_row(cur):
    rows = _daily()
    capacity, shipped = sum(row[2] for row in rows), sum(row[3] for row in rows)
    make(cur, "daily", DAILY, rows + [("Total", None, capacity, shipped)])
    result = run(cur, "daily")
    check = find(result, "totals_row:site")
    assert check["level"] == "red" and check["rows"] == 1 and check["columns"] == ["site"]
    assert check["title"] == "Row 61 is a totals row"
    assert check["says"] == 'site = "Total": the sum of capacity and units'
    assert check["more"] == "Left in, every total doubles."
    assert check["impact"] == {"measure": "units", "share": 0.5, "text": "50% of units"}
    assert check["show"] == {"col": "__rid", "op": "in", "value": ["61"]}
    fix = check["fixes"][0]
    assert fix["step"] == {"op": "delete_rows", "params": {"rids": ["61"]}} and fix["by_row"] is True
    assert result["checks"][0] is check, "a totals row doubles everything: it comes first"
    assert not ids(result, "far_out"), "the totals row is not reported a second time as a far-out value"
    well_formed(cur, "daily", result)
    apply_fix(cur, "daily", check)
    assert scalar(cur, "SELECT sum(capacity) FROM daily") == capacity
    assert not ids(run(cur, "daily"), "totals_row")


def test_the_blank_cells_of_a_totals_row_are_not_reported_as_blanks(cur):
    rows = _daily()
    make(cur, "daily", DAILY, rows + [("Total", None, sum(row[2] for row in rows), sum(row[3] for row in rows))])
    assert not ids(run(cur, "daily"), "blanks"), "day is blank on the totals row only (1 row in 61)"
    rows[5] = (rows[5][0], None, *rows[5][2:])
    make(cur, "daily", DAILY, rows + [("Total", None, sum(row[2] for row in rows), sum(row[3] for row in rows))])
    assert find(run(cur, "daily"), "blanks:day")["rows"] == 2, "a real blank is still reported, with every blank row counted"


def test_an_unlabelled_totals_row_has_blank_keys_and_the_sums(cur):
    rows = _daily()
    make(cur, "daily", DAILY, rows + [(None, None, sum(row[2] for row in rows), sum(row[3] for row in rows))])
    check = find(run(cur, "daily"), "totals_row")
    assert check["level"] == "red" and check["rows"] == 1 and check["columns"] == []
    assert check["title"] == "Row 61 is a totals row" and check["says"].startswith("blank in every label column: the sum of ")
    apply_fix(cur, "daily", check)
    assert not ids(run(cur, "daily"), "totals_row")


def test_a_totals_row_that_matches_in_half_of_its_numbers_is_still_one_and_the_mismatch_is_told(cur):
    rows = _daily()
    shipped = sum(row[3] for row in rows)
    make(cur, "daily", DAILY, rows + [("TOTAL", None, 999_999, shipped)])
    check = find(run(cur, "daily"), "totals_row:site")
    assert check["level"] == "red"
    assert f"Its capacity says 999,999; the other rows add up to {sum(row[2] for row in rows):,}." in check["more"]


def test_a_row_merely_called_total_is_amber_and_a_name_that_starts_with_total_is_nothing(cur):
    rows = _daily()
    make(cur, "daily", DAILY, rows + [("Subtotal", None, 4000, 2000)])
    result = run(cur, "daily")
    check = find(result, "totals_row:site:labelled")
    assert check["level"] == "amber" and check["rows"] == 1 and not ids(result, "far_out")
    assert check["says"] == 'Row 61: "Subtotal", not the sum of the other rows'
    assert check["fixes"][0]["step"] == {"op": "delete_rows", "params": {"rids": ["61"]}}
    apply_fix(cur, "daily", check)
    assert not ids(run(cur, "daily"), "totals_row")
    carriers = [(("Total Logistics Inc", "Summit Parcel")[i % 2], f"2026-03-{1 + i % 28:02d}", 10 + i, 5 + i) for i in range(80)]
    make(cur, "loads", DAILY, carriers)
    assert not ids(run(cur, "loads"), "totals_row")


def test_ordinary_rows_are_never_totals_rows(cur):
    make(cur, "daily", DAILY, _daily())
    assert not ids(run(cur, "daily"), "totals_row")
    make(cur, "codes", {"k": "VARCHAR", "grade": "BIGINT"}, [("a", 1), ("b", 2), (None, 3)] * 8)
    assert not ids(run(cur, "codes"), "totals_row"), "a column of three grades is a label, not a number to add up"
    make(cur, "two", {"k": "VARCHAR", "units": "BIGINT"}, [("a", 5), (None, 5)])
    assert not ids(run(cur, "two"), "totals_row"), "two rows are too few to speak of a total"
