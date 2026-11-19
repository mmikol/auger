"""Small plain-Python helpers that generated pandas calls where pandas has no one-line form of what
DuckDB does (SPEC 33). The source of each function is copied, word for word, into the code that
calls it (`app/codegen_formula.py` collects them with `source`), so each one may use only `pd`,
`np`, `pa` and what it imports itself, and the helpers it names.

Every helper takes columns (pandas Series with Arrow types) and plain values, and gives a Series
on the same index. A helper whose answer has no fixed type gives Python objects; the code that
calls it then sets the type the engine gives (`.astype(...)`).

    each_row(function, *values, strict=True)   a Python function worked out row by row
    as_text(values)                            values written as DuckDB writes them as text
    text_of(value)                             one value so
    cast_as(values, kind, strict=True)         CAST / TRY_CAST(values AS kind) as DuckDB reads it
    round_half_away(values, digits=0)          round() as DuckDB rounds
    int_divide(a, b) / remainder(a, b)         // and % of whole numbers: cut towards zero; by zero is blank
    divide(a, b)                               / : by zero is blank
    same(a, b)                                 IS NOT DISTINCT FROM
    days_after(dates, days)                    a date plus a whole number of days
    months_after(moments, months)              a date-time plus whole months, the day kept inside the month
    date_diff(part, start, end)                date_diff: the number of boundaries of `part` crossed
    date_part(part, values)                    date_part / extract
    date_trunc(part, values)                   date_trunc
    time_bucket(width, values)                 time_bucket with DuckDB's origins
    over(function, *args, by, order, ...)      a function over the rows of a group (OVER)
    each_item / keep_items / fold_items        list_transform / list_filter / list_reduce: the lambda's
                                               body worked out on every item at once
    PYTHON_REGEX                               (none: DuckDB patterns are written as Python patterns
                                               by the translator)
"""

from __future__ import annotations

import inspect

import numpy as np
import pandas as pd
import pyarrow as pa

__all__ = [
    "each_row", "as_text", "text_of", "cast_as", "round_half_away", "int_divide", "remainder", "divide", "same",
    "days_after", "months_after", "date_diff", "date_part", "date_trunc", "time_bucket", "over", "levenshtein",
    "jaro_winkler", "list_item", "substring", "split_part", "json_text", "fold", "each_item", "keep_items", "fold_items",
]  # fmt: skip


def each_row(function, *values, strict=True):
    """`function` worked out on the values of each row; a value that is not a column is the same
    on every row. With `strict`, a row with a blank among its values gives a blank."""
    index = next(value.index for value in values if isinstance(value, pd.Series))
    columns = [value.tolist() if isinstance(value, pd.Series) else [value] * len(index) for value in values]
    found = []
    for row in zip(*columns):
        row = [None if item is pd.NA else item for item in row]
        found.append(None if strict and any(item is None for item in row) else function(*row))
    return pd.Series(found, index=index, dtype=object)


def text_of(value):
    """One value as DuckDB writes it as text: 2.0 as 2.0, true, 2026-03-15 14:30:00.5, [1, NULL]."""
    import datetime
    import decimal
    import math

    if value is None or value is pd.NA:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
        return repr(value)
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (pd.Timestamp, datetime.datetime)):
        text = value.strftime("%Y-%m-%d %H:%M:%S")
        micro = value.microsecond
        return text + ("." + f"{micro:06d}".rstrip("0") if micro else "")
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray)):
        return "".join(chr(byte) if 32 <= byte < 127 and byte != 92 else f"\\x{byte:02X}" for byte in value)
    if isinstance(value, dict):
        return "{" + ", ".join(f"'{key}': {'NULL' if item is None else text_of(item)}" for key, item in value.items()) + "}"
    if isinstance(value, (list, tuple, np.ndarray)):
        if len(value) and all(isinstance(item, tuple) and len(item) == 2 for item in value):
            return "{" + ", ".join(f"{text_of(key)}={'NULL' if item is None else text_of(item)}" for key, item in value) + "}"
        return "[" + ", ".join("NULL" if item is None else text_of(item) for item in value) + "]"
    return str(value)


def as_text(values):
    """Values as DuckDB writes them as text (CAST(x AS VARCHAR))."""
    kind = values.dtype.pyarrow_dtype if isinstance(values.dtype, pd.ArrowDtype) else None
    if kind is not None and (pa.types.is_string(kind) or pa.types.is_large_string(kind)):
        return values
    if kind is not None and (pa.types.is_integer(kind) or pa.types.is_date(kind)):
        return values.astype(pd.ArrowDtype(pa.string()))
    return values.map(text_of, na_action="ignore").astype(pd.ArrowDtype(pa.string()))


def _whole(text, strict):
    """A text read as a whole number the way DuckDB casts it: spaces around, + or -, 0x / 0b / 0o,
    _ between digits, a fraction rounded half away from zero, an exponent."""
    import decimal
    import re

    raw = text.strip()
    try:
        if re.fullmatch(r"[+-]?0[xX][0-9a-fA-F_]+|[+-]?0[bB][01_]+|[+-]?0[oO][0-7_]+", raw):
            return int(raw.replace("_", ""), 0)
        if re.fullmatch(r"[+-]?(\d(_?\d)*)?(\.\d*)?([eE][+-]?\d+)?", raw) and re.search(r"\d", raw):
            number = decimal.Decimal(raw.replace("_", ""))
            return int(number.to_integral_value(rounding=decimal.ROUND_HALF_UP))
    except (ValueError, decimal.InvalidOperation):
        pass
    if strict:
        raise ValueError(f"Could not convert string '{text}' to a whole number")
    return None


_WIDTH = {"TINYINT": 8, "SMALLINT": 16, "INTEGER": 32, "BIGINT": 64, "HUGEINT": 128,
          "UTINYINT": -8, "USMALLINT": -16, "UINTEGER": -32, "UBIGINT": -64, "UHUGEINT": -128}  # fmt: skip
_TRUE, _FALSE = ("true", "t", "yes", "y", "1", "on"), ("false", "f", "no", "n", "0", "off")


def cast_as(values, kind, strict=True):
    """CAST(values AS kind) - or TRY_CAST with strict=False, where what cannot be read is blank -
    the way DuckDB reads one type as another. `kind` is DuckDB's name of the type."""
    import datetime
    import decimal
    import math
    import re
    import uuid

    kind = kind.upper()
    source = values.dtype.pyarrow_dtype if isinstance(values.dtype, pd.ArrowDtype) else None

    def fail(value, what):
        if strict:
            raise ValueError(f"Could not convert {value!r} to {what}")
        return None

    def whole(value):
        bits = _WIDTH.get(kind, 64)
        if isinstance(value, str):
            number = _whole(value, strict)
        elif isinstance(value, bool):
            number = int(value)
        elif isinstance(value, float):
            if math.isnan(value) or math.isinf(value):
                return fail(value, kind)
            number = round(value)  # DuckDB rounds a double to the nearest even whole number on a tie
        elif isinstance(value, decimal.Decimal):
            number = int(value.to_integral_value(rounding=decimal.ROUND_HALF_UP))
        elif isinstance(value, int):
            number = value
        else:
            return fail(value, kind)
        if number is None:
            return None
        low, high = (-(2 ** (bits - 1)), 2 ** (bits - 1) - 1) if bits > 0 else (0, 2 ** -bits - 1)
        return number if low <= number <= high else fail(value, kind)

    def real(value):
        if isinstance(value, str):
            raw = value.strip().replace("_", "")
            try:
                return float(raw)
            except ValueError:
                return fail(value, kind)
        if isinstance(value, (int, float, decimal.Decimal)):
            return float(value)
        return fail(value, kind)

    def fixed(value):
        found = re.fullmatch(r"DECIMAL\((\d+),\s*(\d+)\)", kind)
        width, scale = (int(found[1]), int(found[2])) if found else (18, 3)
        try:
            number = decimal.Decimal(value.strip() if isinstance(value, str) else repr(value) if isinstance(value, float) else value)
        except (decimal.InvalidOperation, TypeError, ValueError):
            return fail(value, kind)
        if not number.is_finite():
            return fail(value, kind)
        number = number.quantize(decimal.Decimal(1).scaleb(-scale), rounding=decimal.ROUND_HALF_UP)
        return number if len(number.as_tuple().digits) <= width or number == 0 else fail(value, kind)

    def truth(value):
        if isinstance(value, str):
            word = value.strip().lower()
            return True if word in _TRUE else False if word in _FALSE else fail(value, kind)
        if isinstance(value, (int, float, decimal.Decimal)):
            return value != 0
        return fail(value, kind)

    def day(value):
        if isinstance(value, pd.Timestamp):
            return value.date()
        if isinstance(value, datetime.datetime):
            return value.date()
        if isinstance(value, datetime.date):
            return value
        if isinstance(value, str):
            found = re.fullmatch(r"\s*(\d{1,4})-(\d{1,2})-(\d{1,2})(?:[ T].*)?\s*", value)
            if found:
                try:
                    return datetime.date(int(found[1]), int(found[2]), int(found[3]))
                except ValueError:
                    pass
        return fail(value, kind)

    def moment(value):
        if isinstance(value, pd.Timestamp):
            return value
        if isinstance(value, datetime.datetime):
            return pd.Timestamp(value)
        if isinstance(value, datetime.date):
            return pd.Timestamp(value)
        if isinstance(value, str):
            found = re.fullmatch(
                r"\s*(\d{1,4})-(\d{1,2})-(\d{1,2})(?:[ T](\d{1,2}):(\d{2})(?::(\d{2})(?:\.(\d{1,9}))?)?)?\s*(Z|[+-]\d{2}(?::?\d{2})?)?\s*",
                value,
            )
            if found:
                try:
                    stamp = pd.Timestamp(
                        int(found[1]), int(found[2]), int(found[3]), int(found[4] or 0), int(found[5] or 0), int(found[6] or 0),
                        int((found[7] or "0").ljust(6, "0")[:6]),
                    )  # fmt: skip
                except ValueError:
                    return fail(value, kind)
                zone = found[8]
                if zone and zone != "Z":
                    sign = -1 if zone[0] == "-" else 1
                    digits = zone[1:].replace(":", "")
                    stamp -= sign * pd.Timedelta(hours=int(digits[:2]), minutes=int(digits[2:4] or 0))
                return stamp
        return fail(value, kind)

    def ident(value):
        try:
            return str(uuid.UUID(value.strip())) if isinstance(value, str) else fail(value, kind)
        except ValueError:
            return fail(value, kind)

    if kind == "VARCHAR":
        return as_text(values)
    if kind in _WIDTH:
        if source is not None and (pa.types.is_integer(source) or pa.types.is_boolean(source)):
            return values.map(whole, na_action="ignore")
        function = whole
    elif kind in ("DOUBLE", "FLOAT", "REAL"):
        function = real
    elif kind.startswith("DECIMAL"):
        function = fixed
    elif kind == "BOOLEAN":
        function = truth
    elif kind == "DATE":
        function = day
    elif kind.startswith("TIMESTAMP"):
        function = moment
    elif kind == "UUID":
        function = ident
    else:
        raise TypeError(f"No reading of values as {kind}")
    return values.map(function, na_action="ignore")


def round_half_away(values, digits=0):
    """round(x, digits) as DuckDB rounds: half away from zero, on the value as it is held."""
    import pyarrow.compute as pc

    kind = values.dtype.pyarrow_dtype
    if pa.types.is_integer(kind):
        return values if digits >= 0 else pd.Series(pc.round(values.array._pa_array, digits, round_mode="half_towards_infinity"), index=values.index, dtype=values.dtype)
    if pa.types.is_decimal(kind):
        done = pc.round(values.array._pa_array, digits, round_mode="half_towards_infinity")
        return pd.Series(done, index=values.index, dtype=pd.ArrowDtype(done.type))
    scale = 10.0**digits
    done = pc.divide(pc.round(pc.multiply(values.array._pa_array, scale), 0, round_mode="half_towards_infinity"), scale)
    return pd.Series(done, index=values.index, dtype=pd.ArrowDtype(done.type))


def divide(a, b):
    """a / b, blank where b is zero (DuckDB divides by zero to blank)."""
    if isinstance(b, pd.Series):
        b = b.mask(b == 0)
    elif b == 0:
        b = pd.NA
    return a / b


def int_divide(a, b):
    """a // b of whole numbers as DuckDB does it: the fraction cut off towards zero; by zero is blank."""
    if isinstance(b, pd.Series):
        b = b.mask(b == 0)
    elif b == 0:
        b = pd.NA
    whole = abs(a) // abs(b)
    negative = (a < 0) != (b < 0)
    return whole.mask(negative.fillna(False), -whole) if isinstance(whole, pd.Series) else (-whole if negative else whole)


def remainder(a, b):
    """a % b as DuckDB does it: the sign of a; by zero is blank."""
    if isinstance(b, pd.Series):
        b = b.mask(b == 0)
    elif b == 0:
        b = pd.NA
    return a - b * int_divide(a, b) if _whole_numbers(a, b) else np.fmod(a, b)


def _whole_numbers(*values):
    for value in values:
        if isinstance(value, pd.Series):
            if not (isinstance(value.dtype, pd.ArrowDtype) and pa.types.is_integer(value.dtype.pyarrow_dtype)):
                return False
        elif not isinstance(value, int) and value is not pd.NA:
            return False
    return True


def same(a, b):
    """a IS NOT DISTINCT FROM b: equal, or both blank."""
    equal = a == b
    both = (a.isna() if isinstance(a, pd.Series) else a is None) & (b.isna() if isinstance(b, pd.Series) else b is None)
    return equal.fillna(False) | both if isinstance(equal, pd.Series) else equal


def days_after(dates, days):
    """A date plus a whole number of days (DATE + INTEGER)."""
    moved = dates.astype("timestamp[s][pyarrow]") + pd.to_timedelta(days, unit="D") if isinstance(days, pd.Series) else dates.astype("timestamp[s][pyarrow]") + pd.Timedelta(days=days)
    return moved.astype("date32[pyarrow]")


def months_after(moments, months):
    """A date-time plus whole months; a day past the end of the new month becomes its last day."""
    import pyarrow.compute as pc

    stamps = moments.astype("timestamp[us][pyarrow]")
    years = pc.year(stamps.array._pa_array).to_numpy(zero_copy_only=False)
    count = pc.month(stamps.array._pa_array).to_numpy(zero_copy_only=False) - 1 + months
    shown = stamps.tolist()
    found = []
    for stamp, year, month in zip(shown, years, count):
        if stamp is pd.NA or stamp is None:
            found.append(None)
            continue
        year, month = int(year) + int(month) // 12, int(month) % 12 + 1
        last = (pd.Timestamp(year=year, month=month, day=1) + pd.offsets.MonthEnd(0)).day
        found.append(stamp.replace(year=year, month=month, day=min(stamp.day, last)))
    return pd.Series(found, index=moments.index, dtype="timestamp[us][pyarrow]")


def date_trunc(part, values):
    """date_trunc(part, x): the start of the period; a date gives a date-time, as in DuckDB."""
    import pyarrow.compute as pc

    stamps = values.astype("timestamp[us][pyarrow]").array._pa_array
    units = {"millennium": (1000, "year"), "century": (100, "year"), "decade": (10, "year"), "year": (1, "year"),
             "quarter": (1, "quarter"), "month": (1, "month"), "week": (1, "week"), "day": (1, "day"), "hour": (1, "hour"),
             "minute": (1, "minute"), "second": (1, "second"), "millisecond": (1, "millisecond"), "microsecond": (1, "microsecond")}  # fmt: skip
    multiple, unit = units[part.lower().rstrip("s") if part.lower() not in units else part.lower()]
    done = pc.floor_temporal(stamps, multiple=multiple, unit=unit, week_starts_monday=True)
    return pd.Series(done, index=values.index, dtype="timestamp[us][pyarrow]")


def time_bucket(width, values):
    """time_bucket(width, x): the start of the bucket; months count from 2000-01-01, shorter widths
    from Monday 2000-01-03, as DuckDB counts them."""
    stamps = values.astype("timestamp[us][pyarrow]")
    if isinstance(width, pd.DateOffset):
        months = width.kwds.get("months", 0) + 12 * width.kwds.get("years", 0)
        since = (stamps.dt.year - 2000) * 12 + stamps.dt.month - 1
        start = since // months * months
        found = [None if count is pd.NA else pd.Timestamp(2000 + int(count) // 12, int(count) % 12 + 1, 1) for count in start.tolist()]
        return pd.Series(found, index=values.index, dtype="timestamp[us][pyarrow]")
    origin = pd.Timestamp("2000-01-03")
    return origin + ((stamps - origin) // width).astype("int64[pyarrow]") * width


def date_part(part, values):
    """date_part(part, x) / extract: a number of the date or date-time; a blank stays blank."""
    part = part.lower()
    moments = values.astype("timestamp[us][pyarrow]")
    when = moments.dt
    simple = {"year": when.year, "month": when.month, "day": when.day, "hour": when.hour, "minute": when.minute,
              "dayofyear": when.day_of_year, "doy": when.day_of_year, "quarter": when.quarter, "second": when.second}  # fmt: skip
    if part in simple:
        found = simple[part]
    elif part in ("dow", "dayofweek"):
        found = (when.day_of_week + 1).replace(7, 0)
    elif part == "isodow":
        found = when.day_of_week + 1
    elif part in ("week", "weekofyear", "weeks"):
        found = when.isocalendar().week.astype("int64[pyarrow]")
    elif part == "epoch":
        found = (moments - pd.Timestamp("1970-01-01")).dt.total_seconds()
    elif part in ("millisecond", "milliseconds"):
        found = when.second * 1000 + when.microsecond // 1000
    elif part in ("microsecond", "microseconds"):
        found = when.second * 1_000_000 + when.microsecond
    elif part == "decade":
        found = when.year // 10
    elif part == "century":
        found = (when.year - 1) // 100 + 1
    elif part == "yearweek":
        iso = when.isocalendar()
        found = (iso.year * 100 + iso.week).astype("int64[pyarrow]")
    elif part == "isoyear":
        found = when.isocalendar().year.astype("int64[pyarrow]")
    else:
        raise ValueError(f"No date part {part}")
    return found.mask(values.isna())


def date_diff(part, start, end):
    """date_diff(part, start, end): how many boundaries of `part` lie between the two (whole
    months for a month, whole days for a week, as DuckDB counts them)."""
    part = part.lower().rstrip("s") if part.lower() not in ("dow",) else part.lower()
    a, b = start.astype("timestamp[us][pyarrow]"), end.astype("timestamp[us][pyarrow]")
    if part in ("year", "quarter", "month", "decade", "century", "millennium"):
        months = (b.dt.year - a.dt.year) * 12 + (b.dt.month - a.dt.month)
        if part == "month":
            return months
        if part == "quarter":
            return (b.dt.year * 4 + (b.dt.month - 1) // 3) - (a.dt.year * 4 + (a.dt.month - 1) // 3)
        years = b.dt.year - a.dt.year
        if part == "year":
            return years
        size = {"decade": 10, "century": 100, "millennium": 1000}[part]
        return b.dt.year // size - a.dt.year // size
    unit = {"week": "D", "day": "D", "hour": "h", "minute": "min", "second": "s", "millisecond": "ms", "microsecond": "us"}[part]
    count = (b.dt.floor(unit) - a.dt.floor(unit)) // pd.Timedelta(1, unit=unit)
    return int_divide(count, 7) if part == "week" else count


def substring(text, start, length=None):
    """substr(text, start, length) with DuckDB's counting: from 1; 0 and less count from before the
    first character; a negative start counts from the end."""
    if text is None or start is None:
        return None
    size = len(text)
    if start > 0:
        first = start - 1
    elif start == 0:
        first, length = 0, (None if length is None else length - 1)
    else:
        first = size + start
    if length is None:
        return text[max(first, 0) :]
    end = first + length
    if length < 0:
        first, end = end, first
    return text[max(first, 0) : max(end, 0)]


def split_part(text, separator, index):
    """split_part(text, separator, index): the index-th piece, from 1 (negative: from the end); '' past the end."""
    pieces = list(text) if separator == "" else text.split(separator)
    if index > 0 and index <= len(pieces):
        return pieces[index - 1]
    if index < 0 and -index <= len(pieces):
        return pieces[index]
    return ""


def list_item(items, index):
    """items[index] counted from 1 (negative: from the end); blank past either end."""
    if index > 0 and index <= len(items):
        return items[index - 1]
    if index < 0 and -index <= len(items):
        return items[index]
    return None


def levenshtein(a, b):
    """The number of one-byte edits that make one text the other (DuckDB counts the bytes of UTF-8)."""
    a, b = a.encode("utf-8"), b.encode("utf-8")
    before = list(range(len(b) + 1))
    for row, one in enumerate(a, start=1):
        now = [row]
        for column, two in enumerate(b, start=1):
            now.append(min(before[column] + 1, now[column - 1] + 1, before[column - 1] + (one != two)))
        before = now
    return before[-1]


def jaro_winkler(a, b):
    """How alike two texts are, from 0 to 1 (Jaro-Winkler, a common start of up to 4 characters
    weighing 0.1 each), as DuckDB works it out: on the bytes of UTF-8."""
    a, b = a.encode("utf-8"), b.encode("utf-8")
    if not a or not b:
        return 0.0
    reach = max(max(len(a), len(b)) // 2 - 1, 0)
    taken_a, taken_b = [False] * len(a), [False] * len(b)
    matches = 0
    for i, char in enumerate(a):
        for j in range(max(0, i - reach), min(len(b), i + reach + 1)):
            if not taken_b[j] and b[j] == char:
                taken_a[i] = taken_b[j] = True
                matches += 1
                break
    if not matches:
        return 0.0
    first = [char for char, taken in zip(a, taken_a) if taken]
    second = [char for char, taken in zip(b, taken_b) if taken]
    swaps = sum(x != y for x, y in zip(first, second)) / 2
    jaro = (matches / len(a) + matches / len(b) + (matches - swaps) / matches) / 3
    prefix = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        prefix += 1
    return jaro + prefix * 0.1 * (1 - jaro) if jaro > 0.7 else jaro


def json_text(document, path):
    """json_extract_string(document, path) for a path like $.a.b or $.a[1]: a text as it is, any
    other value as JSON."""
    import json
    import re

    found = json.loads(document)
    for key, place in re.findall(r"\.([^.\[]+)|\[(-?\d+)\]", path[1:] if path.startswith("$") else path):
        if key:
            found = found.get(key) if isinstance(found, dict) else None
        else:
            found = found[int(place)] if isinstance(found, list) and -len(found) <= int(place) < len(found) else None
        if found is None:
            return None
    return found if isinstance(found, str) else json.dumps(found, separators=(",", ":"), ensure_ascii=False)


def fold(function, rows, extra=None):
    """One aggregate over a list of rows (each a tuple of the function's arguments), as DuckDB
    works it out; blanks are left out, and no value at all gives a blank (a count gives 0)."""
    import math
    import statistics

    if function == "count_star":
        return len(rows)
    values = [row[0] for row in rows if row and row[0] is not None]
    pairs = [row for row in rows if len(row) > 1 and row[0] is not None and row[1] is not None]
    if function == "count":
        return len(values)
    if function in ("list", "array_agg"):
        return [row[0] for row in rows]
    if function in ("first", "first_value", "any_value"):
        return rows[0][0] if rows else None
    if function in ("last", "last_value"):
        return rows[-1][0] if rows else None
    if function in ("arg_max", "arg_min", "argmax", "argmin", "max_by", "min_by"):
        if not pairs:
            return None
        pick = max if function in ("arg_max", "argmax", "max_by") else min
        return pick(pairs, key=lambda row: row[1])[0]
    if function in ("covar_pop", "covar_samp", "regr_slope", "corr"):
        size = len(pairs)
        if size == 0 or (function == "covar_samp" and size < 2):
            return None
        ys, xs = [float(row[0]) for row in pairs], [float(row[1]) for row in pairs]
        mean_y, mean_x = sum(ys) / size, sum(xs) / size
        both = sum((y - mean_y) * (x - mean_x) for y, x in zip(ys, xs))
        if function == "covar_pop":
            return both / size
        if function == "covar_samp":
            return both / (size - 1)
        spread_x = sum((x - mean_x) ** 2 for x in xs)
        if function == "regr_slope":
            return both / spread_x if spread_x else float("nan")
        spread_y = sum((y - mean_y) ** 2 for y in ys)
        return both / math.sqrt(spread_x * spread_y) if spread_x and spread_y else float("nan")
    if not values:
        return None
    if function == "sum":
        return sum(values)
    if function in ("avg", "mean"):
        return sum(float(value) for value in values) / len(values)
    if function == "min":
        return min(values)
    if function == "max":
        return max(values)
    if function == "product":
        found = 1
        for value in values:
            found *= value
        return found
    if function in ("median", "quantile_cont", "quantile"):
        share = 0.5 if function == "median" else extra
        ordered = sorted(float(value) for value in values)
        place = share * (len(ordered) - 1)
        low = math.floor(place)
        high = min(low + 1, len(ordered) - 1)
        return ordered[low] + (ordered[high] - ordered[low]) * (place - low)
    if function == "quantile_disc":
        ordered = sorted(values)
        return ordered[max(math.ceil(extra * len(ordered)) - 1, 0)]
    if function in ("stddev_samp", "stddev", "var_samp", "variance"):
        if len(values) < 2:
            return None
        spread = statistics.variance([float(value) for value in values])
        return math.sqrt(spread) if function.startswith("stddev") else spread
    if function in ("stddev_pop", "var_pop"):
        spread = statistics.pvariance([float(value) for value in values])
        return math.sqrt(spread) if function == "stddev_pop" else spread
    if function == "mode":
        counts = {}
        for value in values:
            counts[value] = counts.get(value, 0) + 1
        top = max(counts.values())
        return next(value for value in values if counts[value] == top)
    if function in ("string_agg", "group_concat"):
        return (", " if extra is None else extra).join(str(value) for value in values)
    if function == "count_distinct":
        return len(set(values))
    if function == "bool_and":
        return all(values)
    if function == "bool_or":
        return any(values)
    raise ValueError(f"No aggregate {function}")


def over(function, *args, by=(), order=(), descending=(), nulls_first=(), frame=None, index=None, extra=None, distinct=False):
    """function(args) OVER (PARTITION BY by ORDER BY order frame), worked out the way DuckDB does
    it. `frame` is None for DuckDB's own frame (the whole group, or with an order the rows up to
    the last one level with this row) or (start, end) counted in rows from this one (None: the end
    of the group). `extra`: the offset and default of lag / lead, the share of a quantile, the
    number of buckets of ntile, the separator of string_agg."""
    index = index if index is not None else next(arg.index for arg in (*args, *by, *order) if isinstance(arg, pd.Series))
    size = len(index)
    table = pd.DataFrame(index=index)
    parts = [part if isinstance(part, pd.Series) else pd.Series([part] * size, index=index) for part in by]
    table["group"] = pd.concat(parts, axis=1, ignore_index=True).groupby(list(range(len(parts))), dropna=False, sort=False).ngroup() if parts else 0
    keys, ups = ["group"], [True]
    for number, (key, down, first) in enumerate(zip(order, descending or [False] * len(order), nulls_first or [False] * len(order))):
        key = key if isinstance(key, pd.Series) else pd.Series([key] * size, index=index)
        table[f"n{number}"] = key.isna()
        table[f"o{number}"] = key
        keys += [f"n{number}", f"o{number}"]
        ups += [not first, not down]
    ranked = table.sort_values(keys, ascending=ups, kind="stable")
    where = ranked.index
    group = ranked["group"].to_numpy()
    level = ranked[keys].groupby(keys, dropna=False, sort=False).ngroup().to_numpy() if len(keys) > 1 else group
    starts, ends, levels_end, levels_start, places = [0] * size, [0] * size, [0] * size, [0] * size, [0] * size
    begin = 0
    for row in range(1, size + 1):
        if row == size or group[row] != group[begin]:
            for inside in range(begin, row):
                starts[inside], ends[inside], places[inside] = begin, row - 1, inside - begin
            begin = row
    begin = 0
    for row in range(1, size + 1):
        if row == size or level[row] != level[begin]:
            for inside in range(begin, row):
                levels_start[inside], levels_end[inside] = begin, row - 1
            begin = row
    values = [arg.reindex(where).tolist() if isinstance(arg, pd.Series) else [arg] * size for arg in args]
    values = [[None if item is pd.NA else item for item in column] for column in values]
    found = []
    for row in range(size):
        first, last, place = starts[row], ends[row], places[row]
        count = last - first + 1
        if function == "row_number":
            found.append(place + 1)
        elif function == "rank":
            found.append(levels_start[row] - first + 1)
        elif function == "dense_rank":
            found.append(len(set(level[first : row + 1])))
        elif function == "percent_rank":
            found.append((levels_start[row] - first) / (count - 1) if count > 1 else 0.0)
        elif function == "cume_dist":
            found.append((levels_end[row] - first + 1) / count)
        elif function == "ntile":
            buckets = int(extra)
            small, big = divmod(count, buckets)
            found.append(place // (small + 1) + 1 if place < big * (small + 1) else (place - big * (small + 1)) // max(small, 1) + big + 1)
        elif function in ("lag", "lead"):
            offset, default = extra if isinstance(extra, tuple) else (1 if extra is None else extra, None)
            other = row - offset if function == "lag" else row + offset
            found.append(values[0][other] if first <= other <= last else default)
        else:
            if frame is None:
                low, high = (first, levels_end[row]) if order else (first, last)
            else:
                low = first if frame[0] is None else max(first, row + frame[0])
                high = last if frame[1] is None else min(last, row + frame[1])
            rows = [tuple(column[at] for column in values) for at in range(low, high + 1)]
            if distinct:
                rows = list(dict.fromkeys(rows))
            name = "count_distinct" if distinct and function == "count" else function
            if name in ("nth_value",):
                nth = int(extra) - 1
                found.append(rows[nth][0] if 0 <= nth < len(rows) else None)
            else:
                found.append(fold("count_star" if name == "count" and not args else name, rows, extra))
    return pd.Series(found, index=where, dtype=object).reindex(index)


def source(names):
    """The text of these helpers and of the helpers they use, each once, in an order where nothing
    is used before it is written."""
    order: list[str] = []

    def add(name: str) -> None:
        if name in order:
            return
        import re

        text = _SOURCES[name]
        for other in _HELPER_NAMES:
            if other != name and re.search(rf"(?<![\w.]){other}\b", text.split('"""', 2)[-1]):
                add(other)
        order.append(name)

    for name in names:
        add(name)
    texts = []
    for name in order:
        text = _SOURCES[name].rstrip()
        if name == "cast_as":
            text = "\n".join([f"_WIDTH = {_WIDTH!r}", f"_TRUE, _FALSE = {_TRUE!r}, {_FALSE!r}", "", "", text])
        texts.append(text)
    return texts


_HELPER_NAMES = [*__all__, "_whole", "_whole_numbers"]


def each_item(items, change):
    """change(values) worked out on the items of every list at once: `values` holds every item,
    each on the index of its row. The lists keep their lengths; a blank list stays blank."""
    sizes = items.list.len().tolist()
    flat = items.list.flatten()
    done = change(flat)
    found = done.tolist() if isinstance(done, pd.Series) else [done] * len(flat)
    lists, at = [], 0
    for size in sizes:
        if size is pd.NA or size is None:
            lists.append(None)
            continue
        lists.append([None if item is pd.NA else item for item in found[at : at + size]])
        at += size
    return pd.Series(lists, index=items.index, dtype=object)


def keep_items(items, keep):
    """The items for which keep(values) is true, on every list at once (see each_item)."""
    sizes = items.list.len().tolist()
    flat = items.list.flatten()
    kept = keep(flat).tolist() if len(flat) else []
    values = flat.tolist()
    lists, at = [], 0
    for size in sizes:
        if size is pd.NA or size is None:
            lists.append(None)
            continue
        lists.append([None if value is pd.NA else value for value, yes in zip(values[at : at + size], kept[at : at + size]) if yes is True])
        at += size
    return pd.Series(lists, index=items.index, dtype=items.dtype)


def fold_items(items, combine):
    """list_reduce: combine(so_far, next_item) worked out item after item, on every list at once."""
    lists = [None if one is pd.NA else one for one in items.tolist()]
    kind = pd.ArrowDtype(items.dtype.pyarrow_dtype.value_type)

    def item(place):
        return pd.Series([None if one is None or place >= len(one) else one[place] for one in lists], index=items.index, dtype=kind)

    so_far = item(0)
    for place in range(1, max((len(one) for one in lists if one is not None), default=0)):
        more = pd.Series([one is not None and place < len(one) for one in lists], index=items.index)
        so_far = combine(so_far, item(place)).where(more, so_far)
    return so_far


_SOURCES = {name: inspect.getsource(globals()[name]) for name in _HELPER_NAMES}  # read once, as the module was loaded
