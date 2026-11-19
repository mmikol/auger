"""The window options added for parity (ops-gap W1-W4): moving over rows or a span of time, centred,
with or without an early start; first / last / Nth of a group; rank as a %, as the % of rows so far
and as N equal groups; running median, product and different values; a group's number next to
every row. Each against the same calculation written out in plain Python."""

from __future__ import annotations

import math
import statistics
from datetime import date, datetime, time, timedelta

import pytest

from app import steps
from app.errors import UserError
from tests.helpers import add_step, add_table, column, names
from tests.verification.ops.test_ops_kit import DATA, awkward, groups, new_column, same, walk  # noqa: F401 - awkward is a fixture

BY_DAY = [{"col": "day", "dir": "asc"}]


def filled(rows: list[int], col: str) -> list:
    return [DATA[i][col] for i in rows if DATA[i][col] is not None]


def per_group(by: str | None, work) -> list:
    out: dict[int, object] = {}
    for rows in groups(by):
        out.update(work(rows))
    return [out[i] for i in range(len(DATA))]


def worked(fn: str, values: list[float]):
    """One number from the filled values of a window, the way a person would work it out."""
    if fn == "count":
        return len(values)
    if not values:
        return None
    if fn == "spread":
        return statistics.stdev(values) if len(values) > 1 else None
    return {
        "avg": lambda: sum(values) / len(values), "sum": lambda: sum(values), "min": lambda: min(values), "max": lambda: max(values),
        "median": lambda: float(statistics.median(values)), "product": lambda: float(math.prod(values)),
    }[fn]()  # fmt: skip


# ---------------------------------------------------------------- W1: moving over rows


@pytest.mark.parametrize("fn", ["avg", "sum", "min", "max", "count", "median", "spread"])
@pytest.mark.parametrize(
    "n, by, order, centre, partial",
    [(3, None, None, False, False), (2, "grp", "day", False, True), (3, "grp", None, True, False), (4, None, "day", True, True), (1, None, None, True, False)],
)
def test_moving_over_rows(case, awkward, fn, n, by, order, centre, partial):
    back, ahead = (n // 2, (n - 1) // 2) if centre else (n - 1, 0)

    def work(rows):
        seq, out = walk(rows, order), {}
        for at, i in enumerate(seq):
            whole = at - back >= 0 and at + ahead < len(seq)
            window = seq[max(at - back, 0) : at + ahead + 1]
            out[i] = worked(fn, filled(window, "val")) if whole or partial else None
        return out

    got = new_column(
        case, awkward, "moving", col="val", fn=fn, n=n, by=[by] if by else None, order=order and BY_DAY, centre=centre, partial=partial
    )
    same(got, per_group(by, work))


def test_a_centred_window_of_three_is_the_row_and_its_two_neighbours(case, awkward):
    got = new_column(case, awkward, "moving", col="qty", fn="sum", n=3, centre=True)
    qty = [row["qty"] for row in DATA]  # 3, 5, blank, 3, 1, 8, 2, 0, 1, 12
    assert got == [None, 8, 8, 4, 12, 11, 10, 3, 13, None] and qty[2] is None
    early = new_column(case, awkward, "moving", col="qty", fn="sum", n=3, centre=True, partial=True)
    assert early == [8, 8, 8, 4, 12, 11, 10, 3, 13, 13]
    even = new_column(case, awkward, "moving", col="qty", fn="max", n=4, centre=True)  # two rows back, the row, one ahead
    assert even == [None, None, 5, 5, 8, 8, 8, 8, 12, None]


def test_an_older_moving_step_reads_as_it_always_did(case, awkward):
    old = new_column(case, awkward, "moving", col="val", n=2)
    new = new_column(case, awkward, "moving", col="val", n=2, fn="avg", span="rows", unit="days", centre=False, partial=False)
    assert old == new == [None, 10.0, 5.0, 7.5, 8.5, 2.25, 0.75, 2.0, 0.5, 3.0]


# ---------------------------------------------------------------- W1: moving over a span of time

SALES = [  # id, shop, day, at (the same day with a time), sold
    ["s1", "N", "2026-03-01", "2026-03-01 09:00:00", "10"],
    ["s2", "N", "2026-03-02", "2026-03-02 09:30:00", "20"],
    ["s3", "S", "2026-03-02", "2026-03-02 10:00:00", "5"],
    ["s4", "N", "2026-03-02", "2026-03-02 21:00:00", "1"],  # a second sale on a day
    ["s5", "N", "2026-03-05", "2026-03-05 09:00:00", None],  # a day with no number
    ["s6", "N", "2026-03-08", "2026-03-08 08:59:59", "40"],
    ["s7", "N", None, None, "99"],  # no date: in no window, and gets no value
    ["s8", "S", "2026-03-09", "2026-03-09 10:00:00", "7"],
    ["s9", "N", "2026-03-09", "2026-03-09 09:30:00", "2"],
    ["s10", "S", "2026-04-02", "2026-04-02 10:00:00", "8"],
    ["s11", "N", "2026-01-31", "2026-01-31 12:00:00", "3"],  # out of order in the file
    ["s12", "S", "2026-03-31", "2026-03-31 00:00:00", "4"],
]
SOLD = [None if row[4] is None else int(row[4]) for row in SALES]
DAYS = [None if row[2] is None else date.fromisoformat(row[2]) for row in SALES]
MOMENTS = [None if row[3] is None else datetime.fromisoformat(row[3]) for row in SALES]


@pytest.fixture
def sales(case) -> str:
    return add_table(case, "sales", ["id", "shop", "day", "at", "sold"], SALES, types={"day": "date", "at": "datetime", "sold": "int"})


def months_back(moment: datetime, months: int) -> datetime:
    """The same day of the month, `months` earlier; the last day of a shorter month."""
    index = moment.year * 12 + moment.month - 1 - months
    year, month = divmod(index, 12)
    for day in range(moment.day, 0, -1):
        try:
            return moment.replace(year=year, month=month + 1, day=day)
        except ValueError:
            continue
    raise AssertionError


def span_back(moment: datetime, n: float, unit: str) -> datetime:
    if unit == "months":
        return months_back(moment, int(n))
    return moment - timedelta(**{unit: n})


def over_time(col: str, fn: str, n: int, unit: str, by_shop: bool, centre: bool, partial: bool) -> list:
    """Row by row: the sales of the same shop whose moment lies in the span that ends at the row's
    moment (or has it in the middle); the far end of the span is outside it."""
    as_day = col == "day"
    moments = [None if day is None else datetime.combine(day, time()) for day in DAYS] if as_day else MOMENTS
    out = []
    for i, now in enumerate(moments):
        if now is None:
            out.append(None)
            continue
        mates = [j for j, other in enumerate(moments) if other is not None and (not by_shop or SALES[j][1] == SALES[i][1])]
        if centre:
            start, end = now - timedelta(**{unit: n / 2}), now + timedelta(**{unit: n / 2})
        else:
            start, end = span_back(now, n, unit), now
        window = [SOLD[j] for j in mates if start < moments[j] <= end and SOLD[j] is not None]
        first, last = min(moments[j] for j in mates), max(moments[j] for j in mates)
        if as_day:  # the data covers the span when every day of it lies between the first and the last day there is
            days = [start.date() + timedelta(days=k) for k in range(1, (end.date() - start.date()).days + 2)]
            days = [day for day in days if start < datetime.combine(day, time()) <= end]
            covered = first.date() <= days[0] and days[-1] <= last.date()
        else:
            covered = first <= start + timedelta(microseconds=1) and (not centre or last >= end)
        out.append(worked(fn, [float(v) for v in window]) if covered or partial else None)
    return out


@pytest.mark.parametrize("fn", ["sum", "avg", "count", "max", "median"])
@pytest.mark.parametrize(
    "col, n, unit, by_shop, centre, partial",
    [
        ("day", 7, "days", True, False, True), ("day", 7, "days", True, False, False), ("day", 1, "weeks", False, False, True),
        ("day", 3, "days", True, True, True), ("day", 3, "days", False, True, False), ("day", 4, "days", True, True, True),
        ("day", 1, "months", True, False, True), ("day", 1, "months", False, False, False), ("day", 2, "months", True, False, True),
        ("at", 24, "hours", True, False, True), ("at", 1, "days", False, False, False), ("at", 90, "minutes", False, False, True),
        ("at", 12, "hours", True, True, True), ("at", 7, "days", True, True, False),
    ],
)  # fmt: skip
def test_moving_over_a_span_of_time(case, sales, fn, col, n, unit, by_shop, centre, partial):
    params = dict(col="sold", fn=fn, span="time", n=n, unit=unit, centre=centre, partial=partial, order=[{"col": col, "dir": "asc"}])
    got = new_column(case, sales, "moving", by=["shop"] if by_shop else None, **params)
    want = over_time(col, fn, n, unit, by_shop, centre, partial)
    if fn != "count":
        want = [None if value is None else float(value) for value in want]
        got = [None if value is None else float(value) for value in got]
    same(got, want)


def test_seven_days_on_daily_rows_are_seven_rows(case):
    rows = [[f"2026-05-{day:02d}", str(day)] for day in range(1, 15)]
    nid = add_table(case, "daily", ["day", "n"], rows, types={"day": "date", "n": "int"})
    by_day = [{"col": "day", "dir": "asc"}]
    got = new_column(case, nid, "moving", col="n", fn="sum", span="time", n=7, unit="days", order=by_day)
    assert got == [None] * 6 + [sum(range(day - 6, day + 1)) for day in range(7, 15)]  # the 7th day is the first with a week behind it
    same_as_rows = new_column(case, nid, "moving", col="n", fn="sum", n=7, order=by_day)
    assert got == same_as_rows
    early = new_column(case, nid, "moving", col="n", fn="sum", span="time", n=7, unit="days", order=by_day, partial=True)
    assert early[:7] == [1, 3, 6, 10, 15, 21, 28]
    centred = new_column(case, nid, "moving", col="n", fn="count", span="time", n=7, unit="days", order=by_day, centre=True)
    assert centred == [None] * 3 + [7] * 8 + [None] * 3  # three days each side
    backwards = new_column(case, nid, "moving", col="n", fn="sum", span="time", n=7, unit="days", order=[{"col": "day", "dir": "desc"}])
    assert backwards == got  # a span of time always looks back in time


def test_a_span_of_time_needs_one_date_to_order_by(case, sales):
    base = dict(col="sold", span="time", n=7)
    for order, said in [
        (None, "A span of time needs one date to order by."),
        ([{"col": "day", "dir": "asc"}, {"col": "at", "dir": "asc"}], "A span of time needs one date to order by."),
        ([{"col": "sold", "dir": "asc"}], '"sold" is not a date.'),
    ]:
        with pytest.raises(UserError) as refused:
            add_step(case, sales, "moving", order=order, **base)
        assert refused.value.message == said
    with pytest.raises(UserError):
        add_step(case, sales, "moving", order=[{"col": "day", "dir": "asc"}], unit="years", **base)
    with pytest.raises(UserError):
        add_step(case, sales, "moving", col="sold", n=3, span="week")


def test_moving_sentences_and_names(case, sales):
    said = steps.describe
    assert said({"op": "moving", "params": {"col": "sold", "fn": "median", "n": 3}}) == "Rolling median of sold over 3 rows"
    time_step = {"col": "sold", "fn": "max", "span": "time", "n": 7, "unit": "days", "order": [{"col": "day", "dir": "asc"}], "by": ["shop"]}
    assert said({"op": "moving", "params": time_step}) == "Rolling max of sold over 7 days, partition by shop, order by day"
    assert said({"op": "moving", "params": {"col": "sold", "n": 3, "centre": True}}) == "Rolling mean of sold over 3 rows, centered"
    for fn, word in [("min", "lowest"), ("max", "highest"), ("count", "count"), ("median", "median"), ("spread", "spread")]:
        add_step(case, sales, "moving", col="sold", fn=fn, n=2)
        assert names(case, sales)[names(case, sales).index("sold") + 1] == f"sold_moving_{word}"


# ---------------------------------------------------------------- W2: first, last, Nth of a group


@pytest.mark.parametrize("fn, n", [("first", 1), ("last", 1), ("nth", 1), ("nth", 2), ("nth", 4), ("nth", 30)])
@pytest.mark.parametrize("by, order, col", [(None, None, "txt"), ("grp", None, "val"), ("grp", "day", "id"), (None, "day", "qty")])
def test_first_last_and_nth_of_a_group(case, awkward, fn, n, by, order, col):
    def work(rows):
        seq = walk(rows, order)
        at = {"first": 0, "last": len(seq) - 1}.get(fn, n - 1)
        return {i: DATA[seq[at]][col] if at < len(seq) else None for i in rows}

    got = new_column(case, awkward, "shift", col=col, fn=fn, n=n, by=[by] if by else None, order=order and BY_DAY)
    same(got, per_group(by, work))


def test_first_and_last_do_not_ask_for_a_number_and_say_what_they_are(case, awkward):
    assert new_column(case, awkward, "shift", col="id", fn="last", n="nonsense") == ["r10"] * 10
    add_step(case, awkward, "shift", col="id", fn="first", by=["grp"])
    assert column(case, awkward, "id_first") == ["r1", "r1", "r3", "r1", "r5", "r3", "r7", "r1", "r5", "r3"]
    with pytest.raises(UserError):
        add_step(case, awkward, "shift", col="id", fn="nth", n=0)
    said = steps.describe
    assert said({"op": "shift", "params": {"col": "id", "fn": "first", "by": ["grp"]}}) == "First value of id, partition by grp"
    assert said({"op": "shift", "params": {"col": "id", "fn": "last", "order": BY_DAY}}) == "Last value of id, order by day"
    assert said({"op": "shift", "params": {"col": "id", "fn": "nth", "n": 3}}) == "Nth value (3) of id"
    assert said({"op": "shift", "params": {"col": "id"}}) == "Lag id by 1"


# ---------------------------------------------------------------- W3: rank as a %, as % of rows so far, in N groups


def ranked(rows: list[int], col: str, desc: bool) -> list[int]:
    """The rows with a value, in rank order; of equal values the earlier row first."""
    have = [i for i in rows if DATA[i][col] is not None]
    return sorted(have, key=lambda i: (-DATA[i][col] if desc else DATA[i][col], i))


@pytest.mark.parametrize("direction", ["desc", "asc"])
@pytest.mark.parametrize("by", [None, "grp"])
def test_rank_as_a_percent_and_as_the_share_of_rows_so_far(case, awkward, direction, by):
    def work(ties):
        def one(rows):
            seq, out = ranked(rows, "val", direction == "desc"), {i: None for i in rows}
            for i in seq:
                ahead = sum(1 for j in seq if (DATA[j]["val"] > DATA[i]["val"]) == (direction == "desc") and DATA[j]["val"] != DATA[i]["val"])
                level = sum(1 for j in seq if DATA[j]["val"] == DATA[i]["val"])
                if ties == "percent":
                    out[i] = 0.0 if len(seq) == 1 else 100 * ahead / (len(seq) - 1)
                else:
                    out[i] = 100 * (ahead + level) / len(seq)
            return out

        return one

    for ties in ("percent", "cumulative"):
        got = new_column(case, awkward, "rank", col="val", dir=direction, ties=ties, by=[by] if by else None)
        same(got, per_group(by, work(ties)))


@pytest.mark.parametrize("n", [1, 2, 3, 4, 20])
@pytest.mark.parametrize("direction, by", [("desc", None), ("asc", "grp"), ("asc", None)])
def test_rank_in_n_equal_groups(case, awkward, n, direction, by):
    def work(rows):
        seq, out = ranked(rows, "val", direction == "desc"), {i: None for i in rows}
        size, extra = divmod(len(seq), n)
        dealt = [group + 1 for group in range(n) for _ in range(size + (1 if group < extra else 0))]
        out.update(dict(zip(seq, dealt)))
        return out

    got = new_column(case, awkward, "rank", col="val", dir=direction, ties="groups", n=n, by=[by] if by else None)
    assert got == per_group(by, work)


def test_rank_options_by_hand_and_in_words(case, awkward):
    # val: 10, blank, 5, 10, 7, -2.5, 4, 0, 1, 5 -> nine values; largest first: 10 10 7 5 5 4 1 0 -2.5
    percent = new_column(case, awkward, "rank", col="val", ties="percent")
    same(percent, [0.0, None, 37.5, 0.0, 25.0, 100.0, 62.5, 87.5, 75.0, 37.5])
    so_far = new_column(case, awkward, "rank", col="val", ties="cumulative")
    same(so_far, [200 / 9, None, 500 / 9, 200 / 9, 300 / 9, 100.0, 600 / 9, 800 / 9, 700 / 9, 500 / 9])
    thirds = new_column(case, awkward, "rank", col="val", ties="groups", n=3)
    assert thirds == [1, None, 2, 1, 1, 3, 2, 3, 3, 2]
    assert new_column(case, awkward, "rank", col="val", ties="groups") == new_column(case, awkward, "rank", col="val", ties="groups", n=4)
    for bad in (0, 2.5, "many"):
        with pytest.raises(UserError):
            add_step(case, awkward, "rank", col="val", ties="groups", n=bad)
    said = steps.describe
    assert said({"op": "rank", "params": {"col": "val", "ties": "percent"}}) == "Percent rank by val desc"
    assert said({"op": "rank", "params": {"col": "val", "ties": "groups", "n": 10, "dir": "asc"}}) == "Ntile 10 by val"
    assert said({"op": "rank", "params": {"col": "val", "ties": "cumulative", "by": ["grp"]}}) == "Cumulative distribution of val desc, partition by grp"
    assert said({"op": "rank", "params": {"col": "val"}}) == "Rank by val desc"


def test_rank_as_a_percent_works_on_text_and_dates(case, awkward):
    days = new_column(case, awkward, "rank", col="day", dir="asc", ties="percent")
    have = sorted(row["day"] for row in DATA if row["day"] is not None)
    want = [None if row["day"] is None else 100 * sum(1 for day in have if day < row["day"]) / (len(have) - 1) for row in DATA]
    same(days, want)
    groups_of_text = new_column(case, awkward, "rank", col="grp", dir="asc", ties="groups", n=2)
    assert groups_of_text == [1, 1, 2, 1, None, 2, 2, 1, None, 2]  # A A A A | B B B C; blanks have no group


# ---------------------------------------------------------------- W4: running median, product, different values


@pytest.mark.parametrize("fn", ["median", "product", "distinct"])
@pytest.mark.parametrize("by, order", [(None, None), ("grp", None), ("grp", "day"), (None, "day")])
def test_running_median_product_and_different_values(case, awkward, fn, by, order):
    def work(rows):
        seen, out = [], {}
        for i in walk(rows, order):
            if DATA[i]["val"] is not None:
                seen.append(DATA[i]["val"])
            out[i] = len(set(seen)) if fn == "distinct" else worked(fn, seen)
        return out

    got = new_column(case, awkward, "running", col="val", fn=fn, by=[by] if by else None, order=order and BY_DAY)
    same(got, per_group(by, work))


def test_running_additions_by_hand_and_in_words(case, awkward):
    # qty: 3, 5, blank, 3, 1, 8, 2, 0, 1, 12
    assert new_column(case, awkward, "running", col="qty", fn="distinct") == [1, 2, 2, 2, 3, 4, 5, 6, 6, 7]
    same(new_column(case, awkward, "running", col="qty", fn="product"), [3.0, 15.0, 15.0, 45.0, 45.0, 360.0, 720.0, 0.0, 0.0, 0.0])
    same(new_column(case, awkward, "running", col="qty", fn="median"), [3.0, 4.0, 4.0, 3.0, 3.0, 3.0, 3.0, 3.0, 2.5, 3.0])
    assert names(case, awkward)[4:7] == ["qty_running_median", "qty_running_product", "qty_running_different"]
    said = steps.describe
    assert said({"op": "running", "params": {"col": "qty", "fn": "product"}}) == "Cumulative product of qty"
    assert said({"op": "running", "params": {"col": "qty", "fn": "distinct", "by": ["grp"]}}) == "Cumulative count distinct of qty, partition by grp"


# ---------------------------------------------------------------- a group's number next to every row


@pytest.mark.parametrize("fn", ["sum", "avg", "count", "min", "max", "median"])
@pytest.mark.parametrize("by", [None, "grp"])
def test_a_number_about_the_group_on_every_row(case, awkward, fn, by):
    def work(rows):
        value = worked(fn, filled(rows, "val"))
        return {i: value for i in rows}  # also on the row whose own cell is blank

    got = new_column(case, awkward, "share", col="val", fn=fn, by=[by] if by else None)
    same(got, per_group(by, work))


def test_group_numbers_by_hand_and_in_words(case, awkward):
    assert new_column(case, awkward, "share", col="qty", fn="sum", by=["grp"]) == [11, 11, 20, 11, 2, 20, 2, 11, 2, 20]
    assert new_column(case, awkward, "share", col="qty", fn="count", by=["grp"]) == [4, 4, 2, 4, 2, 2, 1, 4, 2, 2]
    assert names(case, awkward)[4:6] == ["qty_group_count", "qty_group_total"]
    assert steps.describe({"op": "share", "params": {"col": "qty", "fn": "sum", "by": ["grp"]}}) == "Group sum of qty, partition by grp"
    assert steps.describe({"op": "share", "params": {"col": "qty"}}) == "Percent of total of qty"
