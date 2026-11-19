"""Replace from table (J7), Stack options (S1, S2), number and date lists (T1), blank tables and
rows typed by hand (T2), and splitting a table in two (R4). Expected rows are worked out in plain
Python from the lists the tables were made from."""

from __future__ import annotations

import calendar
from datetime import date, timedelta

import pytest

from app import engine, nodes, ops_combine, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, names, rids, status, table
from tests.verification.parity.test_combine_kit import ORDER_COLUMNS, ORDERS, RATE_COLUMNS, RATES, key, tables  # noqa: F401

# ---------------------------------------------------------------- J7: Replace from table

MAP = [["acme", "Acme Ltd", "1"], ["Bolt", "Bolt GmbH", "2"], ["acme", "second spelling", "3"], [None, "blank key", "4"], ["dune", None, "5"]]


@pytest.fixture
def mapping(case) -> str:
    return add_table(case, "names", ["old", "new", "code"], MAP, types={"code": "int"})


def looked_up(value, default=None, loose=False, to=1):
    """What Replace from table makes of one cell: the first mapping row with that key, else the default, else the cell."""
    for row in MAP:
        if key(row[0], loose) is not None and key(row[0], loose) == key(value, loose):
            return row[to]
    return value if default is None else default


@pytest.mark.parametrize("default, loose", [(None, False), ("unknown", False), (None, True), ("unknown", True)])
def test_replace_from_table_swaps_what_it_finds(case, tables, mapping, default, loose):  # noqa: F811
    params = {"cols": ["cust"], "key": "old", "value": "new", "default": default, "match": "loose" if loose else "exact"}
    nid = nodes.add_node(case, "lookup", [tables[0], mapping], params)
    expected = [(o["id"], looked_up(o["cust"], default, loose), o["day"], o["amt"]) for o in ORDERS]
    assert table(case, nid) == expected and names(case, nid) == ORDER_COLUMNS
    assert rids(case, nid) == rids(case, tables[0])  # the same rows, in the same order
    assert ("Acme Ltd" in [row[1] for row in expected]) and ("second spelling" not in [row[1] for row in expected])
    assert any(row[1] is None and o["cust"] == "dune" for row, o in zip(expected, ORDERS)) is True  # found, and the new value is blank


def test_replace_from_table_takes_several_columns_and_other_types(case, mapping):
    nid = add_table(case, "pairs", ["a", "b", "n"], [["acme", "Bolt", "7"], ["zed", "acme", "8"], [None, "dune", "9"]], types={"n": "int"})
    made = nodes.add_node(case, "lookup", [nid, mapping], {"cols": ["a", "b"], "key": "old", "value": "code"})
    assert table(case, made) == [("1", "2", 7), ("zed", "1", 8), (None, "5", 9)]  # a number put into text reads as text
    codes = add_table(case, "codes", ["n", "label"], [["7", "70"], ["9", "90"]], types={"n": "int", "label": "int"})
    made = nodes.add_node(case, "lookup", [nid, codes], {"cols": ["n"], "key": "n", "value": "label", "default": "0"})
    assert table(case, made, "n") == [(70,), (0,), (90,)] and engine.columns(case, made)[2]["family"] == "int"
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "lookup", [nid, codes], {"cols": ["n"], "key": "n", "value": "label", "default": "none"})
    assert caught.value.message == '"none" does not fit the column "n".'
    said = nodes.describe(case.recipe["nodes"][made], case.recipe, case.files)
    assert said == "Map n from codes: n to label"


def test_replace_from_table_refuses_what_is_missing(case, tables, mapping):  # noqa: F811
    good = {"cols": ["cust"], "key": "old", "value": "new"}
    for broken in ({**good, "cols": []}, {**good, "key": None}, {**good, "value": ""}, {**good, "match": "about"}, {**good, "cols": ["nope"]}, {**good, "key": "nope"}):
        with pytest.raises(UserError):
            nodes.add_node(case, "lookup", [tables[0], mapping], broken)
    with pytest.raises(UserError):
        nodes.add_node(case, "lookup", [tables[0]], good)


def test_a_rename_in_either_table_follows_into_the_lookup(case, tables, mapping):  # noqa: F811
    nid = nodes.add_node(case, "lookup", [tables[0], mapping], {"cols": ["cust"], "key": "old", "value": "new"})
    before = table(case, nid)
    add_step(case, mapping, "rename", map={"old": "was", "new": "now"})
    add_step(case, tables[0], "rename", map={"cust": "customer"})
    params = case.recipe["nodes"][nid]["params"]
    assert (params["cols"], params["key"], params["value"]) == (["customer"], "was", "now")
    assert status(case, nid)["status"] == "ok" and table(case, nid) == before


# ---------------------------------------------------------------- S1, S2: Stack


@pytest.fixture
def three(case) -> list[str]:
    a = add_table(case, "jan", ["id", "units", "note"], [["1", "5", "x"], ["2", "6", "y"]])
    b = add_table(case, "feb", ["id", "units", "region"], [["3", "7", "north"]])
    c = add_table(case, "mar", ["units", "id", "extra"], [["8", "4", "z"]])
    return [a, b, c]


def test_stack_keeps_all_the_shared_or_the_first_tables_columns(case, three):
    everything = nodes.add_node(case, "append", three, {})
    assert names(case, everything) == ["id", "units", "note", "region", "extra", "source_table"]
    shared = nodes.add_node(case, "append", three, {"columns": "shared"})
    assert names(case, shared) == ["id", "units", "source_table"]
    assert table(case, shared) == [("1", "5", "jan"), ("2", "6", "jan"), ("3", "7", "feb"), ("4", "8", "mar")]
    first = nodes.add_node(case, "append", three, {"columns": "first"})
    assert names(case, first) == ["id", "units", "note", "source_table"]
    assert table(case, first) == [("1", "5", "x", "jan"), ("2", "6", "y", "jan"), ("3", "7", None, "feb"), ("4", "8", None, "mar")]


def test_stack_without_the_table_name_column(case, three):
    nid = nodes.add_node(case, "append", three, {"columns": "shared", "label": False})
    assert names(case, nid) == ["id", "units"] and table(case, nid) == [("1", "5"), ("2", "6"), ("3", "7"), ("4", "8")]
    assert len(set(rids(case, nid))) == 4
    by_position = nodes.add_node(case, "append", three[:2], {"by": "position", "columns": "first", "label": False})
    assert table(case, by_position) == [("1", "5", "x"), ("2", "6", "y"), ("3", "7", "north")]


def test_stack_options_are_checked_and_old_recipes_still_read(case, three):
    for broken in ({"columns": "some"}, {"label": "yes"}):
        with pytest.raises(UserError):
            nodes.add_node(case, "append", three, broken)
    lonely = add_table(case, "other", ["a"], [["1"]])
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "append", [three[0], lonely], {"columns": "shared"})
    assert caught.value.message == "No column in common."
    nid = nodes.add_node(case, "append", three, {})
    before = table(case, nid)
    assert case.recipe["nodes"][nid]["params"] == {"by": "name", "mapping": None, "columns": "all", "label": True}

    def age(recipe: dict) -> None:
        recipe["nodes"][nid]["params"] = {"by": "name", "mapping": None}

    case.commit("an old recipe", age)
    assert status(case, nid)["status"] == "ok" and table(case, nid) == before
    said = nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files)
    assert said == "Union jan, feb, mar"
    kept = nodes.add_node(case, "append", three, {"columns": "first"})
    assert nodes.describe(case.recipe["nodes"][kept], case.recipe, case.files).endswith(", columns of jan")


# ---------------------------------------------------------------- T1: number and date lists


def add_months(day: date, months: int) -> date:
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


@pytest.mark.parametrize(
    "start, end, step, expected",
    [
        (1, 10, 1, list(range(1, 11))),
        (1, 10, 3, [1, 4, 7, 10]),
        (10, 1, -4, [10, 6, 2]),
        ("0", "1", "0.25", [0, 0.25, 0.5, 0.75, 1]),
        (0.1, 0.5, 0.1, [0.1, 0.2, 0.3, 0.4, 0.5]),
        (5, 5, 2, [5]),
        (-3, 3, 2, [-3, -1, 1, 3]),
    ],
)
def test_a_list_of_numbers(case, start, end, step, expected):
    nid = nodes.add_node(case, "sequence", [], {"from": start, "to": end, "step": step})
    assert [row[0] for row in table(case, nid)] == expected and names(case, nid) == ["number"]
    assert rids(case, nid) == [str(n) for n in range(1, len(expected) + 1)]


@pytest.mark.parametrize(
    "start, end, step, unit",
    [
        ("2026-01-01", "2026-03-15", 1, "day"), ("2026-01-01", "2026-03-15", 10, "day"), ("2026-01-05", "2026-04-01", 2, "week"),
        ("2026-01-31", "2027-03-31", 1, "month"), ("2024-02-29", "2030-03-01", 1, "year"), ("2025-11-30", "2027-12-01", 1, "quarter"),
        ("2026-05-17", "2026-05-17", 1, "month"), ("2026-01-31", "2026-12-31", 5, "month"),
    ],
)  # fmt: skip
def test_a_list_of_dates_counts_every_step_from_the_start(case, start, end, step, unit):
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    expected, n = [], 0
    while True:
        if unit in ("day", "week"):
            day = first + timedelta(days=n * step * (7 if unit == "week" else 1))
        else:
            day = add_months(first, n * step * {"month": 1, "quarter": 3, "year": 12}[unit])
        if day > last:
            break
        expected.append(day)
        n += 1
    nid = nodes.add_node(case, "sequence", [], {"what": "dates", "from": start, "to": end, "step": step, "unit": unit, "name": "day"})
    assert [row[0] for row in table(case, nid)] == expected and names(case, nid) == ["day"]
    assert engine.columns(case, nid)[0]["family"] == "date" and len(expected) >= 1


def test_a_list_says_what_is_wrong_with_it(case, monkeypatch):
    wrong = [
        ({"from": 1, "to": 10, "step": 0}, "The step cannot be 0."),
        ({"from": 1, "to": 10, "step": -1}, "With that step the series never reaches its end."),
        ({"from": "a", "to": 10}, "The start must be a number."),
        ({"what": "dates", "from": "2026-02-01", "to": "2026-01-01"}, "The end comes before the start."),
        ({"what": "dates", "from": "soon", "to": "2026-01-01"}, 'The start must be a date such as 2026-03-15. "soon" is not one.'),
        ({"what": "dates", "from": "2026-01-01", "to": "2026-02-01", "step": 0.5}, "The step must be a whole number, 1 or more."),
        ({"from": 1, "to": 2_000_000}, "That would be 2,000,000 rows; the most is 1,000,000 rows (AUGER_SEQUENCE_ROWS)."),
        ({"from": 1}, "Type where the list ends."),
        ({"what": "words", "from": 1, "to": 2}, '"words" is not a kind of list. Use "numbers" or "dates".'),
    ]
    for params, message in wrong:
        with pytest.raises(UserError) as caught:
            nodes.add_node(case, "sequence", [], params)
        assert caught.value.message == message, params
    with pytest.raises(UserError):
        nodes.add_node(case, "sequence", [add_table(case, "t", ["a"], [["1"]])], {"from": 1, "to": 2})
    nid = nodes.add_node(case, "sequence", [], {"what": "dates", "from": "2026-01-01", "to": "2026-01-03"})
    assert case.recipe["nodes"][nid]["name"] == "dates"
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files) == "Generate series: dates 2026-01-01 to 2026-01-03, step 1 day"
    assert status(case, nodes.add_node(case, "sequence", [], {"from": 1, "to": 1_000_000}))["rows"] == 1_000_000


def test_a_list_joins_like_any_table(case, tables):  # noqa: F811
    days = nodes.add_node(case, "sequence", [], {"what": "dates", "from": "2026-01-01", "to": "2026-03-31", "name": "day"})
    made = nodes.add_node(case, "join", [days, tables[0]], {"on": [{"left": "day", "right": "day"}], "how": "left_only"})
    used = {order["day"] for order in ORDERS}
    assert [row[0] for row in table(case, made)] == [date(2026, 1, 1) + timedelta(days=n) for n in range(90) if date(2026, 1, 1) + timedelta(days=n) not in used]


# ---------------------------------------------------------------- T2: a blank table and rows typed by hand


def test_a_blank_table_has_its_columns_and_no_rows(case):
    nid = nodes.add_node(case, "blank", [], {"columns": ["Name", " Qty ", "name", ""]})
    assert names(case, nid) == ["Name", "Qty", "name_2", "column_4"] and table(case, nid) == []
    assert all(column["family"] == "text" for column in engine.columns(case, nid))
    assert case.recipe["nodes"][nid]["name"] == "table"
    for broken in ({"columns": []}, {"columns": "a"}, {}, {"columns": [1]}):
        with pytest.raises(UserError):
            nodes.add_node(case, "blank", [], broken)


def test_rows_typed_by_hand_fill_a_blank_table(case):
    nid = nodes.add_node(case, "blank", [], {"columns": ["name", "qty", "day"]})
    first = ops_combine.add_rows(case, nid, [["bolt", "3", "2026-03-09"], ["nut"]])
    again = ops_combine.add_rows(case, nid, [{"qty": "7", "name": "gear"}])
    assert first == again and len(case.recipe["nodes"][nid]["steps"]) == 1  # the second lot joined the first step
    assert table(case, nid) == [("bolt", "3", "2026-03-09"), ("nut", None, None), ("gear", "7", None)]
    assert rids(case, nid) == ["+1", "+2", "+3"]
    add_step(case, nid, "set_types", columns={"qty": "int", "day": "date"})
    ops_combine.add_rows(case, nid, [["washer", "1,200", "3/10/2026"]])  # read the way a typed cell is read
    assert table(case, nid)[-1] == ("washer", 1200, date(2026, 3, 10)) and rids(case, nid)[-1] == "+4"
    with pytest.raises(UserError) as caught:
        ops_combine.add_rows(case, nid, [["pin", "many", None]])
    assert caught.value.message.startswith('Column "qty" holds whole numbers; "many" is not one.')
    for broken in ([], None, [["a", "b", "c", "d"]], [{"nope": 1}]):
        with pytest.raises(UserError):
            ops_combine.add_rows(case, nid, broken)
    assert status(case, nid)["rows"] == 4
    assert steps.describe(case.recipe["nodes"][nid]["steps"][0]) == "Insert 3 rows"


def test_rows_typed_by_hand_go_under_any_table_and_keep_their_identity(case, tables):  # noqa: F811
    nid = tables[0]
    add_step(case, nid, "add_rows", rows=[["O41", "acme", "2026-02-02", "9"], ["O42", None, "not a date", "x"]])
    rows = table(case, nid)
    assert len(rows) == len(ORDERS) + 2 and rows[-2] == ("O41", "acme", date(2026, 2, 2), 9) and rows[-1] == ("O42", None, None, None)
    assert rows[:-2] == [tuple(order[name] for name in ORDER_COLUMNS) for order in ORDERS]
    assert rids(case, nid)[-2:] == ["+1", "+2"] and len(set(rids(case, nid))) == 42
    add_step(case, nid, "filter", where={"col": "id", "op": "=", "value": "O42"}, mode="remove")
    add_step(case, nid, "add_rows", rows=[["O43"]])  # a second step counts on from the rows that are there
    assert rids(case, nid)[-2:] == ["+1", "+2"] and [row[0] for row in table(case, nid)[-2:]] == ["O41", "O43"]
    effects = engine.effects(case, nid)
    last = case.recipe["nodes"][nid]["steps"][-1]["id"]
    assert (effects[last]["rows_before"], effects[last]["rows_after"]) == (41, 42)
    with pytest.raises(UserError):
        add_step(case, nid, "add_rows", rows=[["a", "b", "c", "d", "e"]])
    with pytest.raises(UserError):
        add_step(case, nid, "add_rows", rows="x")


def test_a_typed_row_can_be_edited_and_deleted_like_any_row(case):
    nid = nodes.add_node(case, "blank", [], {"columns": ["name", "qty"]})
    ops_combine.add_rows(case, nid, [["a", "1"], ["b", "2"], ["c", "3"]])
    steps.apply_edits(case, nid, [{"rid": "+2", "col": "qty", "value": "20"}])
    steps.remove_rows(case, nid, ["+1"])
    assert table(case, nid) == [("b", "20"), ("c", "3")]


# ---------------------------------------------------------------- R4: split a table in two


def test_split_in_two_gives_the_rows_where_it_holds_and_the_others(case, tables):  # noqa: F811
    nid = tables[0]
    where = {"col": "amt", "op": ">", "value": 20}
    undo_before = len(case.recipe["nodes"])
    yes, no = ops_combine.split_in_two(case, nid, where)
    plain = [tuple(order[name] for name in ORDER_COLUMNS) for order in ORDERS]
    assert table(case, yes) == [row for row in plain if row[3] is not None and row[3] > 20]
    assert table(case, no) == [row for row in plain if not (row[3] is not None and row[3] > 20)]  # a blank does not hold
    assert len(table(case, yes)) + len(table(case, no)) == len(ORDERS) and len(table(case, yes)) > 0
    recipe = case.recipe
    assert [recipe["nodes"][made]["name"] for made in (yes, no)] == ["orders_yes", "orders_no"]
    assert [recipe["nodes"][made]["kind"] for made in (yes, no)] == ["branch", "branch"]
    assert [step["params"] for made in (yes, no) for step in recipe["nodes"][made]["steps"]] == [
        {"where": where, "mode": "keep"}, {"where": where, "mode": "remove"},
    ]  # fmt: skip
    assert rids(case, yes) + rids(case, no) != [] and set(rids(case, yes)) | set(rids(case, no)) == set(rids(case, nid))
    case.undo()
    assert len(case.recipe["nodes"]) == undo_before  # one undo step takes both away
    again = ops_combine.split_in_two(case, nid, where)
    more = ops_combine.split_in_two(case, nid, where)
    assert [case.recipe["nodes"][made]["name"] for made in (*again, *more)] == ["orders_yes", "orders_no", "orders_yes_2", "orders_no_2"]


def test_split_in_two_reads_the_table_as_it_leaves_a_step(case, tables):  # noqa: F811
    nid = tables[0]
    keep = add_step(case, nid, "filter", where={"col": "cust", "op": "not_blank"})
    add_step(case, nid, "formula", name="double", expr="amt * 2")
    where = {"col": "cust", "op": "in", "value": ["acme", "Acme"]}
    yes, no = ops_combine.split_in_two(case, nid, where, keep)
    assert case.recipe["nodes"][yes]["at"] == [keep] and names(case, yes) == ORDER_COLUMNS  # not the later column
    filled = [order for order in ORDERS if order["cust"] is not None and order["cust"].strip()]
    assert [row[0] for row in table(case, yes)] == [order["id"] for order in filled if order["cust"] in ("acme", "Acme")]
    assert [row[0] for row in table(case, no)] == [order["id"] for order in filled if order["cust"] not in ("acme", "Acme")]
    start_yes, start_no = ops_combine.split_in_two(case, nid, where, "start")
    assert len(table(case, start_yes)) + len(table(case, start_no)) == len(ORDERS)
    for broken, at in ((None, None), ({}, None), ({"col": "nope", "op": "=", "value": 1}, None), (where, "s999")):
        before = dict(case.recipe["nodes"])
        with pytest.raises(UserError):
            ops_combine.split_in_two(case, nid, broken, at)
        assert dict(case.recipe["nodes"]) == before  # nothing is left behind


def test_a_branch_follows_its_table(case, tables):  # noqa: F811
    made = nodes.add_node(case, "branch", [tables[1]], {})
    assert table(case, made) == [tuple(rate[name] for name in RATE_COLUMNS) for rate in RATES]
    assert rids(case, made) == rids(case, tables[1]) and case.recipe["nodes"][made]["name"] == "rates_branch"   # formal default (agent page)
    add_step(case, tables[1], "filter", where={"col": "cust", "op": "=", "value": "zed"})
    assert [row[0] for row in table(case, made)] == ["zed"] * sum(1 for rate in RATES if rate["cust"] == "zed")
    assert nodes.describe(case.recipe["nodes"][made], case.recipe, case.files) == "Branch of rates"
