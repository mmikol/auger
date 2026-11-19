"""Values in any script and language (wave 16, agent scripts; SPEC 48; findings G03-G07 of .build/generality-blind.md).

Every column here is made up for this file, in languages, scripts and forms the blind battery does not hold (Persian,
Bengali, Thai, Myanmar and Tibetan digits; Slovak, Vietnamese, Greek, Ukrainian, Hebrew, Romanian, Indonesian dates;
Swedish and Dutch ordinals ...). Expected values are worked out here with Python's datetime and plain arithmetic,
never read back from the app first. The pandas twins of the readers (codegen_pandas_cast) are run on the same cells
and must give what DuckDB gives.
"""

from __future__ import annotations

import datetime as dt
import json
import unicodedata

import duckdb
import pytest

from app import infer, locale_words as lw, scripts as sc, typeparse as tp
from app.codegen_pandas import Cell
from app.codegen_pandas_cast import _bool_reader, _date_reader, _number_reader
from app.rows import search_filter
from app.sqlutil import parse_cell, qi, read_moment

D = dt.date


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(":memory:", config={"threads": 2, "memory_limit": "1GB"})
    con.execute("SET TimeZone = 'UTC'")
    return con


@pytest.fixture()
def con():
    con = connect()
    yield con
    con.close()


def load(con, columns: dict[str, list]) -> None:
    names = list(columns)
    con.execute(f"CREATE OR REPLACE TABLE t ({', '.join(f'{qi(n)} VARCHAR' for n in names)}, __rid BIGINT)")
    rows = [[*values, i + 1] for i, values in enumerate(zip(*columns.values()))]
    con.executemany(f"INSERT INTO t VALUES ({', '.join('?' for _ in range(len(names) + 1))})", rows)


def infer_all(con, columns: dict[str, list], delimiter: str | None = None) -> dict:
    load(con, columns)
    return infer.infer_types(con.cursor(), "t", list(columns), delimiter=delimiter)


def read(con, name: str, spec: dict) -> list:
    return [row[0] for row in con.execute(f"SELECT {tp.parse_sql(qi(name), spec)} FROM t ORDER BY __rid").fetchall()]


def typed(con, columns: dict[str, list], delimiter: str | None = None) -> dict[str, tuple[dict, list]]:
    """{column: (its spec, its values as the spec reads them)}."""
    out = infer_all(con, columns, delimiter)
    return {name: (spec, read(con, name, spec)) for name, spec in out["types"].items()}


def pandas_reader(spec: dict):
    """The pandas twin of parse_sql for one spec: the reader Cast type writes into a Map cell, run here."""
    cell = Cell([], None, None)
    to = spec["to"]
    source = (_number_reader(spec, "reader") if to in ("int", "decimal") else _bool_reader("reader") if to == "bool"
              else _date_reader(spec, "reader", cell))  # fmt: skip
    space: dict = {}
    if "plain_digits(" in source:
        cell.helper(sc.PLAIN_PY)
    exec("import re, datetime, math, unicodedata, zoneinfo\n" + "\n\n".join([*cell.helpers, source]), space)  # noqa: S102
    return space["reader"]


def same_in_pandas(con, name: str, spec: dict) -> None:
    """The pandas reader gives, cell by cell, what the engine gives."""
    reader = pandas_reader(spec)
    texts = [row[0] for row in con.execute(f"SELECT {qi(name)} FROM t ORDER BY __rid").fetchall()]
    engine = read(con, name, spec)
    pandas = [None if text is None else reader(text) for text in texts]
    if spec["to"] == "date":
        pandas = [value.date() if isinstance(value, dt.datetime) else value for value in pandas]
    if spec["to"] == "decimal":
        pandas = [None if value is None else float(value) for value in pandas]
    assert pandas == engine, (name, texts)


# ---------------------------------------------------------------- the digits of every script (G06)

# (a number written in a script, its value): blocks named by their zero, values written out by hand
SCRIPT_NUMBERS = [
    ("\u06f1\u06f2\u06f3\u06f4", 1234),  # Extended Arabic-Indic (Persian, Urdu)
    ("\u09e8\u09e6\u09e8\u09ec", 2026),  # Bengali
    ("\u0e57\u0e58\u0e59", 789),  # Thai
    ("\u1041\u1040\u1040", 100),  # Myanmar
    ("\u0f23\u0f25", 35),  # Tibetan
    ("\u1815\u1810", 50),  # Mongolian
    ("\U0001d7cf\U0001d7ce", 10),  # mathematical bold
    ("\U0001e951\U0001e959", 19),  # Adlam
    ("\u0ae7\u0aea", 14),  # Gujarati
    ("\uff19\uff10\uff10\uff10", 9000),  # full-width
]


def test_plain_reads_the_digits_of_every_script_one_character_for_one():
    for written, value in SCRIPT_NUMBERS:
        assert sc.plain(written) == str(value) and len(sc.plain(written)) == len(written)
    assert sc.plain("\uff12\uff10\uff12\uff16\uff0d\uff10\uff13\uff0d\uff12\uff15") == "2026-03-25"  # full-width - too
    assert sc.plain("\u3000\uff11\uff12\u3000") == " 12 "  # the ideographic space is a space
    assert sc.plain("\u0661\u066c\u0662\u0663\u0664\u066b\u0665") == "1\u066c234\u066b5"  # ٬ and ٫ keep their meaning
    assert sc.plain("Größe ①") == "Größe ①"  # a circled digit is no decimal digit
    assert not sc.has_other("plain 123") and sc.has_other("\u0967")
    # every decimal digit of Unicode, as Python's unicodedata knows it, comes out as its value
    every = [chr(code) for code in range(0x110000) if unicodedata.category(chr(code)) == "Nd"]
    assert "".join(sc.plain(ch) for ch in every) == "".join(str(unicodedata.decimal(ch)) for ch in every)


def test_the_sql_and_the_pandas_twin_read_digits_as_python_does(con):
    every = "".join(chr(code) for code in range(0x110000) if unicodedata.category(chr(code)) == "Nd")
    texts = [every, *(written for written, _ in SCRIPT_NUMBERS), "a\u0663b\uff0e", "", "plain 1.5", None]
    space: dict = {}
    exec("import unicodedata\n" + sc.PLAIN_PY, space)  # noqa: S102
    for text in texts:
        got = con.execute(f"SELECT {sc.plain_sql('x')} FROM (SELECT ?::VARCHAR AS x)", [text]).fetchone()[0]
        assert got == (None if text is None else sc.plain(text))
        assert text is None or space["plain_digits"](text) == sc.plain(text)


def test_columns_of_other_digits_are_numbers_with_their_own_values(con):
    persian = ["\u06f1\u06f2", "\u06f3\u06f4\u06f5", "\u06f6", "\u06f7\u06f8\u06f9\u06f0"]
    bengali = ["\u09e7\u09e8.\u09eb", "\u09e9\u09ea\u09eb.\u09e8\u09eb", "\u09ec", "\u09ed\u09ee\u09ef\u09e6.\u09e7"]
    myanmar = ["\u1041,\u1042\u1043\u1044", "\u1045\u1046", "\u1047\u1048\u1049", "\u1041\u1040"]
    arabic = ["\u0661\u066c\u0662\u0663\u0664\u066b\u0665", "\u0667\u066b\u0662\u0665", "\u0663\u0660", "\u0669\u066c\u0669\u0669\u0669"]
    wide = ["\uff11\uff12\uff0e\uff15", "\uff13", "\uff14\uff10\uff0e\uff12\uff15", "\uff10\uff0e\uff15"]
    out = typed(con, {"qty": persian, "kg": bengali, "pcs": myanmar, "reading": arabic, "price": wide})
    assert out["qty"] == ({"to": "int", "scripts": True}, [12, 345, 6, 7890])
    assert out["kg"] == ({"to": "decimal", "scripts": True}, [12.5, 345.25, 6.0, 7890.1])
    assert out["pcs"][0]["to"] == "int" and out["pcs"][1] == [1234, 56, 789, 10]
    assert out["reading"][0]["to"] == "decimal" and out["reading"][1] == [1234.5, 7.25, 30.0, 9999.0]
    assert out["price"] == ({"to": "decimal", "scripts": True}, [12.5, 3.0, 40.25, 0.5])
    for name in ("qty", "kg", "pcs", "reading", "price"):
        same_in_pandas(con, name, out[name][0])


def test_the_arabic_decimal_sign_is_a_decimal_sign_in_a_table_of_decimal_commas(con):
    """٫ has one meaning: a table whose other numbers write decimal commas does not make "١٫٥٠٠" fifteen hundred."""
    out = typed(con, {
        "betrag": ["1.234,50", "12,75", "3,10", "99,99"],
        "reading": ["\u0661\u066b\u0665\u0660\u0660", "\u0662\u066b\u0662\u0665\u0660", "\u0663\u066b\u0660\u0660\u0660", "\u0664\u066b\u0661\u0662\u0665"],
    }, delimiter=";")  # fmt: skip
    assert out["betrag"][1] == [1234.5, 12.75, 3.1, 99.99]
    assert out["reading"][1] == [1.5, 2.25, 3.0, 4.125]


def test_a_number_column_of_ascii_digits_reads_no_more_than_before(con):
    """Specs without "scripts" stay as lean as they were: the plain ASCII forms, nothing else."""
    load(con, {"n": ["12", "\u0661\u0662", "\uff11\uff12", None]})
    assert read(con, "n", {"to": "int"}) == [12, None, None, None]
    assert read(con, "n", {"to": "int", "clean": True}) == [12, None, None, None]
    assert read(con, "n", {"to": "int", "scripts": True}) == [12, 12, 12, None]
    assert not tp.reads_scripts({"to": "int", "clean": True}) and tp.reads_scripts({"to": "date"})
    assert not tp.reads_scripts({"to": "date", "scripts": False})
    with pytest.raises(Exception, match="true or false"):
        tp.parse_sql("n", {"to": "int", "scripts": "yes"})


def test_a_leading_zero_of_another_script_keeps_an_identifier_text(con):
    codes = ["\u0660\u0661\u0662\u0663", "\u0660\u0664\u0665\u0666", "\u0660\u0667\u0668\u0669", "\u0661\u0662\u0663\u0664"]
    out = infer_all(con, {"k": codes})
    assert out["types"]["k"]["to"] == "text"
    assert any(note["kind"] == "identifier" and "\u0660\u0661\u0662\u0663" in note["text"] for note in out["notes"])


def test_typed_cells_filters_and_search_read_other_digits():
    assert parse_cell("\u06f1\u06f2\u066b\u06f5", "decimal") == 12.5
    assert parse_cell("\u0e51\u066c\u0e52\u0e53\u0e54", "int") == 1234
    assert parse_cell("\uff12\uff10\uff12\uff16\uff0d\uff10\uff13\uff0d\uff12\uff15", "date") == "2026-03-25"
    assert read_moment("\u0968\u0966\u0968\u096c-\u0966\u0969-\u0968\u096b \u0967\u096a:\u0966\u096b") == "2026-03-25 14:05:00"
    found = search_filter("\u09e7\u09e8", [{"name": "n", "family": "int"}, {"name": "t", "family": "text"}])
    assert {"col": "n", "op": "contains", "value": "12"} in found["any"]
    assert {"col": "t", "op": "contains", "value": "\u09e7\u09e8"} in found["any"]


# ---------------------------------------------------------------- numeric dates of other countries (G03)

DAYS = [D(2026, 3, 25), D(2026, 12, 1), D(2025, 1, 9), D(2026, 7, 30), D(2024, 2, 29)]


def written(form, days=DAYS) -> list[str]:
    return [form(day) for day in days]


@pytest.mark.parametrize("name, form", [
    ("sk_bodky", lambda d: f"{d.day}. {d.month}. {d.year}"),  # Slovak, Czech: points and spaces, day first
    ("hu_pontok", lambda d: f"{d.year}. {d.month:02d}. {d.day:02d}."),  # Hungarian: year first, a point after the day
    ("ko_dots", lambda d: f"{d.year}. {d.month}. {d.day}."),  # Korean
    ("hu_tight", lambda d: f"{d.year}.{d.month:02d}.{d.day:02d}."),
    ("zh_markers", lambda d: f"{d.year}年{d.month:02d}月{d.day:02d}日"),
    ("zh_spaced", lambda d: f"{d.year} 年 {d.month} 月 {d.day} 日"),
    ("ko_markers", lambda d: f"{d.year}년 {d.month}월 {d.day}일"),
    ("ko_tight", lambda d: f"{d.year}년{d.month}월{d.day}일"),
    ("vi_words", lambda d: f"ngày {d.day} tháng {d.month} năm {d.year}"),
    ("ja_slashes", lambda d: f"{d.year}/{d.month}/{d.day}"),
    ("ja_wide", lambda d: sc_wide(f"{d.year}/{d.month:02d}/{d.day:02d}")),
    ("fa_iso", lambda d: d.isoformat().translate(str.maketrans("0123456789", "\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9"))),
    ("bn_slashes", lambda d: f"{d.day:02d}/{d.month:02d}/{d.year}".translate(str.maketrans("0123456789", "".join(chr(0x09E6 + i) for i in range(10))))),
])  # fmt: skip
def test_numeric_dates_of_other_countries_are_dates(con, name, form):
    spec, values = typed(con, {name: written(form)})[name]
    assert spec["to"] == "date", spec
    assert values == DAYS
    assert [value.isoformat() for value in values] == [day.isoformat() for day in DAYS]  # the round trip to ISO
    same_in_pandas(con, name, spec)


def sc_wide(text: str) -> str:
    return "".join(chr(ord(ch) + 0xFEE0) if "!" <= ch <= "~" else ch for ch in text)


def test_the_same_with_times(con):
    stamps = [dt.datetime(2026, 3, 25, 14, 5, 33), dt.datetime(2025, 11, 2, 9, 0, 0), dt.datetime(2026, 1, 31, 23, 59, 1)]
    out = typed(con, {
        "zh": [f"{s.year}年{s.month}月{s.day}日 {s:%H:%M:%S}" for s in stamps],
        "ko": [f"{s.year}. {s.month}. {s.day}. {s:%H:%M}" for s in stamps],
        "sk": [f"{s.day}. {s.month}. {s.year} {s:%H:%M}" for s in stamps],
    })  # fmt: skip
    assert out["zh"] == (out["zh"][0], stamps) and out["zh"][0]["to"] == "datetime"
    assert out["ko"][1] == [s.replace(second=0) for s in stamps]
    assert out["sk"][1] == [s.replace(second=0) for s in stamps]
    for name in out:
        same_in_pandas(con, name, out[name][0])


def test_a_day_name_in_brackets_after_a_date_is_read_and_not_checked(con):
    """(水), (수), (三), (Wed) after a date: the weekday of any language, in ASCII or full-width brackets."""
    ja_days = "月火水木金土日"
    ko_days = "월화수목금토일"
    out = typed(con, {
        "ja": [f"{d.year}年{d.month}月{d.day}日({ja_days[d.weekday()]})" for d in DAYS],
        "ko": [f"{d.year}. {d.month}. {d.day}. ({ko_days[d.weekday()]})" for d in DAYS],
        "zh": [f"{d.year}年{d.month}月{d.day}日（周{'一二三四五六日'[d.weekday()]}）" for d in DAYS],
        "en": [f"{d:%d.%m.%Y} ({d:%a}) 08:30" for d in DAYS],
    })  # fmt: skip
    for name in ("ja", "ko", "zh"):
        assert out[name][1] == DAYS, name
        same_in_pandas(con, name, out[name][0])
    assert out["en"][1] == [dt.datetime.combine(d, dt.time(8, 30)) for d in DAYS]
    # a word that is no day name in the brackets keeps that cell out of the dates
    cells = [f"{d.year}年{d.month}月{d.day}日({ja_days[d.weekday()]})" for d in (D(2026, 3, 1) + dt.timedelta(days=i) for i in range(19))]
    out = infer_all(con, {"x": [*cells, "2026年4月13日(朝)"]})
    assert out["types"]["x"]["to"] == "date"
    assert any(note["kind"] == "stray_cells" and "(朝)" in note["text"] for note in out["notes"])


# ---------------------------------------------------------------- ordinal days (G04)


def test_ordinal_days_before_and_after_a_month_name(con):
    def en(n: int) -> str:
        return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"

    firsts = [D(2026, m, 1) for m in (1, 4, 7, 10)] + [D(2026, 3, 2), D(2026, 3, 3), D(2026, 3, 21), D(2026, 3, 22)]
    fr = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
    pt = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro", "outubro", "novembro", "dezembro"]
    sv = ["januari", "februari", "mars", "april", "maj", "juni", "juli", "augusti", "september", "oktober", "november", "december"]
    out = typed(con, {
        "en_after": [f"{d:%B} {en(d.day)}, {d.year}" for d in firsts],
        "en_before": [f"{en(d.day)} of {d:%B} {d.year}" for d in firsts],
        "fr": [f"{'1er' if d.day == 1 else d.day} {fr[d.month - 1]} {d.year}" for d in firsts],
        "fr_sup": [f"{'1ᵉʳ' if d.day == 1 else d.day} {fr[d.month - 1]} {d.year}" for d in firsts],
        "pt": [f"{d.day}º de {pt[d.month - 1]} de {d.year}" for d in firsts],
        "sv": [f"{d.day}:{'a' if d.day in (1, 2) else 'e'} {sv[d.month - 1]} {d.year}" for d in firsts],
    })  # fmt: skip
    for name, (spec, values) in out.items():
        assert values == firsts, (name, spec)
        same_in_pandas(con, name, spec)


def test_an_ordinal_ending_that_is_also_a_day_name_is_no_day_name():
    """"st" is a Czech Wednesday; after the digits of a day it is the ending of "1st"."""
    assert tp.names_needed("9st March 9999") == {}
    assert tp.date_candidates("9st March 9999")
    assert tp.name_words("99. st 9999") == {"st": ("day", 3)}  # where it stands alone it is still the Czech day


# ---------------------------------------------------------------- ISO week dates (G05)


def test_iso_week_dates_are_days_and_a_week_alone_is_its_monday(con):
    weeks = [(2026, 11, 3), (2026, 1, 1), (2026, 53, 4), (2025, 52, 7), (2021, 1, 5), (2020, 53, 1)]
    out = infer_all(con, {"week": [f"{y}-W{w:02d}-{d}" for y, w, d in weeks] + ["2026-W11", "2027-W01"],
                          "packed": [f"{y}W{w:02d}{d}" for y, w, d in weeks] + ["2026W111", "2027W011"]})  # fmt: skip
    expected = [D.fromisocalendar(*week) for week in weeks] + [D.fromisocalendar(2026, 11, 1), D.fromisocalendar(2027, 1, 1)]
    for name in ("week", "packed"):
        spec = out["types"][name]
        assert spec["to"] == "date" and read(con, name, spec) == expected, spec
        same_in_pandas(con, name, spec)
    note = next(note for note in out["notes"] if note["col"] == "week" and note["kind"] == "week_dates")
    assert note["rows"] == 8 and note["level"] == "note"


def test_a_week_the_year_does_not_have_is_blank(con):
    load(con, {"w": ["2025-W53-1", "2026-W53-1", "2026-W54-1", "2026-W00-1", "2026-W10-8"]})
    spec = {"to": "date", "formats": ["%G-W%V-%u"]}
    assert read(con, "w", spec) == [None, D.fromisocalendar(2026, 53, 1), None, None, None]
    same_in_pandas(con, "w", spec)


# ---------------------------------------------------------------- month and day names of 14 more languages (G07)

MONTHS = {  # language: the twelve month names as dates write them (genitive where the language writes one)
    "ru": ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"],
    "uk": ["січня", "лютого", "березня", "квітня", "травня", "червня", "липня", "серпня", "вересня", "жовтня", "листопада", "грудня"],
    "el": ["Ιανουαρίου", "Φεβρουαρίου", "Μαρτίου", "Απριλίου", "Μαΐου", "Ιουνίου", "Ιουλίου", "Αυγούστου", "Σεπτεμβρίου",
           "Οκτωβρίου", "Νοεμβρίου", "Δεκεμβρίου"],
    "ro": ["ianuarie", "februarie", "martie", "aprilie", "mai", "iunie", "iulie", "august", "septembrie", "octombrie",
           "noiembrie", "decembrie"],
    "hu": ["január", "február", "március", "április", "május", "június", "július", "augusztus", "szeptember", "október",
           "november", "december"],
    "id": ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November",
           "Desember"],
    "hi": ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर"],
    "he": ["ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני", "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר"],
    "ar": ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"],
    "th": ["มกราคม", "กุมภาพันธ์", "มีนาคม", "เมษายน", "พฤษภาคม", "มิถุนายน", "กรกฎาคม", "สิงหาคม", "กันยายน", "ตุลาคม",
           "พฤศจิกายน", "ธันวาคม"],
}  # fmt: skip
YEAR = [D(2026, month, 1 + (month * 7) % 27) for month in range(1, 13)]


@pytest.mark.parametrize("language", sorted(MONTHS))
def test_month_names_of_more_languages_in_dates(con, language):
    names = MONTHS[language]
    cells = [f"{d.day} {names[d.month - 1]} {d.year}" for d in YEAR]
    spec, values = typed(con, {"d": cells})["d"]
    assert spec["to"] == "date" and values == YEAR, spec
    same_in_pandas(con, "d", spec)


def test_names_of_several_words_or_with_points_inside_are_one_name(con):
    """Thai abbreviations (มี.ค.), Vietnamese month words (tháng ba), Levantine Arabic months (تشرين الثاني)."""
    th = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
    vi = ["một", "hai", "ba", "tư", "năm", "sáu", "bảy", "tám", "chín", "mười", "mười một", "mười hai"]
    levant = ["كانون الثاني", "شباط", "آذار", "نيسان", "أيار", "حزيران", "تموز", "آب", "أيلول", "تشرين الأول", "تشرين الثاني", "كانون الأول"]
    out = typed(con, {
        "th": [f"{d.day} {th[d.month - 1]} {d.year}" for d in YEAR],
        "vi": [f"{d.day} tháng {vi[d.month - 1]} {d.year}" for d in YEAR],
        "levant": [f"{d.day} {levant[d.month - 1]} {d.year}" for d in YEAR],
    })  # fmt: skip
    for name, (spec, values) in out.items():
        assert spec["to"] == "date" and values == YEAR, (name, spec)
        same_in_pandas(con, name, spec)


def test_the_word_module_holds_fourteen_more_languages():
    words = lw.table()
    new = ("ja", "zh", "ko", "hi", "ru", "uk", "ar", "he", "el", "ro", "hu", "id", "vi", "th")
    assert set(new) <= set(lw.LANGUAGES)
    for language in new:
        for table in (lw.YES_NO, lw.BLANKS, lw.TOTALS, lw.MONTHS, lw.WEEKDAYS):
            assert language in table, (language, table is lw.MONTHS)
        assert len(lw.MONTHS[language]) == 12 and len(lw.WEEKDAYS[language]) == 7
        for number, forms in enumerate(lw.MONTHS[language], start=1):
            assert any(words.months.get(lw.norm(form)) == number for form in forms), (language, forms)
        for number, forms in enumerate(lw.WEEKDAYS[language], start=1):
            assert any(words.weekdays.get(lw.norm(form)) == number for form in forms), (language, forms)
    assert not words.yes & words.no
    assert {"итого", "合計", "합계", "összesen", "סה\"כ", "รวม"} <= set(words.totals)
    assert {"н/д", "該当なし", "nincs adat"} <= set(words.blanks)
    # accents of Latin, Greek and Cyrillic go; the marks of other scripts are part of their letters
    assert lw.fold("Όχι") == "οχι" and lw.fold("Sâmbătă") == "sambata"
    assert lw.fold("ไม่") != lw.fold("ไม้") and lw.fold("हाँ") == "हाँ"


# ---------------------------------------------------------------- yes / no of more languages, never by accident (G07)

YES_NO = {  # language: (yes, no) as a column writes them
    "ja": ("はい", "いいえ"), "zh": ("是", "否"), "ko": ("예", "아니요"), "hi": ("हाँ", "नहीं"), "ru": ("Да", "Нет"),
    "uk": ("так", "ні"), "ar": ("نعم", "لا"), "he": ("כן", "לא"), "el": ("ΝΑΙ", "ΌΧΙ"), "ro": ("Da", "Nu"),
    "hu": ("igen", "nem"), "id": ("Ya", "Tidak"), "vi": ("Có", "Không"), "th": ("ใช่", "ไม่ใช่"),
}  # fmt: skip


@pytest.mark.parametrize("language", sorted(YES_NO))
def test_yes_no_words_of_more_languages(con, language):
    yes, no = YES_NO[language]
    flags = [True, False, False, True, True, False, None, True]
    spec, values = typed(con, {"flag": [None if f is None else yes if f else no for f in flags]})["flag"]
    assert spec == {"to": "bool"} and values == flags
    same_in_pandas(con, "flag", spec)


def test_names_and_labels_never_become_yes_no(con):
    """A column needs a yes and a no word of one language: a word alone, or words of two languages, stay text."""
    out = infer_all(con, {
        "lang": ["da", "da", "da", "da", "da", None],  # Danish rows: a language code, Romanian "yes"
        "given": ["Salah", "Ahmad", "Ya", "Siti", "Budi", "Ya"],  # names, one of them Indonesian "yes", one "false"
        "firm": ["Co", "Co", "Co", "Co", "Ltd", "Co"],  # "co" is Vietnamese "có" without its accent
        "greek": ["nu", "nu", "xi", "nu", "nu", "nu"],  # letter names; "nu" is Romanian "no"
        "mixed": ["da", "nein", "da", "nein", "da", "nein"],  # Romanian yes, German no
        "wood": ["ไม้", "ไม้", "ไม้", "ไม้สัก", "ไม้", "ใช่"],  # Thai "wood" is not "not" (ไม่) without its tone mark
        "danish": ["igen", "igen", "igen", "igen", "igen", "igen"],  # Danish "again", Hungarian "yes"
        "status": ["是", "是", "是", "是", "是", "是"],  # one Chinese word alone
    })  # fmt: skip
    assert {name for name, spec in out["types"].items() if spec["to"] != "text"} == set()
    assert not any(note["kind"] == "mostly" for note in out["notes"] if note["col"] != "given")


def test_the_users_own_words_pair_with_any_language(con, tmp_path):
    path = tmp_path / "words.json"
    path.write_text(json.dumps({"yes": ["jup"], "no": ["nöö"], "ordinals": ["ten"], "date_marked": ["%dd %mm %Yy"]}), encoding="utf-8")
    try:
        lw.reload(path)
        tp.refresh_words()
        out = typed(con, {"own": ["jup", "nöö", "jup"], "with_en": ["jup", "no", "no"], "marked": ["25d 3m 2026y", "1d 12m 2025y", "9d 1m 2026y"]})
        assert out["own"] == ({"to": "bool"}, [True, False, True])
        assert out["with_en"] == ({"to": "bool"}, [True, False, False])
        assert out["marked"][1] == [D(2026, 3, 25), D(2025, 12, 1), D(2026, 1, 9)]
        assert "ten" in lw.table().ordinals
    finally:
        lw.reload()
        tp.refresh_words()
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"date_marked": ["%Y年%m月"]}), encoding="utf-8")
    with pytest.raises(lw.WordsFileError, match="%Y, %m and %d"):
        lw.reload(bad)
    lw.reload()
    tp.refresh_words()
