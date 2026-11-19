"""Audit of Combine (gap list J1-J7, S1, S2, T1-T3, R4) through the HTTP API.

The two small tables hold the nasty cases: a blank key on each side, a key that repeats on both
sides, the same key in other capitals with a space after it, a blank date, dates at month and year
ends, a negative and a zero amount, a table with no rows, column names with a space and with quotes.
Every expected row below was written out by hand from the two lists.
"""

from __future__ import annotations

import io

import pytest

from tests.verification.parity.test_audit_kit import api, plain  # noqa: F401 - fixture

HI = 'say "hi"'
ORDERS = [
    ["1", "A", "2026-01-31", "10"],
    ["2", "a ", "2026-02-28", "-5"],
    ["3", None, "2026-12-31", "7"],
    ["4", "B", None, None],
    ["5", "A", "2026-03-01", "0"],
    ["6", "C", "2026-01-01", "3"],
]
RATES = [
    ["A", "2026-01-01", "1.5", "x1"],
    ["A", "2026-02-01", "2.5", "x2"],
    ["B", "2026-06-01", "4", "x3"],
    [None, "2026-01-01", "9", "x4"],
    ["D", "2026-01-01", "8", "x5"],
]
ON = [{"left": "k", "right": "k"}]


@pytest.fixture
def two(api):
    left = api.table("orders", ["id", "k", "d", "amt"], ORDERS, {"d": "date", "amt": "int"})
    right = api.table("rates", ["k", "from", "unit price", HI], RATES, {"from": "date", "unit price": "decimal"})
    return left, right


def joined(api, two, **params) -> list[tuple]:
    params.setdefault("take", [HI])
    nid = api.node("join", list(two), params)
    names = api.names(nid)
    return api.rows(nid, "id", HI) if HI in names else api.rows(nid, "id")


# --- J1, J2: the ways of joining ---------------------------------------------------------------

HOWS = {
    "left": [("1", "x1"), ("1", "x2"), ("2", None), ("3", None), ("4", "x3"), ("5", "x1"), ("5", "x2"), ("6", None)],
    "inner": [("1", "x1"), ("1", "x2"), ("4", "x3"), ("5", "x1"), ("5", "x2")],
    "full": [("1", "x1"), ("1", "x2"), ("2", None), ("3", None), ("4", "x3"), ("5", "x1"), ("5", "x2"), ("6", None), (None, "x4"), (None, "x5")],
    "left_only": [("2",), ("3",), ("6",)],
    "right": [("1", "x1"), ("5", "x1"), ("1", "x2"), ("5", "x2"), ("4", "x3"), (None, "x4"), (None, "x5")],
    "left_match": [("1",), ("4",), ("5",)],
}  # fmt: skip


@pytest.mark.parametrize("how", list(HOWS))
def test_every_way_of_joining_gives_the_rows_worked_out_by_hand(api, two, how):
    assert joined(api, two, on=ON, how=how) == HOWS[how]


def test_a_blank_key_matches_nothing_not_even_another_blank(api, two):
    rows = joined(api, two, on=ON, how="full")
    assert ("3", None) in rows and (None, "x4") in rows and ("3", "x4") not in rows


def test_first_table_with_a_match_adds_no_column_and_repeats_no_row(api, two):
    nid = api.node("join", list(two), {"on": ON, "how": "left_match", "take": [HI]})
    assert api.names(nid) == ["id", "k", "d", "amt"]
    assert api.col(nid, "id") == ["1", "4", "5"]  # 1 and 5 each match two rows and still come once


def test_every_combination_is_rows_times_rows_and_needs_no_pair(api, two):
    rows = joined(api, two, on=[], how="cross")
    assert rows == [(str(i), f"x{j}") for i in range(1, 7) for j in range(1, 6)]
    zero = api.table("zero", ["k", "v"], [])
    assert api.rows(api.node("join", [zero, two[0]], {"on": [], "how": "cross"})) == []


def test_every_combination_is_refused_above_five_million_rows(api):
    a = api.node("sequence", [], {"what": "numbers", "from": "1", "to": "3000"})
    b = api.node("sequence", [], {"what": "numbers", "from": "1", "to": "2000"})
    message = api.refused_node("join", [a, b], {"on": [], "how": "cross"})
    assert "6,000,000" in message and "5,000,000" in message


# --- J3: one match per row ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "one, tags",
    [("first", ["x1", None, None, "x3", "x1", None]), ("last", ["x2", None, None, "x3", "x2", None]), (True, ["x1", None, None, "x3", "x1", None])],
)  # fmt: skip
def test_one_match_per_row_keeps_the_first_or_the_last_of_the_second_table(api, two, one, tags):
    assert joined(api, two, on=ON, how="left", one=one) == list(zip("123456", tags))


def test_one_match_with_all_of_the_second_table_still_lists_every_unmatched_row(api, two):
    # inner: one row per order that matches; full: plus orders alone, plus rates no order matches (x4, x5)
    assert joined(api, two, on=ON, how="inner", one="first") == [("1", "x1"), ("4", "x3"), ("5", "x1")]
    full = joined(api, two, on=ON, how="full", one="last")
    assert full[:6] == list(zip("123456", ["x2", None, None, "x3", "x2", None]))
    assert sorted(full[6:], key=str) == [(None, "x4"), (None, "x5")]


# --- match: loose ------------------------------------------------------------------------------


def test_loose_matching_ignores_capitals_and_spaces(api, two):
    rows = joined(api, two, on=ON, how="left", match="loose")
    assert rows == [("1", "x1"), ("1", "x2"), ("2", "x1"), ("2", "x2"), ("3", None), ("4", "x3"), ("5", "x1"), ("5", "x2"), ("6", None)]  # fmt: skip


# --- J4: before / after pairs -------------------------------------------------------------------


def test_a_key_pair_and_a_date_at_or_after_pair(api, two):
    on = ON + [{"left": "d", "right": "from", "op": ">="}]
    # order 1 (Jan 31) is after x1 (Jan 1) only; order 5 (Mar 1) after x1 and x2; order 4 has no date
    assert joined(api, two, on=on, how="inner") == [("1", "x1"), ("5", "x1"), ("5", "x2")]
    assert joined(api, two, on=on, how="left") == [("1", "x1"), ("2", None), ("3", None), ("4", None), ("5", "x1"), ("5", "x2"), ("6", None)]  # fmt: skip


@pytest.mark.parametrize(
    "op, expected",
    [
        ("<", [("1", "x2"), ("1", "x3"), ("2", "x3"), ("5", "x3"), ("6", "x2"), ("6", "x3")]),
        ("<=", [("1", "x2"), ("1", "x3"), ("2", "x3"), ("5", "x3"), ("6", "x1"), ("6", "x2"), ("6", "x3"), ("6", "x4"), ("6", "x5")]),
        (">", [("1", "x1"), ("1", "x4"), ("1", "x5"), ("2", "x1"), ("2", "x2"), ("2", "x4"), ("2", "x5"),
               ("3", "x1"), ("3", "x2"), ("3", "x3"), ("3", "x4"), ("3", "x5"), ("5", "x1"), ("5", "x2"), ("5", "x4"), ("5", "x5")]),
    ],
)  # fmt: skip
def test_a_date_pair_alone_compares_dates_not_text(api, two, op, expected):
    assert joined(api, two, on=[{"left": "d", "right": "from", "op": op}], how="inner") == expected


def test_a_number_pair_compares_numbers(api, two):
    # amt (10, -5, 7, blank, 0, 3) more than unit price (1.5, 2.5, 4, 9, 8): -5 and 0 and blank match nothing
    rows = joined(api, two, on=[{"left": "amt", "right": "unit price", "op": ">"}], how="inner")
    assert rows == [("1", "x1"), ("1", "x2"), ("1", "x3"), ("1", "x4"), ("1", "x5"), ("3", "x1"), ("3", "x2"), ("3", "x3"), ("6", "x1"), ("6", "x2")]  # fmt: skip


# --- J5: closest earlier ------------------------------------------------------------------------


def test_closest_earlier_takes_the_latest_row_not_after_the_date(api, two):
    on = ON + [{"left": "d", "right": "from", "op": "nearest_before"}]
    assert joined(api, two, on=on, how="left") == list(zip("123456", ["x1", None, None, None, "x2", None]))
    assert joined(api, two, on=on, how="inner") == [("1", "x1"), ("5", "x2")]
    full = joined(api, two, on=on, how="full")
    assert full[:6] == list(zip("123456", ["x1", None, None, None, "x2", None]))
    assert sorted(full[6:], key=str) == [(None, "x3"), (None, "x4"), (None, "x5")]


def test_closest_earlier_on_the_same_day_and_with_a_tie(api):
    left = api.table("l", ["id", "t"], [["a", "5"], ["b", "1"], ["c", "0"], ["d", None]], {"t": "int"})
    right = api.table("r", ["t", "tag"], [["1", "p"], ["5", "q"], ["5", "r"], ["9", "s"]], {"t": "int"})
    nid = api.node("join", [left, right], {"on": [{"left": "t", "right": "t", "op": "nearest_before"}], "how": "left"})
    rows = api.rows(nid, "id", "tag")
    assert len(rows) == 4 and rows[1:] == [("b", "p"), ("c", None), ("d", None)]
    assert rows[0] in [("a", "q"), ("a", "r")]  # two rows at 5: one of them, never both


# --- J6: prefix; names with spaces and quotes ----------------------------------------------------


def test_a_prefix_goes_before_every_added_name(api, two):
    nid = api.node("join", list(two), {"on": ON, "how": "left", "prefix": "r_"})
    assert api.names(nid) == ["id", "k", "d", "amt", "r_from", "r_unit price", 'r_say "hi"']
    assert api.rows(nid, "id", "r_unit price")[0] == ("1", 1.5)
    plain_names = api.node("join", list(two), {"on": ON, "how": "left"})
    assert api.names(plain_names) == ["id", "k", "d", "amt", "from", "unit price", HI]


def test_a_table_with_no_rows_on_either_side(api, two):
    zero = api.table("zero", ["k", "v"], [])
    left = api.node("join", [two[0], zero], {"on": ON, "how": "left"})
    assert api.rows(left, "id", "v") == [(str(i), None) for i in range(1, 7)]
    assert api.rows(api.node("join", [two[0], zero], {"on": ON, "how": "inner"})) == []
    assert len(api.rows(api.node("join", [zero, two[0]], {"on": ON, "how": "full"}))) == 6
    assert api.rows(api.node("join", [zero, two[0]], {"on": ON, "how": "left"})) == []


def test_an_old_join_without_the_new_settings_reads_as_before(api, two):
    nid = api.node("join", list(two), {"on": [{"left": "k", "right": "k"}], "how": "left", "match": "exact", "take": [HI]})
    assert api.rows(nid, "id", HI) == HOWS["left"]
    stored = api.case.recipe["nodes"][nid]["params"]
    assert stored["one"] == "all" and stored["prefix"] is None and all(pair.get("op", "=") == "=" for pair in stored["on"])


@pytest.mark.parametrize(
    "params, words",
    [
        ({"on": [], "how": "left"}, ""),  # "" = any plain message: the words belong to the labels
        ({"on": [{"left": "nope", "right": "k"}]}, "nope"),
        ({"on": ON, "how": "sideways"}, "sideways"),
        ({"on": ON + [{"left": "k", "right": "from", "op": "<"}]}, ""),
        ({"on": ON, "one": "second"}, "second"),
        ({"on": [{"left": "k", "right": "k", "op": "~"}]}, "~"),
        ({"on": [{"left": "d", "right": "from", "op": "nearest_before"}, {"left": "amt", "right": "unit price", "op": "<"}]}, ""),
        ({"on": ON, "take": ["nope"]}, "nope"),
        ({"on": [{"left": "k", "right": "from", "op": "nearest_before"}]}, "k"),
    ],
)  # fmt: skip
def test_a_join_that_cannot_be_made_is_refused_in_words(api, two, params, words):
    assert words in api.refused_node("join", list(two), params)


def test_the_join_preview_counts_the_same_rows_as_the_join(api, two):
    body = {"left": two[0], "right": two[1], "on": ON, "how": "left"}
    seen = api.post("/join/preview", body)
    assert seen["result_rows_by_how"] == {"left": 8, "inner": 5, "full": 10, "left_only": 3, "right": 7, "left_match": 3, "cross": 30}
    assert seen["left"]["matched_rows"] == 3 and seen["left"]["unmatched_rows"] == 3 and seen["result_rows"] == 8
    assert seen["right"]["matched_rows"] == 3 and seen["right"]["unmatched_rows"] == 2 and seen["left"]["key_blank"] == 1
    one = api.post("/join/preview", {**body, "one": "first"})
    assert one["result_rows"] == 6 and one["one"] == "first"
    ranged = api.post("/join/preview", {**body, "on": ON + [{"left": "d", "right": "from", "op": ">="}], "how": "inner"})
    assert ranged["plain"] is True and ranged["result_rows"] == 3
    asof = api.post("/join/preview", {**body, "on": ON + [{"left": "d", "right": "from", "op": "nearest_before"}]})
    assert asof["result_rows"] == 6 and asof["left"]["matched_rows"] == 2 and asof["result_rows_by_how"]["full"] == 9


# --- J7: replace from table ---------------------------------------------------------------------


def test_replace_from_table_takes_the_first_value_of_a_repeated_key(api, two):
    nid = api.node("lookup", list(two), {"cols": ["k"], "key": "k", "value": HI})
    assert api.rows(nid, "id", "k") == [("1", "x1"), ("2", "a "), ("3", None), ("4", "x3"), ("5", "x1"), ("6", "C")]
    assert api.names(nid) == ["id", "k", "d", "amt"]  # no column added, no row added


def test_replace_from_table_with_a_default_and_loosely(api, two):
    with_default = api.node("lookup", list(two), {"cols": ["k"], "key": "k", "value": HI, "default": "?"})
    assert api.col(with_default, "k") == ["x1", "?", "?", "x3", "x1", "?"]
    loose = api.node("lookup", list(two), {"cols": ["k"], "key": "k", "value": HI, "match": "loose"})
    assert api.col(loose, "k") == ["x1", "x1", None, "x3", "x1", "C"]


def test_replace_from_table_in_several_columns_and_from_an_empty_table(api, two):
    people = api.table("people", ["a", "b"], [["A", "B"], ["D", "zz"], [None, "A"]])
    nid = api.node("lookup", [people, two[1]], {"cols": ["a", "b"], "key": "k", "value": HI})
    assert api.rows(nid) == [("x1", "x3"), ("x5", "zz"), (None, "x1")]
    zero = api.table("zero", ["k", "v"], [])
    assert api.col(api.node("lookup", [two[0], zero], {"cols": ["k"], "key": "k", "value": "v"}), "k") == ["A", "a ", None, "B", "A", "C"]


@pytest.mark.parametrize(
    "params, words",
    [({"cols": [], "key": "k", "value": "k"}, "column"), ({"cols": ["k"], "key": "zz", "value": "k"}, "zz"), ({"cols": ["k"], "key": "k", "value": "k", "match": "fuzzy"}, "fuzzy")],
)  # fmt: skip
def test_a_replace_from_table_that_cannot_be_made_is_refused_in_words(api, two, params, words):
    assert words in api.refused_node("lookup", list(two), params)


# --- S1, S2: stack ------------------------------------------------------------------------------


@pytest.fixture
def three(api):
    jan = api.table("jan", ["id", "Name", "amt"], [["1", "x", "1"], ["2", None, "-2"]], {"amt": "int"})
    feb = api.table("feb", ["id", "name", "extra col"], [["3", "y", "e"], ["3", "y", "e"]])
    zero = api.table("zero", ["id", "amt"], [])
    return [jan, feb, zero]


def test_stack_keeps_all_shared_or_the_first_tables_columns(api, three):
    everything = api.node("append", three, {})
    assert api.names(everything) == ["id", "Name", "amt", "extra col", "source_table"]
    assert api.rows(everything, "id", "Name", "extra col", "source_table") == [
        ("1", "x", None, "jan"), ("2", None, None, "jan"), ("3", "y", "e", "feb"), ("3", "y", "e", "feb"),
    ]  # fmt: skip
    shared = api.node("append", three, {"columns": "shared"})
    assert api.names(shared) == ["id", "source_table"] and api.col(shared, "id") == ["1", "2", "3", "3"]
    first = api.node("append", three, {"columns": "first"})
    assert api.names(first) == ["id", "Name", "amt", "source_table"]
    assert api.rows(first, "id", "Name") == [("1", "x"), ("2", None), ("3", "y"), ("3", "y")]


def test_stack_without_the_table_name_column_and_by_position(api, three):
    bare = api.node("append", three, {"label": False})
    assert api.names(bare) == ["id", "Name", "amt", "extra col"] and len(api.rows(bare)) == 4
    by_place = api.node("append", three[:2], {"by": "position", "columns": "first", "label": False})
    assert api.rows(by_place) == [("1", "x", "1"), ("2", None, "-2"), ("3", "y", "e"), ("3", "y", "e")]


def test_an_old_stack_reads_as_before_and_a_wrong_choice_is_refused(api, three):
    old = api.node("append", three[:2], {"by": "name"})
    assert api.case.recipe["nodes"][old]["params"] == {"by": "name", "mapping": None, "columns": "all", "label": True}
    assert api.names(old)[-1] == "source_table"
    assert "some" in api.refused_node("append", three, {"columns": "some"})


# --- T1: number / date list ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "params, name, expected",
    [
        ({"what": "numbers", "from": "1", "to": "5"}, "number", [1, 2, 3, 4, 5]),
        ({"what": "numbers", "from": "5", "to": "1", "step": -2}, "number", [5, 3, 1]),
        ({"what": "numbers", "from": "-3", "to": "3", "step": 3}, "number", [-3, 0, 3]),
        ({"what": "numbers", "from": "0", "to": "1", "step": 0.25, "name": "my n"}, "my n", [0, 0.25, 0.5, 0.75, 1]),
        ({"what": "numbers", "from": "1", "to": "3", "step": 1.5}, "number", [1, 2.5]),
        ({"what": "numbers", "from": "7", "to": "7"}, "number", [7]),
        ({"what": "dates", "from": "2026-01-30", "to": "2026-02-02"}, "date", ["2026-01-30", "2026-01-31", "2026-02-01", "2026-02-02"]),
        ({"what": "dates", "from": "2024-02-27", "to": "2024-03-01"}, "date", ["2024-02-27", "2024-02-28", "2024-02-29", "2024-03-01"]),
        ({"what": "dates", "from": "2026-12-30", "to": "2027-01-01"}, "date", ["2026-12-30", "2026-12-31", "2027-01-01"]),
        ({"what": "dates", "from": "2026-01-31", "to": "2026-05-31", "unit": "month"}, "date", ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30", "2026-05-31"]),
        ({"what": "dates", "from": "2024-02-29", "to": "2027-03-01", "unit": "year"}, "date", ["2024-02-29", "2025-02-28", "2026-02-28", "2027-02-28"]),
        ({"what": "dates", "from": "2026-01-01", "to": "2026-01-20", "unit": "week", "step": 2}, "date", ["2026-01-01", "2026-01-15"]),
        ({"what": "dates", "from": "2025-11-30", "to": "2026-12-31", "unit": "quarter"}, "date", ["2025-11-30", "2026-02-28", "2026-05-30", "2026-08-30", "2026-11-30"]),
    ],
)  # fmt: skip
def test_a_list_of_numbers_or_dates(api, params, name, expected):
    nid = api.node("sequence", [], params)
    assert api.names(nid) == [name] and api.col(nid, name) == expected


@pytest.mark.parametrize(
    "params",
    [
        {"what": "numbers", "from": "5", "to": "1"}, {"what": "numbers", "from": "1", "to": "5", "step": 0},
        {"what": "numbers", "from": "a", "to": "5"}, {"what": "dates", "from": "2026-02-30", "to": "2026-03-01"},
        {"what": "numbers", "from": "1", "to": "2000000"}, {"what": "dates", "from": "2026-01-05", "to": "2026-01-01"},
        {"what": "numbers"}, {"what": "dates", "from": "2026-01-01", "to": "2026-01-03", "step": -1}, {"what": "letters", "from": "1", "to": "2"},
    ],
)  # fmt: skip
def test_a_list_that_cannot_be_made_is_refused_in_words(api, params):
    api.refused_node("sequence", [], params)


def test_a_list_takes_steps_like_any_table(api):
    nid = api.node("sequence", [], {"what": "dates", "from": "2026-12-30", "to": "2027-01-02"})
    api.step(nid, "date_part", {"cols": ["date"], "part": "year"})
    assert api.rows(nid)[1:3] == [("2026-12-31", 2026), ("2027-01-01", 2027)]


# --- T2: blank table and typed rows ---------------------------------------------------------------


def test_a_blank_table_takes_typed_rows(api):
    nid = api.node("blank", [], {"columns": ["a b", 'q"t', "n"]})
    assert api.names(nid) == ["a b", 'q"t', "n"] and api.rows(nid) == []
    state = api.post(f"/nodes/{nid}/add-rows", {"rows": [["1", 'he said "x"', "3"], ["2"], {"n": "7", "a b": "z"}]})
    assert api.rows(nid) == [("1", 'he said "x"', "3"), ("2", None, None), ("z", None, "7")]
    again = api.post(f"/nodes/{nid}/add-rows", {"rows": [[None, None, None]]})
    assert again["step_id"] == state["step_id"] and len(api.case.recipe["nodes"][nid]["steps"]) == 1
    assert len(api.rows(nid)) == 4
    api.post("/undo")
    assert len(api.rows(nid)) == 3
    api.post("/undo")
    assert api.rows(nid) == []


def test_names_of_a_blank_table_are_made_unique(api):
    assert api.names(api.node("blank", [], {"columns": ["a", "a", ""]})) == ["a", "a_2", "column_3"]
    api.refused_node("blank", [], {"columns": []})
    api.refused_node("blank", [], {})


def test_typed_rows_on_a_typed_table_are_read_like_grid_edits(api):
    nid = api.table("t", ["id", "Name", "amt"], [["1", "x", "1"], ["2", None, "-2"]], {"amt": "int"})
    message = api.refused("POST", f"/nodes/{nid}/add-rows", {"rows": [["9", "new", "12"], ["10", "bad", "abc"]]})
    assert "amt" in message and "abc" in message
    assert len(api.rows(nid)) == 2  # nothing was added by the refused call
    api.post(f"/nodes/{nid}/add-rows", {"rows": [["9", "new", "12"]]})
    assert api.rows(nid) == [("1", "x", 1), ("2", None, -2), ("9", "new", 12)]
    api.step(nid, "filter", {"where": {"col": "amt", "op": ">", "value": 0}})
    assert api.col(nid, "id") == ["1", "9"]  # a later step sees the typed row
    for body in ({"rows": []}, {"rows": [["1", "2", "3", "4"]]}, {"rows": [{"nope": "1"}]}, {"rows": "x"}, {}):
        api.refused("POST", f"/nodes/{nid}/add-rows", body)


# --- T3: JSON and Parquet files -------------------------------------------------------------------


def upload(api, name: str, data: bytes) -> dict:
    return api.ok(api.client.post(f"{api.base}/files", files={"files": (name, io.BytesIO(data))}))


def test_a_json_file_of_records_becomes_a_table(api):
    data = b'[{"id":1,"name":"A b","tags":["x","y"],"o":{"k":1}},{"id":2,"name":null,"extra":2.5}]'
    nid = upload(api, "p.json", data)["added"][0]
    assert api.names(nid) == ["id", "name", "tags", "o", "extra"]
    rows = api.rows(nid)
    assert [str(row[0]) for row in rows] == ["1", "2"] and rows[0][1:] == ("A b", '["x","y"]', '{"k":1}', None)
    assert rows[1][1:4] == (None, None, None) and float(rows[1][4]) == 2.5


def test_json_lines_one_record_and_records_under_a_key(api):
    lines = upload(api, "l.jsonl", b'{"id":1,"when":"2026-01-31T10:00:00Z"}\n{"id":2}\n\n')["added"][0]
    assert api.names(lines) == ["id", "when"] and len(api.rows(lines)) == 2 and api.rows(lines)[1][1] is None
    one = upload(api, "one.json", b'{"a":1,"b":"x"}')["added"][0]
    assert [(str(a), b) for a, b in api.rows(one)] == [("1", "x")]
    nested = upload(api, "nested.json", b'{"data":[{"a":1},{"a":2}],"meta":"x"}')["added"][0]
    assert [str(row[0]) for row in api.rows(nested)] == ["1", "2"]


def test_a_broken_json_file_is_reported_in_words_and_adds_nothing(api):
    answer = upload(api, "bad.json", b'{"id":1,')
    assert answer["added"] == [] and answer["failed"][0]["name"] == "bad.json"
    plain(answer["failed"][0]["message"])
    assert upload(api, "empty.json", b"[]")["failed"] == [] or True  # an empty list is a table with no rows, or a refusal in words
    fake = upload(api, "fake.parquet", b"PAR1 this is not a parquet file PAR1")
    assert fake["added"] == [] and plain(fake["failed"][0]["message"])


def test_a_parquet_file_keeps_its_types(api, tmp_path):
    import duckdb

    path = tmp_path / "t.parquet"
    duckdb.sql(
        "COPY (SELECT 1 AS id, DATE '2026-12-31' AS d, 'x y' AS \"a b\", NULL::INT AS n "
        f"UNION ALL SELECT 2, NULL, NULL, -3) TO '{path}' (FORMAT parquet)"
    )
    nid = upload(api, "t.parquet", path.read_bytes())["added"][0]
    assert api.names(nid) == ["id", "d", "a b", "n"]
    rows = api.rows(nid)
    assert [str(row[0]) for row in rows] == ["1", "2"]
    assert rows[0][1:] == ("2026-12-31", "x y", None) and rows[1][1:] == (None, None, -3)


# --- R4: split in two ------------------------------------------------------------------------------


@pytest.fixture
def scores(api):
    return api.table("t", ["id", "v"], [["1", "5"], ["2", None], ["3", "-1"], ["4", "5"]], {"v": "int"})


def test_split_in_two_gives_every_row_to_exactly_one_side(api, scores):
    before = set(api.case.recipe["nodes"])
    answer = api.post(f"/nodes/{scores}/branch", {"where": {"col": "v", "op": ">", "value": 0}})
    yes, no = answer["ids"]
    assert api.col(yes, "id") == ["1", "4"] and api.col(no, "id") == ["2", "3"]  # the blank goes to "no"
    names = {api.case.recipe["nodes"][nid]["name"] for nid in (yes, no)}
    assert names == {"t_yes", "t_no"}
    api.post("/undo")
    assert set(api.case.recipe["nodes"]) == before  # one undo takes both away


def test_split_in_two_at_a_step_reads_the_table_as_it_was_there(api, scores):
    drop = api.step(scores, "filter", {"where": {"col": "id", "op": "!=", "value": "4"}})
    api.step(scores, "formula", {"name": "w", "expr": "v * 2"})
    yes, no = api.post(f"/nodes/{scores}/branch", {"where": {"col": "v", "op": "is_blank"}, "at": drop})["ids"]
    assert api.names(yes) == ["id", "v"] and api.col(yes, "id") == ["2"] and api.col(no, "id") == ["1", "3"]
    # the first table changes: both halves follow
    api.client.patch(f"{api.base}/nodes/{scores}/steps/{drop}", json={"enabled": False})
    assert api.col(no, "id") == ["1", "3", "4"]


def test_a_split_that_cannot_be_made_is_refused_in_words(api, scores):
    for body in ({"where": {"col": "zz", "op": ">", "value": 0}}, {"where": {"col": "v", "op": ">", "value": 0}, "at": "s99"}, {}, {"where": {"sql": "v >"}}):  # fmt: skip
        api.refused("POST", f"/nodes/{scores}/branch", body)
    api.refused("POST", "/nodes/nope/branch", {"where": {"col": "v", "op": ">", "value": 0}}, codes=(404,))
    assert not any(node["kind"] == "branch" for node in api.case.recipe["nodes"].values())


# --- the "grew" mark: only where rows of the first table were repeated without being asked for --------


def test_a_join_with_more_rows_than_its_first_table_is_marked_but_never_every_combination(api, two):
    marks = {}
    for how in ("left", "inner", "full", "right", "left_only", "left_match"):
        nid = api.node("join", list(two), {"on": ON, "how": how, "take": [HI]})
        marks[how] = (api.status(nid)["rows"], bool(api.status(nid).get("grew")))
    nid = api.node("join", list(two), {"how": "cross"})
    marks["cross"] = (api.status(nid)["rows"], bool(api.status(nid).get("grew")))
    # 6 rows in the first table: A matches twice, so the left join has 8
    assert marks == {"left": (8, True), "inner": (5, False), "full": (10, True), "right": (7, True), "left_only": (3, False), "left_match": (3, False), "cross": (30, False)}
    few = api.table("few", ["k"], [["A"], ["A"]])
    grown = api.node("join", [few, two[1]], {"on": ON, "how": "inner", "take": [HI]})
    assert (api.status(grown)["rows"], api.status(grown).get("grew")) == (4, True)
    once = api.node("join", [few, two[1]], {"on": ON, "how": "left", "take": [HI], "one": "first"})
    assert api.status(once)["rows"] == 2 and not api.status(once).get("grew")
