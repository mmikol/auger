"""Audit of Rows and Columns (gap list R1-R3, F1, N1, M1-M3) through the HTTP API.

The table holds a name that repeats, the same name in small letters, two blank names, a row that
is blank all over, a negative and a huge price, a zero quantity, dates at the ends of a month and
of a year and on a leap day. Expected rows are worked out by hand or by plain Python loops.
"""

from __future__ import annotations

import statistics

import pytest

from tests.verification.parity.test_audit_kit import api, close, plain  # noqa: F401 - fixture

HEADER = ["id", "name", "nick", "price", "qty", "day"]
ROWS = [
    ["1", "Ann Lee", "Ann Lee", "10.5", "2", "2026-01-31"],
    ["2", "ann lee", "Ann Lee", "10.5", "2", "2026-01-31"],
    ["3", "Ann Lee", "x", "10.55", "5", "2026-02-28"],
    ["4", None, None, None, None, None],
    ["5", "Bob", "Bob", "-3.5", "0", "2026-12-31"],
    ["6", None, "q", "7", "3", "2026-01-01"],
    ["7", "Zoë  Day", None, "1200", "8", "2024-02-29"],
]
PRICE = [None if row[3] is None else float(row[3]) for row in ROWS]
QTY = [None if row[4] is None else int(row[4]) for row in ROWS]
NUMBERS = {"families": ["int", "decimal"]}


@pytest.fixture
def people(api):
    return api.table("people", HEADER, ROWS, {"price": "decimal", "qty": "int", "day": "date"})


def ids(api, nid, op, params) -> list[str]:
    api.step(nid, op, params)
    return api.col(nid, "id")


# --- R1, R2: duplicates ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "params, kept",
    [
        ({"keys": ["name"], "keep": "repeats"}, "1346"),  # Ann Lee twice, blank twice; "ann lee" is another value
        ({"keys": ["name"], "keep": "singles"}, "257"),
        ({"keys": ["price", "qty", "day"], "keep": "repeats"}, "12"),
        ({"keep": "repeats"}, ""),  # no two rows are the same all over
        ({"keep": "singles"}, "1234567"),
        ({"keys": ["name"]}, "12457"),
        ({"keys": ["name"], "keep": "last"}, "23567"),
        ({"keys": ["name"], "keep": "first", "order": [{"col": "qty", "dir": "desc"}]}, "23567"),  # Ann Lee: qty 5 first; blank: qty 3 before the blank qty
        ({"keys": ["name"], "keep": "last", "order": [{"col": "day", "dir": "asc"}]}, "23457"),  # blank dates come last
        ({"keys": ["name"], "keep": "first", "order": [{"col": "day", "dir": "desc"}]}, "23567"),
        ({"keys": ["name"], "keep": "first", "order": [{"col": "price", "dir": "asc"}, {"col": "id", "dir": "desc"}]}, "12567"),
    ],
)  # fmt: skip
def test_duplicates_kept_and_removed(api, people, params, kept):
    assert ids(api, people, "dedupe", params) == list(kept)


def test_duplicates_in_a_table_with_no_rows_and_a_wrong_choice(api, people):
    zero = api.table("zero", ["a", "b"], [])
    assert ids_of_zero(api, zero) == []
    assert "some" in api.refused_step(people, "dedupe", {"keep": "some"})
    api.refused_step(people, "dedupe", {"keys": ["nope"]})


def ids_of_zero(api, zero) -> list:
    api.step(zero, "dedupe", {"keys": ["a"], "keep": "repeats"})
    return api.rows(zero)


# --- R3: top rows by several columns -----------------------------------------------------------------


@pytest.mark.parametrize(
    "params, kept",
    [
        ({"order": [{"col": "price", "dir": "desc"}, {"col": "qty", "dir": "asc"}], "n": 2}, "37"),
        ({"order": [{"col": "price", "dir": "desc"}, {"col": "qty", "dir": "asc"}], "n": 3}, "137"),  # 1 and 2 tie all the way: the first row wins
        ({"order": [{"col": "qty", "dir": "asc"}, {"col": "price", "dir": "desc"}], "n": 3}, "125"),
        ({"order": [{"col": "qty", "dir": "desc"}], "n": 1, "by": ["name"]}, "23567"),  # row 4 has no qty: never kept
        ({"order": [{"col": "price", "dir": "asc"}], "n": 100}, "123567"),
        ({"col": "price", "which": "top", "n": 2}, "37"),  # an old recipe
        ({"col": "price", "which": "bottom", "n": 2}, "56"),
    ],
)  # fmt: skip
def test_top_rows(api, people, params, kept):
    assert ids(api, people, "top_rows", params) == list(kept)


@pytest.mark.parametrize("params", [{"n": 2}, {"order": [], "n": 3}, {"order": [{"col": "price", "dir": "asc"}], "n": 0}, {"order": [{"col": "price", "dir": "asc"}], "n": 1.5}, {"order": [{"col": "zz", "dir": "asc"}], "n": 1}])  # fmt: skip
def test_top_rows_that_cannot_be_read_are_refused_in_words(api, people, params):
    api.refused_step(people, "top_rows", params)


# --- F1: a column against a column ---------------------------------------------------------------------


def holds(a, op: str, b) -> bool:
    if op == "=":
        return a == b  # two blanks are the same
    if op == "!=":
        return a != b
    if a is None or b is None:
        return False  # a blank is neither more nor less
    return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


@pytest.mark.parametrize("op", ["<", "<=", ">", ">=", "=", "!="])
def test_a_number_column_against_a_number_column(api, people, op):
    expected = [row[0] for row, q, p in zip(ROWS, QTY, PRICE) if holds(q, op, p)]
    assert ids(api, people, "filter", {"where": {"col": "qty", "op": op, "value_col": "price"}}) == expected


@pytest.mark.parametrize("op", ["=", "!=", "<", ">"])
def test_a_text_column_against_a_text_column(api, people, op):
    expected = [row[0] for row in ROWS if holds(row[1], op, row[2])]
    assert ids(api, people, "filter", {"where": {"col": "name", "op": op, "value_col": "nick"}}) == expected


def test_a_column_condition_removes_and_sits_in_groups(api, people):
    assert ids(api, people, "filter", {"where": {"col": "name", "op": "=", "value_col": "nick"}, "mode": "remove"}) == list("2367")
    api.post("/undo")
    where = {"any": [{"col": "qty", "op": ">", "value_col": "price"}, {"not": {"col": "name", "op": "=", "value_col": "nick"}}]}
    assert ids(api, people, "filter", {"where": where}) == list("23567")
    sentence = list(api.status(people)["sentences"].values())[-1]
    assert all(name in sentence for name in ("qty", "price", "name", "nick"))  # the words are another agent's: only that the columns are named


def test_a_date_column_against_a_date_column(api):
    nid = api.table("d", ["id", "due", "paid"], [["1", "2026-01-31", "2026-02-01"], ["2", "2026-12-31", "2026-12-31"], ["3", "2027-01-01", "2026-12-31"], ["4", None, "2026-01-01"], ["5", None, None]], {"due": "date", "paid": "date"})  # fmt: skip
    assert ids(api, nid, "filter", {"where": {"col": "due", "op": "<", "value_col": "paid"}}) == ["1"]
    api.post("/undo")
    assert ids(api, nid, "filter", {"where": {"col": "due", "op": ">=", "value_col": "paid"}}) == ["2", "3"]
    api.post("/undo")
    assert ids(api, nid, "filter", {"where": {"col": "due", "op": "=", "value_col": "paid"}}) == ["2", "5"]


@pytest.mark.parametrize(
    "where",
    [{"col": "name", "op": "contains", "value_col": "nick"}, {"col": "name", "op": "=", "value_col": "qty"}, {"col": "name", "op": "=", "value_col": "zz"}, {"col": "day", "op": "<", "value_col": "price"}],
)  # fmt: skip
def test_a_column_condition_that_cannot_be_read_is_refused_in_words(api, people, where):
    api.refused_step(people, "filter", {"where": where})


# --- N1: tidy column names -------------------------------------------------------------------------------

NAMES = ["Order ID", "  unit Price ($)", "naïve Café", "x", "2nd place", 'q"t', "ALLCAPS", "camelCaseName", "a__b--c"]


@pytest.fixture
def named(api):
    return api.table("names", NAMES, [["1"] * len(NAMES)])


@pytest.mark.parametrize(
    "params, expected",
    [
        ({}, ["order_id", "unit_price", "naïve_café", "x", "2nd_place", "q_t", "allcaps", "camel_case_name", "a_b_c"]),
        ({"style": "upper"}, ["ORDER ID", "UNIT PRICE", "NAÏVE CAFÉ", "X", "2ND PLACE", "Q T", "ALLCAPS", "CAMELCASENAME", "A__B C"]),
        ({"style": "lower", "symbols": False}, ["order id", "unit price ($)", "naïve café", "x", "2nd place", 'q"t', "allcaps", "camelcasename", "a__b--c"]),
        ({"style": "title"}, ["Order Id", "Unit Price", "Naïve Café", "X", "2nd Place", "Q T", "Allcaps", "Camel Case Name", "A B C"]),
        ({"style": "snake", "cols": ["Order ID", "x"]}, ["order_id", "unit Price ($)", "naïve Café", "x", "2nd place", 'q"t', "ALLCAPS", "camelCaseName", "a__b--c"]),
    ],
)  # fmt: skip
def test_names_are_tidied(api, named, params, expected):
    seen = api.post(f"/nodes/{named}/steps/preview", {"op": "tidy_names", "params": params})
    assert seen["ok"] and [column["name"] for column in seen["columns"]] == expected
    api.step(named, "tidy_names", params)
    assert api.names(named) == expected and api.rows(named) == [tuple(["1"] * len(NAMES))]


def test_tidied_names_are_saved_as_a_rename_that_later_steps_follow(api, named):
    api.step(named, "filter", {"where": {"col": "Order ID", "op": "=", "value": "1"}})
    first = api.case.recipe["nodes"][named]["steps"][0]["id"]
    # the tidy goes in front of the filter: the filter follows the new name
    state = api.post(f"/nodes/{named}/steps", {"op": "tidy_names", "params": {}, "at": 0})
    saved = api.recipe_step(named, state["step_id"])
    assert saved["op"] == "rename" and saved["params"]["map"]["Order ID"] == "order_id"
    assert state["nodes"][named]["status"] == "ok" and len(api.rows(named)) == 1
    assert [step["id"] for step in api.case.recipe["nodes"][named]["steps"]] == [state["step_id"], first]
    assert api.recipe_step(named, first)["params"]["where"]["col"] == "order_id"
    assert plain(api.refused_step(named, "tidy_names", {}))  # nothing left to tidy
    assert "camel" in api.refused_step(named, "tidy_names", {"style": "camel"})


def test_two_names_that_tidy_to_the_same_are_kept_apart(api):
    nid = api.table("t", ["Order ID", "order_id", "ORDER  ID"], [["1", "2", "3"]])
    api.step(nid, "tidy_names", {})
    names = api.names(nid)
    assert len(set(names)) == 3 and "order_id" in names and api.rows(nid) == [("1", "2", "3")]


# --- M1, M2: several columns, or every column of a kind ------------------------------------------------------


def half_up(value: float, places: int = 0) -> float:
    scaled = abs(value) * 10**places
    whole = int(scaled + 0.5 + 1e-9)
    return (whole / 10**places) * (1 if value >= 0 else -1)


def test_round_every_number_column(api, people):
    api.step(people, "round", {"cols": NUMBERS, "places": 0})
    assert api.col(people, "price") == [None if p is None else half_up(p) for p in PRICE] == [11, 11, 11, None, -4, 7, 1200]
    assert api.col(people, "qty") == QTY
    assert api.recipe_step(people, api.case.recipe["nodes"][people]["steps"][-1]["id"])["params"]["cols"] == NUMBERS  # kept as asked, read when built


def test_round_in_other_ways_and_under_a_new_name(api, people):
    api.step(people, "round", {"cols": ["price", "qty"], "fn": "floor", "multiple": 5})
    assert api.rows(people, "price", "qty") == [(10, 0), (10, 0), (10, 5), (None, None), (-5, 0), (5, 0), (1200, 5)]
    api.post("/undo")
    api.step(people, "round", {"cols": ["price", "qty"], "places": 1, "name": "r"})
    assert api.names(people) == ["id", "name", "nick", "price", "price_r", "qty", "qty_r", "day"]
    assert api.col(people, "price_r") == [10.5, 10.5, 10.6, None, -3.5, 7, 1200] and api.col(people, "price") == PRICE
    api.post("/undo")
    api.step(people, "round", {"col": "price", "fn": "ceil"})  # an old recipe
    assert api.col(people, "price") == [11, 11, 11, None, -3, 7, 1200]


def test_cap_several_columns(api, people):
    api.step(people, "clip", {"cols": ["price", "qty"], "low": 0, "high": 10})
    cap = lambda v: None if v is None else min(max(v, 0), 10)  # noqa: E731
    assert api.col(people, "price") == [cap(p) for p in PRICE] and api.col(people, "qty") == [cap(q) for q in QTY]
    api.post("/undo")
    api.step(people, "clip", {"cols": NUMBERS, "high": 4, "name": "cap"})
    assert api.col(people, "price_cap") == [4, 4, 4, None, -3.5, 4, 4] and api.col(people, "qty_cap") == [2, 2, 4, None, 0, 3, 4]
    api.post("/undo")
    api.step(people, "clip", {"col": "price", "low": 0})
    assert api.col(people, "price")[4] == 0


def test_pad_several_columns(api, people):
    api.step(people, "pad", {"cols": ["id", "qty"], "width": 3})
    assert api.col(people, "id") == [f"00{i}" for i in range(1, 8)]
    assert api.col(people, "qty") == [None if q is None else str(q).rjust(3, "0") for q in QTY]
    api.post("/undo")
    api.step(people, "pad", {"cols": ["name"], "width": 4, "with": "*"})
    assert api.col(people, "name") == ["Ann Lee", "ann lee", "Ann Lee", None, "*Bob", None, "Zoë  Day"]  # longer text is not cut
    api.post("/undo")
    api.step(people, "pad", {"col": "id", "width": 3, "side": "right", "with": "ab"})
    assert api.col(people, "id")[0] == "1ab"


def test_fill_several_columns(api, people):
    filled = lambda values, with_: [with_ if v is None else v for v in values]  # noqa: E731
    prices, qtys = [p for p in PRICE if p is not None], [q for q in QTY if q is not None]
    api.step(people, "fill", {"cols": ["price", "qty"], "mode": "avg"})
    assert all(close(a, b) for a, b in zip(api.col(people, "price"), filled(PRICE, statistics.mean(prices))))
    assert all(close(a, b) for a, b in zip(api.col(people, "qty"), filled(QTY, statistics.mean(qtys))))
    api.post("/undo")
    api.step(people, "fill", {"cols": NUMBERS, "mode": "median"})
    assert api.col(people, "price")[3] == statistics.median(prices) == 10.5 and api.col(people, "qty")[3] == statistics.median(qtys) == 2.5
    api.post("/undo")
    api.step(people, "fill", {"cols": ["name", "qty"], "mode": "common"})
    assert api.col(people, "name")[3] == api.col(people, "name")[5] == "Ann Lee" and api.col(people, "qty")[3] == 2
    api.post("/undo")
    api.step(people, "fill", {"cols": ["name", "day"], "mode": "down"})
    assert api.rows(people, "name", "day")[3:6] == [("Ann Lee", "2026-02-28"), ("Bob", "2026-12-31"), ("Bob", "2026-01-01")]
    api.post("/undo")
    api.step(people, "fill", {"cols": ["price"], "mode": "up"})
    assert api.col(people, "price")[3] == -3.5
    api.post("/undo")
    api.step(people, "fill", {"cols": ["price"], "mode": "avg", "by": ["name"]})
    assert api.col(people, "price")[3] == 7  # the other row with a blank name
    api.post("/undo")
    api.step(people, "fill", {"col": "price", "mode": "value", "value": "0"})
    assert api.col(people, "price")[3] == 0


def test_date_part_and_text_length_of_several_columns(api, people):
    api.step(people, "date_part", {"cols": ["day"], "part": "month"})
    assert api.col(people, "day_month") == [1, 1, 2, None, 12, 1, 2]
    api.step(people, "date_part", {"col": "day", "part": "year", "name": "y"})
    assert api.col(people, "y") == [2026, 2026, 2026, None, 2026, 2026, 2024]
    api.step(people, "text_length", {"cols": ["id", "name"]})
    assert api.col(people, "id_length") == [1] * 7
    assert api.col(people, "name_length") == [None if row[1] is None else len(row[1]) for row in ROWS]


@pytest.mark.parametrize(
    "op, params",
    [
        ("round", {"cols": {"families": ["bool"]}}), ("round", {"cols": ["name"]}), ("round", {"cols": []}), ("clip", {"cols": ["price"]}),
        ("clip", {"cols": ["price"], "low": 5, "high": 1}), ("pad", {"cols": ["id"], "width": 0}), ("pad", {"cols": ["id"], "width": 3, "with": ""}),
        ("fill", {"cols": ["name"], "mode": "avg"}), ("fill", {"cols": ["price"], "mode": "value", "value": "abc"}), ("date_part", {"cols": ["name"], "part": "month"}),
        ("text_length", {"cols": ["nope"]}), ("round", {"cols": {"families": ["colour"]}}),
    ],
)  # fmt: skip
def test_several_columns_that_cannot_be_worked_on_are_refused_in_words(api, people, op, params):
    api.refused_step(people, op, params)


# --- M3: formula with more columns, and one formula for each column ------------------------------------------


def test_several_calculated_columns_in_one_step(api, people):
    api.step(people, "formula", {"name": "a", "expr": "qty * 2", "more": [{"name": "b", "expr": "a + 1"}, {"name": "c d", "expr": "upper(name)"}]})
    doubled = [None if q is None else q * 2 for q in QTY]
    assert api.col(people, "a") == doubled and api.col(people, "b") == [None if a is None else a + 1 for a in doubled]
    assert api.col(people, "c d") == [None if row[1] is None else row[1].upper() for row in ROWS]


def test_one_formula_for_each_column(api, people):
    api.step(people, "formula", {"to": "each", "cols": ["price", "qty"], "expr": "value * 2", "suffix": "_x2"})
    assert api.names(people) == ["id", "name", "nick", "price", "price_x2", "qty", "qty_x2", "day"]
    assert all(close(a, None if p is None else p * 2) for a, p in zip(api.col(people, "price_x2"), PRICE))
    assert api.col(people, "qty_x2") == [None if q is None else q * 2 for q in QTY]
    api.post("/undo")
    api.step(people, "formula", {"to": "each", "cols": {"families": ["text"]}, "expr": "upper(value)"})
    assert api.names(people) == HEADER and api.col(people, "nick") == [None if row[2] is None else row[2].upper() for row in ROWS]
    assert api.col(people, "price") == PRICE
    api.post("/undo")
    # the word inside quotes is text, not the column
    api.step(people, "formula", {"to": "each", "cols": ["name"], "expr": "'value: ' || value"})
    assert api.col(people, "name")[0] == "value: Ann Lee" and api.col(people, "name")[3] is None


def test_an_old_formula_reads_as_before(api, people):
    api.step(people, "formula", {"name": "v", "expr": "price * qty", "after": "id"})
    assert api.names(people)[:2] == ["id", "v"]
    assert all(close(a, None if p is None else p * q) for a, p, q in zip(api.col(people, "v"), PRICE, QTY))


@pytest.mark.parametrize(
    "params",
    [
        {"name": "a", "expr": "qty +"}, {"name": "a", "expr": "nope * 2"}, {"name": "a", "expr": "sum(qty)"},
        {"name": "a", "expr": "qty", "more": [{"name": "a", "expr": "1"}]}, {"name": "", "expr": "1"},
        {"name": "a", "expr": "(select 1 from people)"}, {"name": "a", "expr": "1; drop table x"}, {"to": "each", "expr": "value +"},
        {"name": "a", "expr": "qty", "more": [{"name": "b", "expr": "nope"}]}, {"name": "a", "expr": "read_csv('x.csv')"},
    ],
)  # fmt: skip
def test_a_formula_that_does_not_work_is_refused_in_words(api, people, params):
    api.refused_step(people, "formula", params)


def test_a_formula_that_fails_on_a_value_says_so_in_words(api, people):
    state = api.post(f"/nodes/{people}/steps", {"op": "formula", "params": {"name": "a", "expr": "CAST(name AS INTEGER)"}})
    status = state["nodes"][people]
    assert status["status"] != "ok" and "Ann Lee" in plain(status["error"]["message"])
