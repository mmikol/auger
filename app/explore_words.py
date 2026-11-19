"""Plain words for Explore: numbers as they read in a sentence, and the labels of conditions.

Everything here returns finished display text. The sentence builders in ``app/stats.py`` take
numbers that are already formatted; this module is where Explore formats them, so a rate, a gap
and a share look the same in every sentence, label and chart title.
"""

from __future__ import annotations

import math
from typing import Any

from app import dims
from app.errors import UserError
from app.filters import describe_filter
from app.sqlutil import is_iso_date, listing

NO_VALUE = "no value"
TINY = 1e-9  # a number smaller than this is rounding dust: it reads as zero, without a sign
_SINCE = {">=": "since {}", ">": "after {}", "<=": "up to {}", "<": "before {}"}


def _usable(x: Any) -> float | None:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    return float(x) if math.isfinite(x) else None


def _trim(text: str) -> str:
    """Drop the zeros a fixed number of decimals leaves behind: "12.50" -> "12.5", "3.00" -> "3"."""
    return text.rstrip("0").rstrip(".") if "." in text else text


def _small(size: float) -> str:
    """A positive number under 1 to two digits that count, in plain decimals: 0.0949 -> "0.095",
    0.00004 -> "0.00004" (never "4e-05")."""
    places = min(12, 1 - int(math.floor(math.log10(size))))
    return _trim(f"{size:.{places}f}")


def fmt_number(x: Any) -> str:
    """A plain number: 1234567.8 -> "1,234,568", 12.345 -> "12.35", 0.01234 -> "0.0123"."""
    value = _usable(x)
    if value is None:
        return NO_VALUE
    size = abs(value)
    if size < TINY:
        return "0"
    if size >= 1000 or value == int(value):
        return f"{value:,.0f}"
    if size >= 100:
        return _trim(f"{value:,.1f}")
    if size >= 1:
        return _trim(f"{value:.2f}")
    places = min(12, 2 - int(math.floor(math.log10(size))))
    return _trim(f"{value:.{places}f}")


def fmt_percent(x: Any) -> str:
    """A share between 0 and 1 as a percentage: 0.4723 -> "47.2%", 0.0004 -> "0.04%", 1 -> "100%".
    A value just short of 100% keeps the digits that say so: 0.9996 -> "99.96%"."""
    value = _usable(x)
    if value is None:
        return NO_VALUE
    size = abs(value) * 100.0
    if size < TINY:
        return "0%"
    if size < 0.095:
        text = _small(size)
    elif size >= 999.95:
        text = f"{size:,.0f}"
    else:
        text = f"{size:.1f}"
        if text == "100.0":
            off = abs(100.0 - size)
            text = "100" if off < TINY else _trim(f"{size:.{min(12, 1 - int(math.floor(math.log10(off))))}f}")
    return f"{'-' if value < 0 else ''}{text}%"


def fmt_value(x: Any, fmt: str) -> str:
    """A value of the measure in its own format ("percent", "currency" or "number")."""
    if fmt == "percent":
        return fmt_percent(x)
    value = _usable(x)
    if value is None:
        return NO_VALUE
    if fmt == "currency":
        size = abs(value)
        text = f"{size:,.2f}" if size < 1000 and size != int(size) else f"{size:,.0f}"
        return f"-${text}" if value < 0 and _nonzero(text) else f"${text}"
    return fmt_number(value)


def fmt_apart(a: Any, b: Any, fmt: str) -> tuple[str, str]:
    """Two values that are set side by side ("went {a} → {b}"), each in the measure's format. Two
    different values that would read the same get the digits that tell them apart: "2.004" and
    "2.001", never "2 → 2" next to a difference."""
    one, other = fmt_value(a, fmt), fmt_value(b, fmt)
    x, y = _usable(a), _usable(b)
    if one != other or x is None or y is None:
        return one, other
    scale = 100.0 if fmt == "percent" else 1.0
    apart = abs(x - y) * scale
    if apart < TINY:
        return one, other

    def told(value: float, places: int) -> str:
        text = f"{abs(value) * scale:,.{places}f}"
        sign = "-" if value < 0 and _nonzero(text) else ""
        return f"{sign}{text}%" if fmt == "percent" else f"{sign}${text}" if fmt == "currency" else f"{sign}{text}"

    places = min(12, max(1, -int(math.floor(math.log10(apart)))))  # the first decimal place the two differ in
    while told(x, places) == told(y, places) and places < 12:
        places += 1
    return told(x, places), told(y, places)


def _nonzero(text: str) -> bool:
    """A formatted number that did not round to zero (zero carries no sign)."""
    return any(digit in text for digit in "123456789")


def fmt_gap(x: Any, fmt: str) -> str:
    """A difference with its sign; differences of percentages are always points: "+41.1 points"."""
    value = _usable(x)
    if value is None:
        return NO_VALUE
    if fmt == "percent":
        points = abs(value) * 100.0
        text = "0.0" if points < TINY else f"{points:.1f}" if points >= 0.095 else _small(points)
        return f"{'-' if value < 0 and _nonzero(text) else '+'}{text} {'point' if text == '1.0' else 'points'}"
    text = fmt_value(abs(value), fmt)
    return f"{'-' if value < 0 and _nonzero(text) else '+'}{text}"


def fmt_share(x: Any) -> str:
    """A share of volume in a sentence: 0.3149 -> "31%", 0.042 -> "4.2%", 0.0003 -> "under 0.1%"."""
    value = _usable(x)
    if value is None:
        return NO_VALUE
    pct = value * 100.0
    if pct < TINY:
        return "0%"
    if pct < 0.05:
        return "under 0.1%"
    if pct >= 99.95:
        return "100%"
    if pct > 99:
        return "over 99%"
    return f"{pct:.0f}%" if pct >= 10 else f"{_trim(f'{pct:.1f}')}%"


def fmt_count(n: Any) -> str:
    """A whole count: 22159 -> "22,159"."""
    value = _usable(n)
    return "0" if value is None else f"{int(round(value)):,}"


def fmt_times(value: Any, rest: Any) -> str | None:
    """The multiple in "(7.7×, +41 points)", or None when a multiple says nothing (a zero or negative
    side, or a multiple that rounds to 1)."""
    top, bottom = _usable(value), _usable(rest)
    if top is None or bottom is None or top <= 0 or bottom <= 0:
        return None
    times = top / bottom
    if times >= 1000 or times < 0.05:
        return None
    text = f"{times:.0f}" if times >= 10 else _trim(f"{times:.1f}")
    return None if text == "1" else text


def plural(word: str, n: Any) -> str:
    """The noun that goes with a count: "row" for 1, "rows" otherwise."""
    value = _usable(n)
    return word if value is not None and round(value) == 1 else f"{word}s"


def period_label(grain: str, value: Any) -> str:
    """A period of the trend as it reads in a sentence: "Mar 9, 2026", "Mar 2026", "Q1 2026"."""
    return dims.dim_label({"col": "t", "grain": grain}, value)


def segment_label(dim: dict, key: Any) -> str:
    """The label of one segment of a dimension: "(blank)", "Kestrel Logistics", "5 to 10", "Yes"."""
    return dims.dim_label(dim, key)


def _values(cond: dict, values: list) -> str:
    return listing([dims.dim_label(cond, value) for value in values], 3)


def condition_label(cond: Any) -> str:
    """A drill condition as a short crumb: "Kestrel Logistics", "since Mar 9, 2026", "weight 5 to 10"."""
    if not isinstance(cond, dict) or not isinstance(cond.get("col"), str) or "op" not in cond:
        return describe_filter(cond)
    op, value, grain = cond.get("op"), cond.get("value"), cond.get("grain")
    blank = value is None or (isinstance(value, str) and not value.strip())
    try:
        title = dims.dim_title(cond)
        dated = bool(grain) or all(is_iso_date(item) for item in (value if isinstance(value, list) else [value]))
        if op == "is_blank" or (op == "=" and blank):
            return f"{title} is blank"
        if op == "=":
            label = dims.dim_label(cond, value)
            if grain == "week":
                return f"week of {label}"
            if cond.get("bins"):
                return f"{cond['col']} {label}"
            return f"{title} is {label}" if isinstance(value, (bool, int, float)) and not grain else label
        if op == "in" and isinstance(value, list) and value:
            return _values(cond, value)
        if op in ("not_in", "!=") and not blank:
            return f"not {_values(cond, value if isinstance(value, list) else [value])}"
        day = {**cond, "grain": grain or "day"}
        if op in _SINCE and dated and not blank:
            return _SINCE[op].format(dims.dim_label(day, value))
        if op == "between" and dated and isinstance(value, list) and len(value) == 2 and all(value):
            return f"{dims.dim_label(day, value[0])} to {dims.dim_label(day, value[1])}"
    except (UserError, TypeError, ValueError):
        pass  # a condition that cannot be labelled is still described in plain words below
    return describe_filter(cond)


def all_of(*filters: Any) -> Any:
    """The filters joined with "and" as one Filter; None when there is none."""
    parts = []
    for item in filters:
        if item is None:
            continue
        if isinstance(item, dict) and set(item) == {"all"}:
            parts.extend(part for part in item["all"] or [] if part is not None)
        else:
            parts.append(item)
    if not parts:
        return None
    return parts[0] if len(parts) == 1 else {"all": parts}
