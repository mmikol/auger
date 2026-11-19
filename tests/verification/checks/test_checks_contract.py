"""The contract of run_checks as a whole (SPEC 6): the shape and order of the result, ids that
survive a re-run, one failing check never hiding the others, awkward names and values, the
caller's roles and main measure, and speed on 100,000 rows x 20 columns."""

from __future__ import annotations

import time

import duckdb
import pytest

from app import checks
from tests.verification.checks.test_checks_kit import (
    BANNED,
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

BIG = """
SELECT 'SH' || lpad(CAST(i AS VARCHAR), 7, '0') AS shipment_id,
       'ORD-' || lpad(CAST(i // 2 AS VARCHAR), 7, '0') AS order_id,
       DATE '2026-02-02' + CAST(i % 56 AS INTEGER) AS ship_date,
       DATE '2026-02-04' + CAST(i % 56 + i % 3 AS INTEGER) AS promised_date,
       CASE WHEN i % 40 = 0 THEN NULL ELSE DATE '2026-02-04' + CAST(i % 56 + i % 5 AS INTEGER) END AS delivered_date,
       (['Reno NV', 'Memphis TN', 'Columbus OH', 'Dallas TX'])[1 + i % 4] AS origin_dc,
       (['US West', 'US Central', 'US East', 'US South'])[1 + (i // 4) % 4] AS dest_region,
       CASE WHEN i % 300 = 7 THEN 'Kestrel Logisitcs' WHEN i % 100 = 3 THEN 'SUMMIT PARCEL'
            ELSE (['Summit Parcel', 'BlueLine Express', 'Ironwood Freight', 'Kestrel Logistics', 'Local Courier Co'])[1 + (i * 7) % 5]
       END AS carrier,
       (['Ground', 'Express'])[1 + (i // 3) % 2] AS service_level,
       (['Accessories', 'Apparel', 'Footwear', 'Home', 'Outdoor', 'Toys'])[1 + (i * 11) % 6] AS product_family,
       CASE WHEN i = 4711 THEN 4000 WHEN i % 20000 = 5 THEN -3 ELSE 1 + (i * 13) % 40 END AS units,
       round((0.3 + ((i * 17) % 500) / 10.0) * (CASE WHEN i % 4 = 2 THEN 2.2046 ELSE 1 END), 2) AS weight,
       CASE WHEN i % 4 = 2 THEN 'lb' ELSE 'kg' END AS weight_uom,
       round(4 + ((i * 29) % 3000) / 100.0, 2) AS freight_cost,
       CASE WHEN i % 40 <> 0 THEN 'Delivered' WHEN i % 80 = 0 THEN 'Cancelled' ELSE 'In Transit' END AS status,
       'Customer ' || CAST((i * 7) % 5000 AS VARCHAR) AS customer,
       lpad(CAST(10000 + (i * 31) % 80000 AS VARCHAR), 5, '0') AS zip,
       CAST(DATE '2026-02-02' + CAST(i % 56 AS INTEGER) AS TIMESTAMP) + to_seconds((i * 37) % 86400) AS ship_ts,
       round(((i * 17) % 100) / 400.0, 3) AS discount,
       i % 9 = 0 AS fragile
FROM range({rows}) r(i)
"""


def _level_impact_rows(check: dict) -> tuple:
    return (("red", "amber", "note").index(check["level"]), -(check["impact"] or {}).get("share", 0.0), -check["rows"])


# ---------------------------------------------------------------- shape, order, ids


@pytest.fixture
def messy(cur):
    """A small table with something for most kinds of check to find."""
    make_from(cur, "big", BIG.format(rows=3000))
    cur.execute("INSERT INTO big SELECT * REPLACE ('9' || __rid AS __rid, __ord + 100000 AS __ord) FROM big WHERE __ord <= 3")
    cur.execute("UPDATE big SET zip = '501' WHERE __ord IN (17, 18)")
    cur.execute("UPDATE big SET units = 4000 WHERE __ord = 45")
    return cur


def test_every_check_has_the_shape_of_the_spec_and_plain_words(messy):
    result = run(messy, "big")
    well_formed(messy, "big", result)
    kinds = {check["kind"] for check in result["checks"]}
    assert kinds >= {"mixed_units", "exact_copies", "spellings", "far_out", "negatives", "blanks", "out_of_scope", "lost_zeros"}
    for check in result["checks"]:
        for fix in check["fixes"]:
            assert not {"_for", "_weigh"} & set(fix), "working notes do not leave the module"


def test_checks_are_sorted_red_first_then_by_impact_then_by_rows(messy):
    listed = run(messy, "big")["checks"]
    assert [check["level"] for check in listed][:2] == ["red", "red"]
    assert listed == sorted(listed, key=_level_impact_rows), [check["id"] for check in listed]
    assert len({check["impact"]["share"] for check in listed if check["impact"]}) > 5, "the order is not trivially true"


def test_ids_are_the_kind_and_the_columns_and_survive_a_rerun_and_new_rows(messy):
    first = ids(run(messy, "big"))
    assert first == ids(run(messy, "big"))
    assert {"mixed_units:weight_uom", "exact_copies", "spellings:carrier", "spellings:carrier:close"} <= set(first)
    assert {"far_out:units", "negatives:units", "blanks:delivered_date", "out_of_scope:status", "lost_zeros:zip"} <= set(first)
    messy.execute(
        "INSERT INTO big SELECT * REPLACE ('8' || __rid AS __rid, __ord + 200000 AS __ord, 'N' || shipment_id AS shipment_id) "
        "FROM big WHERE __ord BETWEEN 500 AND 900"
    )
    assert set(ids(run(messy, "big"))) == set(first), "more of the same data, the same checks: a dismissal still applies"


def test_the_main_measure_is_the_callers_or_the_first_quantity_like_column(messy):
    assert find(run(messy, "big"), "exact_copies")["impact"]["measure"] == "units"
    by_cost = find(run(messy, "big", main_measure="freight_cost"), "exact_copies")
    copies = scalar(messy, "SELECT sum(freight_cost) FROM big WHERE __ord > 100000")
    assert by_cost["impact"]["measure"] == "freight_cost"
    assert by_cost["impact"]["share"] == pytest.approx(copies / scalar(messy, "SELECT sum(freight_cost) FROM big"), abs=1e-6)
    assert find(run(messy, "big", main_measure="no such column"), "exact_copies")["impact"]["measure"] == "units"
    assert find(run(messy, "big", main_measure="carrier"), "exact_copies")["impact"]["measure"] == "units"
    make(messy, "labels", {"a": "VARCHAR", "b": "VARCHAR"}, [("x", "1"), ("y", "2"), ("x", "1"), ("z", "3")])
    assert find(run(messy, "labels"), "exact_copies")["impact"] == {"measure": None, "share": 0.25, "text": "25% of rows"}


def test_the_callers_roles_are_used(messy):
    result = run(messy, "big", roles={"units": "dimension", "origin_dc": "text", "bogus": "measure", "carrier": "measure"})
    assert not ids(result, "far_out") or "far_out:units" not in ids(result), "a column the caller calls a label is not measured"
    assert "negatives:units" not in ids(result)
    assert find(result, "mixed_units:weight_uom")["explained_by"] is None, "origin_dc was said to be free text"
    assert "spellings:carrier" in ids(result), "a role that does not fit the column's type is ignored"
    well_formed(messy, "big", result)


def test_names_given_by_the_caller_match_columns_ignoring_case(messy):
    plain = run(messy, "big", main_measure="freight_cost", roles={"origin_dc": "text"})
    shouted = run(messy, "big", main_measure="FREIGHT_COST", roles={"Origin_DC": "text"})
    assert shouted == plain and find(shouted, "exact_copies")["impact"]["measure"] == "freight_cost"
    columns = visible(messy, "big")
    roles = {column["name"].upper(): "dimension" if column["name"] == "origin_dc" else "text" for column in columns}
    assert checks.explain(messy, "big", columns, "\"weight_uom\" = 'lb'", roles)["col"] == "origin_dc"


def test_whole_numbers_too_large_for_json_travel_as_text(cur):
    rows = [(f"M{i:03d}", 9007199254740993 + i % 3, -2 if i % 3 == 0 and i < 30 else 5) for i in range(240)]
    rows += [(f"R{i}", 9007199254741999, -2) for i in range(12)]
    make(cur, "moves", {"move": "VARCHAR", "account": "BIGINT", "units": "BIGINT"}, rows)
    result = run(cur, "moves")
    assert find(result, "negatives:units")["explained_by"] is None, "the returns of account ...999 are only 12 of 22"
    make(cur, "moves", {"move": "VARCHAR", "account": "BIGINT", "units": "BIGINT"}, [r for r in rows if r[2] > 0 or r[0][0] == "R"])
    result = run(cur, "moves")
    assert find(result, "negatives:units")["explained_by"] == {
        "col": "account",
        "values": ["9007199254741999"],
        "text": "all account = 9007199254741999",
    }
    well_formed(cur, "moves", result)


# ---------------------------------------------------------------- one failing check


def test_a_check_that_fails_on_one_column_becomes_a_note_and_the_rest_still_runs(messy, monkeypatch):
    whole = ids(run(messy, "big"))

    def broken(t, col):
        if col.name == "units":
            raise RuntimeError("boom")
        return real(t, col)

    real = checks._far_out
    monkeypatch.setattr(checks, "_far_out", broken)
    result = run(messy, "big")
    note = find(result, "far_out:units:failed")
    assert note["level"] == "note" and note["kind"] == "far_out" and note["columns"] == ["units"]
    assert note["title"] == "Could not run the far-out values check on units"
    assert note["says"] == "The other checks ran"
    assert set(ids(result)) == (set(whole) - {"far_out:units"}) | {"far_out:units:failed"}
    well_formed(messy, "big", result)


def test_a_check_that_fails_for_the_whole_table_becomes_a_note(messy, monkeypatch):
    def broken(t):
        raise duckdb.Error("no such thing")

    monkeypatch.setattr(checks, "_DETECTORS", (("exact_copies", broken), *checks._DETECTORS[1:]))
    result = run(messy, "big")
    note = find(result, "exact_copies:failed")
    assert note["title"] == "Could not run the exact copies check on this table" and note["columns"] == []
    assert "mixed_units:weight_uom" in ids(result) and result["grain"]["keys"] == ["shipment_id"]
    well_formed(messy, "big", result)


def test_a_failure_while_explaining_costs_one_check_its_explanation_only(messy, monkeypatch):
    real = checks._tally

    def fussy(t, findings, dims):
        if len(findings) > 1 or findings[0].check["id"] == "negatives:units":
            raise duckdb.Error("too much at once")
        return real(t, findings, dims)

    monkeypatch.setattr(checks, "_tally", fussy)
    result = run(messy, "big")
    assert find(result, "mixed_units:weight_uom")["explained_by"]["values"] == ["Columbus OH"]
    assert find(result, "blanks:delivered_date")["explained_by"]["col"] == "status"
    assert find(result, "negatives:units")["explained_by"] is None
    assert not [ident for ident in ids(result) if ident.endswith(":failed")]


@pytest.mark.parametrize(
    ("step", "column", "note", "title", "lost"),
    [
        ("_measure", "zip", "empty:zip:failed", "Could not read zip", "lost_zeros:zip"),
        ("_usual_points", "units", "far_out:units:failed", "Could not run the far-out values check on units", "far_out:units"),
        ("_count_values", "carrier", "spellings:carrier:failed", "Could not run the spellings check on carrier", "spellings:carrier"),
    ],
)
def test_a_column_that_cannot_be_measured_costs_only_itself(messy, monkeypatch, step, column, note, title, lost):
    whole = set(ids(run(messy, "big")))
    real = getattr(checks, step)

    def fussy(t, cols):
        if any(col.name == column for col in cols):
            raise duckdb.Error("this column cannot be read")
        return real(t, cols)

    monkeypatch.setattr(checks, step, fussy)
    result = run(messy, "big")
    assert find(result, note)["title"] == title and find(result, note)["level"] == "note"
    assert lost in whole and lost not in ids(result)
    kept = {"mixed_units:weight_uom", "exact_copies", "blanks:delivered_date", "out_of_scope:status", "negatives:units"}
    assert kept <= set(ids(result)), "the checks on the other columns ran as usual"
    assert find(result, "mixed_units:weight_uom")["explained_by"]["values"] == ["Columbus OH"]
    well_formed(messy, "big", result)


def test_a_label_that_cannot_be_matched_to_its_counts_explains_nothing_and_breaks_nothing(cur):
    rows = [(f"M{i:03d}", float("nan") if i < 10 else float(i % 3), -1 if i < 10 else 5) for i in range(200)]
    make(cur, "moves", {"move": "VARCHAR", "grade": "DOUBLE", "units": "BIGINT"}, rows)
    result = run(cur, "moves", roles={"grade": "dimension"})
    assert find(result, "negatives:units")["rows"] == 10 and find(result, "negatives:units")["explained_by"] is None
    assert not [ident for ident in ids(result) if ident.endswith(":failed")]


def test_a_cancelled_query_is_not_swallowed(messy, monkeypatch):
    def cancelled(t, col):
        raise duckdb.InterruptException("Interrupted!")

    monkeypatch.setattr(checks, "_far_out", cancelled)
    with pytest.raises(duckdb.InterruptException):
        run(messy, "big")


# ---------------------------------------------------------------- awkward names and values

NASTY = {
    "order id": "VARCHAR",
    "select": "BIGINT",
    'it\'s "wt"': "DOUBLE",
    "wt uom": "VARCHAR",
    "Région/État": "VARCHAR",
    "from": "DATE",
    "group": "VARCHAR",
    "💰 total": "DECIMAL(18,2)",
}
PLACES = ["Côte d'Ivoire", 'Say "Hi"', "línea\nnueva", "🚚 Depot", "x" * 300]


def _nasty_rows() -> list[tuple]:
    rows = []
    for i in range(240):
        lb = i % 6 == 5
        cancelled = i % 20 == 0
        place = "COTE D'IVOIRE" if i in (11, 31) else PLACES[i % 5 if i < 5 else i % 4]
        day = None if cancelled else f"2026-03-{1 + i % 28:02d}"
        rows.append((f"O-{i:04d}", 3 + i % 8, (5.0 + i % 9) * (2.2 if lb else 1), "lb" if lb else "kg", place, day,
                     "Cancel'd \"x\"" if cancelled else "Open", f"{10 + i % 7}.50"))  # fmt: skip
    return rows


def test_names_and_values_with_spaces_quotes_keywords_accents_and_emoji(cur):
    table = 'my "odd" table\'s name'
    make(cur, table, NASTY, _nasty_rows())
    result = checks.run_checks(cur, q(table), visible(cur, table), main_measure="select")
    assert not [ident for ident in ids(result) if ident.endswith(":failed")]
    well_formed(cur, table, result)
    assert result["grain"] == {"keys": ["order id"], "sentence": "One row = one order id", "repeats": 0}
    units = find(result, "mixed_units:wt uom")
    assert units["columns"] == ['it\'s "wt"', "wt uom"] and units["rows"] == 40
    assert units["fixes"][0]["step"]["params"]["set"][0] == {"col": 'it\'s "wt"', "expr": '"it\'s ""wt""" * 0.45359237'}
    spelt = find(result, "spellings:Région/État")
    assert spelt["fixes"][-1]["step"]["params"]["map"] == {"COTE D'IVOIRE": "Côte d'Ivoire"}
    scope = find(result, "out_of_scope:group")
    assert scope["show"] == {"col": "group", "op": "in", "value": ["Cancel'd \"x\""]} and shown(cur, table, scope) == 12
    blank = find(result, "blanks:from")
    assert blank["explained_by"] == {"col": "group", "values": ["Cancel'd \"x\""], "text": "all group = Cancel'd \"x\""}
    assert blank["impact"]["measure"] == "select"
    for check in (units, spelt, scope):
        apply_fix(cur, table, check, -1)
    after = checks.run_checks(cur, q(table), visible(cur, table), main_measure="select")
    assert not {"mixed_units:wt uom", "spellings:Région/État", "out_of_scope:group", "blanks:from"} & set(ids(after))
    assert checks.explain(cur, q(table), visible(cur, table), '"it\'s ""wt""" > 1e9', None) is None


def test_a_table_in_another_schema_is_named_with_a_dot(cur):
    cur.execute("CREATE SCHEMA x")
    make(cur, "t", {"k": "VARCHAR", "units": "BIGINT"}, [("a", 1), ("b", 2), ("a", 1)])
    cur.execute("CREATE TABLE x.m_0123456789abcdef AS SELECT * FROM t")
    result = checks.run_checks(cur, "x.m_0123456789abcdef", visible(cur, "t"))
    assert find(result, "exact_copies")["rows"] == 1


def test_odd_types_and_odd_numbers_do_not_break_anything(cur):
    cur.execute(
        """CREATE TABLE odd AS SELECT CAST(i AS HUGEINT) AS big_id, CAST(i % 7 AS DECIMAL(9, 2)) AS price,
        CASE i WHEN 3 THEN CAST('nan' AS DOUBLE) WHEN 4 THEN CAST('inf' AS DOUBLE) ELSE i * 1.5 END AS score,
        CAST(TIMESTAMP '2026-03-01 08:00:00' + to_hours(i) AS TIMESTAMP WITH TIME ZONE) AS seen,
        [i, i + 1] AS pair, CAST(i % 3 AS VARCHAR)::BLOB AS raw_bytes, to_days(CAST(i % 5 AS INTEGER)) AS wait,
        CAST(i AS FLOAT) / 3 AS ratio, CAST(i AS UTINYINT) AS tiny, CAST(i AS VARCHAR) AS __rid, i AS __ord
        FROM range(1, 121) r(i)"""
    )
    result = run(cur, "odd")
    assert not [ident for ident in ids(result) if ident.endswith(":failed")], ids(result)
    well_formed(cur, "odd", result)


def test_a_table_of_blanks_and_a_table_of_numbers_written_as_text(cur):
    make(cur, "blank", {"a": "VARCHAR", "b": "BIGINT", "c": "DATE"}, [(None, None, None), ("", None, None), (" ", None, None)])
    result = run(cur, "blank")
    assert ids(result) == ["empty:a", "empty:b", "empty:c"]
    well_formed(cur, "blank", result)
    rows = [(str(1000 + i), f"{i}.5", f"$1,{i:03d}.00", "3/15/2026" if i % 2 else "2026-03-15") for i in range(80)]
    make(cur, "texts", {"code": "VARCHAR", "amount": "VARCHAR", "price": "VARCHAR", "day": "VARCHAR"}, rows)
    result = run(cur, "texts")
    assert not [ident for ident in ids(result) if ident.endswith(":failed")]
    well_formed(cur, "texts", result)


def test_no_banned_word_leaks_from_a_failure_note_or_any_template():
    note = checks._failure("far_out", ["units"])
    assert not BANNED.search(note["title"] + note["says"])
    for kind, words in checks._KIND_WORDS.items():
        assert not BANNED.search(words), kind


# ---------------------------------------------------------------- speed


def test_100k_rows_by_20_columns_are_checked_in_well_under_a_second(cur):
    columns = make_from(cur, "big", BIG.format(rows=100_000))
    assert len(columns) == 20 and scalar(cur, "SELECT count(*) FROM big") == 100_000
    timings = []
    for _ in range(3):
        started = time.perf_counter()
        result = checks.run_checks(cur, "big", columns)
        timings.append(time.perf_counter() - started)
    assert min(timings) < 1.0, f"run_checks took {min(timings):.2f} s on 100,000 rows x 20 columns"
    assert not [ident for ident in ids(result) if ident.endswith(":failed")]
    assert find(result, "mixed_units:weight_uom")["explained_by"]["values"] == ["Columbus OH"]
    assert find(result, "mixed_units:weight_uom")["rows"] == 25_000
    assert find(result, "far_out:units")["examples"] == ["4,000"]
    assert find(result, "negatives:units")["rows"] == 5
    assert find(result, "blanks:delivered_date")["rows"] == 2_500
    assert find(result, "out_of_scope:status")["rows"] == 1_250
    assert find(result, "spellings:carrier:close")["rows"] == scalar(cur, "SELECT count(*) FROM big WHERE carrier = 'Kestrel Logisitcs'")
    assert result["grain"] == {"keys": ["shipment_id"], "sentence": "One row = one shipment_id", "repeats": 0}
