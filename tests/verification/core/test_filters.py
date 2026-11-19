"""filters: every op on every family against a plain-Python reading of SPEC 2.1, plus coercion,
grains and bins, nesting, free SQL, errors and the plain-words description."""

import re
from datetime import date, datetime

import duckdb
import pytest

from app.errors import UserError
from app.filters import OPS, compile_filter, describe_filter
from app.sqlutil import columns_of

FAMILIES = ("text", "int", "decimal", "bool", "date", "datetime")
ROWS = [  # id, then one column per family (named after it)
    ("a", "Delivered", 5, 1.5, True, date(2026, 3, 9), datetime(2026, 3, 9, 10, 30)),
    ("b", "late", 0, 20.0, False, date(2026, 3, 15), datetime(2026, 3, 15, 23, 0)),
    ("c", None, None, None, None, None, None),
    ("d", "  ", -3, 7.25, True, date(2026, 4, 1), datetime(2026, 4, 1, 0, 0)),
    ("e", "DELIVERED", 12, 100.0, False, date(2025, 12, 31), datetime(2025, 12, 31, 8, 0)),
]
# What each op is asked with, per family: (value as sent by a client, the same value as Python sees it)
PROBE = {
    "text": ("late", "late"),
    "int": (5, 5),
    "decimal": (7.25, 7.25),
    "bool": (True, True),
    "date": ("2026-03-15", date(2026, 3, 15)),
    "datetime": ("2026-03-15 23:00:00", datetime(2026, 3, 15, 23, 0)),
}
RANGE = {
    "text": (["a", "m"], ("a", "m")),
    "int": ([0, 5], (0, 5)),
    "decimal": ([1.5, 20], (1.5, 20)),
    "bool": ([False, True], (False, True)),
    "date": (["2026-03-09", "2026-03-31"], (date(2026, 3, 9), date(2026, 3, 31))),
    "datetime": (["2026-03-09 10:30:00", "2026-03-31"], (datetime(2026, 3, 9, 10, 30), datetime(2026, 3, 31))),
}
NEEDLE = {  # text looked for by contains / starts_with / ends_with / matches
    "text": ("LIVER", "del", "ED", "^[A-Z]+$"),
    "int": ("2", "1", "5", "^-"),
    "decimal": ("0", "7", ".0", r"\.\d\d$"),
    "bool": ("ru", "f", "e", "^t"),
    "date": ("03-1", "2026-03", "-15", "-0[34]-"),
    "datetime": ("23:0", "2026-03-15", ":30:00", " 0?8:"),
}


@pytest.fixture(scope="module")
def cur():
    con = duckdb.connect(":memory:", config={"threads": 1})
    cursor = con.cursor()
    cursor.execute(
        'CREATE TABLE t (id VARCHAR, "text" VARCHAR, "int" BIGINT, "decimal" DOUBLE, "bool" BOOLEAN, '
        '"date" DATE, "datetime" TIMESTAMP)'
    )
    cursor.executemany("INSERT INTO t VALUES (?, ?, ?, ?, ?, ?, ?)", ROWS)
    yield cursor
    con.close()


@pytest.fixture(scope="module")
def columns(cur):
    return columns_of(cur, "t")


def matching(cur, columns, model) -> str:
    where = compile_filter(model, columns, "shipments")
    return "".join(row[0] for row in cur.execute(f"SELECT id FROM t WHERE {where} ORDER BY id").fetchall())


def shown(value) -> str:
    """A value as DuckDB shows it as text."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return value.isoformat(sep=" ") if isinstance(value, datetime) else str(value)


def blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def expected(op: str, family: str) -> str:
    """The ids SPEC 2.1 says must match, worked out in plain Python."""
    probe, (low, high) = PROBE[family][1], RANGE[family][1]
    contains, starts, ends, pattern = NEEDLE[family]
    tests = {
        "=": lambda v: v == probe,
        "!=": lambda v: v != probe,
        ">": lambda v: not blank(v) and v > probe,
        ">=": lambda v: not blank(v) and v >= probe,
        "<": lambda v: not blank(v) and v < probe,
        "<=": lambda v: not blank(v) and v <= probe,
        "between": lambda v: not blank(v) and low <= v <= high,
        "in": lambda v: v == probe or blank(v),
        "not_in": lambda v: not (v == probe or blank(v)),
        "contains": lambda v: v is not None and contains.lower() in shown(v).lower(),
        "not_contains": lambda v: not (v is not None and contains.lower() in shown(v).lower()),
        "starts_with": lambda v: v is not None and shown(v).lower().startswith(starts.lower()),
        "ends_with": lambda v: v is not None and shown(v).lower().endswith(ends.lower()),
        "matches": lambda v: v is not None and re.search(pattern, shown(v)) is not None,
        "is_blank": blank,
        "not_blank": lambda v: not blank(v),
    }
    position = FAMILIES.index(family) + 1
    return "".join(row[0] for row in ROWS if tests[op](row[position]))


def model_for(op: str, family: str) -> dict:
    contains, starts, ends, pattern = NEEDLE[family]
    value = {
        "between": RANGE[family][0],
        "in": [PROBE[family][0], None],
        "not_in": [PROBE[family][0], None],
        "contains": contains,
        "not_contains": contains,
        "starts_with": starts,
        "ends_with": ends,
        "matches": pattern,
    }.get(op, PROBE[family][0])
    return {"col": family, "op": op, "value": value}


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("op", OPS)
def test_every_op_on_every_family(cur, columns, op, family):
    assert matching(cur, columns, model_for(op, family)) == expected(op, family)


def test_the_reference_is_not_trivial():
    """Guards the test above: the plain-Python reading gives varied answers."""
    answers = {expected(op, family) for op in OPS for family in FAMILIES}
    assert len(answers) > 20 and "" in answers and expected("is_blank", "text") == "cd" and expected("=", "text") == "b"


@pytest.mark.parametrize(
    "model, ids",
    [
        ({"col": "int", "op": "=", "value": "5"}, "a"),  # text from a form field is read as a number
        ({"col": "int", "op": ">", "value": "1,000"}, ""),
        ({"col": "int", "op": "<", "value": 2.5}, "bd"),
        ({"col": "decimal", "op": "=", "value": "$20"}, "b"),
        ({"col": "decimal", "op": "<=", "value": "750%"}, "ad"),
        ({"col": "bool", "op": "=", "value": "yes"}, "ad"),
        ({"col": "bool", "op": "=", "value": 0}, "be"),
        ({"col": "date", "op": "=", "value": "3/9/2026"}, "a"),
        ({"col": "date", "op": ">=", "value": "2026-03-15 12:00:00"}, "d"),
        ({"col": "datetime", "op": ">=", "value": "2026-03-15"}, "bd"),
        ({"col": "datetime", "op": "<", "value": "2026-03-09T10:30:01"}, "ae"),
        ({"col": "text", "op": "=", "value": 5}, ""),
        ({"col": "text", "op": "=", "value": ""}, "cd"),  # an empty value means blank
        ({"col": "text", "op": "!=", "value": None}, "abe"),
        ({"col": "int", "op": "=", "value": None}, "c"),
        ({"col": "text", "op": "in", "value": []}, ""),
        ({"col": "text", "op": "not_in", "value": []}, "abcde"),
        ({"col": "text", "op": "in", "value": ["late", "Delivered"]}, "ab"),
        ({"col": "int", "op": "between", "value": [None, 0]}, "bd"),
        ({"col": "int", "op": "between", "value": [5, None]}, "ae"),
        ({"col": "TEXT", "op": "=", "value": "late"}, "b"),  # names are found ignoring case
    ],
)
def test_values_are_read_as_the_columns_family(cur, columns, model, ids):
    assert matching(cur, columns, model) == ids


@pytest.mark.parametrize(
    "model, ids",
    [
        ({"col": "date", "grain": "week", "op": "=", "value": "2026-03-09"}, "ab"),
        ({"col": "date", "grain": "month", "op": "in", "value": ["2026-03-01", None]}, "abc"),
        ({"col": "date", "grain": "quarter", "op": "=", "value": "2025-10-01"}, "e"),
        ({"col": "date", "grain": "year", "op": ">", "value": "2025-01-01"}, "abd"),
        ({"col": "datetime", "grain": "day", "op": "=", "value": "2026-03-15"}, "b"),
        ({"col": "datetime", "grain": "dow", "op": "=", "value": "1 Mon"}, "a"),
        ({"col": "datetime", "grain": "hour", "op": ">=", "value": 10}, "ab"),
        ({"col": "int", "bins": [0, 10], "op": "=", "value": "0 to 10"}, "ab"),
        ({"col": "int", "bins": [0, 10], "op": "=", "value": "< 0"}, "d"),
        ({"col": "int", "bins": [0, 10], "op": "in", "value": [">= 10", None]}, "ce"),
        ({"col": "decimal", "bins": [2.5], "op": "is_blank"}, "c"),
    ],
)
def test_conditions_on_grains_and_ranges(cur, columns, model, ids):
    assert matching(cur, columns, model) == ids


def test_groups_nest_and_blanks_never_poison_a_not(cur, columns):
    late = {"col": "text", "op": "=", "value": "late"}
    positive = {"col": "int", "op": ">", "value": 0}
    assert matching(cur, columns, {"all": [positive, {"any": [late, {"col": "bool", "op": "=", "value": True}]}]}) == "a"
    assert matching(cur, columns, {"any": [late, positive]}) == "abe"
    assert matching(cur, columns, {"not": late}) == "acde"  # the blank rows are "not late" too
    assert matching(cur, columns, {"not": {"any": [late, positive]}}) == "cd"
    assert matching(cur, columns, {"all": []}) == "abcde"
    assert matching(cur, columns, {"any": []}) == ""
    assert matching(cur, columns, {"all": [None, late]}) == "b"
    assert compile_filter(None, columns) is None


def test_free_sql_conditions(cur, columns):
    assert matching(cur, columns, {"sql": '"int" * "decimal" > 50 -- big ones'}) == "e"
    assert matching(cur, columns, {"not": {"sql": '"int" > 0'}}) == "bcd"  # unknown counts as false
    for bad in ['"int" +', "1; drop table t", ""]:
        with pytest.raises(UserError):
            compile_filter({"sql": bad}, columns)


def test_values_with_quotes_and_backslashes_are_only_values(cur, columns):
    for nasty in ["it's", 'say "hi"', "back\\slash", "a'; DROP TABLE t; --", "100%", "new\nline"]:
        for op in ("=", "contains", "starts_with", "in"):
            assert matching(cur, columns, {"col": "text", "op": op, "value": [nasty] if op == "in" else nasty}) == ""
    assert cur.execute("SELECT count(*) FROM t").fetchone()[0] == 5


@pytest.mark.parametrize(
    "model, words",
    [
        ({"col": "nope", "op": "=", "value": 1}, 'The column "nope" no longer exists in shipments.'),
        ({"col": "int", "op": ">", "value": "abc"}, 'The filter on "int" needs a number, but got "abc".'),
        ({"col": "int", "op": "=", "value": True}, 'needs a number'),
        ({"col": "date", "op": "=", "value": "soon"}, 'The filter on "date" needs a date'),
        ({"col": "datetime", "op": "<", "value": "x"}, "needs a date and time"),
        ({"col": "bool", "op": "=", "value": "maybe"}, "needs yes or no"),
        ({"col": "int", "op": "~", "value": 1}, "not a comparison"),
        ({"col": "text", "op": "matches", "value": "("}, 'The pattern "(" is not valid'),
        ({"col": "int", "op": ">"}, "needs a value to compare with"),
        ({"col": "int", "op": "in", "value": 5}, "needs a list"),
        ({"col": "int", "op": "between", "value": [1]}, "a lowest and a highest"),
        ({"col": "text", "op": "contains", "value": ""}, "needs some text"),
        ({"col": "text", "grain": "week", "op": "=", "value": "x"}, "is not a date"),
        ({"col": "text", "bins": [1], "op": "=", "value": "x"}, "is not a number"),
        ("status = 1", "not in a form"),
        ({"not": None}, "not in a form"),
    ],
)
def test_what_cannot_be_compiled_says_why(columns, model, words):
    with pytest.raises(UserError) as caught:
        compile_filter(model, columns, "shipments")
    assert words in caught.value.message


@pytest.mark.parametrize(
    "model, sentence",
    [
        ({"col": "status", "op": "=", "value": "Delivered"}, 'status = "Delivered"'),
        ({"col": "status", "op": "!=", "value": "Delivered"}, 'status ≠ "Delivered"'),
        ({"col": "units", "op": "<", "value": 0}, "units < 0"),
        ({"col": "units", "op": ">=", "value": 2.5}, "units ≥ 2.5"),
        ({"col": "ship_date", "op": ">", "value": "2026-03-09"}, "ship_date > 2026-03-09"),
        ({"col": "ship_date", "op": "<=", "value": "2026-03-09"}, "ship_date ≤ 2026-03-09"),
        ({"col": "units", "op": "between", "value": [1, 10]}, "units Between 1 AND 10"),
        ({"col": "units", "op": "between", "value": [None, 10]}, "units ≤ 10"),
        ({"col": "carrier", "op": "in", "value": ["A", "B", None]}, 'carrier In ("A", "B", Null)'),
        ({"col": "carrier", "op": "in", "value": ["A"]}, 'carrier = "A"'),
        ({"col": "carrier", "op": "not_in", "value": ["A", "B"]}, 'carrier Not in ("A", "B")'),
        ({"col": "name", "op": "contains", "value": "x"}, 'name Contains "x"'),
        ({"col": "name", "op": "not_contains", "value": "x"}, 'name Not contains "x"'),
        ({"col": "name", "op": "starts_with", "value": "x"}, 'name Starts with "x"'),
        ({"col": "name", "op": "ends_with", "value": "x"}, 'name Ends with "x"'),
        ({"col": "name", "op": "matches", "value": "^x"}, 'name Regex "^x"'),
        ({"col": "late", "op": "=", "value": True}, "late = yes"),
        ({"col": "x", "op": "is_blank"}, "x Is null"),
        ({"col": "x", "op": "=", "value": None}, "x Is null"),
        ({"col": "x", "op": "not_blank"}, "x Is not null"),
        ({"col": "ship_date", "grain": "week", "op": "=", "value": "2026-03-09"}, "week of ship_date = 2026-03-09"),
        ({"col": "weight", "bins": [5, 10], "op": "=", "value": "5 to 10"}, 'weight range = "5 to 10"'),
        ({"sql": "units * cost > 50"}, "units * cost > 50"),
        ({"not": {"col": "x", "op": "is_blank"}}, "NOT (x Is null)"),
        (
            {"all": [{"col": "a", "op": "=", "value": 1}, {"any": [{"col": "b", "op": "=", "value": 2}, {"col": "c", "op": "is_blank"}]}]},
            "a = 1 AND (b = 2 OR c Is null)",
        ),
        (None, "every row"),
    ],
)
def test_filters_in_formal_terms(model, sentence):
    assert describe_filter(model) == sentence


def test_the_rows_a_typed_condition_can_be_judged_on_read_as_words():
    """A measure keeps the rows on which its typed condition can be told; that filter reaches the
    appendix of the deck ("Only rows where ...") and must not show the database's own words."""
    from app.explore_measure import measure_model

    columns = [{"name": "delivered_date", "type": "DATE"}, {"name": "promised_date", "type": "DATE"}]
    keep = measure_model({"kind": "share", "where": {"sql": '"delivered_date" > "promised_date"'}}, columns, "shipments").keep
    told = describe_filter(keep)
    assert told == "(delivered_date > promised_date) Is not null"  # the formal operator, not the database's "IS NOT NULL"
    assert "IS NOT NULL" not in told
    assert describe_filter({"sql": "(units * 2 > weight) IS NOT NULL"}) == "(units * 2 > weight) Is not null"
