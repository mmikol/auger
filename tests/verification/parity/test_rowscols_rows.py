"""Rows (gap list R1-R3, F1): repeats and singles, which row of a set of repeats is kept, top rows by
several sort keys, and a filter that compares a column with another column - each against the same
thing worked out in plain Python from the rows as typed."""

from __future__ import annotations

from datetime import date

import pytest

from app import catalog, filters, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, column

HEADER = ["id", "cust", "amount", "qty", "day", "due"]
ROWS = [
    ["o1", "ann", "10", "2", "2026-01-05", "2026-01-05"],
    ["o2", "bob", "7.5", "1", "2026-01-03", "2026-01-09"],
    ["o3", "ann", "10", "5", "2026-01-04", "2026-01-02"],
    ["o4", "cy", None, "3", "2026-01-06", None],
    ["o5", "bob", "7.5", "8", "2026-01-03", "2026-01-01"],
    ["o6", "ann", "3", "3", "2026-01-01", "2026-01-01"],
    ["o7", "eve", "12", "7", None, "2026-02-01"],
    ["o8", "dee", "12", "7", "2026-01-09", "2026-01-08"],
    ["o9", "cy", "1", None, "2026-01-02", "2026-01-02"],
    ["o10", "bob", "20", "4", "2026-01-08", "2026-01-08"],
]
TYPES = {"amount": "decimal", "qty": "int", "day": "date", "due": "date"}


def _read(row: list) -> dict:
    cells = dict(zip(HEADER, row))
    return {
        "id": cells["id"],
        "cust": cells["cust"],
        "amount": None if cells["amount"] is None else float(cells["amount"]),
        "qty": None if cells["qty"] is None else int(cells["qty"]),
        "day": None if cells["day"] is None else date.fromisoformat(cells["day"]),
        "due": None if cells["due"] is None else date.fromisoformat(cells["due"]),
    }


DATA = [_read(row) for row in ROWS]


@pytest.fixture
def orders(case) -> str:
    return add_table(case, "orders", HEADER, ROWS, types=TYPES)


def ids(case, nid) -> list[str]:
    return column(case, nid, "id")


def said(case, nid) -> str:
    return steps.describe(case.recipe["nodes"][nid]["steps"][-1])


def sets(keys: list[str]) -> list[list[dict]]:
    """The rows that are the same in `keys`, set by set, each in table order."""
    found: dict[tuple, list[dict]] = {}
    for row in DATA:
        found.setdefault(tuple(row[key] for key in keys), []).append(row)
    return list(found.values())


def walked(rows: list[dict], order: list[tuple[str, str]]) -> list[dict]:
    """Rows in the order of several sort keys: each up or down, blanks last, ties in table order."""
    result = list(rows)
    for key, direction in reversed(order):  # a stable sort, last key first
        filled = sorted((row for row in result if row[key] is not None), key=lambda row: row[key], reverse=direction == "desc")
        if direction == "desc":  # a reversed stable sort turns ties around: put them back in the order they came in
            regrouped = []
            for value in dict.fromkeys(row[key] for row in filled):
                regrouped += [row for row in result if row[key] == value]
            filled = regrouped
        result = filled + [row for row in result if row[key] is None]
    return result


# ---------------------------------------------------------------- R1: repeats and singles


@pytest.mark.parametrize("keys", [["cust"], ["cust", "amount"], ["amount", "qty"], ["day"]])
def test_only_the_repeats_and_only_the_singles(case, orders, keys):
    repeated = {row["id"] for group in sets(keys) if len(group) > 1 for row in group}
    assert 0 < len(repeated) < len(DATA)
    add_step(case, orders, "dedupe", keys=keys, keep="repeats")
    assert ids(case, orders) == [row["id"] for row in DATA if row["id"] in repeated]
    assert said(case, orders) == f"Duplicates only, on {', '.join(keys)}"
    steps.update_step(case, orders, case.recipe["nodes"][orders]["steps"][-1]["id"], params={"keys": keys, "keep": "singles"})
    assert ids(case, orders) == [row["id"] for row in DATA if row["id"] not in repeated]
    assert said(case, orders) == f"Unique rows only, on {', '.join(keys)}"


def test_repeats_over_every_column_when_no_column_is_picked(case):
    nid = add_table(case, "t", ["a", "b"], [["x", "1"], ["y", "2"], ["x", "1"], ["x", "2"], ["y", "2"], ["z", None], ["z", None]])
    add_step(case, nid, "dedupe", keep="repeats")
    assert column(case, nid, "a") == ["x", "y", "x", "y", "z", "z"]  # blank cells are the same as each other
    steps.update_step(case, nid, case.recipe["nodes"][nid]["steps"][-1]["id"], params={"keep": "singles"})
    assert column(case, nid, "a") == ["x"] and column(case, nid, "b") == ["2"]


# ---------------------------------------------------------------- R2: which row is the first


@pytest.mark.parametrize("keep", ["first", "last"])
@pytest.mark.parametrize(
    "keys, order",
    [(["cust"], [("qty", "desc")]), (["cust"], [("day", "asc")]), (["cust"], [("amount", "desc"), ("day", "desc")]), (["amount"], [("due", "asc"), ("qty", "desc")])],
)
def test_the_row_kept_is_the_first_or_last_in_the_order_given(case, orders, keep, keys, order):
    kept = {walked(group, order)[0 if keep == "first" else -1]["id"] for group in sets(keys)}
    add_step(case, orders, "dedupe", keys=keys, keep=keep, order=[{"col": key, "dir": direction} for key, direction in order])
    assert ids(case, orders) == [row["id"] for row in DATA if row["id"] in kept]
    assert said(case, orders) == f"Deduplicate on {', '.join(keys)}, keep {keep}, order by {', '.join(key for key, _ in order)}"


def test_a_recipe_saved_before_keeps_the_first_or_last_in_table_order(case, orders):
    add_step(case, orders, "dedupe", keys=["cust"], keep="last")
    assert ids(case, orders) == [group[-1]["id"] for group in sorted(sets(["cust"]), key=lambda group: DATA.index(group[-1]))]
    assert said(case, orders) == "Deduplicate on cust, keep last"
    with pytest.raises(UserError):
        add_step(case, orders, "dedupe", keys=["cust"], keep="some")
    with pytest.raises(UserError):
        add_step(case, orders, "dedupe", keys=["cust"], order=[{"col": "nowhere"}])


# ---------------------------------------------------------------- R3: top rows by several sort keys


@pytest.mark.parametrize("n", [1, 3, 20])
@pytest.mark.parametrize(
    "order", [[("amount", "desc"), ("day", "asc")], [("amount", "desc"), ("qty", "asc"), ("day", "desc")], [("day", "asc")], [("cust", "desc"), ("amount", "asc")]]
)
def test_top_rows_by_several_keys(case, orders, order, n):
    filled = [row for row in DATA if row[order[0][0]] is not None]  # a blank in the first sort column is never kept
    kept = {row["id"] for row in walked(filled, order)[:n]}
    add_step(case, orders, "top_rows", order=[{"col": key, "dir": direction} for key, direction in order], n=n)
    assert ids(case, orders) == [row["id"] for row in DATA if row["id"] in kept]


def test_top_rows_within_groups(case, orders):
    order = [("amount", "desc"), ("day", "desc")]
    kept = set()
    for group in sets(["cust"]):
        kept |= {row["id"] for row in walked([row for row in group if row["amount"] is not None], order)[:2]}
    add_step(case, orders, "top_rows", order=[{"col": "amount", "dir": "desc"}, {"col": "day", "dir": "desc"}], n=2, by=["cust"])
    assert ids(case, orders) == [row["id"] for row in DATA if row["id"] in kept]
    assert said(case, orders) == "Top 2 by amount desc, day desc, partition by cust"


@pytest.mark.parametrize("which, direction", [("top", "desc"), ("bottom", "asc")])
def test_a_top_rows_step_saved_with_one_column_still_reads(case, orders, which, direction):
    add_step(case, orders, "top_rows", col="amount", n=4, which=which, by=["cust"])
    old = ids(case, orders)
    assert said(case, orders) == f"Top 4 by amount {'desc' if which == 'top' else 'asc'}, partition by cust"
    steps.update_step(
        case, orders, case.recipe["nodes"][orders]["steps"][-1]["id"], params={"order": [{"col": "amount", "dir": direction}], "n": 4, "by": ["cust"]}
    )
    assert ids(case, orders) == old and said(case, orders) == f"Top 4 by amount {'desc' if which == 'top' else 'asc'}, partition by cust"
    renamed = catalog.moved(catalog.step("top_rows"), {"col": "amount", "n": 4, "which": which}, [{"amount": "Total"}])
    assert renamed == {"col": "Total", "n": 4, "which": which}  # an old recipe still follows a rename


def test_top_rows_needs_an_order_and_a_count(case, orders):
    for params in ({"n": 2}, {"order": [], "n": 2}, {"order": [{"col": "amount"}]}, {"order": [{"col": "amount"}], "n": 0}, {"order": [{"col": "x"}], "n": 1}):
        with pytest.raises(UserError):
            add_step(case, orders, "top_rows", **params)


# ---------------------------------------------------------------- F1: a column against another column

COMPARE = {
    "=": lambda a, b: a == b, "!=": lambda a, b: a != b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
}  # fmt: skip


def matching(left: str, op: str, right: str) -> list[str]:
    """Two blanks are the same; a blank is neither more nor less than anything."""
    found = []
    for row in DATA:
        a, b = row[left], row[right]
        if a is None or b is None:
            holds = (a is None and b is None) if op == "=" else (a is None) != (b is None) if op == "!=" else False
        else:
            holds = COMPARE[op](a, b)
        if holds:
            found.append(row["id"])
    return found


@pytest.mark.parametrize("op", list(COMPARE))
@pytest.mark.parametrize("left, right", [("due", "day"), ("qty", "amount"), ("amount", "qty"), ("id", "cust")])
def test_a_filter_compares_two_columns(case, orders, op, left, right):
    add_step(case, orders, "filter", where={"col": left, "op": op, "value_col": right})
    assert ids(case, orders) == matching(left, op, right)


@pytest.mark.parametrize("op", ["<", "="])
def test_removing_is_the_opposite_and_parts_combine(case, orders, op):
    keep = set(matching("due", op, "day"))
    add_step(case, orders, "filter", where={"col": "due", "op": op, "value_col": "day"}, mode="remove")
    assert ids(case, orders) == [row["id"] for row in DATA if row["id"] not in keep]
    steps.update_step(
        case, orders, case.recipe["nodes"][orders]["steps"][-1]["id"],
        params={"where": {"any": [{"col": "due", "op": op, "value_col": "day"}, {"not": {"col": "qty", "op": "<=", "value_col": "amount"}}]}},
    )  # fmt: skip
    either = keep | {row["id"] for row in DATA if row["id"] not in matching("qty", "<=", "amount")}
    assert ids(case, orders) == [row["id"] for row in DATA if row["id"] in either]


def test_blank_text_on_either_side_is_no_value(case):
    rows = [["x", "x"], ["x", "y"], [None, ""], ["", "z"], ["b", "a"], ["  ", None], ["B", "b"]]
    nid = add_table(case, "pairs", ["n", "a", "b"], [[str(i), *row] for i, row in enumerate(rows)])
    blank = lambda cell: cell is None or not cell.strip()  # noqa: E731
    want = {
        "=": [str(i) for i, (a, b) in enumerate(rows) if (blank(a) and blank(b)) or (not blank(a) and not blank(b) and a == b)],
        ">": [str(i) for i, (a, b) in enumerate(rows) if not blank(a) and not blank(b) and a > b],
    }
    assert want == {"=": ["0", "2", "5"], ">": ["4"]}  # capitals count, as in a comparison with a typed value
    for op, expected in want.items():
        sid = add_step(case, nid, "filter", where={"col": "a", "op": op, "value_col": "b"})
        assert column(case, nid, "n") == expected
        steps.delete_step(case, nid, sid)


def test_two_columns_in_words(orders):
    words = {
        ("due", "<", "day"): "due < day", ("due", ">=", "day"): "due ≥ day", ("qty", ">", "amount"): "qty > amount",
        ("qty", "<=", "amount"): "qty ≤ amount", ("id", "=", "cust"): "id = cust", ("id", "!=", "cust"): "id ≠ cust",
    }  # fmt: skip
    for (left, op, right), text in words.items():
        assert filters.describe_filter({"col": left, "op": op, "value_col": right}) == text
        step = {"op": "filter", "params": {"where": {"col": left, "op": op, "value_col": right}, "mode": "remove"}}
        assert steps.describe(step) == f"Filter: Remove {text}"


def test_what_cannot_be_compared_is_refused(case, orders):
    refused = [
        {"col": "cust", "op": ">", "value_col": "amount"},  # text against a number
        {"col": "day", "op": "=", "value_col": "qty"},  # a date against a number
        {"col": "cust", "op": "contains", "value_col": "id"},  # only the six comparisons
        {"col": "cust", "op": "in", "value_col": "id"},
        {"col": "cust", "op": "=", "value_col": "nowhere"},
        {"col": "nowhere", "op": "=", "value_col": "cust"},
    ]
    for where in refused:
        with pytest.raises(UserError):
            add_step(case, orders, "filter", where=where)
    assert ids(case, orders) == [row["id"] for row in DATA]


def test_a_rename_follows_into_the_other_column(case, orders):
    add_step(case, orders, "filter", where={"all": [{"col": "due", "op": "<", "value_col": "day"}]})
    want = ids(case, orders)
    steps.add_step(case, orders, "rename", {"map": {"day": "Ship day", "due": "Due day"}}, at=1)
    where = case.recipe["nodes"][orders]["steps"][-1]["params"]["where"]
    assert where == {"all": [{"col": "Due day", "op": "<", "value_col": "Ship day"}]}
    assert ids(case, orders) == want == matching("due", "<", "day")
    spec = {"type": "table", "spec": {"filter": {"col": "due", "op": "<", "value_col": "day"}}}
    assert catalog.moved_view(spec, {"day": "Ship day"})["spec"]["filter"] == {"col": "due", "op": "<", "value_col": "Ship day"}


def test_the_rows_route_takes_the_same_condition(client, case, orders):
    for op, count in (("<", 6), (">=", 2), ("=", 1)):
        answer = client.post(f"/api/cases/{case.id}/nodes/{orders}/rows", json={"filter": {"col": "qty", "op": op, "value_col": "amount"}, "limit": 50})
        assert answer.status_code == 200, answer.text
        assert answer.json()["matched"] == len(matching("qty", op, "amount")) == count and answer.json()["total"] == len(DATA)
