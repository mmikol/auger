"""What a table holds, column by column (SPEC 5): counts, typical values, small histograms, what each
column is for, what one row is, clean ranges for a number column and the value list of one column.

Public API. `cur` is a DuckDB cursor. `table` is a table reference as it goes into SQL
(`x.m_3f2a9c0011223344`, `orders`, `"Open Orders"`): plain and dotted names are quoted part
by part, anything else is quoted as one name, so a name that itself holds a dot must arrive quoted.
`columns` is [{"name", "type"}] with DuckDB type names (extra keys are ignored); the hidden
`__rid` / `__ord` are skipped wherever they are listed. `where_sql` is a compiled boolean expression
(`filters.compile_filter`) or None.

    profile_table(cur, table, columns, where_sql=None) -> {"rows": int, "columns": [Column]}
        Column = {"name": str, "type": str, "family": str, "role": str, "blank": int, "distinct": int,
                  "unique": bool, "top": [{"value", "n": int}], "hist": [{"lo", "hi", "n": int}], "width": int}
          plus for int / decimal:     "min", "max", "mean", "median", "p25", "p75", "zeros": int, "negatives": int
          plus for date / datetime:   "min", "max" (text), "span_days": int
          plus for text / other:      "min_len": int, "max_len": int
    roles(cur, table, columns, profile=None) -> {name: "time" | "id" | "measure" | "dimension" | "text"}
    widths(profile) -> {name: int}                      # characters, 4 to 60
    grain(cur, table, columns, profile=None)
        -> {"keys": [name, ...] | None, "sentence": str, "repeats": int, "exact_copies": int}
    bins(cur, table, col, n=5) -> [edge, ...]           # int edges for whole numbers, float otherwise; may be []
    column_values(cur, table, col, where_sql=None, search=None, limit=200)
        -> {"values": [{"value", "n": int}], "distinct": int, "blank": int}

Every function returns plain, JSON-ready values (SPEC 1.5): whole numbers past 2^53 travel as text,
dates as "YYYY-MM-DD", dates with a time as "YYYY-MM-DD HH:MM:SS". A value in "top", "hist" or
"values" can go straight into a filter (`=`, `in`, `>=` lo and `<` hi) and selects the rows counted
(not for 4-byte FLOAT columns, times with fractions of a second, or dates outside 1900-2100, which
the filter model does not take). The whole table is scanned, nothing is sampled, so every count
matches what a filter or a group-by on the same rows returns. "Blank" is the app-wide meaning
(`sqlutil.blank_sql`), plus numbers and dates that are not finite, which the grid shows as blank too.

`bins` and `column_values` raise a UserError for a column the table does not have. Other database
errors (a broken `where_sql`, a cancelled query) are passed on as they are, with two exceptions that
keep one odd column from costing a table its profile: `grain` then answers "Could not work out what
one row is." and a column whose bars cannot be counted gets "hist": []. Memory stays flat on wide
tables: only number columns are held in full (for exact quartiles); text lengths, days and key
combinations are counted per value or per hash. The details of each answer are in the docstrings.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from fractions import Fraction
from itertools import combinations, count
from math import prod
from typing import Any, Iterator, NamedTuple

import duckdb

from app.config import limits
from app.sqlutil import HIDDEN, WS, blank_sql, cell, family, lit, missing_column, qi

TOP_VALUES = limits.PROFILE_TOP  # most frequent values kept per column (AUGER_PROFILE_TOP)
NUMBER_BINS = limits.PROFILE_BINS  # most bars in the histogram of a number column (AUGER_PROFILE_BINS)
DATE_BUCKETS = limits.PROFILE_DATE_BUCKETS  # most bars in the histogram of a date column (AUGER_PROFILE_DATE_BUCKETS)
QUANTILES = (0.01, 0.25, 0.5, 0.75, 0.99)  # read per number column; the outer two set the histogram's range
ID_MIN_ROWS = 20  # all-different values make an id only in tables with more rows than this
MEASURE_MIN_DISTINCT = 20  # a number with more different values than this is a measure
DIMENSION_MAX_TEXT = 200  # a text column with at most this many different values can be a dimension
DIMENSION_MAX_INT = 20  # a whole-number column with at most this many different values is a dimension
KEY_CANDIDATES = 6  # columns tried, alone and in every combination, as what identifies a row
KEY_MAX_PARTS = 3  # largest combination tried
KEY_WIDER = 12  # columns looked at when those give nothing
KEY_EXTRA = 24  # most further combinations tried among them, the tightest fits first
ALMOST_ONE_IN = {1: 20, 2: 100, 3: 100}  # by key size: "almost" allows one extra row in this many
ZERO_BAND_ONE_IN = 20  # zero gets its own range once at least one row in this many is zero
WIDTH_MIN, WIDTH_MAX = 4, 60  # characters; limits of the grid's column width hint
VALUE_LIST_MAX = limits.VALUES_MAX  # most values one value list returns, whatever is asked for (AUGER_VALUES_MAX)
BINS_MAX = limits.PROFILE_BINS_MAX  # most ranges `bins` cuts a column into (AUGER_PROFILE_BINS_MAX)
PASS_COLUMNS = limits.PROFILE_COLUMNS  # columns read per query: preparing a query grows with its width (AUGER_PROFILE_COLUMNS)

_NUMBERS = ("int", "decimal")
_DATES = ("date", "datetime")
_STAMP = {"date": "%Y-%m-%d", "datetime": "%Y-%m-%d %H:%M:%S"}
_FIRST_DAY = -719162  # 0001-01-01 counted in days from 1970-01-01; earlier dates get no histogram
_NAME = r'[A-Za-z_][A-Za-z0-9_$]*|"(?:[^"]|"")*"'
_TABLE_REF = re.compile(rf"(?:{_NAME})(?:\.(?:{_NAME}))*")
_WS_CODES = ", ".join(str(ord(char)) for char in WS[1:-1])  # WS is a quoted SQL literal; these are its characters
_ID_WORDS = frozenset("id key code sku zip postal phone tracking number no num".split())
_QUANTITY_WORDS = frozenset(
    "qty quantity units amount cost price weight volume days hours total count revenue sales capacity rate pct "
    "percent percentage".split()
)


# ---------------------------------------------------------------- SQL pieces


def _visible(columns: list[dict]) -> list[dict]:
    """The columns to look at as {"name", "type", "family"}; the hidden row id and order are left out."""
    return [
        {"name": column["name"], "type": column["type"], "family": family(column["type"])}
        for column in columns
        if column["name"] not in HIDDEN
    ]


def _rows_sql(table: str, where_sql: str | None = None) -> str:
    """FROM <the rows a profile reads>: the table, or its rows that pass `where_sql`.

    The condition is applied in a query of its own, where it can only see the table: next to the
    names a profile query gives its own columns, the database would let a condition that names no
    column of the table use one of those instead, and filter by the very value being counted.
    """
    if _TABLE_REF.fullmatch(table):
        source = ".".join(part if part.startswith('"') else qi(part) for part in re.findall(_NAME, table))
    else:
        source = qi(table)
    return f"FROM (SELECT * FROM {source} WHERE (\n{where_sql}\n))" if where_sql else f"FROM {source}"


def _value_sql(column: dict) -> str:
    """The column with every blank turned into NULL, so that aggregates leave blanks out by themselves."""
    ref, fam = qi(column["name"]), column["family"]
    if fam == "text":
        # blank text is empty or starts with white space, so only those few values pay for the full test
        return (
            f"CASE WHEN unicode({ref}) NOT IN (-1, {_WS_CODES}) THEN {ref} "
            f"WHEN {blank_sql(ref, 'text')} THEN NULL ELSE {ref} END"
        )
    if fam in _DATES or column["type"].upper() in ("DOUBLE", "FLOAT"):
        return f"CASE WHEN isfinite({ref}) THEN {ref} END"
    if fam == "other":
        return f"CAST({ref} AS VARCHAR)"
    return ref


def _column(cur: duckdb.DuckDBPyConnection, table: str, name: str) -> dict:
    """{"name", "type", "family"} of one column of the table (read from the catalog, no scan)."""
    try:
        kind = cur.execute(f"DESCRIBE SELECT {qi(name)} {_rows_sql(table)}").fetchone()[1]
    except duckdb.BinderException:
        raise missing_column(name) from None
    return {"name": name, "type": kind, "family": family(kind)}


def _typed(text: str, fam: str) -> Any:
    """A value that came back as text, in the JSON shape of its family (SPEC 1.5)."""
    if fam == "int":
        return cell(int(text))
    if fam == "decimal":
        return cell(float(text))
    if fam == "bool":
        return text == "true"
    return text[:19] if fam == "datetime" else text


def _most_frequent(limit: int) -> str:
    """Aggregate over (v, n) pairs: the `limit` most frequent values, ties in value order, as text."""
    return f"CAST(min(struct_pack(m := -n, v := v), {limit}) AS STRUCT(m BIGINT, v VARCHAR)[])"


def _value_list(found: list[dict] | None, fam: str) -> list[dict]:
    return [{"value": _typed(item["v"], fam), "n": -item["m"]} for item in found or []]


# ---------------------------------------------------------------- clean numbers and calendar days


def _exact(number: Any) -> Fraction:
    """A number from the database as an exact fraction; a decimal counts as the digits it prints with
    (0.3, not the binary value just below it), which is also how SQL compares it with a written edge."""
    return Fraction(repr(number)) if isinstance(number, float) else Fraction(number)


def _magnitude(x: Fraction) -> int:
    """The power of ten at or just below x (x > 0): 3 for 4,200, -2 for 0.05."""
    exponent = len(str(x.numerator)) - len(str(x.denominator))
    return exponent - 1 if Fraction(10) ** exponent > x else exponent


def _clean_steps(at_least: Fraction, whole: bool) -> Iterator[Fraction]:
    """1, 2, 2.5 and 5 times a power of ten, rising from the first one that reaches `at_least`."""
    start = _magnitude(at_least)
    for exponent in count(max(start, 0) if whole else start):
        for lead in (Fraction(1), Fraction(2), Fraction(5, 2), Fraction(5)):
            step = lead * Fraction(10) ** exponent
            if step >= at_least and (step.denominator == 1 or not whole):
                yield step


def _usual_range(lo: Any, hi: Any, p1: Any, p99: Any) -> tuple[Any, Any]:
    """Where the regular bars go: from the lowest to the highest value, except on a side whose tail runs
    further out than the middle 98% of rows is wide. Those far rows share one bar at that end."""
    spread = p99 - p1
    if spread <= 0:
        return lo, hi
    return (lo if p1 - lo <= spread else p1), (hi if hi - p99 <= spread else p99)


def _number_edges(lo: Fraction, hi: Fraction, p1: Fraction, p99: Fraction, whole: bool) -> list[Fraction]:
    """Edges of at most NUMBER_BINS bars [edge, next edge) that hold every value from lo to hi."""
    low, high = _usual_range(lo, hi, p1, p99)
    room = NUMBER_BINS - (low > lo) - (high < hi)
    for step in _clean_steps((high - low) / room or abs(low) / 10 or Fraction(1), whole):
        first = low // step * step
        bars = (high - first) // step + 1
        if bars <= room:
            break
    edges = [first + k * step for k in range(bars + 1)]
    if lo < edges[0]:  # one wider bar for the far low values, down to a round number
        wide = max(step, Fraction(10) ** _magnitude(edges[0] - lo))
        edges.insert(0, lo // wide * wide)
    if hi >= edges[-1]:  # and one for the far high values
        wide = max(step, Fraction(10) ** _magnitude(hi - edges[-1])) if hi > edges[-1] else step
        edges.append((hi // wide + 1) * wide)
    return edges


def _day_number(year: int, month: int, day: int = 1) -> int:
    """Days from 1970-01-01 to a calendar date (any year from 1 on)."""
    year -= month <= 2
    era, year_of_era = divmod(year, 400)
    day_of_year = (153 * (month + (-3 if month > 2 else 9)) + 2) // 5 + day - 1
    return era * 146097 + year_of_era * 365 + year_of_era // 4 - year_of_era // 100 + day_of_year - 719468


def _calendar(day: int) -> tuple[int, int, int]:
    """(year, month, day of month) of a day counted from 1970-01-01."""
    era, day_of_era = divmod(day + 719468, 146097)
    year_of_era = (day_of_era - day_of_era // 1460 + day_of_era // 36524 - day_of_era // 146096) // 365
    day_of_year = day_of_era - (365 * year_of_era + year_of_era // 4 - year_of_era // 100)
    shifted = (5 * day_of_year + 2) // 153
    month = shifted + 3 if shifted < 10 else shifted - 9
    return era * 400 + year_of_era + (month <= 2), month, day_of_year - (153 * shifted + 2) // 5 + 1


def _iso(day: int) -> str:
    return "{:04d}-{:02d}-{:02d}".format(*_calendar(day))


def _month_spans() -> Iterator[int]:
    """Bucket lengths in months: month, quarter, year, then 2, 5, 10, 20, 50 ... years."""
    yield from (1, 3)
    for exponent in count():
        yield from (12 * lead * 10**exponent for lead in (1, 2, 5))


def _date_edges(lo: int, hi: int, p1: int, p99: int) -> list[int]:
    """Edges (as day numbers) of at most DATE_BUCKETS day, week (from Monday), month or longer buckets."""
    low, high = _usual_range(lo, hi, p1, p99)
    room = DATE_BUCKETS - (low > lo) - (high < hi)
    monday = low - (low + 3) % 7
    if high - low < room:
        edges = list(range(low, high + 2))
    elif (high - monday) // 7 < room:
        edges = list(range(monday, high + 8, 7))
    else:
        (year, month, _), (last_year, last_month, _) = _calendar(low), _calendar(high)
        start, end = year * 12 + month - 1, last_year * 12 + last_month - 1
        span = next(span for span in _month_spans() if (end - start // span * span) // span < room)
        firsts = range(start // span * span, end + span + 1, span)  # one past the last bucket closes it
        edges = [_day_number(index // 12, index % 12 + 1) for index in firsts]
    if lo < edges[0]:
        edges.insert(0, lo)
    if hi >= edges[-1]:
        edges.append(hi + 1)
    return edges


def _falling_steps(exponent: int, whole: bool) -> Iterator[Fraction]:
    """10^exponent, then 5, 1, 0.5, 0.1 ... times the lower powers of ten (never below 1 for whole numbers)."""
    while exponent >= 0 or not whole:
        yield Fraction(10) ** exponent
        exponent -= 1
        if exponent >= 0 or not whole:
            yield 5 * Fraction(10) ** exponent


def _roundest(low: Fraction, high: Fraction, near: Fraction, whole: bool) -> Fraction:
    """The roundest number above `low` and at most `high`; among equally round ones the closest to `near`.

    Zero first; then 1, 2, 2.5 or 5 times a power of ten; then the coarsest multiple of 1 or 5 times a
    power of ten that falls inside.
    """
    if low < 0 <= high:
        return Fraction(0)
    sign = -1 if high < 0 else 1
    small, large = sorted((abs(low), abs(high)))
    top = _magnitude(large)

    def pick(sizes: list[Fraction]) -> Fraction | None:
        inside = [sign * size for size in sizes if low < sign * size <= high and (size.denominator == 1 or not whole)]
        return min(inside, key=lambda number: (abs(number - near), number)) if inside else None

    decades = range(_magnitude(small) if small else top - 1, top + 1)
    best = pick([lead * Fraction(10) ** e for e in decades for lead in (1, 2, Fraction(5, 2), 5)])
    steps = _falling_steps(top + 1, whole)
    while best is None:
        step = next(steps)
        first = -(-small // step)
        best = pick([k * step for k in range(first, large // step + 1)])
    return best


# ---------------------------------------------------------------- profile


def _summary_parts(index: int, column: dict) -> dict[str, str]:
    """The aggregates of the first pass for one column (named c<index> in the source), by result name."""
    c, fam = f"c{index}", column["family"]
    parts = {"filled": f"count({c})"}
    if fam in _NUMBERS:
        kind = column["type"].upper()
        # sums of these types can overflow, so their average and quantiles are worked out as decimals
        number = f"CAST({c} AS DOUBLE)" if kind in ("HUGEINT", "UHUGEINT") or kind.startswith("DECIMAL") else c
        parts |= {
            "lo": f"min({c})",
            "hi": f"max({c})",
            "mean": f"avg({number})",
            "q": f"quantile_cont({number}, {list(QUANTILES)})",
            "zeros": f"count_if({c} = 0)",
            "negatives": f"count_if({c} < 0)",
        }
    elif fam in _DATES:
        parts |= {
            "lo": f"strftime(min({c}), '{_STAMP[fam]}')",
            "hi": f"strftime(max({c}), '{_STAMP[fam]}')",
            "days": f"histogram(date_diff('day', DATE '1970-01-01', CAST({c} AS DATE)))",
        }
    elif fam != "bool":
        parts["lengths"] = f"histogram(length({c}))"
    return parts


def _share_point(rows_by_value: dict[int, int], percent: int) -> int:
    """The value that `percent` of the counted rows do not exceed (rows are counted per value)."""
    wanted, reached = percent * sum(rows_by_value.values()), 0
    for value in sorted(rows_by_value):
        reached += rows_by_value[value]
        if 100 * reached >= wanted:
            break
    return value


def _summaries(
    cur: duckdb.DuckDBPyConnection, table: str, where_sql: str | None, columns: list[dict]
) -> tuple[int, list[dict]]:
    """First pass, one wide aggregate (per PASS_COLUMNS columns): the row count and each column's raw numbers."""
    rows, raws = 0, []
    for start in range(0, max(len(columns), 1), PASS_COLUMNS):
        some = columns[start : start + PASS_COLUMNS]
        parts = [_summary_parts(index, column) for index, column in enumerate(some)]
        aggregates = ["count(*)", *(sql for part in parts for sql in part.values())]
        cells = ", ".join(f"{_value_sql(column)} AS c{index}" for index, column in enumerate(some)) or "1"
        source = f"(SELECT {cells} {_rows_sql(table, where_sql)})"
        values = iter(cur.execute(f"SELECT {', '.join(aggregates)} FROM {source}").fetchone())
        rows = next(values)
        raws += [{name: next(values) for name in part} for part in parts]
    return rows, raws


def _edges(column: dict, raw: dict) -> list:
    """The edges of the column's histogram bars, lowest first and JSON-ready; [] when it gets none."""
    fam = column["family"]
    if not raw["filled"]:
        return []
    if fam in _DATES:
        days = raw["days"]
        if min(days) < _FIRST_DAY:
            return []
        return [_iso(day) for day in _date_edges(min(days), max(days), _share_point(days, 1), _share_point(days, 99))]
    if fam not in _NUMBERS:
        return []
    try:
        exact = _number_edges(*map(_exact, (raw["lo"], raw["hi"], raw["q"][0], raw["q"][-1])), fam == "int")
        edges = [int(edge) if fam == "int" else float(edge) for edge in exact]
    except (OverflowError, ValueError):  # too large to write down as edges
        return []
    return edges if all(a < b for a, b in zip(edges, edges[1:])) else []  # edges too close to tell apart


def _values_sql(index: int, column: dict, edges: list, value_rows: str) -> str:
    """One branch of the second pass: the column's value counts boiled down to one row."""
    cast = "CAST({} AS DATE)" if column["family"] in _DATES else "{}"
    # an exact decimal is compared as a plain one: its widest values do not fit beside an edge with more decimals
    value = "CAST(v AS DOUBLE)" if column["type"].upper().startswith("DECIMAL") else "v"
    below = [f"coalesce(sum(if({value} < {cast.format(lit(edge))}, n, 0)), 0)" for edge in edges[1:-1]]
    rows_below = f"[{', '.join(below)}]" if below else "NULL"
    return (
        f"SELECT {index} AS i, count(*) AS d, {_most_frequent(TOP_VALUES)} AS top, CAST({rows_below} AS BIGINT[]) AS b "
        f"FROM (SELECT {value_rows} GROUP BY ALL) WHERE v IS NOT NULL"
    )


def _value_counts(
    cur: duckdb.DuckDBPyConnection, table: str, where_sql: str | None, columns: list[dict], edges: list[list]
) -> list[tuple]:
    """Second pass, one UNION ALL: per column (different values, most frequent values, rows below each inner edge)."""
    values = [_value_sql(column) for column in columns]
    if where_sql:  # the rows that pass are worked out once and every branch reads them from there
        cells = ", ".join(f"{value} AS c{index}" for index, value in enumerate(values))
        start = f"WITH src AS MATERIALIZED (SELECT {cells} {_rows_sql(table, where_sql)}) "
        value_rows = [f"c{index} AS v, count(*) AS n FROM src" for index in range(len(columns))]
    else:  # each branch reads its own column straight off the table, which is faster
        start = ""
        value_rows = [f"{value} AS v, count(*) AS n {_rows_sql(table)}" for value in values]
    branches = [_values_sql(index, column, edges[index], value_rows[index]) for index, column in enumerate(columns)]
    by_index = {index: rest for index, *rest in cur.execute(start + " UNION ALL ".join(branches)).fetchall()}
    return [by_index[index] for index in range(len(columns))]


def _value_counts_or_fewer_bars(
    cur: duckdb.DuckDBPyConnection, table: str, where_sql: str | None, columns: list[dict], edges: list[list]
) -> tuple[list[tuple], list[list]]:
    """The second pass (per PASS_COLUMNS columns) and the edges it could count. When a query fails,
    its columns are read one by one and a column whose bars cannot be counted goes without them, so
    that one odd column does not cost the whole table its profile."""
    counted, kept = [], []
    for start in range(0, len(columns), PASS_COLUMNS):
        some, bars = columns[start : start + PASS_COLUMNS], edges[start : start + PASS_COLUMNS]
        try:
            counted += _value_counts(cur, table, where_sql, some, bars)
        except duckdb.InterruptException:
            raise
        except duckdb.Error:
            if not any(bars):
                raise
            for index, column in enumerate(some):
                try:
                    counted += _value_counts(cur, table, where_sql, [column], [bars[index]])
                except duckdb.InterruptException:
                    raise
                except duckdb.Error:
                    counted += _value_counts(cur, table, where_sql, [column], [[]])
                    bars[index] = []
        kept += bars
    return counted, kept


def _bars(edges: list, below: list[int] | None, filled: int) -> list[dict]:
    """Histogram bars [lo, hi) from the edges and the number of rows below each inner edge."""
    upto = [0, *(below or []), filled]
    return [{"lo": cell(lo), "hi": cell(hi), "n": b - a} for lo, hi, a, b in zip(edges, edges[1:], upto, upto[1:])]


def _width(column: dict, raw: dict) -> int:
    """How many characters a usual value of the column takes on screen."""
    fam = column["family"]
    if fam == "bool":
        return 5
    if fam in _DATES:
        return 10 if fam == "date" else 19
    if not raw["filled"]:
        return 0
    if fam not in _NUMBERS:
        return _share_point(raw["lengths"], 95)
    digits = len(str(int(max(abs(raw["lo"]), abs(raw["hi"])))))
    return digits + (digits - 1) // 3 + (raw["lo"] < 0) + (3 if fam == "decimal" else 0)


def _words(name: str) -> list[str]:
    """The word parts of a name in lower case: order_id, OrderID and "Order Id" all give order, id."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name)
    return [word.lower() for word in re.findall(r"[^\W\d_]+", spaced)]


def _name_kind(name: str) -> str | None:
    """"id" or "quantity" when the name says so; with both kinds of word in a name the last one decides."""
    words = _words(name)
    kind = "id" if "#" in name else None
    for position, word in enumerate(words):
        if word in _ID_WORDS:
            counting = words[position + 1 : position + 2] == ["of"]  # "no of pallets" is a quantity
            kind = "quantity" if counting else "id"
        elif word in _QUANTITY_WORDS or (word.endswith("s") and word[:-1] in _QUANTITY_WORDS):
            kind = "quantity"
    return kind


def _ends_as_id(name: str) -> bool:
    """True for store_no, "Zip Code", customer_key or "Order #": the name closes on an identifier word."""
    words = _words(name)
    return name.rstrip().endswith("#") or (bool(words) and words[-1] in _ID_WORDS)


def _role(column: dict, rows: int) -> str:
    """What Explore uses a profiled column for: time, id, measure, dimension or text."""
    fam, distinct, filled = column["family"], column["distinct"], rows - column["blank"]
    if fam in _DATES:
        return "time"
    if fam == "bool":
        return "dimension"
    if fam == "other":
        return "text"
    kind = _name_kind(column["name"])
    if kind == "id" and distinct * 2 > filled:
        return "id"
    if column["unique"] and rows > ID_MIN_ROWS and fam != "decimal" and kind != "quantity":
        return "id"
    amount = fam in _NUMBERS and not _ends_as_id(column["name"])  # a zip or a store number is never added up
    if amount and (fam == "decimal" or distinct > MEASURE_MIN_DISTINCT or kind == "quantity"):
        return "measure"
    few = fam == "int" and distinct <= DIMENSION_MAX_INT
    if few or (distinct <= DIMENSION_MAX_TEXT and distinct * 2 < rows):
        return "dimension"
    return "text"


def profile_table(
    cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict], where_sql: str | None = None
) -> dict:
    """The profile of SPEC 5 for the rows of `table` that pass `where_sql` (all rows when it is None).

    `columns` are the visible columns as {"name", "type"}; `where_sql` is a compiled boolean
    expression over them. Returns {"rows": int, "columns": [one dict per column, in order]}. Every
    column has name, type, family, role, blank, distinct, unique, top, hist and width:

    - blank: blank rows; distinct: different non-blank values; unique: every non-blank value differs.
    - top: up to 8 {"value", "n"}, most frequent first, ties in value order.
    - hist: bars {"lo", "hi", "n"} holding the rows with lo <= value < hi; they add up to the
      non-blank rows. Numbers get at most 12 bars with clean edges, dates at most 24 day, week
      (Monday), month or longer (quarter, year, 2, 5, 10 ... years) buckets with edges as
      "YYYY-MM-DD"; other columns get []. Values far outside the usual range share one wider bar at
      that end. Numbers too large to write down and dates before the year 1 get [].
    - width: characters a usual value takes on screen (see `widths`).
    - numbers also: min, max, mean, median, p25, p75, zeros, negatives.
    - dates also: min, max (as text) and span_days.
    - text also: min_len, max_len.

    Values are JSON-ready (SPEC 1.5). All numbers of a column without values are None. In a filtered
    profile the role is judged on the filtered rows; `roles` gives the answer for the whole table.
    """
    columns = _visible(columns)
    rows, raws = _summaries(cur, table, where_sql, columns)
    edges = [_edges(column, raw) for column, raw in zip(columns, raws)]
    counted, edges = _value_counts_or_fewer_bars(cur, table, where_sql, columns, edges)
    profiled = []
    for column, raw, bar_edges, (distinct, top, below) in zip(columns, raws, edges, counted):
        fam, filled = column["family"], raw["filled"]
        out = {**column, "role": None, "blank": rows - filled, "distinct": distinct}
        out["unique"] = filled > 0 and distinct == filled
        if fam in _NUMBERS:
            p1, p25, median, p75, p99 = raw["q"] or [None] * len(QUANTILES)
            out |= {"min": cell(raw["lo"]), "max": cell(raw["hi"]), "mean": cell(raw["mean"])}
            out |= {"median": cell(median), "p25": cell(p25), "p75": cell(p75)}
            out |= {"zeros": raw["zeros"] or 0, "negatives": raw["negatives"] or 0}
        elif fam in _DATES:
            days = raw["days"]
            out |= {"min": raw["lo"], "max": raw["hi"], "span_days": max(days) - min(days) if days else None}
        elif fam != "bool":
            lengths = raw["lengths"]
            out |= {"min_len": min(lengths) if lengths else None, "max_len": max(lengths) if lengths else None}
        out |= {"top": _value_list(top, fam), "hist": _bars(bar_edges, below, filled), "width": _width(column, raw)}
        out["role"] = _role(out, rows)
        profiled.append(out)
    return {"rows": rows, "columns": profiled}


def _whole_profile(cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict], profile: dict | None) -> dict:
    """The caller's unfiltered profile when it covers exactly these columns, a fresh one otherwise."""
    names = [column["name"] for column in columns]
    if profile is not None and [column["name"] for column in profile["columns"]] == names:
        return profile
    return profile_table(cur, table, columns)


def roles(cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict], profile: dict | None = None) -> dict:
    """{column name: "time" | "id" | "measure" | "dimension" | "text"} for the whole table.

    `profile` is the unfiltered `profile_table` result when the caller already has it; one that
    does not cover exactly these columns is ignored and the table is read again.
    """
    profile = _whole_profile(cur, table, _visible(columns), profile)
    return {column["name"]: column["role"] for column in profile["columns"]}


def widths(profile: dict) -> dict[str, int]:
    """{column name: characters} - a column width hint for the grid.

    Wide enough for the column's name and for a usual value: the 95th percentile of the length of
    text, the widest formatted number, 10 for a date, 19 for a date and time; kept within 4 to 60.
    """
    return {
        column["name"]: min(WIDTH_MAX, max(WIDTH_MIN, len(column["name"]), column["width"]))
        for column in profile["columns"]
    }


# ---------------------------------------------------------------- what one row is


class _KeyPart(NamedTuple):
    """A column that may be part of what identifies a row."""

    name: str
    position: int  # among the table's columns
    sql: str  # its value with blanks as one value
    values: int  # different values, blank counted as one
    measure: bool


def _key_parts(columns: list[dict], profile: dict) -> list[_KeyPart]:
    """The columns that can be part of a key, the most promising first: ids, then dates, dimensions and
    text, whole-number measures last; within each, well-filled columns with many different values first.
    Decimals are never part of a key, and neither is a column that holds one value only."""
    stats = {column["name"]: column for column in profile["columns"]}
    ranked = []
    for position, column in enumerate(columns):
        found = stats[column["name"]]
        values = found["distinct"] + (found["blank"] > 0)
        if column["family"] in ("decimal", "other") or (values < 2 and profile["rows"] > 1):
            continue
        measure = found["role"] == "measure"
        group = 2 if measure else 0 if found["role"] == "id" else 1
        rank = (group, found["blank"] * 20 > profile["rows"], -values, position)
        ranked.append((rank, _KeyPart(column["name"], position, _value_sql(column), values, measure)))
    return [part for _, part in sorted(ranked)]


def _reach(key: tuple[_KeyPart, ...]) -> int:
    """How many rows the key could tell apart at most: the product of its columns' different values."""
    return prod(part.values for part in key)


def _exact_copies(cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict]) -> int:
    """Rows that repeat another row in every column.

    Rows are first told apart by a hash of their values; only the rows whose hash repeats are
    compared in full, so the count is exact and a table without copies costs one small group-by.
    """
    cells = ", ".join(qi(column["name"]) for column in columns)
    rows = _rows_sql(table)
    found = cur.execute(
        f"SELECT count(*) - count(DISTINCT row({cells})) {rows} "
        f"WHERE hash({cells}) IN (SELECT hash({cells}) {rows} GROUP BY 1 HAVING count(*) > 1)"
    ).fetchone()
    return int(found[0])


def _combination_counts(cur: duckdb.DuckDBPyConnection, table: str, keys: list[tuple[_KeyPart, ...]]) -> list[int]:
    """Different value combinations of each key (blank is a value like any other).

    Each key gets its own small group-by over the hashes of its combinations, which keeps the memory
    flat however many keys are counted. Two combinations with one hash would make a count one too
    low, never too high, and `_repeated_keys` then still gives the exact answer.
    """
    branches = [
        f"SELECT {index} AS i, count(*) AS n FROM "
        f"(SELECT hash({', '.join(part.sql for part in key)}) {_rows_sql(table)} GROUP BY 1)"
        for index, key in enumerate(keys)
    ]
    found = dict(cur.execute(" UNION ALL ".join(branches)).fetchall())
    return [found[index] for index in range(len(keys))]


def _repeated_keys(
    cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict], key: tuple[_KeyPart, ...], copies: int
) -> int:
    """Values (or combinations) of the key that sit on more than one row; a row and its exact copies
    count as one row."""
    names = ", ".join(f"k{index}" for index in range(len(key)))
    cells = ", ".join(f"{part.sql} AS k{index}" for index, part in enumerate(key))
    several = "count(*) > 1"
    if copies:  # rows that are the same in every column share a hash
        cells += f", hash({', '.join(qi(column['name']) for column in columns)}) AS h"
        several = "min(h) <> max(h)"
    keyed = f"(SELECT {cells} {_rows_sql(table)})"
    found = cur.execute(
        f"SELECT count(*) FROM (SELECT {names} FROM {keyed} GROUP BY {names} HAVING {several})"
    ).fetchone()
    return int(found[0])


def _plural(number: int, one: str, many: str) -> str:
    return f"{number:,} {one if number == 1 else many}"


def _grain(key: tuple[_KeyPart, ...] | None, repeats: int, copies: int) -> dict:
    """The answer of `grain`, with its sentence."""
    copied = _plural(copies, "exact copy", "exact copies")
    if key is None:
        names = None
        sentence = f"Nothing identifies a row; {copied}." if copies else "Nothing identifies a row."
    else:
        names = [part.name for part in sorted(key, key=lambda part: part.position)]
        subject = " + ".join(names)
        if repeats:
            single = len(names) == 1
            what = ("value repeats", "values repeat") if single else ("combination repeats", "combinations repeat")
            sentence = f"{subject} almost identifies a row: {_plural(repeats, *what)}"
            if copies:
                sentence += f", plus {copied}"
            sentence += "."
        elif copies:
            sentence = f"{subject} almost identifies a row: {copied}."
        else:
            sentence = f"One row = one {subject}."
    return {"keys": names, "sentence": sentence, "repeats": repeats, "exact_copies": copies}


def _find_key(cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict], profile: dict) -> dict:
    """The answer of `grain` for a table with rows and columns."""
    rows = profile["rows"]
    every = _key_parts(columns, profile)
    parts = every[:KEY_CANDIDATES]
    plain = [part for part in parts if not part.measure]
    unique = next((part for part in every if part.values == rows and not part.measure), None)
    if unique:  # every row differs in this column, so no row can be a copy of another
        return _grain((unique,), 0, 0)
    copies = _exact_copies(cur, table, columns)
    different = rows - copies

    for with_measures in (False, True):
        for size in range(1, KEY_MAX_PARTS + 1):
            slack = 0 if with_measures else max(1, different // ALMOST_ONE_IN[size])
            measures = range(1, size) if with_measures else range(1)  # in a key: some but never all, or none
            keys = [
                key
                for key in combinations(every if size == 1 else parts, size)  # single columns cost nothing to judge
                if sum(part.measure for part in key) in measures and _reach(key) >= different - slack
            ]
            if not keys:
                continue
            found = [key[0].values for key in keys] if size == 1 else _combination_counts(cur, table, keys)
            exact = [key for key, values in zip(keys, found) if values == different]
            if exact:  # of several, the one that fits the table most tightly
                return _grain(min(exact, key=_reach), 0, copies)
            values, _, near = max((values, -index, key) for index, (key, values) in enumerate(zip(keys, found)))
            if different - values <= slack:
                return _grain(near, _repeated_keys(cur, table, columns, near, copies), copies)

    wider = [part for part in every if not part.measure][:KEY_WIDER]
    untried = [
        key
        for size in range(2, KEY_MAX_PARTS + 1)
        for key in combinations(wider, size)
        if not set(key) <= set(plain) and _reach(key) >= different
    ]
    keys = sorted(untried, key=lambda key: (_reach(key), len(key)))[:KEY_EXTRA]
    if keys:
        found = _combination_counts(cur, table, keys)
        exact = next((key for key, values in zip(keys, found) if values == different), None)
        if exact:
            return _grain(exact, 0, copies)
    return _grain(None, 0, copies)


def grain(cur: duckdb.DuckDBPyConnection, table: str, columns: list[dict], profile: dict | None = None) -> dict:
    """What one row of the table is: the column, pair or trio whose values identify a row.

    Returns {"keys": [column names in table order] or None, "sentence", "repeats", "exact_copies"}.
    `exact_copies` is the number of rows that repeat another row in every column. The key is judged
    with those copies set aside, and `repeats` is the number of its values (or combinations) that
    still sit on more than one row. Sentences:

    - "One row = one order_id." / "One row = one store + date."
    - "order_id almost identifies a row: 18 values repeat." (at most one extra row in 20 for a
      single column, one in 100 for a combination; with exact copies in the table the sentence
      goes on ", plus 36 exact copies.")
    - "order_id almost identifies a row: 36 exact copies."
    - "Nothing identifies a row; 36 exact copies." / "Nothing identifies a row." (no column and no
      pair or trio of the likeliest columns is different on every row)
    - "The table has no rows." / "The table has no columns." / "Could not work out what one row is."
      (the database could not run the search; a cancelled query is passed on instead)

    Every column is judged alone. Pairs and trios are built from the six likeliest columns: ids
    first, then well-filled dates, dimensions and text with many different values. When those give
    nothing, the 24 tightest-fitting pairs and trios of the twelve likeliest columns are tried as
    well. Of several keys of one size the one that fits the table most tightly is named (order_id +
    line_no rather than order_id + product). A single column that almost identifies a row is
    reported before any pair is tried, because adding a second column to it would make an exact but
    meaningless key. Whole-number measures only complete an exact key when nothing else does and
    never make one alone; decimals are never part of a key. `profile` is the unfiltered
    `profile_table` result when the caller has it (one of other columns is ignored).
    """
    columns = _visible(columns)
    profile = _whole_profile(cur, table, columns, profile)
    if not profile["rows"] or not columns:
        nothing = "The table has no rows." if columns else "The table has no columns."
        return {"keys": None, "sentence": nothing, "repeats": 0, "exact_copies": 0}
    try:
        return _find_key(cur, table, columns, profile)
    except duckdb.InterruptException:
        raise
    except duckdb.Error:  # the table's profile is worth more than this one answer
        return {"keys": None, "sentence": "Could not work out what one row is.", "repeats": 0, "exact_copies": 0}


# ---------------------------------------------------------------- one column: ranges and values


def _cut_edges(grid: list[Fraction], ranges: int, whole: bool) -> set[Fraction]:
    """One clean edge per cut between `ranges` ranges of equal row counts.

    `grid` holds the lowest value, the value at every quarter of a range, and the highest value. An
    edge may sit anywhere within a quarter of a range of its cut. Where one heavily repeated value
    covers a cut, the edge goes to the nearer end of that value's rows instead. Every edge is placed
    above a value the range before it is known to hold, so no range is left empty.
    """
    edges, reached = set(), grid[0]
    for cut in range(4, 4 * ranges, 4):
        low, near, high = grid[cut - 1], grid[cut], grid[cut + 1]
        if low == high:
            first, last = bisect_left(grid, near), bisect_right(grid, near) - 1
            if cut - first <= last - cut:
                low = grid[first - 1] if first else near
            else:
                high = grid[last + 1] if last < 4 * ranges else near
        low = max(low, reached)
        if low < high:
            edges.add(_roundest(low, high, near, whole))
            reached = high
    return edges


def bins(cur: duckdb.DuckDBPyConnection, table: str, col: str, n: int = 5) -> list:
    """Clean, strictly rising edges that cut a number column into about `n` ranges of equal row counts.

    For `Dim.bins`: edges [e0, ..., ek] mean the ranges "< e0", "e0 to e1", ..., ">= ek", and every
    one of them holds rows. Each edge is the roundest number that still leaves its share of the rows
    below it, give or take a quarter of a range: 1, 2, 2.5 or 5 times a power of ten where one fits,
    else the coarsest multiple of 1 or 5 times a power of ten. Whole-number columns get whole edges.
    A value that repeats so often that it covers a cut gets an edge where its rows end, so heavily
    repeated values give fewer ranges. `n` is taken between 2 and 50.

    When at least one row in 20 is zero, zero gets a range of its own and the other ranges share the
    remaining rows. Blanks are left to the caller (a blank is its own segment). Returns [] for a
    column that is not a number, has no values, or holds one value only.
    """
    column, ranges = _column(cur, table, col), min(max(int(n), 2), BINS_MAX)
    if column["family"] not in _NUMBERS:
        return []
    whole = column["family"] == "int"
    at = f"[{', '.join(lit(quarter / (4 * ranges)) for quarter in range(1, 4 * ranges))}]"
    rows, zeros, least_above_zero, lo, hi, marks, lo_apart, hi_apart, marks_apart = cur.execute(
        f"SELECT count(*), count_if(v = 0), min(v) FILTER (WHERE v > 0), min(v), max(v), quantile_disc(v, {at}), "
        f"min(w), max(w), quantile_disc(w, {at}) "
        f"FROM (SELECT v, CASE WHEN v <> 0 THEN v END AS w FROM (SELECT {_value_sql(column)} AS v {_rows_sql(table)}))"
    ).fetchone()
    if lo is None or lo == hi:
        return []
    own_zero = zeros * ZERO_BAND_ONE_IN >= rows
    grid = [lo_apart, *marks_apart, hi_apart] if own_zero else [lo, *marks, hi]
    edges = _cut_edges([_exact(mark) for mark in grid], ranges, whole)
    if own_zero:
        if lo < 0:
            edges.add(Fraction(0))
        if least_above_zero is not None:
            first = _exact(least_above_zero)
            edges.add(_roundest(Fraction(0), first, first, whole))
    try:
        return sorted(int(edge) if whole else float(edge) for edge in edges)
    except OverflowError:  # too large to write down as edges
        return []


def column_values(
    cur: duckdb.DuckDBPyConnection,
    table: str,
    col: str,
    where_sql: str | None = None,
    search: str | None = None,
    limit: int = 200,
) -> dict:
    """The value list of one column: {"values": [{"value", "n"}], "distinct": int, "blank": int}.

    `values` holds the `limit` (at most 10,000) most frequent non-blank values, most frequent first,
    ties in value order. With `search` only values containing that text (ignoring case) are listed; `distinct`
    counts every value that is listed or would be with a higher limit. `blank` is the number of
    blank rows, whatever the search. Rows are those passing `where_sql`.
    """
    column = _column(cur, table, col)
    listed = "v IS NOT NULL"
    if search:
        listed += f" AND contains(lower(CAST(v AS VARCHAR)), lower({lit(search)}))"
    limit = min(int(limit), VALUE_LIST_MAX)
    top = f"(SELECT {_most_frequent(limit)} FROM counted WHERE {listed})" if limit >= 1 else "NULL"
    blank, distinct, found = cur.execute(
        f"WITH counted AS MATERIALIZED (SELECT {_value_sql(column)} AS v, count(*) AS n "
        f"{_rows_sql(table, where_sql)} GROUP BY ALL) "
        f"SELECT (SELECT coalesce(sum(n), 0) FROM counted WHERE v IS NULL), "
        f"(SELECT count(*) FROM counted WHERE {listed}), {top}"
    ).fetchone()
    return {"values": _value_list(found, column["family"]), "distinct": distinct, "blank": int(blank)}
