"""The calculations added for parity (ops-gap C1-C4): arithmetic on a number column, changes of
units, a random number per row that stays the same for a seed, and if / else with any number of
conditions whose results are typed, a column or a formula. Each against plain Python."""

from __future__ import annotations

import hashlib
import math
import statistics
from datetime import date

import pytest

from app import catalog, ops_math, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, column, names, rids, status
from tests.verification.ops.test_ops_kit import DATA, ROWS, awkward, new_column, same  # noqa: F401 - awkward is a fixture

VAL = [row["val"] for row in DATA]  # 10, blank, 5, 10, 7, -2.5, 4, 0, 1, 5
QTY = [row["qty"] for row in DATA]  # 3, 5, blank, 3, 1, 8, 2, 0, 1, 12


def each(values: list, work) -> list:
    return [None if value is None else work(value) for value in values]


def both(a: list, b: list, work) -> list:
    return [None if x is None or y is None else work(x, y) for x, y in zip(a, b)]


def finite(work):
    """The answer, or nothing where the arithmetic has none."""

    def safe(*numbers):
        try:
            answer = work(*numbers)
        except (ValueError, ZeroDivisionError, OverflowError):
            return None
        return answer if not isinstance(answer, complex) and math.isfinite(answer) else None

    return safe


# ---------------------------------------------------------------- C2: arithmetic

WITH_A_NUMBER = {
    "plus": lambda x, y: x + y,
    "minus": lambda x, y: x - y,
    "times": lambda x, y: x * y,
    "divide": finite(lambda x, y: x / y),
    "remainder": finite(lambda x, y: math.fmod(x, y)),
    "power": finite(lambda x, y: math.pow(x, y)),
}
ALONE = {
    "sqrt": finite(math.sqrt),
    "ln": finite(math.log),
    "log10": finite(math.log10),
    "exp": finite(math.exp),
    "negate": lambda x: -x,
}


@pytest.mark.parametrize("fn", sorted(WITH_A_NUMBER))
@pytest.mark.parametrize("n", [2, -3, 0.5, 0, 2.5])
def test_a_column_and_a_typed_number(case, awkward, fn, n):
    got = new_column(case, awkward, "math", col="val", fn=fn, n=n)
    same(got, each(VAL, lambda x: None if (y := WITH_A_NUMBER[fn](x, n)) is None else float(y)))
    whole = new_column(case, awkward, "math", col="qty", fn=fn, n=n)
    want = each(QTY, lambda x: WITH_A_NUMBER[fn](x, n))
    stays_whole = fn in ("plus", "minus", "times", "remainder") and isinstance(n, int)
    same(whole, want if stays_whole else [None if value is None else float(value) for value in want])
    if stays_whole:
        assert all(type(value) is int for value in whole if value is not None)


@pytest.mark.parametrize("fn", sorted(WITH_A_NUMBER))
def test_a_column_and_another_column(case, awkward, fn):
    got = new_column(case, awkward, "math", col="val", fn=fn, **{"with": "column", "other": "qty"})
    same(got, both(VAL, QTY, lambda x, y: None if (z := WITH_A_NUMBER[fn](x, y)) is None else float(z)))
    back = new_column(case, awkward, "math", col="qty", fn=fn, **{"with": "column", "other": "val"})
    same(back, both(QTY, VAL, lambda x, y: None if (z := WITH_A_NUMBER[fn](x, y)) is None else float(z)))


@pytest.mark.parametrize("fn", sorted(ALONE))
def test_the_ones_that_take_no_second_number(case, awkward, fn):
    got = new_column(case, awkward, "math", col="val", fn=fn, n="not looked at", other="nor this")
    same(got, each(VAL, lambda x: None if (y := ALONE[fn](x)) is None else float(y)))
    if fn != "negate":
        whole = new_column(case, awkward, "math", col="qty", fn=fn)
        same(whole, each(QTY, lambda x: None if (y := ALONE[fn](x)) is None else float(y)))


def test_math_by_hand(case, awkward):
    assert new_column(case, awkward, "math", col="qty", fn="sign") == [1, 1, None, 1, 1, 1, 1, 0, 1, 1]
    assert new_column(case, awkward, "math", col="val", fn="sign") == [1, None, 1, 1, 1, -1, 1, 0, 1, 1]
    assert new_column(case, awkward, "math", col="qty", fn="negate") == [-3, -5, None, -3, -1, -8, -2, 0, -1, -12]
    same(new_column(case, awkward, "math", col="val", fn="divide", n=0), [None] * 10)  # nothing divides by 0
    same(new_column(case, awkward, "math", col="val", fn="remainder", n=3), [1.0, None, 2.0, 1.0, 1.0, -2.5, 1.0, 0.0, 1.0, 2.0])
    same(new_column(case, awkward, "math", col="val", fn="sqrt")[4:8], [math.sqrt(7), None, 2.0, 0.0])  # no root of -2.5
    same(new_column(case, awkward, "math", col="val", fn="ln")[5:9], [None, math.log(4), None, 0.0])  # no log of -2.5 or 0
    same(new_column(case, awkward, "math", col="val", fn="power", n=0.5)[5:8], [None, 2.0, 0.0])
    same(new_column(case, awkward, "math", col="val", fn="power", n=-1)[6:9], [0.25, None, 1.0])  # 0 to the power -1 has no answer
    same(new_column(case, awkward, "math", col="val", fn="exp", n=None)[7:9], [1.0, math.e])
    huge = new_column(case, awkward, "math", col="qty", fn="times", n=9223372036854775807)  # too large to hold: blank, not an error
    assert huge == [None, None, None, None, 9223372036854775807, None, None, 0, 9223372036854775807, None]
    assert new_column(case, awkward, "math", col="val", fn="power", n=400)[0] is None and status(case, awkward)["status"] == "ok"


def test_math_names_kinds_sentences_and_refusals(case, awkward):
    add_step(case, awkward, "math", col="qty", n=1)  # plus, with a number, when nothing else is said
    add_step(case, awkward, "math", col="qty", fn="divide", n=4, name="quarter")
    add_step(case, awkward, "math", col="qty", fn="sqrt")
    assert names(case, awkward)[3:7] == ["qty", "qty_root", "quarter", "qty_plus"]
    kinds = {c["name"]: c["family"] for c in status(case, awkward)["columns"]}
    assert (kinds["qty_plus"], kinds["quarter"], kinds["qty_root"]) == ("int", "decimal", "decimal")
    add_step(case, awkward, "math", col="qty", fn="times", n=2, name="qty")  # a column of that name is replaced
    assert column(case, awkward, "qty") == each(QTY, lambda x: x * 2)
    said = steps.describe
    assert said({"op": "math", "params": {"col": "qty", "fn": "plus", "n": 2}}) == "Arithmetic: qty + 2"
    assert said({"op": "math", "params": {"col": "qty", "fn": "divide", "with": "column", "other": "val", "name": "rate"}}) == "Arithmetic: qty / val as rate"
    assert said({"op": "math", "params": {"col": "qty", "fn": "sqrt"}}) == "Square root of qty"
    assert said({"op": "math", "params": {"col": "qty", "fn": "negate"}}) == "Negate qty"
    for params, message in [
        ({"col": "qty", "fn": "plus"}, "Type the number."),
        ({"col": "qty", "fn": "plus", "n": "two"}, "The number must be a number."),
        ({"col": "txt", "fn": "plus", "n": 1}, '"txt" is not a number.'),
        ({"col": "qty", "fn": "plus", "with": "column", "other": "txt"}, '"txt" is not a number.'),
        ({"col": "qty", "fn": "plus", "with": "column"}, "Pick a column."),
    ]:
        with pytest.raises(UserError) as refused:
            add_step(case, awkward, "math", **params)
        assert refused.value.message == message, params
    for bad in ({"fn": "cube"}, {"fn": "plus", "with": "table", "n": 1}, {"fn": "convert", "units": "km_parsecs"}):
        with pytest.raises(UserError):
            add_step(case, awkward, "math", col="qty", **bad)


# ---------------------------------------------------------------- C4: a change of units

# What 100 of the first unit is in the second, from the units' definitions (one mile is 1.609344 km ...).
HUNDRED = {
    "km_miles": 100 / 1.609344, "miles_km": 160.9344, "m_feet": 100 / 0.3048, "feet_m": 30.48, "cm_inches": 100 / 2.54, "inches_cm": 254.0,
    "kg_lb": 100 / 0.45359237, "lb_kg": 45.359237, "g_oz": 100 / 28.349523125, "oz_g": 2834.9523125,
    "litres_us_gallons": 100 / 3.785411784, "us_gallons_litres": 378.5411784, "minutes_hours": 100 / 60, "hours_minutes": 6000.0,
    "hours_days": 100 / 24, "days_hours": 2400.0, "seconds_minutes": 100 / 60, "minutes_seconds": 6000.0,
    "radians_degrees": math.degrees(100), "degrees_radians": math.radians(100), "c_f": 212.0, "f_c": (100 - 32) * 5 / 9,
}  # fmt: skip


def test_every_change_of_units(case):
    nid = add_table(case, "measures", ["x"], [["100"], ["0"], ["-40"], [None], ["2.5"]], types={"x": "decimal"})
    assert set(ops_math.CONVERSIONS) == set(HUNDRED)
    for key, hundred in HUNDRED.items():
        got = new_column(case, nid, "math", col="x", fn="convert", units=key, name=f"as {key}")
        if key in ("c_f", "f_c"):
            want = [hundred, 32.0 if key == "c_f" else -160 / 9, -40.0, None, 36.5 if key == "c_f" else (2.5 - 32) * 5 / 9]
        else:
            want = [hundred, 0.0, -0.4 * hundred, None, hundred / 40]
        same(got, want)
    assert column(case, nid, "as km_miles")[0] == pytest.approx(62.137119, abs=1e-6)
    assert column(case, nid, "as kg_lb")[0] == pytest.approx(220.462262, abs=1e-6)
    assert column(case, nid, "as degrees_radians")[0] == pytest.approx(1.745329, abs=1e-6)


def test_units_there_and_back_and_what_the_list_says(case, awkward):
    add_step(case, awkward, "math", col="val", fn="convert", units="kg_lb")
    add_step(case, awkward, "math", col="val_lb", fn="convert", units="lb_kg", name="back")
    same(column(case, awkward, "back"), VAL)
    assert new_column(case, awkward, "math", col="qty", fn="convert") == each(QTY, lambda x: pytest.approx(x / 1.609344))  # km to miles first
    assert names(case, awkward)[2:7] == ["val", "val_lb", "back", "qty", "qty_miles"]
    offered = {o["value"]: o["label"] for f in catalog.step("math")["fields"] if f["name"] == "units" for o in f["options"]}
    assert set(offered) == set(HUNDRED) and offered["km_miles"] == "km to miles" and offered["c_f"] == "°C to °F" and offered["us_gallons_litres"] == "US gallons to litres"
    assert steps.describe({"op": "math", "params": {"col": "val", "fn": "convert", "units": "c_f"}}) == "Convert val from °C to °F"
    assert steps.describe({"op": "math", "params": {"col": "val", "fn": "convert"}}) == "Convert val from km to miles"


# ---------------------------------------------------------------- C3: random numbers


def draw(rid: str, seed: int, salt: str = "") -> int:
    """52 bits that depend only on the row's identity and the seed."""
    return int(hashlib.md5(f"{rid}:{seed}{salt}".encode()).hexdigest()[:13], 16)


def test_a_random_number_from_0_to_1_is_the_same_for_a_row_every_time(case, awkward):
    ids = rids(case, awkward)
    got = new_column(case, awkward, "random")
    same(got, [draw(rid, 1) / 2**52 for rid in ids])
    assert all(0 <= value < 1 for value in got) and len(set(got)) == 10
    other = new_column(case, awkward, "random", seed=7)
    same(other, [draw(rid, 7) / 2**52 for rid in ids])
    assert names(case, awkward)[-2:] == ["random", "random_2"] and set(other).isdisjoint(got)
    add_step(case, awkward, "sort", by=[{"col": "val", "dir": "desc"}])
    add_step(case, awkward, "filter", where={"col": "grp", "op": "=", "value": "A"})
    add_step(case, awkward, "random", name="again")
    kept = dict(zip(ids, got))
    assert column(case, awkward, "again") == column(case, awkward, "random") == [kept[rid] for rid in rids(case, awkward)]


@pytest.mark.parametrize("low, high, seed", [(1, 6, 1), (0, 1, 3), (-5, 5, 9), (7, 7, 2), (1, 1000000, 4)])
def test_a_random_whole_number(case, awkward, low, high, seed):
    got = new_column(case, awkward, "random", how="whole", low=low, high=high, seed=seed)
    assert got == [low + math.floor(draw(rid, seed) / 2**52 * (high - low + 1)) for rid in rids(case, awkward)]
    assert all(type(value) is int and low <= value <= high for value in got)


@pytest.mark.parametrize("mean, spread, seed", [(0, 1, 1), (100, 15, 2), (-3.5, 0.25, 8), (5, 0, 1)])
def test_a_random_number_along_a_bell_curve(case, awkward, mean, spread, seed):
    def bell(rid: str) -> float:
        first, second = (draw(rid, seed, ":a") + 1) / 2**52, draw(rid, seed, ":b") / 2**52
        return mean + spread * math.sqrt(-2 * math.log(first)) * math.cos(2 * math.pi * second)

    same(new_column(case, awkward, "random", how="bell", mean=mean, spread=spread, seed=seed), [bell(rid) for rid in rids(case, awkward)])


def test_random_numbers_are_spread_the_way_they_should_be(case):
    nid = add_table(case, "many", ["n"], [[str(n)] for n in range(4000)], types={"n": "int"})
    flat = new_column(case, nid, "random", seed=11)
    assert statistics.mean(flat) == pytest.approx(0.5, abs=0.02) and statistics.pstdev(flat) == pytest.approx(math.sqrt(1 / 12), abs=0.01)
    assert [sum(1 for v in flat if k / 10 <= v < (k + 1) / 10) for k in range(10)] == pytest.approx([400] * 10, abs=70)
    dice = new_column(case, nid, "random", how="whole", low=1, high=6, seed=11)
    assert [dice.count(face) for face in range(1, 7)] == pytest.approx([4000 / 6] * 6, abs=90) and set(dice) == {1, 2, 3, 4, 5, 6}
    bell = new_column(case, nid, "random", how="bell", mean=100, spread=15, seed=11)
    assert statistics.mean(bell) == pytest.approx(100, abs=1) and statistics.pstdev(bell) == pytest.approx(15, abs=0.7)
    within_one = sum(1 for v in bell if 85 <= v <= 115) / len(bell)
    assert within_one == pytest.approx(0.6827, abs=0.03)
    assert abs(statistics.correlation(flat, bell)) < 0.05  # the kinds do not follow each other


def test_random_sentences_and_refusals(case, awkward):
    said = steps.describe
    assert said({"op": "random", "params": {}}) == "Random uniform 0 to 1"
    assert said({"op": "random", "params": {"how": "whole", "low": 1, "high": 6, "name": "dice"}}) == "Random integer 1 to 6 as dice"
    assert said({"op": "random", "params": {"how": "bell", "mean": 100, "spread": 15}}) == "Random normal, mean 100, std dev 15"
    for params, message in [
        ({"how": "whole", "low": 6, "high": 1}, "The highest number is below the lowest."),
        ({"how": "whole", "low": 1.5, "high": 6}, None),
        ({"how": "bell", "spread": -1}, "The spread cannot be below 0."),
        ({"seed": -1}, None),
        ({"seed": "x"}, None),
        ({"how": "dice"}, None),
    ]:
        with pytest.raises(UserError) as refused:
            add_step(case, awkward, "random", **params)
        assert message is None or refused.value.message == message


# ---------------------------------------------------------------- C1: if / else


def where(col: str, op: str, value=None) -> dict:
    return {"col": col, "op": op, "value": value} if value is not None else {"col": col, "op": op}


def first_that_holds(tests: list, otherwise) -> list:
    """`tests` are (holds(row), result(row)) pairs; the first that holds gives the row its value."""
    return [next((result(row) for holds, result in tests if holds(row)), otherwise(row)) for row in DATA]


def test_any_number_of_conditions(case, awkward):
    steps_of_seven = [(limit, f"under {limit}") for limit in (-2, 0, 1, 4, 5, 7, 10)]
    cases = [{"where": where("val", "<", limit), "then": label} for limit, label in steps_of_seven]
    got = new_column(case, awkward, "if_else", name="band", cases=cases, otherwise="10 or more")
    want = first_that_holds(
        [(lambda row, limit=limit: row["val"] is not None and row["val"] < limit, lambda row, label=label: label) for limit, label in steps_of_seven],
        lambda row: "10 or more",
    )
    assert got == want and got[1] == "10 or more" and len(set(got)) == 7  # a blank is under nothing


def test_a_result_can_be_a_column(case, awkward):
    cases = [{"where": where("val", ">", 5), "then": {"col": "qty"}}, {"where": where("val", "is_blank"), "then": -1}]
    got = new_column(case, awkward, "if_else", name="pick", cases=cases, otherwise={"col": "id"})
    want = first_that_holds(
        [(lambda row: row["val"] is not None and row["val"] > 5, lambda row: None if row["qty"] is None else str(row["qty"])),
         (lambda row: row["val"] is None, lambda row: "-1")],
        lambda row: row["id"],
    )  # fmt: skip
    assert got == want  # numbers and text in one column: all text

    numbers = new_column(case, awkward, "if_else", name="n", cases=[{"where": where("val", ">", 5), "then": {"col": "qty"}}], otherwise=0)
    assert numbers == [3, 0, 0, 3, 1, 0, 0, 0, 0, 0] and all(type(value) is int for value in numbers)
    mixed = new_column(case, awkward, "if_else", name="m", cases=[{"where": where("val", ">", 5), "then": {"col": "qty"}}], otherwise={"col": "val"})
    same(mixed, [3.0, None, 5.0, 3.0, 1.0, -2.5, 4.0, 0.0, 1.0, 5.0])
    halves = new_column(case, awkward, "if_else", name="h", cases=[{"where": where("qty", ">", 4), "then": "0.5"}], otherwise={"col": "qty"})
    same(halves, [3.0, 0.5, None, 3.0, 1.0, 0.5, 2.0, 0.0, 1.0, 0.5])


def test_dates_and_yes_no_stay_what_they_are(case, awkward):
    late = [{"where": {"sql": "due < day"}, "then": {"col": "day"}}]
    got = new_column(case, awkward, "if_else", name="deadline", cases=late, otherwise={"col": "due"})
    assert got == [row["day"] if row["day"] and row["due"] and row["due"] < row["day"] else row["due"] for row in DATA]
    typed = new_column(case, awkward, "if_else", name="start", cases=[{"where": where("day", "is_blank"), "then": "2026-01-01"}], otherwise={"col": "day"})
    assert typed == [row["day"] or date(2026, 1, 1) for row in DATA]
    kinds = {c["name"]: c["family"] for c in status(case, awkward)["columns"]}
    assert kinds["deadline"] == kinds["start"] == "date"
    words = new_column(case, awkward, "if_else", name="w", cases=[{"where": where("day", "is_blank"), "then": "no date"}], otherwise={"col": "day"})
    assert words == [row["day"].isoformat() if row["day"] else "no date" for row in DATA]

    add_step(case, awkward, "text_flag", col="txt", find="-", name="dashed")
    flag = new_column(case, awkward, "if_else", name="f", cases=[{"where": where("val", ">", 5), "then": "yes"}], otherwise={"col": "dashed"})
    assert flag == [True if row["val"] is not None and row["val"] > 5 else "-" in (row["txt"] or "") for row in DATA]


def test_a_result_can_be_a_formula(case, awkward):
    cases = [{"where": where("qty", ">=", 5), "then": {"expr": "qty * val"}}, {"where": where("qty", "<", 2), "then": {"expr": "-qty"}}]
    got = new_column(case, awkward, "if_else", name="worked", cases=cases, otherwise=0)
    want = first_that_holds(
        [(lambda row: row["qty"] is not None and row["qty"] >= 5, lambda row: None if row["val"] is None else row["qty"] * row["val"]),
         (lambda row: row["qty"] is not None and row["qty"] < 2, lambda row: float(-row["qty"]))],
        lambda row: 0.0,
    )  # fmt: skip
    same(got, want)
    text = new_column(case, awkward, "if_else", name="tag", cases=[{"where": where("grp", "=", "A"), "then": {"expr": "upper(id) || '!'"}}], otherwise={"expr": "lower(grp)"})
    written = [cells[1] for cells in ROWS]  # the group as the file has it: no cell in one row, an empty cell in another
    assert text == [f"{row['id'].upper()}!" if group == "A" else group if group is None else group.lower() for row, group in zip(DATA, written)]
    assert text[4] is None and text[8] == ""  # the two ways the group is blank stay as they are
    labelled = new_column(case, awkward, "if_else", name="lab", cases=[{"where": where("qty", ">", 4), "then": "many"}], otherwise={"expr": "qty + 1"})
    assert labelled == [None if q is None else "many" if q > 4 else str(q + 1) for q in QTY]  # a word and a formula: text


def test_a_recipe_saved_before_there_was_a_list_still_reads_the_same(case, awkward):
    big, blank = where("val", ">=", 10), where("val", "is_blank")
    old = {"name": "size", "where1": big, "then1": "big", "where2": blank, "then2": "none", "where3": where("val", "<", 0), "then3": "minus", "otherwise": "small"}
    new = {"name": "size2", "cases": [{"where": big, "then": "big"}, {"where": blank, "then": "none"}, {"where": where("val", "<", 0), "then": "minus"}], "otherwise": "small"}
    add_step(case, awkward, "if_else", **old)
    add_step(case, awkward, "if_else", **new)
    want = ["big", "none", "small", "big", "small", "minus", "small", "small", "small", "small"]
    assert column(case, awkward, "size") == column(case, awkward, "size2") == want
    numbers = new_column(case, awkward, "if_else", name="score", where1=where("qty", ">", 4), then1="2", otherwise=1)
    assert numbers == [1, 2, 1, 1, 1, 2, 1, 1, 1, 2] and all(type(value) is int for value in numbers)
    assert steps.describe({"op": "if_else", "params": old}) == 'Case when (3 conditions) else "small" as size'
    assert steps.describe({"op": "if_else", "params": new}) == 'Case when (3 conditions) else "small" as size2'
    listed_wins = new_column(case, awkward, "if_else", name="both", cases=[{"where": blank, "then": "listed"}], where1=big, then1="old")
    assert listed_wins == [None, "listed"] + [None] * 8


def test_if_else_sentences(case, awkward):
    said = steps.describe
    one = {"name": "size", "cases": [{"where": where("val", ">", 5), "then": "big"}], "otherwise": {"col": "grp"}}
    assert said({"op": "if_else", "params": one}) == 'Case when val > 5 then "big" else grp as size'
    formula = {"name": "size", "cases": [{"where": where("val", ">", 5), "then": {"expr": "qty * 2"}}]}
    assert said({"op": "if_else", "params": formula}) == "Case when val > 5 then qty * 2 as size"
    number = {"name": "size", "cases": [{"where": where("val", ">", 5), "then": 1}], "otherwise": 0}
    assert said({"op": "if_else", "params": number}) == "Case when val > 5 then 1 else 0 as size"


def test_what_if_else_refuses(case, awkward):
    big = where("val", ">", 5)
    for params, message in [
        ({"name": "x", "cases": []}, "Add the first condition."),
        ({"name": "x"}, "Add the first condition."),
        ({"name": "x", "cases": [{"where": big}]}, "Type the value for the first condition."),
        ({"name": "x", "cases": [{"where": big, "then": "  "}]}, "Type the value for the first condition."),
        ({"cases": [{"where": big, "then": 1}]}, "Give the column a name."),
        ({"name": "x", "cases": [{"where": big, "then": {"col": "nowhere"}}]}, None),
        ({"name": "x", "cases": [{"where": big, "then": {"col": "qty", "expr": "1"}}]}, "A result is a value, a column or a formula."),
        ({"name": "x", "cases": [{"where": big, "then": ["a"]}]}, "A result is a value, a column or a formula."),
        ({"name": "x", "cases": [{"where": big, "then": {"expr": "1; drop table x"}}]}, None),
        ({"name": "x", "cases": [{"where": big, "then": {"expr": ""}}]}, None),
        ({"name": "x", "cases": [{"where": big, "then": 1}], "otherwise": {"col": "nowhere"}}, None),
        ({"name": "x", "cases": "all of them"}, "The conditions cannot be read."),
        ({"name": "x", "cases": [{"where": big, "then": 1}] * 51}, "A Case when step takes at most 50 conditions (AUGER_CASE_WHEN_MAX)."),
    ]:
        with pytest.raises(UserError) as refused:
            add_step(case, awkward, "if_else", **params)
        assert message is None or refused.value.message == message, params
    add_step(case, awkward, "if_else", name="fifty", cases=[{"where": big, "then": 1}] * 50)
    assert names(case, awkward)[-1] == "fifty"


def test_renames_follow_into_the_conditions_and_typed_sql_is_listed(case, awkward):
    entry = catalog.step("if_else")
    params = {
        "name": "pick",
        "cases": [
            {"where": {"all": [where("val", ">", 5), {"sql": "qty > 1"}]}, "then": {"col": "qty"}},
            {"where": where("grp", "=", "A"), "then": {"expr": "val * 2"}},
            {"where": where("txt", "is_blank"), "then": "val"},
        ],
        "otherwise": {"col": "val"},
    }
    moved = catalog.moved(entry, params, [{"val": "value", "qty": "pieces", "grp": "team"}])
    assert moved == {
        "name": "pick",
        "cases": [
            {"where": {"all": [where("value", ">", 5), {"sql": "qty > 1"}]}, "then": {"col": "pieces"}},
            {"where": where("team", "=", "A"), "then": {"expr": "val * 2"}},
            {"where": where("txt", "is_blank"), "then": "val"},  # a typed word that happens to be a column's name stays
        ],
        "otherwise": {"col": "value"},
    }
    assert catalog.free_sql(entry, params) == ["qty > 1", "val * 2"]
    assert catalog.free_sql(entry, {"name": "x", "cases": [], "otherwise": {"expr": "1 + 1"}}) == ["1 + 1"]
    assert {f["name"]: f["kind"] for f in entry["fields"]} == {"name": "text", "cases": "cases", "otherwise": "result"}

    sid = add_step(case, awkward, "if_else", **{**params, "cases": [params["cases"][0], params["cases"][2]]})
    add_step_at_start = steps.add_step(case, awkward, "rename", {"map": {"val": "value", "qty": "pieces"}}, at=1)
    saved = steps.get_step(case.recipe["nodes"][awkward], sid)["params"]
    assert saved["cases"][0]["then"] == {"col": "pieces"} and saved["otherwise"] == {"col": "value"} and add_step_at_start
    assert saved["cases"][0]["where"]["all"][0]["col"] == "value"
