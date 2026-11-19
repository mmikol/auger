"""Second pass of the audit: column names with spaces, quotes, symbols and capitals through the new
operations, a table kind whose input is changed in the middle, numbers too large to be a count, and
odd words in formulas. Every call goes through the HTTP API; expected values are worked out by hand
(comments) or in plain Python.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

import pytest

from tests.verification.parity.test_audit_kit import api, close, plain  # noqa: F401 - fixture

KEY, SAY, AMOUNT, WHEN, GRP = "Key ID", 'say "hi"', "Amount ($)", "When", "Grp"
LEFT = [
    ["k1", "a,b", "10", "2026-01-31", "g 1"],
    ["K1 ", "b", "-5", "2026-02-28", "g 1"],  # capitals and a trailing space: another key
    ["k2", None, "0", "2024-02-29", "G 1"],  # "G 1" is not "g 1"
    [None, "d", "7", None, None],
    ["k3", "e", "3.5", "2026-12-31", "g 2"],
]
RIGHT = [
    ["k1", "1", "2026-01-01", "2026-01-15"],
    ["k1", "2", "2026-02-01", "2026-02-15"],
    ["k2", "3", "2024-01-01", "2024-03-01"],
    ["k9", "4", "2026-01-01", "2026-01-01"],
]
AMOUNTS = [10.0, -5.0, 0.0, 7.0, 3.5]


@pytest.fixture
def left(api):
    return api.table("left side", [KEY, SAY, AMOUNT, WHEN, GRP], LEFT, {AMOUNT: "decimal", WHEN: "date"})


@pytest.fixture
def right(api):
    return api.table("right side", ["key id", "Rate%", "From", WHEN], RIGHT, {"Rate%": "int", "From": "date", WHEN: "date"})


def by_key(rows):
    """Rows in a fixed order whatever order the table gives (blank last)."""
    return sorted(rows, key=lambda row: tuple((value is None, str(value)) for value in row))


# --- names ------------------------------------------------------------------------------------------------


def test_two_names_that_differ_only_in_capitals_are_both_kept(api):
    # the database does not tell "Name" from "name": the file's second one must get a name of its own
    nid = api.table("caps", ["Name", "name", "a b"], [["A", "x", "1"], ["B", None, "2"]])
    names = api.names(nid)
    assert names[0] == "Name" and names[2] == "a b" and len({name.lower() for name in names}) == 3
    assert api.rows(nid) == [("A", "x", "1"), ("B", None, "2")]


# --- joins and lookups on keys with spaces ------------------------------------------------------------------


@pytest.mark.parametrize(
    "how, pairs",
    [
        ("inner", [("k1", 1), ("k1", 2), ("k2", 3)]),
        ("left", [("k1", 1), ("k1", 2), ("K1 ", None), ("k2", 3), (None, None), ("k3", None)]),
        ("right", [("k1", 1), ("k1", 2), ("k2", 3), (None, 4)]),
        ("full", [("k1", 1), ("k1", 2), ("K1 ", None), ("k2", 3), (None, None), ("k3", None), (None, 4)]),
        ("left_only", [("K1 ",), (None,), ("k3",)]),
        ("left_match", [("k1",), ("k2",)]),  # no row twice, no column of the second table
    ],
)  # fmt: skip
def test_every_join_on_a_key_with_a_space(api, left, right, how, pairs):
    nid = api.node("join", [left, right], {"how": how, "on": [{"left": KEY, "right": "key id"}]})
    cols = (KEY, "Rate%") if len(pairs[0]) == 2 else (KEY,)
    assert by_key(api.rows(nid, *cols)) == by_key(pairs)
    assert SAY in api.names(nid) and AMOUNT in api.names(nid)


def test_every_combination_of_tables_with_odd_names(api, left, right):
    nid = api.node("join", [left, right], {"how": "cross"})
    assert len(api.rows(nid)) == 5 * 4 and len(api.names(nid)) == 5 + 4  # both "When" kept, under two names


def test_loose_keys_and_closest_earlier_on_names_with_spaces(api, left, right):
    loose = api.node("join", [left, right], {"how": "left", "match": "loose", "on": [{"left": KEY, "right": "key id"}]})
    # "K1 " matches k1 once capitals and spaces are ignored
    assert by_key(api.rows(loose, KEY, "Rate%")) == by_key([("k1", 1), ("k1", 2), ("K1 ", 1), ("K1 ", 2), ("k2", 3), (None, None), ("k3", None)])
    asof = api.node("join", [left, right], {"how": "left", "on": [{"left": KEY, "right": "key id"}, {"left": WHEN, "right": WHEN, "op": "nearest_before"}]})
    # k1 on 2026-01-31: the k1 rows dated 01-15 and 02-15, the latest not after it is 01-15 (rate 1); k2 on 2024-02-29: 03-01 is after
    assert api.col(asof, "Rate%") == [1, None, None, None, None]


def test_replace_from_table_into_a_column_with_a_space(api, left, right):
    nid = api.node("lookup", [left, right], {"cols": [KEY], "key": "key id", "value": "Rate%", "match": "loose"})
    # k1 twice in the mapping: the first (1); "K1 " loosely k1; k3 not there: kept; a blank stays blank
    assert api.col(nid, KEY) == ["1", "1", "3", None, "k3"]


# --- reshape on odd names -------------------------------------------------------------------------------------


def test_group_by_a_key_with_a_space_and_new_numbers_of_odd_columns(api, left):
    nid = api.node("group", [left], {"by": [{"col": KEY}], "aggs": [
        {"name": "Tot $", "agg": "sum", "col": AMOUNT},
        {"name": 'p "50"', "agg": "pct", "col": AMOUNT, "p": 50},
        {"name": "says", "agg": "list", "col": SAY},
        {"name": "top", "agg": "at_max", "col": SAY, "by": AMOUNT},
    ]})  # fmt: skip
    assert api.names(nid) == [KEY, "Tot $", 'p "50"', "says", "top"]
    # every key is on one row only
    found = {row[0]: row[1:] for row in api.rows(nid)}
    assert found == {"k1": (10.0, 10.0, "a,b", "a,b"), "K1 ": (-5.0, -5.0, "b", "b"), "k2": (0.0, 0.0, None, None), None: (7.0, 7.0, "d", "d"), "k3": (3.5, 3.5, "e", "e")}


def test_subtotals_over_two_odd_names(api, left):
    nid = api.node("group", [left], {"by": [{"col": GRP}, {"col": KEY}], "aggs": [{"name": "s", "agg": "sum", "col": AMOUNT}], "subtotals": True})
    rows = api.rows(nid)
    # the grand total is last and is the sum of every amount: 10 - 5 + 0 + 7 + 3.5
    assert rows[-1][2] == sum(AMOUNTS) and len(rows) == 5 + 4 + 1  # five groups, four first-level totals, one grand total
    # "g 1" holds k1 and "K1 ": 10 - 5
    g1 = [row for row in rows if row[0] == "g 1"]
    assert sorted(row[2] for row in g1) == [-5.0, 5.0, 10.0]


def test_a_pivot_across_values_that_differ_only_in_capitals(api, left):
    nid = api.node("pivot", [left], {"rows": [{"col": KEY}], "columns": {"col": GRP}, "value": {"agg": "sum", "col": AMOUNT}, "only": ["g 1", None]})
    assert len(api.names(nid)) == 3  # the key and exactly the two listed values; "G 1" and "g 2" get none
    found = {row[0]: row[1:] for row in api.rows(nid)}
    # k2's "G 1" is not "g 1"; the row with no key is the one with no group (7)
    assert found == {"k1": (10.0, 0.0), "K1 ": (-5.0, 0.0), "k2": (0.0, 0.0), None: (0.0, 7.0), "k3": (0.0, 0.0)}


def test_unpivot_odd_names_into_odd_names(api, left):
    nid = api.node("unpivot", [left], {"columns": [AMOUNT, SAY], "names_to": "col name", "values_to": 'v "x"'})
    assert api.names(nid) == [KEY, WHEN, GRP, "col name", 'v "x"']
    assert api.col(nid, "col name") == [AMOUNT, SAY] * 5
    assert [row[1] for row in api.rows(nid, "col name", 'v "x"') if row[0] == SAY] == ["a,b", "b", None, "d", "e"]


def test_a_json_list_column_with_a_space_in_its_name(api):
    nid = api.table("js", ["j s", "k"], [['["a","b"]', "1"], ["[]", "2"], [None, "3"], ['["c", null]', "4"], ["not json", "5"], ["[1, 2.5]", "6"]])
    out = api.node("explode", [nid], {"col": "j s", "how": "json", "position": True})
    # an empty list, a blank and a cell that is not a list each stay as one row with no item number
    assert api.rows(out, "k", "j s") == [("1", "a"), ("1", "b"), ("2", None), ("3", None), ("4", "c"), ("4", None), ("5", "not json"), ("6", "1"), ("6", "2.5")]
    assert [row[0] for row in api.rows(out, api.names(out)[1])] == [1, 2, None, None, 1, 2, None, 1, 2]


# --- steps on odd names ------------------------------------------------------------------------------------------


def levenshtein(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def test_row_steps_on_odd_names(api, left):
    api.step(left, "dedupe", {"keys": [GRP], "keep": "repeats"})
    assert api.col(left, KEY) == ["k1", "K1 "]  # only "g 1" repeats: "G 1" is another value, blanks are one
    api.post("/undo")
    api.step(left, "top_rows", {"order": [{"col": AMOUNT, "dir": "desc"}], "n": 1, "by": [GRP]})
    assert api.col(left, KEY) == ["k1", "k2", None, "k3"]


def test_names_with_quotes_and_symbols_are_tidied(api, left):
    api.step(left, "tidy_names", {"style": "snake", "symbols": True})
    assert api.names(left) == ["key_id", "say_hi", "amount", "when", "grp"]


def test_text_steps_on_odd_names(api, left):
    api.step(left, "split", {"col": SAY, "mode": "text", "by": ",", "into": ["p 1", 'p "2"']})
    assert api.rows(left, "p 1", 'p "2"') == [("a", "b"), ("b", None), (None, None), ("d", None), ("e", None)]
    api.step(left, "make_id", {"how": "columns", "cols": [KEY, SAY], "name": "id"})
    by_hand = [hashlib.sha256(chr(31).join("" if part is None else part for part in (row[0], row[1])).encode()).hexdigest() for row in LEFT]
    assert api.col(left, "id") == by_hand
    api.step(left, "similar", {"col": KEY, "against": "column", "to": GRP, "how": "edits", "name": "d"})
    assert api.col(left, "d") == [None if row[0] is None or row[4] is None else levenshtein(row[0].lower(), row[4].lower()) for row in LEFT]
    api.step(left, "formula", {"to": "each", "cols": [AMOUNT], "expr": "value * 2", "suffix": " x2"})
    assert api.col(left, AMOUNT + " x2") == [2 * x for x in AMOUNTS]


def test_window_steps_on_odd_names(api, left):
    order = [{"col": WHEN, "dir": "asc"}]
    api.step(left, "moving", {"col": AMOUNT, "fn": "avg", "n": 2, "order": order, "by": [GRP], "name": "mv"})
    api.step(left, "rank", {"col": AMOUNT, "dir": "desc", "ties": "percent", "by": [GRP], "name": "r"})
    api.step(left, "shift", {"col": AMOUNT, "fn": "last", "by": [GRP], "order": order, "name": "lst"})
    # "g 1": k1 (01-31, 10) then "K1 " (02-28, -5); every other group has one row
    assert api.col(left, "mv") == [None, (10 - 5) / 2, None, None, None]
    assert api.col(left, "r") == [0.0, 100.0, 0.0, 0.0, 0.0]
    assert api.col(left, "lst") == [-5.0, -5.0, 0.0, 7.0, 3.5]


def test_calculated_steps_on_odd_names(api, left):
    api.step(left, "date_add", {"col": WHEN, "amount": "column", "other": AMOUNT, "unit": "days", "name": "moved"})
    expected = [None if row[3] is None else datetime.fromisoformat(row[3]) + timedelta(days=x) for row, x in zip(LEFT, AMOUNTS)]
    assert api.col(left, "moved") == [None if m is None else m.strftime("%Y-%m-%d %H:%M:%S") for m in expected]
    api.step(left, "math", {"col": AMOUNT, "fn": "divide", "with": "column", "other": AMOUNT, "name": "self"})
    assert api.col(left, "self") == [1.0, 1.0, None, 1.0, 1.0]  # 0 / 0 has no answer
    api.step(left, "if_else", {"cases": [
        {"where": {"col": AMOUNT, "op": "<", "value": 0}, "then": "neg"},
        {"where": {"col": SAY, "op": "is_blank"}, "then": {"col": KEY}},
    ], "otherwise": {"expr": f'upper("{GRP}")'}, "name": "c"})  # fmt: skip
    assert api.col(left, "c") == ["G 1", "neg", "k2", None, "G 2"]


# --- a table kind whose input changes in the middle -----------------------------------------------------------------


def test_a_step_in_the_middle_of_the_input_of_a_join_and_a_summary(api):
    a = api.table("A b", ["k ey", "v"], [["x", "1"], ["y", "2"], ["x", "3"], [None, "4"]], {"v": "int"})
    b = api.table("B", ["k ey", "w"], [["x", "10"], ["z", "20"]])
    joined = api.node("join", [a, b], {"how": "left", "on": [{"left": "k ey", "right": "k ey"}]})
    summary = api.node("group", [joined], {"by": [{"col": "k ey"}], "aggs": [{"name": "n", "agg": "count"}, {"name": "s", "agg": "sum", "col": "v"}]})
    every = [("x", 2, 4), ("y", 1, 2), (None, 1, 4)]
    assert api.rows(summary) == every
    mid = api.post(f"/nodes/{a}/steps", {"op": "filter", "params": {"where": {"col": "v", "op": ">", "value": 1}}, "at": 1})["step_id"]
    assert [step["op"] for step in api.case.recipe["nodes"][a]["steps"]] == ["set_types", "filter"]
    above_one = [("x", 1, 3), ("y", 1, 2), (None, 1, 4)]
    assert api.rows(summary) == above_one
    api.ok(api.client.patch(f"{api.base}/nodes/{a}/steps/{mid}", json={"params": {"where": {"col": "v", "op": "<", "value": 4}}}))
    below_four = [("x", 2, 4), ("y", 1, 2)]
    assert api.rows(summary) == below_four
    api.ok(api.client.patch(f"{api.base}/nodes/{a}/steps/{mid}", json={"enabled": False}))
    assert api.rows(summary) == every
    for expected in (below_four, above_one, every):
        api.post("/undo")
        assert api.rows(summary) == expected
    # a rename in the input follows into the join's pair and the summary's group
    api.step(a, "rename", {"map": {"k ey": 'k "ey"'}})
    recipe = api.case.recipe["nodes"]
    assert recipe[joined]["params"]["on"][0]["left"] == 'k "ey"' and recipe[summary]["params"]["by"] == [{"col": 'k "ey"'}]
    assert api.names(summary) == ['k "ey"', "n", "s"] and api.rows(summary) == every


# --- numbers too large to be a count --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "op, params",
    [
        ("shift", {"col": "x", "fn": "prev", "n": 1e308}),
        ("shift", {"col": "x", "fn": "nth", "n": 2**63}),
        ("change", {"col": "x", "n": 1e19}),
        ("top_rows", {"order": [{"col": "x", "dir": "desc"}], "n": 1e19}),
        ("rank", {"col": "x", "ties": "groups", "n": 1e19}),
    ],
)  # fmt: skip
def test_a_count_too_large_for_the_database_is_refused_in_words(api, op, params):
    nid = api.table("t", ["x"], [["1"], ["2"]], {"x": "int"})
    assert "CAST" not in api.refused_step(nid, op, {**params, "order": params.get("order", [{"col": "x", "dir": "asc"}])})


def test_the_largest_count_the_database_holds_still_works(api):
    nid = api.table("t", ["x"], [["1"], ["2"]], {"x": "int"})
    api.step(nid, "shift", {"col": "x", "fn": "prev", "n": 2**63 - 1, "order": [{"col": "x", "dir": "asc"}], "name": "far"})
    assert api.col(nid, "far") == [None, None]


def test_a_table_function_in_a_formula_is_refused_in_words(api):
    nid = api.table("t", ["x"], [["1"]])
    message = api.refused_step(nid, "formula", {"name": "y", "expr": "read_csv('x.csv')"})
    assert "FROM clause" not in message and "scalar" not in message
