"""How text becomes a typed value: the one place that knows (SPEC 6).

Public API
----------
parse_sql(col_sql, spec) -> str
    A SQL expression that turns the VARCHAR expression `col_sql` into the type of `spec`:
    "text" -> VARCHAR, "int" -> BIGINT, "decimal" -> DOUBLE, "bool" -> BOOLEAN, "date" -> DATE,
    "datetime" -> TIMESTAMP (never WITH TIME ZONE). Text that is not written the way the spec says
    gives a blank (SQL NULL), never an error, whatever the text is. White space around a value is
    ignored (also non-breaking and zero-width characters). `col_sql` must be VARCHAR: this module
    reads text as people write it, so a column that is typed already is better converted with a
    plain cast than cast to VARCHAR and read back (a DOUBLE prints as 1e+20, which is no number
    here). `col_sql` is pasted several times, so pass a column reference or a cheap expression.
fits_sql(col_sql, spec) -> str
    Boolean SQL, never blank itself: true exactly where `parse_sql` gives a value (for "text":
    where the cell says something). A blank cell and a blank word never fit.
blank_sql(col_sql, spec=None) -> str
    Boolean SQL, never blank itself: the cell is missing, only white space, or one of the spec's
    blank words. A stray cell is one where neither `fits_sql` nor `blank_sql` holds.

A bad spec (unknown "to", a date format this module cannot check) raises `UserError` with a plain
sentence when the SQL is built, never when it runs.

TypeSpec (a plain name such as "int" stands for {"to": "int"}):
    {"to": "text" | "int" | "decimal" | "bool" | "date" | "datetime",
     "clean": bool          numbers: currency signs and codes ($ US$ R$ € ₩ kr zł EUR ...), thousands separators
                            (Indian 1,23,456 too), single spaces, (12) and 12- for -12, and for decimals the 1.23E+11 form,
     "currencies": [code]   numbers with `clean`: ISO 4217 codes beyond the usual ones (USD EUR GBP CAD MXN AUD JPY
                            CNY CHF INR BRL) that the column writes, such as "SEK"; infer.py names them,
     "percent": bool        numbers: "45%" is 0.45; a cell without the sign is taken as it is,
     "multipliers": bool    numbers: 1.5K, 2M / 2MM, 3B / 3bn,
     "decimal_comma": bool  numbers: 1.234,56 instead of 1,234.56,
     "formats": [strptime]  dates: tried in this order; default `default_formats(day_first)`. A format
                            ending in %z also takes a time zone after the time and reads the moment as UTC
                            (an offset, an abbreviation of the tz database with one meaning, a name of "zones"),
     "month_names": {word: 1-12}, "day_names": {word: 1-7}
                            dates with %b %B %a %A: month and day names of other languages ("märz": 3), read
                            as their English names; infer.py lists the ones a column uses,
     "zones": {abbreviation: minutes east of UTC | zone name: "tz"}
                            settles abbreviations of several meanings ("PST": -480) and names Europe/Berlin,
     "day_first": bool      dates without "formats": 3/4/2026 is 3 April instead of March 4,
     "excel_serial": bool   dates: a spreadsheet day number (46096 or 46096.75) is a date as well,
     "unix": "s" | "ms"     dates: a count of seconds (1773576000) or of milliseconds (1773576000000) since
                            1970-01-01 00:00 UTC is a date as well, read as the UTC clock time; 1900 to 2100,
     "blanks": [text]       these words (any case) are blank, in every family,
     "scripts": bool        numbers and dates: digits of any script (٣ ３ ३ ๓ ...) and full-width marks (．－：)
                            are read as well (app/scripts.py); infer.py sets it for a column that writes them,
                            the page's Cast type for every number. Without the key, dates without "formats"
                            read them too; `false` turns it off,
     "currency": sign       numbers: the one currency the column's cells name, as written most ("$", "€", "kr", "CHF");
                            infer.py writes it, the page shows it (money-columns.js); changes nothing here,
     "id": true}            carried along for text that is an identifier; changes nothing here.

Digits of other scripts (SPEC 48): "١٢٫٥", "１２．５", "१२.५" are 12.5 under "scripts"; the Arabic
decimal sign ٫ is a decimal sign and the Arabic group mark ٬ a group mark whatever "decimal_comma"
says; full-width ． and ， are as ambiguous as . and , are. Shapes write a digit of any script as 9.

What counts as a number is decided by the way it is written, never by TRY_CAST alone: DuckDB
reads '12.7' as the whole number 13 and takes '1e3', '0x1F', 'nan' and '1_000' for numbers. Here
"int" takes an optional sign and up to 18 digits (15 with `clean`, which also takes 1,234.00);
"decimal" up to 15 digits before the point; '-0.00' is 0. Percent and K / M endings are exact
(12.3% is 0.123, 1.1M is 1100000). Dates: the parts %Y %y %m %d %j %H %I %M %S %f %g %n %b %B
%a %A %p %% (and %-d style), a trailing %z; years must be written 1900-2100 with four digits
under %Y ('3/15/26' is not the year 26), %y takes two digits; a day that does not exist is
blank. ISO 8601 week dates: %G (the week's year) %V (its week, two digits) %u (its day, 1 = Monday);
"2026-W11-3" is 2026-03-11 and a week without its day ("2026-W11") is its Monday; a week the year
does not have (2025-W53) is blank. In a format with a month name, the day may carry an ordinal
ending of app/locale_words.py ("1st", "1er", "1º"); a day name in brackets after the date
("2026年3月25日(水)", "25.03.2026 (Wed)") is written "(%a)" and is not checked against the date.
Numeric dates of other countries come from rules, not a list: year-month-day with the markers of
locale_words.DATE_MARKED (2026年3月25日, 2026년 3월 25일), points with spaces and a point after the
day (2026. 3. 25., 25. 3. 2026), the year first before a month name (2026. március 25.). yes/no: the yes and no words of app/locale_words.py (ja / nein, oui / non, sí / no, tak / nie, evet /
hayır ... and y t 1 j s o a / n f 0), any case, accents or none; compiled with list_contains, never an IN list.

Shapes
------
The same patterns, compiled for Python, classify the *shape* of a value: its text with every
digit written as 9. A column of a million cells has a handful of shapes, which is how infer.py
types a whole column without sampling and how readers.py tells a header row from a data row.
Patterns therefore never name a particular digit, except the year range that only SQL checks.

    shape_sql(col_sql) / shape_of(text)       the shape, in SQL and in Python
    number_pattern(...) / number_shape(core)  the pattern of a number / what a shape needs to be one
    is_digits(core)                           digits only
    date_candidates(core)                     the date formats a shape could be (DATE_LAYOUTS x TIME_LAYOUTS)
    default_formats(day_first) / has_time(fmt)
    kind_of(text)                             "blank" | "number" | "date" | "text" for one cell
    is_blank_word(text)                       NA, N/A, -, ... (BLANK_WORDS)
    WHITE, BLANK_WORDS, TRUE_WORDS, FALSE_WORDS, YES_NO_WORDS, SERIAL_LIKELY, CURRENCY_PATTERN, SQUASHED,
    AMBIGUOUS_PARTS, ZONE_PATTERN             the characters, words and patterns the rules above are made of
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any

from app import locale_words as lw
from app import scripts as sc
from app.config import limits
from app.errors import UserError
from app.sqlutil import lit

FAMILIES = ("text", "int", "decimal", "bool", "date", "datetime")

NBSP = "\N{NO-BREAK SPACE}"
NARROW_NBSP = "\N{NARROW NO-BREAK SPACE}"
ZERO_WIDTH = "\N{ZERO WIDTH SPACE}\N{ZERO WIDTH NON-JOINER}\N{ZERO WIDTH JOINER}\N{ZERO WIDTH NO-BREAK SPACE}"
WHITE = " \t\r\n" + NBSP + "\N{FIGURE SPACE}" + NARROW_NBSP + ZERO_WIDTH  # ignored around a value
_W = f"[{WHITE}]*"

# The words below come from app/locale_words.py (14 languages and the user's AUGER_WORDS file);
# `refresh_words()` builds them again after locale_words.reload().
BLANK_WORDS: tuple[str, ...] = ()  # cells that say "nothing here" (compared without case); SPEC 6
TRUE_WORDS: tuple[str, ...] = ()  # read as yes when a column is Yes/No: long forms of every language and y t 1 j s o a
FALSE_WORDS: tuple[str, ...] = ()
YES_NO_WORDS: frozenset[str] = frozenset()  # what a column must say to be found as Yes/No: long forms and y / n

SERIAL_FIRST, SERIAL_END = 2, 73416  # spreadsheet day numbers of 1900-01-01 and of the day after 2100-12-31
UNIX = {"s": 1000, "ms": 1}  # how a count since 1970 is written: the milliseconds in one of its steps
UNIX_FIRST, UNIX_END = -2208988800000, 4133980800000  # milliseconds since 1970 of 1900-01-01 and of 2101-01-01


def serial_likely() -> tuple[int, int]:
    """The spreadsheet day numbers a date column plausibly holds: AUGER_SERIAL_FIRST_YEAR-01-01 to
    AUGER_SERIAL_LAST_YEAR-12-31 (1990 to 2050 unless set)."""
    import datetime as _dt

    start = _dt.date(1899, 12, 30)
    first, last = int(limits.SERIAL_FIRST_YEAR), int(limits.SERIAL_LAST_YEAR)
    return (_dt.date(first, 1, 1) - start).days, (_dt.date(max(first, last), 12, 31) - start).days


SERIAL_LIKELY = serial_likely()  # (32874, 55153) with the defaults; read serial_likely() for the setting in force

_DIGITS, _NINES = "0123456789", "9999999999"
_TO_SHAPE = str.maketrans(_DIGITS, _NINES)
_PLAIN = "auger_text"  # the name a value read with digits of any script is bound to inside the SQL of parse_sql


def reads_scripts(spec: dict) -> bool:
    """True when a spec reads digits of any script: its "scripts" (infer.py sets it for a column that writes them,
    the page's Cast type for every number), or, without one, a date spec without "formats" (the usual ones).

    Not implied for numbers: the reading costs about 1.6 ms of query planning per column, which a table of
    thousands of plain number columns would pay for nothing."""
    said = spec.get("scripts")
    if said is not None:
        if not isinstance(said, bool):
            raise UserError('"scripts" is true or false.')
        return said
    return spec["to"] in ("date", "datetime") and not spec.get("formats")


def _bound(x: str, spec: dict, build: Any) -> str:
    """`build(text)` for the text `x`, read with digits of any script as 0-9 when the spec says so: the plain text
    is worked out once per cell and bound to a name inside a one-element list (DuckDB has no LET)."""
    if not reads_scripts(spec):
        return build(x)
    return f"list_transform([{sc.plain_sql(x)}], lambda {_PLAIN}: {build(_PLAIN)})[1]"


# ---------------------------------------------------------------- numbers

ARABIC_DECIMAL, ARABIC_GROUP = sc.ARABIC_DECIMAL, sc.ARABIC_GROUP  # ٫ is a decimal sign, ٬ a group mark, in any column
_SEPARATORS = " " + NBSP + NARROW_NBSP + "'\N{RIGHT SINGLE QUOTATION MARK}" + ARABIC_GROUP  # between thousands, besides , or .
_SPACE = f"[ {NBSP}{NARROW_NBSP}]"  # one space inside a number: plain, non-breaking or narrow
_DASHES = "-\N{MINUS SIGN}\N{EN DASH}"  # hyphen, minus sign, en dash: all written for "negative"
_MINUS = f"[{_DASHES}]"
_SIGN = f"[{_DASHES}+]"
_LEGACY_CODES = "USD|CAD|MXN|EUR|GBP|AUD|JPY|CNY|CHF|INR|BRL"  # read in any case ("12 usd"); other codes in capitals
LEGACY_CODES = tuple(_LEGACY_CODES.split("|"))
_DOLLARS = "US|CA|C|A|AU|NZ|HK|S|R|MX"  # US$ CA$ NZ$ R$ ...: letters written before a dollar sign
_CURRENCY = ""  # one currency sign or code, as `clean` takes it before or after a number (set by refresh_words)
CURRENCY_PATTERN = ""  # ... with every ISO 4217 code: what a column may be written in (infer.py)
_CURRENCY_SQL = ""  # ... without the codes beyond the usual ones: what parse_sql takes unless the spec names more
_CURRENCY_RE: re.Pattern | None = None
SIGNS = ""  # the currency signs of Unicode (category Sc) that name a currency, as one character class


def _currency_signs() -> str:
    """Every character of the Unicode category Sc (currency symbols), less the signs of a hundredth (¢)."""
    import sys
    import unicodedata

    found = [chr(code) for code in range(sys.maxunicode + 1) if unicodedata.category(chr(code)) == "Sc"]
    return "".join(sign for sign in found if sign not in lw.SUBUNIT_SIGNS)


def _currency_pattern(words: lw.Words, signs: str, codes: bool) -> str:
    """One currency mark: a sign (Sc), letters before a dollar sign, a letter sign (kr, zł), the codes read
    in any case, and with `codes` every other ISO 4217 code (in capitals)."""
    letters = "|".join(re.escape(sign) for sign in words.currency_signs)
    others = "|".join(sorted(code for code in words.currency_codes if code not in _LEGACY_CODES.split("|")))
    return f"(?:(?:{_DOLLARS})\\$|[{re.escape(signs)}]|{letters}|(?i:{_LEGACY_CODES}){'|' + others if codes else ''})"


def currency_marks(text: str) -> list[str]:
    """The currency marks written in a text (signs, letter signs, codes), as `CURRENCY_PATTERN` finds them."""
    return [found[0] for found in _CURRENCY_RE.finditer(text)] if _CURRENCY_RE else []


def _money(spec: dict) -> str:
    """The currency marks parse_sql takes for a spec: the usual ones (`_CURRENCY_SQL`) and the other ISO
    4217 codes or letters the spec names in "currencies" (set by infer.py for the codes its column uses)."""
    extra = spec.get("currencies") or []
    if not isinstance(extra, (list, tuple)) or len(extra) > 50 or not all(
        isinstance(mark, str) and 0 < len(mark) <= 8 and not any(ch.isdigit() for ch in mark) for mark in extra
    ):
        raise UserError('"currencies" must be a list of currency signs or codes such as "SEK".')
    marks = "|".join(re.escape(mark) for mark in sorted(set(extra), key=lambda mark: (-len(mark), mark)))
    return f"(?:{_CURRENCY_SQL}|{marks})" if marks else _CURRENCY_SQL


def refresh_words() -> None:
    """Build the word lists and the patterns made of them again (after locale_words.reload())."""
    global BLANK_WORDS, TRUE_WORDS, FALSE_WORDS, YES_NO_WORDS, _CURRENCY, CURRENCY_PATTERN, SIGNS, _ZONE, ZONE_PATTERN
    global _CURRENCY_SQL, _CURRENCY_RE, _ZONE_TAIL
    words = lw.table()
    BLANK_WORDS = words.blanks
    TRUE_WORDS = tuple(sorted(words.yes | words.short_yes))
    FALSE_WORDS = tuple(sorted(words.no | words.short_no))
    YES_NO_WORDS = frozenset(words.yes | words.no | {"y", "n"})
    SIGNS = SIGNS or _currency_signs()
    _CURRENCY = CURRENCY_PATTERN = _currency_pattern(words, SIGNS, codes=True)
    _CURRENCY_SQL = _currency_pattern(words, SIGNS, codes=False)
    _CURRENCY_RE = re.compile(CURRENCY_PATTERN)
    abbreviations = "|".join(re.escape(name) for name in zone_abbreviations())
    _ZONE = f"(?:Z| ?{_ZONE_NUMBER}| (?:{abbreviations})| {_ZONE_NAME})"
    ZONE_PATTERN = f"(?:[0-9]|[AaPp][Mm])({_ZONE}){_W}$"
    _ZONE_TAIL = f"(?:[0-9]|[AaPp][Mm])({_ZONE}{_W})$"
    for cached in (_number_re, number_shape, date_candidates, _layout_res, _format, _word_layouts, _phrase_re,
                   _ordinal_pattern, _bracket_days, _bracket_re):  # fmt: skip
        cached.cache_clear()


_MULTIPLIER = "(?:[kK]|MM|M|B|bn|Bn|BN)"
_POWERS = {"k": "e3", "K": "e3", "MM": "e6", "M": "e6"}  # the ending of 1.5K as the power of ten it stands for; else e9
_EXPONENT = "(?:[eE][+-][0-9]{1,2})"
_NEGATIVE = f"^[^0-9]*[{_DASHES}(]|{_MINUS}{_W}$"  # a minus or an opening bracket before the digits, or a minus after
SQUASHED = "[0-9](?:[.,][0-9]+)?[eE][+-][0-9]{1,2}"  # 1.23E+11: what a spreadsheet makes of a long number


def _body(clean: bool, comma: bool, fraction: bool = True) -> str:
    """The digits of a number: optional thousands groups (clean only) and a decimal part (after the
    column's decimal sign or the Arabic one, ٫)."""
    mark = f"[{',' if comma else '.'}{ARABIC_DECIMAL}]"
    digits = "[0-9]{1,15}"
    if clean:
        group = f"[{'.' if comma else ','}{_SEPARATORS}]"
        lakh = "" if comma else "|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3}"  # Indian grouping: 1,23,456 and 12,34,56,789
        digits = f"(?:[0-9]{{1,3}}(?:{group}[0-9]{{3}})+{lakh}|[0-9]{{1,15}})"
    return f"(?:{digits}(?:{mark}[0-9]*)?|{mark}[0-9]+)" if fraction else digits


def _dressed(core: str, money: str | None = None) -> str:
    """The digits `core` with what `clean` allows around them: a sign, a currency, brackets, a minus after."""
    gap, money = f"{_SPACE}?", money or _CURRENCY
    signed = f"(?:{_SIGN}{gap})?(?:{money}{gap})?{core}(?:{gap}{money})?"
    sign_after_money = f"{money}{gap}{_SIGN}{gap}{core}"
    bracketed = f"\\({gap}(?:{money}{gap})?{core}(?:{gap}{money})?{gap}\\)"
    minus_last = f"(?:{money}{gap})?{core}(?:{gap}{money})?{gap}{_MINUS}"
    return f"(?:{signed}|{sign_after_money}|{bracketed}|{minus_last})"


def number_pattern(
    *,
    clean: bool = False,
    percent: bool = False,
    multipliers: bool = False,
    decimal_comma: bool = False,
    fraction: bool = True,
    money: str | None = None,
) -> str:
    """The pattern (no anchors, no white space around it) of one number written under these options.

    Plain: an optional sign, up to 15 digits, a decimal part. `clean` adds currency signs and codes,
    thousands separators, single spaces, (12) and 12- for negatives and the 1.23E+11 form;
    `percent` a trailing %; `multipliers` a K / M / B ending (a number has one such ending at
    most); `fraction=False` forbids decimals. `money` is the pattern of one currency mark (default:
    every sign and ISO 4217 code, `CURRENCY_PATTERN`).
    """
    endings = [_EXPONENT] if clean and fraction else []
    endings += [_MULTIPLIER] if multipliers else []
    endings += [f"{_SPACE}?%"] if percent else []
    core = _body(clean, decimal_comma, fraction) + (f"(?:{'|'.join(endings)})?" if endings else "")
    return _dressed(core, money) if clean else f"[+-]?{core}"


def _number_sql(x: str, spec: dict) -> str:
    """The whole number or decimal a text holds, blank when it is not written as one (digits of any
    script too when the spec reads them: `reads_scripts`)."""
    return _bound(x, spec, lambda text: _number_text_sql(text, spec))


def _number_text_sql(x: str, spec: dict) -> str:
    whole = spec["to"] == "int"
    clean, percent, multipliers, comma = (
        bool(spec.get(key)) for key in ("clean", "percent", "multipliers", "decimal_comma")
    )
    if not (clean or percent or multipliers):
        pattern = "[+-]?[0-9]{1,18}" if whole else number_pattern(decimal_comma=comma)
        text = f"regexp_extract({x}, {lit(f'^{_W}({pattern}){_W}$')}, 1)"
        if whole:
            return f"TRY_CAST({text} AS BIGINT)"
        text = f"translate({text}, {lit((',' if comma else '') + ARABIC_DECIMAL)}, {lit('..' if comma else '.')})"
        return f"(TRY_CAST({text} AS DOUBLE) + 0.0)"  # + 0.0: '-0.00' is zero, not minus zero

    def fits(pattern: str) -> str:
        return f"regexp_full_match({x}, {lit(_W + pattern + _W)})"

    def digits_of(pattern: str) -> str:
        """The first run of digits in the cell, a minus put in front, as text DuckDB casts exactly.
        The point after a letter (the sign "Rs." in "Rs.1,234") is taken away first, so it is not read as ".1"."""
        found = f"regexp_extract(regexp_replace({x}, '\\pL\\.', '', 'g'), {lit(pattern)})"
        if comma:  # thousands separators are dropped; the decimal comma (and ٫) becomes a point
            found = f"translate({found}, {lit(',' + ARABIC_DECIMAL + '.' + _SEPARATORS)}, '..')"
        else:
            found = f"translate({found}, {lit(ARABIC_DECIMAL + ',' + _SEPARATORS)}, '.')"
        return f"CASE WHEN regexp_matches({x}, {lit(_NEGATIVE)}) THEN '-' ELSE '' END || {found}"

    money = _money(spec)
    if whole and not (percent or multipliers):  # whole by the way it is written: 1,234 or 1,234.00
        digits = _body(True, comma, fraction=False)
        zeros = f"(?:[{',' if comma else '.'}{ARABIC_DECIMAL}]0*)?"
        return f"CASE WHEN {fits(_dressed(digits + zeros, money))} THEN TRY_CAST({digits_of(digits)} AS BIGINT) END"
    text = digits_of(_body(clean, comma) + (f"{_EXPONENT}?" if clean else ""))
    if multipliers:  # 1.5K is cast as 1.5e3: exact, where 1.5 * 1000 need not be
        # the ending is read with what may follow it, as the whole pattern does: 5M MXN is millions, 5MXN is not
        after = f"(?:{_SPACE}?%)?" if percent else ""
        after += f"(?:{_SPACE}?{money})?{_SPACE}?[{_DASHES})]?" if clean else ""
        ending = f"regexp_extract({x}, {lit(f'{_body(clean, comma)}({_MULTIPLIER}?){after}{_W}$')}, 1)"
        powers = " ".join(f"WHEN {lit(letter)} THEN {lit(power)}" for letter, power in _POWERS.items())
        text += f" || CASE {ending} WHEN '' THEN '' {powers} ELSE 'e9' END"
    if percent:
        text += f" || CASE WHEN contains({x}, '%') THEN 'e-2' ELSE '' END"
    pattern = number_pattern(clean=clean, percent=percent, multipliers=multipliers, decimal_comma=comma, money=money)
    number = f"CASE WHEN {fits(pattern)} THEN TRY_CAST({text} AS DOUBLE) + 0.0 END"
    if not whole:
        return number
    return f"CASE WHEN ({number}) = floor({number}) AND abs({number}) < 9.0e15 THEN CAST({number} AS BIGINT) END"


@lru_cache(maxsize=None)
def _number_re(clean: bool, percent: bool, multipliers: bool, comma: bool, fraction: bool) -> re.Pattern:
    return re.compile(
        number_pattern(clean=clean, percent=percent, multipliers=multipliers, decimal_comma=comma, fraction=fraction)
    )


_SQUASHED_RE = re.compile(SQUASHED)
_DIGITS_RE = re.compile("[0-9]+")


@lru_cache(maxsize=8192)
def number_shape(core: str, decimal_comma: bool = False) -> dict | None:
    """What a shape (white space already stripped) needs to be read as a number, or None if it is not one.

    {"whole": it is written without a decimal part, percent sign, K/M ending or exponent,
    "clean", "percent", "multipliers": the options it requires, "squashed": it is written like 1.23E+11}.
    """
    if "9" not in core or not _number_re(True, True, True, decimal_comma, True).fullmatch(core):
        return None
    return {
        "whole": bool(_number_re(True, False, False, decimal_comma, False).fullmatch(core)),
        "clean": not _number_re(False, True, True, decimal_comma, True).fullmatch(core),
        "percent": "%" in core,
        "multipliers": not _number_re(True, True, False, decimal_comma, True).fullmatch(core),
        "squashed": bool(_SQUASHED_RE.fullmatch(core)),
    }


def is_digits(core: str) -> bool:
    """True for text made of digits only, of any length (an identifier or a whole number)."""
    return bool(_DIGITS_RE.fullmatch(core))


# ---------------------------------------------------------------- dates and times

_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
_MONTH_NAMES = "january|february|march|april|may|june|july|august|september|october|november|december"
_DAYS = "mon|tue|wed|thu|fri|sat|sun"
_DAY_NAMES = "monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_YEAR = "(?:19[0-9]{2}|20[0-9]{2}|2100)"  # the %Y trap: DuckDB reads '26' as the year 26; the text must say 1900-2100
_DIRECTIVES = {  # every strptime part this module can check, with the text it stands for
    "Y": "[0-9]{4}", "y": "[0-9]{2}", "m": "[0-9]{1,2}", "d": "[0-9]{1,2}", "j": "[0-9]{1,3}",
    "H": "[0-9]{1,2}", "I": "[0-9]{1,2}", "M": "[0-9]{2}", "S": "[0-9]{2}",
    "f": "[0-9]{1,6}", "g": "[0-9]{1,3}", "n": "[0-9]{1,9}",
    "b": f"(?i:{_MONTHS})", "B": f"(?i:{_MONTH_NAMES})", "a": f"(?i:{_DAYS})", "A": f"(?i:{_DAY_NAMES})",
    "p": "(?i:am|pm)", "%": "%",
    "G": "[0-9]{4}", "V": "[0-9]{2}", "u": "[0-9]",  # ISO 8601 week dates: year, week, day 1 (Monday) to 7
}  # fmt: skip
_SQL_ONLY = {"Y": _YEAR, "G": _YEAR, "u": "[1-7]"}  # what SQL checks beyond the shape (a shape writes every digit as 9)
_PACKED = {"Y": "[0-9]{4}", "m": "[0-9]{2}", "d": "[0-9]{2}", "H": "[0-9]{2}", "I": "[0-9]{2}", "j": "[0-9]{3}",
           "G": "[0-9]{4}", "V": "[0-9]{2}", "u": "[0-9]"}  # fmt: skip
_NUMERIC = frozenset("YymdjHIMSfgnGVu")  # parts written in digits: two of them side by side must have fixed widths
_WEEK = frozenset("GV")  # a format of an ISO week date
_BRACKETED_DAY = re.compile(" *[(\N{FULLWIDTH LEFT PARENTHESIS}]%[aA][)\N{FULLWIDTH RIGHT PARENTHESIS}]")
_BRACKETED_SQL = (" *[(\N{FULLWIDTH LEFT PARENTHESIS}][^)\N{FULLWIDTH RIGHT PARENTHESIS} ]{1,12}"
                  "[)\N{FULLWIDTH RIGHT PARENTHESIS}]")  # fmt: skip - what SQL and pandas drop: a day name in brackets
_UNPADDED = frozenset("dmHIMSyj")  # parts that may be written %-d: read the same way
_TIME_DIRECTIVES = frozenset("HIMSfgnp")
_ZONE = ""  # a time zone written after a time: Z, +02:00, an abbreviation of the tz database, Europe/Berlin
ZONE_PATTERN = ""  # (?:[0-9]|[AaPp][Mm])(zone)\s*$ - group 1: the time zone written after a time (set by refresh_words)
_ZONE_NUMBER = "[+-][0-9]{2}(?::?[0-9]{2})?"
_ZONE_NAME = "[A-Z][A-Za-z_]+(?:/[A-Za-z0-9_+-]+)+"  # Europe/Berlin, America/Argentina/Buenos_Aires


@lru_cache(maxsize=None)
def _zones() -> tuple[dict[str, int], tuple[str, ...], frozenset[str], dict[str, dict[int, frozenset[str]]]]:
    """From the tz database (Python's zoneinfo): (abbreviation -> minutes east of UTC, for the
    abbreviations with one meaning; every abbreviation, longest first; every zone name).

    CST, IST, PST ... mean several offsets (US Central and China, India and Ireland, US Pacific and
    the Philippines): they are known as zones but have no offset here; infer.py settles them from
    the other zones of their column (PDT next to PST) or reports them. The fourth item: abbreviation ->
    {offset: the zone names that use it so}, which is what `settle_zones` reads."""
    import datetime as _dt
    import zoneinfo

    offsets: dict[str, set[int]] = {"UTC": {0}, "GMT": {0}}
    uses: dict[str, dict[int, set[str]]] = {}
    try:
        names = frozenset(zoneinfo.available_timezones())
    except Exception:  # noqa: BLE001 - no tz database on this machine: offsets written as numbers still work
        names = frozenset()
    for name in names:
        try:
            zone = zoneinfo.ZoneInfo(name)
        except Exception:  # noqa: BLE001 - a broken entry of the database
            continue
        for month in (1, 7):
            moment = _dt.datetime(2026, month, 15, 12, tzinfo=zone)
            abbreviation, offset = moment.tzname(), moment.utcoffset()
            if abbreviation and abbreviation.isalpha() and offset is not None:
                minutes = int(offset.total_seconds() // 60)
                offsets.setdefault(abbreviation, set()).add(minutes)
                uses.setdefault(abbreviation, {}).setdefault(minutes, set()).add(name)
    single = {abbreviation: next(iter(found)) for abbreviation, found in offsets.items() if len(found) == 1}
    frozen = {abbreviation: {minutes: frozenset(zones) for minutes, zones in by.items()} for abbreviation, by in uses.items()}
    return single, tuple(sorted(offsets, key=lambda a: (-len(a), a))), names, frozen


def settle_zones(seen: Any) -> dict[str, int]:
    """Minutes east of UTC for each abbreviation in `seen` that can be settled: one meaning in the tz
    database, or one meaning shared with a zone that also writes another abbreviation of `seen`
    (PST next to PDT is US Pacific, -480; PST alone stays unsettled: the Philippines write it too).
    When the other abbreviations back two meanings (CST next to CDT: US Central and Cuba), the one
    more zones of the tz database write wins, if one does."""
    single, _, _, uses = _zones()
    seen = {name for name in seen if isinstance(name, str)}
    settled = {name: single[name] for name in seen if name in single}
    for name in seen - set(settled):
        by_offset = uses.get(name) or {}
        backed = {
            minutes: len(zones) for minutes, zones in by_offset.items()
            if any(zones & other_zones for other in seen - {name} for other_zones in (uses.get(other) or {}).values())
        }  # fmt: skip
        most = sorted(backed.items(), key=lambda item: -item[1])
        if len(most) == 1 or len(most) > 1 and most[0][1] > most[1][1]:
            settled[name] = most[0][0]
    return settled


def zone_offsets() -> dict[str, int]:
    """Abbreviation -> minutes east of UTC, for the abbreviations of the tz database with one meaning."""
    return dict(_zones()[0])


def zone_abbreviations() -> tuple[str, ...]:
    """Every abbreviation of the tz database (CST and the other ambiguous ones included)."""
    return _zones()[1]


def is_zone_name(text: str) -> bool:
    """True for a zone name of the tz database (Europe/Berlin)."""
    return text in _zones()[2]


DATE_LAYOUTS = (  # (strptime, which part comes first when the layout can be read two ways)
    ("%Y-%m-%d", None), ("%Y/%m/%d", None), ("%Y.%m.%d", None),
    ("%m/%d/%Y", "mdy"), ("%d/%m/%Y", "dmy"), ("%m-%d-%Y", "mdy"), ("%d-%m-%Y", "dmy"),
    ("%m.%d.%Y", "mdy"), ("%d.%m.%Y", "dmy"),
    ("%m/%d/%y", "mdy"), ("%d/%m/%y", "dmy"), ("%m-%d-%y", "mdy"), ("%d-%m-%y", "dmy"),
    ("%m.%d.%y", "mdy"), ("%d.%m.%y", "dmy"),
    ("%d-%b-%Y", None), ("%d %b %Y", None), ("%d-%b-%y", None), ("%d %b %y", None), ("%d/%b/%Y", None),
    ("%d %B %Y", None), ("%d-%B-%Y", None),
    ("%b %d, %Y", None), ("%b %d %Y", None), ("%B %d, %Y", None), ("%B %d %Y", None), ("%b-%d-%Y", None),
    ("%A, %B %d, %Y", None), ("%a, %d %b %Y", None),
    # month and day names of other languages, read once they are put in English (15. März 2026, 15 de marzo de 2026;
    # the words between the parts, "de" and "of", come from locale_words.DATE_LINKS: `_word_layouts`)
    ("%d. %b %Y", None), ("%d %b, %Y", None), ("%d.%b.%Y", None),
    ("%a, %d. %b %Y", None), ("%a %d. %b %Y", None), ("%a %d %b %Y", None),
    ("%Y%m%d", None),
    # points with spaces, a point after the last part (Korean, Hungarian, Czech, Slovak: 2026. 3. 25., 25. 3. 2026)
    ("%Y. %m. %d.", None), ("%Y. %m. %d", None), ("%Y.%m.%d.", None), ("%m. %d. %Y", "mdy"), ("%d. %m. %Y", "dmy"),
    # the year first before a month name (Hungarian 2026. március 25., 2026-Mar-25)
    ("%Y. %b %d.", None), ("%Y. %b. %d.", None), ("%Y. %b %d", None), ("%Y %b %d", None), ("%Y-%b-%d", None),
    # ISO 8601 week dates: 2026-W11-3, 2026W113, and a week alone (2026-W11: its Monday)
    ("%G-W%V-%u", None), ("%GW%V%u", None), ("%G-W%V", None), ("%GW%V", None),
)  # fmt: skip


@lru_cache(maxsize=None)
def _word_layouts() -> tuple[tuple[str, str | None], ...]:
    """The layouts made of words of app/locale_words.py: numeric dates with markers (DATE_MARKED; a marker of
    one letter with spaces around it or none) and month-name dates with the words between their parts (DATE_LINKS)."""
    words = lw.table()
    found: list[tuple[str, str | None]] = []
    for template in words.date_marked:
        tokens = re.split("(%[YmdGVu])", template)  # literals at even places, parts at odd places
        if all(len(literal.strip()) <= 1 for literal in tokens[::2]):  # markers of one letter: spacing is free
            marks = [literal.strip() for literal in tokens[::2]]
            for after, between in (("", ""), (" ", ""), (" ", " ")):  # 2026年3月25日, 2026年 3月 25日, 2026 年 3 月 25 日
                text = marks[0]
                for part, mark in zip(tokens[1::2], marks[1:]):
                    text += (after if text else "") + part + (between + mark if mark else "")
                found.append((text, None))
        else:
            found.append((template, None))
    for link in words.date_links:
        found += [(f"%d {link} %b {link} %Y", None), (f"%d {link} %b %Y", None), (f"%d {link} %b, %Y", None),
                  (f"%a, %d {link} %b {link} %Y", None), (f"%a %d {link} %b {link} %Y", None)]  # fmt: skip
    return tuple(dict.fromkeys(found))


def date_layouts() -> tuple[tuple[str, str | None], ...]:
    """Every date layout a shape is matched with: DATE_LAYOUTS and the ones made of words (`_word_layouts`)."""
    return DATE_LAYOUTS + tuple(layout for layout in _word_layouts() if layout not in DATE_LAYOUTS)
_NAMED = frozenset("bBaA")  # format parts written as words
_MONTH_EN = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_MONTH_EN_FULL = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                  "November", "December")  # fmt: skip
_DAY_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_DAY_EN_FULL = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_ENGLISH_SHORT = frozenset(word.lower() for word in (*_MONTH_EN, *_DAY_EN))  # what %b / %a read as they are
_TOKENS_SQL = "[\\pL\\pM]+\\.?|[^\\pL\\pM]+"  # a word (with a point after it) or what lies between words
_NOT_LETTER_SQL = "[^\\pL\\pM]"  # what stands around a name of several words (or with points inside) in SQL
NAMES_MAX = 400  # words one TypeSpec may name in "month_names" and "day_names" together


def is_letter(ch: str) -> bool:
    """A letter or a mark of any script (SQL's [\\pL\\pM]): the vowel signs of Devanagari and Thai belong to their word."""
    return ch.isalpha() or unicodedata.category(ch)[0] == "M"


def _tokens(text: str) -> list[str]:
    """The text cut as `_TOKENS_SQL` cuts it: words of letters and marks (with a point after them) and what lies between."""
    out, at, size = [], 0, len(text)
    while at < size:
        end = at
        if is_letter(text[at]):
            while end < size and is_letter(text[end]):
                end += 1
            end += 1 if end < size and text[end] == "." else 0
        else:
            while end < size and not is_letter(text[end]):
                end += 1
        out.append(text[at:end])
        at = end
    return out


def is_phrase(name: str) -> bool:
    """A month or day name of several words or with points inside ("tháng ba", "ม.ค.", "كانون الثاني"): it is read
    as one phrase, not word by word. A name written with digits ("3月") is never looked for: shapes write digits as 9."""
    core = name[:-1] if name.endswith(".") else name
    return not any(ch.isdigit() for ch in name) and any(not is_letter(ch) for ch in core)


@lru_cache(maxsize=None)
def _phrase_re() -> re.Pattern | None:
    words = lw.table()
    phrases = sorted({word for word in (*words.months, *words.weekdays) if is_phrase(word)}, key=lambda w: (-len(w), w))
    return re.compile("|".join(re.escape(phrase) for phrase in phrases), re.IGNORECASE) if phrases else None


def _segments(text: str) -> list[str]:
    """The text cut into the phrases of the word module (whole, with no letter right before or after them) and the
    `_tokens` of the rest."""
    out, at = [], 0
    pattern = _phrase_re()
    for match in pattern.finditer(text) if pattern else ():
        start, end = match.span()
        if start < at or (start and is_letter(text[start - 1])) or (end < len(text) and is_letter(text[end])):
            continue
        out += _tokens(text[at:start]) + [text[start:end]]
        at = end
    return out + _tokens(text[at:])


@lru_cache(maxsize=None)
def _ordinal_pattern() -> str:
    """The ending of an ordinal day (1st, 1er, 1º) of the word module, as a pattern."""
    endings = lw.table().ordinals
    return f"(?i:{'|'.join(re.escape(ending) for ending in endings)})" if endings else ""


@lru_cache(maxsize=None)
def _bracket_days() -> str:
    """A day name of any language as it is written in brackets after a date (水, 수, Wed, Mittwoch), as a pattern."""
    words = lw.table()
    names = {*words.weekdays, *words.weekday_letters, *_DAY_NAMES.split("|"), *_DAYS.split("|")}
    return f"(?i:{'|'.join(re.escape(name) for name in sorted(names, key=lambda w: (-len(w), w)))})"


@lru_cache(maxsize=None)
def _bracket_re() -> re.Pattern:
    """A day name in brackets right after a date in a shape: ( *)(open)(name)(close)."""
    return re.compile(f"( *)([(\N{FULLWIDTH LEFT PARENTHESIS}])({_bracket_days()})([)\N{FULLWIDTH RIGHT PARENTHESIS}])")
TIME_LAYOUTS = (
    "", " %H:%M", " %H:%M:%S", " %H:%M:%S.%f", "T%H:%M", "T%H:%M:%S", "T%H:%M:%S.%f",
    " %I:%M %p", " %I:%M:%S %p", " %I:%M%p", " %I:%M:%S%p",
)  # fmt: skip
AMBIGUOUS_PARTS = (  # groups: the two parts before the year (3/4/2026, 3.4.2026, 3. 4. 2026)
    f"^{_W}([0-9]{{1,2}})(?:[-/]|[.] *)([0-9]{{1,2}})(?:[-/]|[.] *)[0-9]{{2,4}}"
)


@lru_cache(maxsize=None)
def _format(fmt: str) -> tuple[str, str, str, bool]:
    """(the format without its zone marker, its pattern for SQL, its pattern for shapes, a zone may follow)."""
    zone = fmt.endswith(("%z", "%Z"))
    plain = fmt[:-2] if zone else fmt
    tokens: list[tuple[bool, str]] = []  # (is a directive, the letter or the literal character)
    position = 0
    while position < len(plain):
        if plain[position] != "%":
            tokens.append((False, plain[position]))
            position += 1
            continue
        letter = plain[position + 1 : position + 2]
        if letter == "-" and plain[position + 2 : position + 3] in _UNPADDED:
            letter, position = plain[position + 2], position + 1
        if letter not in _DIRECTIVES:
            raise UserError(
                f'The date format "{fmt}" has an unknown part: "%{letter}".',
                "Parts: %Y %m %d %H %M %S %b %p.",
            )
        tokens.append((True, letter))
        position += 2
    if not any(directive for directive, _ in tokens):
        raise UserError(f'The date format "{fmt}" names no part of a date.', "Write one such as %m/%d/%Y.")
    numbers = [directive and text in _NUMERIC for directive, text in tokens]
    packed = any(a and b for a, b in zip(numbers, numbers[1:]))  # 20260315: every part has a fixed width
    named_month = any(directive and text in "bB" for directive, text in tokens)
    ordinal = _ordinal_pattern() if named_month else ""  # 1st March, 1er mars, 1º de marzo: the day's ending
    for_sql, for_shape = [], []
    for at, (directive, text) in enumerate(tokens):
        if not directive:
            piece = " +" if text == " " else re.escape(text)
            for_sql.append(piece)
            for_shape.append(piece)
            continue
        piece = _PACKED.get(text, _DIRECTIVES[text]) if packed else _DIRECTIVES[text]
        sql = _SQL_ONLY.get(text, piece)
        if text == "d" and ordinal:
            piece, sql = f"{piece}{ordinal}?", f"{sql}{ordinal}?"
        bracketed = (
            text in "aA" and 0 < at < len(tokens) - 1 and tokens[at - 1] in ((False, "("), (False, "\N{FULLWIDTH LEFT PARENTHESIS}"))
            and tokens[at + 1] in ((False, ")"), (False, "\N{FULLWIDTH RIGHT PARENTHESIS}"))
        )  # fmt: skip
        if bracketed:  # a day name in brackets after the date: a day name of any language, not read (6 kB of SQL)
            piece = sql = _bracket_days()
        for_sql.append(sql)
        for_shape.append(piece)
    return plain, "".join(for_sql), "".join(for_shape), zone


def strptime_format(plain: str) -> str:
    """The format strptime reads once `text_edits` are made: without a day name in brackets ("(%a)")."""
    return _BRACKETED_DAY.sub("", plain)


def text_edits(plain: str) -> list[tuple[str, str]]:
    """(pattern, replacement) pairs made, in order, to the text a format matched before strptime reads it (SQL's
    regexp_replace with 'g' and Python's re.sub alike): a day name in brackets goes, an ordinal day loses its ending."""
    edits = []
    if _BRACKETED_DAY.search(plain):
        edits.append((_BRACKETED_SQL, ""))
    if any(f"%{part}" in plain for part in "bB") and ("%d" in plain or "%-d" in plain) and _ordinal_pattern():
        edits.append((f"(^|[^0-9])([0-9]{{1,2}}){_ordinal_pattern()}", "\\1\\2"))
    return edits


def is_week(fmt: str) -> bool:
    """True for a format of an ISO 8601 week date (%G, %V)."""
    return any(f"%{part}" in fmt for part in _WEEK)


def has_time(fmt: str) -> bool:
    """True when a strptime format reads a time of day."""
    return any(fmt[i] == "%" and fmt[i + 1] in _TIME_DIRECTIVES for i in range(len(fmt) - 1))


def default_formats(day_first: bool | None = None) -> list[str]:
    """The formats tried when a TypeSpec names none: the common ones, most usual first.

    3/4/2026 is read month first and 3.4.2026 day first unless `day_first` says otherwise.
    """
    slash = ("%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y") if day_first else ("%m/%d/%Y", "%m-%d-%Y", "%m/%d/%y")
    dotted = "%m.%d.%Y" if day_first is False else "%d.%m.%Y"
    clocks = ("", " %H:%M:%S", " %H:%M", " %I:%M %p", " %I:%M:%S %p")
    formats = [f"%Y-%m-%d{clock}" for clock in clocks]
    formats += ["%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M%z", "%Y-%m-%d %H:%M:%S.%f%z"]
    formats += [f"{day}{clock}" for day in (*slash[:2], dotted) for clock in clocks]
    formats += [slash[2], "%Y/%m/%d", "%d-%b-%Y", "%d %b %Y", "%d-%b-%y", "%b %d, %Y", "%b %d %Y", "%B %d, %Y"]
    formats += ["%d %B %Y", "%Y%m%d"]
    # numeric dates of other countries (2026. 3. 25., 25. 3. 2026, 2026年3月25日 ...) and ISO week dates
    spaced = ["%Y. %m. %d.", "%Y. %m. %d"] + (["%m. %d. %Y"] if day_first is False else ["%d. %m. %Y"])
    marked = [fmt for fmt, _ in _word_layouts() if not any(f"%{part}" in fmt for part in _NAMED)]
    return formats + spaced + [*dict.fromkeys(marked)] + ["%G-W%V-%u", "%G-W%V"]


@lru_cache(maxsize=None)
def _layout_res() -> tuple[list, list, re.Pattern]:
    dates = [(fmt, order, re.compile(_format(fmt)[2])) for fmt, order in date_layouts()]
    times = [(fmt, re.compile(_format(fmt)[2]) if fmt else re.compile("")) for fmt in TIME_LAYOUTS]
    return dates, times, re.compile(_ZONE)


def name_words(text: str) -> dict[str, tuple[str, int]]:
    """The month and day names of any language in a text, other than the English abbreviations %b and
    %a read as they are: {word as written, lower case: ("month" | "day", 1-12 | 1-7 with Monday 1)}.
    "15. März 2026" -> {"märz": ("month", 3)}; "10. August 2026" -> {"august": ("month", 8)}; a name of
    several words is one: "25 tháng ba 2026" -> {"tháng ba": ("month", 3)}."""
    words = lw.table()
    found: dict[str, tuple[str, int]] = {}
    for segment in _named_segments(unicodedata.normalize("NFC", text)):
        word = segment.lower()
        if word.rstrip(".") in _ENGLISH_SHORT:
            continue
        if word in words.months:
            found[word] = ("month", words.months[word])
        elif word in words.weekdays:
            found[word] = ("day", words.weekdays[word])
    return found


def _in_english(text: str, names: dict[str, tuple[str, int]]) -> str:
    """The text with the names found in it written as English abbreviations ("15. Mar 2026")."""
    out = []
    for segment, may_be in _marked_segments(unicodedata.normalize("NFC", text)):
        found = names.get(segment.lower()) if may_be else None
        out.append(segment if found is None else _MONTH_EN[found[1] - 1] if found[0] == "month" else _DAY_EN[found[1] - 1])
    return "".join(out)


def _marked_segments(text: str) -> list[tuple[str, bool]]:
    """The `_segments` of a text, each with whether it may be a name: a word, but not the ending of an ordinal day
    right after its digits ("st" of "1st" is no Czech Wednesday)."""
    out, before = [], ""
    ordinals = set(lw.table().ordinals)
    for segment in _segments(text):
        out.append((segment, is_letter(segment[0]) and not (before[-1:].isdigit() and segment.lower() in ordinals)))
        before = segment
    return out


def _named_segments(text: str) -> list[str]:
    """The segments of a text that may be names (`_marked_segments`)."""
    return [segment for segment, may_be in _marked_segments(text) if may_be]


@lru_cache(maxsize=8192)
def date_candidates(core: str) -> tuple[tuple[str, str | None], ...]:
    """The (strptime format, "mdy" | "dmy" | None) pairs whose layout a shape has; white space already stripped.

    A layout that can be read two ways (9/9/9999) comes back as both readings. Month and day names of
    other languages (`name_words`) are read as their English abbreviations: "99. März 9999" gives
    "%d. %b %Y" (the spec then names the words in "month_names", see `parse_sql`).
    """
    found = _candidates(core)
    if not found and any(ch.isalpha() for ch in core):
        names = name_words(core)
        if names:
            found = _candidates(_in_english(core, names))
    return found


def names_needed(core: str) -> dict[str, tuple[str, int]]:
    """The `name_words` a shape needs read in English to be a date ({} when its layout reads as it is)."""
    if not any(ch.isalpha() for ch in core) or _candidates(core):
        return {}
    names = name_words(core)
    return names if names and _candidates(_in_english(core, names)) else {}


def _candidates(core: str) -> tuple[tuple[str, str | None], ...]:
    if "9" not in core or not 6 <= len(core) <= 48:
        return ()
    dates, times, zone = _layout_res()
    found = []
    for fmt, order, date_re in dates:
        match = date_re.match(core)
        if match is None:
            continue
        rest = core[match.end() :]
        day = _bracket_re().match(rest)  # 2026年3月25日(水), 25.03.2026 (Wed): a day name in brackets after the date
        if day:
            fmt, rest = fmt + (" " if day[1] else "") + day[2] + "%a" + day[4], rest[day.end() :]
        for clock, time_re in times:
            timed = time_re.match(rest)
            if timed is None:
                continue
            tail = rest[timed.end() :]
            if not tail:
                found.append((fmt + clock, order))
            elif clock and zone.fullmatch(tail):
                found.append((fmt + clock + "%z", order))
    return tuple(found)


def _formats(spec: dict) -> list[str]:
    """The date formats of a spec, checked: the ones it names, else the usual ones."""
    formats = spec.get("formats")
    if not formats:
        day_first = spec.get("day_first")
        return default_formats(None if day_first is None else bool(day_first))
    if not isinstance(formats, (list, tuple)) or not all(isinstance(fmt, str) and fmt for fmt in formats):
        raise UserError("Date formats must be a list of patterns such as %m/%d/%Y.")
    most = int(limits.DATE_FORMATS_MAX)
    if len(formats) > most:
        raise UserError(
            f"A column can be read with at most {most:,} date formats (AUGER_DATE_FORMATS_MAX); {len(formats):,} were given."
        )
    return list(formats)


def _names(spec: dict, key: str, top: int) -> dict[str, int]:
    """A spec's "month_names" or "day_names" ({word: number}), checked."""
    found = spec.get(key) or {}
    if not isinstance(found, dict) or not all(
        isinstance(word, str) and word.strip() and type(number) is int and 1 <= number <= top for word, number in found.items()
    ):
        raise UserError(f'"{key}" must name words with their number, such as {{"märz": 3}}.')
    return {lw.norm(word).strip(): number for word, number in found.items()}


def _names_sql(x: str, months: dict[str, int], days: dict[str, int], full_months: bool, full_days: bool) -> str:
    """SQL: the text with the month and day names a spec lists written in English (as %b / %B and %a / %A read them)."""
    month_text, day_text = (_MONTH_EN_FULL if full_months else _MONTH_EN), (_DAY_EN_FULL if full_days else _DAY_EN)
    pairs = {**{word: day_text[n - 1] for word, n in days.items()}, **{word: month_text[n - 1] for word, n in months.items()}}
    phrases = sorted((word for word in pairs if is_phrase(word)), key=lambda w: (-len(w), w))
    pairs |= {f"{word}.": english for word, english in pairs.items() if not word.endswith(".") and not is_phrase(word)}
    text = f"nfc_normalize({x})"
    for phrase in phrases:  # a name of several words, or with points inside, as one (tháng ba, ม.ค.)
        found = f"(?i)(^|{_NOT_LETTER_SQL}){re.escape(phrase)}($|{_NOT_LETTER_SQL})"
        text = f"regexp_replace({text}, {lit(found)}, {lit(chr(92) + '1' + pairs[phrase] + chr(92) + '2')}, 'g')"
    table = ", ".join(f"{lit(word)}: {lit(english)}" for word, english in sorted(pairs.items()) if not is_phrase(word))
    if not table:
        return text
    tokens = f"regexp_extract_all({text}, {lit(_TOKENS_SQL)})"
    return f"array_to_string(list_transform({tokens}, lambda t: coalesce(MAP {{{table}}}[lower(t)], t)), '')"


def _offset_sql(zone: str, spec: dict) -> str:
    """SQL: minutes east of UTC of the zone text `zone` (trimmed); blank when it names none this app can convert."""
    known = {**zone_offsets(), **{name: minutes for name, minutes in (spec.get("zones") or {}).items() if type(minutes) is int}}
    table = ", ".join(f"{lit(name)}: {minutes}" for name, minutes in sorted(known.items()))
    digits = f"replace(substr({zone}, 2), ':', '')"
    number = (
        f"(CASE WHEN starts_with({zone}, '-') THEN -1 ELSE 1 END) * (CAST(left({digits}, 2) AS INTEGER) * 60 "
        f"+ CASE WHEN length({digits}) = 4 THEN CAST(right({digits}, 2) AS INTEGER) ELSE 0 END)"
    )
    return (
        f"CASE WHEN upper({zone}) = 'Z' THEN 0 WHEN regexp_full_match({zone}, {lit(_ZONE_NUMBER)}) THEN {number} "
        f"ELSE MAP {{{table}}}[{zone}] END"
    )


def _utc_sql(stamp: str, spec: dict) -> str:
    """SQL: the moment `stamp` in UTC, inside `_moment_sql`'s binding of `tail` (the zone written after
    the time, with the white space after it; '' when there is none) and `minutes` (its offset).

    An offset (+02:00, -0800, Z) and an abbreviation with one meaning (CET, EDT) are subtracted;
    a zone name of the spec's "zones" (Europe/Berlin) is converted by the tz database, summer time
    included; text without a zone, and a zone that means several offsets (CST) unless the spec's
    "zones" settles it, keep the clock as written."""
    zone = f"trim(tail, {lit(WHITE)})"
    named = [name for name in (spec.get("zones") or {}) if isinstance(name, str) and "/" in name and is_zone_name(name)]
    cases = "".join(f"WHEN {zone} = {lit(name)} THEN timezone('UTC', timezone({lit(name)}, {stamp})) " for name in named)
    return f"CASE WHEN tail = '' THEN {stamp} {cases}ELSE {stamp} - to_minutes(CAST(coalesce(minutes, 0) AS BIGINT)) END"


def _moment_sql(x: str, spec: dict) -> str:
    """The date or date-time a text holds under the spec's formats (and as a spreadsheet day number).

    A format ending in %z reads the text without the time zone written after its time, and turns the
    moment into UTC by that zone (`_utc_sql`). The zone is found once per cell: one regular expression,
    bound as `tail` (and its offset as `minutes`) through one-element lists. Digits of any script are
    read as 0-9 first when the spec says so (`reads_scripts`)."""
    return _bound(x, spec, lambda text: _moment_text_sql(text, spec))


def _moment_text_sql(x: str, spec: dict) -> str:
    as_date = spec["to"] == "date"
    months, days = _names(spec, "month_names", 12), _names(spec, "day_names", 7)
    if len(months) + len(days) > NAMES_MAX:
        raise UserError(f"A column can name at most {NAMES_MAX} month and day names.")
    formats = _formats(spec)
    zoned = any(_format(fmt)[3] for fmt in formats)
    bare = f"left({x}, length({x}) - length(tail))"  # the text without its zone
    stamps, texts = [], {}
    for fmt in formats:
        plain, pattern, _, zone = _format(fmt)
        text = bare if zone else x
        if (months or days) and any(f"%{part}" in plain for part in _NAMED):
            key = (zone, "%B" in plain, "%A" in plain)
            if key not in texts:
                texts[key] = _names_sql(text, months, days, *key[1:])
            text = texts[key]
        written = f"regexp_extract({text}, {lit(f'^{_W}({pattern}){_W}$')}, 1)"
        for found, put in text_edits(plain):  # a day name in brackets goes, an ordinal day loses its ending
            written = f"regexp_replace({written}, {lit(found)}, {lit(put)}, 'g')"
        reading = strptime_format(plain)
        read = f"try_strptime({written}, {lit(reading)})"
        if is_week(reading):  # a week the year does not have (2025-W53) is blank, not the next year's first
            read = f"CASE WHEN strftime({read}, {lit(reading)}) = {written} THEN {read} END"
        stamps.append(_utc_sql(read, spec) if zone else read)
    stamp = stamps[0] if len(stamps) == 1 else f"coalesce({', '.join(stamps)})"
    if zoned:
        found = f"regexp_extract({x}, {lit(_ZONE_TAIL)}, 1)"
        minutes = _offset_sql(f"trim(tail, {lit(WHITE)})", spec)
        stamp = f"list_transform([{found}], lambda tail: list_transform([{minutes}], lambda minutes: {stamp})[1])[1]"
    readings = [f"CAST({stamp} AS DATE)" if as_date else stamp]
    if spec.get("excel_serial"):
        number = f"TRY_CAST(regexp_extract({x}, {lit(f'^{_W}([0-9]{{1,6}}(?:\\.[0-9]*)?){_W}$')}, 1) AS DOUBLE)"
        if as_date:
            moment = f"DATE '1899-12-30' + CAST(floor({number}) AS INTEGER)"
        else:
            moment = f"TIMESTAMP '1899-12-30 00:00:00' + to_seconds(CAST(round({number} * 86400) AS BIGINT))"
        readings.append(f"CASE WHEN {number} >= {SERIAL_FIRST} AND {number} < {SERIAL_END} THEN {moment} END")
    if spec.get("unix") is not None:
        if spec["unix"] not in UNIX:
            raise UserError(f"A count since 1970 is in seconds or in milliseconds: {' or '.join(UNIX)}.")
        count = f"TRY_CAST(regexp_extract({x}, {lit(f'^{_W}([-+]?[0-9]{{1,15}}(?:\\.[0-9]*)?){_W}$')}, 1) AS DOUBLE) * {UNIX[spec['unix']]}"
        stamp = f"CASE WHEN {count} >= {UNIX_FIRST} AND {count} < {UNIX_END} THEN epoch_ms(CAST(round({count}) AS BIGINT)) END"
        readings.append(f"CAST({stamp} AS DATE)" if as_date else stamp)
    return readings[0] if len(readings) == 1 else f"coalesce({', '.join(readings)})"


# ---------------------------------------------------------------- blanks, yes/no, the public trio


def _spec(spec: Any) -> dict:
    """A TypeSpec as a dict, its family checked."""
    spec = {"to": spec} if isinstance(spec, str) else spec
    if not isinstance(spec, dict) or spec.get("to") not in FAMILIES:
        raise UserError(f"A column type must be one of: {', '.join(FAMILIES)}.")
    return spec


def _word_sql(x: str, spec: dict | str | None) -> str | None:
    """Boolean SQL (blank for a missing cell): the text is one of the spec's blank words; None without words."""
    words = (spec.get("blanks") if isinstance(spec, dict) else None) or []
    if isinstance(words, str) or not isinstance(words, (list, tuple)):
        raise UserError('Blank words must be a list of texts such as "N/A".')
    cleaned = dict.fromkeys(str(word).strip(WHITE).lower() for word in words)
    pattern = "|".join(re.escape(word) for word in cleaned if word)
    return f"regexp_full_match({x}, {lit(f'{_W}(?i:{pattern}){_W}')})" if pattern else None


def blank_sql(col_sql: str, spec: dict | str | None = None) -> str:
    """Boolean SQL, never blank itself: the text is missing, only white space, or one of the spec's blank words."""
    word = _word_sql(col_sql, spec)
    empty = f"regexp_full_match({col_sql}, {lit(_W)})"
    return f"({col_sql} IS NULL OR {empty}{f' OR {word}' if word else ''})"


def is_blank_word(text: str) -> bool:
    """True when a cell's text is one of the usual ways of writing "nothing here" (NA, N/A, k.A., s/d, -, ...)."""
    return lw.norm(text.strip(WHITE)) in BLANK_WORDS


def yes_no_sql(col_sql: str) -> str:
    """SQL: TRUE / FALSE for a yes or no word of any language (TRUE_WORDS / FALSE_WORDS), else blank.

    The words are looked up in two list constants (list_contains), never in an IN list: DuckDB
    1.5 holds memory for each IN list, and a table of a few hundred Yes/No columns ran out of it."""
    word = f"lower(nfc_normalize(regexp_extract({col_sql}, {lit(f'^{_W}([\\pL\\pM\\pN]{{1,16}}){_W}$')}, 1)))"
    yes, no = (f"[{', '.join(lit(w) for w in words)}]" for words in (TRUE_WORDS, FALSE_WORDS))
    return f"CASE WHEN list_contains({yes}, {word}) THEN TRUE WHEN list_contains({no}, {word}) THEN FALSE END"


def yes_no_pair(found: Any) -> bool:
    """True when the words of a column (any case) hold a yes word and a no word of one language of
    app/locale_words.py (y / n and t / f count as English), or a yes and a no word when one of them is the
    user's own (AUGER_WORDS). "da" alone, or "da" next to "nein", is no pair."""
    words = lw.table()
    said = {lw.norm(word) for word in found}
    if any(said & yes and said & no for yes, no in words.yes_no_groups):
        return True
    if said & words.user_yes_no:
        return bool(said & (words.yes | {"y", "t"})) and bool(said & (words.no | {"n", "f"}))
    return False


def parse_sql(col_sql: str, spec: dict | str) -> str:
    """A SQL expression turning the VARCHAR expression `col_sql` into the spec's type.

    Text that does not fit the spec gives a blank (TRY_ semantics), so the result is never an error.
    A column that is not text must be cast to VARCHAR by the caller first.
    """
    spec = _spec(spec)
    to = spec["to"]
    if to == "text":
        value = col_sql
    elif to == "bool":
        value = yes_no_sql(col_sql)
    elif to in ("int", "decimal"):
        value = _number_sql(col_sql, spec)
    else:
        value = _moment_sql(col_sql, spec)
    word = _word_sql(col_sql, spec)
    return f"CASE WHEN {word} THEN NULL ELSE {value} END" if word else value


def fits_sql(col_sql: str, spec: dict | str) -> str:
    """Boolean SQL, never blank itself: the text is a clean instance of the spec.

    True exactly where `parse_sql` gives a value (for text: where the cell says something). Blank
    cells and blank words do not fit, so a stray cell is one where neither `fits_sql` nor
    `blank_sql` holds.
    """
    spec = _spec(spec)
    if spec["to"] == "text":
        return f"(NOT {blank_sql(col_sql, spec)})"
    return f"(({parse_sql(col_sql, spec)}) IS NOT NULL)"


# ---------------------------------------------------------------- shapes (Python side)


def shape_sql(col_sql: str) -> str:
    """SQL for the shape of a text: every digit, of any script, written as 9, and full-width forms as ASCII
    (app/scripts.py). `col_sql` is pasted several times: pass a column."""
    return sc.nines_sql(col_sql)


def shape_of(text: str) -> str:
    """The shape of a text: every digit, of any script, written as 9 (the Python twin of `shape_sql`)."""
    return sc.plain(text).translate(_TO_SHAPE)


def kind_of(text: str | None) -> str:
    """ "blank", "number", "date" or "text" for one cell, by the way it is written.

    Used to tell header rows (text) from data rows (numbers and dates); a yes/no word counts as text.
    """
    if text is None:
        return "blank"
    core = shape_of(text).strip(WHITE)
    if not core:
        return "blank"
    if is_digits(core) or number_shape(core, False) or number_shape(core, True):
        return "number"
    return "date" if date_candidates(core) else "text"


refresh_words()  # the word lists and the patterns made of them, from app/locale_words.py
