"""app.joins.preview, part 1: every count and total against a join that is actually run.

Three independent witnesses: the join executed in DuckDB on the same text keys the join table
uses (`executed`), plain SQL per side written with EXISTS instead of the module's FULL JOIN
(`counted`), and for exact matching a model in Python that never touches SQL (`by_hand`).
"""

from __future__ import annotations

import json
import random
from collections import Counter

import duckdb
import pytest

from app import joins
from app.errors import UserError
from app.sqlutil import qi

HOWS = ("left", "inner", "full", "left_only")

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
    """on-pairs from "left=right" or a name both sides share."""
    return [dict(zip(("left", "right"), name.split("=") if "=" in name else (name, name))) for name in names]


def condition(on, match):
    return " AND ".join(
        f"{joins.key_sql('l.' + qi(p['left']), match)} = {joins.key_sql('r.' + qi(p['right']), match)}" for p in on
    )


def executed(cur, left, right, on, how, match="exact", sums=()):
    """(rows, [sum of each `sums` item]) of the join as the join table runs it. A sums item is
    ("l" | "r", column)."""
    same = condition(on, match)
    if how == "left_only":
        source = f"{left['table']} l WHERE NOT EXISTS (SELECT 1 FROM {right['table']} r WHERE {same})"
    else:
        kind = {"left": "LEFT", "inner": "INNER", "full": "FULL"}[how]
        source = f"{left['table']} l {kind} JOIN {right['table']} r ON {same}"
    gone = "r" if how == "left_only" else None  # the right table's columns are not in that result
    wanted = ["count(*)", *("NULL" if side == gone else f"sum({side}.{qi(column)})" for side, column in sums)]
    rows, *totals = cur.execute(f"SELECT {', '.join(wanted)} FROM {source}").fetchone()
    return rows, totals


def counted(cur, side, other, keys, other_keys, match="exact"):
    """One side's numbers from plain SQL: no FULL JOIN, no per-key table."""
    mine = [joins.key_sql("a." + qi(k), match) for k in keys]
    theirs = [joins.key_sql("b." + qi(k), match) for k in other_keys]
    blank = " OR ".join(f"{k} IS NULL" for k in mine)
    partner = f"EXISTS (SELECT 1 FROM {other['table']} b WHERE {' AND '.join(f'{m} = {t}' for m, t in zip(mine, theirs))})"
    row = cur.execute(
        f"""SELECT count(*), count(*) FILTER (WHERE {blank}),
                   count(DISTINCT ({', '.join(mine)})) FILTER (WHERE NOT ({blank})),
                   count(*) FILTER (WHERE {partner}),
                   count(DISTINCT ({', '.join(mine)})) FILTER (WHERE NOT ({blank}) AND NOT {partner})
            FROM {side['table']} a"""
    ).fetchone()
    most = cur.execute(
        f"SELECT coalesce(max(n), 0) FROM (SELECT count(*) AS n FROM {side['table']} a WHERE NOT ({blank}) GROUP BY {', '.join(mine)})"
    ).fetchone()[0]
    names = ("rows", "key_blank", "key_distinct", "matched_rows", "unmatched_keys")
    return dict(zip(names, row)) | {"unmatched_rows": row[0] - row[3], "key_unique": most <= 1, "max_rows_per_key": most}


def by_hand(left_keys, right_keys):
    """Join arithmetic without SQL, for exact matching: keys are tuples of text, None = blank."""

    def filled(keys):
        return Counter(k for k in keys if all(part is not None and part.strip() for part in k))

    lk, rk = filled(left_keys), filled(right_keys)
    inner = sum(n * rk[k] for k, n in lk.items())
    l_matched = sum(n for k, n in lk.items() if k in rk)
    r_matched = sum(n for k, n in rk.items() if k in lk)
    l_alone, r_alone = len(left_keys) - l_matched, len(right_keys) - r_matched
    return {
        "by_how": {"left": inner + l_alone, "inner": inner, "full": inner + l_alone + r_alone, "left_only": l_alone},
        "left": {"rows": len(left_keys), "key_blank": len(left_keys) - sum(lk.values()), "key_distinct": len(lk),
                 "matched_rows": l_matched, "unmatched_rows": l_alone, "unmatched_keys": sum(k not in rk for k in lk)},
        "right": {"rows": len(right_keys), "key_blank": len(right_keys) - sum(rk.values()), "key_distinct": len(rk),
                  "matched_rows": r_matched, "unmatched_rows": r_alone, "unmatched_keys": sum(k not in lk for k in rk)},
        "relationship": {(True, True): "one-to-one", (False, True): "many-to-one", (True, False): "one-to-many",
                         (False, False): "many-to-many"}[(max(lk.values(), default=0) <= 1, max(rk.values(), default=0) <= 1)],
    }


def agrees_with_a_real_join(cur, left, right, on, match="exact"):
    """Every number of the preview equals what running the join gives, for every how. Returns the
    preview for how = left."""
    numbers = [("l", c["name"]) for c in left["columns"] if c["type"] in ("BIGINT", "DOUBLE")]
    numbers += [("r", c["name"]) for c in right["columns"] if c["type"] in ("BIGINT", "DOUBLE")]
    keys = {("l", p["left"]) for p in on} | {("r", p["right"]) for p in on}
    numbers = [n for n in numbers if n not in keys]
    before = {}
    for tag, side in (("l", left), ("r", right)):
        for _, column in (n for n in numbers if n[0] == tag):
            before[(tag, column)] = cur.execute(f"SELECT coalesce(sum({qi(column)}), 0) FROM {side['table']}").fetchone()[0]
    first = None
    for how in HOWS:
        p = joins.preview(cur, left, right, on, how, match)
        first = first or p
        json.dumps(p, allow_nan=False)  # plain data, ready to send
        rows, after = executed(cur, left, right, on, how, match, numbers)
        assert p["how"] == how and p["match"] == match
        assert p["result_rows"] == rows, how
        assert p["result_rows_by_how"][how] == rows, how
        assert set(p["result_rows_by_how"]) == set(joins.HOWS) > set(HOWS)
        for word, side, other in (("left", left, right), ("right", right, left)):
            mine = [pair[word] for pair in on]
            theirs = [pair["right" if word == "left" else "left"] for pair in on]
            expected = counted(cur, side, other, mine, theirs, match)
            assert {name: p[word][name] for name in expected} == expected, (how, word)
        moved = {}
        for (tag, column), total in zip(numbers, after):
            if how == "left_only" and tag == "r":
                continue
            total, start = total or 0, before[(tag, column)]
            if abs(total - start) > 0.005 * abs(start) + 1e-9:
                moved[("left" if tag == "l" else "right", column)] = (start, total)
        reported = {(t["side"], t["column"]): (t["before"], t["after"]) for t in p["totals"]}
        assert set(reported) == set(moved), how
        for name, (start, total) in moved.items():
            assert reported[name] == pytest.approx((start, total), rel=1e-9, abs=1e-6), (how, name)
    return first


# ---- the four kinds of relationship ------------------------------------------------------------

KINDS = {
    #                 left keys             right keys                 left  inner full left_only
    "one-to-one": (["a", "b", "c"], ["a", "b", "d"], (3, 2, 4, 1)),
    "many-to-one": (["a", "a", "b", "c"], ["a", "b", "d"], (4, 3, 5, 1)),
    "one-to-many": (["a", "b", "c"], ["a", "a", "b", "d"], (4, 3, 5, 1)),
    "many-to-many": (["a", "a", "b", "c"], ["a", "a", "a", "b", "d"], (8, 7, 9, 1)),
}


@pytest.mark.parametrize("kind", KINDS)
def test_every_relationship_kind_and_every_how(cur, kind):
    left_keys, right_keys, (n_left, n_inner, n_full, n_only) = KINDS[kind]
    left = table(cur, "orders", {"customer": "VARCHAR", "units": "BIGINT"}, [(k, 10) for k in left_keys])
    right = table(cur, "customers", {"customer": "VARCHAR", "credit": "DOUBLE"}, [(k, 2.5) for k in right_keys])
    p = agrees_with_a_real_join(cur, left, right, pairs("customer"))
    assert p["relationship"] == kind
    assert four(p["result_rows_by_how"]) == {"left": n_left, "inner": n_inner, "full": n_full, "left_only": n_only}
    assert p["left"]["key_unique"] is kind.startswith("one")
    assert p["right"]["key_unique"] is kind.endswith("one")
    hand = by_hand([(k,) for k in left_keys], [(k,) for k in right_keys])
    assert p["relationship"] == hand["relationship"] and four(p["result_rows_by_how"]) == hand["by_how"]
    assert p["left"]["unmatched"] == [
        {"key": ["c"], "rows": 1, "closest": None, "show": {"col": "customer", "op": "=", "value": "c"}}
    ]
    assert [u["key"] for u in p["right"]["unmatched"]] == [["d"]]


def test_the_shape_of_spec_7(cur):
    left = table(cur, "orders", {"customer": "VARCHAR", "units": "BIGINT"}, [("a", 1), ("b", 2)])
    right = table(cur, "customers", {"customer": "VARCHAR", "tier": "VARCHAR"}, [("a", "gold")])
    p = joins.preview(cur, left, right, pairs("customer"))
    assert {"left", "right", "relationship", "result_rows", "result_columns", "warnings"} <= set(p)
    assert {"totals", "fix", "match_gain", "how", "match", "result_rows_by_how"} <= set(p)
    for side in ("left", "right"):
        assert {"name", "rows", "key_blank", "key_distinct", "key_unique", "matched_rows", "unmatched_rows", "unmatched"} <= set(p[side])
    assert p["left"]["name"] == "orders" and p["right"]["name"] == "customers"
    assert p["how"] == "left" and p["match"] == "exact"  # the defaults
    assert all(set(w) == {"level", "message"} and w["level"] in ("warn", "info") for w in p["warnings"])
    assert p["ignore_case_gain"] == p["match_gain"]  # the name SPEC 7 first gave it


# ---- blank keys --------------------------------------------------------------------------------


def test_blank_keys_never_match_not_even_each_other(cur):
    left = table(cur, "orders", {"customer": "VARCHAR", "units": "BIGINT"},
                 [(None, 1), ("", 2), ("   ", 4), ("\t\n", 8), ("a", 16)])
    right = table(cur, "customers", {"customer": "VARCHAR", "tier": "BIGINT"}, [(None, 1), ("", 2), ("a", 4), (" ", 8)])
    p = agrees_with_a_real_join(cur, left, right, pairs("customer"))
    assert (p["left"]["key_blank"], p["right"]["key_blank"]) == (4, 3)
    assert (p["left"]["matched_rows"], p["left"]["unmatched_rows"], p["left"]["unmatched_keys"]) == (1, 4, 0)
    assert p["left"]["key_distinct"] == 1 and p["left"]["unmatched"] == []  # a blank is not a key
    assert four(p["result_rows_by_how"]) == {"left": 5, "inner": 1, "full": 8, "left_only": 4}
    assert p["relationship"] == "one-to-one"  # four blank rows do not make the key repeat
    assert p["left"]["blank_show"] == {"col": "customer", "op": "is_blank"}
    messages = [w["message"] for w in p["warnings"]]
    assert "4 orders rows have a blank customer: never matched." in messages
    assert "3 customers rows have a blank customer: never matched." in messages


def test_a_key_of_two_columns_is_blank_when_either_part_is(cur):
    left = table(cur, "a", {"dc": "VARCHAR", "region": "VARCHAR"}, [("Reno", "West"), ("Reno", None), (None, "West"), ("", "")])
    right = table(cur, "b", {"dc": "VARCHAR", "region": "VARCHAR"}, [("Reno", "West"), ("Reno", " ")])
    p = agrees_with_a_real_join(cur, left, right, pairs("dc", "region"))
    assert (p["left"]["key_blank"], p["right"]["key_blank"]) == (3, 1)
    assert four(p["result_rows_by_how"]) == {"left": 4, "inner": 1, "full": 5, "left_only": 3}
    assert p["left"]["blank_show"] == {"any": [{"col": "dc", "op": "is_blank"}, {"col": "region", "op": "is_blank"}]}
    assert p["right"]["blank_show"] == {"any": [{"col": "dc", "op": "is_blank"}, {"col": "region", "op": "is_blank"}]}


def test_tables_that_are_empty_all_blank_or_one_row(cur):
    empty = table(cur, "empty", {"k": "VARCHAR", "n": "BIGINT"}, [])
    blank = table(cur, "blank", {"k": "VARCHAR", "n": "BIGINT"}, [(None, 1), ("", 2), (" ", 3)])
    one = table(cur, "one", {"k": "VARCHAR", "n": "BIGINT"}, [("a", 7)])
    for left, right in ((empty, empty), (empty, one), (one, empty), (blank, blank), (blank, one), (one, blank), (one, one)):
        for match in ("exact", "loose"):
            p = agrees_with_a_real_join(cur, left, right, pairs("k"), match)
            assert p["relationship"] == "one-to-one" and p["fix"] is None and p["match_gain"] == 0
    p = joins.preview(cur, empty, one, pairs("k"), "inner")
    assert p["result_rows"] == 0 and p["left"]["unmatched"] == [] and p["right"]["unmatched"][0]["key"] == ["a"]
    assert joins.preview(cur, one, one, pairs("k"))["warnings"] == []  # a clean join has nothing to say


# ---- two-column keys ---------------------------------------------------------------------------


def test_two_column_keys(cur):
    left = table(cur, "shipments", {"dc": "VARCHAR", "region": "VARCHAR", "units": "BIGINT"}, [
        ("Reno", "West", 5), ("Reno", "West", 7), ("Reno", "East", 1), ("Memphis", "West", 2), ("Dallas", "East", 3)])
    right = table(cur, "lanes", {"origin": "VARCHAR", "dest": "VARCHAR", "days": "BIGINT"}, [
        ("Reno", "West", 2), ("Reno", "East", 5), ("Memphis", "East", 3), ("West", "Reno", 9)])
    on = pairs("dc=origin", "region=dest")
    p = agrees_with_a_real_join(cur, left, right, on)
    assert p["left"]["key"] == ["dc", "region"] and p["right"]["key"] == ["origin", "dest"]
    assert p["relationship"] == "many-to-one"
    assert (p["left"]["key_distinct"], p["left"]["matched_rows"], p["left"]["unmatched_keys"]) == (4, 3, 2)
    assert four(p["result_rows_by_how"]) == {"left": 5, "inner": 3, "full": 7, "left_only": 2}
    # both parts must agree: Memphis + West is not Memphis + East, and West + Reno is not Reno + West
    assert [(u["key"], u["rows"]) for u in p["left"]["unmatched"]] == [(["Dallas", "East"], 1), (["Memphis", "West"], 1)]
    assert [u["key"] for u in p["right"]["unmatched"]] == [["Memphis", "East"], ["West", "Reno"]]
    assert p["left"]["unmatched"][0]["show"] == {
        "all": [{"col": "dc", "op": "=", "value": "Dallas"}, {"col": "region", "op": "=", "value": "East"}]}
    hand = by_hand([r[:2] for r in [("Reno", "West"), ("Reno", "West"), ("Reno", "East"), ("Memphis", "West"), ("Dallas", "East")]],
                   [("Reno", "West"), ("Reno", "East"), ("Memphis", "East"), ("West", "Reno")])
    assert four(p["result_rows_by_how"]) == hand["by_how"]


def test_the_same_column_may_serve_in_two_pairs(cur):
    left = table(cur, "a", {"x": "VARCHAR", "y": "VARCHAR"}, [("1", "1"), ("1", "2"), ("2", "2")])
    right = table(cur, "b", {"k": "VARCHAR"}, [("1",), ("2",), ("3",)])
    p = agrees_with_a_real_join(cur, left, right, pairs("x=k", "y=k"))
    assert four(p["result_rows_by_how"]) == {"left": 3, "inner": 2, "full": 4, "left_only": 1}
    assert p["right"]["key"] == ["k", "k"]


# ---- totals ------------------------------------------------------------------------------------


def test_totals_guard_on_a_join_that_multiplies(cur):
    left = table(cur, "orders", {"order_id": "VARCHAR", "units": "BIGINT", "amount": "DOUBLE", "steady": "BIGINT"},
                 [("A", 10, 100.0, 0), ("B", 20, 250.5, 0), ("C", 30, 49.5, 0)])
    right = table(cur, "payments", {"order_id": "VARCHAR", "paid": "DOUBLE"}, [("A", 60.0), ("A", 40.0), ("B", 250.5)])
    p = agrees_with_a_real_join(cur, left, right, pairs("order_id"))
    assert p["relationship"] == "one-to-many" and p["result_rows"] == 4
    assert p["totals"] == [
        {"column": "amount", "side": "left", "before": 400.0, "after": 500.0},
        {"column": "units", "side": "left", "before": 60, "after": 70},
    ]  # steady adds up to 0 before and after, and the payments total is conserved: neither is listed
    warned = [w["message"] for w in p["warnings"] if w["level"] == "warn"]
    assert warned[0] == "payments has 2 rows for A: 1 more row than orders. Totals double-count."
    assert warned[1] == "orders totals change: amount 400 → 500 (25% more), units 60 → 70 (17% more)."
    inner = joins.preview(cur, left, right, pairs("order_id"), "inner")
    assert {(t["column"], t["before"], t["after"]) for t in inner["totals"]} == {("amount", 400.0, 450.5), ("units", 60, 40)}


def test_totals_guard_is_quiet_within_half_a_percent(cur):
    rows = [(str(i), 1000) for i in range(1000)]
    left = table(cur, "sales", {"id": "VARCHAR", "amount": "BIGINT"}, rows)
    right = table(cur, "dims", {"id": "VARCHAR", "weight": "BIGINT"}, [(str(i), 1) for i in range(996)])
    p = joins.preview(cur, left, right, pairs("id"), "inner")  # loses 4 of 1,000 rows = 0.4% of amount
    assert p["result_rows"] == 996 and p["totals"] == []
    cur.execute(f"DELETE FROM {right['table']} WHERE id IN ('994', '995')")
    p = joins.preview(cur, left, right, pairs("id"), "inner")  # now 0.6%
    assert p["totals"] == [{"column": "amount", "side": "left", "before": 1_000_000, "after": 994_000}]


def test_totals_skip_keys_and_text_and_survive_blanks_and_huge_numbers(cur):
    big = 2**60
    left = table(cur, "l", {"id": "BIGINT", "big": "BIGINT", "some": "DOUBLE", "label": "VARCHAR"},
                 [(1, big, None, "x"), (1, big, 1.5, "y"), (2, big, float("nan"), "z")])
    right = table(cur, "r", {"id": "BIGINT", "factor": "DOUBLE"}, [(1, 2.0), (1, 3.0)])
    p = joins.preview(cur, left, right, pairs("id"))
    totals = {(t["side"], t["column"]): (t["before"], t["after"]) for t in p["totals"]}
    assert set(totals) == {("left", "big"), ("left", "some"), ("right", "factor")}  # never id (a key) or label (text)
    assert totals[("left", "big")] == (pytest.approx(3.0 * big), pytest.approx(5.0 * big))  # beyond BIGINT, no overflow
    assert totals[("left", "some")] == (1.5, 3.0)  # the blank and the not-a-number cell add nothing
    assert totals[("right", "factor")] == (5.0, 10.0)


# ---- random tables -----------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(6))
def test_random_tables_agree_with_a_real_join_and_with_arithmetic_by_hand(cur, seed):
    rng = random.Random(seed)
    values = ["a", "b", "c", "d", "A", "b ", "c.", "", " ", None, "e-1", "E1", "007", "7", "7.0"]
    two = seed % 2 == 1
    lrows = [(rng.choice(values), rng.choice(values[:4]), rng.randint(-5, 50), round(rng.uniform(0, 9), 2)) for _ in range(rng.randint(0, 60))]
    rrows = [(rng.choice(values), rng.choice(values[:4]), rng.randint(0, 9), round(rng.uniform(0, 9), 2)) for _ in range(rng.randint(0, 40))]
    kinds = {"k": "VARCHAR", "k2": "VARCHAR", "n": "BIGINT", "x": "DOUBLE"}
    left, right = table(cur, "l", kinds, lrows), table(cur, "r", kinds, rrows)
    on = pairs("k", "k2") if two else pairs("k")
    exact = agrees_with_a_real_join(cur, left, right, on, "exact")
    loose = agrees_with_a_real_join(cur, left, right, on, "loose")
    width = 2 if two else 1
    hand = by_hand([row[:width] for row in lrows], [row[:width] for row in rrows])
    assert four(exact["result_rows_by_how"]) == hand["by_how"] and exact["relationship"] == hand["relationship"]
    for side in ("left", "right"):
        assert {name: exact[side][name] for name in hand[side]} == hand[side]
    # what loose matching would add is exactly what it does add
    assert exact["match_gain"] == loose["left"]["matched_rows"] - exact["left"]["matched_rows"]
    assert loose["match_gain"] == 0


# ---- what is asked for -------------------------------------------------------------------------


def test_requests_that_cannot_be_previewed_say_why(cur):
    left = table(cur, "orders", {"customer": "VARCHAR"}, [("a",)])
    right = table(cur, "customers", {"customer": "VARCHAR"}, [("a",)])
    on = pairs("customer")
    with pytest.raises(UserError, match='"sideways" is not a way to join'):
        joins.preview(cur, left, right, on, "sideways")
    with pytest.raises(UserError, match='"fuzzy" is not a way to match keys'):
        joins.preview(cur, left, right, on, "left", "fuzzy")
    for bad in ([], None, [{"left": "customer"}], ["customer"], "customer"):
        with pytest.raises(UserError, match="Pick at least one pair of columns"):
            joins.preview(cur, left, right, bad)
    with pytest.raises(UserError) as caught:
        joins.preview(cur, left, right, pairs("customer=client"))
    assert caught.value.message == 'The column "client" no longer exists in customers.'
    with pytest.raises(UserError, match='The column "nope" no longer exists in orders'):
        joins.preview(cur, left, right, pairs("nope=customer"))
    with pytest.raises(UserError, match="must be a list of names"):
        joins.preview(cur, left, right, on, take="customer")
    with pytest.raises(UserError, match='The column "gone" no longer exists in customers'):
        joins.preview(cur, left, right, on, take=["gone"])
    with pytest.raises(UserError, match='"fuzzy" is not a way to match keys'):
        joins.key_sql('"customer"', "fuzzy")


def test_a_key_column_is_found_whatever_its_capitals(cur):
    left = table(cur, "orders", {"Customer": "VARCHAR"}, [("a",), ("b",)])
    right = table(cur, "customers", {"CUSTOMER": "VARCHAR"}, [("a",)])
    p = joins.preview(cur, left, right, pairs("customer"))
    assert p["left"]["key"] == ["Customer"] and p["right"]["key"] == ["CUSTOMER"] and p["left"]["matched_rows"] == 1


def test_nothing_is_built_or_left_behind(cur):
    left = table(cur, "orders", {"customer": "VARCHAR", "units": "BIGINT"}, [("a", 1), ("b", 2), ("b", 3)])
    right = table(cur, "customers", {"customer": "VARCHAR"}, [("a",), ("a",), ("c",)])

    def everything():
        return cur.execute("SELECT database_name, schema_name, table_name FROM duckdb_tables() ORDER BY ALL").fetchall()

    before, rows = everything(), cur.execute('SELECT * FROM "orders" ORDER BY __ord').fetchall()
    for how in HOWS:
        for match in ("exact", "loose"):
            joins.preview(cur, left, right, pairs("customer"), how, match)
    joins.suggest(cur, left["table"], left["columns"], right["table"], right["columns"])
    assert everything() == before
    assert cur.execute('SELECT * FROM "orders" ORDER BY __ord').fetchall() == rows
    with pytest.raises(duckdb.Error):  # a table that is gone: the error comes through, the scratch tables do not stay
        joins.preview(cur, left, right | {"table": '"dropped"'}, pairs("customer"))
    assert everything() == before
