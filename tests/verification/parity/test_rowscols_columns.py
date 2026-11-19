"""Columns (gap list N1, M1-M3): tidy column names, a kind of column in place of a list of names,
several columns in one step, and a formula for several columns - each against plain Python."""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

import pytest

from app import catalog, engine, ops_text, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, column, names, table

HEADER = ["id", "cust", "amount", "price", "qty", "day", "due", "code"]
ROWS = [
    ["a1", "ann", "10.25", "2.675", "2", "2026-01-05", "2026-03-05", "7"],
    ["a2", "bob", "7.5", "1.005", "1", "2026-01-03", None, "42"],
    ["a3", "ann", None, "3.14159", "5", "2026-02-04", "2026-01-02", "123"],
    ["a4", "cy", "-3.35", None, "3", None, "2026-12-31", None],
    ["a5", "bob", "7.5", "-0.125", "8", "2026-11-30", "2026-01-01", "12345"],
    ["a6", "ann", "2.5", "9.995", None, "2026-01-01", "2026-01-01", ""],
    ["a7", "cy", "12", "0.5", "7", "2024-02-29", "2026-02-01", "0007"],
    ["a8", "ann", "10.25", None, "2", "2026-01-05", None, "7"],
]
TYPES = {"amount": "decimal", "price": "decimal", "qty": "int", "day": "date", "due": "date"}
TEXT = {name: [row[HEADER.index(name)] for row in ROWS] for name in HEADER}  # every column as typed
NUM = {name: [None if cell is None else float(cell) for cell in TEXT[name]] for name in ("amount", "price", "qty")}
DAY = {name: [None if cell is None else date.fromisoformat(cell) for cell in TEXT[name]] for name in ("day", "due")}


@pytest.fixture
def nid(case) -> str:
    return add_table(case, "sales", HEADER, ROWS, types=TYPES)


def said(case, nid) -> str:
    return steps.describe(case.recipe["nodes"][nid]["steps"][-1])


def close(got: list, want: list) -> None:
    assert len(got) == len(want), (got, want)
    for a, b in zip(got, want):
        assert (a is None) == (b is None), (got, want)
        if b is not None:
            assert float(a) == pytest.approx(float(b), rel=1e-9, abs=1e-9), (got, want)


def rounded(text: str | None, places: int) -> float | None:
    """Half away from zero, on the number as it is written."""
    return None if text is None else float(Decimal(text).quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP))


# ---------------------------------------------------------------- N1: tidy column names

MESSY = ["Order ID", "unitPrice", "Ship-Date (UTC)", "Total $", "already_ok", "État", "order_id"]
TIDY = {
    ("snake", True): ["order_id_2", "unit_price", "ship_date_utc", "total", "already_ok", "état", "order_id"],
    ("snake", False): ["order_id_2", "unit_price", "ship_date_(utc)", "total_$", "already_ok", "état", "order_id"],
    ("lower", False): ["order id", "unitprice", "ship-date (utc)", "total $", "already_ok", "état", "order_id"],
    ("upper", True): ["ORDER ID", "UNITPRICE", "SHIP DATE UTC", "TOTAL", "ALREADY_OK", "ÉTAT", "ORDER_ID"],
    ("upper", False): ["ORDER ID", "UNITPRICE", "SHIP-DATE (UTC)", "TOTAL $", "ALREADY_OK", "ÉTAT", "ORDER_ID"],
    ("title", True): ["Order Id", "Unit Price", "Ship Date Utc", "Total", "Already Ok", "État", "Order Id_2"],
    ("as_is", True): ["Order ID", "unitPrice", "Ship Date UTC", "Total", "already_ok", "État", "order_id"],
    ("as_is", False): MESSY,
}


@pytest.fixture
def messy(case) -> str:
    return add_table(case, "messy", MESSY, [[str(i) for i in range(len(MESSY))], [None] * len(MESSY)])


@pytest.mark.parametrize("style, symbols", list(TIDY))
def test_every_name_in_one_style(case, messy, style, symbols):
    want = TIDY[(style, symbols)]
    shown = engine.preview(case, messy, "tidy_names", {"style": style, "symbols": symbols})
    assert shown["ok"] and [found["name"] for found in shown["columns"]] == want
    if want == MESSY:
        with pytest.raises(UserError, match="already"):
            add_step(case, messy, "tidy_names", style=style, symbols=symbols)
        return
    add_step(case, messy, "tidy_names", style=style, symbols=symbols)
    assert names(case, messy) == want
    assert table(case, messy)[0] == tuple(str(i) for i in range(len(MESSY)))  # the cells stay where they were
    saved = case.recipe["nodes"][messy]["steps"][-1]
    assert saved["op"] == "rename" and saved["params"] == {"map": {old: new for old, new in zip(MESSY, want) if old != new}}


def test_only_the_picked_columns_and_the_default_style(case, messy):
    add_step(case, messy, "tidy_names", cols=["unitPrice", "Total $"])
    assert names(case, messy) == ["Order ID", "unit_price", "Ship-Date (UTC)", "total", "already_ok", "État", "order_id"]
    step = {"op": "tidy_names", "params": {"cols": ["unitPrice", "Total $"]}}
    assert steps.describe(step) == "Clean column names unitPrice, Total $: snake_case"
    assert steps.describe({"op": "tidy_names", "params": {"style": "upper"}}) == "Clean column names: upper case"
    with pytest.raises(UserError):
        add_step(case, messy, "tidy_names", style="camel")
    with pytest.raises(UserError):
        add_step(case, messy, "tidy_names", cols=["nowhere"])


def test_tidy_names_follow_through_like_a_rename(case, messy):
    add_step(case, messy, "sort", by=[{"col": "Ship-Date (UTC)", "dir": "desc"}])
    add_step(case, messy, "formula", name="double", expr='"unitPrice" || \'!\'')
    steps.add_step(case, messy, "tidy_names", {"style": "snake"}, at=0)
    listed = case.recipe["nodes"][messy]["steps"]
    assert [step["op"] for step in listed] == ["rename", "sort", "formula"]
    assert listed[1]["params"]["by"] == [{"col": "ship_date_utc", "dir": "desc"}]  # the later step follows the new name
    assert names(case, messy)[:3] == ["order_id_2", "unit_price", "ship_date_utc"]


def test_one_name_at_a_time():
    assert ops_text.tidy("ShipmentID", "snake", True) == "shipment_id" and ops_text.tidy("unit  price", "snake", True) == "unit_price"
    assert ops_text.tidy("% of total", "snake", True) == "of_total" and ops_text.tidy("$", "snake", True) == "$"  # nothing left: stays
    assert ops_text.tidy("net.sales-2024", "snake", False) == "net_sales_2024" and ops_text.tidy("a/b", "upper", True) == "A B"
    assert ops_text.tidy("ship_date", "title", True) == "Ship Date" and ops_text.tidy("  Wide   Gap ", "as_is", False) == "Wide Gap"


# ---------------------------------------------------------------- M1: a kind of column in place of names


def test_all_number_columns(case, nid):
    add_step(case, nid, "round", cols={"families": ["int", "decimal"]}, places=1)
    close(column(case, nid, "amount"), [rounded(cell, 1) for cell in TEXT["amount"]])
    close(column(case, nid, "price"), [rounded(cell, 1) for cell in TEXT["price"]])
    close(column(case, nid, "qty"), NUM["qty"])
    assert said(case, nid) == "Round all number columns to 1 decimal"
    assert case.recipe["nodes"][nid]["steps"][-1]["params"]["cols"] == {"families": ["int", "decimal"]}  # kept as it was asked
    steps.add_step(case, nid, "formula", {"name": "half", "expr": "price / 2"}, at=1)  # a number column that comes later is taken too
    close(column(case, nid, "half"), [None if cell is None else rounded(str(Decimal(cell) / 2), 1) for cell in TEXT["price"]])


def test_all_text_and_all_date_columns(case, nid):
    add_step(case, nid, "text", cols={"families": ["text"]}, fn="upper")
    assert column(case, nid, "cust") == [cell.upper() for cell in TEXT["cust"]] and column(case, nid, "id")[0] == "A1"
    assert said(case, nid) == "Upper case all text columns"
    add_step(case, nid, "keep_columns", cols={"families": ["date", "datetime"]})
    assert names(case, nid) == ["day", "due"] and said(case, nid) == "Select all date columns"
    add_step(case, nid, "date_part", cols={"families": ["date", "datetime"]}, part="year")
    assert names(case, nid) == ["day", "day_year", "due", "due_year"]
    assert column(case, nid, "due_year") == [None if day is None else day.year for day in DAY["due"]]


def test_a_kind_no_column_has_is_refused(case, nid):
    add_step(case, nid, "keep_columns", cols=["id", "cust"])
    for kinds in (["int", "decimal"], ["date"], [], "text", [3]):
        with pytest.raises(UserError):
            add_step(case, nid, "drop_columns", cols={"families": kinds})
    with pytest.raises(UserError, match="no number columns"):
        steps.validate("round", {"cols": {"families": ["int", "decimal"]}}, steps.StepCtx("x", engine.columns(case, nid), "sales"))
    renamed = catalog.moved(catalog.step("round"), {"cols": {"families": ["int"]}, "places": 1}, [{"qty": "Units"}])
    assert renamed == {"cols": {"families": ["int"]}, "places": 1}  # nothing to move: it names no column


# ---------------------------------------------------------------- M2: several columns in one step


@pytest.mark.parametrize("fn, places", [("round", 2), ("round", 0), ("floor", 1), ("ceil", 1), ("abs", 0)])
def test_round_several_columns(case, nid, fn, places):
    def want(text):
        if text is None:
            return None
        if fn == "abs":
            return abs(float(text))
        if fn == "round":
            return rounded(text, places)
        scaled = Decimal(text).scaleb(places)
        whole = scaled.to_integral_value("ROUND_FLOOR" if fn == "floor" else "ROUND_CEILING")
        return float(whole.scaleb(-places))

    add_step(case, nid, "round", cols=["amount", "price"], fn=fn, places=places)
    assert names(case, nid) == HEADER  # in place
    close(column(case, nid, "amount"), [want(cell) for cell in TEXT["amount"]])
    close(column(case, nid, "price"), [want(cell) for cell in TEXT["price"]])


def test_a_typed_name_ends_the_names_of_several_new_columns(case, nid):
    add_step(case, nid, "round", cols=["amount", "price"], places=1, name="r")
    assert names(case, nid) == ["id", "cust", "amount", "amount_r", "price", "price_r", "qty", "day", "due", "code"]
    close(column(case, nid, "amount"), NUM["amount"])
    close(column(case, nid, "price_r"), [rounded(cell, 1) for cell in TEXT["price"]])
    assert said(case, nid) == "Round amount, price to 1 decimal as r"
    add_step(case, nid, "clip", cols=["qty"], low=2, high=5, name="capped")  # one column: the name as typed
    assert names(case, nid)[6:8] == ["qty", "capped"]
    close(column(case, nid, "capped"), [None if n is None else min(max(n, 2), 5) for n in NUM["qty"]])


def test_cap_several_columns(case, nid):
    add_step(case, nid, "clip", cols=["amount", "price", "qty"], low=0, high=7.5)
    for name in ("amount", "price", "qty"):
        close(column(case, nid, name), [None if n is None else min(max(n, 0), 7.5) for n in NUM[name]])
    assert said(case, nid) == "Clip amount, price, qty to 0 .. 7.5"


def test_pad_and_length_of_several_columns(case, nid):
    add_step(case, nid, "text_length", cols=["id", "code", "qty"])
    assert names(case, nid) == ["id", "id_length", "cust", "amount", "price", "qty", "qty_length", "day", "due", "code", "code_length"]
    assert column(case, nid, "code_length") == [None if cell is None else len(cell) for cell in TEXT["code"]]
    assert column(case, nid, "qty_length") == [None if cell is None else len(cell) for cell in TEXT["qty"]]
    assert said(case, nid) == "Length of id, code, qty"
    add_step(case, nid, "pad", cols=["code", "id"], width=4, **{"with": "0"})
    blank = lambda cell: cell is None or not cell.strip()  # noqa: E731
    assert column(case, nid, "code") == [cell if blank(cell) else cell.rjust(4, "0") for cell in TEXT["code"]]
    assert column(case, nid, "id") == [cell.rjust(4, "0") for cell in TEXT["id"]]
    assert said(case, nid) == "Pad code, id to width 4"


def test_date_parts_of_several_columns(case, nid):
    add_step(case, nid, "date_part", cols=["day", "due"], part="month")
    assert names(case, nid) == ["id", "cust", "amount", "price", "qty", "day", "day_month", "due", "due_month", "code"]
    for name in ("day", "due"):
        assert column(case, nid, f"{name}_month") == [None if day is None else day.month for day in DAY[name]]
    add_step(case, nid, "date_part", cols=["day", "due"], part="month")  # names that are taken are numbered
    assert {"day_month_2", "due_month_2"} <= set(names(case, nid))
    add_step(case, nid, "date_part", cols=["day", "due"], part="year", name="y")
    assert column(case, nid, "day_y") == [None if day is None else day.year for day in DAY["day"]] and "due_y" in names(case, nid)


def groups(by: str | None) -> list[list[int]]:
    found: dict = {}
    for position in range(len(ROWS)):
        found.setdefault(TEXT[by][position] if by else None, []).append(position)
    return list(found.values())


@pytest.mark.parametrize("by", [None, "cust"])
@pytest.mark.parametrize("mode", ["avg", "median", "common", "down", "up", "value"])
def test_fill_several_columns(case, nid, mode, by):
    def filled(values: list) -> list:
        out = list(values)
        for members in groups(None if mode == "value" else by):
            there = [values[i] for i in members if values[i] is not None]
            for at, i in enumerate(members):
                if values[i] is not None:
                    continue
                if mode == "value":
                    out[i] = 0
                elif mode == "avg":
                    out[i] = sum(there) / len(there) if there else None
                elif mode == "median":
                    ordered = sorted(there)
                    middle = len(ordered) // 2
                    out[i] = None if not ordered else ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2
                elif mode == "common":
                    tally = Counter(there)
                    out[i] = min(value for value in tally if tally[value] == max(tally.values())) if tally else None
                else:
                    near = [values[j] for j in (members[:at][::-1] if mode == "down" else members[at + 1 :]) if values[j] is not None]
                    out[i] = near[0] if near else None
        return out

    params = {"cols": ["amount", "price", "qty"], "mode": mode, **({"by": [by]} if by else {}), **({"value": "0"} if mode == "value" else {})}
    if mode in ("avg", "median"):
        params["cols"] = ["amount", "price"]  # the average of whole numbers is not a whole number
    add_step(case, nid, "fill", **params)
    for name in params["cols"]:
        close(column(case, nid, name), filled(NUM[name]))
    assert names(case, nid) == HEADER
    assert said(case, nid).startswith(f"Fill nulls in {', '.join(params['cols'])}")


def test_the_most_common_text_of_two_columns_at_once(case, nid):
    add_step(case, nid, "fill", cols=["code", "due"], mode="common")
    assert column(case, nid, "code") == [cell if cell else "7" for cell in TEXT["code"]]
    assert column(case, nid, "due") == [day or date(2026, 1, 1) for day in DAY["due"]]
    shown = engine.preview(case, nid, "fill", {"cols": ["amount", "price"], "mode": "common", "by": ["cust"]})
    assert shown["ok"] and shown["changed"] == 3  # a3's amount, a4's and a8's price


SINGLE = [
    ("round", {"col": "price", "places": 2}, {"cols": ["price"], "places": 2}),
    ("clip", {"col": "qty", "high": 4}, {"cols": ["qty"], "high": 4}),
    ("pad", {"col": "code", "width": 6}, {"cols": ["code"], "width": 6}),
    ("fill", {"col": "amount", "mode": "avg", "by": ["cust"]}, {"cols": ["amount"], "mode": "avg", "by": ["cust"]}),
    ("date_part", {"col": "day", "part": "week", "name": "wk"}, {"cols": ["day"], "part": "week", "name": "wk"}),
    ("text_length", {"col": "cust"}, {"cols": ["cust"]}),
]


@pytest.mark.parametrize("op, old, new", SINGLE, ids=[op for op, _, _ in SINGLE])
def test_a_step_saved_with_one_column_reads_the_same(case, nid, op, old, new):
    sid = add_step(case, nid, op, **old)
    before, said_before = table(case, nid), said(case, nid)
    steps.update_step(case, nid, sid, params=new)
    assert table(case, nid) == before and said(case, nid) == said_before
    moved = catalog.moved(catalog.step(op), old, [{old["col"]: "Renamed"}])
    assert moved["col"] == "Renamed"  # the older form still follows a rename


# ---------------------------------------------------------------- M3: formulas for several columns


def test_several_new_columns_in_one_step(case, nid):
    more = [{"name": "p1", "expr": "price + 1"}, {"name": "amount", "expr": "amount * 10"}, {"name": "none", "expr": "NULL"}]
    add_step(case, nid, "formula", name="twice", expr="amount * 2", after="id", more=more)
    assert names(case, nid) == ["id", "twice", "p1", "none", "cust", "amount", "price", "qty", "day", "due", "code"]
    close(column(case, nid, "twice"), [None if n is None else n * 2 for n in NUM["amount"]])  # from the row as it was
    close(column(case, nid, "amount"), [None if n is None else n * 10 for n in NUM["amount"]])
    close(column(case, nid, "p1"), [None if n is None else n + 1 for n in NUM["price"]])
    assert column(case, nid, "none") == [None] * len(ROWS)
    assert said(case, nid) == "Computed columns: twice = amount * 2, p1 = price + 1, amount = amount * 10 and 1 more"
    assert catalog.free_sql(catalog.step("formula"), case.recipe["nodes"][nid]["steps"][-1]["params"]) == [
        "amount * 2", "price + 1", "amount * 10", "NULL",
    ]  # fmt: skip
    for bad in ([{"name": "x"}], [{"expr": "1"}], ["x"], [{"name": "twice", "expr": "1"}], "x"):
        with pytest.raises(UserError):
            add_step(case, nid, "formula", name="twice", expr="1", more=bad)


def test_one_formula_for_each_of_several_columns(case, nid):
    add_step(case, nid, "formula", to="each", cols=["amount", "price"], expr="value * 2")
    assert names(case, nid) == HEADER
    for name in ("amount", "price"):
        close(column(case, nid, name), [None if n is None else n * 2 for n in NUM[name]])
    assert said(case, nid) == "Computed columns: value * 2 for amount, price"
    add_step(case, nid, "formula", to="each", cols=["amount", "qty"], expr="coalesce(VALUE, 0) + coalesce(value, 0)", suffix="_sum")
    assert names(case, nid) == ["id", "cust", "amount", "amount_sum", "price", "qty", "qty_sum", "day", "due", "code"]
    close(column(case, nid, "amount_sum"), [0 if n is None else n * 4 for n in NUM["amount"]])
    close(column(case, nid, "qty_sum"), [0 if n is None else n * 2 for n in NUM["qty"]])


def test_the_word_value_is_left_alone_inside_quotes(case, nid):
    add_step(case, nid, "formula", name="value", expr="qty")  # a column that is itself called value
    expr = """upper(value) || '-value''s-' || "id" || CAST("value" AS VARCHAR)"""
    add_step(case, nid, "formula", to="each", cols=["cust", "id"], expr=expr, suffix=" 2")
    want = lambda name: [  # noqa: E731
        None if TEXT["qty"][i] is None else f"{TEXT[name][i].upper()}-value's-{TEXT['id'][i]}{TEXT['qty'][i]}" for i in range(len(ROWS))
    ]
    assert column(case, nid, "cust 2") == want("cust") and column(case, nid, "id 2") == want("id")
    assert steps._for_column("value + x.value + value(1) + myvalue + 'value' + \"value\" + VALUE", 'a"b') == (
        '"a""b" + x.value + value(1) + myvalue + \'value\' + "value" + "a""b"'
    )


def test_each_over_a_kind_and_over_every_column(case, nid):
    add_step(case, nid, "formula", to="each", cols={"families": ["int", "decimal"]}, expr="value IS NULL", suffix="?")
    assert [name for name in names(case, nid) if name.endswith("?")] == ["amount?", "price?", "qty?"]
    assert column(case, nid, "price?") == [cell is None for cell in TEXT["price"]]
    assert said(case, nid) == "Computed columns: value IS NULL for all number columns"
    add_step(case, nid, "keep_columns", cols=["id", "qty", "day"])
    add_step(case, nid, "formula", to="each", expr="CAST(value AS VARCHAR)")
    assert table(case, nid) == [(TEXT["id"][i], TEXT["qty"][i], TEXT["day"][i]) for i in range(len(ROWS))]
    assert said(case, nid) == "Computed columns: CAST(value AS VARCHAR) for all columns"
    for bad in ({"expr": ""}, {"expr": "value +"}, {"expr": "1", "cols": ["nowhere"]}, {"expr": "1", "suffix": 3}, {"expr": "1", "cols": []}):
        with pytest.raises(UserError):
            add_step(case, nid, "formula", to="each", **bad)


def test_a_formula_saved_before_reads_the_same_and_names_follow(case, nid):
    add_step(case, nid, "formula", name="double", expr="qty * 2", after="qty")
    assert names(case, nid)[4:6] == ["qty", "double"] and said(case, nid) == "Computed column: double = qty * 2"
    step = catalog.step("formula")
    before = {"name": "x", "expr": "1", "more": [{"name": "amount", "expr": "amount + 1"}, {"name": "new", "expr": "2"}], "cols": ["amount"]}
    assert catalog.moved(step, before, [{"amount": "Total"}]) == {
        "name": "x", "expr": "1", "more": [{"name": "Total", "expr": "amount + 1"}, {"name": "new", "expr": "2"}], "cols": ["Total"],
    }  # fmt: skip


# ---------------------------------------------------------------- the forms: a field is needed exactly while it shows

FORMS = {
    "split": {"col": "code", "into": ["a", "b"]},
    "formula": {"expr": "1"},
    "extract": {"col": "code"},
    "similar": {"col": "cust"},
    "dedupe": {},
    "make_id": {},
}
FILLED = {
    "by": ",", "pattern": "[0-9]", "width": 2, "name": "made", "find": "2", "n": 2, "start": 2, "to": "id", "text": "ann",
    "cols": ["id"], "suffix": "_2", "after": "id", "more": [{"name": "m", "expr": "2"}], "end": "3", "length": 1, "group": 0, "sep": "/",
    "order": [{"col": "qty", "dir": "asc"}],
}  # fmt: skip


@pytest.mark.parametrize("op", list(FORMS))
def test_a_field_with_a_condition_is_needed_exactly_while_it_shows(case, nid, op):
    entry = catalog.step(op)
    conditional = [field for field in entry["fields"] if "when" in field]
    assert conditional
    for field in conditional:
        (switch, shown), = field["when"].items()
        choices = [option["value"] for option in next(f for f in entry["fields"] if f["name"] == switch)["options"]]
        for choice in choices:
            in_use = choice in (shown if isinstance(shown, list) else [shown])
            form = {**FORMS[op], switch: choice}
            for other in conditional:  # what a form sends: the fields in use, filled in
                (key, values), = other["when"].items()
                if form.get(key) in (values if isinstance(values, list) else [values]) and other["name"] != field["name"]:
                    form[other["name"]] = FILLED[other["name"]]
            if "name" in FILLED and any(f["name"] == "name" and "when" not in f for f in entry["fields"]):
                form["name"] = "made"
            without = engine.preview(case, nid, op, form)
            needed = in_use and not field.get("optional") and "default" not in field
            assert without["ok"] == (not needed), (field["name"], choice, without.get("error"))
            if in_use:
                assert engine.preview(case, nid, op, {**form, field["name"]: FILLED[field["name"]]})["ok"], (field["name"], choice)


def test_the_new_options_are_in_the_catalog():
    def options(op: str, name: str) -> list[str]:
        return [option["value"] for option in next(f for f in catalog.step(op)["fields"] if f["name"] == name)["options"]]

    assert options("dedupe", "keep") == ["first", "last", "repeats", "singles"]
    assert [f["name"] for f in catalog.step("top_rows")["fields"]] == ["order", "n", "by"]
    assert options("replace", "mode") == ["exact", "contains", "chars", "regex"]
    assert options("text", "fn")[-3:] == ["sentence", "accents", "blank"] and options("split", "mode") == ["text", "pattern", "width"]
    assert options("extract", "part") == ["before", "after", "between", "first", "last", "from", "pattern", "all"]
    assert options("formula", "to") == ["one", "each"]
    for op in ("round", "clip", "pad", "fill", "date_part", "text_length", "encode", "number_text"):
        fields = {f["name"]: f for f in catalog.step(op)["fields"]}
        assert fields["cols"]["kind"] == "cols" and "col" not in fields and not fields["cols"].get("optional"), op
    found = {word: entry["op"] for entry in catalog.STEPS for word in entry["synonyms"]}
    for word, op in {
        "normalize column names": "tidy_names", "uppercase column names": "tidy_names", "keep duplicates": "dedupe", "drop duplicates": "dedupe",
        "top rows": "top_rows", "apply to multiple columns": "formula", "apply multiple expressions": "formula", "regexp_extract": "extract",
        "split string": "split", "url encode": "encode", "base64": "encode", "edit distance": "similar", "similarity score": "similar",
        "number as text": "number_text", "uuid": "make_id", "sha256": "make_id", "sentence case": "text", "unicode normalize": "text",
    }.items():  # fmt: skip
        assert found.get(word) == op, word
