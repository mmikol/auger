"""app.joins.preview, part 2: how keys are compared, what an unmatched key resembles, and the
ready-made answers (filters that show the rows, steps that fix them, the add-up table).

Every filter the preview hands out is compiled by the real filter compiler and must select
exactly the rows the preview counted; every fix is applied by hand and previewed again.
"""

from __future__ import annotations

import time

import duckdb
import pytest

from app import joins
from app.filters import compile_filter
from app.sqlutil import family, lit, qi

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


def shown(cur, side, model):
    """How many rows of a side's table a Filter (SPEC 2.1) selects, through the real compiler."""
    columns = [{**column, "family": family(column["type"])} for column in side["columns"]]
    where = compile_filter(model, columns, side["name"])
    return cur.execute(f"SELECT count(*) FROM {side['table']} WHERE {where}").fetchone()[0]


def filters_show_what_was_counted(cur, left, right, p):
    """Every "show" of a preview selects exactly the rows reported next to it."""
    checked = 0
    for word, side in (("left", left), ("right", right)):
        for entry in p[word]["unmatched"] + p[word]["near_misses"] + p[word]["repeats"]:
            assert shown(cur, side, entry["show"]) == entry["rows"], (word, entry["key"])
            checked += 1
        if p[word]["key_blank"]:
            assert shown(cur, side, p[word]["blank_show"]) == p[word]["key_blank"]
            checked += 1
        else:
            assert p[word]["blank_show"] is None
    return checked


def apply_steps(cur, side, steps):
    """Runs map_values steps (SPEC 3.5: {"col", "map": {from: to}}) on a side's table by hand."""
    for step in steps:
        assert set(step) == {"op", "params"} and step["op"] == "map_values"
        assert set(step["params"]) == {"col", "map"}
        column = step["params"]["col"]
        assert column in [c["name"] for c in side["columns"]]
        for old, new in step["params"]["map"].items():
            assert isinstance(old, str) and isinstance(new, str)
            cur.execute(f"UPDATE {side['table']} SET {qi(column)} = {lit(new)} WHERE {qi(column)} = {lit(old)}")


# ---- the text of a key -------------------------------------------------------------------------

SAME_WHEN_LOOSE = [
    ["Reno, NV", "reno nv", " RENO  NV ", "Reno-NV", "RenoNV", "Reno\tNV", "Reno NV", "(Reno) N.V."],
    ["123", "123.0", "123.00", " 123 "],
    ["-5", "-5.0", " -5 ", "\u00a0-5\t"],
    ["A-5", "a5", "A 5", "a_5"],
    ["O'Brien & Sons", "obrien sons", "O’BRIEN & SONS"],
    ["1.5", " 1.5 "],
    ["v1.2.3", "V 1.2.3"],
    ["---"],
    ["Zoë", "ZOË"],
]
NEVER_THE_SAME = [("5", "-5"), ("1.5", "15"), ("00123", "123"), ("Store 12", "Store 13"), ("Zoë", "Zoe"), ("---", "--"), ("a", "b")]


def key_texts(cur, values, match):
    cur.execute("CREATE OR REPLACE TEMP TABLE probe (i INTEGER, v VARCHAR)")
    cur.executemany("INSERT INTO probe VALUES (?, ?)", list(enumerate(values)))
    rows = cur.execute(f"SELECT {joins.key_sql('v', match)} FROM probe ORDER BY i").fetchall()
    cur.execute("DROP TABLE probe")
    return [row[0] for row in rows]


def test_exact_keys_are_the_text_untouched(cur):
    values = [v for group in SAME_WHEN_LOOSE for v in group]
    assert key_texts(cur, values, "exact") == values
    assert key_texts(cur, [None, "", "   ", "\t\n", " "], "exact") == [None] * 5
    assert key_texts(cur, [None, "", "   ", "\t\n", " "], "loose") == [None] * 5


def test_loose_keys_ignore_capitals_spaces_and_punctuation(cur):
    for group in SAME_WHEN_LOOSE:
        assert len(set(key_texts(cur, group, "loose"))) == 1, group
    firsts = key_texts(cur, [group[0] for group in SAME_WHEN_LOOSE], "loose")
    assert len(set(firsts)) == len(firsts) and None not in firsts  # the groups stay apart
    for a, b in NEVER_THE_SAME:
        one, other = key_texts(cur, [a, b], "loose")
        assert one != other and one is not None and other is not None, (a, b)


def test_keys_of_any_type_are_compared_as_text(cur):
    cur.execute(
        "CREATE TABLE typed AS SELECT 123::BIGINT AS i, 123.0::DOUBLE AS d, 5.00::DECIMAL(9,2) AS m, TRUE AS b,"
        " DATE '2026-03-09' AS day, TIMESTAMP '2026-03-09 14:30:00' AS at, NULL::BIGINT AS nothing"
    )
    names = ("i", "d", "m", "b", "day", "at", "nothing")
    exact = cur.execute(f"SELECT {', '.join(joins.key_sql(qi(n), 'exact') for n in names)} FROM typed").fetchone()
    assert exact == ("123", "123.0", "5.00", "true", "2026-03-09", "2026-03-09 14:30:00", None)
    loose = cur.execute(f"SELECT {', '.join(joins.key_sql(qi(n), 'loose') for n in names)} FROM typed").fetchone()
    assert loose == ("123", "123", "5", "true", "20260309", "20260309143000", None)


# ---- loose matching ----------------------------------------------------------------------------


def test_spaces_capitals_and_punctuation_keep_keys_apart_until_matching_is_loose(cur):
    left = table(cur, "shipments", {"origin": "VARCHAR", "units": "BIGINT"},
                 [("Reno NV", 1), ("Reno NV", 2), ("reno nv", 4), ("RENO, NV", 8), ("Reno-NV ", 16), ("Memphis TN", 32), ("Dallas TX", 64)])
    right = table(cur, "sites", {"origin": "VARCHAR", "manager": "VARCHAR"}, [("Reno, NV", "Ana"), ("Memphis TN", "Bo"), ("Boise ID", "Cy")])
    exact = joins.preview(cur, left, right, pairs("origin"))
    assert (exact["left"]["matched_rows"], exact["left"]["unmatched_rows"], exact["left"]["key_distinct"]) == (1, 6, 6)
    assert exact["match_gain"] == 5
    assert [(u["key"], u["rows"], u["closest"]) for u in exact["left"]["unmatched"]] == [
        (["Reno NV"], 2, ["Reno, NV"]),
        (["Dallas TX"], 1, None),
        (["RENO, NV"], 1, ["Reno, NV"]),
        (["Reno-NV "], 1, ["Reno, NV"]),
        (["reno nv"], 1, ["Reno, NV"]),
    ]
    assert {u["closeness"] for u in exact["left"]["unmatched"] if u["closest"]} == {"loose"}
    gain = [w["message"] for w in exact["warnings"] if "more" in w["message"]]
    assert gain == ['5 more shipments rows match ignoring capitals, spaces and punctuation ("Reno NV" and "Reno, NV").']
    assert filters_show_what_was_counted(cur, left, right, exact) == 8

    loose = joins.preview(cur, left, right, pairs("origin"), "left", "loose")
    assert (loose["left"]["matched_rows"], loose["left"]["unmatched_rows"], loose["left"]["key_distinct"]) == (6, 1, 3)
    assert loose["match_gain"] == 0 and loose["match"] == "loose"
    assert [(u["key"], u["closest"]) for u in loose["left"]["unmatched"]] == [(["Dallas TX"], None)]
    # a key written several ways is shown in its commonest spelling, and its filter finds every spelling
    reno = loose["left"]["repeats"][0]
    assert (reno["key"], reno["rows"], reno["matched"]) == (["Reno NV"], 5, True)
    assert reno["show"] == {"col": "origin", "op": "in", "value": ["Reno NV", "RENO, NV", "Reno-NV ", "reno nv"]}
    assert filters_show_what_was_counted(cur, left, right, loose) == 3


def test_number_keys_against_text_keys_are_compared_as_text_and_reported(cur):
    left = table(cur, "orders", {"code": "VARCHAR", "units": "BIGINT"}, [("00123", 1), ("123", 2), ("0456", 4), ("N/A", 8), ("789.0", 16)])
    right = table(cur, "products", {"code": "BIGINT", "price": "DOUBLE"}, [(123, 1.0), (456, 2.0), (789, 3.0), (999, 4.0)])
    p = joins.preview(cur, left, right, pairs("code"))  # as numbers, DuckDB would stop at 'N/A' = 123
    assert p["left"]["matched_rows"] == 1 and four(p["result_rows_by_how"]) == {"left": 5, "inner": 1, "full": 8, "left_only": 4}
    assert [(u["key"], u["closest"], u.get("closeness")) for u in p["left"]["unmatched"]] == [
        (["00123"], ["123"], "zeros"), (["0456"], ["456"], "zeros"), (["789.0"], ["789"], "loose"), (["N/A"], None, None)]
    messages = [w["message"] for w in p["warnings"]]
    assert "Key types differ: code is Text in orders and code is Whole number in products; compared as text." in messages
    assert p["match_gain"] == 1  # 789.0; leading zeros are not ignored
    lost = p["left"]["unmatched"][0]
    assert lost["offer"] == 'Treat "00123" and "123" as the same'
    assert lost["fixes"] == [{  # only the text side can be rewritten
        "side": "left", "label": 'Change "00123" to "123" in orders',
        "steps": [{"op": "map_values", "params": {"col": "code", "map": {"00123": "123"}}}]}]
    assert p["right"]["unmatched"][0]["show"] == {"col": "code", "op": "=", "value": 456}  # a number for a number column
    assert filters_show_what_was_counted(cur, left, right, p) == 7
    loose = joins.preview(cur, left, right, pairs("code"), "inner", "loose")
    assert loose["result_rows"] == 2 and [u["key"] for u in loose["left"]["unmatched"]] == [["00123"], ["0456"], ["N/A"]]


def test_whole_numbers_against_decimals(cur):
    left = table(cur, "a", {"id": "DOUBLE", "v": "BIGINT"}, [(1.0, 1), (2.0, 2), (2.5, 3)])
    right = table(cur, "b", {"id": "BIGINT", "w": "BIGINT"}, [(1, 1), (2, 2), (3, 3)])
    exact = joins.preview(cur, left, right, pairs("id"))
    assert exact["left"]["matched_rows"] == 0 and exact["match_gain"] == 2  # "1.0" is not "1" as text
    assert exact["warnings"][0] == {"level": "warn", "message": (
        "No a row matches b: every b column stays blank. Check that id is written the same way in both tables.")}
    assert "Key types differ: id is Decimal in a and id is Whole number in b; compared as text." in [
        w["message"] for w in exact["warnings"]]
    assert filters_show_what_was_counted(cur, left, right, exact) == 6  # decimals are shown through a SQL condition
    loose = joins.preview(cur, left, right, pairs("id"), "left", "loose")
    assert loose["left"]["matched_rows"] == 2 and [u["key"] for u in loose["left"]["unmatched"]] == [["2.5"]]


@pytest.mark.parametrize("kind, values", [
    ("DATE", ["2026-03-09", "2026-03-10", "2026-03-10", None]),
    ("TIMESTAMP", ["2026-03-09 14:30:00", "2026-03-10 00:00:00", "2026-03-10 00:00:00", None]),
    ("BOOLEAN", [True, False, False, None]),
    ("BIGINT", [9007199254740993, -7, -7, None]),
    ("DOUBLE", [0.1, 2.5, 2.5, None]),
    ("DECIMAL(9,2)", ["5.00", "7.25", "7.25", None]),
    ("TIME", ["14:30:00", "09:00:00", "09:00:00", None]),
])
def test_filters_show_the_rows_of_keys_of_every_type(cur, kind, values):
    left = table(cur, "l", {"k": kind, "n": "BIGINT"}, [(v, 1) for v in values])
    right = table(cur, "r", {"k": kind}, [(values[0],), (values[0],)])
    for match in ("exact", "loose"):
        p = joins.preview(cur, left, right, pairs("k"), "left", match)
        assert (p["left"]["matched_rows"], p["left"]["key_blank"], p["left"]["unmatched_keys"]) == (1, 1, 1)
        assert p["left"]["unmatched"][0]["rows"] == 2
        assert filters_show_what_was_counted(cur, left, right, p) == 4  # unmatched, 2 repeats, blanks


# ---- the closest key ---------------------------------------------------------------------------


def test_an_unmatched_key_gets_the_closest_key_of_the_other_side(cur):
    left = table(cur, "sales", {"store": "VARCHAR", "amount": "DOUBLE"}, [
        ("Kestrel Logisitcs", 1.0), ("Store 12", 2.0), ("Store 12", 2.0), ("Zzz", 3.0), ("Summit  parcel", 1.0), ("ACME Corp.", 1.0)])
    right = table(cur, "stores", {"store": "VARCHAR", "city": "VARCHAR"}, [
        ("Kestrel Logistics", "x"), ("Store 13", "y"), ("Store 21", "y"), ("Summit Parcel", "z"), ("Acme Corp", "q")])
    p = joins.preview(cur, left, right, pairs("store"))
    found = {u["key"][0]: (u["closest"], u.get("closeness")) for u in p["left"]["unmatched"]}
    assert found == {
        "Store 12": (None, None),  # one letter from Store 13, but a different number is a different thing
        "ACME Corp.": (["Acme Corp"], "loose"),
        "Kestrel Logisitcs": (["Kestrel Logistics"], "spelling"),
        "Summit  parcel": (["Summit Parcel"], "loose"),
        "Zzz": (None, None),
    }
    assert [u["key"] for u in p["left"]["unmatched"]][0] == ["Store 12"]  # most rows first
    assert {u["key"][0]: u["closest"] for u in p["right"]["unmatched"]} == {
        "Acme Corp": ["ACME Corp."], "Kestrel Logistics": ["Kestrel Logisitcs"], "Store 13": None, "Store 21": None,
        "Summit Parcel": ["Summit  parcel"]}
    typo = next(u for u in p["left"]["unmatched"] if u["key"] == ["Kestrel Logisitcs"])
    assert typo["offer"] == 'Treat "Kestrel Logisitcs" and "Kestrel Logistics" as the same'
    assert typo["closest_rows"] == 1
    assert [(f["side"], f["label"]) for f in typo["fixes"]] == [
        ("left", 'Change "Kestrel Logisitcs" to "Kestrel Logistics" in sales'),
        ("right", 'Change "Kestrel Logistics" to "Kestrel Logisitcs" in stores')]
    # a typo is still a typo when matching is loose
    loose = joins.preview(cur, left, right, pairs("store"), "left", "loose")
    assert {u["key"][0]: u["closest"] for u in loose["left"]["unmatched"]} == {
        "Store 12": None, "Kestrel Logisitcs": ["Kestrel Logistics"], "Zzz": None}


def test_accents_do_not_hide_a_close_key(cur):
    left = table(cur, "sales", {"city": "VARCHAR"}, [("S\u00e3o Paulo",), ("Z\u00fcrich",), ("Malm\u00f6",), ("K\u00f6ln",)])
    right = table(cur, "cities", {"city": "VARCHAR"}, [("Sao Paulo",), ("Zurich",), ("MALMO",), ("Bonn",)])
    p = joins.preview(cur, left, right, pairs("city"))
    assert {u["key"][0]: (u["closest"], u.get("closeness")) for u in p["left"]["unmatched"]} == {
        "S\u00e3o Paulo": (["Sao Paulo"], "spelling"), "Z\u00fcrich": (["Zurich"], "spelling"),
        "Malm\u00f6": (["MALMO"], "spelling"), "K\u00f6ln": (None, None)}
    assert p["match_gain"] == 0  # an accent is a different letter to the join itself, loose or not
    assert joins.preview(cur, left, right, pairs("city"), "left", "loose")["left"]["matched_rows"] == 0


def test_very_long_keys_are_matched_but_not_compared_letter_by_letter(cur):
    """Comparing spellings costs the square of the length: 300 x 6,000 keys of 2,000 letters took a
    minute. Keys over 80 characters still find a partner that differs in capitals or punctuation."""
    cur.execute(
        "CREATE TABLE l AS SELECT repeat(translate(md5(CAST(i AS VARCHAR)), '0123456789', 'ghijklmnop'), 64) AS k,"
        " CAST(i AS VARCHAR) AS __rid, i AS __ord FROM range(300) t(i)")
    cur.execute(
        "CREATE TABLE r AS SELECT repeat(translate(md5(CAST(i + 299 AS VARCHAR)), '0123456789', 'ghijklmnop'), 64) AS k,"
        " CAST(i AS VARCHAR) AS __rid, i AS __ord FROM range(6000) t(i)")
    cur.execute("UPDATE r SET k = upper(k) || '.' WHERE __ord = 0")  # the partner of the last left key, written differently
    # one letter off a right key: too long to be looked at
    cur.execute("UPDATE l SET k = (SELECT substr(k, 1, 2047) || 'q' FROM r WHERE __ord = 1) WHERE __ord = 0")
    left = {"name": "l", "table": "l", "columns": [{"name": "k", "type": "VARCHAR"}]}
    right = {"name": "r", "table": "r", "columns": [{"name": "k", "type": "VARCHAR"}]}
    started = time.perf_counter()
    p = joins.preview(cur, left, right, pairs("k"))
    assert time.perf_counter() - started < 10  # 0.2 s when measured
    assert (p["left"]["unmatched_keys"], p["left"]["rows"], p["match_gain"]) == (300, 300, 1)
    close = [u for u in p["left"]["unmatched"] + p["left"]["near_misses"] if u["closest"]]
    assert [(len(u["key"][0]), u["closeness"], u["closest"][0][-1]) for u in close] == [(2048, "loose", ".")]
    assert filters_show_what_was_counted(cur, left, right, p) == 41


def test_a_fix_makes_the_two_spellings_match(cur):
    left = table(cur, "sales", {"store": "VARCHAR", "amount": "DOUBLE"}, [("Kestrel Logisitcs", 1.0), ("Reno NV", 2.0), ("Reno NV", 4.0)])
    right = table(cur, "stores", {"store": "VARCHAR", "city": "VARCHAR"}, [("Kestrel Logistics", "x"), ("Reno, NV", "y")])
    before = joins.preview(cur, left, right, pairs("store"))
    assert before["left"]["matched_rows"] == 0
    for entry in before["left"]["unmatched"]:
        apply_steps(cur, left, entry["fixes"][0]["steps"])  # the fix on the side the key is on
    after = joins.preview(cur, left, right, pairs("store"))
    assert after["left"]["matched_rows"] == 3 and after["left"]["unmatched"] == [] and after["warnings"] == []
    # and the other way round: rewrite the right table instead
    left = table(cur, "sales", {"store": "VARCHAR", "amount": "DOUBLE"}, [("Kestrel Logisitcs", 1.0), ("Reno NV", 2.0), ("Reno NV", 4.0)])
    for entry in joins.preview(cur, left, right, pairs("store"))["left"]["unmatched"]:
        assert entry["fixes"][1]["side"] == "right"
        apply_steps(cur, right, entry["fixes"][1]["steps"])
    assert joins.preview(cur, left, right, pairs("store"))["left"]["matched_rows"] == 3


def test_a_fix_under_loose_matching_rewrites_every_spelling(cur):
    left = table(cur, "sales", {"store": "VARCHAR"}, [("Kestrel Logisitcs",), ("kestrel logisitcs",), ("KESTREL LOGISITCS",), ("kestrel logisitcs",)])
    right = table(cur, "stores", {"store": "VARCHAR"}, [("Kestrel Logistics",)])
    p = joins.preview(cur, left, right, pairs("store"), "left", "loose")
    entry = p["left"]["unmatched"][0]
    assert (entry["key"], entry["rows"], entry["closest"], entry["closeness"]) == (["kestrel logisitcs"], 4, ["Kestrel Logistics"], "spelling")
    assert entry["fixes"][0]["steps"] == [{"op": "map_values", "params": {"col": "store", "map": {
        "kestrel logisitcs": "Kestrel Logistics", "KESTREL LOGISITCS": "Kestrel Logistics", "Kestrel Logisitcs": "Kestrel Logistics"}}}]
    assert shown(cur, left, entry["show"]) == 4
    apply_steps(cur, left, entry["fixes"][0]["steps"])
    assert joins.preview(cur, left, right, pairs("store"), "left", "loose")["left"]["unmatched_rows"] == 0


def test_closest_keys_of_a_two_column_key_name_only_the_part_that_differs(cur):
    left = table(cur, "shipments", {"dc": "VARCHAR", "region": "VARCHAR"}, [("Reno NV", "US West"), ("Reno NV", "US East"), ("Reno NV", "Mars")])
    right = table(cur, "lanes", {"dc": "VARCHAR", "region": "VARCHAR"}, [("Reno, NV", "US West"), ("Reno, NV", "US East")])
    p = joins.preview(cur, left, right, pairs("dc", "region"))
    assert [(u["key"], u["closest"]) for u in p["left"]["unmatched"]] == [
        (["Reno NV", "Mars"], None), (["Reno NV", "US East"], ["Reno, NV", "US East"]), (["Reno NV", "US West"], ["Reno, NV", "US West"])]
    entry = p["left"]["unmatched"][1]
    assert entry["offer"] == 'Treat "Reno NV" and "Reno, NV" as the same'
    assert entry["fixes"][0]["steps"] == [{"op": "map_values", "params": {"col": "dc", "map": {"Reno NV": "Reno, NV"}}}]
    assert p["match_gain"] == 2
    assert filters_show_what_was_counted(cur, left, right, p) == 5


def test_many_unmatched_keys_are_counted_in_full_and_listed_in_part(cur):
    left = table(cur, "orders", {"sku": "VARCHAR"}, [(f"SKU-{i:04d}",) for i in range(300) for _ in range(1 + (i < 3))])
    right = table(cur, "catalog", {"sku": "VARCHAR"}, [(f"sku {i:04d}",) for i in range(250)] + [(f"OTHER{i}",) for i in range(40)])
    p = joins.preview(cur, left, right, pairs("sku"))
    assert (p["left"]["unmatched_keys"], p["left"]["unmatched_rows"], p["left"]["matched_rows"]) == (300, 303, 0)
    assert len(p["left"]["unmatched"]) == 20 and p["left"]["unmatched"][0]["rows"] == 2
    assert all(u["closest"] == [u["key"][0].lower().replace("-", " ")] for u in p["left"]["unmatched"])
    assert p["match_gain"] == 253  # every row of the 250 keys that exist loosely, not only the listed ones
    assert p["right"]["unmatched_keys"] == 290 and len(p["right"]["unmatched"]) == 20


# ---- rows that multiply: the add-up table ------------------------------------------------------


def group_by_hand(cur, right, fix, name="grouped"):
    """Builds the group table of a fix by hand (SPEC 3.4: by = [Dim], aggs = [{"name", "agg", "col"}])."""
    group = fix["group"]
    assert set(group) == {"by", "aggs"} and group["aggs"]
    assert all(set(dim) == {"col"} for dim in group["by"])
    keys = [qi(dim["col"]) for dim in group["by"]]
    parts = []
    for agg in group["aggs"]:
        assert set(agg) <= {"name", "agg", "col"} and agg["agg"] in ("sum", "min", "count")
        parts.append(f"{agg['agg']}({qi(agg['col'])}) AS {qi(agg['name'])}" if "col" in agg else f"count(*) AS {qi(agg['name'])}")
    cur.execute(
        f"CREATE OR REPLACE TABLE {qi(name)} AS SELECT {', '.join(keys + parts)}, "
        f"CAST(row_number() OVER () AS VARCHAR) AS __rid, row_number() OVER () AS __ord FROM {right['table']} GROUP BY {', '.join(keys)}"
    )
    described = cur.execute(f"DESCRIBE {qi(name)}").fetchall()
    return {"name": name, "table": qi(name), "columns": [{"name": r[0], "type": r[1]} for r in described if not r[0].startswith("__")]}


def test_a_right_table_that_repeats_keys_comes_with_an_add_up_table(cur):
    left = table(cur, "orders", {"order_id": "VARCHAR", "amount": "DOUBLE"}, [("A", 100.0), ("B", 250.0), ("C", 50.0)])
    right = table(cur, "payments", {"order_id": "VARCHAR", "paid": "DOUBLE", "currency": "VARCHAR", "method": "VARCHAR", "fee": "BIGINT"}, [
        ("A", 60.0, "USD", "card", 1), ("A", 40.0, "USD", "wire", 1), ("B", 250.0, "EUR", "card", 2), ("Z", 5.0, "USD", "card", 3)])
    p = joins.preview(cur, left, right, pairs("order_id"))
    fix = p["fix"]
    assert fix["label"] == "Add up payments per order_id"
    assert fix["group"] == {
        "by": [{"col": "order_id"}],
        "aggs": [{"name": "paid", "agg": "sum", "col": "paid"}, {"name": "currency", "agg": "min", "col": "currency"},
                 {"name": "fee", "agg": "min", "col": "fee"}],
    }
    # numbers are added up, unless a key always carries the same number; text is kept when it is the same within a key
    assert (fix["added"], fix["kept"], fix["dropped"]) == (["paid"], ["currency", "fee"], ["method"])
    assert fix["says"] == (
        "Adds up paid. Keeps currency, fee. Drops method: several values per key.")
    assert fix["instead"] == {
        "label": "Keep the first row per order_id",
        "step": {"op": "dedupe", "params": {"keys": ["order_id"], "keep": "first"}}}
    grouped = group_by_hand(cur, right, fix)
    again = joins.preview(cur, left, grouped, pairs("order_id"))
    assert again["relationship"] == "one-to-one" and again["result_rows"] == 3 and again["fix"] is None
    assert [t for t in again["totals"] if t["side"] == "left"] == []
    assert cur.execute('SELECT paid, currency, fee FROM grouped WHERE order_id = \'A\'').fetchone() == (100.0, "USD", 1)


def test_no_add_up_table_when_nothing_multiplies(cur):
    left = table(cur, "orders", {"k": "VARCHAR"}, [("a",), ("a",), ("b",)])
    right = table(cur, "dims", {"k": "VARCHAR", "x": "BIGINT"}, [("a", 1), ("z", 2), ("z", 3)])  # z repeats but matches nothing
    p = joins.preview(cur, left, right, pairs("k"))
    assert p["relationship"] == "many-to-many" and p["result_rows"] == 3 and p["fix"] is None
    assert not [w for w in p["warnings"] if "double-counted" in w["message"]]
    assert joins.preview(cur, left, right, pairs("k"), "left_only")["fix"] is None


def test_an_add_up_table_for_a_two_column_key_with_nothing_else_counts_rows(cur):
    left = table(cur, "l", {"a": "VARCHAR", "b": "VARCHAR"}, [("x", "1")])
    right = table(cur, "r", {"a": "VARCHAR", "b": "VARCHAR"}, [("x", "1"), ("x", "1")])
    fix = joins.preview(cur, left, right, pairs("a", "b"))["fix"]
    assert fix["label"] == "Add up r per a + b"
    assert fix["group"] == {"by": [{"col": "a"}, {"col": "b"}], "aggs": [{"name": "rows", "agg": "count"}]}
    grouped = group_by_hand(cur, right, fix)
    assert joins.preview(cur, left, grouped, pairs("a", "b"))["relationship"] == "one-to-one"


def test_spellings_that_only_loose_matching_merges_are_not_added_up(cur):
    left = table(cur, "shipments", {"dc": "VARCHAR", "units": "BIGINT"}, [("Reno NV", 5), ("Reno NV", 7)])
    right = table(cur, "sites", {"dc": "VARCHAR", "cost": "DOUBLE"}, [("Reno NV", 1.0), ("Reno, NV", 2.0)])
    exact = joins.preview(cur, left, right, pairs("dc"))
    assert exact["result_rows"] == 2 and exact["fix"] is None
    loose = joins.preview(cur, left, right, pairs("dc"), "left", "loose")
    assert loose["result_rows"] == 4 and loose["relationship"] == "many-to-many"
    assert loose["fix"] is None  # grouping by dc would keep both spellings: the spellings have to be made the same
    assert loose["warnings"][0]["message"] == (
        "sites has 2 rows for Reno NV: 2 more rows than shipments. Totals double-count. sites spells some of these keys several ways.")
    assert loose["right"]["repeats"][0]["show"] == {"col": "dc", "op": "in", "value": ["Reno NV", "Reno, NV"]}


# ---- the columns of the result -----------------------------------------------------------------


def test_result_columns_follow_the_join_table(cur):
    left = table(cur, "orders", {"id": "VARCHAR", "status": "VARCHAR", "units": "BIGINT"}, [("1", "open", 2)])
    right = table(cur, "carriers", {"ID": "VARCHAR", "Status": "VARCHAR", "status (carriers)": "VARCHAR", "rate": "DOUBLE"}, [("1", "ok", "x", 0.5)])
    on = pairs("id=ID")

    def names(how, take=None):
        return [(c["name"], c["side"], c["source"]) for c in joins.preview(cur, left, right, on, how, take=take)["result_columns"]]

    mine = [("id", "left", "id"), ("status", "left", "status"), ("units", "left", "units")]
    theirs = [("Status (carriers)", "right", "Status"), ("status (carriers) (carriers)", "right", "status (carriers)"), ("rate", "right", "rate")]
    assert names("left") == mine + theirs  # the right key is not repeated; a taken name gets the table's name
    assert names("inner") == mine + theirs
    assert names("full") == mine + [("ID (carriers)", "right", "ID")] + theirs  # a full join keeps both keys
    assert names("left_only") == mine
    assert names("left", ["rate"]) == mine + [("rate", "right", "rate")]
    assert names("left", ["rate", "Status", "rate"]) == mine + [("rate", "right", "rate"), ("Status (carriers)", "right", "Status")]
    # one column named in two spellings is brought in once, as the join itself brings it
    assert names("left", ["RATE", "status", "rate", "STATUS"]) == mine + [("rate", "right", "rate"), ("Status (carriers)", "right", "Status")]
    assert names("left", []) == mine
    columns = joins.preview(cur, left, right, on)["result_columns"]
    assert [(c["type"], c["family"]) for c in columns][-1] == ("DOUBLE", "decimal")
    assert all(not c["name"].startswith("__") for c in columns)


def test_totals_only_watch_the_right_columns_that_are_brought_in(cur):
    left = table(cur, "orders", {"k": "VARCHAR", "units": "BIGINT"}, [("a", 1), ("a", 2)])
    right = table(cur, "rates", {"k": "VARCHAR", "rate": "DOUBLE", "cap": "BIGINT"}, [("a", 0.5, 10)])
    assert [(t["side"], t["column"]) for t in joins.preview(cur, left, right, pairs("k"))["totals"]] == [("right", "rate"), ("right", "cap")]
    assert [(t["side"], t["column"]) for t in joins.preview(cur, left, right, pairs("k"), take=["cap"])["totals"]] == [("right", "cap")]
    assert joins.preview(cur, left, right, pairs("k"), take=[])["totals"] == []


# ---- names and values that are hard to quote ---------------------------------------------------

NASTY_COLUMNS = ["select", 'say "hi"', "it's", "naïve ünïcödé", "two  spaces", "from", "Order", "a;b--c", "100%", "注文"]
NASTY_VALUES = ["it's", 'say "hi"', "a\nb", "semi;colon -- dash", "100%", "\U0001f600 smile", "x" * 5000, "NULL", "null", "' OR 1=1 --", "\\", "tab\there"]


@pytest.mark.parametrize("column", NASTY_COLUMNS)
def test_column_names_that_need_quoting(cur, column):
    left = table(cur, 'left "table"', {column: "VARCHAR", "group": "BIGINT"}, [("a", 1), ("b", 2), ("b", 3), ("c", 4)])
    right = table(cur, "right's table", {column: "VARCHAR", "limit": "DOUBLE"}, [("a", 1.0), ("b", 2.0), ("b", 4.0)])
    for match in ("exact", "loose"):
        p = joins.preview(cur, left, right, pairs(column), "left", match)
        assert p["result_rows"] == 6 and p["relationship"] == "many-to-many"
        assert p["left"]["key"] == [column] and p["left"]["unmatched"][0]["show"] == {"col": column, "op": "=", "value": "c"}
        assert filters_show_what_was_counted(cur, left, right, p) == 3
        assert p["fix"]["label"] == f"Add up right's table per {column}"
        assert p["fix"]["group"]["by"] == [{"col": column}]
        assert [t["column"] for t in p["totals"]] == ["group", "limit"]
    found = joins.suggest(cur, left["table"], left["columns"], right["table"], right["columns"])
    assert (found[0]["left"], found[0]["right"]) == (column, column)


def test_names_that_differ_only_by_capitals_across_the_two_tables(cur):
    left = table(cur, "a", {"Key": "VARCHAR", "VALUE": "BIGINT"}, [("x", 1), ("y", 2)])
    right = table(cur, "b", {"key": "VARCHAR", "value": "BIGINT", "Value (b)": "VARCHAR"}, [("x", 10, "p"), ("x", 20, "q")])
    p = joins.preview(cur, left, right, pairs("Key=key"))
    assert [c["name"] for c in p["result_columns"]] == ["Key", "VALUE", "value (b)", "Value (b) (b)"]
    assert [(t["side"], t["column"], t["before"], t["after"]) for t in p["totals"]] == [("left", "VALUE", 3, 4)]


def test_values_that_need_quoting(cur):
    rows = [(value, i) for i, value in enumerate(NASTY_VALUES)]
    left = table(cur, "l", {"k": "VARCHAR", "n": "BIGINT"}, rows + rows[:3])
    right = table(cur, "r", {"k": "VARCHAR", "m": "BIGINT"}, [(value + "!", i) for i, value in enumerate(NASTY_VALUES)])
    exact = joins.preview(cur, left, right, pairs("k"))
    assert exact["left"]["matched_rows"] == 0 and exact["left"]["unmatched_keys"] == len(NASTY_VALUES)
    assert sorted(u["key"][0] for u in exact["left"]["unmatched"]) == sorted(NASTY_VALUES)  # every value comes back whole
    assert filters_show_what_was_counted(cur, left, right, exact) == 2 * len(NASTY_VALUES) + 3
    # the "!" goes when matching is loose; only the backslash stays apart from "\!" (text that is all punctuation keeps itself)
    assert exact["match_gain"] == len(rows) + 3 - 1
    for entry in exact["left"]["unmatched"]:
        for fix in entry.get("fixes", []):
            assert set(fix) == {"side", "label", "steps"} and fix["side"] in ("left", "right")
            for step in fix["steps"]:
                assert step["op"] == "map_values" and set(step["params"]) == {"col", "map"} and step["params"]["col"] == "k"
                assert all(isinstance(a, str) and isinstance(b, str) and a != b for a, b in step["params"]["map"].items())
    loose = joins.preview(cur, left, right, pairs("k"), "left", "loose")
    assert loose["left"]["matched_rows"] == exact["left"]["matched_rows"] + exact["match_gain"]
    assert filters_show_what_was_counted(cur, left, right, loose) >= 3


def test_control_characters_in_keys_do_not_stop_the_preview(cur):
    left = table(cur, "l", {"k": "VARCHAR", "n": "BIGINT"}, [("a\x00b", 1), ("a\x00b", 2), ("ab", 3), ("c\x01d", 4), ("\x00", 5)])
    right = table(cur, "r", {"k": "VARCHAR", "m": "BIGINT"}, [("ab", 1), ("cd", 2), ("zz", 3)])
    exact = joins.preview(cur, left, right, pairs("k"))
    assert four(exact["result_rows_by_how"]) == {"left": 5, "inner": 1, "full": 7, "left_only": 4} and exact["match_gain"] == 3
    assert [(u["key"], u["rows"], u["closest"]) for u in exact["left"]["unmatched"]] == [
        (["a\x00b"], 2, ["ab"]), (["\x00"], 1, None), (["c\x01d"], 1, ["cd"])]
    loose = joins.preview(cur, left, right, pairs("k"), "left", "loose")  # they count as punctuation
    assert four(loose["result_rows_by_how"]) == {"left": 5, "inner": 4, "full": 6, "left_only": 1}
    assert [w for w in exact["warnings"] + loose["warnings"] if "could not" in w["message"]] == []
