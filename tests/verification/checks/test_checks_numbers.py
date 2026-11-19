"""Numbers that need a look: values far outside the usual range, negatives, cells that were not
numbers, codes that lost their leading zeros, numbers squashed by a spreadsheet (SPEC 6)."""

from __future__ import annotations

import pytest

from tests.verification.checks.test_checks_kit import (
    apply_fix,
    cur,  # noqa: F401 - fixture
    find,
    ids,
    make,
    make_from,
    q,
    run,
    scalar,
    shown,
    visible,
    well_formed,
)

# ---------------------------------------------------------------- far outside the usual range


def _costs(cur, extra: list[tuple], name: str = "loads") -> None:
    """2,000 loads costing 10 to 109, spread evenly over four carriers, plus the given (carrier, cost) rows."""
    values = ", ".join(f"('{carrier}', {cost})" for carrier, cost in extra) or "(NULL, NULL)"
    make_from(
        cur,
        name,
        "SELECT 'L' || lpad(CAST(i AS VARCHAR), 5, '0') AS load_id, "
        "(['Summit', 'BlueLine', 'Ironwood', 'Kestrel'])[1 + i % 4] AS carrier, CAST(10 + (i * 37) % 100 AS DOUBLE) AS freight_cost "
        f"FROM range(2000) r(i) UNION ALL SELECT 'X' || CAST(row_number() OVER () AS VARCHAR), * FROM (VALUES {values}) "
        "WHERE col1 IS NOT NULL",
    )


def test_a_few_values_far_above_the_rest(cur):
    _costs(cur, [("Summit", 5000), ("BlueLine", 6000), ("Ironwood", 7000), ("Kestrel", 9000)])
    result = run(cur, "loads")
    check = find(result, "far_out:freight_cost")
    total = scalar(cur, "SELECT sum(freight_cost) FROM loads")
    assert check["level"] == "amber" and check["rows"] == 4 and check["columns"] == ["freight_cost"]
    assert check["title"] == "freight_cost: 4 rows far outside the usual range"
    assert check["says"] == "4 rows above (9,000, 7,000 and 6,000 at the top), the rest 109 or less"
    assert check["more"] == "Half of all rows lie between 35 and 85."
    assert check["impact"] == {"measure": "freight_cost", "share": round(27000 / total, 6), "text": f"{27000 / total:.0%} of freight_cost"}
    assert check["examples"] == ["9,000", "7,000", "6,000"] and check["explained_by"] is None
    assert check["show"] == {"col": "freight_cost", "op": ">", "value": 109} and shown(cur, "loads", check) == 4
    fix = check["fixes"][0]
    assert fix["label"] == "Remove these 4 rows"
    assert fix["step"] == {"op": "filter", "params": {"where": check["show"], "mode": "remove"}}
    well_formed(cur, "loads", result)
    apply_fix(cur, "loads", check)
    assert scalar(cur, "SELECT max(freight_cost) FROM loads") == 109
    assert not ids(run(cur, "loads"), "far_out")


def test_far_out_rows_that_share_a_label_are_explained_by_it(cur):
    _costs(cur, [("Air Charter", 5000 + 100 * i) for i in range(6)])
    check = find(run(cur, "loads"), "far_out:freight_cost")
    assert check["rows"] == 6
    assert check["explained_by"] == {
        "col": "carrier",
        "values": ["Air Charter"],
        "text": "all carrier = Air Charter",
    }


def test_values_far_below_and_on_both_sides(cur):
    _costs(cur, [("Summit", -4000)])
    check = find(run(cur, "loads"), "far_out:freight_cost")
    assert check["rows"] == 1 and check["show"] == {"col": "freight_cost", "op": "<", "value": 10}
    assert check["says"] == "1 row below (-4,000), the rest 10 or more"
    _costs(cur, [("Summit", -4000), ("Summit", 8000), ("Kestrel", 8000)])
    check = find(run(cur, "loads"), "far_out:freight_cost")
    assert check["rows"] == 3
    assert check["show"] == {
        "any": [{"col": "freight_cost", "op": ">", "value": 109}, {"col": "freight_cost", "op": "<", "value": 10}]
    }
    assert check["says"] == "2 rows above (8,000), the rest 109 or less; 1 row below (-4,000), the rest 10 or more"
    apply_fix(cur, "loads", check)
    assert scalar(cur, "SELECT count(*) FROM loads") == 2000
    assert not ids(run(cur, "loads"), "far_out")


def test_a_long_tail_is_not_far_out(cur):
    make_from(cur, "tail", "SELECT i AS id, round(10 * pow(1.012, i), 2) AS amount FROM range(900) r(i)")
    assert scalar(cur, "SELECT max(amount) / median(amount) FROM tail") > 100
    assert not ids(run(cur, "tail"), "far_out"), "each value is a little above the one before: no value stands apart"
    make_from(cur, "tail", "SELECT i AS id, round(10 * pow(1.012, i), 2) AS amount FROM range(900) r(i) UNION ALL SELECT 900, 5e13")
    check = find(run(cur, "tail"), "far_out:amount")
    assert check["rows"] == 1 and check["examples"] == ["50,000,000,000,000"], "a value far beyond the whole tail is"


def test_a_handful_of_numbers_has_no_usual_range(cur):
    make(cur, "few", {"k": "VARCHAR", "amount": "DOUBLE"}, [(f"k{i}", 10.0 + i) for i in range(15)] + [("z", 99999.0)])
    assert not ids(run(cur, "few"), "far_out")


def test_a_column_that_is_one_value_on_nearly_every_row(cur):
    units = "CASE i WHEN 7 THEN 4000 WHEN 8 THEN 2 WHEN 9 THEN 3 WHEN 11 THEN 5 ELSE 1 END"
    make_from(cur, "lines", f"SELECT i AS line, {units} AS units FROM range(3000) r(i)")
    check = find(run(cur, "lines"), "far_out:units")
    assert check["rows"] == 1 and check["examples"] == ["4,000"]
    assert check["show"] == {"col": "units", "op": ">", "value": 5}
    apply_fix(cur, "lines", check)
    assert not ids(run(cur, "lines"), "far_out")


def test_a_totals_row_is_left_out_of_the_far_out_rows_by_its_label(cur):
    _costs(cur, [("Summit", 5000), ("Kestrel", 7000)])
    total = scalar(cur, "SELECT sum(freight_cost) FROM loads")
    cur.execute(f"INSERT INTO loads VALUES ('TOTAL', NULL, {total}, '9999', 9999)")
    result = run(cur, "loads", roles={"load_id": "text", "carrier": "dimension", "freight_cost": "measure"})
    assert find(result, "totals_row:load_id")["rows"] == 1
    check = find(result, "far_out:freight_cost")
    assert check["rows"] == 2
    assert check["show"] == {
        "all": [{"col": "freight_cost", "op": ">", "value": 109}, {"col": "load_id", "op": "not_in", "value": ["TOTAL"]}]
    }
    assert shown(cur, "loads", check) == 2
    apply_fix(cur, "loads", check)
    assert scalar(cur, "SELECT count(*) FROM loads WHERE load_id = 'TOTAL'") == 1, "the fix removes the two rows, not the total"
    assert not ids(run(cur, "loads", roles={"load_id": "text"}), "far_out")


# ---------------------------------------------------------------- negatives

MOVES = {"move_id": "VARCHAR", "kind": "VARCHAR", "units": "BIGINT"}


def test_a_few_negative_numbers_are_a_decision_and_a_label_explains_them(cur):
    rows = [(f"M{i:03d}", "Sale", 5 + i % 9) for i in range(300)] + [(f"R{i}", "Return", -(2 + i)) for i in range(6)]
    make(cur, "moves", MOVES, rows)
    result = run(cur, "moves")
    check = find(result, "negatives:units")
    total = sum(row[2] for row in rows)
    assert check["level"] == "amber" and check["rows"] == 6 and check["columns"] == ["units"]
    assert check["title"] == "units is negative on 6 rows"
    assert check["says"] == f"-27 in all, in a total of {total:,}"
    assert check["explained_by"] == {"col": "kind", "values": ["Return"], "text": "all kind = Return"}
    assert check["impact"]["share"] == pytest.approx(27 / sum(abs(row[2]) for row in rows), abs=1e-6)
    assert check["show"] == {"col": "units", "op": "<", "value": 0} and shown(cur, "moves", check) == 6
    well_formed(cur, "moves", result)
    apply_fix(cur, "moves", check)
    assert scalar(cur, "SELECT count(*) FROM moves") == 300
    assert not ids(run(cur, "moves"), "negatives")


def test_a_column_that_is_often_negative_is_simply_signed(cur):
    rows = [(f"M{i:03d}", "Move", (5 + i % 9) * (-1 if i % 3 == 0 else 1)) for i in range(300)]
    make(cur, "moves", MOVES, rows)
    assert not ids(run(cur, "moves"), "negatives")
    make(cur, "moves", MOVES, [(f"M{i:03d}", "Move", 5 + i % 9) for i in range(300)])
    assert not ids(run(cur, "moves"), "negatives")


# ---------------------------------------------------------------- stray cells


def _typed(cur, raw_rows: list[tuple], kinds: dict[str, str]) -> dict:
    """A raw text table (c1..cN + the row number) and the typed table read from it, the way a
    source table is built. Returns the `raw` argument of run_checks."""
    names = list(kinds)
    make(cur, "landing", {f"c{i}": "VARCHAR" for i in range(1, len(names) + 1)}, raw_rows)
    cur.execute("CREATE OR REPLACE TABLE raw_t AS SELECT * EXCLUDE (__rid, __ord), __ord AS __rid FROM landing")
    cells = ", ".join(
        f"c{i}" + f" AS {q(name)}" if kind == "VARCHAR" else f"TRY_CAST(trim(c{i}) AS {kind}) AS {q(name)}"
        for i, (name, kind) in enumerate(kinds.items(), 1)
    )
    cur.execute(f"CREATE OR REPLACE TABLE t AS SELECT {cells}, CAST(__rid AS VARCHAR) AS __rid, __rid AS __ord FROM raw_t")
    return {"table": "raw_t", "columns": {name: f"c{i}" for i, name in enumerate(names, 1)}}


def test_cells_that_were_text_and_became_blank(cur):
    cells = ["120 cartons"] * 3 + ["TBD"] * 2 + ["N/A", "", " 45 ", "-"]
    rows = [(f"S{i:03d}", str(10 + i % 5), "2026-03-01") for i in range(60)]
    rows += [(f"X{i}", cell, "2026-03-02") for i, cell in enumerate(cells)]
    raw = _typed(cur, rows, {"order": "VARCHAR", "units": "BIGINT", "day": "DATE"})
    assert scalar(cur, "SELECT count(*) FROM t WHERE units IS NULL") == 8
    result = run(cur, "t", raw=raw)
    check = find(result, "stray_cells:units")
    assert check["level"] == "red", "a stray cell with a number in it probably hides a real number"
    assert check["rows"] == 5 and check["columns"] == ["units"]
    assert check["title"] == "units: 5 cells are not whole numbers"
    assert check["says"] == '"120 cartons" x3 and "TBD" x2: counted as blank'
    assert check["examples"] == ['"120 cartons"', '"TBD"']
    assert check["show"] == {"col": "__rid", "op": "in", "value": ["61", "62", "63", "64", "65"]}
    assert [fix["label"] for fix in check["fixes"]] == ['Read "120 cartons" as 120']
    fix = check["fixes"][0]
    assert fix["by_row"] is True and fix["assumption"] == 'Read "120 cartons" as 120 in units (3 cells)'
    assert fix["step"] == {
        "op": "edit_cells",
        "params": {"edits": [{"rid": rid, "col": "units", "value": 120} for rid in ("61", "62", "63")]},
    }
    well_formed(cur, "t", result)
    apply_fix(cur, "t", check)
    assert scalar(cur, "SELECT sum(units) FROM t WHERE __rid IN ('61', '62', '63')") == 360
    left = find(run(cur, "t", raw=raw), "stray_cells:units")
    assert left["level"] == "amber" and left["rows"] == 2 and left["fixes"] == []
    assert left["title"] == "units: 2 cells are not whole numbers" and left["says"] == '"TBD" x2: counted as blank'


def test_stray_cells_need_the_original_text_and_blank_words_are_not_stray(cur):
    rows = [(f"S{i:03d}", str(10 + i % 5), "2026-03-01") for i in range(40)]
    rows += [("X1", "N/A", "not yet"), ("X2", "-", "TBD"), ("X3", "", ""), ("X4", "?", "2026-03-02")]
    raw = _typed(cur, rows, {"order": "VARCHAR", "units": "BIGINT", "day": "DATE"})
    assert not ids(run(cur, "t"), "stray_cells"), "without the original text there is nothing to compare"
    result = run(cur, "t", raw=raw)
    assert ids(result, "stray_cells") == ["stray_cells:day"]
    check = find(result, "stray_cells:day")
    assert check["level"] == "amber" and check["rows"] == 2 and check["fixes"] == []
    assert check["title"] == "day: 2 cells are not dates"
    assert check["says"] == '"TBD" x1 and "not yet" x1: counted as blank'


def test_stray_cells_at_one_site_are_explained_by_it(cur):
    rows = [(("Reno", "Dallas")[i % 2], str(10 + i % 5)) for i in range(60)] + [("Laredo", f"{i} pallets") for i in range(1, 7)]
    raw = _typed(cur, rows, {"site": "VARCHAR", "units": "BIGINT"})
    check = find(run(cur, "t", raw=raw), "stray_cells:units")
    assert check["rows"] == 6 and check["explained_by"]["values"] == ["Laredo"]
    assert len(check["fixes"]) == 3, "at most three readings are offered"
    for fix in check["fixes"]:
        apply_fix(cur, "t", {"fixes": [fix]})
    assert scalar(cur, "SELECT count(units) FROM t WHERE site = 'Laredo'") == 3


# ---------------------------------------------------------------- lost leading zeros

PLACES = {"place": "VARCHAR", "zip": "VARCHAR"}


def test_codes_shorter_than_the_rest_lost_their_leading_zeros(cur):
    rows = [(f"P{i:03d}", f"{10000 + 731 * i:05d}"[:5]) for i in range(95)] + [(f"Q{i}", str(2100 + i)) for i in range(4)]
    rows.append(("R", "501"))
    make(cur, "places", PLACES, rows)
    result = run(cur, "places")
    check = find(result, "lost_zeros:zip")
    assert check["level"] == "amber" and check["rows"] == 5 and check["columns"] == ["zip"]
    assert check["title"] == "zip: 5 values lost leading zeros"
    assert check["says"] == "Shorter than the usual 5 digits: 501, not 00501"
    assert shown(cur, "places", check) == 5
    fix = check["fixes"][0]
    assert fix["label"] == "Pad to 5 digits" and fix["step"]["op"] == "formula" and fix["step"]["params"]["name"] == "zip"
    well_formed(cur, "places", result)
    apply_fix(cur, "places", check)
    assert cur.execute("SELECT zip FROM places WHERE place IN ('Q0', 'R') ORDER BY 1").fetchall() == [("00501",), ("02100",)]
    assert scalar(cur, "SELECT count(*) FROM places WHERE length(zip) <> 5") == 0
    assert not ids(run(cur, "places"), "lost_zeros")


def test_a_zip_column_read_as_whole_numbers_is_padded_back_to_text(cur):
    rows = [(f"P{i:03d}", 10000 + 731 * i) for i in range(95)] + [(f"Q{i}", 2100 + i) for i in range(5)]
    make(cur, "places", {"place": "VARCHAR", "zip": "BIGINT"}, rows)
    check = find(run(cur, "places"), "lost_zeros:zip")
    assert check["rows"] == 5 and check["show"] == {"col": "zip", "op": "<", "value": 10000}
    apply_fix(cur, "places", check)
    assert visible(cur, "places")[1] == {"name": "zip", "type": "VARCHAR"}
    assert scalar(cur, "SELECT min(zip) FROM places") == "02100"
    assert not ids(run(cur, "places"), "lost_zeros")


def test_numbers_that_simply_grow_longer_did_not_lose_zeros(cur):
    rows = [(f"P{i:03d}", str(9990 + i)) for i in range(200)]  # 9990 .. 10189: the short ones are just older
    make(cur, "orders", {"line": "VARCHAR", "order_no": "VARCHAR"}, rows)
    assert not ids(run(cur, "orders"), "lost_zeros")
    rows = [(f"P{i:03d}", str(10 ** (i % 6) + i)) for i in range(200)]
    make(cur, "places", PLACES, rows)
    assert not ids(run(cur, "places"), "lost_zeros"), "no usual length, no lost zeros"


# ---------------------------------------------------------------- squashed numbers


def test_long_numbers_squashed_by_a_spreadsheet(cur):
    rows = [(f"P{i:03d}", str(123456789000 + i)) for i in range(40)] + [("X1", "1.23457E+11"), ("X2", "1.23457E+11"), ("X3", "9.87E+15")]
    make(cur, "parcels", {"parcel": "VARCHAR", "tracking_no": "VARCHAR"}, rows)
    result = run(cur, "parcels")
    check = find(result, "squashed_numbers:tracking_no")
    assert check["level"] == "red" and check["rows"] == 3 and check["fixes"] == []
    assert check["title"] == "tracking_no: 3 values squashed by a spreadsheet"
    assert check["says"] == "1.23457E+11: the digits are gone, do not join on this column"
    assert shown(cur, "parcels", check) == 3
    well_formed(cur, "parcels", result)
    make(cur, "parcels", {"parcel": "VARCHAR", "tracking_no": "VARCHAR"}, rows[:40])
    assert not ids(run(cur, "parcels"), "squashed_numbers")


def test_squashed_numbers_in_a_number_column_are_found_in_the_original_text(cur):
    rows = [(f"P{i:03d}", str(123456789000 + i)) for i in range(40)] + [("X1", "1.23457E+11"), ("X2", "4.5E+12")]
    raw = _typed(cur, rows, {"parcel": "VARCHAR", "tracking_no": "DOUBLE"})
    assert not ids(run(cur, "t"), "squashed_numbers")
    check = find(run(cur, "t", raw=raw), "squashed_numbers:tracking_no")
    assert check["rows"] == 2 and check["show"] == {"col": "__rid", "op": "in", "value": ["41", "42"]}
