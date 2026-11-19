"""app.joins.preview, part 3: what it says, and what happens when one part of it cannot be done.

Sentences are plain English with the real names and numbers, most important first; none of the
words the product never uses appears anywhere a user can read. A part of the answer that the
database refuses is left out and named in a sentence; the counts always come back.
"""

from __future__ import annotations

import re

import duckdb
import pytest

from app import joins
from app.sqlutil import qi

BANNED = ("null", "tuple", "cardinality", "predicate", "p-value", "significant", "standard deviation", "outlier", "regex")

def four(by_how: dict) -> dict:
    """The row counts of the four ways of joining these tests are about (the others: tests/verification/parity)."""
    return {how: by_how[how] for how in ("left", "inner", "full", "left_only")}



@pytest.fixture
def cur():
    con = duckdb.connect(
        ":memory:",
        config={
            "threads": 2,
            "autoinstall_known_extensions": False,
            "autoload_known_extensions": False,
            "ieee_floating_point_ops": False,
        },
    )
    con.execute("SET GLOBAL TimeZone = 'UTC'")
    try:
        yield con.cursor()
    finally:
        con.close()


def table(cur, name, columns, rows):
    """A table as the engine materializes it (visible columns + __rid + __ord); returns the side
    dict that preview() takes. `columns` is {name: DuckDB type}."""
    spec = ", ".join(f"{qi(column)} {kind}" for column, kind in columns.items())
    cur.execute(f"CREATE OR REPLACE TABLE {qi(name)} ({spec}, __rid VARCHAR, __ord BIGINT)")
    if rows:
        marks = ", ".join("?" * (len(columns) + 2))
        cur.executemany(f"INSERT INTO {qi(name)} VALUES ({marks})", [[*row, str(i + 1), i + 1] for i, row in enumerate(rows)])
    return {"name": name, "table": qi(name), "columns": [{"name": c, "type": t} for c, t in columns.items()]}


def pairs(*names):
    return [dict(zip(("left", "right"), name.split("=") if "=" in name else (name, name))) for name in names]


def said(p):
    return [f"{w['level']}: {w['message']}" for w in p["warnings"]]


def readable(value, path=""):
    """Every text a user can read in a result, with where it sits. Filters and steps are data the
    app turns into its own words, and SQL conditions are never shown; keys are the user's own values."""
    if isinstance(value, dict):
        for name, item in value.items():
            if name not in ("show", "blank_show", "steps", "step", "group", "key", "closest", "result_columns"):
                yield from readable(item, f"{path}.{name}")
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from readable(item, f"{path}[{i}]")
    elif isinstance(value, str):
        yield path, value


@pytest.fixture
def busy(cur):
    """A join with something of everything: repeats, blanks, near-misses, keys on one side only."""
    left = table(cur, "orders", {"customer": "VARCHAR", "amount": "DOUBLE"},
                 [("ann", 10.0), ("ann", 5.0), ("bob", 20.0), ("cy", 1.0), (None, 2.0), ("Dee", 4.0)])
    right = table(cur, "customers", {"customer": "VARCHAR", "limit": "BIGINT"},
                  [("ann", 100), ("ann", 150), ("bob", 200), ("dee", 300), ("eve", 400), ("", 1)])
    return left, right


# ---- the sentences -----------------------------------------------------------------------------


def test_warnings_of_a_left_join_most_important_first(cur, busy):
    assert said(joins.preview(cur, *busy, pairs("customer"), "left")) == [
        "warn: customers has 2 rows for ann: 2 more rows than orders. Totals double-count.",
        "warn: orders totals change: amount 42 → 57 (36% more).",
        "warn: 3 orders rows unmatched in customers (50%): customers columns stay blank.",
        'info: 1 more orders row matches ignoring capitals, spaces and punctuation ("Dee" and "dee").',
        "info: 1 orders row has a blank customer: never matched.",
        "info: 3 customers rows not used.",
        "info: customers totals change: limit 1,151 → 700 (39% less). Its rows repeat per match.",
        "info: 1 customers row has a blank customer: never matched.",
    ]


def test_warnings_of_the_other_kinds_of_join(cur, busy):
    inner = said(joins.preview(cur, *busy, pairs("customer"), "inner"))
    assert inner[0] == "warn: customers has 2 rows for ann: 2 orders rows repeat (2 extra rows). Totals double-count."
    assert inner[1:3] == [
        "warn: orders totals change: amount 42 → 50 (19% more).",
        "warn: 3 orders rows unmatched in customers (50%): left out."]
    full = said(joins.preview(cur, *busy, pairs("customer"), "full"))
    assert "info: 3 customers rows unmatched in orders: added with blank orders columns." in full
    assert "info: customers totals change: limit 1,151 → 1,401 (22% more). Its rows repeat per match." in full
    assert said(joins.preview(cur, *busy, pairs("customer"), "left_only")) == [
        "info: 3 of 6 orders rows unmatched in customers (50%): the result.",
        'info: 1 more orders row matches ignoring capitals, spaces and punctuation ("Dee" and "dee").',
        "info: 1 orders row has a blank customer: never matched.",
    ]


def test_one_row_reads_as_one_row(cur):
    left = table(cur, "orders", {"customer": "VARCHAR", "amount": "DOUBLE"}, [("ann", 10.0), ("cy", 1.0)])
    right = table(cur, "customers", {"customer": "VARCHAR", "limit": "BIGINT"}, [("ann", 100), ("eve", 400)])
    assert said(joins.preview(cur, left, right, pairs("customer"), "left")) == [
        "warn: 1 orders row unmatched in customers (50%): customers columns stay blank.",
        "info: 1 customers row not used.",
        "info: customers totals change: limit 500 → 100 (80% less).",
    ]
    assert said(joins.preview(cur, left, right, pairs("customer"), "inner"))[:2] == [
        "warn: 1 orders row unmatched in customers (50%): left out.",
        "warn: orders totals change: amount 11 → 10 (9.1% less)."]
    assert said(joins.preview(cur, left, right, pairs("customer"), "full"))[1] == (
        "info: 1 customers row unmatched in orders: added with blank orders columns.")
    assert said(joins.preview(cur, left, right, pairs("customer"), "left_only")) == [
        "info: 1 of 2 orders rows unmatched in customers (50%): the result."]
    twice = table(cur, "customers", {"customer": "VARCHAR", "limit": "BIGINT"}, [("ann", 100), ("ann", 400)])
    assert said(joins.preview(cur, left, twice, pairs("customer"), "inner"))[0].startswith(
        "warn: customers has 2 rows for ann: 1 orders row repeats (1 extra row).")


def test_nothing_matching_and_everything_matching(cur):
    left = table(cur, "orders", {"cust": "VARCHAR", "n": "BIGINT"}, [("1", 1), ("2", 2)])
    right = table(cur, "customers", {"id": "VARCHAR"}, [("a",), ("b",)])
    check = "Check that cust and id hold the same kind of value."
    assert said(joins.preview(cur, left, right, pairs("cust=id"), "left"))[0] == (
        f"warn: No orders row matches customers: every customers column stays blank. {check}")
    assert said(joins.preview(cur, left, right, pairs("cust=id"), "inner"))[:2] == [
        f"warn: No orders row matches customers: the result is empty. {check}",
        "warn: orders totals change: n 3 → 0 (100% less)."]
    assert said(joins.preview(cur, left, right, pairs("cust=id"), "left_only")) == [
        f"warn: No orders row matches customers: the result is all of orders. {check}"]
    same = table(cur, "customers", {"id": "VARCHAR"}, [("1",), ("2",)])
    for how in ("left", "inner", "full"):
        assert said(joins.preview(cur, left, same, pairs("cust=id"), how)) == []
    assert said(joins.preview(cur, left, same, pairs("cust=id"), "left_only")) == [
        "info: Every orders row matches customers: the result is empty."]


def test_many_repeated_keys_are_summed_up_with_examples(cur):
    left = table(cur, "orders", {"k": "VARCHAR", "n": "BIGINT"}, [(str(i), 1) for i in range(10)])
    right = table(cur, "lines", {"k": "VARCHAR", "w": "BIGINT"}, [(str(i % 5), 1) for i in range(15)])
    p = joins.preview(cur, left, right, pairs("k"))
    assert said(p)[0] == (
        "warn: lines has up to 3 rows for 5 keys (0, 1, 2 and 2 more): 10 more rows than orders. Totals double-count.")
    assert [r["key"] for r in p["right"]["repeats"]] == [["0"], ["1"], ["2"], ["3"], ["4"]]
    assert p["right"]["repeated_keys"] == 5 and p["right"]["max_rows_per_key"] == 3


def test_big_changes_small_shares_and_large_numbers_read_well(cur):
    left = table(cur, "sales", {"k": "VARCHAR", "revenue": "DOUBLE", "units": "BIGINT"},
                 [("a", 1234567.891, 3)] + [(f"x{i}", 0.0, 0) for i in range(1199)])
    right = table(cur, "weights", {"k": "VARCHAR"}, [("a",)] * 12)
    p = joins.preview(cur, left, right, pairs("k"))
    assert said(p)[1] == "warn: sales totals change: revenue 1,234,567.89 → 14,814,814.69 (12×), units 3 → 36 (12×)."
    assert said(p)[2] == "warn: 1,199 sales rows unmatched in weights (more than 99.9%): weights columns stay blank."
    assert p["totals"][0] == {"column": "revenue", "side": "left", "before": 1234567.891, "after": 14814814.692}
    few = table(cur, "weights", {"k": "VARCHAR"}, [("a",)] + [(f"x{i}",) for i in range(1198)])
    assert said(joins.preview(cur, left, few, pairs("k"), "inner"))[0] == (
        "warn: 1 sales row unmatched in weights (less than 0.1%): left out.")


def test_no_word_the_product_never_uses(cur, busy):
    results = [joins.preview(cur, *busy, pairs("customer"), how, match) for how in ("left", "inner", "full", "left_only") for match in ("exact", "loose")]
    left = table(cur, "sales", {"code": "VARCHAR", "day": "DATE", "store": "VARCHAR"}, [("00123", "2026-01-01", "Kestrel Logisitcs"), ("N/A", None, "Store 12")] * 3)
    right = table(cur, "products", {"code": "BIGINT", "day": "TIMESTAMP", "store": "VARCHAR", "price": "DOUBLE"},
                  [(123, "2026-01-01 00:00:00", "Kestrel Logistics", 1.0), (123, "2026-01-02 00:00:00", "Store 13", 2.0)])
    for on in (pairs("code"), pairs("day"), pairs("store"), pairs("code", "store")):
        results += [joins.preview(cur, left, right, on, how, match) for how in ("left", "full") for match in ("exact", "loose")]
    results += [joins.suggest(cur, left["table"], left["columns"], right["table"], right["columns"]),
                joins.suggest(cur, busy[0]["table"], busy[0]["columns"], busy[1]["table"], busy[1]["columns"])]
    texts = [(path, text) for result in results for path, text in readable(result)]
    assert len(texts) > 150
    for path, text in texts:
        for word in BANNED:
            assert not re.search(rf"\b{re.escape(word)}s?\b", text, re.IGNORECASE), (path, text)
    sentences = [text for path, text in texts if ".message" in path or path.endswith((".why", ".says"))]
    assert len(sentences) > 60
    for sentence in sentences:  # whole sentences that name the tables or columns they are about
        assert sentence.endswith(".") and sentence == sentence.strip() and "  " not in sentence, sentence
        assert re.search(r"orders|customers|sales|products|code|day|store|customer|limit|amount|price", sentence), sentence


# ---- when one part cannot be done --------------------------------------------------------------


def refused(*_args, **_kwargs):
    raise duckdb.InvalidInputException("the database refused this part")


@pytest.fixture
def pieces(cur):
    """A join that uses every optional part: unmatched keys, repeated keys, an add-up table."""
    left = table(cur, "orders", {"customer": "VARCHAR", "amount": "DOUBLE"}, [("ann", 10.0), ("ann", 5.0), ("Bob", 20.0), ("cy", 1.0)])
    right = table(cur, "customers", {"customer": "VARCHAR", "limit": "BIGINT"}, [("ann", 100), ("ann", 150), ("bob", 200), ("eve", 400)])
    return left, right


COUNTS = ("rows", "key_blank", "key_distinct", "key_unique", "matched_rows", "unmatched_rows", "unmatched_keys", "repeated_keys", "max_rows_per_key")


def same_numbers(p, whole):
    assert all(p[name] == whole[name] for name in ("result_rows", "result_rows_by_how", "relationship", "totals", "match_gain"))
    assert all(p[side][name] == whole[side][name] for side in ("left", "right") for name in COUNTS)


@pytest.mark.parametrize("part, sentences", [
    ("_unmatched", ["The orders keys with no match could not be listed.", "The customers keys with no match could not be listed."]),
    ("_repeats", ["The repeated keys of orders could not be listed.", "The repeated keys of customers could not be listed."]),
    ("_add_up_fix", ["No table that adds up customers could be put together."]),
    ("_spellings", []),
])
def test_a_part_that_fails_does_not_take_the_counts_down(cur, pieces, monkeypatch, part, sentences):
    whole = joins.preview(cur, *pieces, pairs("customer"), "left", "loose")
    assert four(whole["result_rows_by_how"]) == {"left": 6, "inner": 5, "full": 7, "left_only": 1} and whole["relationship"] == "many-to-many"
    monkeypatch.setattr(joins, part, refused)
    p = joins.preview(cur, *pieces, pairs("customer"), "left", "loose")
    same_numbers(p, whole)
    assert [w for w in p["warnings"] if w not in whole["warnings"]][-len(sentences):] == [
        {"level": "info", "message": sentence} for sentence in sentences]  # said last, as a note
    if part == "_unmatched":
        assert whole["left"]["unmatched"][0]["key"] == ["cy"]
        assert p["left"]["unmatched"] == [] and p["left"]["unmatched_keys"] == 1  # counted, not listed
    if part == "_repeats":
        assert p["right"]["repeats"] == [] and p["right"]["repeated_keys"] == 1
        assert p["warnings"][0]["message"].startswith("customers has up to 2 rows for 1 key: 2 more rows than orders.")
    if part == "_add_up_fix":
        assert p["fix"] is None and whole["fix"] is not None
    if part == "_spellings":  # the filters state the key itself instead of listing its spellings
        assert whole["left"]["repeats"][0]["show"] == {"col": "customer", "op": "=", "value": "ann"}
        assert set(p["left"]["repeats"][0]["show"]) == {"sql"}
        assert p["warnings"] == whole["warnings"]
    assert cur.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name LIKE '\\_\\_joins%' ESCAPE '\\'").fetchone()[0] == 0


def test_totals_that_cannot_be_added_up_do_not_take_the_counts_down(cur, pieces, monkeypatch):
    whole = joins.preview(cur, *pieces, pairs("customer"))
    monkeypatch.setattr(joins, "_number_sql", lambda column: "CAST('not a number' AS BIGINT)")
    p = joins.preview(cur, *pieces, pairs("customer"))
    assert four(p["result_rows_by_how"]) == {"left": 6, "inner": 4, "full": 8, "left_only": 2} == four(whole["result_rows_by_how"])
    assert p["left"] == whole["left"] and p["right"] == whole["right"] and p["relationship"] == whole["relationship"]
    assert p["totals"] == [] and whole["totals"] != []
    assert p["warnings"][-1] == {"level": "info", "message": "The totals of the number columns could not be checked for this join."}
    assert p["fix"] == whole["fix"]


def test_whole_numbers_too_large_to_add_up_exactly_are_added_as_decimals(cur):
    huge = 170141183460469231731687303715884105727  # the largest HUGEINT: two of them do not fit in one
    left = table(cur, "l", {"k": "VARCHAR", "giant": "HUGEINT", "wide": "UBIGINT"}, [("a", huge, 2**64 - 1), ("a", huge, 2**64 - 1), ("b", 1, 1)])
    right = table(cur, "r", {"k": "VARCHAR"}, [("a",), ("a",)])
    p = joins.preview(cur, left, right, pairs("k"))
    totals = {t["column"]: (t["before"], t["after"]) for t in p["totals"]}
    assert totals["giant"] == (pytest.approx(2.0 * huge), pytest.approx(4.0 * huge))
    assert totals["wide"] == (pytest.approx(2.0 * (2**64 - 1) + 1), pytest.approx(4.0 * (2**64 - 1) + 1))
    assert p["result_rows"] == 5 and not [w for w in p["warnings"] if "could not" in w["message"]]


def test_being_cancelled_is_not_swallowed(cur, pieces, monkeypatch):
    def cancelled(*_args, **_kwargs):
        raise duckdb.InterruptException("Interrupted!")

    for part in ("_unmatched", "_repeats", "_add_up_fix", "_spellings", "_counts"):
        with monkeypatch.context() as patch:
            patch.setattr(joins, part, cancelled)
            with pytest.raises(duckdb.InterruptException):
                joins.preview(cur, *pieces, pairs("customer"), "left", "loose")
        assert cur.execute("SELECT count(*) FROM duckdb_tables() WHERE table_name LIKE '\\_\\_joins%' ESCAPE '\\'").fetchone()[0] == 0
    assert joins.preview(cur, *pieces, pairs("customer"))["result_rows"] == 6  # the cursor is fine afterwards
