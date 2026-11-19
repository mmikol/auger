"""Which type each column of an all-text table should have (SPEC 6).

Public API
----------
infer_types(cur, source_sql, columns, delimiter=None, declared=None) -> {"types": {...}, "tidy": [...], "notes": [...]}

    cur         a DuckDB cursor.
    source_sql  what the columns are read from: a table name as it is written after FROM
                ('x.raw_f1_0', '"my table"') or a SELECT, which is put in brackets here.
    columns     the columns to look at: names, or dicts with a "name". Hidden columns are skipped.
    delimiter   what separates the cells in the text file the table was read from, when it was one.
                ";" is what a spreadsheet writes where decimals have a comma (see "decimal_sign").
    declared    {column: family} the file itself declares for every filled cell of the column (app/declared.py:
                Parquet types, JSON numbers and true / false, the number, date and yes/no cells of a workbook).
                Such a column is read as that family only, whatever its name or the shape of its digits say;
                whole numbers of AUGER_ID_DIGITS digits or more still stay text (a number would not keep them).

    "types"  {column: TypeSpec} for every column asked for, in that order (TypeSpec: typeparse).
             A column that is not text already keeps its type ({"to": its family}; a column of
             no family, such as a list, is left out, and so is a name the source does not have).
             An identifier stays text and carries "id": true. Number, date and yes/no specs carry
             "blanks": the blank words (N/A, -, ...) found in that column. A number column whose
             cells name one currency carries "currency": its sign as the column writes it most ("$",
             "€", "kr", "CHF"), which the page shows (views/data/money-columns.js).
    "tidy"   the columns that stay text and hold cells with stray spaces (at the start or the end,
             doubled, non-breaking or zero-width): what the `text` / `clean` step is for.
    "notes"  [{"col", "kind", "level": "red" | "amber" | "note", "text", ...}], in column order.
             "text" is one plain sentence with the real names and numbers. By kind:
        stray_cells      a typed column has cells that are not of its type; they become blank.
                         + "rows" (cells), "blank_words" (how many of them are blank words),
                         "examples": [{"text", "rows", "blank_word"}], "show"
        mostly           60-95% of the cells fit a type: the column stays text.
                         + "rows" (cells that do not fit), "examples", "show", "spec", "fixes"
        identifier       digits kept as text (leading zero, 16+ digits, a name like order_no, one
                         length and nearly all different). + "fixes" when a number could hold them
        declared         (note) a number the file declares stays a number although its name or its digits
                         read as an identifier. + "fixes" (read it as text)
        measures         (note) whole numbers under a name that reads as an identifier are numbers: a value
                         below zero, decimals, or values that repeat spread thin. + "fixes" (read it as text)
        lost_zeros       an identifier with some values shorter than the rest. + "rows", "fixes"
        squashed_numbers values a spreadsheet squashed to 1.23E+11. + "rows"
        mixed_currencies (amber) money written in more than one currency: the column stays text (Standardize
                         units with rates converts it). + "rows" (cells not in the commonest currency),
                         "currencies": [{"currency", "sign", "rows"}], "show", "fixes" (numbers, signs dropped)
        date_formats     one column, several date formats, all read.
                         + "formats": [{"format", "rows", "example"}]
        day_or_month     nothing in the column says whether 3/4/2026 is March 4 or 3 April. Settled by the file
                         (see "How it decides"): + "assumption", "day_first", "fixes" (both readings); not
                         settled: the column stays text, "day_first" None, "fixes" (both readings)
        two_date_orders  some cells can only be day/month, others only month/day. + "rows", "show"
        time_zones       cells name a time zone; they are read as UTC. + "rows", "kept" (cells whose zone means
                         several offsets and that keep their clock as written)
        day_numbers      spreadsheet day numbers read as dates. + "rows"
        shapes_cut       (amber) a typed column written in more ways than AUGER_TYPE_SHAPES: the type was
                         proposed from the commonest shapes (and counted over every cell)
        decimal_sign     (amber) every number of the column can be read two ways - "1.000" as one or
                         as a thousand, "1,500" as 1500 or as 1.5 - and it is read with the decimal
                         comma because the rest of the table is. + "decimal_comma": true,
                         "assumption", "fixes" (one: the other reading)
      "show" is a Filter (SPEC 2.1) on the hidden row id, {"col": "__rid", "op": "in", "value":
      [ids as text, at most 5,000]}, or None when the source has no row id column. "fixes" are
      [{"label", "step": {"op", "params"}, "assumption"}] with steps of SPEC 3.5.

How it decides
--------------
Every cell is looked at, nothing is sampled. The different texts of a column are grouped by
*shape* (every digit written as 9); the shapes propose a type, and the proposal is then counted
exactly with `typeparse.fits_sql`, the very expression the `set_types` step runs, so the numbers
in a note are the numbers of cells that will turn blank. Among the cells that say something other
than a blank word: all fit, or at least 95% -> the type is applied (the rest are stray cells);
60-95% -> the column stays text with a `mostly` note; less -> text.

Order: yes/no words, then dates, then numbers; a column the file declares (see `declared`) is read
as its family only. Identifiers are tested before a column of digits becomes a number: a leading
zero, 16+ digits, one length of 6+ digits with 90% of the values different (20+ cells; not under a
name that says quantity, such as units or amount), or - the tie-break of the name - a name ending in
id / no / code / key / zip / sku / #, unless the values are quantities: a value below zero or with
decimals, or values that repeat (fewer than AUGER_ID_DISTINCT_PERCENT different), run from single
digits up and fill less than AUGER_ID_FILL_PERCENT of their range (7, 3, 99, 12 again and again).
Keys that repeat fill their range (1 to 50) or keep a length of their own (postal codes). Money in
two currencies or more stays text; in one, the spec names it. Day or month first: A = cells whose first part is above 12,
B = cells whose second part is; only B -> month/day, only A -> day/month, both -> two_date_orders
(the commoner order is tried first), neither -> the order of another date column of the table that
its own values decide, else the order that goes against the table's other date columns on fewer rows,
else day/month for dates written with points, or in a file separated by ';' or a table that writes
decimals with a comma; else the column stays text with a `day_or_month` note: never a silent guess.
Month and day names of other languages, currencies and time zones: see typeparse; column-name words
(identifier, quantity, date) come from app/locale_words.py and only break a tie the values leave.

Decimal point or decimal comma: each column says it itself where it can ("1.234,56" and "3,5" have
a decimal comma, "1,234.56" and "3.5" a decimal point). A column in which every number is groups
of three digits ("1.000", "2.500", "300") cannot, unless one of them starts with a single zero
("0.125" is an eighth and "0,250" a quarter, wherever they stand). On its own such a column is read
with the decimal point ("1.000" is one, "1,500" is 1500). It is read with the decimal comma
("1.000" is a thousand, "1,500" is 1.5), and a `decimal_sign` note says so, when another number
column of the table writes a decimal comma - unless more of its number columns write a decimal
point (a table whose prices read "1,234.56" and whose rates read "0.125" is not turned by one
column of "1,5") - or when the file is separated by semicolons and no number column of the table
writes a decimal point. A column speaks for the table only when at
least 5% of its numbers can be read in no other way: one mistyped cell does not turn its neighbours.
"""

from __future__ import annotations

import calendar
import logging
import re
from collections import Counter
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from typing import Any, Iterator

import duckdb

from app import locale_words as lw
from app import scripts as sc
from app import typeparse as tp
from app.config import limits
from app.sqlutil import FAMILIES, FAMILY_LABEL, HIDDEN, ORD, RID, family, lit, qi, shorten

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- thresholds
# The ones a user may meet are settings (app/config.py, AUGER_*), read at the time of use through
# `_limit`: APPLY = TYPE_FIT_PERCENT (95), HINT = TYPE_HINT_PERCENT (60), SHAPES_MAX = TYPE_SHAPES (2,000),
# LONG_TEXT = TYPE_CELL_BYTES (80), ID_DIGITS (16), ID_LENGTH (6), ID_DISTINCT = ID_DISTINCT_PERCENT (90),
# ID_MIN_VALUES (20). Column-name words come from app/locale_words.py.

WORD_BYTES = 40  # a blank word with the spaces around it is at most this long
SHOW_MAX = 5000  # row ids listed in one "show" filter
EXAMPLES = 3  # stray texts quoted in a note
LOST_ZEROS = 90  # percent of an identifier's values that have its usual length when the rest are shorter
GAP_COLUMNS = 5  # other date columns an undecided day/month order is compared with
_SETTINGS = {
    "APPLY": "TYPE_FIT_PERCENT", "HINT": "TYPE_HINT_PERCENT", "SHAPES_MAX": "TYPE_SHAPES", "LONG_TEXT": "TYPE_CELL_BYTES",
    "ID_DIGITS": "ID_DIGITS", "ID_LENGTH": "ID_LENGTH", "ID_DISTINCT": "ID_DISTINCT_PERCENT", "ID_MIN_VALUES": "ID_MIN_VALUES",
    "ID_FILL": "ID_FILL_PERCENT",
}  # fmt: skip


def _limit(name: str) -> int:
    """A threshold of this module by its old name (APPLY, HINT, ...), from the setting in force."""
    return int(getattr(limits, _SETTINGS[name]))


_SIGNS = re.compile("[.,]")
_ZERO_FIRST = tuple(f"[^0-9]*0{sign}[0-9]{{3}}[^0-9]*" for sign in ("\\.", ","))  # 0.125 / 0,125, with a sign or a currency around it
_KIND = {  # family -> (one cell, many cells) as they read after "is not" / "are not"
    "int": ("a whole number", "whole numbers"),
    "decimal": ("a number", "numbers"),
    "bool": ("yes or no", "yes or no"),
    "date": ("a date", "dates"),
    "datetime": ("a date with a time", "dates with a time"),
}
# spaces that are not the plain one, wherever they are (the joiners of emoji and of some scripts are left alone)
_ODD_SPACES = tp.NBSP + tp.NARROW_NBSP + "\N{FIGURE SPACE}\N{ZERO WIDTH SPACE}\N{ZERO WIDTH NO-BREAK SPACE}"
_UNTIDY = f"^[{tp.WHITE}]|[{tp.WHITE}]$|  |[{_ODD_SPACES}]"  # stray spaces: at either end, doubled, or invisible
_UNTIDY_RE = re.compile(_UNTIDY)
_DAY_NUMBER = "[0-9]{5}(?:\\.[0-9]*)?"  # 46096 or 46096.75
_DAY_NUMBER_RE = re.compile(_DAY_NUMBER)
_BIG_EXPONENT = "[0-9](?:[.,][0-9]+)?[eE]\\+?(?:1[1-9]|[2-9][0-9])"  # 1.23E+11 and up: 12 or more digits were squashed
_EMPTY = tp.blank_sql("v")  # SQL: the cell says nothing


def _word_shapes() -> frozenset[str]:
    """The shapes of the blank words (N/A, k.A., s/d, ...), lower case, of every language."""
    return frozenset(tp.shape_of(word) for word in tp.BLANK_WORDS)


def _part(text: str, group: int) -> str:
    """SQL: the first (1) or second (2) number of a date written like 3/4/2026, blank for any other text."""
    return f"TRY_CAST(nullif(regexp_extract({text}, {lit(tp.AMBIGUOUS_PARTS)}, {group}), '') AS INTEGER)"


def _cells(condition: str) -> str:
    """SQL over (v, c) pairs: the number of cells, not of different texts, where the condition holds."""
    return f"CAST(coalesce(sum(c) FILTER (WHERE {condition}), 0) AS BIGINT)"


def _n(number: int) -> str:
    return f"{number:,}"


def _count(number: int, one: str, many: str | None = None) -> str:
    return f"{number:,} {one if number == 1 else many or one + 's'}"


def _quote(text: Any, width: int = 40) -> str:
    """A cell's text in quotes on one line, cut to fit a sentence."""
    return f'"{shorten(str(text), width)}"'


def _raw(text: str, width: int = 40) -> str:
    """A cell's text in quotes with its spaces left where they are, so stray ones can be seen."""
    flat = re.sub(f"[\t\r\n{_ODD_SPACES}]", " ", text)
    return f'"{flat if len(flat) <= width else flat[: width - 3] + "..."}"'


_NUMBER_SIGN = re.compile(r"\s*(?:n\s*[°º]|№|#)\s*\w", re.IGNORECASE)  # "n° client", "# order"


def _words(name: str) -> list[str]:
    """The words of a column name, lower case, split on anything that is not a letter or a digit of
    any script: order_no, Order No. and orderNo give ["order", "no"]; "Größe (cm)" gives ["größe", "cm"]."""
    spaced = "".join(
        f" {ch}" if ch.isupper() and i and name[i - 1].isalnum() and not name[i - 1].isupper() else ch
        for i, ch in enumerate(name)
    )  # camelCase, in any script
    return [word for word in re.split(r"[\W_]+", lw.norm(spaced)) if word]


def _ends(word: str, endings: Any) -> bool:
    """True for a compound word that ends in one of `endings` ("kundennummer" ends in "nummer")."""
    return any(word.endswith(ending) and len(word) > len(ending) + 2 for ending in endings)


def _id_like(name: str) -> bool:
    """True for a name that says it identifies something, in any language of app/locale_words.py: order_id,
    Order No., zip, PO #, n° client, Kundennummer, numéro client; the "No" of "Yes/No" does not count."""
    words, table = _words(name), lw.table()
    if not words:
        return False
    if name.rstrip().endswith("#") or (_NUMBER_SIGN.match(name) and len(words) > 1):
        return True
    last = words[-1]
    if last in table.id_last or _ends(last, table.id_endings):
        return True
    if len(words) > 1 and last in table.id_after and words[-2:] not in (["yes", "no"], ["or", "no"]):
        return True
    return len(words) > 1 and words[0] in table.id_first and words[1] not in lw.ID_FIRST_NOT_BEFORE


def _date_like(name: str) -> bool:
    """True for a name that says the column holds dates (Datum, fecha, Lieferdatum, shipped at)."""
    words, table = _words(name), lw.table()
    if any(word in table.date_words or _ends(word, table.date_endings) for word in words):
        return True
    return len(words) > 1 and words[-1] in lw.DATE_LAST_WORDS


def _measure_like(name: str) -> bool:
    """True for a name that says the column holds a quantity (units, Menge, montant, Gesamtbetrag)."""
    table = lw.table()
    long = [word for word in table.measure if len(word) >= 5]
    return any(word in table.measure or _ends(word, long) for word in _words(name))


# ---------------------------------------------------------------- the source and one column's survey


@dataclass
class _Source:
    cur: duckdb.DuckDBPyConnection
    ref: str  # what is written after FROM
    kinds: dict[str, str]  # lower-cased column name -> DuckDB type
    rid: str | None = None  # the quoted row id column, when the source has one
    order: str | None = None  # the quoted column rows are listed by

    def one(self, sql: str) -> tuple:
        return self.cur.execute(sql).fetchone()

    def all(self, sql: str) -> list[tuple]:
        return self.cur.execute(sql).fetchall()

    def values(self, q: str) -> str:
        """SQL: the different texts of a column (v) with the number of cells holding each (c).

        Long texts are passed through one by one instead of being grouped, so that a column of
        long comments never has to be held in memory.
        """
        short = f"strlen({q}) <= {_limit("LONG_TEXT")} OR {q} IS NULL"
        return (
            f"(SELECT {q} AS v, count(*) AS c FROM {self.ref} WHERE {short} GROUP BY 1 "
            f"UNION ALL SELECT {q} AS v, 1 AS c FROM {self.ref} WHERE strlen({q}) > {_limit("LONG_TEXT")})"
        )

    def show(self, condition: str) -> dict | None:
        """The "show rows" filter for the rows where a condition on the source's columns holds."""
        if self.rid is None:
            return None
        listed = f"ORDER BY {self.order} LIMIT {SHOW_MAX}"
        rows = self.all(f"SELECT CAST({self.rid} AS VARCHAR) FROM {self.ref} WHERE {condition} {listed}")
        return {"col": RID, "op": "in", "value": [row[0] for row in rows]}


@dataclass
class _Shape:
    text: str  # the shape as written, white space included
    core: str  # ... and without the white space around it
    cells: int
    values: int  # different texts of this shape
    example: str  # one of them
    zeros: int  # cells whose text starts with a zero
    other: bool = False  # some of its texts write digits of another script or full-width forms (app/scripts.py)


@dataclass
class _Survey:
    """One column, counted: every cell is in exactly one of missing, empty, words, long, shapes or beyond."""

    cells: int = 0
    missing: int = 0  # no text at all
    empty: int = 0  # only white space
    long: int = 0  # texts too long to be a number or a date
    words: Counter = field(default_factory=Counter)  # blank word as written -> cells
    shapes: list[_Shape] = field(default_factory=list)  # the cells that say something, commonest shape first
    complete: bool = True  # every shape was looked at (else the rarest ones lie beyond _limit("SHAPES_MAX"))

    @property
    def filled(self) -> int:
        """Cells that say something other than a blank word."""
        return self.cells - self.missing - self.empty - sum(self.words.values())

    def blanks(self) -> list[str]:
        """The blank words of the column, each once in its commonest spelling, commonest first."""
        seen: dict[str, str] = {}
        for word, _ in self.words.most_common():
            seen.setdefault(word.lower(), word)
        return list(seen.values())


def _survey(src: _Source, q: str) -> _Survey:
    """Count one column by shape: one query over its different texts, the commonest shapes kept."""
    white = lit(tp.WHITE)
    shapes = _word_shapes()
    special = f"[{', '.join(lit(shape) for shape in sorted(shapes))}]"
    zero_other = lit(f"^[{tp.WHITE}]*[{sc.zero_class()}]")  # a zero of any script first (٠, ０, ०)
    zero_first = _cells(f"starts_with(ltrim(v, {white}), '0') OR strlen(v) <> length(v) AND regexp_matches(v, {zero_other})")
    rows = src.all(
        "SELECT s, big, n, k, lo, z, sum(n) OVER (), o FROM ("
        f"SELECT s, big, CAST(sum(c) AS BIGINT) AS n, count(*) AS k, min(v) AS lo, "
        f"{zero_first} AS z, bool_or(strlen(v) <> strlen(s)) AS o FROM ("  # o: digits of another script, full-width forms
        f"SELECT {tp.shape_sql('v')} AS s, v, big, c FROM ("
        f"SELECT CASE WHEN strlen({q}) <= {_limit("LONG_TEXT")} THEN {q} END AS v, strlen({q}) > {_limit("LONG_TEXT")} AS big, "
        f"count(*) AS c FROM {src.ref} GROUP BY 1, 2)) GROUP BY 1, 2) "
        f"ORDER BY CASE WHEN s IS NULL THEN 0 WHEN strlen(s) > {WORD_BYTES} THEN 1 "  # blanks and blank words first
        f"WHEN trim(s, {white}) = '' OR list_contains({special}, lower(trim(s, {white}))) THEN 0 ELSE 1 END, n DESC, s "
        f"LIMIT {_limit("SHAPES_MAX") + 1}"
    )
    survey = _Survey(cells=int(rows[0][6]) if rows else 0, complete=len(rows) <= _limit("SHAPES_MAX"))
    for shape, big, cells, values, example, zeros, _, other in rows[:_limit("SHAPES_MAX")]:
        if big:
            survey.long += cells
        elif shape is None:
            survey.missing += cells
        elif not (core := shape.strip(tp.WHITE)):
            survey.empty += cells
        elif lw.norm(core) in shapes:
            survey.words[example.strip(tp.WHITE)] += cells
        else:
            survey.shapes.append(_Shape(shape, core, cells, values, example, zeros, bool(other)))
    return survey


@dataclass
class _Fit:
    """A proposed type counted over the whole column."""

    said: int  # cells that say something
    words: int  # ... of which blank words
    fits: int  # cells the type reads
    extras: tuple = ()

    @property
    def real(self) -> int:
        return self.said - self.words

    @property
    def strays(self) -> int:
        return self.real - self.fits

    def reaches(self, percent: int) -> bool:
        return self.fits > 0 and self.fits * 100 >= percent * self.real


@dataclass
class _Undecided:
    """A date column whose day/month order nothing in it settles; the other date columns may."""

    formats: dict[str, list[str]]  # "mdy" | "dmy" -> the formats of that reading
    default: str  # the order used until something better is known
    example: str  # a cell that reads two ways
    dotted: bool = False  # most of its cells are written 3.4.2026, which is day first wherever it is written


# ---------------------------------------------------------------- one column


class _Column:
    def __init__(self, src: _Source, name: str, declared: str | None = None) -> None:
        self.src, self.name, self.q = src, name, qi(name)
        self.declared = declared  # the family the file declares for every filled cell (app/declared.py), or None
        self.said: list[dict] = []  # notes of a number reading that kept the column a number (declared, measures)
        self.values = src.values(self.q)
        self.survey = _survey(src, self.q)
        self.shapes = self.survey.shapes
        self.filled = self.survey.filled
        self.undecided: _Undecided | None = None
        self.decimal_sign: str | None = None  # "." or ",": the decimal sign the column's own numbers settle (5% of them or more)
        self.two_ways: _Shape | None = None  # a shape of its numbers when they all read with either sign, as different numbers

    # -- counting

    def typed(self, spec: dict) -> dict:
        """A proposal with the column's blank words in it, and "scripts" when a number or date column writes
        digits of another script or full-width forms (SPEC 48)."""
        blanks = self.survey.blanks()
        if self.other and spec["to"] != "bool":
            spec = {**spec, "scripts": True}
        return {**spec, "blanks": blanks} if blanks else spec

    @property
    def other(self) -> bool:
        """Some cells write digits of another script (٣, ３, ३) or full-width forms."""
        return any(shape.other for shape in self.shapes)

    def plain(self, text: str) -> str:
        """SQL of a text of this column with its digits as 0-9 (as it is when the column writes none of another script)."""
        return sc.plain_sql(text) if self.other else text

    def measure(self, spec: dict, *extras: str) -> _Fit:
        """Exact counts for a proposed type; `extras` are further SQL aggregates over (v, c)."""
        counts = [f"NOT {_EMPTY}", f"{tp.blank_sql('v', spec)} AND NOT {_EMPTY}", tp.fits_sql("v", spec)]
        wanted = ", ".join([*(_cells(condition) for condition in counts), *extras])
        row = self.src.one(f"SELECT {wanted} FROM {self.values}")
        return _Fit(row[0], row[1], row[2], tuple(row[3:]))

    def lost(self, spec: dict, with_words: bool) -> tuple[list[dict], int, dict | None]:
        """The texts a type does not read: (the commonest, how many different ones, the rows' filter)."""
        blank = _EMPTY if with_words else tp.blank_sql("v", spec)
        text = f"left(trim(v, {lit(tp.WHITE)}), {_limit("LONG_TEXT")})"  # long texts are told apart by their beginning
        rows = self.src.all(
            f"SELECT t, n, count(*) OVER () FROM (SELECT {text} AS t, CAST(sum(c) AS BIGINT) AS n "
            f"FROM {self.values} WHERE NOT {tp.fits_sql('v', spec)} AND NOT {blank} GROUP BY 1) "
            f"ORDER BY n DESC, t LIMIT {EXAMPLES}"
        )
        words = {word.lower() for word in spec.get("blanks", [])}
        examples = [{"text": text, "rows": cells, "blank_word": text.lower() in words} for text, cells, _ in rows]
        blank = tp.blank_sql(self.q) if with_words else tp.blank_sql(self.q, spec)
        show = self.src.show(f"NOT {tp.fits_sql(self.q, spec)} AND NOT {blank}")
        return examples, (rows[0][2] if rows else 0), show

    # -- the decision

    def decide(self) -> tuple[dict, list[dict]]:
        """(TypeSpec, notes) for the column."""
        found = None
        if self.filled and self.declared:  # the file's own type: only its family is read (G08)
            found = self._yes_no() if self.declared == "bool" else self._dates() if self.declared in ("date", "datetime") else self._numbers()
        elif self.filled:
            found = self._yes_no() or self._dates() or self._numbers()
        spec, notes = found or self._text()
        if spec["to"] == "text":
            notes = notes + self._spaces()
        elif not self.survey.complete:  # the type was proposed from the commonest shapes only: say so, and the setting
            text = (
                f"{self.name}: over {_limit('SHAPES_MAX'):,} value shapes (AUGER_TYPE_SHAPES); type from the commonest."
            )
            notes = notes + [self._note("shapes_cut", "amber", text)]
        return spec, notes

    def _conclude(self, spec: dict, fit: _Fit, notes: list[dict] | None = None) -> tuple[dict, list[dict]] | None:
        """Apply a proposal, call the column "mostly" that type, or drop the proposal (None)."""
        if fit.reaches(_limit("APPLY")):
            notes = list(notes or [])
            if fit.strays or fit.words:
                notes.insert(0, self._stray_note(spec, fit))
            return spec, notes
        self.undecided = None
        if fit.reaches(_limit("HINT")):
            return {"to": "text"}, [self._mostly_note(spec, fit)]
        return None

    def _yes_no(self) -> tuple[dict, list[dict]] | None:
        """Yes/No when the cells are yes and no words of any language (ja / nein, oui / non, sí / no,
        evet / hayır ...), y / n, or t and f together. Other one-letter forms (S / N, J / N) are read
        when the user sets the type, but do not make a column Yes/No by themselves: "S" / "N" is as
        often a compass point."""
        words = set(tp.YES_NO_WORDS)
        letters = {shape.core.lower() for shape in self.shapes if len(shape.core) == 1 and shape.core.isalpha()}
        if {"t", "f"} <= letters <= {"t", "f", "y", "n"}:  # t and f, as a database prints yes and no
            words |= {"t", "f"}
        hits = sum(shape.cells for shape in self.shapes if lw.norm(shape.core) in words)
        if hits * 100 < _limit("HINT") * self.filled:
            return None
        said = {lw.norm(shape.core) for shape in self.shapes if lw.norm(shape.core) in words}
        if self.declared != "bool" and not tp.yes_no_pair(said):  # a yes and a no word of one language (SPEC 48):
            return None  # one word alone ("da", "ya", "Co"), or words of two languages, is a label, not yes / no
        spec = self.typed({"to": "bool"})
        return self._conclude(spec, self.measure(spec))

    # -- dates

    def _dates(self) -> tuple[dict, list[dict]] | None:
        packed_ok = _date_like(self.name) or not _id_like(self.name)  # 20260315 under order_no is not a date
        plain: Counter = Counter()  # format -> cells
        either: Counter = Counter()  # (month-first format, day-first format) -> cells
        examples: dict[str, str] = {}  # format -> a cell written that way
        hits = zoned = dotted = 0
        zone_example = ""
        zones: Counter = Counter()  # the time zone as written after the time ("+99:99", "PST", "Europe/Berlin") -> cells
        names: dict[str, tuple[str, int]] = {}  # month and day names of other languages -> ("month" | "day", number)
        dated = [(shape, tp.date_candidates(shape.core)) for shape in self.shapes]
        dated = [(shape, found) for shape, found in dated if found and (packed_ok or not tp.is_digits(shape.core))]
        support: Counter = Counter()  # format -> cells that could be written that way
        for shape, found in dated:
            support.update({fmt: shape.cells for fmt, _ in found})
        for shape, found in dated:
            hits += shape.cells
            if found[0][1] is None:  # "15 May 2026" has a short and a long month: take the format the column uses most
                first = max(found, key=lambda item: support[item[0]])[0]
                plain[first] += shape.cells
            else:
                pair = tuple(next(fmt for fmt, order in found if order == wanted) for wanted in ("mdy", "dmy"))
                first = pair[0]
                either[pair] += shape.cells
                dotted += shape.cells if "." in first[:8] else 0  # 3.4.2026: the date part is the first 8 characters
            examples.setdefault(first, shape.example.strip(tp.WHITE))
            if any(f"%{part}" in first for part in "bBaA"):
                names.update(tp.names_needed(shape.core))
            if first.endswith("%z"):
                zoned += shape.cells
                zone_example = zone_example or shape.example.strip(tp.WHITE)
                found_zone = re.search(tp.ZONE_PATTERN, shape.example)
                zones[found_zone[1].strip(tp.WHITE) if found_zone else ""] += shape.cells
        days = self._day_numbers() if _date_like(self.name) else None
        if (hits + (days[0] if days else 0)) * 100 < _limit("HINT") * self.filled:
            return None

        notes: list[dict] = []
        order, two_ways = "mdy", None
        if either:
            above, below, above_example, below_example, example = self.src.one(self._order_sql())
            if above and below:
                order, two_ways = ("mdy" if below >= above else "dmy"), ((above, below), (above_example, below_example))
            elif above or below:
                order = "dmy" if above else "mdy"
            else:
                order = "dmy" if dotted * 2 > sum(either.values()) else "mdy"
        formats = {  # a column of day numbers only still names one format, or the usual ones would all be tried
            reading: self._formats(plain, either, reading, bool(two_ways)) or ["%Y-%m-%d"] for reading in ("mdy", "dmy")
        }
        timed = any(tp.has_time(fmt) for fmt in formats[order]) or bool(days and days[1])
        spec = {"to": "datetime", "formats": formats[order]}
        if either:
            spec["day_first"] = order == "dmy"
        if days:
            spec["excel_serial"] = True
        for kind, key in (("month", "month_names"), ("day", "day_names")):
            listed = {word: number for word, (what, number) in sorted(names.items()) if what == kind}
            if listed:
                spec[key] = listed
        settled, unsettled = self._zones(zones)
        if settled:
            spec["zones"] = settled
        spec = self.typed(spec)
        moment = tp.parse_sql("v", spec)
        fit = self.measure(spec, _cells(f"{moment} <> date_trunc('day', {moment})") if timed else "0")
        if not fit.extras[0]:  # no cell has a time of day other than midnight
            spec["to"] = "date"
        if either and not (above or below):
            self.undecided = _Undecided(formats, order, example.strip(tp.WHITE), dotted * 2 > sum(either.values()))

        if two_ways:
            notes.append(self._two_orders_note(order, *two_ways, sum(either.values())))
        layouts: Counter = Counter()  # format as it is read, its time zone marker aside -> cells
        written: dict[str, str] = {}  # ... -> a cell written that way
        read_as = {fmt: fmt for fmt in plain} | {pair[0]: pair[1 if order == "dmy" else 0] for pair in either}
        for first, cells in (*plain.items(), *((pair[0], cells) for pair, cells in either.items())):
            fmt = read_as[first].removesuffix("%z")
            layouts[fmt] += cells
            written.setdefault(fmt, examples[first])
        if len(layouts) > 1:
            notes.append(self._formats_note(layouts, written))
        if zoned:
            text = (
                f"{self.name}: {_count(zoned, 'cell names', 'cells name')} a time zone "
                f"(such as {_quote(zone_example)}); read as UTC."
            )
            kept = sum(zones[zone] for zone in unsettled)
            if kept:
                text += (
                    f" {_n(kept)} with {', '.join(sorted(unsettled))} (more than one zone): kept as written."
                )
            notes.append(self._note("time_zones", "amber", text, rows=zoned, kept=kept))
        if days:
            notes.append(self._day_numbers_note(days[0], days[2]))
        weeks = {fmt: cells for fmt, cells in plain.items() if tp.is_week(fmt)}
        if weeks:  # ISO week dates are read as days: the week alone as its Monday (SPEC 48)
            week_example = examples[max(weeks, key=weeks.get)]
            day = self.src.one(f"SELECT CAST(CAST({tp.parse_sql(lit(week_example), spec)} AS DATE) AS VARCHAR)")[0]
            text = f"{self.name}: {_count(sum(weeks.values()), 'cell')} ISO week dates, read as days ({_quote(week_example)} is {day})."
            notes.append(self._note("week_dates", "note", text, rows=sum(weeks.values())))
        return self._conclude(spec, fit, notes)

    @staticmethod
    def _zones(zones: Counter) -> tuple[dict[str, Any], list[str]]:
        """(the spec's "zones": abbreviations of several meanings that the column settles -> minutes, and zone
        names of the tz database -> "tz"; the zones written that cannot be converted)."""
        abbreviations = {zone for zone in zones if zone.isalpha() and zone.upper() != "Z"}
        settled = tp.settle_zones(abbreviations)
        known = tp.zone_offsets()
        spec: dict[str, Any] = {zone: minutes for zone, minutes in settled.items() if zone not in known}
        spec |= {zone: "tz" for zone in zones if "/" in zone and tp.is_zone_name(zone)}
        unsettled = sorted(zone for zone in zones if zone and zone not in spec and zone.upper() != "Z"
                           and (zone in abbreviations and zone not in known or "/" in zone))  # fmt: skip
        return spec, unsettled

    def _order_sql(self) -> str:
        """Cells whose first / second part is above 12, one example of each, and one cell that has such parts."""
        first, second = (_part(self.plain("v"), group) for group in (1, 2))
        return (
            f"SELECT {_cells('a > 12')}, {_cells('b > 12')}, min(v) FILTER (WHERE a > 12), "
            "min(v) FILTER (WHERE b > 12), min(v) FILTER (WHERE a IS NOT NULL) "
            f"FROM (SELECT v, c, {first} AS a, {second} AS b FROM {self.values})"
        )

    @staticmethod
    def _formats(plain: Counter, either: Counter, order: str, both: bool) -> list[str]:
        """The formats a date column is read with: commonest first, the other order last when both occur."""
        counts = Counter(plain)
        spare = []
        for (month_first, day_first), cells in either.items():
            chosen, other = (month_first, day_first) if order == "mdy" else (day_first, month_first)
            counts[chosen] += cells
            spare += [other] if both else []
        formats = [fmt for fmt, _ in sorted(counts.items(), key=lambda item: (-item[1], item[0]))] + sorted(spare)
        return [fmt for fmt in formats if fmt + "%z" not in formats]  # a format ending in %z reads the bare form too

    def _day_numbers(self) -> tuple[int, bool, str] | None:
        """(cells, some carry a time of day, an example) when all plain numbers of the column are likely day numbers."""
        if not any(_DAY_NUMBER_RE.fullmatch(shape.core) for shape in self.shapes):
            return None
        low, high = tp.serial_likely()
        number = tp.parse_sql("v", {"to": "decimal", **({"scripts": True} if self.other else {})})
        cells, inside, timed, example = self.src.one(
            f"SELECT {_cells('x IS NOT NULL')}, {_cells(f'x >= {low} AND x < {high + 1}')}, {_cells('x <> floor(x)')}, "
            f"min(v) FILTER (WHERE x IS NOT NULL) FROM (SELECT v, c, {number} AS x FROM {self.values})"
        )
        return (cells, timed > 0, example.strip(tp.WHITE)) if cells and inside == cells else None

    # -- numbers and identifiers

    def _numbers(self, comma: bool | None = None) -> tuple[dict, list[dict]] | None:
        """The column as numbers. `comma` says which decimal sign to read them with; None lets the
        cells decide (the reading that takes more of them, the decimal point when both take the same)."""
        self.said = []
        readings = {
            sign: [(shape, tp.number_shape(shape.core, sign)) for shape in self.shapes] for sign in (False, True)
        }
        cells = {sign: sum(shape.cells for shape, need in found if need) for sign, found in readings.items()}
        if comma is None and self.declared:  # the reader wrote the file's numbers with a decimal point: no vote for the table
            comma = False
        if comma is None:
            comma = cells[True] > cells[False]
            if cells[True] != cells[False]:
                alone = sum(shape.cells for (shape, need), (_, other) in zip(readings[comma], readings[not comma]) if need and not other)
                if alone * 100 >= (100 - _limit("APPLY")) * cells[comma]:  # one odd cell decides its own column, not the table's
                    self.decimal_sign = "," if comma else "."
            else:  # read the same either way, unless a point or a comma is written in them
                signed = [shape for shape, need in readings[False] if need and _SIGNS.search(shape.core)]
                text = self.plain("v")  # digits of any script as 0-9
                zero = [bool(found) for found in self.src.one(
                    f"SELECT {', '.join(_cells(f'regexp_full_match({text}, {lit(pattern)})') for pattern in _ZERO_FIRST)} "
                    f"FROM {self.values}"
                )] if signed else [False, False]  # fmt: skip
                if zero[0] != zero[1]:  # "0.125" is an eighth, never 125: the sign after a single zero is the decimal sign
                    comma = zero[1]
                    self.decimal_sign = "," if comma else "."
                elif signed:
                    self.two_ways = signed[0]
        needs = [(shape, need) for shape, need in readings[comma] if need]
        long_digits = [shape for shape in self.shapes if tp.is_digits(shape.core) and len(shape.core) >= _limit("ID_DIGITS")]
        if (cells[comma] + sum(shape.cells for shape in long_digits)) * 100 < _limit("HINT") * self.filled:
            return None
        whole = all(need["whole"] for _, need in needs)
        spec: dict = {"to": "int" if whole else "decimal"}
        for flag in ("clean", "percent", "multipliers"):
            if any(need[flag] for _, need in needs):
                spec[flag] = True
        codes = sorted({  # ISO 4217 codes beyond the usual ones: parse_sql reads those the spec names
            mark for shape, need in needs if need["clean"] for mark in tp.currency_marks(shape.core)
            if re.fullmatch("[A-Z]{3}", mark) and mark in lw.table().currency_codes
        } - set(tp.LEGACY_CODES))  # fmt: skip
        if codes:
            spec["currencies"] = codes
        if comma:
            spec["decimal_comma"] = True
        spec = self.typed(spec)
        digits = [shape for shape in self.shapes if tp.is_digits(shape.core)]
        if sum(shape.cells for shape in digits) * 100 >= _limit("APPLY") * self.filled:  # a column of digits: an identifier?
            kept = self._identifier(spec, digits)
            if kept:
                return kept
        squashed = [shape for shape, need in needs if need["squashed"]]
        if squashed:
            pattern = lit(f"[{tp.WHITE}]*{_BIG_EXPONENT}[{tp.WHITE}]*")
            big = self.src.one(f"SELECT {_cells(f'regexp_full_match(v, {pattern})')} FROM {self.values}")[0]
            if big:
                text = (
                    f"{self.name}: {_count(big, 'value', 'values')} in a spreadsheet's short form "
                    f"(such as {_quote(squashed[0].example.strip(tp.WHITE))}), digits lost; stays text."
                )
                return {"to": "text", "id": True}, [self._note("squashed_numbers", "red", text, rows=big)]
        written = self._currencies(needs)
        if len(written) > 1:  # money in several currencies is no one number column (G13)
            return {"to": "text"}, [self._mixed_note(spec, written)]
        if written and self.survey.complete:  # one currency: the page shows its sign (SPEC 30, "currency")
            spec["currency"] = next(iter(written.values()))[0][0]
        return self._conclude(spec, self.measure(spec), self.said)

    def _currencies(self, needs: list[tuple[_Shape, dict]]) -> dict[str, list[tuple[str, int, _Shape]]]:
        """The currencies the number cells of a column name: {currency: [(the sign as written, cells, a shape that
        has it)]}, signs of one currency commonest first, currencies commonest first; {} when no cell names one."""
        written: dict[str, list[tuple[str, int, _Shape]]] = {}
        for shape, need in needs:
            marks = tp.currency_marks(shape.core) if need["clean"] else []
            if marks:
                sign = marks[0]
                named = lw.table().currency_of_sign.get(sign.upper(), sign.upper())
                written.setdefault(named, []).append((sign, shape.cells, shape))
        totals: dict[str, Counter] = {currency: Counter() for currency in written}
        for currency, found in written.items():
            for sign, cells, _ in found:
                totals[currency][sign] += cells
        ranked = sorted(written, key=lambda currency: (-sum(totals[currency].values()), currency))
        return {currency: sorted(written[currency], key=lambda item: (-totals[currency][item[0]], item[0])) for currency in ranked}

    def _mixed_note(self, spec: dict, written: dict[str, list[tuple[str, int, _Shape]]]) -> dict:
        """The column stays text: its cells name more than one currency. Standardize units with rates takes it from
        there; the fix reads it as numbers with the signs dropped."""
        currencies = []
        for currency, found in written.items():
            signs: Counter = Counter()
            for sign, cells, _ in found:
                signs[sign] += cells
            currencies.append({"currency": currency, "sign": signs.most_common(1)[0][0], "rows": sum(signs.values())})
        shown = ", ".join(f"{item['sign']} ({_count(item['rows'], 'cell')})" for item in currencies)
        text = f"{self.name} stays text: {len(currencies)} currencies, {shown}."
        others = [shape.text for item in currencies[1:] for _, _, shape in written[item["currency"]]]
        show = self.src.show(f"{tp.shape_sql(self.q)} IN ({', '.join(lit(shape) for shape in others)})")
        rows = sum(item["rows"] for item in currencies[1:])
        label = FAMILY_LABEL[spec["to"]]
        fixes = [{
            "label": f"Read {self.name} as {label}",
            "step": {"op": "set_types", "params": {"columns": {self.name: spec}}},
            "assumption": f"Read {self.name} as numbers, the signs of {len(currencies)} currencies dropped",
        }]  # fmt: skip
        return self._note("mixed_currencies", "amber", text, rows=rows, currencies=currencies, show=show, fixes=fixes)

    def _identifier(self, spec: dict, digits: list[_Shape]) -> tuple[dict, list[dict]] | None:
        """A column of digits that must stay text, with the reason; None when it is a quantity."""
        cells = sum(shape.cells for shape in digits)
        zeros = [shape for shape in digits if len(shape.core) > 1 and shape.zeros]
        lengths = {len(shape.core) for shape in digits}
        different = sum(shape.values for shape in digits)
        measure = _measure_like(self.name)  # 007 under "units" is a quantity typed carelessly (a tie-break)
        shaped = (  # one length of many digits, nearly all different: an identifier by its values alone
            self.survey.complete
            and len(lengths) == 1
            and min(lengths) >= _limit("ID_LENGTH")
            and cells >= _limit("ID_MIN_VALUES")
            and different * 100 >= _limit("ID_DISTINCT") * cells
            and not measure
        )
        fixable = True
        if zeros and not measure and not self.declared:  # a number the file declares has no leading zero to keep
            count = sum(shape.zeros for shape in zeros)
            pattern = lit(f"[{tp.WHITE}]*[{sc.zero_class()}][{sc.digit_class()}]+[{tp.WHITE}]*")  # a zero of any script
            example = self.src.one(f"SELECT min(v) FROM {self.values} WHERE regexp_full_match(v, {pattern})")[0]
            why = (
                f"{_count(count, 'value starts', 'values start')} with a zero "
                f"(such as {_quote(example.strip(tp.WHITE))}), which a number would drop"
            )
        elif max(lengths) >= _limit("ID_DIGITS"):
            fixable = False
            why = f"its values have up to {max(lengths)} digits, more than a number keeps exactly"
        elif self.declared:  # the file's own type wins over the name and the shape of the digits (G08)
            if shaped or _id_like(self.name):
                self.said.append(self._declared_note(spec))
            return None
        elif _id_like(self.name):  # the name breaks a tie the values leave, unless they are quantities (G08)
            because = self._measures(spec, digits)
            if because:
                self.said.append(self._measures_note(spec, because))
                return None
            why = "its name says it identifies something, so it is not a quantity to add up"
        elif shaped:
            why = f"identifier: {min(lengths)} digits, {_n(different)} of {_n(cells)} different"
        else:
            return None
        label = FAMILY_LABEL[spec["to"]]
        fixes = [{
            "label": f"Read {self.name} as {label}",
            "step": {"op": "set_types", "params": {"columns": {self.name: spec}}},
            "assumption": f"Read {self.name} as a number, although {why}",
        }] if fixable else []  # fmt: skip
        notes = [self._note("identifier", "note", f"{self.name} stays text: {why}.", fixes=fixes)]
        return {"to": "text", "id": True}, notes + self._lost_zeros(digits, cells)

    def _measures(self, spec: dict, digits: list[_Shape]) -> str | None:
        """Why the numbers of a column are quantities whatever its name says, or None: a value below zero, a value
        with decimals, or values that repeat (fewer than AUGER_ID_DISTINCT_PERCENT of them different) and lie spread
        over their range (from single digits up to several digits, no length in LOST_ZEROS percent of the cells, and
        fewer different values than AUGER_ID_FILL_PERCENT of the whole numbers from the smallest to the largest). Keys
        repeat too, but fill their range (1 to 50, every one used) or keep a length of their own (postal codes 94105
        and 2134, which lost the zero of 02134)."""
        number = tp.parse_sql("v", {**spec, "to": "decimal"})
        cells, below, broken, different, low, high = self.src.one(
            f"SELECT {_cells('x IS NOT NULL')}, {_cells('x < 0')}, {_cells('x <> trunc(x)')}, "
            f"count(DISTINCT x), min(x), max(x) FROM (SELECT v, c, {number} AS x FROM {self.values})"
        )
        if below:
            return f"{_count(below, 'value is', 'values are')} below zero"
        if broken:
            return f"{_count(broken, 'value has', 'values have')} decimals"
        lengths: Counter = Counter()
        for shape in digits:
            lengths[len(shape.core)] += shape.cells
        varied = max(lengths.values(), default=0) * 100 < LOST_ZEROS * sum(lengths.values())  # not codes of one length that lost zeros
        units = min(lengths, default=0) == 1 < max(lengths, default=0)  # from single digits up: a code keeps a length of its own
        repeat = different * 100 < _limit("ID_DISTINCT") * cells
        spread = varied and units and different * 100 < _limit("ID_FILL") * (high - low + 1)
        if repeat and spread:
            return f"{_n(different)} different values from {_plain(low)} to {_plain(high)} repeat"
        return None

    def _measures_note(self, spec: dict, because: str) -> dict:
        """The column is a number although its name reads as an identifier: its values say it is a quantity."""
        text = f"{self.name}: {FAMILY_LABEL[spec['to']]} although its name reads as an identifier: {because}."
        return self._note("measures", "note", text, fixes=self._text_fix("its name reads as an identifier"))

    def _declared_note(self, spec: dict) -> dict:
        """The column is a number because the file declares it one, whatever its name or its digits suggest."""
        text = f"{self.name}: {FAMILY_LABEL[spec['to']]}, as the file declares it."
        return self._note("declared", "note", text, fixes=self._text_fix("the file declares numbers"))

    def _text_fix(self, although: str) -> list[dict]:
        return [{
            "label": f"Read {self.name} as {FAMILY_LABEL['text']}",
            "step": {"op": "set_types", "params": {"columns": {self.name: {"to": "text", "id": True}}}},
            "assumption": f"Read {self.name} as text, although {although}",
        }]  # fmt: skip

    def _lost_zeros(self, digits: list[_Shape], cells: int) -> list[dict]:
        """A note when most values of an identifier have one length and the rest are shorter."""
        by_length: Counter = Counter()
        for shape in digits:
            by_length[len(shape.core)] += shape.cells
        if not by_length:
            return []
        usual, most = max(by_length.items(), key=lambda item: (item[1], item[0]))
        short = cells - most
        if not short or usual != max(by_length) or most * 100 < LOST_ZEROS * cells:
            return []
        example = min((shape for shape in digits if len(shape.core) < usual), key=lambda shape: -shape.cells).example
        pattern = lit(f"[0-9]{{1,{usual - 1}}}")
        expr = f"CASE WHEN regexp_full_match({self.q}, {pattern}) THEN lpad({self.q}, {usual}, '0') ELSE {self.q} END"
        text = (
            f"{self.name}: {_count(short, 'value', 'values')} under {usual} digits "
            f"(such as {_quote(example.strip(tp.WHITE))})."
        )
        fixes = [{
            "label": f"Put the zeros back ({usual} digits)",
            "step": {"op": "formula", "params": {"name": self.name, "expr": expr}},
            "assumption": f"Padded {self.name} with leading zeros to {usual} digits ({_count(short, 'value')})",
        }]  # fmt: skip
        return [self._note("lost_zeros", "amber", text, rows=short, fixes=fixes)]

    # -- text

    def _text(self) -> tuple[dict, list[dict]]:
        spec: dict = {"to": "text"}
        lengths = {len(shape.core) for shape in self.shapes}
        different = sum(shape.values for shape in self.shapes)
        code = (
            self.survey.complete
            and not self.survey.long
            and len(lengths) == 1
            and min(lengths) >= _limit("ID_LENGTH")
            and self.filled >= _limit("ID_MIN_VALUES")
            and all("9" in shape.core and " " not in shape.core for shape in self.shapes)
            and different * 100 >= _limit("ID_DISTINCT") * self.filled
        )
        if self.filled and (_id_like(self.name) or code):
            spec["id"] = True
        return spec, []

    def _spaces(self) -> list[dict]:
        """The `spaces` note of a text column whose cells need tidying (none: an empty list)."""
        untidy = [shape for shape in self.shapes if _UNTIDY_RE.search(shape.text)]
        if self.survey.complete and not self.survey.long:
            cells = sum(shape.cells for shape in untidy)
            example = untidy[0].example if untidy else ""
        else:  # some cells were not grouped by shape: count in SQL
            cells, example = self.src.one(
                f"SELECT {_cells('TRUE')}, min(v) FROM {self.values} "
                f"WHERE regexp_matches(v, {lit(_UNTIDY)}) AND NOT {_EMPTY}"
            )
        if not cells:
            return []
        text = (
            f"{self.name}: {_count(cells, 'cell has', 'cells have')} stray spaces, such as {_raw(example)}."
        )
        return [self._note("spaces", "note", text, rows=cells)]

    # -- notes

    def _note(self, kind: str, level: str, text: str, **more: Any) -> dict:
        return {"col": self.name, "kind": kind, "level": level, "text": text, **more}

    @staticmethod
    def _listed(examples: list[dict], different: int) -> str:
        shown = ", ".join(f"{_quote(example['text'])} x{_n(example['rows'])}" for example in examples)
        return shown + (f" and {_count(different - len(examples), 'other text')}" if different > len(examples) else "")

    def _stray_note(self, spec: dict, fit: _Fit) -> dict:
        examples, different, show = self.lost(spec, with_words=True)
        lost = fit.strays + fit.words
        one, many = _KIND[spec["to"]]
        is_not = f"is not {one}" if lost == 1 else f"are not {many}"
        text = (
            f"{self.name}: {_n(lost)} of {_n(fit.said)} filled cells {is_not}: "
            f"{self._listed(examples, different)}; read as blank."
        )
        strays = [example["text"] for example in examples if not example["blank_word"]]
        level = "note" if not fit.strays else "red" if any(re.search("[0-9]", stray) for stray in strays) else "amber"
        return self._note(
            "stray_cells", level, text, rows=lost, blank_words=fit.words, examples=examples, show=show
        )

    def _mostly_note(self, spec: dict, fit: _Fit) -> dict:
        examples, different, show = self.lost(spec, with_words=False)
        one, many = _KIND[spec["to"]]
        label = FAMILY_LABEL[spec["to"]]
        text = (
            f"{self.name} stays text: {_n(fit.fits)} of {_n(fit.real)} filled cells are {many}; "
            f"{_n(fit.strays)} not: {self._listed(examples, different)}."
        )
        became = _count(fit.strays, "cell that is", "cells that are")
        fixes = [{
            "label": f"Read {self.name} as {label}",
            "step": {"op": "set_types", "params": {"columns": {self.name: spec}}},
            "assumption": f"Read {self.name} as {many}; {became} not became blank",
        }]  # fmt: skip
        more = {"rows": fit.strays, "examples": examples, "show": show, "spec": spec, "fixes": fixes}
        return self._note("mostly", "amber", text, **more)

    def _two_orders_note(self, order: str, counts: tuple[int, int], examples: tuple[str, str], either: int) -> dict:
        """`counts` and `examples`: the cells that can only be day/month, then those that can only be month/day."""
        reading = "month/day" if order == "mdy" else "day/month"
        (first, second), rest = counts, max(either - sum(counts), 0)
        day_first, month_first = (_quote(example.strip(tp.WHITE)) for example in examples)
        text = (
            f"{self.name} is written two ways: {_count(first, 'cell')} day/month only (such as {day_first}), "
            f"{_n(second)} month/day only (such as {month_first}); {_n(rest)} either way, read as {reading}."
        )
        against = _part(self.plain(self.q), 1 if order == "mdy" else 2)  # the cells that go against the order chosen
        show = self.src.show(f"{against} > 12")
        return self._note("two_date_orders", "red", text, rows=min(first, second), show=show)

    def _formats_note(self, layouts: Counter, examples: dict[str, str]) -> dict:
        ranked = sorted(layouts.items(), key=lambda item: (-item[1], item[0]))
        shown = ", ".join(f"{_quote(examples[fmt])} ({_count(cells, 'cell')})" for fmt, cells in ranked[:EXAMPLES])
        more = f" and {_count(len(ranked) - EXAMPLES, 'other')}" if len(ranked) > EXAMPLES else ""
        text = f"{self.name} is written in {len(ranked)} date formats: {shown}{more}."
        formats = [{"format": fmt, "rows": cells, "example": examples[fmt]} for fmt, cells in ranked]
        return self._note("date_formats", "note", text, formats=formats)

    def _day_numbers_note(self, cells: int, example: str) -> dict:
        as_date = tp.parse_sql(lit(example), {"to": "date", "excel_serial": True, "formats": ["%Y-%m-%d"]})
        day = self.src.one(f"SELECT CAST({as_date} AS VARCHAR)")[0]
        text = (
            f"{self.name}: {_count(cells, 'cell holds', 'cells hold')} a spreadsheet day number; "
            f"read as dates ({example} is {day})."
        )
        return self._note("day_numbers", "note", text, rows=cells)


# ---------------------------------------------------------------- day or month first, settled across columns


def _moment(src: _Source, name: str, spec: dict) -> str:
    """SQL: a date column of the source as a TIMESTAMP, whether it is text still or typed already."""
    kind = src.kinds.get(name.lower(), "VARCHAR")
    value = tp.parse_sql(qi(name), spec) if kind == "VARCHAR" else qi(name)
    return f"CAST({value} AS TIMESTAMP)"


def _against(src: _Source, column: _Column, spec: dict, others: dict[str, dict]) -> dict[str, int]:
    """Per reading of an undecided column, the rows on which it falls on the unusual side of the other date columns."""
    against = {"mdy": 0, "dmy": 0}
    readings = column.undecided.formats
    month_first, day_first = (
        _moment(src, column.name, {**spec, "formats": readings[order]}) for order in ("mdy", "dmy")
    )
    for other, other_spec in others.items():
        counts = src.one(
            "SELECT count(*) FILTER (WHERE m < d), count(*) FILTER (WHERE m > d), count(*) FILTER (WHERE x < d), "
            f"count(*) FILTER (WHERE x > d) FROM (SELECT {month_first} AS m, {day_first} AS x, "
            f"{_moment(src, other, other_spec)} AS d FROM {src.ref})"
        )
        against["mdy"] += min(counts[0], counts[1])
        against["dmy"] += min(counts[2], counts[3])
    return against


def _settle_order(
    src: _Source, column: _Column, types: dict[str, dict], undecided: set[str], file_says: str | None
) -> list[dict]:
    """Settle the day/month order of a column whose every date reads both ways (3/4/2026), from what
    else the file says; else keep the column text. Updates `types` and returns the column's notes.

    In this order: another date column of the table written with the order decided by its own values;
    the order that goes against the table's other date columns on fewer rows; dates written with
    points (3.4.2026, day first wherever it is written); `file_says` (the file is separated by
    semicolons or writes decimals with a comma, as files do where the day comes first). Nothing of
    these: the column stays text, with a note, and the user picks the order in Cast type.
    """
    pending, spec, name = column.undecided, types[column.name], column.name
    dated = {other: other_spec for other, other_spec in types.items()
             if other_spec["to"] in ("date", "datetime") and other not in undecided}  # fmt: skip
    orders = {("dmy" if other_spec["day_first"] else "mdy") for other_spec in dated.values() if "day_first" in other_spec}
    order, why = None, ""
    if len(orders) == 1:
        order = next(iter(orders))
        written = [other for other, other_spec in dated.items() if "day_first" in other_spec]
        why = f"{_and(written[:3])} {'is' if len(written) == 1 else 'are'} written {_reading(order)}"
    if order is None and dated:
        others = dict(list(dated.items())[:GAP_COLUMNS])
        try:
            against = _against(src, column, spec, others)
        except duckdb.InterruptException:
            raise
        except Exception:  # noqa: BLE001 - the other signals still apply
            log.warning("could not compare %s with the other date columns of %s", name, src.ref, exc_info=True)
            against = {"mdy": 0, "dmy": 0}
        if against["mdy"] != against["dmy"]:
            order = min(against, key=against.get)
            why = (
                f"the other order goes against {_and(list(others)[:3])} on {_count(max(against.values()), 'row')}, "
                f"this one on {_n(against[order])}"
            )
    if order is None and pending.dotted:
        order, why = "dmy", "its dates are written with points"
    if order is None and file_says:
        order, why = "dmy", file_says
    first, second = (int(part) for part in re.match(tp.AMBIGUOUS_PARTS, sc.plain(pending.example)).groups())
    readings = {"mdy": (first, second), "dmy": (second, first)}  # (month, day)
    said = {key: f"{calendar.month_name[month]} {day}" for key, (month, day) in readings.items()}
    fixes = [{
        "label": f"Read {name} as {_reading(key)}",
        "step": {"op": "set_types", "params": {"columns": {name: {**spec, "formats": pending.formats[key], "day_first": key == "dmy"}}}},
        "assumption": f"Read {name} as {_reading(key)}/year ({_quote(pending.example)} is {said[key]})",
    } for key in ("dmy", "mdy")]  # fmt: skip
    if order is None:
        types[name] = {"to": "text"}
        text = (
            f"{name} stays text: every date reads both ways "
            f"({_quote(pending.example)} is {said['dmy']} or {said['mdy']})."
        )
        return [column._note("day_or_month", "amber", text, day_first=None, fixes=fixes)]
    spec["formats"], spec["day_first"] = pending.formats[order], order == "dmy"
    text = f"{name}: every date reads both ways; read as {_reading(order)} ({_quote(pending.example)} is {said[order]}): {why}."
    assumption = f"Read {name} as {_reading(order)}/year: {why}"
    return [column._note("day_or_month", "amber", text, assumption=assumption, day_first=order == "dmy", fixes=fixes)]


def _reading(order: str) -> str:
    return "month/day" if order == "mdy" else "day/month"


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _plain(value: Any) -> str:
    """A number as a note writes it: digits and at most a decimal point, so that nobody has to guess again."""
    if isinstance(value, float):
        return f"{value:.10f}".rstrip("0").rstrip(".")
    return str(value)


def _settle_sign(src: _Source, column: _Column, types: dict[str, dict], notes: list[dict], commas: list[str]) -> None:
    """Read a column of numbers that go with either decimal sign with the decimal comma, as the rest of its table does.

    `commas` are the columns of the table that write a decimal comma (none: the file is separated
    by semicolons). Updates the column's spec and notes in place and adds the `decimal_sign` note.
    """
    name, first = column.name, types[column.name]
    found = column._numbers(comma=True)
    if found is None or found[0]["to"] not in ("int", "decimal"):
        return
    example = column.two_ways.example.strip(tp.WHITE)
    read = lambda spec: _plain(src.one(f"SELECT {tp.parse_sql(lit(example), spec)}")[0])  # noqa: E731
    now, instead = read(found[0]), read(first)
    if now == instead:
        return
    types[name], notes[:] = found
    if commas:
        listed = commas if len(commas) <= 3 else [*commas[:3], _count(len(commas) - 3, "other column")]
        shown = " and ".join(part for part in (", ".join(listed[:-1]), listed[-1]) if part)
        why = f"{shown} {'writes' if len(commas) == 1 else 'write'} decimals with a comma"
    else:
        why = "the file is separated by semicolons"
    if "." in column.two_ways.core:
        text = (
            f"{name}: the point is read as a thousands separator ({_quote(example)} is {now}): {why}."
        )
    else:
        text = (
            f"{name}: the comma is read as the decimal sign ({_quote(example)} is {now}): {why}."
        )
    fixes = [{
        "label": f"Read {_quote(example)} as {instead} in {name}",
        "step": {"op": "set_types", "params": {"columns": {name: first}}},
        "assumption": f"Read {name} so that {_quote(example)} is {instead}",
    }]  # fmt: skip
    assumption = f"Read {name} so that {_quote(example)} is {now}: {why}"
    notes.append(column._note("decimal_sign", "amber", text, decimal_comma=True, assumption=assumption, fixes=fixes))


# ---------------------------------------------------------------- the public function


def _source(cur: duckdb.DuckDBPyConnection, source_sql: str) -> _Source:
    text = str(source_sql).strip().rstrip(";").strip()
    ref = f"({text})" if re.match(r"(?i)(select|with|from|values|table)\b", text) else text
    kinds = {row[0].lower(): row[1] for row in cur.execute(f"DESCRIBE SELECT * FROM {ref}").fetchall()}
    rid = qi(RID) if RID in kinds else None
    return _Source(cur, ref, kinds, rid, qi(ORD) if ORD in kinds else rid)


CHUNK_COLUMNS = 50  # a source wider than this is read a part at a time: this many columns ...
CHUNK_CELLS = 5_000_000  # ... or fewer, so that a part holds at most this many cells


@contextmanager
def _narrowed(src: _Source, names: list[str]) -> Iterator[_Source]:
    """`src` narrowed to some of its columns (and its row id and order): a temporary table, so that the
    many small queries on each column do not bind every column of a wide source again (a 1,000-column
    source took 9 ms a query that way, 1 ms from the part)."""
    hidden = [name for name in (RID, ORD) if name in src.kinds]
    table = f"temp.{qi(f'__infer_part_{id(names)}')}"
    picked = ", ".join(qi(name) for name in [*names, *hidden])
    src.cur.execute(f"CREATE OR REPLACE TEMP TABLE {table} AS SELECT {picked} FROM {src.ref}")
    try:
        kinds = {name.lower(): src.kinds[name.lower()] for name in [*names, *hidden]}
        yield _Source(src.cur, table, kinds, src.rid, src.order)
    finally:
        src.cur.execute(f"DROP TABLE IF EXISTS {table}")


def _parts(src: _Source, names: list[str]) -> list[list[str]]:
    """The columns of a source in the parts they are looked at in (one part: the source itself)."""
    if len(src.kinds) <= CHUNK_COLUMNS or not names:
        return [names]
    rows = src.one(f"SELECT count(*) FROM {src.ref}")[0] or 1
    size = max(1, min(CHUNK_COLUMNS, CHUNK_CELLS // rows))
    return [names[start : start + size] for start in range(0, len(names), size)]


def infer_types(
    cur: duckdb.DuckDBPyConnection, source_sql: str, columns: list, delimiter: str | None = None,
    declared: dict[str, str] | None = None,
) -> dict:  # fmt: skip
    """The type of every column, the columns to tidy, and what the user should know (see the module docstring)."""
    declared = declared or {}
    src = _source(cur, source_sql)
    types: dict[str, dict] = {}
    notes: dict[str, list[dict]] = {}
    tidy: list[str] = []
    looked_at: dict[str, _Column] = {}
    texts: list[str] = []
    for item in columns:
        name = str(item["name"] if isinstance(item, dict) else item)
        if name in HIDDEN or name in types or name in texts:
            continue
        kind = src.kinds.get(name.lower())
        if kind == "VARCHAR":
            texts.append(name)
            types[name] = {"to": "text"}  # keeps the order of the columns asked for
        elif kind is None:
            text = f'The column "{name}" is not in this table; type not read.'
            notes[name] = [{"col": name, "kind": "not_checked", "level": "amber", "text": text}]
        elif family(kind) in FAMILIES:
            types[name] = {"to": family(kind)}
    for names in _parts(src, texts):
        with _narrowed(src, names) if len(names) < len(texts) or len(src.kinds) > CHUNK_COLUMNS else nullcontext(src) as part:
            for name in names:
                try:
                    column = _Column(part, name, declared.get(name))
                    types[name], notes[name] = column.decide()
                    looked_at[name] = column
                except duckdb.InterruptException:
                    raise
                except Exception:  # noqa: BLE001 - one column that cannot be read must not stop the others
                    log.warning("could not work out the type of %s in %s", name, src.ref, exc_info=True)
                    text = f"{name}: type not read, stays text."
                    types[name] = {"to": "text"}
                    notes[name] = [{"col": name, "kind": "not_checked", "level": "amber", "text": text}]

    def whole(column: _Column) -> _Column:
        """The column read over the whole source, for what compares columns. Made only for a column that is
        compared (agent memory, G14): its SQL repeats the source's, which for every column of a wide table at
        once held 355 MB of text (3,000 columns)."""
        column.src, column.values = src, src.values(column.q)
        return column

    numbers = [name for name, column in looked_at.items() if types[name]["to"] in ("int", "decimal")]
    commas = [name for name in numbers if looked_at[name].decimal_sign == ","]
    points = [name for name in numbers if looked_at[name].decimal_sign == "."]
    if commas and len(commas) >= len(points) or delimiter == ";" and not points:
        for name in [name for name in numbers if looked_at[name].two_ways]:
            try:
                _settle_sign(src, whole(looked_at[name]), types, notes[name], commas)
            except duckdb.InterruptException:
                raise
            except Exception:  # noqa: BLE001 - the column stays as it reads on its own
                log.warning("could not settle the decimal sign of %s in %s", name, src.ref, exc_info=True)
    undecided = {name for name, column in looked_at.items() if column.undecided}
    if delimiter == ";":
        file_says = "the file is separated by semicolons, as files are where the day comes first"
    elif commas or any(spec.get("decimal_comma") for spec in types.values()):
        file_says = "the table writes decimals with a comma, as files do where the day comes first"
    else:
        file_says = None
    for name in [name for name in looked_at if name in undecided]:
        settled = _settle_order(src, whole(looked_at[name]), types, undecided, file_says)
        if types[name]["to"] == "text":
            notes[name] = settled  # the notes of a date column do not hold for text
        else:
            notes[name].extend(settled)
    for name, spec in types.items():
        if spec["to"] == "text" and any(note["kind"] == "spaces" for note in notes.get(name, [])):
            tidy.append(name)
    return {"types": types, "tidy": tidy, "notes": [note for name in notes for note in notes[name]]}
