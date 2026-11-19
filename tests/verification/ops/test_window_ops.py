"""The steps that look along the rows or at whole groups (SPEC 15.1), each against the same
calculation written out in plain Python over the awkward table of the kit."""

from __future__ import annotations

import hashlib
import math
import statistics
from collections import Counter

import pytest

from app import steps
from app.errors import UserError
from tests.helpers import add_step, add_table, column, rids, status
from tests.verification.ops.test_ops_kit import DATA, awkward, groups, new_column, quartile, same, walk  # noqa: F401 - awkward is a fixture

BY_DAY = [{"col": "day", "dir": "asc"}]


def filled(rows: list[int], col: str) -> list:
    return [DATA[i][col] for i in rows if DATA[i][col] is not None]


def per_group(by: str | None, work) -> list:
    """`work(rows of one group) -> {position: value}` for every group, laid out in table order."""
    out: dict[int, object] = {}
    for rows in groups(by):
        out.update(work(rows))
    return [out[i] for i in range(len(DATA))]


# ---------------------------------------------------------------- running, moving, shift, change


@pytest.mark.parametrize("fn", ["sum", "avg", "count", "min", "max"])
@pytest.mark.parametrize("by, order", [(None, None), ("grp", None), ("grp", "day"), (None, "day")])
def test_running(case, awkward, fn, by, order):
    def work(rows):
        seen, out = [], {}
        for i in walk(rows, order):
            if DATA[i]["val"] is not None:
                seen.append(DATA[i]["val"])
            work_out = {"count": len, "sum": sum, "avg": lambda s: sum(s) / len(s), "min": min, "max": max}[fn]
            out[i] = work_out(seen) if seen or fn == "count" else None
        return out

    got = new_column(case, awkward, "running", col="val", fn=fn, by=[by] if by else None, order=order and BY_DAY)
    same(got, per_group(by, work))


@pytest.mark.parametrize("by, order", [(None, None), ("grp", None), ("grp", "day"), (None, "day")])
def test_a_running_percent_of_the_total(case, awkward, by, order):
    def work(rows):
        total, so_far, out = sum(filled(rows, "val")), None, {}
        for i in walk(rows, order):
            if DATA[i]["val"] is not None:
                so_far = (so_far or 0) + DATA[i]["val"]
            out[i] = None if so_far is None or total == 0 else 100 * so_far / total
        return out

    got = new_column(case, awkward, "running", col="val", fn="pct", by=[by] if by else None, order=order and BY_DAY)
    same(got, per_group(by, work))
    assert steps.describe(case.recipe["nodes"][awkward]["steps"][-1]).startswith("Cumulative percent of total of val")


def test_a_running_percent_ends_at_100_and_is_blank_for_a_total_of_zero(case):
    nid = add_table(case, "t", ["g", "x"], [["a", "1"], ["a", "3"], ["b", "2"], ["b", "-2"], ["c", None]], types={"x": "int"})
    assert new_column(case, nid, "running", col="x", fn="pct", by=["g"]) == [25.0, 100.0, None, None, None]


@pytest.mark.parametrize("by, order", [(None, None), ("grp", None), ("grp", "day"), (None, "day")])
def test_number_rows(case, awkward, by, order):
    got = new_column(case, awkward, "number_rows", by=[by] if by else None, order=order and BY_DAY)
    assert got == per_group(by, lambda rows: {i: at for at, i in enumerate(walk(rows, order), start=1)})
    assert all(type(value) is int for value in got)


def test_number_rows_names_its_column_and_follows_a_sort(case, awkward):
    add_step(case, awkward, "sort", by=[{"col": "id", "dir": "desc"}])
    assert new_column(case, awkward, "number_rows") == list(range(1, 11))
    add_step(case, awkward, "number_rows", name="n")
    add_step(case, awkward, "number_rows")
    made = status(case, awkward)["columns"][-3:]
    assert [(c["name"], c["family"]) for c in made] == [("row_number", "int"), ("n", "int"), ("row_number_2", "int")]
    assert steps.describe({"op": "number_rows", "params": {"by": ["grp"], "order": BY_DAY}}) == "Row number, partition by grp, order by day"


def test_a_running_total_of_whole_numbers_stays_whole(case, awkward):
    got = new_column(case, awkward, "running", col="qty", by=["grp"])
    assert got == [3, 8, None, 11, 1, 8, 2, 11, 2, 20] and all(type(value) is int for value in got if value is not None)


@pytest.mark.parametrize("fn", ["avg", "sum"])
@pytest.mark.parametrize("n, by", [(1, None), (2, "grp"), (3, None), (20, None)])
def test_moving(case, awkward, fn, n, by):
    def work(rows):
        out = {}
        for at, i in enumerate(rows):
            window = filled(rows[at - n + 1 : at + 1], "val") if at + 1 >= n else []
            out[i] = None if not window else sum(window) if fn == "sum" else sum(window) / len(window)
        return out

    got = new_column(case, awkward, "moving", col="val", fn=fn, n=n, by=[by] if by else None)
    same(got, per_group(by, work))


@pytest.mark.parametrize("fn, n, by, order", [("prev", 1, None, None), ("next", 1, "grp", None), ("prev", 2, "grp", "day"), ("next", 3, None, "day")])
def test_shift(case, awkward, fn, n, by, order):
    def work(rows):
        seq = walk(rows, order)
        step = -n if fn == "prev" else n
        return {i: DATA[seq[at + step]]["txt"] if 0 <= at + step < len(seq) else None for at, i in enumerate(seq)}

    got = new_column(case, awkward, "shift", col="txt", fn=fn, n=n, by=[by] if by else None, order=order and BY_DAY)
    assert got == per_group(by, work)


@pytest.mark.parametrize("fn", ["amount", "percent"])
@pytest.mark.parametrize("n, by, order", [(1, None, None), (1, "grp", "day"), (2, "grp", None)])
def test_change(case, awkward, fn, n, by, order):
    def work(rows):
        seq, out = walk(rows, order), {}
        for at, i in enumerate(seq):
            now, before = DATA[i]["val"], DATA[seq[at - n]]["val"] if at >= n else None
            if now is None or before is None:
                out[i] = None
            elif fn == "amount":
                out[i] = now - before
            else:
                out[i] = None if before == 0 else 100 * (now - before) / before
        return out

    got = new_column(case, awkward, "change", col="val", fn=fn, n=n, by=[by] if by else None, order=order and BY_DAY)
    same(got, per_group(by, work))
    if fn == "percent" and n == 1 and by is None:
        assert got[8] is None and DATA[7]["val"] == 0  # a % against 0 is blank, not infinite


# ---------------------------------------------------------------- rank, top rows


def ranked(rows: list[int], col: str, direction: str, ties: str) -> dict:
    key = (lambda i: DATA[i][col].lower()) if col == "txt" else (lambda i: DATA[i][col])
    blank = (lambda i: DATA[i][col] is None or not str(DATA[i][col]).strip()) if col == "txt" else (lambda i: DATA[i][col] is None)
    there = [i for i in rows if not blank(i)]
    better = (lambda a, b: key(a) > key(b)) if direction == "desc" else (lambda a, b: key(a) < key(b))
    out = {i: None for i in rows}
    for i in there:
        ahead = [j for j in there if better(j, i)]
        if ties == "share":
            out[i] = 1 + len(ahead)
        elif ties == "dense":
            out[i] = 1 + len({key(j) for j in ahead})
        else:
            out[i] = 1 + len(ahead) + len([j for j in there if key(j) == key(i) and j < i])
    return out


@pytest.mark.parametrize("ties", ["share", "dense", "row"])
@pytest.mark.parametrize("col, direction, by", [("val", "desc", None), ("val", "asc", "grp"), ("txt", "asc", None), ("qty", "desc", "grp")])
def test_rank(case, awkward, ties, col, direction, by):
    got = new_column(case, awkward, "rank", col=col, dir=direction, ties=ties, by=[by] if by else None)
    assert got == per_group(by, lambda rows: ranked(rows, col, direction, ties))


def test_rank_ties_and_blanks_read_as_expected(case, awkward):
    assert new_column(case, awkward, "rank", col="val") == [1, None, 4, 1, 3, 9, 6, 8, 7, 4]  # two firsts, then no second


@pytest.mark.parametrize("which, n, by", [("top", 2, None), ("top", 1, "grp"), ("bottom", 2, "grp"), ("bottom", 50, None), ("top", 3, None)])
def test_top_rows(case, awkward, which, n, by):
    kept = set()
    for rows in groups(by):
        there = [i for i in rows if DATA[i]["val"] is not None]
        there.sort(key=lambda i: (-DATA[i]["val"] if which == "top" else DATA[i]["val"], i))
        kept.update(there[:n])
    add_step(case, awkward, "top_rows", col="val", n=n, which=which, by=[by] if by else None)
    assert column(case, awkward, "id") == [DATA[i]["id"] for i in sorted(kept)]  # in the order they stood in


def test_top_rows_breaks_a_tie_by_the_earlier_row_and_says_so(case, awkward):
    add_step(case, awkward, "top_rows", col="val", n=1)
    assert column(case, awkward, "id") == ["r1"]  # r4 holds the same 10 and stands later
    assert steps.describe(case.recipe["nodes"][awkward]["steps"][-1]) == "Top 1 by val desc"


# ---------------------------------------------------------------- share, scale, unusual


@pytest.mark.parametrize("by", [None, "grp"])
def test_share_of_total_and_difference_from_average(case, awkward, by):
    def percent(rows):
        total = sum(filled(rows, "val"))
        return {i: None if DATA[i]["val"] is None or total == 0 else 100 * DATA[i]["val"] / total for i in rows}

    def diff(rows):
        mean = statistics.fmean(filled(rows, "val"))
        return {i: None if DATA[i]["val"] is None else DATA[i]["val"] - mean for i in rows}

    same(new_column(case, awkward, "share", col="val", fn="percent", by=[by] if by else None), per_group(by, percent))
    same(new_column(case, awkward, "share", col="val", fn="diff", by=[by] if by else None), per_group(by, diff))


def test_a_share_of_a_total_of_zero_is_blank(case):
    nid = add_table(case, "t", ["g", "v"], [["a", "5"], ["a", "-5"], ["b", "0"], ["c", None]], types={"v": "int"})
    assert new_column(case, nid, "share", col="v", by=["g"]) == [None, None, None, None]
    same(new_column(case, nid, "share", col="v", fn="diff", by=["g"]), [5.0, -5.0, 0.0, None])


@pytest.mark.parametrize("by", [None, "grp"])
def test_scale(case, awkward, by):
    def to_range(rows):
        there = filled(rows, "val")
        low, high = min(there), max(there)
        return {i: None if DATA[i]["val"] is None or high == low else (DATA[i]["val"] - low) / (high - low) for i in rows}

    def spreads(rows):
        there = filled(rows, "val")
        spread = statistics.stdev(there) if len(there) > 1 else 0
        return {i: None if DATA[i]["val"] is None or spread == 0 else (DATA[i]["val"] - statistics.fmean(there)) / spread for i in rows}

    same(new_column(case, awkward, "scale", col="val", how="range", by=[by] if by else None), per_group(by, to_range))
    same(new_column(case, awkward, "scale", col="val", how="spread", by=[by] if by else None), per_group(by, spreads))


@pytest.mark.parametrize("how, k, by", [("spread", 1, None), ("spread", 1.5, None), ("spread", 0.5, "g"), ("fence", 3, None), ("fence", 3, "g")])
def test_flag_unusual(case, how, k, by):
    values = ["1", "2", "2", "3", None, "2", "40", "-30", "2.5", "1.5", "2", "9"]
    labels = ["a", "a", "a", "a", "a", "b", "b", "b", "b", "b", "c", "d"]
    nid = add_table(case, "t", ["g", "v"], [[g, v] for g, v in zip(labels, values)], types={"v": "decimal"})
    numbers = [None if v is None else float(v) for v in values]
    want = []
    for at, value in enumerate(numbers):
        there = [v for v, g in zip(numbers, labels) if v is not None and (by is None or g == labels[at])]
        if value is None:
            want.append(None)
        elif how == "spread":
            want.append(len(there) > 1 and abs(value - statistics.fmean(there)) > k * statistics.stdev(there))
        else:
            low, high = quartile(there, 0.25), quartile(there, 0.75)
            want.append(value < low - 1.5 * (high - low) or value > high + 1.5 * (high - low))
    assert new_column(case, nid, "flag_unusual", col="v", how=how, k=k, by=[by] if by else None) == want
    assert True in want and False in want  # the data does have both


# ---------------------------------------------------------------- fill from the group


@pytest.mark.parametrize("mode", ["avg", "median", "common", "down", "up"])
@pytest.mark.parametrize("by", [None, "grp"])
def test_fill_from_the_group(case, awkward, mode, by):
    def work(rows):
        there, out = filled(rows, "qty"), {}
        for at, i in enumerate(rows):
            if DATA[i]["qty"] is not None:
                out[i] = DATA[i]["qty"]
            elif mode == "avg":
                out[i] = statistics.fmean(there) if there else None
            elif mode == "median":
                out[i] = float(statistics.median(there)) if there else None
            elif mode == "common":
                counts = Counter(there)
                out[i] = min(v for v in counts if counts[v] == max(counts.values())) if there else None
            else:
                near = rows[:at][::-1] if mode == "down" else rows[at + 1 :]
                out[i] = next((DATA[j]["qty"] for j in near if DATA[j]["qty"] is not None), None)
        return out

    add_step(case, awkward, "fill", col="qty", mode=mode, by=[by] if by else None)
    want = per_group(by, work)
    if mode in ("avg", "median"):
        want = [None if value is None else float(value) for value in want]
    same(column(case, awkward, "qty"), want)


def test_fill_with_the_most_common_text_of_the_group_and_what_it_refuses(case):
    rows = [["x", "red"], ["x", None], ["x", "Blue"], ["x", "red"], ["y", " "], ["y", "b"], ["y", "a"], [None, ""], ["z", None]]
    nid = add_table(case, "t", ["g", "colour"], rows)
    add_step(case, nid, "fill", col="colour", mode="common", by=["g"])
    assert column(case, nid, "colour") == ["red", "red", "Blue", "red", "a", "b", "a", None, None]  # y: a tie, the smaller wins
    assert steps.describe(case.recipe["nodes"][nid]["steps"][-1]) == "Fill nulls in colour: mode, partition by g"
    with pytest.raises(UserError) as caught:
        add_step(case, nid, "fill", col="colour", mode="avg")
    assert caught.value.message == '"colour" is not a number: no average.'


# ---------------------------------------------------------------- sample, keep the most common


def shuffled(positions: list[int], seed: int) -> list[int]:
    """Row identities are the file's row numbers: the first data row is "2"."""
    return sorted(positions, key=lambda i: (hashlib.md5(f"{i + 2}:{seed}".encode()).hexdigest(), i))


@pytest.mark.parametrize("how, n, seed, by", [("rows", 3, 1, None), ("rows", 3, 2, None), ("rows", 1, 1, "grp"), ("rows", 99, 1, None), ("percent", 50, 1, None), ("percent", 25, 5, "grp"), ("percent", 100, 1, "grp"), ("percent", 1, 1, None)])
def test_sample(case, awkward, how, n, seed, by):
    kept = set()
    for rows in groups(by):
        size = n if how == "rows" else math.floor(len(rows) * n / 100 + 0.5)
        kept.update(shuffled(rows, seed)[:size])
    add_step(case, awkward, "sample", how=how, n=n, seed=seed, by=[by] if by else None)
    assert column(case, awkward, "id") == [DATA[i]["id"] for i in sorted(kept)]
    assert rids(case, awkward) == [str(i + 2) for i in sorted(kept)]


def test_a_sample_is_the_same_every_time_and_differs_by_seed(case, awkward):
    first = add_step(case, awkward, "sample", n=4, seed=1)
    drawn = column(case, awkward, "id")
    steps.update_step(case, awkward, first, enabled=False)
    steps.update_step(case, awkward, first, enabled=True)
    assert column(case, awkward, "id") == drawn and len(drawn) == 4
    steps.update_step(case, awkward, first, params={"n": 4, "seed": 2})
    assert column(case, awkward, "id") != drawn
    add_step(case, awkward, "sort", by=[{"col": "val", "dir": "desc"}])  # a later sort does not change who was drawn
    steps.update_step(case, awkward, first, params={"n": 4, "seed": 1})
    assert sorted(column(case, awkward, "id")) == sorted(drawn)


@pytest.mark.parametrize("col, n", [("grp", 1), ("grp", 2), ("val", 2), ("qty", 2), ("txt", 99)])
def test_keep_frequent(case, awkward, col, n):
    blank = lambda value: value is None or (isinstance(value, str) and not value.strip())  # noqa: E731
    counts = Counter(row[col] for row in DATA if not blank(row[col]))
    top = sorted(counts, key=lambda value: (-counts[value], value))[:n]
    add_step(case, awkward, "keep_frequent", col=col, n=n)
    assert column(case, awkward, "id") == [row["id"] for row in DATA if row[col] in top]


# ---------------------------------------------------------------- what is refused, and the edges


@pytest.mark.parametrize(
    "op, params, message",
    [
        ("running", {"col": "txt"}, '"txt" is not a number.'),
        ("moving", {"col": "val", "n": 0}, "The number of rows must be a whole number, 1 or more."),
        ("moving", {"col": "val", "n": 2.5}, "The number of rows must be a whole number, 1 or more."),
        ("shift", {"col": "val", "n": "many"}, "The number of rows must be a number."),
        ("top_rows", {"col": "val"}, "Type the number of rows."),
        ("sample", {"how": "percent", "n": 0}, "The % of rows to keep must be more than 0 and at most 100."),
        ("sample", {"how": "percent", "n": 101}, "The % of rows to keep must be more than 0 and at most 100."),
        ("sample", {"n": 2, "seed": -1}, "The seed must be a whole number, 0 or more."),
        ("flag_unusual", {"col": "val", "k": 0}, "The number of spreads must be more than 0."),
        ("rank", {"col": "val", "by": ["nope"]}, 'The column "nope" no longer exists in awkward.'),
        ("running", {"col": "val", "order": [{"col": "nope"}]}, 'The column "nope" no longer exists in awkward.'),
    ],
)
def test_what_is_refused(case, awkward, op, params, message):
    before = case.recipe
    with pytest.raises(UserError) as caught:
        add_step(case, awkward, op, **params)
    assert caught.value.message.startswith(message), caught.value.message
    assert case.recipe is before


def test_a_default_name_never_replaces_a_column_and_a_typed_one_does(case, awkward):
    add_step(case, awkward, "rank", col="val")
    add_step(case, awkward, "rank", col="val", dir="asc")
    assert [c["name"] for c in status(case, awkward)["columns"]][2:5] == ["val", "val_rank_2", "val_rank"]
    add_step(case, awkward, "rank", col="val", name="val_rank", ties="row")  # typed: takes the place of that column
    assert [c["name"] for c in status(case, awkward)["columns"]][2:5] == ["val", "val_rank_2", "val_rank"]
    assert column(case, awkward, "val_rank") == [1, None, 4, 2, 3, 9, 6, 8, 7, 5]
