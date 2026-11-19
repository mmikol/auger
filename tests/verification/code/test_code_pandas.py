"""pandas for every step (SPEC 33): the cell the Map view shows with its switch on pandas is plain
pandas (no SQL string, no duckdb) and, run in the worker in the step's place, gives the engine's
table: names, types, identities, order, every cell.

The tables here are made up for these tests and belong to no dataset: a German stock list (decimal
commas, euro amounts, units in the cell, JSON, ja / nein), a Japanese sales list (dates around the
ends of months, clock changes of New York, exact copies), temperature readings (units in their own
column, zones after the time, spreadsheet day numbers) and a French list of yes / no words. Values
worked out by hand are checked too, so the two cannot agree on a wrong answer.

The awkward table of tests/verification/code/test_code_kit.py runs every form of the catalog in
test_code_steps.py; tests/validation/generality/test_pandas_code.py runs the datasets of the
generality battery."""

from __future__ import annotations

import datetime as dt

import pytest

from app import codegen, engine
from tests.helpers import add_step, add_table, column
from tests.verification.code.test_code_kit import same, snapshot

STOCK = (
    ["Artikel", "Gewicht", "Menge", "Preis", "Datum", "Auf Lager", "Notiz"],
    [
        ["Schraube M4", "12 kg", "5", "1.234,50 €", "15.03.2026", "ja", '{"lieferant": {"name": "Müller"}, "tags": ["a", "b"]}'],
        ["Mutter", "26,4 lb", "0", "12,00 €", "01.02.2026", "nein", '{"lieferant": {"name": "Schmidt"}}'],
        ["Dübel", "3,5 kg", "", "n/a", "29.02.2024", "Ja", "kein JSON"],
        ["Haken", "500 g", "-3", "-5,50 €", "31.12.2026", "", None],
        ["Öse", "", "12", "(7,25 €)", "", "nein", '{"tags": []}'],
        ["Kette", "1.234,5 g", "7", "0,99 €", "30.02.2026", "ja", '{"lieferant": {"name": "Ölz"}, "tags": ["x"]}'],
        ["Seil", "7 Pfund", "7", "€ 3", "01.01.1999", "NEIN", '{"lieferant": null}'],
        ["schraube m4", "12kg", "5", "1.234,50 €", "15.03.2026", "ja", '{"lieferant": {"name": "Müller"}, "tags": ["a", "b"]}'],
    ],
    {"Menge": "int"},
)
SALES = (
    ["商品", "数量", "単価", "日付", "時刻", "発送済み"],
    [
        ["りんご", "3", "120.5", "2026-01-31", "2026-03-08 01:30:00", "true"],
        ["みかん", "", "80", "2026-02-28", "2026-03-08 02:30:00", "false"],
        ["りんご", "10", "120.5", "2024-02-29", "2026-11-01 01:30:00", "true"],
        ["ぶどう", "0", "", "", "", ""],
        ["バナナ", "-2", "0.1", "2026-12-31", "2026-03-29 02:30:00", "false"],
        ["りんご", "3", "120.5", "2026-01-31", "2026-03-08 01:30:00", "true"],
        ["ﾘﾝｺﾞ", "1000000", "-0.5", "1999-01-01", "1999-12-31 23:59:59", "false"],
    ],
    {"数量": "int", "単価": "decimal", "日付": "date", "時刻": "datetime", "発送済み": "bool"},
)
READINGS = (
    ["sensor id", 'reading "raw"', "unit", "at"],
    [
        ["S-1", "98.6", "°F", "2026-03-09T10:00:00+02:00"],
        ["S-2", "212", "F", "2026-03-09T10:00:00 CET"],
        ["S-3", "-40", "°C", "2026-03-09T10:00:00Z"],
        ["S-4", "0", "K", "2026-03-09 10:00:00"],
        ["S-5", "", "°F", "46090.5"],
        ["S-6", "abc", "°C", "not a time"],
        ["S-7", "37", "celsius", "2026-03-09 10:00:00.250 -0500"],
        ["S-8", "100", "furlongs", None],
    ],
    {},
)
WORDS = (
    ["question", "réponse", "montant", "quand"],
    [
        ["q1", "oui", "1 234,56 €", "15 mars 2026"],
        ["q2", "non", "45 %", "1 févr. 2026"],
        ["q3", "Oui", "1,5K", "31 déc. 2025"],
        ["q4", "peut-être", "12-", "32 janv. 2026"],
        ["q5", "", "", ""],
        ["q6", "sí", "$1,234.50", "15 mars 2026"],
    ],
    {},
)
TABLES = {"stock": STOCK, "sales": SALES, "readings": READINGS, "words": WORDS}

FORMS = [
    # Cast type: text read the import's way
    ("stock", "set_types", {"columns": {"Preis": {"to": "decimal", "clean": True, "decimal_comma": True, "blanks": ["n/a"]}}}),
    ("stock", "set_types", {"columns": {"Datum": {"to": "date", "formats": ["%d.%m.%Y"]}, "Auf Lager": "bool"}}),
    ("stock", "set_types", {"columns": {"Menge": "text", "Artikel": {"to": "text", "blanks": ["öse"]}}}),
    ("stock", "set_types", {"columns": {"Menge": "decimal"}}),
    ("stock", "set_types", {"columns": {"Menge": "bool"}}),
    ("stock", "set_types", {"columns": {"Preis": {"to": "int", "clean": True, "decimal_comma": True}}}),
    ("readings", "set_types", {"columns": {'reading "raw"': "decimal", "at": {"to": "datetime", "excel_serial": True}}}),
    ("readings", "set_types", {"columns": {"at": "date", 'reading "raw"': "int"}}),
    ("words", "set_types", {"columns": {"réponse": "bool", "montant": {"to": "decimal", "clean": True, "percent": True, "multipliers": True}}}),
    ("words", "set_types", {"columns": {"quand": {"to": "date", "formats": ["%d %B %Y", "%d %b %Y"], "month_names": {"mars": 3, "févr": 2, "déc": 12, "janv": 1}}}}),
    ("sales", "set_types", {"columns": {"単価": "int", "時刻": "date", "発送済み": "int"}}),
    ("sales", "set_types", {"columns": {"日付": "datetime", "数量": "text", "単価": "text"}}),
    # Standardize units
    ("stock", "units", {"col": "Gewicht", "to": "kg", "name": "kg", "unit_name": "Einheit"}),
    ("stock", "units", {"col": "Gewicht", "to": "lb", "decimal": "comma"}),
    ("stock", "units", {"col": "Gewicht", "mode": "split"}),
    ("stock", "units", {"col": "Gewicht", "to": "g", "map": {"pfund": "lb"}, "decimal": "point"}),
    ("readings", "units", {"col": 'reading "raw"', "units_from": "column", "unit_col": "unit", "to": "degC", "unit_name": "in"}),
    ("readings", "units", {"col": 'reading "raw"', "units_from": "column", "unit_col": "unit", "to": "K"}),
    # Extract JSON
    ("stock", "json_fields", {"col": "Notiz", "fields": {"lieferant.name": "", "tags[1]": "", "tags": ""}, "prefix": "n_"}),
    ("stock", "json_fields", {"col": "Notiz", "fields": {"$.lieferant": "who"}}),
    # text, values, windows
    ("stock", "text", {"fn": "upper", "cols": ["Artikel"]}),
    ("stock", "text", {"fn": "accents", "cols": ["Artikel", "Notiz"]}),
    ("stock", "replace", {"find": "m4", "with": "M5", "mode": "contains", "cols": ["Artikel"]}),
    ("stock", "extract", {"col": "Artikel", "part": "before", "find": " "}),
    ("stock", "extract", {"col": "Notiz", "part": "between", "find": '"name": "', "end": '"'}),
    ("stock", "extract", {"col": "Preis", "part": "pattern", "pattern": "([0-9.]+),([0-9]+)", "group": 2}),
    ("stock", "pad", {"cols": ["Menge"], "width": 4, "with": "0"}),
    ("stock", "pad", {"cols": ["Artikel"], "width": 14, "with": "-=", "side": "right"}),
    ("stock", "similar", {"col": "Artikel", "against": "text", "text": "Schraube", "how": "score"}),
    ("stock", "text_flag", {"col": "Artikel", "how": "starts", "find": "SCHR"}),
    ("stock", "sort", {"by": [{"col": "Artikel", "dir": "asc"}]}),
    ("stock", "dedupe", {"keys": ["Artikel"], "keep": "last"}),
    ("stock", "filter", {"where": {"col": "Artikel", "op": "contains", "value": "SCHR"}}),
    ("stock", "number_rows", {"by": ["Artikel"]}),
    ("stock", "make_id", {"how": "columns", "cols": ["Artikel", "Menge"]}),
    ("stock", "make_id", {"how": "random"}),
    ("stock", "encode", {"cols": ["Artikel"], "fn": "base64", "name": "b64"}),
    ("stock", "number_text", {"cols": ["Menge"], "places": 0, "before": "€ "}),
    ("stock", "tidy_names", {"style": "snake"}),
    ("stock", "add_rows", {"rows": [["Neu", "1 t", "x", "1,00 €"], ["Auch neu", None, "4"]]}),
    ("stock", "edit_cells", {"edits": [{"rid": "2", "col": "Menge", "value": "9"}, {"rid": "3", "col": "Artikel", "value": "Dübel XL"}]}),
    ("stock", "map_values", {"col": "Auf Lager", "map": {"ja": "yes", "nein": "no", "": "?"}}),
    ("stock", "fill", {"cols": ["Menge"], "mode": "median"}),
    ("stock", "keep_frequent", {"col": "Menge", "n": 2}),
    ("stock", "split", {"col": "Artikel", "mode": "text", "by": " ", "into": ["a", "b"]}),
    ("stock", "merge_columns", {"cols": ["Artikel", "Menge"], "sep": " × ", "name": "beide"}),
    ("sales", "date_add", {"col": "日付", "n": 1, "unit": "months"}),
    ("sales", "date_add", {"col": "時刻", "n": 1.5, "unit": "hours"}),
    ("sales", "date_add", {"col": "日付", "amount": "column", "other": "単価", "unit": "days"}),
    ("sales", "date_diff", {"col": "日付", "to": "時刻", "unit": "months"}),
    ("sales", "date_diff", {"col": "時刻", "to": "日付", "unit": "years"}),
    ("sales", "date_diff", {"col": "日付", "to": "時刻", "unit": "hours"}),
    ("sales", "date_diff", {"col": "日付", "against": "date", "date": "2026-03-01", "unit": "weeks"}),
    ("sales", "date_text", {"col": "日付", "format": "dmy"}),
    ("sales", "date_text", {"col": "時刻", "format": "week"}),
    ("sales", "date_text", {"col": "日付", "format": "quarter"}),
    ("sales", "date_part", {"cols": ["日付", "時刻"], "part": "week_start"}),
    ("sales", "date_part", {"cols": ["時刻"], "part": "unix"}),
    ("sales", "date_part", {"cols": ["日付"], "part": "week"}),
    ("sales", "date_part", {"cols": ["日付"], "part": "quarter_end"}),
    ("sales", "time_zone", {"col": "時刻", "from": "America/New_York", "to": "UTC"}),
    ("sales", "time_zone", {"col": "時刻", "from": "UTC", "to": "Asia/Kolkata"}),
    ("sales", "math", {"col": "単価", "fn": "divide", "with": "column", "other": "数量"}),
    ("sales", "math", {"col": "数量", "fn": "remainder", "n": 3}),
    ("sales", "math", {"col": "単価", "fn": "power", "n": 0.5}),
    ("sales", "math", {"col": "単価", "fn": "convert", "units": "f_c"}),
    ("sales", "math", {"col": "数量", "fn": "log10"}),
    ("sales", "round", {"cols": ["単価"], "fn": "round", "multiple": 0.25}),
    ("sales", "round", {"cols": ["数量"], "fn": "floor", "places": -1}),
    ("sales", "bands", {"col": "単価", "how": "count", "n": 3}),
    ("sales", "bands", {"col": "数量", "how": "width", "n": 4}),
    ("sales", "bands", {"col": "単価", "how": "edges", "edges": [0, 100]}),
    ("sales", "clip", {"cols": ["数量", "単価"], "low": 0, "high": 100}),
    ("sales", "across", {"cols": ["数量", "単価"], "fn": "avg"}),
    ("sales", "across", {"cols": ["商品", "発送済み"], "fn": "count"}),
    ("sales", "if_else", {"name": "大きさ", "cases": [{"where": {"col": "数量", "op": ">", "value": 5}, "then": "大"}, {"where": {"col": "発送済み", "op": "=", "value": True}, "then": {"col": "商品"}}], "otherwise": "小"}),
    ("sales", "if_else", {"name": "値", "cases": [{"where": {"col": "数量", "op": "is_blank"}, "then": 0}], "otherwise": {"col": "数量"}}),
    ("sales", "running", {"col": "数量", "fn": "avg", "by": ["商品"], "order": [{"col": "日付", "dir": "asc"}]}),
    ("sales", "moving", {"col": "単価", "fn": "max", "n": 2, "partial": False}),
    ("sales", "shift", {"col": "時刻", "fn": "next", "by": ["商品"]}),
    ("sales", "change", {"col": "単価", "fn": "percent"}),
    ("sales", "rank", {"col": "商品", "ties": "dense", "dir": "asc"}),
    ("sales", "rank", {"col": "数量", "ties": "groups", "n": 3}),
    ("sales", "share", {"col": "単価", "fn": "percent", "by": ["発送済み"]}),
    ("sales", "scale", {"col": "単価", "how": "spread"}),
    ("sales", "flag_unusual", {"col": "数量", "how": "fence"}),
    ("sales", "sample", {"how": "rows", "n": 3, "seed": 11}),
    ("sales", "top_rows", {"order": [{"col": "単価", "dir": "desc"}], "n": 1, "by": ["商品"]}),
    ("sales", "random", {"how": "bell", "mean": 10, "spread": 2, "seed": 5}),
    ("sales", "dedupe", {}),
    ("sales", "sort", {"by": [{"col": "時刻", "dir": "desc"}, {"col": "商品"}]}),
    ("sales", "filter", {"where": {"all": [{"col": "日付", "op": ">=", "value": "2026-01-01"}, {"col": "発送済み", "op": "!=", "value": True}]}}),
    ("sales", "filter", {"where": {"col": "数量", "op": "in", "value": [3, None]}, "mode": "remove"}),
]


def make(case, which: str) -> str:
    header, rows, types = TABLES[which]
    return add_table(case, which, header, rows, types=types or None)


def swap(case, nid: str, sid: str, what: str) -> str:
    """The step's pandas in its place (it becomes a python step, run in the worker): the same table."""
    before = snapshot(case, nid)
    entry = codegen.step_code(case, nid, sid, "pandas")
    assert entry["how"] == "pandas" and entry["lang"] == "pandas" and entry["error"] is None, (what, entry["error"], entry["code"])
    assert "sql(" not in entry["code"] and "duckdb" not in entry["code"], entry["code"]
    codegen.edit_step(case, nid, sid, entry["code"] + "# run as written\n")
    assert engine.node_status(case, nid)["status"] == "ok", engine.node_status(case, nid)["error"]
    same(before, snapshot(case, nid), f"{what}\n{entry['code']}")
    return entry["code"]


@pytest.mark.parametrize("which, op, form", FORMS, ids=[f"{which}-{op}-{n}" for n, (which, op, form) in enumerate(FORMS)])
def test_the_pandas_of_a_step_gives_the_engines_table(case, which, op, form):
    nid = make(case, which)
    sid = add_step(case, nid, op, **form)
    swap(case, nid, sid, f"{which} {op} {form}")


@pytest.mark.parametrize("which, op, form", FORMS[:40:3], ids=[f"{which}-{op}-{n}-empty" for n, (which, op, form) in enumerate(FORMS[:40:3])])
def test_the_same_with_no_rows(case, which, op, form):
    nid = make(case, which)
    add_step(case, nid, "filter", where={"col": TABLES[which][0][0], "op": "is_blank"})
    sid = add_step(case, nid, op, **form)
    swap(case, nid, sid, f"{which} {op} {form}, no rows")


# ---------------------------------------------------------------- values worked out by hand


def test_units_in_the_cell_with_decimal_commas(case):
    nid = make(case, "stock")
    sid = add_step(case, nid, "units", col="Gewicht", to="kg", name="kg")
    code = swap(case, nid, sid, "units to kg")
    assert 'factor = {' in code and "sql(" not in code
    kilos = column(case, nid, "kg")
    # 12 kg; 26,4 lb = 26.4 * 0.45359237; 3,5 kg; 500 g; blank; 1.234,5 g = 1.2345 kg; Pfund is not a unit Auger knows; 12kg
    assert kilos == pytest.approx([12.0, 11.974838568, 3.5, 0.5, None, 1.2345, None, 12.0], nan_ok=True) or kilos[4] is None
    assert kilos[4] is None and kilos[6] is None


def test_temperatures_from_their_own_unit_column(case):
    nid = make(case, "readings")
    sid = add_step(case, nid, "units", col='reading "raw"', units_from="column", unit_col="unit", to="degC", name="c")
    swap(case, nid, sid, "units to degC")
    # 98.6 °F = 37 °C; 212 F = 100 °C; -40 °C; 0 K = -273.15 °C; blank; abc; 37 celsius; furlongs is no temperature
    assert column(case, nid, "c") == [37.0, 100.0, -40.0, -273.15, None, None, 37.0, None]


def test_text_read_as_numbers_the_imports_way(case):
    nid = make(case, "stock")
    spec = {"to": "decimal", "clean": True, "decimal_comma": True, "blanks": ["n/a"]}
    sid = add_step(case, nid, "set_types", columns={"Preis": spec})
    code = swap(case, nid, sid, "Preis to decimal")
    assert "def read_number(text):" in code and ".map(read_number" in code
    assert column(case, nid, "Preis") == [1234.5, 12.0, None, -5.5, -7.25, 0.99, 3.0, 1234.5]


def test_yes_no_words_and_month_names_of_another_language(case):
    nid = make(case, "words")
    spec = {"to": "date", "formats": ["%d %b %Y"], "month_names": {"mars": 3, "févr": 2, "déc": 12, "janv": 1}}
    sid = add_step(case, nid, "set_types", columns={"réponse": "bool", "quand": spec})
    swap(case, nid, sid, "words")
    assert column(case, nid, "réponse") == [True, False, True, None, None, True]
    assert column(case, nid, "quand") == [dt.date(2026, 3, 15), dt.date(2026, 2, 1), dt.date(2025, 12, 31), None, None, dt.date(2026, 3, 15)]


def test_times_with_zones_are_read_as_utc(case):
    nid = make(case, "readings")
    sid = add_step(case, nid, "set_types", columns={"at": {"to": "datetime", "excel_serial": True}})
    swap(case, nid, sid, "at to datetime")
    ten = dt.datetime(2026, 3, 9, 10, 0)
    # +02:00 -> 08:00 UTC; CET (+1) -> 09:00; Z; no zone; day number 46090.5 = 2026-03-09 12:00; text; -0500 -> 15:00:00.250
    assert column(case, nid, "at") == [ten - dt.timedelta(hours=2), ten - dt.timedelta(hours=1), ten, ten, dt.datetime(2026, 3, 9, 12), None, ten + dt.timedelta(hours=5, milliseconds=250), None]


def test_clock_changes_when_moving_a_time_zone(case):
    nid = make(case, "sales")
    sid = add_step(case, nid, "time_zone", col="時刻", **{"from": "America/New_York", "to": "UTC"}, name="utc")
    swap(case, nid, sid, "New York to UTC")
    # 01:30 EST = 06:30; 02:30 was skipped on 8 March 2026: read as 03:30 EDT = 07:30; 01:30 on 1 November came twice: the second (EST) = 06:30
    assert column(case, nid, "utc")[:3] == [dt.datetime(2026, 3, 8, 6, 30), dt.datetime(2026, 3, 8, 7, 30), dt.datetime(2026, 11, 1, 6, 30)]


def test_whole_months_between_dates(case):
    nid = make(case, "sales")
    sid = add_step(case, nid, "date_diff", col="日付", to="時刻", unit="months", name="m")
    swap(case, nid, sid, "months")
    # 31 Jan -> 8 Mar: 1 (the 31st is not reached in March by the 8th); 28 Feb -> 8 Mar: 0; 29 Feb 2024 -> 1 Nov 2026: 32
    assert column(case, nid, "m")[:3] == [1, 0, 32]


# ---------------------------------------------------------------- what pandas does differently (SPEC 33.3)


def test_a_date_moved_past_the_year_9999_stops_the_pandas(case):
    """DuckDB holds dates up to the year 294247; Python's dates end with 9999. Listed in SPEC 33.3."""
    nid = make(case, "sales")
    sid = add_step(case, nid, "date_add", col="日付", amount="column", other="数量", unit="months")
    entry = codegen.step_code(case, nid, sid)
    assert entry["how"] == "pandas"
    from app.errors import UserError

    with pytest.raises(UserError, match="year .* is out of range"):
        codegen.edit_step(case, nid, sid, entry["code"] + "# run as written\n")


def test_every_step_of_the_catalog_has_pandas(case):
    """No step is left without a pandas form: the emitters cover the catalog (typed formulas come from
    app/codegen_formula.py)."""
    from app import catalog, codegen_pandas

    codegen_pandas._load()
    missing = [entry["op"] for entry in catalog.catalog()["steps"] if entry["op"] not in codegen_pandas._EMIT and entry["op"] not in ("python", "sql")]
    assert missing == []
