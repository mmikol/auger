"""The kinds of table of SPEC 15.3 - pivot with several numbers, totals and percentages, describe,
relationships, count values, transpose, one row per value - each against plain Python."""

from __future__ import annotations

import hashlib
import math
import statistics
from collections import Counter

import pytest

from app import engine, nodes
from app.errors import UserError
from tests.helpers import add_step, add_table, column, names, rids, status, table
from tests.verification.ops.test_ops_kit import DATA, HEADER, awkward, quartile, same  # noqa: F401 - awkward is a fixture

# ---------------------------------------------------------------- pivot

SALES_HEADER = ["region", "kind", "units", "price"]
SALES = [
    ["East", "a", "5", "1.5"],
    ["East", "A", "7", "2.5"],
    ["West", "a", "1", None],
    ["West", None, "4", "9"],
    [None, "  x  y ", "2", "3"],
    ["East", "a", None, "0.5"],
    ["West", "__z", "10", "4"],
    ["East", "Total", "3", "8"],
    ["West", "", "6", "1"],
    [None, "a", "8", "2"],
    ["East", "a", "5", "1.5"],
]
ACROSS = ["  x  y ", "A", "Total", "__z", "a", None]  # in the order the values sort, blank last
ACROSS_NAMES = ["x y", "A", "Total", "z", "a_2", "(blank)"]  # white space tidied, no "__" in front, "a" beside "A" numbered
REGIONS = ["East", "West", None]


@pytest.fixture
def sales(case) -> str:
    return add_table(case, "sales", SALES_HEADER, SALES, types={"units": "int", "price": "decimal"})


def records() -> list[dict]:
    read = []
    for region, kind, units, price in SALES:
        read.append({"region": region, "kind": kind or None, "units": None if units is None else int(units), "price": None if price is None else float(price)})
    return read


def work_out(agg: str, rows: list[dict], col: str | None):
    if col is None:
        return len(rows)
    there = [row[col] for row in rows if row[col] is not None]
    if agg == "sum":
        return sum(there) if there else 0
    if agg == "count":
        return len(there)
    if agg == "count_distinct":
        return len(set(there))
    if not there:
        return None
    return {"avg": statistics.fmean, "median": statistics.median, "min": min, "max": max}[agg](there)


def expected(parts: list[tuple[str, str | None]], row_key: str | None = "region", show: str = "value", total_row: bool = False, total_col: bool = False) -> list[list]:
    """The pivot of SALES in plain Python: rows of [row label, cells of part 1 (, its total), cells of part 2 ...]."""
    data = records()
    groups = [[row for row in data if row["region"] == region] for region in REGIONS] if row_key else [data]
    labels = list(REGIONS) if row_key else [None]
    if total_row and row_key:
        groups, labels = [*groups, data], [*labels, "Total"]

    def cell(agg, col, rows, kind=...):
        return work_out(agg, rows if kind is ... else [row for row in rows if row["kind"] == kind], col)

    def percent(value, of):
        return None if value is None or not of else 100 * value / of

    out = []
    for label, rows in zip(labels, groups):
        line = [label] if row_key else []
        for agg, col in parts:
            for kind in ACROSS:
                value = cell(agg, col, rows, kind)
                if show != "value":
                    of = {"row": cell(agg, col, rows), "col": cell(agg, col, data, kind), "all": cell(agg, col, data)}[show]
                    value = percent(value, of)
                line.append(value)
            if total_col:
                value = cell(agg, col, rows)
                if show != "value":
                    value = percent(value, value if show == "row" else cell(agg, col, data))
                line.append(value)
        out.append(line)
    return out


def built(case, nid: str) -> list[list]:
    return [list(row) for row in table(case, nid)]


def check(case, nid: str, want: list[list]) -> None:
    got = built(case, nid)
    assert len(got) == len(want)
    for a, b in zip(got, want):
        same(a, [float(value) if isinstance(value, float) or (isinstance(value, int) and isinstance(x, float)) else value for value, x in zip(b, a)])


@pytest.mark.parametrize("agg, col", [("sum", "units"), ("count", None), ("count", "price"), ("count_distinct", "units"), ("avg", "price"), ("median", "price"), ("min", "units"), ("max", "price")])
def test_a_pivot_of_every_number_with_awkward_values_across(case, sales, agg, col):
    part = {"agg": agg, "col": col} if col else {"agg": agg}
    nid = nodes.add_node(case, "pivot", [sales], {"rows": [{"col": "region"}], "columns": {"col": "kind"}, "value": part})
    assert names(case, nid) == ["region", *ACROSS_NAMES]
    check(case, nid, expected([(agg, col)]))


@pytest.mark.parametrize("total_row", [False, True])
@pytest.mark.parametrize("total_col", [False, True])
def test_a_pivot_with_several_numbers_and_totals(case, sales, total_row, total_col):
    params = {
        "rows": [{"col": "region"}], "columns": {"col": "kind"}, "value": {"agg": "sum", "col": "units"},
        "more": [{"agg": "avg", "col": "price"}, {"name": "Lines", "agg": "count"}, {"agg": "median", "col": "units"}],
        "total_row": total_row, "total_col": total_col,
    }  # fmt: skip
    nid = nodes.add_node(case, "pivot", [sales], params)
    measures = ["sum_units", "mean_price", "Lines", "median_units"]  # SPEC 31
    want_names = ["region"]
    for measure in measures:
        want_names += [f"{label} - {measure}" for label in ["x y", "A", "Total", "z"]]
        want_names += [f"a - {measure}_2", f"(blank) - {measure}"]  # "a" stands beside "A": names differ by more than capitals
        want_names += [f"Total - {measure}_2"] if total_col else []  # "Total" is a value across too
    assert names(case, nid) == want_names
    check(case, nid, expected([("sum", "units"), ("avg", "price"), ("count", None), ("median", "units")], total_row=total_row, total_col=total_col))
    assert rids(case, nid)[-1] == ("total" if total_row else hashlib.md5(b"n").hexdigest())  # the blank region stands last


@pytest.mark.parametrize("show", ["row", "col", "all"])
@pytest.mark.parametrize("totals", [(False, False), (True, True)])
@pytest.mark.parametrize("row_key", ["region", None])
def test_a_pivot_shown_as_percentages(case, sales, show, totals, row_key):
    params = {
        "rows": [{"col": "region"}] if row_key else [], "columns": {"col": "kind"}, "value": {"agg": "sum", "col": "units"},
        "more": [{"agg": "count"}], "show": show, "total_row": totals[0], "total_col": totals[1],
    }  # fmt: skip
    nid = nodes.add_node(case, "pivot", [sales], params)
    want = expected([("sum", "units"), ("count", None)], row_key, show, *totals)
    check(case, nid, want)
    if show == "row" and totals[1]:  # the total column of each of the two numbers reads 100 in every row
        first = 1 if row_key else 0
        assert all(line[first + len(ACROSS)] == line[-1] == 100 for line in built(case, nid))
    if show == "col" and totals[0] and row_key:
        assert built(case, nid)[-1][1:] == [100] * (2 * len(ACROSS) + 2)


def test_the_total_row_is_worked_out_from_the_rows_not_from_the_groups(case, sales):
    nid = nodes.add_node(case, "pivot", [sales], {"columns": {"col": "kind"}, "rows": ["region"], "value": {"agg": "avg", "col": "price"}, "total_row": True, "total_col": True})
    prices = [row["price"] for row in records() if row["price"] is not None]
    assert built(case, nid)[-1][0] == "Total" and built(case, nid)[-1][-1] == pytest.approx(statistics.fmean(prices))
    group_means = [value for value in column(case, nid, names(case, nid)[-1])[:-1]]
    assert statistics.fmean(group_means) != pytest.approx(statistics.fmean(prices))  # an average of averages would be another number
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files) == "Pivot Mean price: rows region, columns kind, totals"


def test_a_plain_pivot_is_what_it_always_was(case, sales):
    nid = nodes.add_node(case, "pivot", [sales], {"rows": [{"col": "region"}], "columns": {"col": "kind"}, "value": {"agg": "sum", "col": "units"}})
    assert case.recipe["nodes"][nid]["params"] == {
        "rows": [{"col": "region"}], "columns": {"col": "kind"}, "value": {"agg": "sum", "col": "units"},
        "more": [], "only": None, "show": "value", "total_row": False, "total_col": False,
    }  # fmt: skip
    assert rids(case, nid) == [hashlib.md5(text.encode()).hexdigest() for text in ("vEast", "vWest", "n")]
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files) == "Pivot Sum units: rows region, columns kind"
    older = {"rows": [{"col": "region"}], "columns": {"col": "kind"}, "value": {"agg": "sum", "col": "units"}}
    saved_before = {**case.recipe["nodes"][nid], "params": older}  # a recipe from before the newer settings builds the same table
    source = nodes.Input(sales, "sales", engine.ensure(case, sales), engine.columns(case, sales))
    with case.db() as cur:
        rows = cur.execute(nodes.base_sql(saved_before, nodes.NodeCtx(case, cur, [source])) + " ORDER BY __ord").fetchall()
    assert [list(row[:-2]) for row in rows] == built(case, nid)


def test_what_a_pivot_refuses(case, sales):
    many = add_table(case, "many", ["k", "v"], [[f"k{n}", "1"] for n in range(61)], types={"v": "int"})
    base = {"rows": [], "columns": {"col": "k"}, "value": {"agg": "sum", "col": "v"}}
    for target, params, start in [
        (many, base, '"k" has more than 60 different values (AUGER_PIVOT_VALUES), too many columns.'),
        (sales, {"columns": {"col": "kind"}, "value": {"agg": "avg", "col": "price"}, "show": "row"}, "Only sums and counts can be shown as a %."),
        (sales, {"columns": {"col": "kind"}, "value": {"agg": "sum", "col": "units"}, "more": [{"agg": "sum", "col": "units"}, {"name": "sum_units", "agg": "max", "col": "units"}]}, 'Two numbers of the pivot would be called "sum_units".'),
        (sales, {"columns": {"col": "kind"}, "value": {"agg": "sum", "col": "units"}, "total_row": "yes"}, "A total row and a total column are switched on or off."),
        (sales, {"columns": {"col": "kind"}, "value": {"agg": "sum", "col": "units"}, "show": "share"}, '"share" is not a way to show a pivot.'),
    ]:
        with pytest.raises(UserError) as caught:
            nodes.add_node(case, "pivot", [target], params)
        assert caught.value.message.startswith(start), caught.value.message
    wide = add_table(case, "wide", ["k", "v"], [[f"k{n}", "1"] for n in range(50)], types={"v": "int"})
    five = {"columns": {"col": "k"}, "value": {"agg": "sum", "col": "v"}, "more": [{"agg": agg, "col": "v"} for agg in ("avg", "min", "max", "median")]}
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "pivot", [wide], five)
    assert caught.value.message == "That would be 250 columns; a pivot can have 240 columns (AUGER_PIVOT_COLUMNS)."


def test_a_pivot_of_an_empty_table_and_of_one_row(case):
    empty = add_table(case, "empty", ["g", "k", "v"], [], types={"v": "int"})
    params = {"rows": ["g"], "columns": {"col": "k"}, "value": {"agg": "sum", "col": "v"}, "total_row": True, "total_col": True, "show": "all"}
    nid = nodes.add_node(case, "pivot", [empty], params)
    assert names(case, nid) == ["g", "Total"] and built(case, nid) == []
    one = add_table(case, "one", ["g", "k", "v"], [["x", "p", "4"]], types={"v": "int"})
    nid = nodes.add_node(case, "pivot", [one], params)
    assert names(case, nid) == ["g", "p", "Total"] and built(case, nid) == [["x", 100.0, 100.0], ["Total", 100.0, 100.0]]


# ---------------------------------------------------------------- describe


def describe_in_python(name: str) -> list:
    blank = lambda value: value is None or (isinstance(value, str) and not value.strip())  # noqa: E731
    cells = [row[name] for row in DATA]
    there = [value for value in cells if not blank(value)]
    number = name in ("val", "qty")
    counts = Counter(there)
    most = min(value for value in counts if counts[value] == max(counts.values()))
    kind = {"val": "Decimal", "qty": "Whole number", "day": "Date", "due": "Date"}.get(name, "Text")
    return [
        name, kind, len(there), len(cells) - len(there), len(set(there)), str(min(there)), str(max(there)),
        statistics.fmean(there) if number else None,
        quartile(there, 0.25) if number else None, quartile(there, 0.5) if number else None, quartile(there, 0.75) if number else None,
        str(most),
    ]  # fmt: skip


def test_describe_gives_one_row_per_column(case, awkward):
    nid = nodes.add_node(case, "describe", [awkward], {})
    assert names(case, nid) == ["column", "type", "filled", "blank", "different values", "lowest", "highest", "average", "lower quarter", "median", "upper quarter", "most common"]
    got = built(case, nid)
    assert [row[0] for row in got] == HEADER and rids(case, nid) == HEADER
    for row, name in zip(got, HEADER):
        same(row, describe_in_python(name))
    assert got[1][2:5] == [8, 2, 3] and got[1][-1] == "A"  # grp: the two ways of writing blank are both blank
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files) == "Describe awkward"


def test_describe_only_some_columns_an_empty_table_and_a_single_row(case, awkward):
    nid = nodes.add_node(case, "describe", [awkward], {"columns": ["qty", "txt", "qty"]})
    assert column(case, nid, "column") == ["qty", "txt"]
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "describe", [awkward], {"columns": ["nope"]})
    assert 'nope' in caught.value.message
    empty = add_table(case, "empty", ["a", "b"], [], types={"b": "int"})
    nid = nodes.add_node(case, "describe", [empty], {})
    assert built(case, nid) == [["a", "Text", 0, 0, 0, None, None, None, None, None, None, None], ["b", "Whole number", 0, 0, 0, None, None, None, None, None, None, None]]
    one = add_table(case, "one", ["a", "b"], [["x", "3"]], types={"b": "int"})
    nid = nodes.add_node(case, "describe", [one], {})
    assert built(case, nid) == [["a", "Text", 1, 0, 1, "x", "x", None, None, None, None, "x"], ["b", "Whole number", 1, 0, 1, "3", "3", 3.0, 3.0, 3.0, 3.0, "3"]]


def test_a_describe_table_is_a_table_like_any_other(case, awkward):
    nid = nodes.add_node(case, "describe", [awkward], {})
    add_step(case, nid, "filter", where={"col": "blank", "op": ">", "value": 0})
    add_step(case, nid, "sort", by=[{"col": "blank", "dir": "desc"}])
    assert column(case, nid, "column") == ["txt", "grp", "val", "qty", "day", "due"]
    add_step(case, awkward, "rename", map={"grp": "team"})  # and it follows what happens to the table it reads
    assert column(case, nid, "column")[1] == "team"


# ---------------------------------------------------------------- relationships

NUMBERS_HEADER = ["a", "b", "c", "flat", "label", "d"]
NUMBERS = [
    ["1", "2", "9", "5", "x", "1"],
    ["2", "4.1", "7", "5", "y", None],
    ["3", "5.9", None, "5", "z", "1"],
    ["4", "8", "4", "5", "x", "2"],
    [None, "10", "3", "5", "y", None],
    ["6", None, "1", "5", "z", "2"],
    ["7", "14.2", "0", "5", "x", "9"],
]


def pearson(xs: list, ys: list) -> tuple[float | None, int]:
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    n = len(pairs)
    if n < 2:
        return None, n
    mx, my = sum(x for x, _ in pairs) / n, sum(y for _, y in pairs) / n
    sxx, syy = sum((x - mx) ** 2 for x, _ in pairs), sum((y - my) ** 2 for _, y in pairs)
    if sxx == 0 or syy == 0:
        return None, n
    return sum((x - mx) * (y - my) for x, y in pairs) / math.sqrt(sxx * syy), n


def test_relationships_between_every_pair_of_number_columns(case):
    nid = add_table(case, "numbers", NUMBERS_HEADER, NUMBERS, types={name: "decimal" for name in "abcd"} | {"flat": "int"})
    made = nodes.add_node(case, "relate", [nid], {})
    assert names(case, made) == ["column a", "column b", "strength", "rows"]
    cols = {name: [None if row[i] is None else float(row[i]) for row in NUMBERS] for i, name in enumerate(NUMBERS_HEADER) if name != "label"}
    order = ["a", "b", "c", "flat", "d"]
    want = []
    for i, first in enumerate(order):
        for second in order[i + 1 :]:
            want.append([first, second, *pearson(cols[first], cols[second])])
    want = sorted(want, key=lambda row: (row[2] is None, -abs(row[2] or 0)))  # the strongest first; the sort keeps the pair order for ties
    got = built(case, made)
    assert [row[:2] for row in got] == [row[:2] for row in want]
    same([row[2] for row in got], [row[2] for row in want])
    assert [row[3] for row in got] == [row[3] for row in want]
    assert got[0][:2] == ["a", "b"] and got[0][2] > 0.99 and [row[2] for row in got if "flat" in row[:2]] == [None] * 4
    assert all(-1 <= row[2] <= 1 for row in got if row[2] is not None)
    assert rids(case, made)[0] == "a\x1fb"


def test_relationships_for_picked_columns_and_what_is_refused(case):
    nid = add_table(case, "numbers", NUMBERS_HEADER, NUMBERS, types={name: "decimal" for name in "abcd"} | {"flat": "int"})
    made = nodes.add_node(case, "relate", [nid], {"columns": ["c", "a"]})
    assert built(case, made) == [["c", "a", pytest.approx(pearson([float(r[2]) if r[2] else None for r in NUMBERS], [float(r[0]) if r[0] else None for r in NUMBERS])[0]), 5]]
    for params, start in [({"columns": ["a", "label"]}, '"label" is not a number.'), ({"columns": ["a"]}, "numbers needs at least two number columns"), ({"columns": "a"}, "The columns must be a list of names.")]:
        with pytest.raises(UserError) as caught:
            nodes.add_node(case, "relate", [nid], params)
        assert caught.value.message.startswith(start), caught.value.message
    wide = add_table(case, "wide", [f"n{i}" for i in range(31)], [["1"] * 31], types={f"n{i}": "int" for i in range(31)})
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "relate", [wide], {})
    assert caught.value.message == "31 number columns; the most is 30 columns (AUGER_CORRELATE_COLUMNS)."
    tiny = add_table(case, "tiny", ["x", "y"], [["1", "2"]], types={"x": "int", "y": "int"})
    assert built(case, nodes.add_node(case, "relate", [tiny], {})) == [["x", "y", None, 1]]
    empty = add_table(case, "none", ["x", "y"], [], types={"x": "int", "y": "int"})
    assert built(case, nodes.add_node(case, "relate", [empty], {})) == [["x", "y", None, 0]]


# ---------------------------------------------------------------- transpose


def as_text(value) -> str | None:
    return None if value is None else str(value)


def test_transpose_turns_rows_into_columns(case, awkward):
    nid = nodes.add_node(case, "transpose", [awkward], {"names": "id"})
    assert names(case, nid) == ["column", *[row["id"] for row in DATA]]
    want = [[name, *[as_text(row[name]) if name != "grp" else as_text(raw[1]) for row, raw in zip(DATA, table(case, awkward))]] for name in HEADER[1:]]
    assert built(case, nid) == want and rids(case, nid) == HEADER[1:]
    nid = nodes.add_node(case, "transpose", [awkward], {})
    assert names(case, nid) == ["column", *[f"Row {n}" for n in range(1, 11)]] and column(case, nid, "column") == HEADER
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files) == "Transpose awkward"


def test_transpose_keeps_a_type_all_columns_share_and_names_awkward_headers(case):
    nid = add_table(case, "t", ["name", "x", "y"], [["a", "1", "2"], [None, "3", None], ["A", "5", "6"], ["column", "7", "8"], ["  ", "9", "10"]], types={"x": "int", "y": "int"})
    made = nodes.add_node(case, "transpose", [nid], {"names": "name"})
    assert names(case, made) == ["column_2", "a", "(blank)", "A_2", "column", "(blank)_2"]
    assert built(case, made) == [["x", 1, 3, 5, 7, 9], ["y", 2, None, 6, 8, 10]]
    assert {c["family"] for c in status(case, made)["columns"][1:]} == {"int"}


def test_transpose_refuses_a_long_table_and_handles_an_empty_one(case):
    long = add_table(case, "long", ["v"], [[str(n)] for n in range(201)])
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "transpose", [long], {})
    assert caught.value.sentence() == "long has more than 200 rows (AUGER_TRANSPOSE_ROWS), too many to turn into columns. Filter or summarize it first."
    add_step(case, long, "filter", where={"col": "v", "op": "!=", "value": "200"})
    made = nodes.add_node(case, "transpose", [long], {})
    assert len(names(case, made)) == 201 and built(case, made)[0][1:] == [str(n) for n in range(200)]
    empty = add_table(case, "empty", ["a", "b"], [])
    made = nodes.add_node(case, "transpose", [empty], {})
    assert names(case, made) == ["column"] and built(case, made) == [["a"], ["b"]]
    with pytest.raises(UserError) as caught:
        nodes.add_node(case, "transpose", [add_table(case, "single", ["a"], [["1"]])], {"names": "a"})
    assert caught.value.message == "single has no other column to turn into rows."


# ---------------------------------------------------------------- one row per value

LISTS = [["o1", "a, b,,c "], ["o2", None], ["o3", ""], ["o4", " , "], ["o5", "single"], ["o6", "x,y"], ["o7", "é , ü"]]


@pytest.mark.parametrize("by", [",", ", "])
def test_one_row_per_value(case, by):
    nid = add_table(case, "orders", ["id", "tags", "after"], [[*row, "z"] for row in LISTS])
    made = nodes.add_node(case, "explode", [nid], {"col": "tags", "by": by})
    want, want_rids = [], []
    for number, (key, cell) in enumerate(LISTS, start=2):
        items = [item.strip() for item in (cell or "").split(by) if item.strip()] or [None]
        want += [[key, item, "z"] for item in items]
        want_rids += [f"{number}:{position}" for position in range(1, len(items) + 1)]
    assert built(case, made) == want and rids(case, made) == want_rids
    assert names(case, made) == ["id", "tags", "after"] and len(set(want_rids)) == len(want_rids)


def test_one_row_per_value_defaults_numbers_and_what_is_refused(case):
    nid = add_table(case, "orders", ["id", "n"], [["a", "12"], ["b", None]], types={"n": "int"})
    made = nodes.add_node(case, "explode", [nid], {"col": "n", "by": "1"})
    assert built(case, made) == [["a", "2"], ["b", None]]
    by_comma = nodes.add_node(case, "explode", [nid], {"col": "id"})
    assert case.recipe["nodes"][by_comma]["params"] == {"col": "id", "by": ",", "how": "text", "position": False}
    assert nodes.describe(case.recipe["nodes"][made], case.recipe, case.files) == 'Explode n by "1"'
    for params, message in [({}, "Pick the column that holds the lists."), ({"col": "id", "by": ""}, "Type what separates the items, for example a comma."), ({"col": "nope"}, 'The column "nope" no longer exists in orders.')]:
        with pytest.raises(UserError) as caught:
            nodes.add_node(case, "explode", [nid], params)
        assert caught.value.message.startswith(message), caught.value.message
    empty = add_table(case, "empty", ["id", "tags"], [])
    assert built(case, nodes.add_node(case, "explode", [empty], {"col": "tags"})) == []


# ---------------------------------------------------------------- count values


def counts_in_python(cols: list[str]) -> list[list]:
    """[values..., rows, % of rows, running %]: the most common first, ties by value, blank last."""
    tally = Counter(tuple(None if row[col] is None or not str(row[col]).strip() else row[col] for col in cols) for row in DATA)
    ordered = sorted(tally.items(), key=lambda item: (-item[1], [(value is None, value) for value in item[0]]))
    out, so_far = [], 0
    for values, n in ordered:
        so_far += n
        out.append([*values, n, 100 * n / len(DATA), 100 * so_far / len(DATA)])
    return out


@pytest.mark.parametrize("cols", [["grp"], ["qty"], ["grp", "qty"], ["day"], ["txt"]])
def test_count_values_against_plain_python(case, awkward, cols):
    nid = nodes.add_node(case, "count_values", [awkward], {"columns": cols})
    assert names(case, nid) == [*cols, "rows", "% of rows", "running %"]
    got, want = built(case, nid), counts_in_python(cols)
    assert len(got) == len(want) == len(set(rids(case, nid)))
    for row, expected in zip(got, want):
        same(row, expected)
    assert sum(row[-3] for row in got) == len(DATA) and got[-1][-1] == pytest.approx(100)


def test_count_values_names_words_and_what_is_refused(case, awkward):
    nid = nodes.add_node(case, "count_values", [awkward], {"columns": ["grp", "grp"]})
    assert built(case, nid)[0] == ["A", 4, 40.0, 40.0] and built(case, nid)[2] == [None, 2, 20.0, 90.0]  # both ways of writing blank are one value
    assert case.recipe["nodes"][nid]["name"] == "awkward_counts"
    assert nodes.describe(case.recipe["nodes"][nid], case.recipe, case.files) == "Value counts of grp"
    taken = add_table(case, "taken", ["rows", "x"], [["a", "1"], ["a", "2"]])
    assert names(case, nodes.add_node(case, "count_values", [taken], {"columns": ["rows"]})) == ["rows", "rows_2", "% of rows", "running %"]
    empty = add_table(case, "empty", ["a"], [])
    assert built(case, nodes.add_node(case, "count_values", [empty], {"columns": ["a"]})) == []
    for params, said in [({}, "Pick the column"), ({"columns": []}, "Pick the column"), ({"columns": ["nope"]}, "nope"), ({"columns": "grp"}, "list of names")]:
        with pytest.raises(UserError) as caught:
            nodes.add_node(case, "count_values", [awkward], params)
        assert said in caught.value.message


def test_a_count_table_follows_the_table_it_reads(case, awkward):
    nid = nodes.add_node(case, "count_values", [awkward], {"columns": ["grp"]})
    add_step(case, awkward, "filter", where={"col": "grp", "op": "=", "value": "B"})
    add_step(case, awkward, "rename", map={"grp": "team"})
    assert names(case, nid)[0] == "team" and built(case, nid) == [["B", 3, 100.0, 100.0]]
