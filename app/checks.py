"""Trap detectors with one-click fixes (SPEC 6).

Every table is scanned in full, never sampled, for the things that quietly change a total:
exact copies, a key that repeats, mixed units, one name spelled several ways, a totals row,
values far outside the usual range, rows that may not belong, dates that stop early.
Each finding is a Check: what was found in plain words with the real names and numbers, how
much of the main measure it touches, which label value explains it when one does, the rows
behind it as a filter, and the fix as a recipe step of SPEC 3.5.

The functions take a DuckDB cursor and plain table / column names, so they run without the
rest of the app. Nothing here changes data: a fix is an offer the caller may add as a step.

PUBLIC API
==========

run_checks(cur, table, columns, *, roles=None, main_measure=None, raw=None) -> dict

    cur           a DuckDB cursor.
    table         the typed, materialized table. A plain or dotted name ("x.m_ab12") is quoted
                  part by part; a reference that already carries double quotes is used as given.
    columns       [{"name", "type"}]: its visible columns, the type as DESCRIBE prints it (other
                  keys are ignored). The table also has "__rid" VARCHAR and "__ord" BIGINT.
    roles         {column: "time" | "id" | "measure" | "dimension" | "text"} or None. A column
                  without a role, or with one that does not fit its type, gets a guessed role.
    main_measure  the number column impact is stated in. None (or not a number column): the
                  first measure named like units / qty / cost / revenue / weight; when there is
                  none, impact is the share of rows.
    raw           {"table": <raw text table>, "columns": {column: "cN"}} or None. The raw
                  table's "__rid" BIGINT is the row number that the typed table's "__rid" holds
                  as text. It turns on stray_cells, and time_zones / squashed_numbers for
                  columns that are typed (their text is gone from the typed table).

    Returns {"grain": Grain, "checks": [Check, ...]}: red first, then amber, then notes; within
    a level by impact share, then by rows, then by id. A table with no rows or no columns
    returns no checks.

    Grain = {"keys": [column, ...] | None, "sentence": str, "repeats": int}
        sentence  "One row = one order_id + line" | "One row = one shipment_id, but 54 of them
                  repeat" | "Nothing identifies a row on its own" | "The table has no rows" ...
        repeats   key values that sit on more than one row (rows that are exact copies when
                  nothing identifies a row)

    Check = {
        "id": str,          "<kind>" or "<kind>:<column>[+<column>][:<variant>]"; the same on
                            every run, so a dismissal stays. A check that could not run is a
                            note with the id "<kind>[:<columns>]:failed".
        "kind": str,        one of the kinds below
        "level": "red" | "amber" | "note",
        "title": str,       at most about 6 words, with the number in it
        "says": str,        one short detail line
        "more": str,        the longer explanation for a Details toggle, or ""
        "columns": [column, ...],
        "rows": int,        rows (cells for stray_cells, blank_words, spellings) affected
        "impact": {"measure": column | None, "share": 0..1, "text": "22% of weight"} | None,
                            shares are of the table as it stands (a totals row still in it counts)
        "explained_by": {"col": column, "values": [value, ...], "text": "all origin_dc =
                            Columbus OH"} | None      (a blank value is null)
        "examples": [str, ...],                                    (at most 5)
        "show": Filter | None,   SPEC 2.1; it names "__rid" (op "in") when the check points at
                            particular rows, and is {"sql": ...} over visible columns for
                            date_order and units inside cells
        "fixes": [Fix, ...]}
    Fix = {
        "label": str,
        "step": {"op": str, "params": {...}},    exactly as SPEC 3.5; filters inside a step
                            never name "__rid" (a step only sees the visible columns)
        "assumption": str,  the line for the assumptions log
        "columns": [column, ...],  the columns the step reads or writes ([] = whole rows): the
                            fix belongs on the earliest table that has them
        "by_row": bool,     the step names rows by id (delete_rows, edit_cells): it belongs on
                            this very table
        "open_form": bool}  the step holds a guessed or unknown factor: open it in its form
                            instead of applying it

    kind              id                                   level   fix steps
    mixed_units       mixed_units:<unit column>            red     update (prefilled for lb/kg, oz/g, g/kg,
                      mixed_units:<text column>                    mi/km, in/cm, ft/m, "(N units)"; else
                      mixed_units:<rate column>                    open_form), formula (units inside cells)
                      mixed_units:<measure>+<label>
    exact_copies      exact_copies                         red     dedupe keys=null
    repeated_key      repeated_key:<key>[+<key>]           amber   dedupe keep last / first
    spellings         spellings:<column>                   amber   map_values (text clean when only spaces differ)
                      spellings:<column>:close             amber   map_values ("probably the same ...")
    stray_cells       stray_cells:<column>                 red when a stray cell holds digits, else amber
                                                                   edit_cells ("read as 120")
    totals_row        totals_row[:<label column>]          red     delete_rows
                      totals_row:<column>:labelled         amber   delete_rows
    far_out           far_out:<column>                     amber   filter remove
    negatives         negatives:<column>                   amber   filter remove
    blanks            blanks:<column>                      amber   filter remove
    out_of_scope      out_of_scope:<column>                amber   filter remove
    date_gaps         date_gaps:<column>                   amber   -
    partial_period    partial_period:<column>              amber   filter remove (the earliest start first)
    date_order        date_order:<first>+<second>          amber   filter remove, update to blank
    odd_dates         odd_dates:<column>                   amber   update to blank
    time_zones        time_zones:<column>                  amber   -
    lost_zeros        lost_zeros:<column>                  amber   formula (lpad)
    squashed_numbers  squashed_numbers:<column>            red     -
    constant, empty   constant:<column>, empty:<column>    note    drop_columns
    blank_words       blank_words:<column>                 note    map_values to ""

explain(cur, table, columns, odd_sql, roles) -> {"col", "values", "text"} | None

    The "explained by" finder. `odd_sql` is a boolean SQL expression over the table's columns
    that is true on the odd rows; `roles` as above or None (then every column is measured and
    the roles are guessed). A label value counts when at least 95% of its rows are odd (and at
    least 2 rows are); a column explains the odd rows when such values (at most 5) together
    hold at least 90% of them, and there are at least 5 odd rows. Columns named in `odd_sql`
    are not tried.

Names given by the caller (roles, main_measure, raw columns) match columns ignoring case.
A check that fails is a note and never stops the others; a cancelled query
(duckdb.InterruptException) is passed on.
"""

from __future__ import annotations

import logging
import math
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from itertools import combinations
from statistics import median
from typing import Any, Callable, Iterable

import duckdb

from app.sqlutil import MAX_SAFE_INT, ORD, RID, WS, family, lit, qi

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- thresholds (tune here)

EXPLAIN_SHARE = 0.95  # a label value explains odd rows when at least this share of its rows are odd ...
EXPLAIN_COVER = 0.90  # ... and such values together hold at least this share of the odd rows
EXPLAIN_MIN_ROWS = 5  # fewer odd rows than this are not worth explaining
EXPLAIN_VALUE_ROWS = 2  # a label value found on one odd row and nowhere else is not a pattern
EXPLAIN_MAX_VALUES = 5  # an explanation that needs more label values than this explains nothing
EXPLAIN_MAX_COLUMNS = 30  # label columns tried as an explanation (the leftmost ones)
DIM_MAX_VALUES = 200  # a label column has at most this many different values
LABEL_MAX_VALUES = 2000  # spellings are compared in text columns with at most this many values
JARO_WINKLER_MIN = 0.92  # two names this alike are probably the same ...
RARE_SHARE = 0.2  # ... when the rarer one has at most this share of the rows of the common one
CLOSE_MIN_LENGTH = 4  # shorter names are never called misspellings of each other
NEAR_KEY = 0.98  # a key that is different on at least this share of the rows, with a few repeats ...
NEAR_ID = 0.95  # ... or on this share when the column is named like an id (profile.py: one extra row in 20)
NEAR_ROWS, NEAR_FLOOR = 2, 0.8  # in a small table: on all but this many rows, and never on fewer than this share
KEY_CANDIDATES = 6  # pairs are tried among this many columns with the most different values
BLANK_MIN, BLANK_MAX = 0.005, 0.60  # blank share of a column that is worth a decision
NEGATIVE_MAX = 0.20  # above this share a column is simply signed, not suspect
FENCE = 3.0  # far out = beyond this many middle-half widths from the middle half ...
FAR_OUT_STEP = 1.0  # ... and set apart from every nearer value by at least this many widths
LOG_SCALE_RATIO = 20.0  # compare on a log scale when the top 1% starts this many times above the median
FAR_OUT_MIN_VALUES = 20  # fewer numbers than this have no usual range
FAR_OUT_VALUES = 10_000  # more different values than this beyond the fence are a tail, not strays
SCALE_GAP = 8.0  # one label value runs at least this many times above or below every other
SCALE_MIN_ROWS = 5  # numbers needed on each side of a scale or rate comparison
SCALE_MAX_VALUES = 50  # label columns with more values than this are not compared for scale
RATE_AGREEMENT = 3.0  # 0-1 and 1-100 values are one rate on two scales when they agree within this factor
TOTAL_TOLERANCE = 0.005  # a totals row equals the sum of the other rows within this share
TOTAL_MAX_ROWS = 20  # more rows than this with blank labels are not totals rows
GAP_DAYS = 3  # a run of this many days without rows inside a daily column is a gap
DAILY_MIN_DAYS, DAILY_SHARE = 14, 0.5  # a column is daily when it has rows on this many days, this dense
PARTIAL_SHARE = 0.60  # the last period is unfinished when it has less than this share of a usual one
ORDER_SHARE = 0.95  # date a comes before date b when it does on at least this share of the rows
ORDER_MIN_ROWS = 20  # rows with both dates needed to call an order
LENGTH_SHARE = 0.90  # digits lost leading zeros when this share has one length and the rest is shorter
SHOW_MAX = 5000  # row ids listed in one "Show rows" filter or one fix
STRAY_TEXTS = 50  # different stray texts looked at per column
STATS_CHUNK = 40  # columns measured per query
SETS_CHUNK = 30  # label columns counted per query (DuckDB allows 63 grouping columns)

LEVELS = ("red", "amber", "note")
NUMBERS = ("int", "decimal")
TIMES = ("date", "datetime")
WHITE_SPACE = WS[1:-1]  # the characters that count as white space around a value (sqlutil.WS without its quotes)
BLANK_WORDS = ("na", "n/a", "#n/a", "null", "none", "-", "?")  # SPEC 6: what files write for "no value"

_ROLE_FAMILIES = {"time": TIMES, "measure": NUMBERS}  # roles a caller may only give to these families
_ID_WORDS = {"id", "key", "code", "sku", "zip", "postal", "phone", "tracking", "number", "no", "num"}
_QUANTITY_WORDS = {
    *("qty", "quantity", "units", "amount", "cost", "price", "weight", "volume", "days", "hours"),
    *("total", "count", "revenue", "sales", "capacity", "rate", "pct"),
}
_MAIN_WORDS = {"units", "qty", "quantity", "volume", "amount", "cost", "spend", "revenue", "sales", "value", "weight"}
_FIXED_WIDTH_WORDS = {"zip", "zipcode", "postal", "postcode", "fips", "ssn", "upc", "ean", "isbn", "gtin", "phone"}
_UNIT_COLUMN_WORDS = {"uom", "currency", "ccy"}  # a text column named like this holds units, whatever it says
_UNIT_WORDS = {"unit", "units"}  # ... and one named like this does when a value is a unit we know
_UNIT_NAMES = {  # one short name -> the spellings of each unit that can be converted
    "kg": ("kg", "kgs", "kilo", "kilos", "kilogram", "kilograms"),
    "g": ("g", "gram", "grams"),
    "lb": ("lb", "lbs", "pound", "pounds"),
    "oz": ("oz", "ounce", "ounces"),
    "km": ("km", "kilometer", "kilometers", "kilometre", "kilometres"),
    "m": ("m", "meter", "meters", "metre", "metres"),
    "cm": ("cm", "centimeter", "centimeters", "centimetre", "centimetres"),
    "mi": ("mi", "mile", "miles"),
    "ft": ("ft", "foot", "feet"),
    "in": ("in", "inch", "inches"),
}
_UNIT_OF = {spelling: unit for unit, spellings in _UNIT_NAMES.items() for spelling in spellings}
_UNIT_SIZE = {  # what one of each is worth in its base unit (kg for weights, m for lengths)
    **{"kg": ("weight", 1.0), "g": ("weight", 0.001), "lb": ("weight", 0.45359237), "oz": ("weight", 0.028349523125)},
    **{"m": ("length", 1.0), "km": ("length", 1000.0), "cm": ("length", 0.01), "mi": ("length", 1609.344)},
    **{"ft": ("length", 0.3048), "in": ("length", 0.0254)},
}
_COUNT_UNITS = {"unit", "units", "each", "ea", "pc", "pcs", "piece", "pieces", "item", "items", "count"}
_ROUND_FACTORS = (10, 12, 24, 60, 100, 144, 1000, 10_000, 100_000, 1_000_000)
_KIND_WORDS = {
    "mixed_units": "mixed units",
    "exact_copies": "exact copies",
    "repeated_key": "repeated rows",
    "spellings": "spellings",
    "stray_cells": "stray cells",
    "totals_row": "totals row",
    "far_out": "far-out values",
    "negatives": "negative values",
    "blanks": "blank cells",
    "out_of_scope": "out-of-scope rows",
    "date_gaps": "date gaps",
    "partial_period": "unfinished period",
    "date_order": "date order",
    "odd_dates": "odd dates",
    "time_zones": "time zones",
    "lost_zeros": "lost zeros",
    "squashed_numbers": "squashed numbers",
    "constant": "constant column",
    "empty": "empty column",
    "blank_words": "placeholder words",
}
_FAMILY_WORDS = {  # what the cells of a typed column are supposed to be
    "int": "whole numbers",
    "decimal": "numbers",
    "date": "dates",
    "datetime": "dates with times",
    "bool": "yes/no values",
}

_NAME_PARTS = re.compile(r"[A-Z]+(?![a-z])|[A-Za-z][a-z]*")
_PLAIN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_HYPHEN_INSIDE = re.compile(r"(?<=[^\W_])-+(?=[^\W_])")
_SOFT = re.compile(r"(?:[^\w+<>=#%$&@*~^-]|_)+")
_DIGITS = re.compile(r"\d+")
_LINE_BREAKS = re.compile(r"[\t\n\r\v\f]+")
_OUT_OF_SCOPE = re.compile(r"\bcancel|\bvoid(ed)?\b|\btest(s|ing)?\b|\bdelet(e|ed|ion)\b|\bdrafts?\b", re.IGNORECASE)
_TOTAL_LABEL_SQL = r"^\s*(grand\s+|sub[\s-]?)?totals?\b"
_TOTAL_LABEL = re.compile(_TOTAL_LABEL_SQL, re.IGNORECASE)
_TOTAL_ONLY = re.compile(r"\s*(grand\s+|sub[\s-]?)?totals?\W*", re.IGNORECASE)  # "Total", not "Total Logistics Inc"
_PACK = re.compile(r"\((\d[\d,]*(?:\.\d+)?)\s*([a-z]+)\)")  # "cartons (10 units)"
_UNIT_TEXT = re.compile(r"[a-zµ°%/. ]{1,20}")
_ONE_NUMBER = re.compile(r"[^\d-]*(-?\d[\d,]*(?:\.\d+)?)[^\d]*")
_STARTS_LIKE_NUMBER = re.compile(r"\s*[-+]?[$€£]?\s*\.?\d")
_LOOKS_LIKE_TIME = re.compile(r"\s*\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}[ T]+\d{1,2}:\d{2}")
_CELL_NUMBER_SQL = r"^\s*([-+]?)[$€£]?\s*(\d[\d,]*(?:\.\d+)?|\.\d+)\s*(.*?)\s*$"  # sign, digits, unit
_SQUASHED_SQL = r"\d(\.\d+)?E\+\d+"  # what a spreadsheet makes of a long number: 1.23E+11
_ZONE_SQL = (  # the zone at the end of a time: Z, UTC, PST, +05:30
    r"\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:[AaPp][Mm])?\s*"
    r"(Z|UTC|GMT|[A-Za-z]{2,4}[Tt]|[+-]\d{1,2}(?::?\d{2})?)\s*$"
)


# ---------------------------------------------------------------- words


def _n(value: Any) -> str:
    """A number as it reads in a sentence: 24,070; 442.07; 0.945."""
    if isinstance(value, int):
        return f"{value:,}"
    number = float(value)
    if number.is_integer():
        return f"{int(number):,}"
    if abs(number) >= 1000:
        return f"{number:,.0f}"
    if abs(number) >= 1:
        return f"{number:,.2f}".rstrip("0").rstrip(".")
    return f"{number:.3g}"


def _pct(share: float) -> str:
    """A share as a percentage with only as many decimals as it needs: 22%, 1.6%, 0.14%."""
    percent = share * 100
    if percent >= 10:
        return f"{percent:.0f}%"
    if percent >= 1:
        return f"{percent:.1f}".rstrip("0").rstrip(".") + "%"
    if percent >= 0.01:
        return f"{percent:.2f}".rstrip("0").rstrip(".") + "%"
    return "less than 0.01%" if percent > 0 else "0%"


def _count(number: int, one: str, many: str | None = None) -> str:
    """"1 row" or "5,300 rows"."""
    return f"{number:,} {one if number == 1 else (many or one + 's')}"


def _these(number: int, noun: str = "row") -> str:
    """"this row" or "these 5,300 rows"."""
    return f"this {noun}" if number == 1 else f"these {number:,} {noun}s"


def _join(items: Iterable[str], last: str = "and", limit: int = 4) -> str:
    """"a, b and c"; a longer list is cut after `limit` items with "and N more"."""
    items = list(items)
    if len(items) > limit:
        items, last = items[:limit] + [f"{len(items) - limit} more"], "and"
    if len(items) < 2:
        return "".join(items)
    return ", ".join(items[:-1]) + f" {last} {items[-1]}"


def _one_line(text: str) -> str:
    """A cell's text as it fits in a sentence: line breaks and tabs become spaces, a long text is cut."""
    text = _LINE_BREAKS.sub(" ", text)
    return text if len(text) <= 60 else text[:57] + "..."


def _quote(text: Any) -> str:
    """A cell's text in quotes, so stray spaces and capitals can be seen."""
    return '"' + _one_line(str(text)) + '"'


def _label(value: Any) -> str:
    """A label value named after its column: origin_dc = Columbus OH."""
    if value is None:
        return "(blank)"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return value.isoformat() if isinstance(value, date) else _one_line(str(value))


def _day(day: date, year: bool = True) -> str:
    return f"{day:%b} {day.day} {day.year}" if year else f"{day:%b} {day.day}"


def _nth(number: int) -> str:
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def _plain(value: Any) -> Any:
    """A value in the JSON shape of SPEC 1.5, ready to sit in a filter or a step."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool) and abs(value) > MAX_SAFE_INT:
        return str(value)  # too large for a JavaScript number
    return value


def _words(name: str) -> set[str]:
    """The word parts of a column name, lower case: "OrderID" and "order_id" both give order, id."""
    return {part.lower() for part in _NAME_PARTS.findall(name)}


# ---------------------------------------------------------------- the table as the detectors see it


def _ref(table: str) -> str:
    """A table name as SQL: a reference that carries quotes is used as given, a plain or dotted
    name (x.m_ab12) is quoted part by part, anything else is quoted as one name."""
    if '"' in table:
        return table
    parts = table.split(".")
    if all(_PLAIN_NAME.fullmatch(part) for part in parts):
        return ".".join(qi(part) for part in parts)
    return qi(table)


def _by_column(cols: list["_Col"], given: dict) -> dict:
    """What the caller said per column, keyed by the column's own spelling: names are unique
    ignoring case (SPEC 1.2), so "Units" is taken for units; names of no column are dropped."""
    spelling = {col.name.casefold(): col.name for col in cols}
    known = ((name, value) for name, value in given.items() if isinstance(name, str) and name.casefold() in spelling)
    return {spelling[name.casefold()]: value for name, value in known}


def _blank_sql(q: str, fam: str) -> str:
    """SQL that is true for a blank cell (SPEC 1.5). The same cells as sqlutil.blank_sql, but only text
    that starts like white space is trimmed: trimming every cell costs 150 ms per column on 2M rows."""
    if fam != "text":
        return f"({q} IS NULL)"
    starts_blank = f"{q} < '!' OR starts_with({q}, {lit(WHITE_SPACE[-1])})"
    return f"({q} IS NULL OR CASE WHEN {starts_blank} THEN trim({q}, {lit(WHITE_SPACE)}) = '' ELSE FALSE END)"


@dataclass
class _Col:
    """One visible column and what the full scan found in it."""

    name: str
    type: str
    fam: str
    pos: int
    role: str = "text"
    filled: int = 0  # cells that are not blank
    distinct: int = 0  # different values among them
    low: Any = None
    high: Any = None
    total: float = 0.0  # sum of the numbers
    size: float = 0.0  # sum of their absolute values: what a share of this column is a share of
    negatives: int = 0
    negative_total: float = 0.0
    placeholders: int = 0  # text cells that hold a blank word such as N/A
    cuts: list[float] | None = None  # measures: the 1%, 25%, 50%, 75% and 99% points
    values: dict[Any, list] | None = None  # label columns: value -> [rows, main measure]; None = blank

    @property
    def q(self) -> str:
        return qi(self.name)

    @property
    def blank(self) -> str:
        return _blank_sql(self.q, self.fam)

    @property
    def num(self) -> str:
        """The cell as a number that can be added up: a float that is not finite counts as blank."""
        if self.type.upper() in ("DOUBLE", "FLOAT"):
            return f"(CASE WHEN isfinite({self.q}) THEN CAST({self.q} AS DOUBLE) END)"
        return f"CAST({self.q} AS DOUBLE)"

    @property
    def when(self) -> str:
        """The cell as a plain date or time (a time-zone-aware value cannot be fetched without pytz)."""
        return f"CAST({self.q} AS TIMESTAMP)" if "TIME ZONE" in self.type.upper() else self.q

    @property
    def id_like(self) -> bool:
        return bool(_words(self.name) & _ID_WORDS)

    def known(self) -> dict[Any, list]:
        """The label values that are not blank."""
        return {value: tally for value, tally in (self.values or {}).items() if value is not None}


@dataclass
class _Finding:
    """A check under construction, plus what is still to be worked out for it in the shared pass."""

    check: dict
    odd: str | None = None  # SQL that is true on the affected rows
    explain: bool = False  # look for a label column that accounts for those rows
    weigh: bool = False  # state the impact as those rows' share of the main measure
    exclude: tuple[str, ...] = ()  # columns that cannot explain the rows because they define them


class _Table:
    """One table, measured once, shared by every detector."""

    def __init__(self, cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict], raw: dict | None) -> None:
        self.cur = cur
        self.ref = _ref(table)
        visible = [column for column in columns if column["name"] not in (RID, ORD)]
        self.cols = [_Col(c["name"], c["type"], family(c["type"]), pos) for pos, c in enumerate(visible)]
        self.by_name = {col.name: col for col in self.cols}
        self.raw_ref = _ref(raw["table"]) if raw and raw.get("table") and raw.get("columns") else None
        self.raw_cols: dict[str, str] = _by_column(self.cols, raw["columns"]) if self.raw_ref else {}
        self.rows = 0
        self.main: _Col | None = None
        self.copies = 0  # rows that are exact copies of an earlier row
        self.totals: list[str] = []  # row ids of the rows that add up other rows
        self.beside_totals: tuple[list[dict], str] = ([], "TRUE")  # every other row: as filter conditions, as SQL
        self.grain: dict = {"keys": None, "sentence": "", "repeats": 0}
        self.failed: list[dict] = []  # notes for the checks that could not run
        self.days: dict[str, list] = {}  # per time column: (day, rows, main measure) for every day with rows

    def all(self, sql: str) -> list[tuple]:
        return self.cur.execute(sql).fetchall()

    def one(self, sql: str) -> tuple:
        return self.all(sql)[0]

    def attempt(self, kind: str, cols: list[str], run: Callable[[], list]) -> list:
        """Run one detector on one target. A failure becomes a note and never stops the others;
        a cancelled query stops everything, because the caller no longer wants the answer."""
        try:
            return run() or []
        except duckdb.InterruptException:
            raise
        except Exception:  # noqa: BLE001 - one broken check must not hide the other findings
            log.warning("check %s could not run on %s %s", kind, self.ref, cols, exc_info=True)
            self.failed.append(_failure(kind, cols))
            return []

    def each(self, kind: str, cols: Iterable[_Col], detect: Callable[["_Table", _Col], list]) -> list:
        found: list = []
        for col in cols:
            found += self.attempt(kind, [col.name], lambda col=col: detect(self, col))
        return found

    @property
    def amount(self) -> str:
        """SQL for a row's weight in the main measure (0 when the table has none)."""
        return f"coalesce(abs({self.main.num}), 0)" if self.main else "0"

    @property
    def dims(self) -> list[_Col]:
        """Label columns: the ones that can explain odd rows."""
        return [c for c in self.cols if c.role == "dimension" and c.values and len(c.known()) <= DIM_MAX_VALUES]

    @property
    def measures(self) -> list[_Col]:
        return [c for c in self.cols if c.role == "measure" and c.fam in NUMBERS]

    def raw_text(self, col: _Col, alias: str = "r") -> str | None:
        """SQL for the original text of a column's cell in the raw table, when there is one."""
        return f"{alias}.{qi(self.raw_cols[col.name])}" if col.name in self.raw_cols else None

    def raw_join(self, alias: str = "r", mine: str = "b") -> str:
        """The join from this table (as `mine`) to the raw table: the row id is the raw row number."""
        return f"JOIN {self.raw_ref} {alias} ON {alias}.{qi(RID)} = TRY_CAST({mine}.{qi(RID)} AS BIGINT)"

    def weigh(self, rows: int, amount: float) -> dict | None:
        """The impact of some rows: their share of the main measure, or of the rows without one."""
        if self.main and self.main.size:
            return _impact(self.main.name, amount, self.main.size)
        return _impact(None, rows, self.rows)

    def row_share(self, rows: int) -> dict | None:
        return _impact(None, rows, self.rows)


def _impact(measure: str | None, part: float, whole: float) -> dict | None:
    if not whole:
        return None
    share = min(1.0, max(0.0, abs(part) / abs(whole)))
    return {"measure": measure, "share": round(share, 6), "text": f"{_pct(share)} of {measure or 'rows'}"}


def _converted(measure: _Col, size: float, factor: float) -> dict | None:
    """The share of a measure that rows in another unit hold once they are converted."""
    part = size * factor
    return _impact(measure.name, part, measure.size - size + part)


def _check(
    ident: str,
    kind: str,
    level: str,
    title: str,
    says: str,
    columns: list[str],
    *,
    rows: int = 0,
    impact: dict | None = None,
    explained_by: dict | None = None,
    examples: Iterable[str] = (),
    show: dict | None = None,
    fixes: Iterable[dict] = (),
    more: str = "",
) -> dict:
    return {
        "id": ident,
        "kind": kind,
        "level": level,
        "title": title,
        "says": says,
        "more": more,
        "columns": columns,
        "rows": rows,
        "impact": impact,
        "explained_by": explained_by,
        "examples": list(examples)[:5],
        "show": show,
        "fixes": list(fixes),
    }


def _fix(
    label: str,
    op: str,
    params: dict,
    assumption: str,
    columns: list[str],
    *,
    by_row: bool = False,
    open_form: bool = False,
) -> dict:
    """A fix as a recipe step. `columns` are the columns the step reads or writes (none = whole rows),
    `by_row` says it names rows by id and so belongs on this very table, `open_form` that the step
    still needs a number from the user and should open in its form instead of being applied."""
    return {
        "label": label,
        "step": {"op": op, "params": params},
        "assumption": assumption,
        "columns": columns,
        "by_row": by_row,
        "open_form": open_form,
    }


def _failure(kind: str, cols: list[str]) -> dict:
    where = _join(cols) if cols else "this table"
    title = f"Could not run the {_KIND_WORDS.get(kind, kind)} check on {where}"
    ident = ":".join([kind, "+".join(cols), "failed"]) if cols else f"{kind}:failed"
    return _check(ident, kind, "note", title, "The other checks ran", cols)


def _unread(col: "_Col") -> dict:
    """The note for a column that could not even be counted: no check looked at it."""
    title = f"Could not read {col.name}"
    return _check(f"empty:{col.name}:failed", "empty", "note", title, "Not checked", [col.name])


def _rid_filter(rids: Iterable[str]) -> dict:
    return {"col": RID, "op": "in", "value": list(rids)[:SHOW_MAX]}


def _in(col: _Col, values: Iterable[Any]) -> dict:
    return {"col": col.name, "op": "in", "value": [_plain(value) for value in list(values)[:SHOW_MAX]]}


def _in_sql(expr: str, values: Iterable[Any]) -> str:
    return f"{expr} IN ({', '.join(lit(value) for value in values)})"


def _from_day(col: _Col, day: date) -> dict:
    return {"col": col.name, "op": ">=", "value": day.isoformat()}


def _before_day(col: _Col, day: date) -> dict:
    return {"col": col.name, "op": "<", "value": day.isoformat()}


# ---------------------------------------------------------------- measuring the table


def _survey(
    cur: duckdb.DuckDBPyConnection,
    table: str,
    columns: list[dict],
    roles: dict | None,
    main_measure: str | None,
    raw: dict | None,
) -> _Table:
    """Everything the detectors share: row count, per-column counts and sums, roles, the main
    measure, the usual range of every measure and the value list of every label column."""
    t = _Table(cur, table, columns, raw)
    t.rows = t.one(f"SELECT count(*) FROM {t.ref}")[0]
    if not t.rows:
        return t
    unread = _in_groups(t, t.cols, STATS_CHUNK, _measure)
    t.failed += [_unread(col) for col in unread]
    t.cols = [col for col in t.cols if col not in unread]
    t.by_name = {col.name: col for col in t.cols}
    given_roles = _by_column(t.cols, roles or {})
    for col in t.cols:
        given = given_roles.get(col.name)
        fits = given in ("time", "id", "measure", "dimension", "text") and col.fam in _ROLE_FAMILIES.get(given, (col.fam,))
        col.role = given if fits else _guess_role(col, t.rows)
    wanted = next(iter(_by_column(t.cols, {main_measure: None})), None) if isinstance(main_measure, str) else None
    wanted = t.by_name.get(wanted)
    named = [c for c in t.measures if c.size and _words(c.name) & _MAIN_WORDS]
    t.main = wanted if wanted and wanted.fam in NUMBERS and wanted.size else (named[0] if named else None)
    t.failed += [_failure("far_out", [col.name]) for col in _in_groups(t, t.measures, STATS_CHUNK, _usual_points)]
    labels = [c for c in t.cols if 0 < c.distinct <= LABEL_MAX_VALUES]
    labels = [c for c in labels if c.role == "dimension" or (c.fam == "text" and c.role != "id")]
    uncounted = _in_groups(t, labels, SETS_CHUNK, _count_values)
    t.failed += [_failure("spellings", [col.name]) for col in uncounted if col.fam == "text"]
    return t


def _in_groups(t: _Table, cols: list[_Col], size: int, run: Callable[[_Table, list[_Col]], None]) -> list[_Col]:
    """Measure columns a group at a time. A group that fails is measured again column by column,
    so a column that cannot be read costs only itself: those columns are returned."""

    def works(group: list[_Col]) -> bool:
        try:
            run(t, group)
        except duckdb.InterruptException:
            raise
        except Exception:  # noqa: BLE001 - one unreadable column must not stop the checks on the others
            log.warning("could not measure %s of %s", [col.name for col in group], t.ref, exc_info=len(group) == 1)
            return False
        return True

    failed: list[_Col] = []
    for start in range(0, len(cols), size):
        group = cols[start : start + size]
        if not works(group):
            failed += group if len(group) == 1 else [col for col in group if not works([col])]
    return failed


def _measure(t: _Table, cols: list[_Col]) -> None:
    """Counts, extremes and sums of some columns in one scan."""
    placeholders = ", ".join(lit(word) for word in BLANK_WORDS)
    parts: list[str] = []
    for col in cols:
        present = f"FILTER (WHERE NOT {col.blank})"
        parts.append(f"count(*) {present}")
        if col.fam == "other":
            continue
        parts += [f"count(DISTINCT {col.q}) {present}", f"min({col.when}) {present}", f"max({col.when}) {present}"]
        if col.fam in NUMBERS:
            x = col.num
            parts += [f"sum({x})", f"sum(abs({x}))", f"count(*) FILTER (WHERE {x} < 0)"]
            parts.append(f"sum({x}) FILTER (WHERE {x} < 0)")
        if col.fam == "text":  # only short cells can hold a blank word, so only those are trimmed
            word = f"CASE WHEN lower(trim({col.q}, {lit(WHITE_SPACE)})) IN ({placeholders}) THEN 1 END"
            parts.append(f"count(CASE WHEN strlen({col.q}) <= 8 THEN {word} END)")
    got = iter(t.one(f"SELECT {', '.join(parts)} FROM {t.ref}"))
    for col in cols:
        col.filled = next(got)
        if col.fam == "other":
            continue
        col.distinct, col.low, col.high = next(got), next(got), next(got)
        if col.fam in NUMBERS:
            col.total, col.size = next(got) or 0.0, next(got) or 0.0
            col.negatives, col.negative_total = next(got), next(got) or 0.0
        if col.fam == "text":
            col.placeholders = next(got)


def _usual_points(t: _Table, cols: list[_Col]) -> None:
    """The 1%, 25%, 50%, 75% and 99% points of some measures in one scan."""
    points = ", ".join(f"quantile_cont({col.num}, [0.01, 0.25, 0.5, 0.75, 0.99])" for col in cols)
    for col, cuts in zip(cols, t.one(f"SELECT {points} FROM {t.ref}")):
        col.cuts = list(cuts) if cuts else None


def _guess_role(col: _Col, rows: int) -> str:
    """What a column is for when the caller did not say (the rules of SPEC 5, as app/profile.py reads them)."""
    if col.fam in TIMES:
        return "time"
    all_different = rows > 20 and col.filled > 0 and col.distinct == col.filled
    named_id = col.id_like and col.distinct * 2 > col.filled
    if col.fam in NUMBERS:
        if named_id:
            return "id"
        if _words(col.name) & _QUANTITY_WORDS or col.fam == "decimal":
            return "measure"
        if all_different:
            return "id"
        return "dimension" if col.distinct <= 20 else "measure"
    if col.fam == "bool":
        return "dimension"
    if col.fam == "text":
        if all_different or named_id:
            return "id"
        if col.distinct <= DIM_MAX_VALUES and col.distinct * 2 < rows:
            return "dimension"
    return "text"


def _sets(
    t: _Table, cols: list[_Col], extra: str, totals: str, also: str | None = None, where: str = ""
) -> list[tuple[int | None, Any, tuple]]:
    """One GROUP BY per column in a single scan: (column index, its value, the totals) per value.

    Blank text counts as one value (None). `extra` are per-row expressions the totals are taken of.
    With `also`, every group is split by that expression as well, its value leads the totals, and
    the groups by `also` alone come back with the column index None.
    """
    lead = f"{also}, " if also else ""
    if not cols:
        rows = t.all(f"SELECT {lead}{totals} FROM (SELECT {extra} FROM {t.ref}) {where} GROUP BY ALL") if also else []
        return [(None, None, row) for row in rows]
    names = ", ".join(f"__v{i}" for i in range(len(cols)))
    values = ", ".join(
        f"CASE WHEN {c.blank} THEN NULL ELSE {c.q} END AS __v{i}" if c.fam == "text" else f"{c.when} AS __v{i}"
        for i, c in enumerate(cols)
    )
    sets = [f"(__v{i}, {also})" if also else f"(__v{i})" for i in range(len(cols))] + ([f"({also})"] if also else [])
    rows = t.all(
        f"SELECT GROUPING_ID({names}), {names}, {lead}{totals} FROM (SELECT {values}, {extra} FROM {t.ref}) {where} "
        f"GROUP BY GROUPING SETS ({', '.join(sets)})"
    )
    full = (1 << len(cols)) - 1  # the grouping id of a set is a bit mask of the columns it leaves out
    index = {full - (1 << (len(cols) - 1 - i)): i for i in range(len(cols))}
    out = []
    for row in rows:
        i = index.get(row[0])
        out.append((i, None if i is None else row[1 + i], row[1 + len(cols) :]))
    return out


def _count_values(t: _Table, cols: list[_Col]) -> None:
    """The value list of each label column: rows and main measure per value."""
    found: list[dict] = [{} for _ in cols]
    for i, value, (rows, amount) in _sets(t, cols, f"{t.amount} AS __m", "count(*), sum(__m)"):
        found[i][value] = [rows, amount or 0.0]
    for col, values in zip(cols, found):
        col.values = values


# ---------------------------------------------------------------- what one row is: copies and keys


def _find_copies(t: _Table) -> list[_Finding]:
    """Rows that are exact copies of an earlier row."""
    if t.rows < 2 or any(c.filled == t.rows and c.distinct == t.rows for c in t.cols):
        return []
    every = ", ".join(col.q for col in t.cols)
    # copies share every value, so they can only sit among the rows whose most varied column repeats
    anchor = max(t.cols, key=lambda col: col.distinct)
    among = ""
    if anchor.distinct * 2 > t.rows:
        repeated = f"SELECT {anchor.q} FROM {t.ref} GROUP BY 1 HAVING count(*) > 1"
        among = f"WHERE {anchor.q} IS NULL OR {anchor.q} IN ({repeated})"
    extra, amount, rids = t.one(
        f"WITH s AS (SELECT *, hash({every}) AS __h FROM {t.ref} {among}), "
        "d AS (SELECT __h FROM s GROUP BY __h HAVING count(*) > 1), "
        f"r AS (SELECT {qi(RID)}, {qi(ORD)}, {t.amount} AS __m, count(*) OVER w AS __n, "
        f"row_number() OVER (w ORDER BY {qi(ORD)}) AS __k FROM s WHERE __h IN (SELECT __h FROM d) "
        f"WINDOW w AS (PARTITION BY {every})) "
        "SELECT count(*) FILTER (WHERE __k > 1), coalesce(sum(__m) FILTER (WHERE __k > 1), 0), "
        f"list({qi(RID)} ORDER BY {qi(ORD)})[1:{SHOW_MAX}] FROM r WHERE __n > 1"
    )
    if not extra:
        return []
    t.copies = extra
    impact = t.weigh(extra, amount)
    title = _count(extra, "exact copy", "exact copies")
    was = "was an exact copy" if extra == 1 else "were exact copies"
    assumption = f"Removed {_count(extra, 'row')} that {was} of another row"
    if t.main and impact:
        says = f"Adds {_n(amount)} to {t.main.name} ({_pct(impact['share'])})"
        assumption += f" ({_n(amount)} {t.main.name}, {_pct(impact['share'])})"
    else:
        says = "Counted twice in every total"
    fix = _fix("Remove copies", "dedupe", {"keys": None, "keep": "first"}, assumption, [])
    check = _check(
        "exact_copies", "exact_copies", "red", title, says, [], rows=extra, impact=impact, show=_rid_filter(rids),
        fixes=[fix],
    )
    return [_Finding(check)]


def _find_keys(t: _Table) -> list[_Finding]:
    """What one row is (the grain), and the key values that repeat with different details."""
    if t.rows < 2:
        t.grain = {"keys": None, "sentence": "The table has one row", "repeats": 0}
        return []
    unique_rows = t.rows - t.copies
    candidates = [c for c in t.cols if c.role != "measure" and c.fam != "other" and c.distinct > 1]
    candidates.sort(key=lambda col: (not col.id_like, col.pos))

    def kinds(col: _Col) -> int:  # different values, blank counted as one of them
        return col.distinct + (1 if col.filled < t.rows else 0)

    keys = next(([c] for c in candidates if kinds(c) == unique_rows), None)
    exact = keys is not None
    if not keys:  # a column named like an id is the likelier key, then the one with the most different values
        near = [c for c in candidates if kinds(c) >= _nearly_all(unique_rows, NEAR_ID if c.id_like else NEAR_KEY)]
        keys = [max(near, key=lambda col: (col.id_like, kinds(col)))] if near else None
    if not keys:
        keys, exact = _key_pair(t, candidates, kinds, unique_rows)
    if not keys:
        repeat = f"; {_count(t.copies, 'row repeats', 'rows repeat')} exactly" if t.copies else " on its own"
        t.grain = {"keys": None, "sentence": f"Nothing identifies a row{repeat}", "repeats": t.copies}
        return []
    name = " + ".join(col.name for col in keys)
    if exact and not t.copies:
        t.grain = {"keys": [col.name for col in keys], "sentence": f"One row = one {name}", "repeats": 0}
        return []
    return _repeated_keys(t, keys, name)


def _nearly_all(rows: int, share: float) -> float:
    """How many different values make a key with a few repeats: `share` of the rows, or all but
    NEAR_ROWS of them in a small table (a lookup table of 21 lanes with one lane listed twice)."""
    return max(rows - max(NEAR_ROWS, (1 - share) * rows), NEAR_FLOOR * rows)


def _key_pair(t: _Table, candidates: list[_Col], kinds: Callable[[_Col], int], unique_rows: int) -> tuple:
    """Two columns that together identify a row: (columns, exactly) or (None, False)."""
    best = sorted(sorted(candidates, key=kinds, reverse=True)[:KEY_CANDIDATES], key=lambda col: col.pos)
    enough = _nearly_all(unique_rows, NEAR_KEY)
    pairs = [(a, b) for a, b in combinations(best, 2) if kinds(a) * kinds(b) >= enough]
    if not pairs:
        return None, False
    different = t.one(
        "SELECT " + ", ".join(f"(SELECT count(*) FROM (SELECT DISTINCT {a.q}, {b.q} FROM {t.ref}))" for a, b in pairs)
    )
    count, pair = max(zip(different, pairs), key=lambda item: (item[0], -item[1][0].pos - item[1][1].pos))
    if count >= enough:
        return list(pair), count == unique_rows
    return None, False


def _repeated_keys(t: _Table, keys: list[_Col], name: str) -> list[_Finding]:
    """The key values that sit on more than one row, and how those rows differ."""
    others = [c for c in t.cols if c not in keys]
    by = ", ".join(col.q for col in keys)
    same_key = " AND ".join(f"a.{col.q} IS NOT DISTINCT FROM b.{col.q}" for col in keys)
    blanks = " + ".join(f"CASE WHEN {col.blank} THEN 1 ELSE 0 END" for col in t.cols)
    example = ", ".join(f"coalesce(CAST({col.q} AS VARCHAR), '(blank)')" for col in keys)
    differs = "".join(f", count(DISTINCT hash({col.q})) AS __d{i}" for i, col in enumerate(others))
    differ_counts = "".join(
        f", coalesce(sum(CASE WHEN __d{i} > 1 THEN 1 ELSE 0 END) FILTER (WHERE nd > 1), 0)" for i in range(len(others))
    )
    row = t.one(
        f"WITH rep AS (SELECT {by} FROM {t.ref} GROUP BY {by} HAVING count(*) > 1), "
        f"s AS (SELECT a.*, hash({', '.join(col.q for col in t.cols)}) AS __h, {blanks} AS __b, {t.amount} AS __m "
        f"FROM {t.ref} a SEMI JOIN rep b ON {same_key}), "
        f"g AS (SELECT count(*) AS n, count(DISTINCT __h) AS nd, sum(__m) AS m, arg_max(__m, {qi(ORD)}) AS m_last, "
        f"arg_min(__b, {qi(ORD)}) AS b_first, arg_max(__b, {qi(ORD)}) AS b_last, min({qi(ORD)}) AS o, "
        f"list({qi(RID)} ORDER BY {qi(ORD)}) AS rids, min(concat_ws(' + ', {example})) AS example{differs} "
        f"FROM s GROUP BY {by}) "
        "SELECT count(*), count(*) FILTER (WHERE nd > 1), coalesce(sum(nd - 1) FILTER (WHERE nd > 1), 0), "
        "coalesce(sum(n - 1), 0), coalesce(sum(m - m_last) FILTER (WHERE nd > 1), 0), "
        "coalesce(sum(b_first) FILTER (WHERE nd > 1), 0), coalesce(sum(b_last) FILTER (WHERE nd > 1), 0), "
        f"flatten(list(rids ORDER BY o) FILTER (WHERE nd > 1))[1:{SHOW_MAX}], "
        f"(list(example ORDER BY o) FILTER (WHERE nd > 1))[1:5]{differ_counts} FROM g"
    )
    repeated, clashing, versions, surplus, amount, blanks_first, blanks_last, rids, examples = row[:9]
    key_names = [col.name for col in keys]
    t.grain = {"keys": key_names, "sentence": f"One row = one {name}", "repeats": repeated}
    if repeated:
        t.grain["sentence"] += f", but {repeated:,} of them {'repeats' if repeated == 1 else 'repeat'}"
    if not clashing:
        return []
    differing = [col.name for col, count in sorted(zip(others, row[9:]), key=lambda item: -item[1]) if count]
    impact = t.weigh(versions, amount)
    says = f"Rows differ in {_join(differing)}"
    if t.main and impact and amount:
        more = f"Adds {_n(amount)} to {t.main.name} ({_pct(impact['share'])}). "
    else:
        more = "Counted more than once. "
    more += f"A join on {name} doubles these rows."
    keep = ["last", "first"] if blanks_first >= blanks_last else ["first", "last"]  # the fuller row is the one to keep
    fixes = [
        _fix(
            f"Keep the {which}",
            "dedupe",
            {"keys": key_names, "keep": which},
            f"Kept the {which} row for each {name}; removed {_count(surplus, 'repeated row')}",
            key_names,
        )
        for which in keep
    ]
    title = _count(clashing, f"{name} value repeats", f"{name} values repeat")
    check = _check(
        f"repeated_key:{'+'.join(key_names)}", "repeated_key", "amber", title, says, key_names, rows=versions,
        impact=impact, examples=examples or [], show=_rid_filter(rids), fixes=fixes, more=more,
    )
    return [_Finding(check)]


# ---------------------------------------------------------------- totals row


def _find_totals(t: _Table) -> list[_Finding]:
    """Rows that add up the others: labelled Total, or blank in every label, and equal to the sum."""
    measures = [c for c in t.measures if c.filled]
    if t.rows < 3 or not measures:
        return []
    labels: list[tuple[_Col, str]] = []  # (text column, SQL that is true on a totals label)
    for col in (c for c in t.cols if c.fam == "text" and c.filled):
        if col.values is None:
            labels.append((col, f"regexp_matches({col.q}, {lit(_TOTAL_LABEL_SQL)}, 'i')"))
        elif hits := [value for value in col.known() if _TOTAL_LABEL.search(value)]:
            labels.append((col, _in_sql(col.q, hits)))
    keys = [c for c in t.cols if c.role != "measure" and c.filled]
    labelled = " OR ".join(f"coalesce({hit}, FALSE)" for _, hit in labels) or "FALSE"
    unlabelled = f"({' AND '.join(col.blank for col in keys)})" if keys else "FALSE"
    some_number = " OR ".join(f"{col.q} IS NOT NULL" for col in measures)
    cells = [f"CASE WHEN {hit} THEN {col.q} END" for col, hit in labels] + [col.num for col in measures]
    rows = t.all(
        f"SELECT {qi(RID)}, {', '.join(cells)} FROM {t.ref} WHERE ({labelled}) OR ({unlabelled} AND ({some_number})) "
        f"ORDER BY ({labelled}) DESC, {qi(ORD)} LIMIT {SHOW_MAX}"
    )
    at = 1 + len(labels)
    named = [row for row in rows if any(text is not None for text in row[1:at])]
    unnamed = [row for row in rows if all(text is None for text in row[1:at])]
    candidates = named + (unnamed if len(unnamed) <= TOTAL_MAX_ROWS else [])
    # what the rows that are not candidates add up to, per measure
    others = [col.total - sum(row[at + j] or 0 for row in candidates) for j, col in enumerate(measures)]
    sums, loose = [], []
    for row in candidates:
        label = next(((col, text) for (col, _), text in zip(labels, row[1:at]) if text is not None), None)
        filled = [j for j in range(len(measures)) if row[at + j] is not None and others[j]]
        equal = [j for j in filled if abs(row[at + j] - others[j]) <= TOTAL_TOLERANCE * abs(others[j])]
        if filled and len(equal) * 2 >= len(filled):
            sums.append((row, label, equal, [j for j in filled if j not in equal]))
        elif label and _TOTAL_ONLY.fullmatch(label[1]):
            loose.append((row[0], label))
    found = []
    if sums:
        found.append(_totals_finding(t, measures, others, at, sums))
    if loose:
        found.append(_labelled_totals_finding(t, loose))
    _set_totals_apart(t, [(row[0], label) for row, label, *_ in sums] + loose, keys)
    return found


def _set_totals_apart(t: _Table, totals: list[tuple[str, tuple[_Col, str] | None]], keys: list[_Col]) -> None:
    """Remember the totals rows and how to leave them out, so that the far-out check does not
    report them a second time. The way out is said in visible columns only (their label, or
    their blank keys), because a filter inside a step cannot name the row id."""
    t.totals = [rid for rid, _ in totals]
    labelled: dict[str, tuple[_Col, list[str]]] = {}
    for _, label in totals:
        if label:
            labelled.setdefault(label[0].name, (label[0], []))[1].append(label[1])
    conditions, sql = [], []
    for col, texts in labelled.values():
        texts = list(dict.fromkeys(texts))
        conditions.append({"col": col.name, "op": "not_in", "value": texts})
        sql.append(f"NOT coalesce({_in_sql(col.q, texts)}, FALSE)")
    unlabelled = sum(1 for _, label in totals if not label)
    if unlabelled:
        fullest = max(keys, key=lambda col: col.filled)
        some = [fullest] if fullest.filled == t.rows - unlabelled else keys  # one column tells, or all of them
        filled = [{"col": col.name, "op": "not_blank", "value": None} for col in some]
        conditions.append(filled[0] if len(filled) == 1 else {"any": filled})
        sql.append(f"NOT ({' AND '.join(col.blank for col in some)})")
    if totals:
        t.beside_totals = (conditions, " AND ".join(sql))


def _row_name(rids: list[str]) -> str:
    """Rows by their number in the original file when the row id is one, else in general words."""
    if all(rid.isdecimal() for rid in rids):
        return ("Row " if len(rids) == 1 else "Rows ") + _join(f"{int(rid):,}" for rid in rids)
    return "One row" if len(rids) == 1 else f"{len(rids)} rows"


def _totals_finding(t: _Table, measures: list[_Col], others: list[float], at: int, sums: list) -> _Finding:
    """Rows that equal the sum of all the other rows in at least half of their numbers."""
    rids = [row[0] for row, *_ in sums]
    t.totals = rids
    row, label, equal, unequal = sums[0]
    one = len(rids) == 1
    where = f"{label[0].name} = {_quote(label[1])}" if label else "blank in every label column"
    says = f"{where}: the sum of {_join(measures[j].name for j in equal)}"
    more = "Left in, every total doubles."
    if one and unequal:
        j = unequal[0]
        more += f" Its {measures[j].name} says {_n(row[at + j])}; the other rows add up to {_n(others[j])}."
    amount = 0.0
    if t.main in measures:
        amount = sum(abs(row[at + measures.index(t.main)] or 0) for row, *_ in sums)
    cols = [label[0].name] if label else []
    fix = _fix(
        "Remove totals row" if one else f"Remove {len(rids)} totals rows",
        "delete_rows",
        {"rids": rids},
        f"Removed {'the totals row' if one else f'{len(rids)} totals rows'} ({_row_name(rids).lower()}) so that "
        "totals are not counted twice",
        cols,
        by_row=True,
    )
    title = f"{_row_name(rids)} {'is a totals row' if one else 'are totals rows'}"
    check = _check(
        f"totals_row:{label[0].name}" if label else "totals_row", "totals_row", "red", title, says, cols,
        rows=len(rids), impact=t.weigh(len(rids), amount), examples=[_quote(text[1]) for _, text, *_ in sums if text],
        show=_rid_filter(rids), fixes=[fix], more=more,
    )
    return _Finding(check)


def _labelled_totals_finding(t: _Table, loose: list) -> _Finding:
    """Rows labelled like a total that do not equal the sum of the others (subtotals, perhaps)."""
    rids = [rid for rid, _ in loose]
    col = loose[0][1][0]
    one = len(rids) == 1
    says = f"{_row_name(rids)}: {_join(sorted({_quote(text) for _, (_, text) in loose}))}, not the sum of the other rows"
    more = f"If {'it adds' if one else 'they add'} up part of the table, those rows are counted twice."
    fix = _fix(
        f"Remove {_these(len(rids))}",
        "delete_rows",
        {"rids": rids},
        f"Removed {_count(len(rids), 'row')} labelled as totals in {col.name}",
        [col.name],
        by_row=True,
    )
    title = f"{_count(len(rids), 'row looks', 'rows look')} like totals in {col.name}"
    check = _check(
        f"totals_row:{col.name}:labelled", "totals_row", "amber", title, says, [col.name], rows=len(rids),
        impact=t.row_share(len(rids)), examples=[_quote(text) for _, (_, text) in loose], show=_rid_filter(rids),
        fixes=[fix], more=more,
    )
    return _Finding(check)


# ---------------------------------------------------------------- mixed units and scales


def _unit_key(text: str) -> str:
    """One name per unit: "LBS." and "pounds" are both lb; an unknown unit is its own tidy lower-case text."""
    tidy = " ".join(text.lower().split()).rstrip(".")
    return _UNIT_OF.get(tidy, tidy)


def _is_unit(unit: str) -> bool:
    return unit in _UNIT_SIZE or unit in _COUNT_UNITS or bool(_PACK.search(unit))


def _unit_factor(unit: str, target: str) -> float | None:
    """What to multiply a number in `unit` by to state it in `target`; None when that is not known."""
    if unit in _UNIT_SIZE and target in _UNIT_SIZE and _UNIT_SIZE[unit][0] == _UNIT_SIZE[target][0]:
        return float(f"{_UNIT_SIZE[unit][1] / _UNIT_SIZE[target][1]:.12g}")
    for packed, plain, invert in ((unit, target, False), (target, unit, True)):
        pack = _PACK.search(packed)  # "cartons (10 units)" against "units"
        if pack and (pack[2] == plain or (pack[2] in _COUNT_UNITS and plain in _COUNT_UNITS)):
            size = float(pack[1].replace(",", ""))
            if size > 0:
                return float(f"{1 / size:.12g}") if invert else size
    return None


def _factor_sql(factor: float) -> str:
    return str(int(factor)) if float(factor).is_integer() else repr(float(factor))


def _find_mixed_units(t: _Table) -> list[_Finding]:
    """A unit column with several units, units written inside cells, one rate on two scales, and
    one label value running many times above or below every other."""
    found: list[_Finding] = []
    unit_cols = [c for c in t.cols if c.fam == "text" and c.values and _is_unit_column(c)]
    found += t.each("mixed_units", unit_cols, _unit_column)
    in_cells = [  # text whose first and last value both start like a number, one of them with letters after it
        c
        for c in t.cols
        if c.fam == "text" and c not in unit_cols
        if all(isinstance(v, str) and _STARTS_LIKE_NUMBER.match(v) for v in (c.low, c.high))
        if any(char.isalpha() for char in c.low + c.high)
    ]
    found += t.each("mixed_units", in_cells, _units_in_cells)
    rates = [c for c in t.measures if c.fam == "decimal" and c.filled and float(c.low) >= 0 and 1 < float(c.high) <= 100]
    found += t.each("mixed_units", rates, _rate_scales)
    taken = {name for finding in found for name in finding.check["columns"]}
    found += t.attempt("mixed_units", [], lambda: _scale_shifts(t, taken))
    return found


def _unit_values(col: _Col) -> dict[str, list]:
    """The values of a label column that can be units: text that is not a placeholder such as N/A."""
    known = col.known().items()
    return {v: tally for v, tally in known if isinstance(v, str) and v.strip(WHITE_SPACE).lower() not in BLANK_WORDS}


def _is_unit_column(col: _Col) -> bool:
    units = {_unit_key(value) for value in _unit_values(col)}
    if not 2 <= len(units) <= 12:
        return False
    words = _words(col.name)
    if words & _UNIT_COLUMN_WORDS or all(_is_unit(unit) for unit in units):
        return True
    return bool(words & _UNIT_WORDS) and any(_is_unit(unit) for unit in units)


def _unit_measure(t: _Table, col: _Col) -> _Col | None:
    """The number column a unit column describes: the one that shares its name, else the nearest
    (the one before it when two are equally near)."""
    numbers = [c for c in t.cols if c.fam in NUMBERS and c.role != "id"]
    stem = _words(col.name) - _UNIT_COLUMN_WORDS - _UNIT_WORDS
    named = [c for c in numbers if stem and stem <= _words(c.name)]
    return min(named or numbers, key=lambda c: (abs(c.pos - col.pos), c.pos > col.pos), default=None)


def _unit_column(t: _Table, col: _Col) -> list[_Finding]:
    """A column of units (kg / lb, units / cartons, USD / EUR) with more than one unit in it."""
    measure = _unit_measure(t, col)
    weight = f"coalesce(sum(abs({measure.num})), 0)" if measure else "0"
    sizes = dict(t.all(f"SELECT {col.q}, {weight} FROM {t.ref} GROUP BY 1"))
    units: dict[str, dict] = {}  # unit -> its spellings, rows and size in the measure
    for value, (rows, _) in _unit_values(col).items():
        unit = units.setdefault(_unit_key(value), {"spellings": [], "rows": 0, "size": 0.0})
        unit["spellings"].append(value)
        unit["rows"] += rows
        unit["size"] += sizes.get(value) or 0.0
    for key, unit in units.items():  # a unit we know goes by its short name, any other as it is written most often
        commonest = max(unit["spellings"], key=lambda value: col.values[value][0])
        unit["name"] = key if key in _UNIT_SIZE else _one_line(commonest.strip(WHITE_SPACE))
    ranked = sorted(units.items(), key=lambda item: (-item[1]["rows"], item[0]))
    (target, major), minor = ranked[0], ranked[1:]
    spelling = max(major["spellings"], key=lambda value: col.values[value][0])
    minor_values = [value for _, unit in minor for value in unit["spellings"]]
    minor_rows = sum(unit["rows"] for _, unit in minor)
    says = _join(f"{unit['name']} {_count(unit['rows'], 'row')}" for _, unit in ranked)
    mixed = _join(unit["name"] for _, unit in ranked) if len(ranked) < 4 else f"{len(ranked)} units"
    factors = [(unit["name"], unit, _unit_factor(key, target)) for key, unit in minor]
    title = f"{(measure or col).name}: {mixed} mixed"
    if measure:
        if all(factor is not None for _, _, factor in factors):
            part = sum(unit["size"] * factor for _, unit, factor in factors)
            impact = _impact(measure.name, part, measure.size - sum(unit["size"] for _, unit in minor) + part)
        else:
            impact = t.row_share(minor_rows)
        fixes = _unit_fixes(col, measure, major["name"], spelling, factors)
    else:
        impact, fixes = t.row_share(minor_rows), []
    cols = ([measure.name] if measure else []) + [col.name]
    check = _check(
        f"mixed_units:{col.name}", "mixed_units", "red", title, says, cols, rows=minor_rows, impact=impact,
        examples=[_quote(value) for value in minor_values], show=_in(col, minor_values), fixes=fixes,
    )
    odd = _in_sql(col.q, minor_values)
    return [_Finding(check, odd=odd, explain=True, exclude=tuple(cols))]


def _unit_fixes(col: _Col, measure: _Col, target: str, spelling: str, factors: list) -> list[dict]:
    """Convert the minority units to the majority one: prefilled when the conversion is known,
    otherwise the same step with a factor of 1 for the user to replace."""
    cols = [measure.name, col.name]
    relabel = {"col": col.name, "expr": lit(spelling)}
    ready = [(name, unit, factor) for name, unit, factor in factors if factor is not None]
    fixes = []
    if ready:
        values = [value for _, unit, _ in ready for value in unit["spellings"]]
        if len(ready) == 1:
            times = _factor_sql(ready[0][2])
        else:
            whens = [f"WHEN {lit(v)} THEN {_factor_sql(factor)}" for _, unit, factor in ready for v in unit["spellings"]]
            times = f"CASE {col.q} {' '.join(whens)} ELSE 1 END"
        params = {"set": [{"col": measure.name, "expr": f"{measure.q} * {times}"}, relabel], "where": _in(col, values)}
        names = _join(name for name, _, _ in ready)
        by = _join(f"x {float(factor):.4g}" for _, _, factor in ready)
        fix = _fix(
            f"Convert {names} to {target}", "update", params, f"Converted {measure.name} from {names} to {target} ({by})", cols
        )
        fix["_for"] = True
        fixes.append(fix)
    for name, unit, factor in factors:
        if factor is None:
            setting = [{"col": measure.name, "expr": f"{measure.q} * 1"}, relabel]
            params = {"set": setting, "where": _in(col, unit["spellings"])}
            assumption = f"Converted {measure.name} from {name} to {target}"
            fixes.append(_fix(f"Convert {name} to {target}...", "update", params, assumption, cols, open_form=True))
    return fixes


def _units_in_cells(t: _Table, col: _Col) -> list[_Finding]:
    """Text cells that hold a number and its unit ("12 kg", "5 lb") with more than one unit."""
    pattern = lit(_CELL_NUMBER_SQL)
    suffix = f"lower(regexp_extract({col.q}, {pattern}, 3))"
    seen = t.all(
        f"SELECT regexp_matches({col.q}, {pattern}), {suffix}, count(*) FROM {t.ref} "
        f"WHERE NOT {col.blank} GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 200"
    )
    fitting = sum(n for ok, text, n in seen if ok and (not text or _UNIT_TEXT.fullmatch(text) or _PACK.search(text)))
    if fitting < 0.95 * col.filled:
        return []
    units: dict[str, dict] = {}  # unit -> its spellings and cells
    for ok, text, cells in seen:
        if ok and text:
            unit = units.setdefault(_unit_key(text), {"spellings": [], "rows": 0})
            unit["spellings"].append(text)
            unit["rows"] += cells
    if not 2 <= len(units) <= 6 or not any(_is_unit(unit) for unit in units):
        return []
    ranked = sorted(units.items(), key=lambda item: (-item[1]["rows"], item[0]))
    (target, _), minor = ranked[0], ranked[1:]
    minor_rows = sum(unit["rows"] for _, unit in minor)
    minor_texts = [text for _, unit in minor for text in unit["spellings"]]
    factors = [(name, unit, _unit_factor(name, target)) for name, unit in minor]
    whens = [
        f"WHEN {lit(text)} THEN {_factor_sql(factor)}"
        for _, unit, factor in factors
        if factor is not None
        for text in unit["spellings"]
    ]
    number = f"TRY_CAST(replace(regexp_replace({col.q}, {pattern}, '\\1\\2'), ',', '') AS DOUBLE)"
    expr = f"{number} * CASE {suffix} {' '.join(whens)} ELSE 1 END" if whens else number
    converted = _join(f"{name} x {float(factor):.4g}" for name, _, factor in factors if factor is not None)
    unknown = [name for name, _, factor in factors if factor is None]
    assumption = f"Read {col.name} as numbers in {target}" + (f" (converted {converted})" if converted else "")
    label = f"Convert to {target}" + ("..." if unknown else "")
    fix = _fix(label, "formula", {"name": col.name, "expr": expr}, assumption, [col.name], open_form=bool(unknown))
    says = _join(f"{name} in {_count(unit['rows'], 'cell')}" for name, unit in ranked)
    odd = _in_sql(suffix, minor_texts)
    title = f"{col.name}: {_join(name for name, _ in ranked)} inside cells"
    check = _check(
        f"mixed_units:{col.name}", "mixed_units", "red", title, says, [col.name], rows=minor_rows,
        impact=t.row_share(minor_rows), examples=[_quote(text) for text in minor_texts], show={"sql": odd},
        fixes=[fix],
    )
    return [_Finding(check, odd=odd, explain=True, exclude=(col.name,))]


def _rate_scales(t: _Table, col: _Col) -> list[_Finding]:
    """A rate written both as a fraction (0.945) and as a whole percentage (94.5)."""
    x = col.num
    fraction, percent = f"{x} > 0 AND {x} <= 1", f"{x} > 1"
    small, big, size_small, size_big, mid_small, top_small, mid_big, low_big = t.one(
        f"SELECT count(*) FILTER (WHERE {x} <= 1), count(*) FILTER (WHERE {percent}), "
        f"coalesce(sum({x}) FILTER (WHERE {x} <= 1), 0), coalesce(sum({x}) FILTER (WHERE {percent}), 0), "
        f"median({x}) FILTER (WHERE {fraction}), max({x}) FILTER (WHERE {fraction}), "
        f"median({x}) FILTER (WHERE {percent}), min({x}) FILTER (WHERE {percent}) FROM {t.ref}"
    )
    if min(small, big) < SCALE_MIN_ROWS or not mid_small or not mid_big:
        return []
    # one rate on two scales: the values above 1 are the ones up to 1 times a hundred, and nothing lies
    # in between. Prices from 0.50 to 90 have no such gap, and are left alone.
    if not 1 / RATE_AGREEMENT <= (mid_big / 100) / mid_small <= RATE_AGREEMENT or low_big < SCALE_GAP * top_small:
        return []
    says = f"{_count(small, 'row')} from 0 to 1, {_count(big, 'row')} from 1 to 100"
    if big <= small:
        rows, impact, where, odd = big, _converted(col, size_big, 0.01), {"op": ">", "value": 1}, f"{col.q} > 1"
        label, expr = f"Divide {_count(big, 'value')} by 100", f"{col.q} / 100.0"
        assumption = f"Divided {_count(big, 'value')} of {col.name} by 100 to put every row on the 0 to 1 scale"
    else:
        rows, impact, where, odd = small, _converted(col, size_small, 100), {"op": "<=", "value": 1}, f"{col.q} <= 1"
        label, expr = f"Multiply {_count(small, 'value')} by 100", f"{col.q} * 100.0"
        assumption = f"Multiplied {_count(small, 'value')} of {col.name} by 100 to put every row on the 0 to 100 scale"
    where = {"col": col.name, **where}
    fix = _fix(label, "update", {"set": [{"col": col.name, "expr": expr}], "where": where}, assumption, [col.name])
    fix["_for"] = True
    title = f"{col.name}: fractions and percentages mixed"
    check = _check(
        f"mixed_units:{col.name}", "mixed_units", "red", title, says, [col.name], rows=rows, impact=impact,
        show=where, fixes=[fix],
    )
    return [_Finding(check, odd=odd, explain=True, exclude=(col.name,))]


def _scale_shifts(t: _Table, taken: set[str]) -> list[_Finding]:
    """One label value whose numbers run many times above or below every other value's.

    A first scan compares typical levels (the mean of the logs) per label value; a value that
    stands at least SCALE_GAP apart from its nearest neighbour while the others agree with each
    other is then confirmed on the real numbers.
    """
    measures = [c for c in t.measures if c.name not in taken and c.cuts and c.filled >= 3 * SCALE_MIN_ROWS]
    measures = [c for c in measures if c.cuts[0] <= 0 or c.cuts[4] >= SCALE_GAP * c.cuts[0]][:12]
    dims = [d for d in t.dims if d.name not in taken and 3 <= len(d.known()) <= SCALE_MAX_VALUES][:20]
    if not measures or not dims:
        return []
    logs = ", ".join(f"CASE WHEN {m.num} > 0 THEN ln({m.num}) END AS __l{j}" for j, m in enumerate(measures))
    totals = ", ".join(f"count(__l{j}), sum(__l{j})" for j in range(len(measures)))
    levels: dict[tuple[int, int], list] = {}  # (label column, measure) -> [(typical log, value, rows)]
    for i, value, tallies in _sets(t, dims, logs, totals):
        for j in range(len(measures)):
            rows, total = tallies[2 * j], tallies[2 * j + 1]
            if value is not None and rows >= SCALE_MIN_ROWS:
                levels.setdefault((i, j), []).append((total / rows, value, rows))
    found: list[_Finding] = []
    for (i, j), ranked in sorted(levels.items()):
        ranked.sort(key=lambda item: item[0])
        if len(ranked) < 3:
            continue
        for odd, nearest, rest in ((ranked[0], ranked[1], ranked[1:]), (ranked[-1], ranked[-2], ranked[:-1])):
            gap = math.exp(abs(nearest[0] - odd[0]))
            others_agree = math.exp(rest[-1][0] - rest[0][0]) < gap / 2
            minority = odd[2] <= sum(rows for _, _, rows in rest)  # the value on most rows sets the scale
            if gap >= SCALE_GAP and others_agree and minority:
                measure, dim = measures[j], dims[i]
                confirm = lambda measure=measure, dim=dim, value=odd[1]: _scale_shift(t, measure, dim, value)  # noqa: E731
                found += t.attempt("mixed_units", [measure.name, dim.name], confirm)
    return found


def _scale_shift(t: _Table, measure: _Col, dim: _Col, value: Any) -> list[_Finding]:
    """Confirm on the real numbers: medians at least SCALE_GAP apart and the middle 80% not overlapping."""
    here = f"{dim.q} = {lit(value)}"
    there = f"NOT {dim.blank} AND {dim.q} <> {lit(value)}"
    x = measure.num
    mine, rest, rows, size = t.one(
        f"SELECT quantile_cont({x}, [0.1, 0.5, 0.9]) FILTER (WHERE {here}), "
        f"quantile_cont({x}, [0.1, 0.5, 0.9]) FILTER (WHERE {there}), "
        f"count(*) FILTER (WHERE {here}), coalesce(sum(abs({x})) FILTER (WHERE {here}), 0) FROM {t.ref}"
    )
    if not mine or not rest or mine[1] <= 0 or rest[1] <= 0:
        return []
    below = mine[1] < rest[1]
    ratio = rest[1] / mine[1] if below else mine[1] / rest[1]
    apart = mine[2] < rest[0] if below else mine[0] > rest[2]
    if ratio < SCALE_GAP or not apart:
        return []
    factor = next((f for f in _ROUND_FACTORS if abs(math.log(ratio / f)) <= 0.15), float(f"{ratio:.2g}"))
    place = f"{dim.name} = {_label(value)}"
    says = f"Typically {_n(mine[1])} vs {_n(rest[1])} elsewhere: probably another unit"
    where = {"col": dim.name, "op": "=", "value": _plain(value)}
    expr = f"{measure.q} {'*' if below else '/'} {_factor_sql(factor)}"
    fix = _fix(
        f"{'Multiply' if below else 'Divide'} by {_n(factor)}...",
        "update",
        {"set": [{"col": measure.name, "expr": expr}], "where": where},
        f"{'Multiplied' if below else 'Divided'} {measure.name} by {_n(factor)} for {place} (assumed a different unit)",
        [measure.name, dim.name],
        open_form=True,
    )
    explained = {"col": dim.name, "values": [_plain(value)], "text": f"all {place}"}
    title = f"{measure.name}: about {_n(factor)}x {'lower' if below else 'higher'} at {place}"
    check = _check(
        f"mixed_units:{measure.name}+{dim.name}", "mixed_units", "red", title, says, [measure.name, dim.name],
        rows=rows, impact=_converted(measure, size, factor if below else 1 / factor), explained_by=explained,
        show=where, fixes=[fix],
    )
    return [_Finding(check)]


# ---------------------------------------------------------------- spellings


def _tidy(text: str) -> str:
    """A name without what does not matter: capitals, accents, punctuation and extra spaces.
    Signs that change the meaning (A+ and A-, <10 and >10) are kept."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = _SOFT.sub(" ", _HYPHEN_INSIDE.sub(" ", text))
    return " ".join(part for part in text.split() if part.strip("-"))


def _fingerprint(text: str) -> str:
    """The tidy name with its words in order: two spellings with one fingerprint are the same name."""
    return " ".join(sorted(_tidy(text).split()))


@dataclass
class _Name:
    """One name and every way it is spelled in a column."""

    tidy: str
    spellings: list[tuple[str, int, float]]  # (as written, rows, main measure), commonest first
    rows: int
    digits: str  # the numbers in the name, in order: names with other numbers are other names

    @property
    def best(self) -> str:
        return self.spellings[0][0]


def _names(col: _Col) -> list[_Name]:
    """The names in a label column, each with its spellings, commonest name first."""
    groups: dict[str, list] = {}
    for value, (rows, amount) in col.known().items():
        if not isinstance(value, str) or value.strip(WHITE_SPACE).lower() in BLANK_WORDS:
            continue  # N/A and n/a are not two spellings of a name: the placeholder check has them
        if mark := _fingerprint(value):
            groups.setdefault(mark, []).append((value, rows, amount))
    names = []
    for spellings in groups.values():
        spellings.sort(key=lambda s: (-s[1], s[0] != s[0].strip(), s[0]))
        tidy = _tidy(spellings[0][0])
        digits = " ".join(sorted(_DIGITS.findall(tidy)))
        names.append(_Name(tidy, spellings, sum(rows for _, rows, _ in spellings), digits))
    return sorted(names, key=lambda name: (-name.rows, name.best))


def _find_spellings(t: _Table) -> list[_Finding]:
    cols = [c for c in t.cols if c.fam == "text" and c.role != "id" and c.values]
    return t.each("spellings", cols, _spellings)


def _spellings(t: _Table, col: _Col) -> list[_Finding]:
    names = _names(col)
    found = []
    several = [name for name in names if len(name.spellings) > 1]
    if several:
        found.append(_same_name_finding(t, col, several))
    close = _close_names(t, names)
    if close:
        found.append(_close_names_finding(t, col, names, close))
    return found


def _same_name_finding(t: _Table, col: _Col, several: list[_Name]) -> _Finding:
    """Spellings that differ only in capitals, spaces, punctuation, accents or word order."""
    mapping = {text: name.best for name in several for text, _, _ in name.spellings[1:]}
    rows = sum(rows for name in several for _, rows, _ in name.spellings[1:])
    amount = sum(amount for name in several for _, _, amount in name.spellings[1:])
    says = "; ".join(
        _join((f"{_quote(text)} {_n(n)}" for text, n, _ in name.spellings), limit=5) for name in several[:3]
    )
    says += f"; and {len(several) - 3} more" if len(several) > 3 else ""
    if len(several) == 1:
        title = f"{col.name}: {len(several[0].spellings)} spellings of {_quote(several[0].best)}"
    else:
        title = f"{col.name}: {len(several)} values spelled several ways"
    changed = _count(rows, "cell")
    fixes = [
        _fix(
            "Merge spellings",
            "map_values",
            {"col": col.name, "map": mapping},
            f"Merged {_count(len(mapping), 'spelling')} in {col.name} into the commonest spelling ({changed} changed)",
            [col.name],
        )
    ]
    if all(" ".join(text.split()) == " ".join(best.split()) for text, best in mapping.items()):
        params = {"cols": [col.name], "fn": "clean"}
        assumption = f"Removed extra spaces in {col.name} ({changed} changed)"
        fixes.insert(0, _fix("Remove extra spaces", "text", params, assumption, [col.name]))
    check = _check(
        f"spellings:{col.name}", "spellings", "amber", title, says, [col.name], rows=rows,
        impact=t.weigh(rows, amount), examples=[f"{_quote(text)} -> {_quote(best)}" for text, best in mapping.items()],
        show=_in(col, mapping), fixes=fixes,
    )
    return _Finding(check)


def _close_names(t: _Table, names: list[_Name]) -> dict[int, int]:
    """Rare names that are probably a common one misspelt or cut short: {rare index: common index}.

    Misspelt = Jaro-Winkler similarity of at least JARO_WINKLER_MIN; cut short = every word of the
    rare name sits in exactly one longer name. Either way the rare name has at most RARE_SHARE of
    the common one's rows, and the two never differ in their digits ("DC 1" is not "DC 2").
    """
    if len(names) < 2:
        return {}
    # the names go into the query as a list of literals: lists passed as parameters are slow to bind
    listed = ", ".join(f"({i}, {lit(name.tidy)}, {name.rows}, {lit(name.digits)})" for i, name in enumerate(names))
    alike = t.all(
        f"WITH g(i, s, n, d) AS (VALUES {listed}) "
        "SELECT a.i, b.i, jaro_winkler_similarity(a.s, b.s) AS alike FROM g a JOIN g b ON a.d = b.d AND a.i <> b.i "
        f"WHERE a.n <= b.n * {RARE_SHARE} AND length(a.s) >= {CLOSE_MIN_LENGTH} AND length(b.s) >= {CLOSE_MIN_LENGTH} "
        f"AND alike >= {JARO_WINKLER_MIN} QUALIFY row_number() OVER (PARTITION BY a.i ORDER BY alike DESC, b.i) <= 10"
    )
    best: dict[int, tuple[float, int]] = {}  # rare -> (similarity, -common): the most alike, then the commonest
    for rare, common, score in alike:
        if _one_slip_apart(names[rare].tidy, names[common].tidy) and (score, -common) > best.get(rare, (0.0, 0)):
            best[rare] = (score, -common)
    close = {rare: -common for rare, (_, common) in best.items()}
    words = [set(name.tidy.split()) for name in names]
    holders: dict[str, set[int]] = {}  # word -> the names it occurs in
    for i, some in enumerate(words):
        for word in some:
            holders.setdefault(word, set()).add(i)
    for rare, name in enumerate(names):
        if rare in close or not any(len(word) >= 3 for word in words[rare]):
            continue
        longer = [i for i in set.intersection(*(holders[word] for word in words[rare])) if words[rare] < words[i]]
        if len(longer) == 1:
            common = names[longer[0]]
            if name.rows <= RARE_SHARE * common.rows and name.digits == common.digits:
                close[rare] = longer[0]
    for rare in list(close):  # a misspelling of a misspelling belongs to the name at the end of the chain
        seen = {rare}
        while close[rare] in close and close[close[rare]] not in seen:
            seen.add(close[rare])
            close[rare] = close[close[rare]]
    return close


def _one_slip_apart(a: str, b: str) -> bool:
    """Two tidy names differ the way a typing slip does: a space more or less, or one letter wrong,
    missing, added or swapped in words of four letters or more (two such slips when a word of
    eight letters or more is involved). "Warehouse North" / "Warehouse South" and "Plan A" /
    "Plan B" are different names."""
    words_a, words_b = a.split(), b.split()
    if len(words_a) != len(words_b):
        return a.replace(" ", "") == b.replace(" ", "")
    differing = [(x, y) for x, y in zip(words_a, words_b) if x != y]
    if not differing or any(min(len(x), len(y)) < CLOSE_MIN_LENGTH for x, y in differing):
        return False
    allowed = 2 if max(len(word) for pair in differing for word in pair) >= 8 else 1
    return sum(_slips(x, y) for x, y in differing) <= allowed


def _slips(a: str, b: str) -> int:
    """How many single-letter changes (replace, drop, add, swap two neighbours) turn a into b."""
    before, row = None, list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        new = [i]
        for j, y in enumerate(b, 1):
            best = min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (x != y))
            if before and i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                best = min(best, before[j - 2] + 1)
            new.append(best)
        before, row = row, new
    return row[-1]


def _close_names_finding(t: _Table, col: _Col, names: list[_Name], close: dict[int, int]) -> _Finding:
    """Names that are not the same letter for letter but probably meant the same thing."""
    pairs = sorted(close.items(), key=lambda pair: (-names[pair[0]].rows, names[pair[0]].best))
    mapping = {text: names[common].best for rare, common in pairs for text, _, _ in names[rare].spellings}
    rows = sum(names[rare].rows for rare, _ in pairs)
    amount = sum(amount for rare, _ in pairs for _, _, amount in names[rare].spellings)
    if len(pairs) == 1:
        rare, common = (_quote(names[i].best) for i in pairs[0])
        title = f"{col.name}: {rare} is probably {common}"
        says = f"{_count(names[pairs[0][0]].rows, 'row')} vs {_n(names[pairs[0][1]].rows)}"
        label = f"Merge into {common}"
        assumption = f"Treated {rare} as {common} in {col.name} ({_count(rows, 'row')})"
    else:
        title = f"{col.name}: {len(pairs)} probable misspellings"
        says = "; ".join(
            f"{_quote(names[rare].best)} {_n(names[rare].rows)}, probably {_quote(names[common].best)} {_n(names[common].rows)}"
            for rare, common in pairs[:3]
        )
        says += f"; and {len(pairs) - 3} more" if len(pairs) > 3 else ""
        label = f"Merge {len(pairs)} spellings"
        assumption = (
            f"Treated {len(pairs)} rare spellings in {col.name} as the common names they resemble "
            f"({_count(rows, 'row')})"
        )
    fix = _fix(label, "map_values", {"col": col.name, "map": mapping}, assumption, [col.name])
    check = _check(
        f"spellings:{col.name}:close", "spellings", "amber", title, says, [col.name], rows=rows,
        impact=t.weigh(rows, amount), examples=[f"{_quote(a)} -> {_quote(b)}" for a, b in mapping.items()],
        show=_in(col, mapping), fixes=[fix],
    )
    return _Finding(check)


# ---------------------------------------------------------------- stray cells (text that became blank when typed)


def _find_stray_cells(t: _Table) -> list[_Finding]:
    cols = [c for c in t.cols if c.fam in _FAMILY_WORDS and c.filled < t.rows and c.name in t.raw_cols]
    if not cols:
        return []
    counts = t.one(f"SELECT {', '.join(f'count(__s{i})' for i in range(len(cols)))} FROM ({_stray_sql(t, cols)})")
    return t.each("stray_cells", [col for col, count in zip(cols, counts) if count], _stray_cells)


def _stray_sql(t: _Table, cols: list[_Col]) -> str:
    """Rows where a typed cell is blank although the original text said something: that text, per
    column (__s0, __s1, ...). Blank words such as N/A are meant to be blank and do not count."""
    space, placeholders = lit(WHITE_SPACE), ", ".join(lit(word) for word in BLANK_WORDS)
    blanks = " OR ".join(f"{col.q} IS NULL" for col in cols)
    texts = []
    for i, col in enumerate(cols):
        text = f"trim({t.raw_text(col)}, {space})"
        said = f"{text} <> '' AND lower({text}) NOT IN ({placeholders})"
        texts.append(f"CASE WHEN b.{col.q} IS NULL AND {said} THEN {text} END AS __s{i}")
    return (
        f"SELECT b.{qi(RID)}, b.{qi(ORD)}, {', '.join(texts)} "
        f"FROM (SELECT * FROM {t.ref} WHERE {blanks}) b {t.raw_join()}"
    )


def _stray_cells(t: _Table, col: _Col) -> list[_Finding]:
    rows = t.all(
        f"SELECT __s0, count(*), list({qi(RID)} ORDER BY {qi(ORD)})[1:{SHOW_MAX}] FROM ({_stray_sql(t, [col])}) "
        "WHERE __s0 IS NOT NULL GROUP BY GROUPING SETS ((__s0), ()) "
        f"ORDER BY GROUPING(__s0) DESC, 2 DESC, 1 LIMIT {STRAY_TEXTS + 1}"
    )
    (_, total, rids), texts = rows[0], rows[1:]  # the first row is the total over every stray text
    kind = _FAMILY_WORDS[col.fam]
    shown = _join((f"{_quote(text)} x{_n(count)}" for text, count, _ in texts), limit=3)
    title = f"{col.name}: {_count(total, 'cell is', 'cells are')} not {kind}"
    says = f"{shown}: counted as blank"
    fixes = []
    for text, count, text_rids in texts:
        number = _read_number(text, col.fam)
        if number is not None and count <= SHOW_MAX and len(fixes) < 3:
            # the cells are known by their row only (their own value is blank), and a step's filter
            # cannot name the row id: so the fix is the cell edits themselves
            edits = [{"rid": rid, "col": col.name, "value": number} for rid in text_rids]
            assumption = f"Read {_quote(text)} as {_n(number)} in {col.name} ({_count(count, 'cell')})"
            label = f"Read {_quote(text)} as {_n(number)}"
            fixes.append(_fix(label, "edit_cells", {"edits": edits}, assumption, [col.name], by_row=True))
    level = "red" if any(_DIGITS.search(text) for text, _, _ in texts) else "amber"
    check = _check(
        f"stray_cells:{col.name}", "stray_cells", level, title, says, [col.name], rows=total,
        impact=t.row_share(total), examples=[_quote(text) for text, _, _ in texts], show=_rid_filter(rids),
        fixes=fixes,
    )
    odd = _in_sql(qi(RID), rids) if total <= SHOW_MAX else None
    return [_Finding(check, odd=odd, explain=True, exclude=(col.name,))]


def _read_number(text: str, fam: str) -> int | float | None:
    """The one number a stray text holds ("120 cartons" -> 120), when the column wants numbers."""
    found = _ONE_NUMBER.fullmatch(text) if fam in NUMBERS else None
    if not found:
        return None
    number = float(found[1].replace(",", ""))
    if number.is_integer():
        return int(number)
    return number if fam == "decimal" else None


# ---------------------------------------------------------------- numbers: far out, negative


def _usual_range(col: _Col) -> tuple[float | None, float | None, float, bool]:
    """(low fence, high fence, width of the middle half, on a log scale) of a measure.

    The fences lie FENCE middle-half widths beyond the middle half. When the top 1% of the rows
    already lies beyond the high fence (or starts LOG_SCALE_RATIO times above the median) the tail
    is part of the data, and the range is drawn on a log scale instead; a side whose tail still
    reaches beyond its fence has no fence at all. A column that holds one value on nearly every
    row gets fences at an eighth and at eight times that value.
    """
    p01, q1, mid, q3, p99 = col.cuts
    width = q3 - q1
    if width <= 0:  # at least half the rows share one value: use the middle 98% instead
        width = p99 - p01
        if width > 0:
            return p01 - FENCE * width, p99 + FENCE * width, width, False
        if mid > 0:  # one value on nearly every row: far out is many times that value, or a small part of it
            return mid / 2**FENCE, mid * 2**FENCE, math.log(2), True
        return None, None, 0.0, False
    low, high = q1 - FENCE * width, q3 + FENCE * width
    low = low if p01 >= low else None
    if p99 <= high and not (mid > 0 and p99 > LOG_SCALE_RATIO * mid):
        return low, high, width, False
    if q1 <= 0:
        return low, None, width, False
    spread = (q3 / q1) ** FENCE
    return q1 / spread, (q3 * spread if p99 <= q3 * spread else None), math.log(q3 / q1), True


def _find_far_out(t: _Table) -> list[_Finding]:
    cols = [c for c in t.measures if c.cuts and c.filled >= FAR_OUT_MIN_VALUES]
    return t.each("far_out", cols, _far_out)


def _far_out(t: _Table, col: _Col) -> list[_Finding]:
    """Values beyond the usual range that also stand apart from every value nearer to it."""
    low, high, width, log_scale = _usual_range(col)
    x = col.num
    positive = f" AND {x} > 0" if log_scale else ""
    kept = f" AND {t.beside_totals[1]}" if t.totals else ""
    sides = []  # (above?, the last value that still belongs, [(value, rows)] of the far-out values, most extreme last)
    for above, fence in ((True, high), (False, low)):
        edge = float(col.high if above else col.low)
        if fence is None or not math.isfinite(edge) or (edge <= fence if above else edge >= fence):
            continue
        beyond = f"{x} > {lit(fence)}" if above else f"{x} < {lit(fence)}{positive}"
        last = t.one(f"SELECT {'max' if above else 'min'}({x}) FROM {t.ref} WHERE NOT ({beyond}){positive}")[0]
        values = t.all(
            f"SELECT {x}, count(*) FROM {t.ref} WHERE ({beyond}){kept} GROUP BY 1 "
            f"ORDER BY 1 {'ASC' if above else 'DESC'} LIMIT {FAR_OUT_VALUES + 1}"
        )
        if last is None or len(values) > FAR_OUT_VALUES:
            continue
        for k, (value, _) in enumerate(values):  # walk outwards until a value stands apart
            step = abs(math.log(value / last)) if log_scale else abs(value - last)
            if step >= FAR_OUT_STEP * width:
                sides.append((above, last, values[k:]))
                break
            last = value
    if not sides:
        return []
    parts, conditions, odd, shown = [], [], [], []
    rows = size = 0
    for above, last, values in sides:
        n = sum(count for _, count in values)
        rows, size = rows + n, size + sum(abs(value) * count for value, count in values)
        extremes = [_n(value) for value, _ in values[::-1][:3]]
        shown += extremes
        if above:
            top = " at the top" if len(values) > 3 else ""
            parts.append(f"{_count(n, 'row')} above ({_join(extremes)}{top}), the rest {_n(last)} or less")
            conditions.append({"col": col.name, "op": ">", "value": _plain(last)})
            odd.append(f"{col.q} > {lit(last)}")
        else:
            bottom = " at the bottom" if len(values) > 3 else ""
            parts.append(f"{_count(n, 'row')} below ({_join(extremes)}{bottom}), the rest {_n(last)} or more")
            under = {"col": col.name, "op": "<", "value": _plain(last)}
            conditions.append({"all": [under, {"col": col.name, "op": ">", "value": 0}]} if log_scale else under)
            odd.append(f"({col.q} < {lit(last)}{f' AND {col.q} > 0' if log_scale else ''})")
    impact = _impact(col.name, size, col.size)
    says = "; ".join(parts)
    more = f"Half of all rows lie between {_n(col.cuts[1])} and {_n(col.cuts[3])}."
    assumption = f"Removed {_count(rows, 'row')} where {col.name} is far outside the usual range ({_join(shown)})"
    if impact:
        assumption += f", {_pct(impact['share'])} of the {col.name} total"
    where = conditions[0] if len(conditions) == 1 else {"any": conditions}
    if t.totals:
        where = {"all": [where, *t.beside_totals[0]]}
    fix = _fix(f"Remove {_these(rows)}", "filter", {"where": where, "mode": "remove"}, assumption, [col.name])
    title = f"{col.name}: {_count(rows, 'row')} far outside the usual range"
    check = _check(
        f"far_out:{col.name}", "far_out", "amber", title, says, [col.name], rows=rows, impact=impact, examples=shown,
        show=where, fixes=[fix], more=more,
    )
    return [_Finding(check, odd=f"({' OR '.join(odd)}){kept}", explain=True, exclude=(col.name,))]


def _find_negatives(t: _Table) -> list[_Finding]:
    found = []
    for col in t.measures:
        rows = col.negatives
        if not rows or rows > NEGATIVE_MAX * col.filled:
            continue
        title = f"{col.name} is negative on {_count(rows, 'row')}"
        says = f"{_n(col.negative_total)} in all, in a total of {_n(col.total)}"
        where = {"col": col.name, "op": "<", "value": 0}
        assumption = f"Removed {_count(rows, 'row')} where {col.name} is negative ({_n(col.negative_total)} in all)"
        fix = _fix(f"Remove {_these(rows)}", "filter", {"where": where, "mode": "remove"}, assumption, [col.name])
        check = _check(
            f"negatives:{col.name}", "negatives", "amber", title, says, [col.name], rows=rows,
            impact=_impact(col.name, col.negative_total, col.size), show=where, fixes=[fix],
        )
        found.append(_Finding(check, odd=f"{col.q} < 0", explain=True, exclude=(col.name,)))
    return found


# ---------------------------------------------------------------- rows that need a decision


def _find_blanks(t: _Table) -> list[_Finding]:
    cols = [c for c in t.cols if c.filled and BLANK_MIN <= (t.rows - c.filled) / t.rows <= BLANK_MAX]
    if cols and t.totals:  # a totals row is blank in most columns by nature: that alone is not worth a decision
        beside = t.one(
            f"SELECT {', '.join(f'count(*) FILTER (WHERE {c.blank})' for c in cols)} FROM {t.ref} WHERE {t.beside_totals[1]}"
        )
        cols = [col for col, blank in zip(cols, beside) if blank]
    found = []
    for col in cols:
        rows = t.rows - col.filled
        where = {"col": col.name, "op": "is_blank", "value": None}
        assumption = f"Removed {_count(rows, 'row')} where {col.name} is blank"
        fix = _fix(f"Remove {_these(rows)}", "filter", {"where": where, "mode": "remove"}, assumption, [col.name])
        fix["_weigh"] = True
        title = f"{col.name} is blank on {_count(rows, 'row')}"
        says = f"{_pct(rows / t.rows)} of rows"
        weigh = col is not t.main  # the rows where the main measure is blank hold none of it
        check = _check(
            f"blanks:{col.name}", "blanks", "amber", title, says, [col.name], rows=rows,
            impact=None if weigh else t.row_share(rows), show=where, fixes=[fix],
        )
        found.append(_Finding(check, odd=col.blank, explain=True, weigh=weigh, exclude=(col.name,)))
    return found


def _find_out_of_scope(t: _Table) -> list[_Finding]:
    """Label values such as Cancelled, Void, Test, Deleted or Draft: rows that may not belong."""
    found = []
    for col in (c for c in t.dims if c.fam == "text"):
        hits = [(value, tally) for value, tally in col.known().items() if _OUT_OF_SCOPE.search(value)]
        hits.sort(key=lambda hit: -hit[1][0])
        rows = sum(tally[0] for _, tally in hits)
        if not hits or rows * 2 >= t.rows:
            continue
        values = [value for value, _ in hits]
        impact = t.weigh(rows, sum(tally[1] for _, tally in hits))
        named = _join((_quote(value) for value in values), last="or")
        assumption = f"Left out {_count(rows, 'row')} where {col.name} is {named} ({impact['text']})"
        params = {"where": _in(col, values), "mode": "remove"}
        fix = _fix(f"Leave out {_these(rows)}", "filter", params, assumption, [col.name])
        check = _check(
            f"out_of_scope:{col.name}", "out_of_scope", "amber", f"{col.name} = {named} may be out of scope",
            f"{_count(rows, 'row')}, {impact['text']}", [col.name], rows=rows, impact=impact, examples=[_quote(v) for v in values], show=_in(col, values),
            fixes=[fix],
        )
        found.append(_Finding(check, odd=_in_sql(col.q, values), explain=True, exclude=(col.name,)))
    return found


def _find_blank_words(t: _Table) -> list[_Finding]:
    """Text cells that say N/A, none, - and the like: they count as a value, not as blank."""
    return t.each("blank_words", [c for c in t.cols if c.fam == "text" and c.placeholders], _blank_words)


def _blank_words(t: _Table, col: _Col) -> list[_Finding]:
    if col.values is not None:
        known = col.known().items()
        hits = [(v, rows, amount) for v, (rows, amount) in known if v.strip(WHITE_SPACE).lower() in BLANK_WORDS]
    else:
        word = f"lower(trim({col.q}, {lit(WHITE_SPACE)}))"
        hits = t.all(
            f"SELECT {col.q}, count(*), sum({t.amount}) FROM {t.ref} "
            f"WHERE strlen({col.q}) <= 8 AND {_in_sql(word, BLANK_WORDS)} GROUP BY 1"
        )
    hits = sorted(hits, key=lambda hit: (-hit[1], hit[0]))
    rows = sum(count for _, count, _ in hits)
    values = [value for value, _, _ in hits]
    shown = _join(f"{_quote(value)} x{_n(count)}" for value, count, _ in hits)
    says = f"{shown}: counted as a value, not as blank"
    quoted = [_quote(value) for value in values]
    assumption = f"Treated {_join(quoted)} in {col.name} as blank ({_count(rows, 'cell')})"
    params = {"col": col.name, "map": {value: "" for value in values}}
    fix = _fix("Treat as blank", "map_values", params, assumption, [col.name])
    title = f"{col.name}: {_count(rows, 'cell says', 'cells say')} {_join(quoted, last='or', limit=2)}"
    check = _check(
        f"blank_words:{col.name}", "blank_words", "note", title, says, [col.name], rows=rows,
        impact=t.weigh(rows, sum(amount or 0 for _, _, amount in hits)), examples=quoted, show=_in(col, values),
        fixes=[fix],
    )
    return [_Finding(check)]


def _find_constant(t: _Table) -> list[_Finding]:
    """Columns that say nothing: blank on every row, or the same value on every row."""
    found = []
    removable = len(t.cols) > 1  # a table keeps at least one column
    for col in t.cols:
        drop = {"cols": [col.name]}
        if not col.filled:
            fix = _fix("Remove column", "drop_columns", drop, f"Removed the empty column {col.name}", [col.name])
            fixes = [fix] if removable else []
            check = _check(f"empty:{col.name}", "empty", "note", f"{col.name} is empty", "Blank on every row", [col.name], fixes=fixes)
            found.append(_Finding(check))
        elif col.distinct == 1 and col.filled == t.rows and t.rows > 1 and col.fam != "other":
            # a whole number is said as it is: a constant 2026 is more likely a year than a quantity
            value = _quote(col.low) if col.fam == "text" else (_n(col.low) if col.fam == "decimal" else _label(col.low))
            assumption = f"Removed {col.name}, which is {value} on every row"
            fix = _fix("Remove column", "drop_columns", drop, assumption, [col.name])
            check = _check(
                f"constant:{col.name}", "constant", "note", f"{col.name} is the same on every row",
                f"{value} on every row", [col.name], examples=[value], fixes=[fix] if removable else [],
            )
            found.append(_Finding(check))
    return found


# ---------------------------------------------------------------- dates


def _today() -> date:
    return date.today()


def _days(t: _Table, col: _Col) -> list[tuple[date, int, float]]:
    """(day, rows, main measure) for every day the column has rows on, in order."""
    if col.name not in t.days:
        day = f"CAST(greatest(least({col.when}, TIMESTAMP '9999-12-31'), TIMESTAMP '0001-01-01') AS DATE)"
        t.days[col.name] = t.all(
            f"SELECT {day}, count(*), sum({t.amount}) FROM {t.ref} WHERE {col.q} IS NOT NULL GROUP BY 1 ORDER BY 1"
        )
    return t.days[col.name]


def _split_days(days: list) -> tuple[list, list, list]:
    """(placeholder days, usual days, days after today). A kind of odd day that holds half the
    rows or more is how the column is, not an oddity. The usual days are the ones whose coverage
    can be judged: never a placeholder, and within the years a filter can name (1901 to 2099)."""
    today, total = _today(), sum(rows for _, rows, _ in days)
    stand_ins = [d for d in days if d[0].year <= 1900 or d[0] == date(1970, 1, 1) or d[0].year >= 9999]
    placeholders = [] if sum(rows for _, rows, _ in stand_ins) * 2 >= total else stand_ins
    late = [d for d in days if today < d[0] and d[0].year < 9999]
    if sum(rows for _, rows, _ in late) * 2 >= total:
        late = []
    apart = {d[0] for d in stand_ins + late}
    return placeholders, [d for d in days if d[0] not in apart and d[0].year < 2100], late


def _find_dates(t: _Table) -> list[_Finding]:
    times = [c for c in t.cols if c.fam in TIMES and c.filled]
    found = t.each("odd_dates", times, _odd_dates)
    found += t.each("date_gaps", times, _date_gaps)
    found += t.each("partial_period", times, _partial_period)
    return found


def _odd_dates(t: _Table, col: _Col) -> list[_Finding]:
    """Placeholder dates (1900-01-01, 1970-01-01, 9999-12-31) and dates after today."""
    days = _days(t, col)
    placeholders, _, late = _split_days(days)
    if not placeholders and not late:
        return []
    day = f"CAST({col.when} AS DATE)"
    parts, odd = [], []
    if placeholders:
        rows = sum(n for _, n, _ in placeholders)
        parts.append(f"{_count(rows, 'row')} dated {_join(d.isoformat() for d, _, _ in placeholders)}")
        odd.append(_in_sql(day, [d for d, _, _ in placeholders]))
    if late:
        rows = sum(n for _, n, _ in late)
        parts.append(f"{_count(rows, 'row')} after today (latest {_day(late[-1][0])})")
        odd.append(f"({day} > {lit(_today())} AND {day} < DATE '9999-01-01')")
    rows = sum(n for _, n, _ in placeholders + late)
    says = " and ".join(parts)
    where = _odd_days_filter(col, [d for d, _, _ in days], {d for d, _, _ in placeholders + late})
    where = where or {"sql": " OR ".join(odd)}
    params = {"set": [{"col": col.name, "expr": "NULL"}], "where": where}
    assumption = f"Blanked {_count(rows, 'odd date')} in {col.name}"
    fix = _fix(f"Blank out {_these(rows, 'date')}", "update", params, assumption, [col.name])
    check = _check(
        f"odd_dates:{col.name}", "odd_dates", "amber", f"{col.name}: {_count(rows, 'odd date')}", says, [col.name],
        rows=rows, impact=t.weigh(rows, sum(m or 0 for _, _, m in placeholders + late)),
        examples=[d.isoformat() for d, _, _ in placeholders + late[-2:]], show=where, fixes=[fix],
    )
    return [_Finding(check, odd=" OR ".join(odd), explain=True, exclude=(col.name,))]


def _odd_days_filter(col: _Col, days: list[date], odd: set[date]) -> dict | None:
    """The odd days as a filter. A filter value must be a day between 1900 and 2100 (other years
    are refused as typing slips, SPEC 1.4), so 9999-12-31 is said as "after 2100-12-31" and the
    years up to 1900 as "before 1901-01-01". None when no such filter selects just the odd days."""
    tomorrow, last = _today() + timedelta(days=1), date(2100, 12, 31)
    kinds = [  # per kind of odd day: (filter, the days it selects), the simplest first
        [(_before_day(col, date(1901, 1, 1)), lambda d: d.year <= 1900)],
        [({"all": [_from_day(col, date(1970, 1, 1)), _before_day(col, date(1970, 1, 2))]}, lambda d: d == date(1970, 1, 1))],
        [
            (_from_day(col, tomorrow), lambda d: d >= tomorrow),
            ({"all": [_from_day(col, tomorrow), {"col": col.name, "op": "<=", "value": last.isoformat()}]},
             lambda d: tomorrow <= d <= last),
            ({"col": col.name, "op": ">", "value": last.isoformat()}, lambda d: d > last),
        ],
    ]  # fmt: skip
    conditions, covered = [], set()
    for choices in kinds:
        for condition, selects in choices:
            chosen = {d for d in days if selects(d)}
            if chosen and chosen <= odd:
                conditions.append(condition)
                covered |= chosen
                break
    if covered != odd:
        return None
    return conditions[0] if len(conditions) == 1 else {"any": conditions}


def _date_gaps(t: _Table, col: _Col) -> list[_Finding]:
    """Runs of days without any row inside a column that otherwise has rows nearly every day."""
    _, days, _ = _split_days(_days(t, col))
    if len(days) < DAILY_MIN_DAYS or len(days) < DAILY_SHARE * ((days[-1][0] - days[0][0]).days + 1):
        return []
    gaps = [(a[0], b[0], (b[0] - a[0]).days - 1) for a, b in zip(days, days[1:]) if (b[0] - a[0]).days > GAP_DAYS]
    if not gaps:
        return []
    before, after, longest = max(gaps, key=lambda gap: gap[2])
    first, last = before + timedelta(days=1), after - timedelta(days=1)
    says = f"{_day(first, first.year != last.year)} to {_day(last)}"
    if len(gaps) > 1:
        says = f"{len(gaps)} gaps of {GAP_DAYS} or more days; the longest {says}"
    more = "A trend dips there, and totals for that time are short."
    show = {"all": [_from_day(col, before), _before_day(col, after + timedelta(days=1))]}  # the days around the gap
    title = f"{col.name}: no rows for {longest} days"
    examples = [f"{a + timedelta(days=1)} to {b - timedelta(days=1)}" for a, b, _ in gaps]
    check = _check(f"date_gaps:{col.name}", "date_gaps", "amber", title, says, [col.name], examples=examples, show=show, more=more)
    return [_Finding(check)]


def _partial_period(t: _Table, col: _Col) -> list[_Finding]:
    """A last month or week that stops early and so holds far fewer rows than a usual one."""
    _, days, _ = _split_days(_days(t, col))
    if not days:
        return []
    last_day = days[-1][0]
    found = []  # (period name, its first day, rows, main measure, usual rows, grain)
    for grain in ("month", "week"):
        periods: dict[date, list] = {}
        for day, rows, amount in days:
            start = day.replace(day=1) if grain == "month" else day - timedelta(days=day.weekday())
            tally = periods.setdefault(start, [0, 0.0])
            tally[0] += rows
            tally[1] += amount or 0.0
        if len(periods) < 3:
            continue
        start = max(periods)
        if grain == "month":
            end = (start.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            name = f"{start:%b %Y}"
        else:
            end, name = start + timedelta(days=6), f"the week of {_day(start)}"
        usual = median(tally[0] for first, tally in periods.items() if first != start)
        if last_day < end and periods[start][0] < PARTIAL_SHARE * usual:
            found.append((name, start, periods[start][0], periods[start][1], usual, grain))
    if not found:
        return []
    says = "; ".join(
        f"{name}: {_count(rows, 'row')} vs a usual {_n(round(usual))}" for name, _, rows, _, usual, _ in found
    )
    more = f"{col.name} stops on {_day(last_day)}. A trend reads the unfinished period as a drop."
    name, start, rows, amount, _, grain = found[0]
    stops = f"the {_nth(last_day.day)}" if grain == "month" else f"{last_day:%A}"
    fixes = [
        _fix(
            f"Leave out {name}",
            "filter",
            {"where": _from_day(col, start), "mode": "remove"},
            f"Left out {name} ({_count(rows, 'row')}) because {col.name} stops on {_day(last_day)}",
            [col.name],
        )
        for name, start, rows, _, _, _ in sorted(found, key=lambda period: period[1])  # the earliest start settles both
    ]
    check = _check(
        f"partial_period:{col.name}", "partial_period", "amber", f"{col.name}: {name} stops on {stops}", says,
        [col.name], rows=rows, impact=t.weigh(rows, amount), examples=[name for name, *_ in found],
        show=_from_day(col, start), fixes=fixes, more=more,
    )
    return [_Finding(check)]


def _find_date_order(t: _Table) -> list[_Finding]:
    """Two dates that nearly always come in one order: the rows where they do not."""
    times = [c for c in t.cols if c.fam in TIMES and c.filled][:8]
    pairs = list(combinations(times, 2))
    if not pairs:
        return []

    def sides(a: _Col, b: _Col) -> tuple[str, str]:  # compared as days when only one of them has a time
        if a.fam == b.fam:
            return a.when, b.when
        return f"CAST({a.when} AS DATE)", f"CAST({b.when} AS DATE)"

    counts = t.one(
        "SELECT "
        + ", ".join(
            f"count(*) FILTER (WHERE {x} < {y}), count(*) FILTER (WHERE {x} > {y}), count(*) FILTER (WHERE {x} = {y})"
            for x, y in (sides(a, b) for a, b in pairs)
        )
        + f" FROM {t.ref}"
    )
    found = []
    for k, (a, b) in enumerate(pairs):
        before, after, same = counts[3 * k : 3 * k + 3]
        both = before + after + same
        x, y = sides(a, b)
        if both < ORDER_MIN_ROWS:
            continue
        if after and before + same >= ORDER_SHARE * both:
            found.append(_date_order_finding(a, b, after, both, f"{y} < {x}"))
        elif before and after + same >= ORDER_SHARE * both:
            found.append(_date_order_finding(b, a, before, both, f"{x} < {y}"))
    return found


def _date_order_finding(first: _Col, second: _Col, rows: int, both: int, odd: str) -> _Finding:
    """`second` normally falls on or after `first`; on `rows` rows (where `odd` is true) it comes before."""
    where = {"sql": odd}
    title = f"{second.name} is before {first.name} on {_count(rows, 'row')}"
    says = f"Same day or later on the other {_n(both - rows)} rows"
    cols = [first.name, second.name]
    remove = _fix(
        f"Remove {_these(rows)}",
        "filter",
        {"where": where, "mode": "remove"},
        f"Removed {_count(rows, 'row')} where {second.name} is before {first.name}",
        cols,
    )
    remove["_weigh"] = True
    blank = _fix(
        f"Blank out {second.name}",
        "update",
        {"set": [{"col": second.name, "expr": "NULL"}], "where": where},
        f"Blanked {second.name} on {_count(rows, 'row')} where it was before {first.name}",
        cols,
    )
    check = _check(
        f"date_order:{first.name}+{second.name}", "date_order", "amber", title, says, cols, rows=rows, show=where,
        fixes=[remove, blank],
    )
    return _Finding(check, odd=odd, explain=True, weigh=True, exclude=tuple(cols))


def _find_time_zones(t: _Table) -> list[_Finding]:
    """Times stamped with different zones, or stamped mixed with bare: found in text columns that
    hold times, and in the original text of date-and-time columns when it is at hand."""
    texts = [
        c
        for c in t.cols
        if c.fam == "text" and all(isinstance(v, str) and _LOOKS_LIKE_TIME.match(v) for v in (c.low, c.high))
    ]
    typed = [c for c in t.cols if c.fam == "datetime" and c.filled and c.name in t.raw_cols]
    return t.each("time_zones", texts + typed, _time_zones)


def _time_zones(t: _Table, col: _Col) -> list[_Finding]:
    def zone(text: str) -> str:  # PST, +0530, or '' for a bare time
        return f"upper(replace(regexp_extract({text}, {lit(_ZONE_SQL)}, 1), ':', ''))"

    if col.fam == "text":
        source = f"SELECT {zone(col.q)} AS z, {qi(RID)}, {qi(ORD)} FROM {t.ref} WHERE NOT {col.blank}"
    else:
        text = t.raw_text(col)
        if not t.one(f"SELECT count(*) FROM {t.raw_ref} r WHERE {zone(text)} <> ''")[0]:
            return []
        source = (
            f"SELECT {zone(text)} AS z, b.{qi(RID)}, b.{qi(ORD)} FROM {t.ref} b {t.raw_join()} "
            f"WHERE b.{col.q} IS NOT NULL"
        )
    zones = t.all(
        f"SELECT z, count(*), list({qi(RID)} ORDER BY {qi(ORD)})[1:{SHOW_MAX}] FROM ({source}) "
        "GROUP BY 1 ORDER BY 2 DESC, 1"
    )
    if len(zones) < 2:
        return []
    rows = sum(count for _, count, _ in zones[1:])
    rids = [rid for _, _, some in zones[1:] for rid in some]
    shown = _join((f"{name or 'none'} {_n(count)}" for name, count, _ in zones), limit=6)
    check = _check(
        f"time_zones:{col.name}", "time_zones", "amber", f"{col.name} mixes time zones", shown, [col.name], rows=rows,
        impact=t.row_share(rows), examples=[name or "none" for name, _, _ in zones], show=_rid_filter(rids),
    )
    return [_Finding(check)]


# ---------------------------------------------------------------- codes: lost zeros, squashed numbers


def _find_lost_zeros(t: _Table) -> list[_Finding]:
    """Codes made of digits where most have one length and the rest are shorter."""
    cols = [
        c
        for c in t.cols
        if c.filled
        if (c.fam == "text" and all(isinstance(v, str) and v.isdecimal() for v in (c.low, c.high)))
        or (c.fam == "int" and c.low >= 0 and _words(c.name) & _FIXED_WIDTH_WORDS)
    ]
    return t.each("lost_zeros", cols, _lost_zeros)


def _lost_zeros(t: _Table, col: _Col) -> list[_Finding]:
    text = f"CAST({col.q} AS VARCHAR)"
    lengths = t.all(
        f"SELECT CASE WHEN regexp_full_match({text}, '\\d+') THEN length({text}) END, count(*), min({text}), "
        f"coalesce(bool_or(starts_with({text}, '0')), FALSE) FROM {t.ref} WHERE NOT {col.blank} GROUP BY 1"
    )
    if any(length is None for length, *_ in lengths):  # not only digits after all
        return []
    usual, count, _, zero_led = max(lengths, key=lambda row: row[1])
    short = sorted((length, n, example) for length, n, example, _ in lengths if length < usual)
    if count < LENGTH_SHARE * col.filled or len(short) != len(lengths) - 1 or not short:
        return []
    # a run of numbers has shorter values too (9998, 9999, 10000): only codes that are padded with
    # zeros elsewhere in the column, or that are named like a fixed-width code, are called short
    if not (zero_led or _words(col.name) & _FIXED_WIDTH_WORDS):
        return []
    rows = sum(n for _, n, _ in short)
    example = short[0][2]
    title = f"{col.name}: {_count(rows, 'value', 'values')} lost leading zeros"
    says = f"Shorter than the usual {usual} digits: {example}, not {example.zfill(usual)}"
    if col.fam == "text":
        too_short = f"length({col.q}) < {usual} AND regexp_full_match({col.q}, '\\d+')"
        expr = f"CASE WHEN {too_short} THEN lpad({col.q}, {usual}, '0') ELSE {col.q} END"
        show = {"col": col.name, "op": "matches", "value": f"^\\d{{1,{usual - 1}}}$"}
    else:
        expr = f"lpad({text}, {usual}, '0')"
        show = {"col": col.name, "op": "<", "value": 10 ** (usual - 1)}
    assumption = f"Padded {_count(rows, 'value')} of {col.name} to {usual} digits with leading zeros"
    params = {"name": col.name, "expr": expr}
    fix = _fix(f"Pad to {usual} digits", "formula", params, assumption, [col.name])
    check = _check(
        f"lost_zeros:{col.name}", "lost_zeros", "amber", title, says, [col.name], rows=rows,
        impact=t.row_share(rows), examples=[e for _, _, e in short], show=show, fixes=[fix],
    )
    return [_Finding(check, odd=f"length({text}) < {usual}", explain=True, exclude=(col.name,))]


def _find_squashed(t: _Table) -> list[_Finding]:
    """Long numbers a spreadsheet rewrote as 1.23E+11: in text columns, and in the original text
    of number columns that identify things."""
    texts = [c for c in t.cols if c.fam == "text" and isinstance(c.low, str) and c.low.lstrip()[:1].isdigit()]
    typed = [c for c in t.cols if c.fam in NUMBERS and c.filled and (c.role == "id" or c.id_like)]
    return t.each("squashed_numbers", texts + [c for c in typed if c.name in t.raw_cols], _squashed)


def _squashed(t: _Table, col: _Col) -> list[_Finding]:
    def squashed(text: str) -> str:  # the LIKE is cheap and spares most cells the pattern match
        return f"({text} LIKE '%E+%' AND regexp_full_match(trim({text}), {lit(_SQUASHED_SQL)}))"

    if col.fam == "text":
        rows, example = t.one(f"SELECT count(*), min({col.q}) FROM {t.ref} WHERE {squashed(col.q)}")
        show = {"col": col.name, "op": "matches", "value": f"^\\s*{_SQUASHED_SQL}\\s*$"}
    else:
        text = t.raw_text(col)
        rows, example, rids = t.one(
            f"SELECT count(*), min({text}), list(b.{qi(RID)} ORDER BY b.{qi(ORD)})[1:{SHOW_MAX}] "
            f"FROM {t.ref} b {t.raw_join()} WHERE {squashed(text)}"
        )
        show = _rid_filter(rids or [])
    if not rows:
        return []
    title = f"{col.name}: {_count(rows, 'value')} squashed by a spreadsheet"
    says = f"{example.strip()}: the digits are gone, do not join on this column"
    check = _check(
        f"squashed_numbers:{col.name}", "squashed_numbers", "red", title, says, [col.name], rows=rows,
        impact=t.row_share(rows), examples=[example.strip()], show=show,
    )
    return [_Finding(check)]


# ---------------------------------------------------------------- impact and "explained by", in one pass


def _weigh_and_explain(t: _Table, findings: list[_Finding]) -> None:
    """Work out, for every finding that names its odd rows, how many rows those are, what they
    hold of the main measure, and whether one label column accounts for them."""
    todo = [f for f in findings if f.odd and (f.explain or f.weigh)]
    dims = t.dims[:EXPLAIN_MAX_COLUMNS]
    for start in range(0, len(todo), 60):  # one bit per finding in a 64-bit mask
        chunk = todo[start : start + 60]
        try:
            tallies = _tally(t, chunk, dims)
        except duckdb.InterruptException:
            raise
        except Exception:  # noqa: BLE001 - one bad condition must not cost the others their explanation
            log.warning("explaining %d checks at once failed on %s; trying one by one", len(chunk), t.ref, exc_info=True)
            tallies = [_tally_alone(t, finding, dims) for finding in chunk]
        for finding, tally in zip(chunk, tallies):
            try:
                if tally:
                    _settle(t, finding, dims, *tally)
            except Exception:  # noqa: BLE001 - the check stands; it only goes without impact and explanation
                log.warning("could not explain check %s on %s", finding.check.get("id"), t.ref, exc_info=True)
    for finding in findings:
        for fix in finding.check["fixes"]:
            fix.pop("_for", None)
            fix.pop("_weigh", None)


def _tally_alone(t: _Table, finding: _Finding, dims: list[_Col]) -> tuple | None:
    try:
        return _tally(t, [finding], dims)[0]
    except duckdb.InterruptException:
        raise
    except Exception:  # noqa: BLE001 - the check stands; it only goes without impact and explanation
        log.warning("could not explain check %s on %s", finding.check.get("id"), t.ref, exc_info=True)
        return None


def _tally(t: _Table, findings: list[_Finding], dims: list[_Col]) -> list[tuple[int, float, dict]]:
    """Per finding: (odd rows, their main measure, {label column index: {value: odd rows}}).
    Each row gets one bit per finding it is odd for; a single scan then counts every label column."""
    mask = " + ".join(f"CASE WHEN ({f.odd}) THEN {1 << bit} ELSE 0 END" for bit, f in enumerate(findings))
    extra = f"{t.amount} AS __m, CAST({mask} AS BIGINT) AS __mask"
    out: list[tuple[int, float, dict]] = [(0, 0.0, {}) for _ in findings]
    sets = _sets(t, dims, extra, "count(*), sum(__m)", also="__mask", where="WHERE __mask > 0")
    for i, value, (bits, rows, amount) in sets:
        for bit in (b for b in range(len(findings)) if bits >> b & 1):
            odd_rows, odd_amount, by_dim = out[bit]
            if i is None:
                out[bit] = (odd_rows + rows, odd_amount + (amount or 0.0), by_dim)
            else:
                by_value = by_dim.setdefault(i, {})
                by_value[value] = by_value.get(value, 0) + rows
    return out


def _settle(t: _Table, finding: _Finding, dims: list[_Col], rows: int, amount: float, by_dim: dict) -> None:
    """Write the explanation and the impact of the odd rows into the check's words."""
    check = finding.check
    best = None  # (fewest values first, then most rows covered), column, values, rows covered
    for i, col in enumerate(dims if finding.explain and rows >= EXPLAIN_MIN_ROWS else []):
        if col.name in finding.exclude:
            continue
        odd_by_value = by_dim.get(i, {})
        telling = [  # a value the label column was not counted under (a float that is not a number) tells nothing
            v
            for v, odd in odd_by_value.items()
            if v in col.values and odd >= max(EXPLAIN_VALUE_ROWS, EXPLAIN_SHARE * col.values[v][0])
        ]
        covered = sum(odd_by_value[v] for v in telling)
        if not telling or len(telling) > EXPLAIN_MAX_VALUES or len(telling) == len(col.values):
            continue
        rank = (len(telling), -covered)
        if covered >= EXPLAIN_COVER * rows and (best is None or rank < best[0]):
            best = (rank, col, sorted(telling, key=lambda v: -odd_by_value[v]), covered)
    if best:
        _, col, values, covered = best
        place = f"{col.name} = {_join((_label(v) for v in values), last='or')}"
        text = f"all {place}" if covered == rows else f"{_n(covered)} of {_n(rows)} are {place}"
        check["explained_by"] = {"col": col.name, "values": [_plain(v) for v in values], "text": text}
        for fix in check["fixes"]:
            if fix.get("_for"):
                fix["assumption"] += f" for {place}"
    if finding.weigh:
        check["impact"] = t.weigh(rows, amount)
        if t.main and check["impact"]:
            for fix in check["fixes"]:
                if fix.get("_weigh"):
                    fix["assumption"] += f" ({check['impact']['text']})"


# ---------------------------------------------------------------- public API

_DETECTORS: tuple[tuple[str, Callable[[_Table], list[_Finding]]], ...] = (
    ("exact_copies", _find_copies),
    ("repeated_key", _find_keys),
    ("totals_row", _find_totals),
    ("mixed_units", _find_mixed_units),
    ("spellings", _find_spellings),
    ("stray_cells", _find_stray_cells),
    ("far_out", _find_far_out),
    ("negatives", _find_negatives),
    ("blanks", _find_blanks),
    ("out_of_scope", _find_out_of_scope),
    ("odd_dates", _find_dates),
    ("date_order", _find_date_order),
    ("time_zones", _find_time_zones),
    ("lost_zeros", _find_lost_zeros),
    ("squashed_numbers", _find_squashed),
    ("constant", _find_constant),
    ("blank_words", _find_blank_words),
)


def run_checks(
    cur: duckdb.DuckDBPyConnection,
    table: str,
    columns: list[dict],
    *,
    roles: dict | None = None,
    main_measure: str | None = None,
    raw: dict | None = None,
) -> dict:
    """Every check on one typed, materialized table.

    `columns` are its visible columns as {"name", "type"}; the table also carries the hidden row id
    and row order columns. `roles` maps column -> "time" | "id" | "measure" | "dimension" | "text"
    (guessed where missing). `main_measure` is the column impact is stated in (default: the first
    units / quantity / cost-like measure, else the share of rows). `raw` = {"table", "columns":
    {name: "cN"}} gives the original text of a file table: it turns on the stray-cells check.

    Returns {"grain": {"keys": [names] | None, "sentence", "repeats"}, "checks": [Check...]} with
    the checks sorted red first, then by impact, then by rows.
    """
    t = _survey(cur, table, columns, roles, main_measure, raw)
    if not t.rows or not t.cols:
        nothing = "The table has no rows" if t.cols else "The table has no columns"
        return {"grain": {"keys": None, "sentence": nothing, "repeats": 0}, "checks": []}
    findings: list[_Finding] = []
    for kind, detect in _DETECTORS:
        findings += t.attempt(kind, [], lambda detect=detect: detect(t))
    if not t.grain["sentence"]:
        t.grain["sentence"] = "Could not work out what one row is"
    _weigh_and_explain(t, findings)
    checks = [finding.check for finding in findings] + t.failed
    checks.sort(key=lambda c: (LEVELS.index(c["level"]), -(c["impact"] or {}).get("share", 0.0), -c["rows"], c["id"]))
    return {"grain": t.grain, "checks": checks}


def explain(
    cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict], odd_sql: str, roles: dict | None
) -> dict | None:
    """The "explained by" finder: the label column whose values account for the odd rows.

    `odd_sql` is a boolean SQL expression over the table's columns that is true on the odd rows.
    A label value counts when at least 95% of its rows are odd; a column explains the odd rows
    when such values (at most five) together hold at least 90% of them. Columns named in `odd_sql`
    are not tried. Returns {"col", "values", "text"} or None. With `roles`, only its "dimension"
    columns are measured; without, every column is and the roles are guessed.
    """
    if roles:
        labels = {name.casefold() for name, role in roles.items() if isinstance(name, str) and role == "dimension"}
        columns = [column for column in columns if column["name"].casefold() in labels]
    t = _survey(cur, table, columns, roles, None, None)
    if not t.rows or not t.dims:
        return None
    named = tuple(col.name for col in t.cols if col.q in odd_sql)
    finding = _Finding({"says": "", "fixes": [], "explained_by": None}, odd=odd_sql, explain=True, exclude=named)
    _weigh_and_explain(t, [finding])
    return finding.check["explained_by"]
