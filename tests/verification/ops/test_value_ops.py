"""The steps that make a value from the row itself (SPEC 15.2), each against the same calculation
written out in plain Python."""

from __future__ import annotations

import calendar
import math
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

import pytest

from app import steps
from app.errors import UserError
from tests.helpers import add_step, add_table, column, names, status
from tests.verification.ops.test_ops_kit import DATA, awkward, new_column, same, shown  # noqa: F401 - awkward is a fixture

VALUES = [row["val"] for row in DATA]


def said(case, nid) -> str:
    return steps.describe(case.recipe["nodes"][nid]["steps"][-1])


# ---------------------------------------------------------------- bands


@pytest.mark.parametrize("n", [2, 4, 7])
def test_bands_of_equal_width(case, awkward, n):
    there = [v for v in VALUES if v is not None]
    low, width = min(there), (max(there) - min(there)) / n
    want = []
    for value in VALUES:
        at = None if value is None else min(math.floor((value - low) / width), n - 1)
        want.append(None if value is None else f"{shown(low + at * width)} to {shown(low + (at + 1) * width)}")
    assert new_column(case, awkward, "bands", col="val", how="width", n=n) == want
    assert want[0] == want[3] and want[0].endswith(" to 10")  # the highest value sits in the last band


@pytest.mark.parametrize("n", [2, 3, 4, 20])
def test_bands_of_equal_count(case, awkward, n):
    there = sorted((i for i, v in enumerate(VALUES) if v is not None), key=lambda i: (VALUES[i], i))
    sizes = [len(there) // n + (1 if band < len(there) % n else 0) for band in range(n)]
    want, start = [None] * len(VALUES), 0
    for band, size in enumerate(sizes, start=1):
        members = there[start : start + size]
        start += size
        for i in members:
            want[i] = f"{band}: {shown(min(VALUES[j] for j in members))} to {shown(max(VALUES[j] for j in members))}"
    assert new_column(case, awkward, "bands", col="val", how="count", n=n) == want


def test_bands_at_typed_edges(case, awkward):
    def label(value):
        return None if value is None else "< 0" if value < 0 else "0 to 5" if value < 5 else "5 to 7.5" if value < 7.5 else ">= 7.5"

    got = new_column(case, awkward, "bands", col="val", how="edges", edges=["5", 0, "7.5", "5"], name="size")
    assert got == [label(value) for value in VALUES]
    assert said(case, awkward) == "Bin val at 5, 0, 7.5, 5"


def test_bands_on_one_value_no_value_and_what_is_refused(case):
    nid = add_table(case, "t", ["v", "w"], [["3", None], ["3", None], [None, None]], types={"v": "int", "w": "decimal"})
    assert new_column(case, nid, "bands", col="v") == ["3 to 3", "3 to 3", None]
    assert new_column(case, nid, "bands", col="w", how="count") == [None, None, None]
    assert new_column(case, nid, "bands", col="w", how="width", name="none") == [None, None, None]
    for params, message in [
        ({"col": "v", "n": 1}, "The number of bands must be a whole number, 2 or more."),
        ({"col": "v", "how": "edges"}, "Type the numbers to cut at, for example 10, 50, 100."),
        ({"col": "v", "how": "edges", "edges": ["ten"]}, "Each number to cut at must be a number."),
    ]:
        with pytest.raises(UserError) as caught:
            add_step(case, nid, "bands", **params)
        assert caught.value.message == message


# ---------------------------------------------------------------- dates


def part_of(day: date, part: str):
    quarter_month = 3 * ((day.month - 1) // 3) + 1
    return {
        "year": day.year, "quarter": (day.month - 1) // 3 + 1, "month": day.month, "month_name": calendar.month_name[day.month],
        "week": day.isocalendar().week, "weekday": calendar.day_name[day.weekday()], "day": day.day,
        "week_start": day - timedelta(days=day.weekday()), "month_start": day.replace(day=1),
        "quarter_start": day.replace(month=quarter_month, day=1),
    }[part]  # fmt: skip


@pytest.mark.parametrize("part", ["year", "quarter", "month", "month_name", "week", "weekday", "day", "week_start", "month_start", "quarter_start"])
def test_date_part(case, awkward, part):
    got = new_column(case, awkward, "date_part", col="day", part=part)
    assert got == [None if row["day"] is None else part_of(row["day"], part) for row in DATA]


def test_weeks_start_on_monday_and_follow_the_calendar_into_the_next_year(case, awkward):
    assert new_column(case, awkward, "date_part", col="day", part="week")[8] == 1  # Monday 30 December 2024
    assert new_column(case, awkward, "date_part", col="day", part="week_start")[0] == date(2026, 1, 5)
    assert new_column(case, awkward, "date_part", col="day", part="weekday", name="dow")[0] == "Monday"


def whole_months(a: date, b: date) -> int:
    if b < a:
        return -whole_months(b, a)
    return (b.year - a.year) * 12 + b.month - a.month - (1 if b.day < a.day else 0)


def between(a: date | None, b: date | None, unit: str):
    if a is None or b is None:
        return None
    return {"days": (b - a).days, "weeks": (b - a).days / 7, "months": whole_months(a, b)}[unit]


@pytest.mark.parametrize("unit", ["days", "weeks", "months"])
def test_date_diff_to_another_column_and_to_a_typed_date(case, awkward, unit):
    got = new_column(case, awkward, "date_diff", col="day", to="due", unit=unit)
    same(got, [between(row["day"], row["due"], unit) for row in DATA])
    fixed = date(2026, 1, 31)
    got = new_column(case, awkward, "date_diff", col="day", against="date", date="31-Jan-2026", unit=unit, name="to month end")
    same(got, [between(row["day"], fixed, unit) for row in DATA])


def test_whole_months_wait_for_the_day_of_the_month(case):
    pairs = [("2024-01-31", "2024-02-29"), ("2024-01-31", "2024-03-31"), ("2024-02-29", "2025-02-28"), ("2024-03-15", "2024-01-15"), ("2024-03-15", "2024-01-16"), ("2024-05-01", "2024-05-01")]
    nid = add_table(case, "t", ["a", "b"], pairs, types={"a": "date", "b": "datetime"})
    assert new_column(case, nid, "date_diff", col="a", to="b", unit="months") == [0, 2, 11, -2, -1, 0]
    assert said(case, nid) == "Date difference a to b in months"
    with pytest.raises(UserError) as caught:
        add_step(case, nid, "date_diff", col="a", against="date", date="soon")
    assert caught.value.sentence() == '"soon" is not a date. Type it like 2026-03-15.'
    with pytest.raises(UserError) as caught:
        add_step(case, nid, "date_diff", col="a", against="date")
    assert caught.value.message == "Type the date to count to."


# ---------------------------------------------------------------- if / else


def test_if_else_takes_the_first_condition_that_holds(case, awkward):
    params = {
        "name": "size", "where1": {"col": "val", "op": ">=", "value": 10}, "then1": "big",
        "where2": {"col": "grp", "op": "=", "value": "B"}, "then2": "b-ish",
        "where3": {"col": "val", "op": ">", "value": 3}, "then3": "mid", "otherwise": "small",
    }  # fmt: skip

    def want(row):
        if row["val"] is not None and row["val"] >= 10:
            return "big"
        if row["grp"] == "B":
            return "b-ish"
        return "mid" if row["val"] is not None and row["val"] > 3 else "small"

    assert new_column(case, awkward, "if_else", **params) == [want(row) for row in DATA]
    assert said(case, awkward) == 'Case when (3 conditions) else "small" as size'


def test_if_else_makes_numbers_when_every_value_is_one_and_blanks_without_otherwise(case, awkward):
    got = new_column(case, awkward, "if_else", name="score", where1={"col": "qty", "op": ">", "value": 4}, then1="2", otherwise=1)
    assert got == [2 if row["qty"] is not None and row["qty"] > 4 else 1 for row in DATA]
    assert status(case, awkward)["columns"][-1]["family"] == "int"
    got = new_column(case, awkward, "if_else", name="rate", where1={"col": "qty", "op": ">", "value": 4}, then1="0.5", where2={"col": "qty", "op": "is_blank"}, then2="1,000")
    same(got, [1000.0 if row["qty"] is None else 0.5 if row["qty"] > 4 else None for row in DATA])
    got = new_column(case, awkward, "if_else", name="mixed", where1={"col": "qty", "op": ">", "value": 4}, then1="7", otherwise="few")
    assert got == ["7" if row["qty"] is not None and row["qty"] > 4 else "few" for row in DATA]
    assert said(case, awkward) == 'Case when qty > 4 then "7" else "few" as mixed'


def test_if_else_replaces_a_column_of_that_name_and_what_it_refuses(case, awkward):
    add_step(case, awkward, "if_else", name="txt", where1={"col": "val", "op": "is_blank"}, then1="none", otherwise="some")
    assert names(case, awkward) == ["id", "grp", "val", "qty", "day", "due", "txt"]
    assert column(case, awkward, "txt") == ["none" if row["val"] is None else "some" for row in DATA]
    for params, message in [
        ({"name": "x", "then1": "a"}, "Add the first condition."),
        ({"name": "x", "where2": {"col": "val", "op": "is_blank"}, "then2": "a"}, "Add the first condition."),
        ({"name": "x", "where1": {"col": "val", "op": "is_blank"}}, "Type the value for the first condition."),
        ({"where1": {"col": "val", "op": "is_blank"}, "then1": "a"}, "Give the column a name."),
    ]:
        with pytest.raises(UserError) as caught:
            add_step(case, awkward, "if_else", **params)
        assert caught.value.message == message


# ---------------------------------------------------------------- round, cap

TYPED = ["2.675", "-2.675", "0.29", "1234.5", None, "0.125", "-0.125", "7", "1.005", "0.3", "-0.5", "2.5"]
ROUNDING = {"round": ROUND_HALF_UP, "floor": ROUND_FLOOR, "ceil": ROUND_CEILING}


def rounded(text: str | None, fn: str, places: int = 0, multiple: str | None = None):
    """Exact decimal arithmetic on the number as it is written."""
    if text is None:
        return None
    number = Decimal(text)
    if multiple is not None:
        return float((number / Decimal(multiple)).to_integral_value(ROUNDING[fn]) * Decimal(multiple))
    return float(number.scaleb(places).to_integral_value(ROUNDING[fn]).scaleb(-places))


@pytest.mark.parametrize("fn", ["round", "floor", "ceil"])
@pytest.mark.parametrize("places", [0, 1, 2, -2])
def test_round_to_places(case, fn, places):
    nid = add_table(case, "t", ["v"], [[text] for text in TYPED], types={"v": "decimal"})
    add_step(case, nid, "round", col="v", fn=fn, places=places)
    same(column(case, nid, "v"), [rounded(text, fn, places) for text in TYPED])


@pytest.mark.parametrize("fn", ["round", "floor", "ceil"])
@pytest.mark.parametrize("multiple", ["0.05", "0.1", "5", "0.25"])
def test_round_to_a_multiple(case, fn, multiple):
    nid = add_table(case, "t", ["v"], [[text] for text in TYPED], types={"v": "decimal"})
    got = new_column(case, nid, "round", col="v", fn=fn, multiple=float(multiple), name="r")
    same(got, [rounded(text, fn, multiple=multiple) for text in TYPED])
    assert column(case, nid, "v") == [None if text is None else float(text) for text in TYPED]  # with a name, the column stays


def test_round_reads_the_number_as_written_and_keeps_whole_numbers_whole(case):
    nid = add_table(case, "t", ["v", "n"], [["2.675", "15"], ["0.29", "25"], ["1.005", "-15"], [None, None]], types={"v": "decimal", "n": "int"})
    add_step(case, nid, "round", col="v", places=2)
    assert column(case, nid, "v") == [2.68, 0.29, 1.01, None]  # binary arithmetic alone gives 2.67 and 1.0
    assert said(case, nid) == "Round v to 2 decimals"
    add_step(case, nid, "round", col="v", fn="floor", places=1)
    assert column(case, nid, "v") == [2.6, 0.2, 1.0, None]
    assert new_column(case, nid, "round", col="n", places=-1, name="tens") == [20, 30, -20, None]
    assert new_column(case, nid, "round", col="n", fn="floor", multiple=4, name="fours") == [12, 24, -16, None]
    assert new_column(case, nid, "round", col="n", fn="abs", name="size") == [15, 25, 15, None]
    assert new_column(case, nid, "round", col="n", places=2, name="same") == [15, 25, -15, None]
    kinds = {c["name"]: c["family"] for c in status(case, nid)["columns"]}
    assert kinds == {"v": "decimal", "n": "int", "tens": "int", "fours": "int", "size": "int", "same": "int"}
    for params, message in [
        ({"col": "v", "places": 1.5}, "The number of places must be a whole number from -12 to 12 (AUGER_PLACES_MAX)."),
        ({"col": "v", "places": 13}, "The number of places must be a whole number from -12 to 12 (AUGER_PLACES_MAX)."),
        ({"col": "v", "multiple": 0}, "The multiple must be more than 0."),
    ]:
        with pytest.raises(UserError) as caught:
            add_step(case, nid, "round", **params)
        assert caught.value.message == message


@pytest.mark.parametrize("low, high", [(0, 5), (None, 4.5), (1, None), (-100, 100), (5, 5)])
def test_clip(case, awkward, low, high):
    def capped(value):
        if value is None:
            return None
        value = value if low is None else max(value, low)
        return float(value if high is None else min(value, high))

    add_step(case, awkward, "clip", col="val", low=low, high=high)
    same(column(case, awkward, "val"), [capped(value) for value in VALUES])


def test_clip_keeps_whole_numbers_whole_and_says_what_it_did(case, awkward):
    got = new_column(case, awkward, "clip", col="qty", low=1, high=5, name="some")
    assert got == [None if row["qty"] is None else min(max(row["qty"], 1), 5) for row in DATA]
    assert said(case, awkward) == "Clip qty to 1 .. 5 as some"
    add_step(case, awkward, "clip", col="qty", high=5)
    assert said(case, awkward) == "Clip qty upper 5"
    for params, message in [({"col": "qty"}, "Type a low limit, a high limit or both."), ({"col": "qty", "low": 2, "high": 1}, "The low limit is above the high limit.")]:
        with pytest.raises(UserError) as caught:
            add_step(case, awkward, "clip", **params)
        assert caught.value.message == message


# ---------------------------------------------------------------- text

TEXTS = [row["txt"] for row in DATA]


@pytest.mark.parametrize("part, find, end", [("before", "-", None), ("after", "-", None), ("between", "-", "-"), ("between", "y", "z"), ("after", "é-", None), ("before", "x", None)])
def test_extract(case, awkward, part, find, end):
    def cut(text):
        if text is None or find not in text:
            return None
        head, tail = text.split(find, 1)
        if part == "before":
            return head or None
        if part == "after":
            return tail or None
        return (tail.split(end, 1)[0] or None) if end in tail else None

    assert new_column(case, awkward, "extract", col="txt", part=part, find=find, end=end) == [cut(text) for text in TEXTS]


def test_extract_from_a_number_and_what_it_refuses(case, awkward):
    assert new_column(case, awkward, "extract", col="val", part="before", find=".") == ["10", None, "5", "10", "7", "-2", "4", "0", "1", "5"]
    assert said(case, awkward) == 'Substring of val before "."'
    for params, message in [({"col": "txt"}, "Type the text to cut at."), ({"col": "txt", "part": "between", "find": "-"}, "Type the text the part ends at.")]:
        with pytest.raises(UserError) as caught:
            add_step(case, awkward, "extract", **params)
        assert caught.value.message == message


@pytest.mark.parametrize("how, find, exact", [("contains", "X", False), ("contains", "X", True), ("starts", "y", False), ("ends", "2", False), ("ends", "Ü", False), ("contains", " ", True)])
def test_text_flag(case, awkward, how, find, exact):
    def flag(text):
        text, wanted = text or "", find
        if not exact:
            text, wanted = text.lower(), wanted.lower()
        return {"contains": wanted in text, "starts": text.startswith(wanted), "ends": text.endswith(wanted)}[how]

    got = new_column(case, awkward, "text_flag", col="txt", how=how, find=find, case_sensitive=exact)
    assert got == [flag(text) for text in TEXTS] and True in got and False in got


def test_text_length(case, awkward):
    assert new_column(case, awkward, "text_length", col="txt") == [None if text is None else len(text) for text in TEXTS]
    assert new_column(case, awkward, "text_length", col="qty", name="digits") == [None if row["qty"] is None else len(str(row["qty"])) for row in DATA]


@pytest.mark.parametrize("side, filler, width", [("left", "0", 5), ("right", ".", 4), ("left", "ab", 6), ("left", "0", 1)])
def test_pad(case, awkward, side, filler, width):
    def padded(text):
        if text is None or not text.strip() or len(text) >= width:
            return text
        fill = (filler * width)[: width - len(text)]
        return fill + text if side == "left" else text + fill

    add_step(case, awkward, "pad", col="txt", width=width, side=side, **{"with": filler})
    assert column(case, awkward, "txt") == [padded(text) for text in TEXTS]


def test_pad_a_number_into_a_new_text_column(case, awkward):
    got = new_column(case, awkward, "pad", col="qty", width=3, name="code")
    assert got == [None if row["qty"] is None else str(row["qty"]).rjust(3, "0") for row in DATA]
    assert said(case, awkward) == 'Pad qty to width 3 as code'
    for params, message in [({"col": "txt", "width": 201}, "The width can be at most 200 characters (AUGER_PAD_MAX)."), ({"col": "txt", "width": 3, "with": ""}, "Type the character to pad with.")]:
        with pytest.raises(UserError) as caught:
            add_step(case, awkward, "pad", **params)
        assert caught.value.message == message


# ---------------------------------------------------------------- across columns


@pytest.mark.parametrize("fn", ["sum", "avg", "min", "max", "count", "first"])
def test_across_numbers(case, awkward, fn):
    def work(row):
        there = [value for value in (row["val"], row["qty"]) if value is not None]
        if fn == "count":
            return len(there)
        if not there:
            return None
        return float({"sum": sum, "avg": lambda v: sum(v) / len(v), "min": min, "max": max, "first": lambda v: v[0]}[fn](there))

    add_step(case, awkward, "update", set=[{"col": "val", "expr": "NULL"}], where={"col": "qty", "op": "is_blank"})  # one row with neither
    data = [{**row, "val": None if row["qty"] is None else row["val"]} for row in DATA]
    got = new_column(case, awkward, "across", cols=["val", "qty"], fn=fn)
    same(got, [work(row) for row in data])
    assert got[2] == (0 if fn == "count" else None)


def test_across_text_dates_and_what_is_refused(case, awkward):
    blank = lambda text: text is None or not text.strip()  # noqa: E731
    got = new_column(case, awkward, "across", cols=["txt", "grp", "id"], fn="first", name="label")
    assert got == [next(value for value in (row["txt"], row["grp"], row["id"]) if not blank(value)) for row in DATA]
    assert new_column(case, awkward, "across", cols=["txt", "grp"], fn="count") == [sum(not blank(value) for value in (row["txt"], row["grp"])) for row in DATA]
    got = new_column(case, awkward, "across", cols=["day", "due"], fn="max", name="latest")
    assert got == [max([d for d in (row["day"], row["due"]) if d is not None], default=None) for row in DATA]
    assert said(case, awkward) == "Max across day, due as latest"
    for params, start in [
        ({"cols": ["val", "txt"], "fn": "sum"}, "val, txt are not all numbers."),
        ({"cols": ["val", "day"], "fn": "min"}, "val, day are different types"),
        ({"cols": [], "fn": "sum"}, "Pick at least one column."),
    ]:
        with pytest.raises(UserError) as caught:
            add_step(case, awkward, "across", **params)
        assert caught.value.message.startswith(start), caught.value.message
