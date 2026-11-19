"""app.typeparse (SPEC 6): how text becomes a typed value.

parse_sql / fits_sql / blank_sql over real DuckDB cells - numbers decided by the way they are
written (never by TRY_CAST alone), money, percent, K/M endings, decimal comma, yes/no, dates in
the common formats with the two-digit-year trap, spreadsheet day numbers, blank words - and the
Python twins that classify the shape of a value.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime

import duckdb
import pytest

from app import typeparse as tp
from app.errors import UserError
from app.sqlutil import lit, qi

COLUMN = 'we"ird \'name; select'  # every query here goes through a column named like this
BANNED = re.compile(r"\b(null|tuple|cardinality|predicate|p-value|significant|standard deviation|outlier|regex)\b", re.I)


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(
        ":memory:", config={"autoinstall_known_extensions": False, "autoload_known_extensions": False, "threads": 2}
    )
    con.execute("SET ieee_floating_point_ops = false")
    con.execute("SET TimeZone = 'UTC'")
    return con


@pytest.fixture(scope="module")
def con():
    con = connect()
    yield con
    con.close()


def read(con, spec, texts) -> list[tuple]:
    """(parsed value, fits, blank) per text, in order, read through a nastily named column."""
    con.execute(f"CREATE OR REPLACE TEMP TABLE cells (i INTEGER, {qi(COLUMN)} VARCHAR)")
    con.executemany("INSERT INTO cells VALUES (?, ?)", list(enumerate(texts)))
    col = qi(COLUMN)
    return con.execute(
        f"SELECT {tp.parse_sql(col, spec)}, {tp.fits_sql(col, spec)}, {tp.blank_sql(col, spec)} FROM cells ORDER BY i"
    ).fetchall()


def values(con, spec, texts) -> list:
    return [row[0] for row in read(con, spec, texts)]


def check(con, spec, expected: dict) -> None:
    got = values(con, spec, list(expected))
    wrong = {text: (value, want) for (text, want), value in zip(expected.items(), got) if value != want}
    assert not wrong, f"{spec}: text -> (got, wanted) {wrong}"


# ---------------------------------------------------------------- numbers


def test_plain_whole_numbers(con):
    check(con, {"to": "int"}, {
        "12": 12, " 12 ": 12, "+5": 5, "-5": -5, "0": 0, "-0": 0, "00123": 123, " 12​": 12,
        "999999999999999999": 999999999999999999, "1234567890123456789": None,
        "12.0": None, "12.": None, "1,234": None, "$5": None, "": None, " ": None, None: None, "abc": None,
    })  # fmt: skip


def test_plain_decimals(con):
    check(con, {"to": "decimal"}, {
        "12": 12.0, "12.7": 12.7, ".5": 0.5, "-.5": -0.5, "12.": 12.0, "+3.25": 3.25, " 0.10 ": 0.1,
        "123456789012345.5": 123456789012345.5, "1234567890123456": None,
        "1,234.5": None, "$5": None, "5%": None, "12,5": None, "": None, None: None,
    })  # fmt: skip


@pytest.mark.parametrize("spec", [
    {"to": "int"}, {"to": "decimal"}, {"to": "int", "clean": True}, {"to": "decimal", "clean": True},
    {"to": "decimal", "clean": True, "percent": True, "multipliers": True},
    {"to": "int", "percent": True, "multipliers": True}, {"to": "decimal", "decimal_comma": True, "clean": True},
])  # fmt: skip
def test_what_try_cast_would_take_is_not_a_number(con, spec):
    traps = ["1e3", "1E3", "0x1F", "nan", "NaN", "inf", "-inf", "infinity", "1_000", "0b11", "1e", "e3",
             "12abc", "abc12", "1 2 3", "1,2,3", "--5", "5--", "+-5", "(5", "5)", "$", "%", ".", "-", "1.2.3", "TRUE"]  # fmt: skip
    traps += [] if spec.get("clean") else ["1e-3", "1.23E+11"]  # only `clean` takes the form a spreadsheet writes
    # digits of other scripts are numbers where the spec reads them (SPEC 48: "scripts", which the page sends with every number cast), never by TRY_CAST
    traps += [] if tp.reads_scripts(spec) else ["١٢", "１２"]
    assert values(con, spec, traps) == [None] * len(traps)


def test_a_decimal_is_never_rounded_into_a_whole_number(con):
    for spec in ({"to": "int"}, {"to": "int", "clean": True}, {"to": "int", "multipliers": True}):
        assert values(con, spec, ["12.7", "12.5", "0.9", "-3.2"]) == [None] * 4


def test_clean_numbers(con):
    check(con, {"to": "decimal", "clean": True}, {
        "$1,234.50": 1234.5, "(1,234.50)": -1234.5, "($1,234.50)": -1234.5, "12-": -12.0, "-$5": -5.0, "$-5": -5.0,
        "$ 12": 12.0, "12 €": 12.0, "€12": 12.0, "USD 12": 12.0, "12 usd": 12.0, "R$ 7,50": None, "R$ 7.50": 7.5,
        "MX$1,000": 1000.0, "£3": 3.0, "1 234 567.5": 1234567.5, "1'234": 1234.0, "1 234": 1234.0,
        "−5": -5.0, "–5": -5.0, "+5": 5.0, "1.23E+11": 123000000000.0, "5.5e-03": 0.0055,
        "1,234,567": 1234567.0, "12,34": None, "1,23,456": 123456.0, "1234,567": None, "(5": None, "5 $ $": None,
        "$": None, "USD": None, "12 XYZ": None, "45%": None, "2M": None, "": None, None: None,
    })  # fmt: skip


def test_clean_whole_numbers(con):
    check(con, {"to": "int", "clean": True}, {
        "1,234": 1234, "$1,234": 1234, "(12)": -12, "12-": -12, "1 234": 1234, "1,234.00": 1234, "5.0": 5, "12.": 12,
        "123456789012345": 123456789012345, "-0": 0, "1,234.50": None, "1.5": None, ".5": None, "1.23E+11": None,
        "1234567890123456": None, "abc": None,
    })  # fmt: skip


def test_percent_is_a_fraction_and_exact(con):
    check(con, {"to": "decimal", "percent": True}, {
        "45%": 0.45, "94.5%": 0.945, "12.3%": 0.123, "100%": 1.0, "-5%": -0.05, "5 %": 0.05, "0.945": 0.945,
        "94.5": 94.5, "%": None, "5%%": None, "$5%": None, "%5": None,
    })  # fmt: skip
    check(con, {"to": "decimal", "percent": True, "clean": True}, {"(5%)": -0.05, "1,200%": 12.0, "$5%": 0.05})


def test_multipliers_are_exact(con):
    check(con, {"to": "decimal", "multipliers": True}, {
        "1.5K": 1500.0, "1.5k": 1500.0, "2M": 2e6, "2MM": 2e6, "3B": 3e9, "3bn": 3e9, "1.1M": 1100000.0,
        "-2K": -2000.0, "12": 12.0, "5 K": None, "5KM": None, "5m": None, "K": None,
    })  # fmt: skip
    check(con, {"to": "decimal", "multipliers": True, "clean": True, "percent": True}, {
        "$1.5K": 1500.0, "($2M)": -2e6, "5MXN": 5.0, "5M USD": 5e6, "5BRL": 5.0, "5K%": None, "1.5E+03K": None,
        # the ending is read with what follows it: M and B also start the currency codes MXN and BRL
        "$829KEUR": 829000.0, "(61.5kEUR)": -61500.0, "5MMXN": 5e6, "5MMMXN": 5e6, "5BBRL": 5e9, "5Mxn": 5.0,
        "5K$": 5000.0, "5MM USD-": -5e6, "5bnEUR": 5e9,
    })  # fmt: skip
    check(con, {"to": "int", "multipliers": True}, {"1.5K": 1500, "2M": 2000000, "1.2345K": None, "7": 7})


def test_decimal_comma(con):
    check(con, {"to": "decimal", "decimal_comma": True}, {"12,5": 12.5, "1,234": 1.234, ",5": 0.5, "12.5": None, "7": 7.0})
    check(con, {"to": "decimal", "decimal_comma": True, "clean": True}, {
        "1.234,56": 1234.56, "1 234,5": 1234.5, "€ 1.234,56": 1234.56, "(7,5)": -7.5, "1.234": 1234.0, "12.5": None,
        "1,234.56": None,
    })  # fmt: skip
    check(con, {"to": "int", "decimal_comma": True, "clean": True}, {"1.234": 1234, "1.234,00": 1234, "1.234,5": None})


def test_minus_zero_is_zero(con):
    for spec in ({"to": "decimal"}, {"to": "decimal", "clean": True}):
        for value in values(con, spec, ["-0", "-0.00", "0.00"] + (["(0.00)"] if spec.get("clean") else [])):
            assert value == 0.0 and math.copysign(1, value) == 1.0


# ---------------------------------------------------------------- yes/no and text


def test_yes_no(con):
    check(con, {"to": "bool"}, {
        "yes": True, "Yes": True, "Y": True, "TRUE": True, "t": True, "1": True, " yes ": True,
        "no": False, "N": False, "False": False, "f": False, "0": False,
        "maybe": None, "2": None, "on": None, "yes!": None, "": None, None: None,
    })  # fmt: skip


def test_text_keeps_everything_but_its_blank_words(con):
    rows = read(con, {"to": "text", "blanks": ["N/A", " - "]}, ["abc", " N/A ", "n/a", "-", "--", "", " ", None, "NULL"])
    assert [row[0] for row in rows] == ["abc", None, None, None, "--", "", " ", None, "NULL"]
    assert [row[1] for row in rows] == [True, False, False, False, True, False, False, False, True]
    assert [row[2] for row in rows] == [False, True, True, True, False, True, True, True, False]
    assert values(con, {"to": "text", "id": True}, ["00123", " x "]) == ["00123", " x "]
    assert values(con, "text", ["a"]) == ["a"]


# ---------------------------------------------------------------- dates


def test_dates_in_the_usual_formats(con):
    day = date(2026, 3, 15)
    check(con, {"to": "date"}, {
        "2026-03-15": day, "2026-3-15": day, "3/15/2026": day, "03/15/2026": day, "3-15-2026": day, "3/15/26": day,
        "15.03.2026": day, "2026/03/15": day, "15-Mar-2026": day, "15 Mar 2026": day, "15-MAR-26": day,
        "Mar 15, 2026": day, "Mar 15 2026": day, "March 15, 2026": day, "15 March 2026": day, "20260315": day,
        "2026-03-15 14:30": day, "2026-03-15 14:30:59": day, "2026-03-15T14:30:59Z": day, " 2026-03-15 ": day,
        "3/15/2026 2:30 PM": day, "2026-03-15T14:30:59.123+02:00": day,
        "15/03/2026": None, "2026-13-01": None, "2026-02-30": None, "0026-03-15": None, "3/15/0026": None,
        "1899-12-31": None, "2101-01-01": None, "46096": None, "March": None, "": None, None: None,
    })  # fmt: skip
    check(con, {"to": "date"}, {"1900-01-01": date(1900, 1, 1), "12/31/2100": date(2100, 12, 31)})


def test_day_first(con):
    check(con, {"to": "date", "day_first": True}, {
        "15/03/2026": date(2026, 3, 15), "3/4/2026": date(2026, 4, 3), "15-03-2026": date(2026, 3, 15),
        "15/3/26": date(2026, 3, 15), "3/15/2026": None, "2026-03-15": date(2026, 3, 15),
    })  # fmt: skip
    check(con, {"to": "date", "day_first": False}, {"3/4/2026": date(2026, 3, 4), "3.4.2026": date(2026, 3, 4)})
    check(con, {"to": "date"}, {"3/4/2026": date(2026, 3, 4), "3.4.2026": date(2026, 4, 3)})


def test_named_formats_are_tried_in_order(con):
    both = {"to": "date", "formats": ["%m/%d/%Y", "%Y-%m-%d"]}
    check(con, both, {"2/3/2026": date(2026, 2, 3), "2026-02-03": date(2026, 2, 3), "3-Feb-2026": None, "20260203": None})
    check(con, {"to": "date", "formats": ["%d/%m/%Y", "%m/%d/%Y"]}, {"2/3/2026": date(2026, 3, 2), "2/13/2026": date(2026, 2, 13)})
    check(con, {"to": "date", "formats": ["%-d/%-m/%Y"]}, {"5/3/2026": date(2026, 3, 5)})
    check(con, {"to": "date", "formats": ["%a, %d %b %Y", "%A %d %B %Y"]}, {
        "Sun, 15 Mar 2026": date(2026, 3, 15), "Sunday 15 March 2026": date(2026, 3, 15), "15 Mar 2026": None,
    })  # fmt: skip
    check(con, {"to": "date", "formats": ["%Y%m%d"]}, {"20260315": date(2026, 3, 15), "2026315": None, "20261315": None})
    check(con, {"to": "datetime", "formats": ["%Y%m%d%H%M%S"]}, {"20260315143059": datetime(2026, 3, 15, 14, 30, 59)})


def test_the_two_digit_year_trap(con):
    four = {"to": "date", "formats": ["%m/%d/%Y"]}
    assert con.execute("SELECT year(try_strptime('3/15/26', '%m/%d/%Y'))").fetchone() == (26,)  # what DuckDB alone does
    check(con, four, {"3/15/26": None, "3/15/026": None, "3/15/2026": date(2026, 3, 15), "3/15/1899": None, "3/15/2101": None})
    check(con, {"to": "date", "formats": ["%m/%d/%Y", "%m/%d/%y"]}, {
        "3/15/26": date(2026, 3, 15), "3/15/99": date(1999, 3, 15), "3/15/2026": date(2026, 3, 15), "3/15/126": None,
    })  # fmt: skip


def test_date_times(con):
    check(con, {"to": "datetime"}, {
        "2026-03-15": datetime(2026, 3, 15), "2026-03-15 14:30": datetime(2026, 3, 15, 14, 30),
        "2026-03-15 14:30:59": datetime(2026, 3, 15, 14, 30, 59), "2026-03-15T14:30:59": datetime(2026, 3, 15, 14, 30, 59),
        "2026-03-15 14:30:59.250": datetime(2026, 3, 15, 14, 30, 59, 250000),
        "3/15/2026 2:30 PM": datetime(2026, 3, 15, 14, 30), "3/15/2026 12:05 am": datetime(2026, 3, 15, 0, 5),
        "3/15/2026 14:30": datetime(2026, 3, 15, 14, 30), "2026-03-15 24:00": None, "2026-03-15 13:30 PM": None,
        "14:30": None,
    })  # fmt: skip


def test_a_time_zone_is_read_as_utc(con):
    spec = {"to": "datetime", "formats": ["%Y-%m-%d %H:%M:%S%z", "%Y-%m-%dT%H:%M:%S%z"]}
    stamp = datetime(2026, 3, 15, 14, 30, 59)
    check(con, spec, {
        "2026-03-15 14:30:59": stamp, "2026-03-15 14:30:59Z": stamp, "2026-03-15 14:30:59+02:00": datetime(2026, 3, 15, 12, 30, 59),
        "2026-03-15T14:30:59-0800": datetime(2026, 3, 15, 22, 30, 59), "2026-03-15 14:30:59 PDT": datetime(2026, 3, 15, 21, 30, 59),
        "2026-03-15 14:30:59 CET": datetime(2026, 3, 15, 13, 30, 59), "2026-03-15 14:30:59 +0530": datetime(2026, 3, 15, 9, 0, 59),
        "2026-03-15 14:30:59 PST": stamp,  # US Pacific or the Philippines: kept as written unless the spec settles it
        "2026-03-15 14:30:59 Mars": None,
    })  # fmt: skip
    settled = {**spec, "zones": {"PST": -480, "Europe/Berlin": "tz"}}
    check(con, settled, {
        "2026-03-15 14:30:59 PST": datetime(2026, 3, 15, 22, 30, 59),
        "2026-03-29 01:30:00 Europe/Berlin": datetime(2026, 3, 29, 0, 30), "2026-03-29 03:30:00 Europe/Berlin": datetime(2026, 3, 29, 1, 30),
    })  # fmt: skip
    check(con, {"to": "date"}, {"2026-03-15": date(2026, 3, 15), "2026-03-15T23:30:00-02:00": date(2026, 3, 16)})
    kinds = con.execute(f"SELECT typeof({tp.parse_sql('v', spec)}) FROM (SELECT '2026-03-15 14:30:59Z' AS v)").fetchone()
    assert kinds == ("TIMESTAMP",)
    assert re.search(tp.ZONE_PATTERN, "2026-03-15 14:30:59 PST")[1] == " PST"
    assert re.search(tp.ZONE_PATTERN, "3/15/2026 2:30 PM EST")[1] == " EST"
    assert re.search(tp.ZONE_PATTERN, "2026-03-15 14:30:59") is None


def test_spreadsheet_day_numbers(con):
    serial = {"to": "date", "excel_serial": True, "formats": ["%Y-%m-%d"]}
    check(con, serial, {
        "46096": date(2026, 3, 15), "46096.75": date(2026, 3, 15), "45231.75": date(2023, 11, 1), "2": date(1900, 1, 1),
        "73415": date(2100, 12, 31), "73416": None, "1": None, "-46096": None, "2026-03-15": date(2026, 3, 15),
        "4.6096E+04": None,
    })  # fmt: skip
    check(con, {"to": "datetime", "excel_serial": True}, {
        "46096.75": datetime(2026, 3, 15, 18), "46096": datetime(2026, 3, 15), "46096.5": datetime(2026, 3, 15, 12),
    })  # fmt: skip
    assert values(con, {"to": "date"}, ["46096"]) == [None]


# ---------------------------------------------------------------- blank words, fits, types, bad specs

CORPUS = [
    None, "", " ", "\t", " ", "​", "0", "1", "12", "-12", "12.7", "1,234.50", "$1,234.50", "(12)", "45%", "1.5K",
    "1.23E+11", "12,5", "1.234,56", "00123", "123456789012345678", "9" * 40, "yes", "No", "TRUE", "n/a", "N/A", "-",
    "--", "?", "NULL", "none", "#DIV/0!", "2026-03-15", "3/15/2026", "15/03/2026", "3/15/26", "15-Mar-2026",
    "Mar 15, 2026", "20260315", "2026-03-15 14:30:59", "2026-03-15T14:30:59Z", "3/15/2026 2:30 PM", "46096", "46096.75",
    "0026-03-15", "2026-02-30", "it's", 'say "hi"', "a\nb", "a,b;c|d\te", "café \U0001f600", "\U0001f600", "x" * 100_000,
    "1e3", "0x1F", "nan", "inf", "'; DROP TABLE cells; --", "%Y-%m-%d", "\\d+", "{x}", "{}", "$(echo)", "\x00", "12 boxes",
    " 12 ", "+5", "5-", "1 234", "TBD", "Reno NV", "SH500001",
]  # fmt: skip
SPECS = [
    "text", "int", "decimal", "bool", "date", "datetime",
    {"to": "text", "blanks": ["N/A", "-", "?"]}, {"to": "int", "clean": True}, {"to": "int", "blanks": ["12", "N/A"]},
    {"to": "decimal", "clean": True, "percent": True, "multipliers": True, "blanks": ["n/a", "--", "\U0001f600"]},
    {"to": "decimal", "decimal_comma": True, "clean": True}, {"to": "int", "percent": True, "multipliers": True},
    {"to": "bool", "blanks": ["no", "NULL"]}, {"to": "date", "day_first": True, "blanks": ["-"]},
    {"to": "date", "formats": ["%m/%d/%Y", "%Y-%m-%d", "%d-%b-%Y"], "excel_serial": True, "blanks": ["46096"]},
    {"to": "datetime", "formats": ["%Y-%m-%dT%H:%M:%S%z", "%m/%d/%Y %I:%M %p"], "excel_serial": True},
]  # fmt: skip


@pytest.mark.parametrize("spec", SPECS, ids=[str(spec)[:60] for spec in SPECS])
def test_fits_is_exactly_where_a_value_comes_out_and_never_on_a_blank(con, spec):
    rows = read(con, spec, CORPUS)  # also: no text at all makes the query fail
    is_text = spec == "text" or (isinstance(spec, dict) and spec["to"] == "text")
    for text, (value, fits, blank) in zip(CORPUS, rows):
        assert fits in (True, False) and blank in (True, False), text
        assert not (fits and blank), text
        if is_text:
            assert fits == (not blank), text
            assert value == (None if blank and text is not None and text.strip(tp.WHITE) else text), text
        else:
            assert fits == (value is not None), text


def test_blank_words_are_blank_in_every_family(con):
    for to, text in (("int", "999"), ("decimal", "0"), ("bool", "n"), ("date", "1900-01-01"), ("datetime", "1900-01-01")):
        assert read(con, {"to": to}, [text])[0][1:] == (True, False)
        assert read(con, {"to": to, "blanks": [text.upper(), "N/A"]}, [text, f" {text} ", "n/a", "x"]) == [
            (None, False, True), (None, False, True), (None, False, True), (None, False, False),
        ]  # fmt: skip
    assert read(con, {"to": "int", "blanks": []}, ["N/A"]) == [(None, False, False)]
    no_words = read(con, {"to": "int", "blanks": ["", " "]}, ["N/A", "", "7"])
    assert no_words == [(None, False, False), (None, False, True), (7, True, False)]
    assert [tp.is_blank_word(text) for text in ("N/A", " n/a ", "#DIV/0!", "-", "—", "NULL", "0", "", "none of them")] == [
        True, True, True, True, True, True, False, False, False,
    ]  # fmt: skip


def test_blank_words_and_formats_are_taken_literally(con):
    words = ["(", "[x]", "a|b", "*", "\\", "x{2}", "^", "$", ".", "it's", '"', "\U0001f600", "%"]
    spec = {"to": "text", "blanks": words}
    cells = [*words, "a", "b", "xx", "x", "anything", "IT'S"]
    assert [row[2] for row in read(con, spec, cells)] == [True] * len(words) + [False] * 5 + [True]
    check(con, {"to": "date", "formats": ["%Y.%m.%d"]}, {"2026.03.15": date(2026, 3, 15), "2026x03x15": None, "2026-03-15": None})
    check(con, {"to": "date", "formats": ["(%d) %b' %Y", "[%Y] %m|%d", "%d%% %m %Y"]}, {
        "(15) Mar' 2026": date(2026, 3, 15), "[2026] 03|15": date(2026, 3, 15), "15% 03 2026": date(2026, 3, 15),
        "15 Mar 2026": None, "2026 03 15": None,
    })  # fmt: skip


def test_a_column_named_like_a_placeholder(con):
    con.execute('CREATE OR REPLACE TEMP TABLE odd ("{x}" VARCHAR, "{}" VARCHAR, "%s" VARCHAR)')
    con.execute("INSERT INTO odd VALUES ('$1.5K', '45%', '2M')")
    spec = {"to": "decimal", "clean": True, "percent": True, "multipliers": True}
    got = con.execute("SELECT " + ", ".join(tp.parse_sql(qi(name), spec) for name in ("{x}", "{}", "%s")) + " FROM odd")
    assert got.fetchone() == (1500.0, 0.45, 2000000.0)


def test_each_family_comes_out_as_its_duckdb_type(con):
    wanted = {"text": "VARCHAR", "int": "BIGINT", "decimal": "DOUBLE", "bool": "BOOLEAN", "date": "DATE", "datetime": "TIMESTAMP"}
    for spec in SPECS:
        to = spec if isinstance(spec, str) else spec["to"]
        kind = con.execute(f"SELECT typeof({tp.parse_sql('v', spec)}), typeof({tp.fits_sql('v', spec)}) FROM (SELECT 'x' AS v)")
        assert kind.fetchone() == (wanted[to], "BOOLEAN"), spec


def test_any_expression_can_be_parsed_not_only_a_column(con):
    expr = f"CASE WHEN TRUE THEN {lit('$1,234.50')} END"
    assert con.execute(f"SELECT {tp.parse_sql(expr, {'to': 'decimal', 'clean': True})}").fetchone() == (1234.5,)
    missing = "CAST(NULL AS VARCHAR)"
    assert con.execute(f"SELECT {tp.parse_sql(missing, 'int')}, {tp.fits_sql(missing, 'int')}").fetchone() == (None, False)


@pytest.mark.parametrize("spec", [
    None, 7, "number", {}, {"to": "money"}, {"to": None}, {"to": "date", "formats": "%Y"}, {"to": "date", "formats": ["%Q"]},
    {"to": "date", "formats": ["%Y-%m-%d", 5]}, {"to": "date", "formats": ["%"]}, {"to": "date", "formats": ["Mar"]},
    {"to": "datetime", "formats": ["%x"]}, {"to": "date", "formats": ["%Y"] * 61}, {"to": "int", "blanks": "N/A"},
    {"to": "date", "formats": ["%-Q"]},
])  # fmt: skip
def test_a_bad_spec_is_refused_in_plain_words_before_any_sql_runs(spec):
    with pytest.raises(UserError) as caught:
        tp.parse_sql("v", spec)
    assert caught.value.message.endswith(".") and not BANNED.search(caught.value.sentence())
    with pytest.raises(UserError):
        tp.fits_sql("v", spec)


def test_every_default_format_is_one_duckdb_reads(con):
    for day_first in (None, True, False):
        formats = tp.default_formats(day_first)
        assert len(formats) == len(set(formats))
        spec = {"to": "datetime", "formats": formats}
        assert values(con, spec, ["2026-03-15 14:30:59"]) == [datetime(2026, 3, 15, 14, 30, 59)]
    assert [tp.has_time(fmt) for fmt in ("%Y-%m-%d", "%m/%d/%Y %I:%M %p", "%Y-%m-%dT%H:%M%z", "%d %b %Y")] == [False, True, True, False]


# ---------------------------------------------------------------- shapes


def test_shape_in_python_and_in_sql_agree(con):
    texts = [text for text in CORPUS if text is not None and "\x00" not in text]
    con.execute("CREATE OR REPLACE TEMP TABLE shapes (i INTEGER, v VARCHAR)")
    con.executemany("INSERT INTO shapes VALUES (?, ?)", list(enumerate(texts)))
    got = [row[0] for row in con.execute(f"SELECT {tp.shape_sql('v')} FROM shapes ORDER BY i").fetchall()]
    assert got == [tp.shape_of(text) for text in texts]
    assert tp.shape_of("SH500001 on 2026-03-15") == "SH999999 on 9999-99-99"


def test_a_shape_is_a_number_exactly_when_sql_reads_one(con):
    texts = [text for text in CORPUS if text is not None]
    for comma in (False, True):
        spec = {"to": "decimal", "clean": True, "percent": True, "multipliers": True, "decimal_comma": comma}
        fits = [row[1] for row in read(con, spec, texts)]
        shaped = [tp.number_shape(tp.shape_of(text).strip(tp.WHITE), comma) is not None for text in texts]
        assert shaped == fits, [text[:20] for text, a, b in zip(texts, shaped, fits) if a != b]


def test_number_shapes_say_what_they_need():
    def needs(core, comma=False):
        found = tp.number_shape(core, comma)
        keys = ("whole", "clean", "percent", "multipliers", "squashed")
        return None if found is None else "".join(key[0] for key in keys if found[key])

    assert needs("999") == "w" and needs("-9") == "w" and needs("9.99") == "" and needs(".9") == ""
    assert needs("9,999") == "wc" and needs("$9,999.99") == "c" and needs("(99)") == "wc" and needs("99-") == "wc"
    assert needs("99%") == "p" and needs("9.9K") == "m" and needs("$9M") == "cm" and needs("9.99E+99") == "cs"
    assert needs("9,99") is None and needs("9,99", True) == "" and needs("9.999,99", True) == "c" and needs("9.999", True) == "wc"
    assert needs("abc") is None and needs("") is None and needs("9" * 16) is None and needs("99 boxes") is None
    assert needs("9999-99-99") is None and needs("9/9/9999") is None and needs("9e9") is None
    assert tp.is_digits("9999999999999999") and tp.is_digits("9") and not tp.is_digits("9.9") and not tp.is_digits("")


def test_date_candidates_of_a_shape():
    def formats(core):
        return [fmt for fmt, _ in tp.date_candidates(core)]

    assert tp.date_candidates("9999-99-99") == (("%Y-%m-%d", None),)
    assert tp.date_candidates("9/9/9999") == (("%m/%d/%Y", "mdy"), ("%d/%m/%Y", "dmy"))
    assert tp.date_candidates("99.99.99") == (("%m.%d.%y", "mdy"), ("%d.%m.%y", "dmy"))
    assert formats("99-Mar-9999") == ["%d-%b-%Y"] and formats("Mar 99, 9999") == ["%b %d, %Y"]
    assert formats("99 May 9999") == ["%d %b %Y", "%d %B %Y"] and formats("99999999") == ["%Y%m%d"]
    assert formats("9999-99-99 99:99:99") == ["%Y-%m-%d %H:%M:%S"] and formats("9999-99-99T99:99:99Z") == ["%Y-%m-%dT%H:%M:%S%z"]
    assert formats("9/99/9999 9:99 PM") == ["%m/%d/%Y %I:%M %p", "%d/%m/%Y %I:%M %p"]
    assert formats("9999-99-99 99:99:99.999 +99:99") == ["%Y-%m-%d %H:%M:%S.%f%z"]
    for core in ("999", "9999", "99999", "9/9", "9.99", "99:99", "Mar 9999", "9999-99-99Z", "abc", "", "9" * 60):
        assert tp.date_candidates(core) == (), core


def test_every_date_candidate_reads_the_date_it_came_from(con):
    texts = ["2026-03-15", "3/15/2026", "15.03.2026", "15-Mar-26", "March 15, 2026", "20260315", "2026/3/5", "3-15-26",
             "2026-03-15 4:05", "2026-03-15T14:30:59.5Z", "3/15/2026 2:30:01 PM", "15 Mar 2026 14:30", "Mar 15 2026 2:30PM"]  # fmt: skip
    for text in texts:
        found = tp.date_candidates(tp.shape_of(text))
        assert found, text
        got = values(con, {"to": "datetime", "formats": [fmt for fmt, _ in found]}, [text])[0]
        assert got is not None and (got.year, got.month, got.day) == (2026, 3, 15 if "3/5" not in text else 5), text


def test_kind_of_one_cell():
    kinds = {None: "blank", "": "blank", "  ": "blank", "12": "number", "$1,234.50": "number", "12,5": "number",
             "45%": "number", "0012345678901234567890": "number", "2026-03-15": "date", "3/15/26 2:30 PM": "date",
             "units": "text", "yes": "text", "N/A": "text", "Q1 2026": "text", "12 boxes": "text"}  # fmt: skip
    assert {text: tp.kind_of(text) for text in kinds} == kinds
