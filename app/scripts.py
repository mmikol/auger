"""Digits and number marks of every script, read as the plain ones (SPEC 48).

Numbers and dates are written with the digits of many scripts: full-width ２０２６ (Japanese,
Chinese), Arabic-Indic ٢٠٢٦, Extended Arabic-Indic / Persian ۲۰۲۶, Devanagari २०२६, Bengali, Thai,
Myanmar ... Every table here comes from Python's unicodedata, never from a hand list:

- DIGITS: every decimal digit outside ASCII (Unicode category Nd) -> its value, "0" to "9". Unicode
  lays each script's digits out as ten code points in a row, zero first; `ZEROS` holds the zeros.
- WIDE: the full-width forms of ASCII (U+FF01 to U+FF5E: ．，－＋％：／（）Ｗ ...) and the
  ideographic space U+3000, each as its NFKC form, which is one ASCII character. Full-width ． and ，
  stay as ambiguous as . and , are.
- ARABIC_DECIMAL "٫" (U+066B) and ARABIC_GROUP "٬" (U+066C) are kept as they are: each has one
  meaning, so typeparse reads ٫ as the decimal sign and ٬ as a group mark whichever sign the
  column's other numbers use.

Public API
----------
plain(text) -> str           digits of any script as 0-9, full-width forms as ASCII (one character for one)
has_other(text) -> bool      the text holds a digit outside ASCII or a full-width form
plain_sql(x) -> str          DuckDB SQL of `plain` for the VARCHAR expression `x`; a text of ASCII
                             only is passed through untouched (strlen = length), so it costs a
                             comparison; `x` is pasted four times: pass a column or a bound name
digit_class(ascii=True) -> str   the body of a regular-expression class of every decimal digit
                             (ranges, Python's and DuckDB's RE2 read it alike); ascii=False: outside ASCII
zero_class() -> str          ... of every digit zero
PLAIN_PY                     the source of `plain_digits(text)`, the same reading in plain Python for
                             generated pandas code (app/codegen_pandas_cast.py)
"""

from __future__ import annotations

import sys
import unicodedata
from functools import lru_cache

ARABIC_DECIMAL = "\N{ARABIC DECIMAL SEPARATOR}"  # ٫ a decimal sign wherever it stands
ARABIC_GROUP = "\N{ARABIC THOUSANDS SEPARATOR}"  # ٬ a group mark wherever it stands
IDEOGRAPHIC_SPACE = "\N{IDEOGRAPHIC SPACE}"


@lru_cache(maxsize=None)
def _tables() -> tuple[dict[str, str], tuple[int, ...], dict[str, str]]:
    """(non-ASCII digit -> "0".."9", the code points of the zeros (ASCII's too), full-width form -> ASCII)."""
    digits: dict[str, str] = {}
    zeros: list[int] = []
    for code in range(sys.maxunicode + 1):
        ch = chr(code)
        if unicodedata.category(ch) == "Nd":
            value = unicodedata.decimal(ch)
            if value == 0:
                zeros.append(code)
            if code > 0x7F:
                digits[ch] = str(value)
    wide = {chr(code): unicodedata.normalize("NFKC", chr(code)) for code in range(0xFF01, 0xFF5F)}
    wide = {ch: ascii_ for ch, ascii_ in wide.items() if len(ascii_) == 1 and ascii_.isascii() and ch not in digits}
    wide[IDEOGRAPHIC_SPACE] = " "
    return digits, tuple(zeros), wide


def digits() -> dict[str, str]:
    """Every decimal digit outside ASCII -> its value as an ASCII digit."""
    return _tables()[0]


def wide() -> dict[str, str]:
    """Every full-width form of ASCII (and the ideographic space) -> its ASCII character."""
    return _tables()[2]


@lru_cache(maxsize=None)
def _translation() -> dict[int, str]:
    return {ord(ch): to for ch, to in (*digits().items(), *wide().items())}


def plain(text: str) -> str:
    """Digits of any script as 0-9 and full-width forms as ASCII; every other character as it is
    (٫ and ٬ too). One character becomes one character, so lengths and positions are kept."""
    return text if text.isascii() else text.translate(_translation())


def has_other(text: str) -> bool:
    """True when the text holds a digit outside ASCII or a full-width form."""
    return not text.isascii() and plain(text) != text


@lru_cache(maxsize=None)
def digit_class(ascii_too: bool = True) -> str:
    """The body of a character class of every decimal digit of Unicode (with ASCII's 0-9 unless
    `ascii_too` is False), written as one range of ten per script."""
    return "".join(f"{chr(zero)}-{chr(zero + 9)}" for zero in _tables()[1] if ascii_too or zero > 0x7F)


@lru_cache(maxsize=None)
def zero_class() -> str:
    """The body of a character class of every digit zero of Unicode."""
    return "".join(chr(zero) for zero in _tables()[1])


def _lit(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


@lru_cache(maxsize=None)
def _slow_sql_template() -> tuple[str, str]:
    """(a class of the characters `plain` changes, SQL of `plain` with {x} for the text): ten
    replacements (one per digit value, a class of that digit in every script), then the full-width forms."""
    by_value: dict[str, list[str]] = {}
    for ch, value in digits().items():
        by_value.setdefault(value, []).append(ch)
    sql = "{x}"
    for value in sorted(by_value):
        sql = f"regexp_replace({sql}, {_lit('[' + ''.join(by_value[value]) + ']')}, {_lit(value)}, 'g')"
    marks = wide()
    other = f"[{digit_class(ascii_too=False)}{''.join(marks)}]"
    sql = f"translate({sql}, {_lit(''.join(marks))}, {_lit(''.join(marks.values()))})"
    return other, sql


def plain_sql(x: str) -> str:
    """SQL: the VARCHAR expression `x` with digits of any script as 0-9 and full-width forms as ASCII.

    A text of ASCII only (strlen = length) or without such characters is passed through as it is."""
    other, slow = _slow_sql_template()
    return (
        f"CASE WHEN strlen({x}) = length({x}) OR NOT regexp_matches({x}, {_lit(other)}) THEN {x} "
        f"ELSE {slow.replace('{x}', x)} END"
    )


def nines_sql(x: str) -> str:
    """SQL: the VARCHAR `x` with every digit of any script written as 9 and the full-width forms as ASCII (what
    typeparse calls a shape). Cheaper to plan than `plain_sql` (one pattern, not ten): it is run on every column of
    every file read. A text of ASCII only takes one translate."""
    marks = wide()
    other = f"translate(regexp_replace({x}, {_lit('[' + digit_class() + ']')}, '9', 'g'), {_lit(''.join(marks))}, {_lit(''.join(marks.values()))})"
    return f"CASE WHEN strlen({x}) = length({x}) THEN translate({x}, '0123456789', '9999999999') ELSE {other} END"


PLAIN_PY = '''def plain_digits(text):
    """Digits of any script (٣, ３, ३ ...) as 0-9 and full-width forms (．，－：) as ASCII, one character for one."""
    if text.isascii():
        return text
    return "".join(
        str(unicodedata.decimal(ch)) if ch.isdecimal() else unicodedata.normalize("NFKC", ch) if "\\uff01" <= ch <= "\\uff5e" else " " if ch == "\\u3000" else ch
        for ch in text
    )'''
