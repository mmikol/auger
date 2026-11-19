"""The filter model of SPEC 2.1: compiled to a DuckDB boolean expression, and said in plain words.

Every compiled condition is two-valued, never NULL: a blank simply does not match a comparison.
That makes NOT, "is not" and "remove rows where ..." behave the way a spreadsheet user expects
(a blank status is not "Delivered").

A long "is one of" list (more than LONG_LIST values: the thousands of row ids behind a "Show rows")
is written as a look-up, `x IN (SELECT unnest([...]))`. The rows are the same; but inside the
coalesce that makes the condition two-valued, DuckDB compares every row with every value of a
plain list (3 s for 5,000 values on 2M rows), and finds it in the look-up at once (20 ms).

A comparison (= != > >= < <=) can be against another column of the row instead of a typed value:
{"col", "op", "value_col"}. The two must be of one kind (numbers, dates, or the same type); two blank
cells are the same, and a blank is neither more nor less than anything.

In words (`describe_filter`), the formal operators (= ≠ > ≥ < ≤, In, Not in, Contains, Regex, Is null, AND, OR,
NOT), as the Filter form and the preview's chips write them; a number too long to read is written the short
way (1e+308).
"""

from __future__ import annotations

import math
import re
from typing import Any

from app import dims
from app.errors import UserError
from app.sqlutil import (
    blank_sql,
    check_expression,
    check_regex,
    find_column,
    lit,
    missing_column,
    parse_cell,
    qi,
    read_moment,
    say,
    shorten,
)

COMPARE = ("=", "!=", ">", ">=", "<", "<=")
TEXT_OPS = {
    "contains": "contains",
    "not_contains": "contains",
    "starts_with": "starts_with",
    "ends_with": "ends_with",
}  # op -> DuckDB function, applied to lower-cased text
OPS = (*COMPARE, "between", "in", "not_in", *TEXT_OPS, "matches", "is_blank", "not_blank")
LONG_LIST = 20  # an "is one of" list with more values than this is looked up instead of compared value by value

_NEEDS = {
    "int": "a number",
    "decimal": "a number",
    "bool": "yes or no",
    "date": "a date such as 2026-03-15",
    "datetime": "a date and time such as 2026-03-15 14:30",
}
_WORDS = {  # the formal operators, as the Filter form and the preview's chips write them (SPEC 31)
    "=": "=",
    "!=": "≠",
    ">": ">",
    ">=": "≥",
    "<": "<",
    "<=": "≤",
    "in": "In",
    "not_in": "Not in",
    "contains": "Contains",
    "not_contains": "Not contains",
    "starts_with": "Starts with",
    "ends_with": "Ends with",
    "matches": "Regex",
}
SHOWN_VALUES = 5  # values of an In list written out; the rest are "+N"
_NAME = r'"(?:[^"]|"")+"|[A-Za-z_][A-Za-z0-9_]*'
_TWO_COLUMNS = re.compile(rf"\s*({_NAME})\s*(==|=|!=|<>|>=|<=|>|<)\s*({_NAME})\s*")
_CAN_BE_JUDGED = re.compile(r"\s*\(\s*(.+?)\s*\)\s+IS\s+NOT\s+NULL\s*", re.IGNORECASE | re.DOTALL)  # "(<condition>) IS NOT NULL"
_NOT_COLUMNS = frozenset("true false null current_date current_time current_timestamp localtime localtimestamp".split())
_LONGHAND = 1e15  # numbers from here up, and below a ten-thousandth, are written the short way (1e+308)


def compile_filter(model: Any, columns: list[dict], table: str | None = None) -> str | None:
    """SQL for a Filter over a relation with these columns; None when there is no filter.

    `table` is only used to name the table in the error for a column that no longer exists.
    """
    return None if model is None else _compile(model, columns, table)


def _compile(model: Any, columns: list[dict], table: str | None) -> str:
    if not isinstance(model, dict):
        raise UserError("That filter is not in a form Auger understands.")
    for key, joiner, nothing in (("all", " AND ", "TRUE"), ("any", " OR ", "FALSE")):
        if key in model:
            parts = [_compile(part, columns, table) for part in model[key] or [] if part is not None]
            return f"({joiner.join(parts)})" if parts else nothing
    if "not" in model:
        return f"(NOT {_compile(model['not'], columns, table)})"
    if "sql" in model:
        return f"coalesce({check_expression(model['sql'], 'condition')}, FALSE)"
    return _condition(model, columns, table)


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _literal(value: Any, fam: str, name: str) -> str:
    """The value as a SQL literal of the column's family; UserError when it cannot be one."""
    try:
        if isinstance(value, (dict, list)):
            raise ValueError(value)
        if fam == "text":
            if isinstance(value, bool):
                return lit("true" if value else "false")
            return lit(say(value) if isinstance(value, float) else str(value))
        if fam in ("int", "decimal"):
            if isinstance(value, bool):
                raise ValueError(value)
            if isinstance(value, (int, float)):
                if not math.isfinite(value):
                    raise ValueError(value)
                return lit(value)
            try:
                return lit(parse_cell(value, "int"))
            except UserError:
                return lit(parse_cell(value, "decimal"))
        if fam == "bool":
            return lit(value if isinstance(value, bool) else parse_cell(str(value), "bool"))
        stamp = read_moment(str(value))  # any year a date can hold: the data may hold 9999-12-31, and a bar may end in 2101
        if fam == "date" and stamp.endswith(" 00:00:00"):
            return f"DATE '{stamp[:10]}'"
        return f"TIMESTAMP '{stamp}'"
    except (UserError, ValueError, TypeError):
        raise UserError(f'The filter on "{name}" needs {_NEEDS.get(fam, "a value")}, but got {say(value)}.') from None


def _condition(cond: dict, columns: list[dict], table: str | None) -> str:
    name, op, value = cond.get("col"), cond.get("op"), cond.get("value")
    column = find_column(columns, name)
    if column is None:
        raise missing_column(name, table)
    if op not in OPS:
        raise UserError(f'"{op}" is not a comparison Auger knows.')
    if cond.get("grain") or cond.get("bins"):
        expr, fam = dims.dim_sql(cond, columns, table)
    else:
        expr, fam = qi(column["name"]), column["family"]
    if fam == "other":
        expr, fam = f"CAST({expr} AS VARCHAR)", "text"
    blank = blank_sql(expr, fam)

    if cond.get("value_col") is not None:
        return _against(cond, expr, fam, columns, table)
    if op in ("is_blank", "not_blank"):
        return blank if op == "is_blank" else f"(NOT {blank})"
    if op in ("=", "!="):
        same = blank if _is_blank(value) else f"({expr} IS NOT DISTINCT FROM {_literal(value, fam, name)})"
        return same if op == "=" else f"(NOT {same})"
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            raise UserError(f'The filter on "{name}" needs a list of values.')
        exact = [_literal(item, fam, name) for item in value if not _is_blank(item)]
        listed = ", ".join(exact)
        among = f"(SELECT unnest([{listed}]))" if len(exact) > LONG_LIST else f"({listed})"
        tests = [f"coalesce({expr} IN {among}, FALSE)"] if exact else []
        if len(exact) < len(value):
            tests.append(blank)
        inside = f"({' OR '.join(tests)})" if tests else "FALSE"
        return inside if op == "in" else f"(NOT {inside})"
    ordered = f"(CASE WHEN {blank} THEN NULL ELSE {expr} END)" if fam == "text" else expr  # blank text is no value
    if op == "between":
        if not isinstance(value, list) or len(value) != 2:
            raise UserError(f'The filter on "{name}" needs a lowest and a highest value.')
        bounds = [
            f"{ordered} {sign} {_literal(bound, fam, name)}"
            for sign, bound in zip((">=", "<="), value)
            if not _is_blank(bound)
        ]
        return f"coalesce({' AND '.join(bounds)}, FALSE)" if bounds else "TRUE"
    if op in TEXT_OPS or op == "matches":
        if isinstance(value, (bool, dict, list)) or _is_blank(value):
            raise UserError(f'The filter on "{name}" needs some text to look for.')
        text = expr if fam == "text" else f"CAST({expr} AS VARCHAR)"
        if op == "matches":
            return f"coalesce(regexp_matches({text}, {lit(check_regex(str(value)))}), FALSE)"
        found = f"coalesce({TEXT_OPS[op]}(lower({text}), {lit(str(value).lower())}), FALSE)"
        return f"(NOT {found})" if op == "not_contains" else found
    if _is_blank(value):
        raise UserError(f'The filter on "{name}" needs a value to compare with.')
    return f"coalesce({ordered} {op} {_literal(value, fam, name)}, FALSE)"


_ONE_KIND = (("int", "decimal"), ("date", "datetime"))


def _against(cond: dict, expr: str, fam: str, columns: list[dict], table: str | None) -> str:
    """A column compared with another column of the same row."""
    name, op = cond.get("col"), cond.get("op")
    other = find_column(columns, cond["value_col"])
    if other is None:
        raise missing_column(cond["value_col"], table)
    if op not in COMPARE:
        raise UserError(f'"{name}" can be compared with another column only by = ≠ > ≥ < ≤.')
    right, other_fam = qi(other["name"]), other["family"]
    if other_fam == "other":
        right, other_fam = f"CAST({right} AS VARCHAR)", "text"
    if fam != other_fam and not any(fam in kinds and other_fam in kinds for kinds in _ONE_KIND):
        raise UserError(
            f'"{name}" and "{other["name"]}" are different types.',
            "Cast one of them first.",
        )
    if fam == "text":  # blank text is no value, on both sides
        expr = f"(CASE WHEN {blank_sql(expr, fam)} THEN NULL ELSE {expr} END)"
        right = f"(CASE WHEN {blank_sql(right, other_fam)} THEN NULL ELSE {right} END)"
    if op in ("=", "!="):
        same = f"({expr} IS NOT DISTINCT FROM {right})"
        return same if op == "=" else f"(NOT {same})"
    return f"coalesce({expr} {op} {right}, FALSE)"


def describe_filter(model: Any, nested: bool = False) -> str:
    """A filter in its formal terms, as the Filter form and the chips write it: 'status = "Delivered" AND units > 0',
    'region In ("North", "South")', 'NOT (code Starts with "X")', 'cost Is null'."""
    if model is None:
        return "every row"
    if not isinstance(model, dict):
        return "a condition that cannot be read"
    for key, word, nothing in (("all", " AND ", "every row"), ("any", " OR ", "no row")):
        if key in model:
            parts = [describe_filter(part, True) for part in model[key] or [] if part is not None]
            text = word.join(parts) if parts else nothing
            return f"({text})" if nested and len(parts) > 1 else text
    if "not" in model:
        return f"NOT ({describe_filter(model['not'])})"
    if "sql" in model:
        typed = str(model["sql"])
        judged = _CAN_BE_JUDGED.fullmatch(typed)
        if judged:  # the rows a measure keeps because a typed condition can be told on them
            inner = judged.group(1)
            return f"({_describe_columns(inner) or shorten(inner)}) Is not null"
        return _describe_columns(typed) or shorten(typed)
    return _describe_condition(model)


def _describe_columns(typed: str) -> str | None:
    """A typed condition that is nothing but one column compared with another, by its operator:
    "end_date" > "due_date" reads 'end_date > due_date'. None for anything else, which stays as it was typed."""
    found = _TWO_COLUMNS.fullmatch(typed)
    if found is None:
        return None
    left, right = (name[1:-1].replace('""', '"') if name.startswith('"') else name for name in found.group(1, 3))
    if any(not name.startswith('"') and name.lower() in _NOT_COLUMNS for name in found.group(1, 3)):
        return None
    op = {"==": "=", "<>": "!="}.get(found[2], found[2])
    return f"{left} {_WORDS[op]} {right}"


def _say(value: Any) -> str:
    """`say`, with a blank as Null and a number too long to read written the short way: 1e+308, not 309 digits."""
    if _is_blank(value):
        return "Null"
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    if number and value == value and (abs(value) >= _LONGHAND or 0 < abs(value) < 1e-4):
        whole = isinstance(value, int) or value.is_integer()
        if not whole or abs(value) >= 1e21:
            try:
                return f"{float(value):.6g}"
            except OverflowError:  # a whole number past what a decimal holds
                digits = str(abs(value))
                return f"{'-' if value < 0 else ''}{digits[0]}e+{len(digits) - 1}"
    return say(value)


def _describe_condition(cond: dict) -> str:
    op, value = cond.get("op"), cond.get("value")
    try:
        subject = dims.dim_title(cond)
    except UserError:
        subject = str(cond.get("col"))
    if cond.get("value_col") is not None:
        return f"{subject} {_WORDS.get(op, op)} {cond['value_col']}"
    if op == "is_blank" or (op == "=" and _is_blank(value)):
        return f"{subject} Is null"
    if op == "not_blank" or (op == "!=" and _is_blank(value)):
        return f"{subject} Is not null"
    if op in ("in", "not_in"):
        values = value if isinstance(value, list) else [value]
        if len(values) == 1:
            return _describe_condition({**cond, "op": "=" if op == "in" else "!=", "value": values[0]})
        shown = ", ".join(_say(item) for item in values[:SHOWN_VALUES])
        more = f" +{len(values) - SHOWN_VALUES:,}" if len(values) > SHOWN_VALUES else ""
        return f"{subject} {_WORDS[op]} ({shown}{more})"
    if op == "between" and isinstance(value, list) and len(value) == 2:
        low, high = value
        if _is_blank(low) or _is_blank(high):
            return f"{subject} ≤ {_say(high)}" if _is_blank(low) else f"{subject} ≥ {_say(low)}"
        return f"{subject} Between {_say(low)} AND {_say(high)}"
    return f"{subject} {_WORDS.get(op, op)} {_say(value)}"
