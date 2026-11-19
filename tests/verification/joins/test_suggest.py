"""app.joins.suggest: which columns two tables can be joined on.

Score = 0.5 * name similarity + 0.5 * share of the smaller side's values found in the other
(values compared loosely, on at most 5,000 different values); same-name pairs first; text and
whole-number columns only; a two-column key when no single pair identifies a row; nothing
below 0.3.
"""

from __future__ import annotations

import time

import duckdb
import pytest

from app import joins
from app.sqlutil import qi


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
    """A table as the engine materializes it (visible columns + __rid + __ord); returns
    (table reference, visible columns) as suggest() takes them. `columns` is {name: DuckDB type}."""
    spec = ", ".join(f"{qi(column)} {kind}" for column, kind in columns.items())
    cur.execute(f"CREATE OR REPLACE TABLE {qi(name)} ({spec}, __rid VARCHAR, __ord BIGINT)")
    if rows:
        marks = ", ".join("?" * (len(columns) + 2))
        cur.executemany(f"INSERT INTO {qi(name)} VALUES ({marks})", [[*row, str(i + 1), i + 1] for i, row in enumerate(rows)])
    return qi(name), [{"name": c, "type": t} for c, t in columns.items()]


def keys(found):
    return [tuple(map(tuple, s["pairs"])) if "pairs" in s else (s["left"], s["right"]) for s in found]


def test_same_name_pairs_come_first_then_pairs_whose_values_overlap(cur):
    left = table(cur, "orders", {"buyer": "VARCHAR", "customer_id": "VARCHAR", "region": "VARCHAR", "amount": "DOUBLE"},
                 [(f"Name {i % 40}", f"C{i % 40}", "NS"[i % 2], 1.0) for i in range(200)])
    right = table(cur, "customers", {"client": "VARCHAR", "Customer ID": "VARCHAR", "area": "VARCHAR", "score": "DOUBLE"},
                  [(f"Name {i}", f"C{i}", "NSE"[i % 3], 2.0) for i in range(50)])
    found = joins.suggest(cur, *left, *right)
    assert keys(found) == [("customer_id", "Customer ID"), ("buyer", "client")]
    same, overlap = found
    assert same == {
        "left": "customer_id", "right": "Customer ID", "score": 1.0, "overlap": 1.0, "same_name": True, "unique": "right",
        "why": "Same name. All 40 customer_id values on the left are in Customer ID on the right. "
               "Customer ID on the right: one row per value.",
    }  # the same name ignoring capitals, spaces and underscores
    assert overlap == {
        "left": "buyer", "right": "client", "score": 0.5, "overlap": 1.0, "same_name": False, "unique": "right",
        "why": "All 40 buyer values are in client. client: one row per value.",
    }  # region and area share N and S too, but neither tells rows apart: not a key


def test_a_same_name_pair_leads_even_with_a_lower_score(cur):
    left = table(cur, "a", {"code": "VARCHAR", "site code": "VARCHAR"}, [(f"x{i}", f"r{i}") for i in range(20)])
    right = table(cur, "b", {"Code": "VARCHAR", "site": "VARCHAR"}, [(f"x{i + 16}", f"r{i}") for i in range(20)])
    found = joins.suggest(cur, *left, *right)
    assert keys(found) == [("code", "Code"), ("site code", "site")]
    assert found[0]["score"] == 0.6 and found[0]["overlap"] == 0.2  # 0.5 * 1 + 0.5 * 4/20
    assert found[1]["score"] > 0.85 and found[1]["overlap"] == 1.0  # most of the name and every value: still second
    assert found[0]["why"] == (
        "Same name. 4 of 20 code values on the left are in Code on the right (20%). One row per value on both sides.")


@pytest.mark.parametrize("shared, score", [(10, 0.5), (8, 0.4), (6, 0.3), (5, None), (0, None)])
def test_the_score_is_half_names_half_values_and_nothing_scores_below_0_3(cur, shared, score):
    left = table(cur, "a", {"alpha": "VARCHAR"}, [(f"v{i}",) for i in range(10)])
    right = table(cur, "b", {"beta": "VARCHAR"}, [(f"v{i}",) for i in range(10 - shared, 40)])
    found = joins.suggest(cur, *left, *right)
    if score is None:
        assert found == []
    else:  # unrelated names (0), `shared` of the 10 values of the smaller side
        assert [(s["left"], s["right"], s["score"], s["overlap"]) for s in found] == [("alpha", "beta", score, shared / 10)]


def test_the_share_is_of_the_side_with_fewer_values_whichever_side_that_is(cur):
    small = table(cur, "small", {"k": "VARCHAR"}, [(f"v{i}",) for i in range(4)])
    large = table(cur, "large", {"k": "VARCHAR"}, [(f"v{i}",) for i in range(2, 100)])
    for left, right, where in ((small, large, "left"), (large, small, "right")):
        (found,) = joins.suggest(cur, *left, *right)
        assert found["overlap"] == 0.5 and found["score"] == 0.75
        other = "right" if where == "left" else "left"
        assert found["why"].startswith(f"Same name. 2 of 4 k values on the {where} are in k on the {other} (50%).")


def test_only_text_and_whole_number_columns_are_keys(cur):
    rows = [(i, float(i), f"2026-01-{i + 1:02d}", f"2026-01-{i + 1:02d} 08:00:00", i % 2 == 0, f"k{i}") for i in range(20)]
    kinds = {"n": "BIGINT", "price": "DOUBLE", "day": "DATE", "at": "TIMESTAMP", "flag": "BOOLEAN", "k": "VARCHAR"}
    left, right = table(cur, "a", kinds, rows), table(cur, "b", kinds, rows)
    assert keys(joins.suggest(cur, *left, *right)) == [("n", "n"), ("k", "k")]
    only = {"price": "DOUBLE", "day": "DATE", "at": "TIMESTAMP", "flag": "BOOLEAN"}
    left, right = table(cur, "a", only, [r[1:5] for r in rows]), table(cur, "b", only, [r[1:5] for r in rows])
    assert joins.suggest(cur, *left, *right) == []


def test_whole_numbers_need_names_that_say_something(cur):
    left = table(cur, "a", {"qty": "BIGINT", "store_no": "BIGINT"}, [(i, i) for i in range(50)])
    right = table(cur, "b", {"rank": "BIGINT", "Store Number": "BIGINT"}, [(i, i) for i in range(50)])
    found = joins.suggest(cur, *left, *right)  # 1, 2, 3 ... is in every numbered column: qty = rank is an accident
    assert keys(found) == [("store_no", "Store Number")]
    assert found[0]["overlap"] == 1.0 and 0.6 < found[0]["score"] < 1.0


def test_values_are_compared_loosely(cur):
    left = table(cur, "a", {"site": "VARCHAR"}, [("Reno NV",), ("MEMPHIS  TN",), ("dallas-tx",), ("Reno NV",), (None,), ("",)])
    right = table(cur, "b", {"location": "VARCHAR"}, [("Reno, NV",), ("Memphis TN",), ("Dallas TX",), ("Boise ID",), ("  ",)])
    (found,) = joins.suggest(cur, *left, *right)
    assert (found["left"], found["right"], found["overlap"], found["unique"]) == ("site", "location", 1.0, "right")
    assert found["why"] == "All 3 site values are in location. location: one row per value."  # blanks are not values


def test_text_keys_against_number_keys(cur):
    left = table(cur, "orders", {"product": "VARCHAR"}, [(str(i % 30),) for i in range(90)])
    right = table(cur, "products", {"Product": "BIGINT", "label": "VARCHAR"}, [(i, f"p{i}") for i in range(30)])
    (found,) = joins.suggest(cur, *left, *right)
    assert (found["left"], found["right"], found["score"], found["unique"]) == ("product", "Product", 1.0, "right")


def test_at_most_5000_different_values_are_looked_up(cur):
    cur.execute("CREATE TABLE big1 AS SELECT 'ID' || CAST(i AS VARCHAR) AS order_ref, CAST(i AS VARCHAR) AS __rid, i AS __ord FROM range(20000) t(i)")
    cur.execute("CREATE TABLE big2 AS SELECT 'ID' || CAST(i * 2 AS VARCHAR) AS ref, CAST(i AS VARCHAR) AS __rid, i AS __ord FROM range(20000) t(i)")
    (found,) = joins.suggest(cur, "big1", [{"name": "order_ref", "type": "VARCHAR"}], "big2", [{"name": "ref", "type": "VARCHAR"}])
    assert found["overlap"] == pytest.approx(0.5, abs=0.03)  # half of them are there; 5,000 were looked up among all 20,000
    assert found["why"].endswith("of 5,000 order_ref values checked are in ref. One row per value on both sides.")
    again = joins.suggest(cur, "big1", [{"name": "order_ref", "type": "VARCHAR"}], "big2", [{"name": "ref", "type": "VARCHAR"}])
    assert again == [found]  # the same 5,000 every time


def test_two_columns_when_no_single_pair_identifies_a_row(cur):
    left = table(cur, "sales", {"store": "VARCHAR", "week": "VARCHAR", "units": "BIGINT"}, [(f"S{i % 5}", f"W{i % 8}", i) for i in range(200)])
    right = table(cur, "targets", {"store": "VARCHAR", "week": "VARCHAR", "target": "BIGINT"}, [(f"S{s}", f"W{w}", 1) for s in range(5) for w in range(8)])
    found = joins.suggest(cur, *left, *right)
    assert found == [{
        "pairs": [["store", "store"], ["week", "week"]], "score": 1.0, "overlap": 1.0, "same_name": True, "unique": "right",
        "why": "store and week together identify a row on the right: 40 pairs in 40 rows.",
    }]
    p = joins.preview(cur, {"name": "sales", "table": left[0], "columns": left[1]}, {"name": "targets", "table": right[0], "columns": right[1]},
                      [{"left": a, "right": b} for a, b in found[0]["pairs"]])
    assert p["relationship"] == "many-to-one" and p["result_rows"] == 200  # the suggested key does not multiply rows


def test_a_date_can_be_the_second_half_of_a_key_never_a_key_alone(cur):
    days = [f"2026-03-{d:02d}" for d in range(1, 11)]
    left = table(cur, "shipments", {"ship_date": "DATE", "origin_dc": "VARCHAR", "units": "BIGINT"},
                 [(days[i % 10], f"DC{i % 4}", i) for i in range(400)])
    right = table(cur, "dc_daily", {"dc": "VARCHAR", "date": "DATE", "capacity": "BIGINT"}, [(f"DC{d}", day, 100) for d in range(4) for day in days])
    found = joins.suggest(cur, *left, *right)
    assert keys(found) == [(("origin_dc", "dc"), ("ship_date", "date"))]  # the date comes second, whatever the column order
    assert found[0]["unique"] == "right" and found[0]["score"] == 0.75
    assert found[0]["why"] == "dc and date together identify a row on the right: 40 pairs in 40 rows."
    alone = joins.suggest(cur, left[0], left[1][:1], right[0], right[1][1:2])
    assert alone == []


def test_when_nothing_identifies_a_row_the_best_named_pair_is_offered_with_a_warning(cur):
    left = table(cur, "shipments", {"origin_dc": "VARCHAR", "flag": "VARCHAR"}, [(f"DC{i % 4}", "YN"[i % 2]) for i in range(40)])
    right = table(cur, "dc_daily", {"dc": "VARCHAR", "open": "VARCHAR"}, [(f"DC{i % 4}", "YN"[i % 2]) for i in range(24)])
    found = joins.suggest(cur, *left, *right)
    assert found == [{
        "left": "origin_dc", "right": "dc", "score": 0.75, "overlap": 1.0, "same_name": False, "unique": None,
        "why": "All 4 origin_dc values are in dc. Rows would multiply: add a second pair of columns.",
    }]  # flag and open share Y and N, but their names have nothing in common: not offered


def test_limit_and_empty_inputs(cur):
    kinds = {f"k{i}": "VARCHAR" for i in range(8)}
    rows = [tuple(f"{c}-{i}" for c in range(8)) for i in range(30)]
    left, right = table(cur, "a", kinds, rows), table(cur, "b", kinds, rows)
    assert keys(joins.suggest(cur, *left, *right)) == [(f"k{i}", f"k{i}") for i in range(6)]  # six, in column order
    assert len(joins.suggest(cur, *left, *right, limit=2)) == 2
    assert joins.suggest(cur, *left, *right, limit=0) == []
    empty = table(cur, "empty", kinds, [])
    blank = table(cur, "blank", kinds, [(None,) * 8, ("",) * 8, (" ",) * 8])
    for other in (empty, blank):
        assert joins.suggest(cur, *left, *other) == [] and joins.suggest(cur, *other, *left) == []
    assert joins.suggest(cur, left[0], [], right[0], right[1]) == []
    assert joins.suggest(cur, *empty, *empty) == []


def test_every_suggestion_has_the_documented_shape(cur):
    left = table(cur, "sales", {"store": "VARCHAR", "week": "VARCHAR", "sku": "VARCHAR"}, [(f"S{i % 5}", f"W{i % 8}", f"sku{i % 50}") for i in range(200)])
    right = table(cur, "targets", {"store": "VARCHAR", "week": "VARCHAR", "SKU": "VARCHAR"}, [(f"S{i % 5}", f"W{i // 5}", f"sku{i}") for i in range(40)])
    found = joins.suggest(cur, *left, *right)
    assert len(found) == 2
    for s in found:
        assert 0.3 <= s["score"] <= 1.0 and 0.0 <= s["overlap"] <= 1.0
        assert isinstance(s["why"], str) and s["why"].endswith(".") and isinstance(s["same_name"], bool)
        assert s["unique"] in ("left", "right", "both", None)
        if "pairs" in s:
            assert set(s) == {"pairs", "score", "overlap", "same_name", "unique", "why"}
            assert len(s["pairs"]) == 2 and all(len(pair) == 2 for pair in s["pairs"])
        else:
            assert set(s) == {"left", "right", "score", "overlap", "same_name", "unique", "why"}
    assert found == sorted(found, key=lambda s: (not s["same_name"], -s["score"]))


def test_a_sample_with_nothing_in_common_says_none(cur):
    cur.execute("CREATE TABLE big1 AS SELECT 'L' || CAST(i AS VARCHAR) AS id, CAST(i AS VARCHAR) AS __rid, i AS __ord FROM range(8000) t(i)")
    cur.execute("CREATE TABLE big2 AS SELECT 'R' || CAST(i AS VARCHAR) AS id, CAST(i AS VARCHAR) AS __rid, i AS __ord FROM range(9000) t(i)")
    (found,) = joins.suggest(cur, "big1", [{"name": "id", "type": "VARCHAR"}], "big2", [{"name": "id", "type": "VARCHAR"}])
    assert (found["score"], found["overlap"], found["same_name"]) == (0.5, 0.0, True)
    assert found["why"] == "Same name. None of 5,000 id values checked on the left are in id on the right. One row per value on both sides."


def test_single_pairs_survive_a_two_column_search_that_fails(cur, monkeypatch):
    left = table(cur, "sales", {"sku": "VARCHAR", "store": "VARCHAR", "week": "VARCHAR"}, [(f"sku{i % 50}", f"S{i % 5}", f"W{i % 8}") for i in range(200)])
    right = table(cur, "items", {"SKU": "VARCHAR", "store": "VARCHAR", "week": "VARCHAR"}, [(f"sku{i}", f"S{i % 5}", f"W{i % 8}") for i in range(40)])
    whole = joins.suggest(cur, *left, *right)
    assert keys(whole) == [("sku", "SKU"), (("store", "store"), ("week", "week"))]

    def refused(*_args, **_kwargs):
        raise duckdb.InvalidInputException("the database refused this part")

    def cancelled(*_args, **_kwargs):
        raise duckdb.InterruptException("Interrupted!")

    monkeypatch.setattr(joins, "_two_column_keys", refused)
    assert joins.suggest(cur, *left, *right) == whole[:1]
    monkeypatch.setattr(joins, "_two_column_keys", cancelled)
    with pytest.raises(duckdb.InterruptException):  # being cancelled is not a failure to hide
        joins.suggest(cur, *left, *right)


def test_the_clean_up_of_values_runs_once_per_value_not_once_per_row(cur):
    """DuckDB moves a filter on the cleaned value below the GROUP BY; the clean-up then runs on every
    row. A column with 7 values in a million rows must cost about what counting its values costs."""
    cur.execute("CREATE TABLE wide AS SELECT 'label ' || CAST(i % 7 AS VARCHAR) AS label, CAST(i AS VARCHAR) AS __rid, i AS __ord FROM range(1000000) t(i)")

    def best(sql):
        taken = []
        for _ in range(5):
            started = time.perf_counter()
            cur.execute(sql).fetchall()
            taken.append(time.perf_counter() - started)
        return min(taken)

    plain = best("SELECT label, count(*) FROM wide GROUP BY 1")
    cleaned = best(joins._values_sql("wide", [{"name": "label"}]))
    assert cleaned < 10 * plain + 0.02, (cleaned, plain)  # it was 40 times as slow
