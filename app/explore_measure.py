"""The measure model of Explore (design 2.1, SPEC 8): every measure as two per-row parts.

a is the top part, b the bottom part (absent for totals and counts); the measure's value for any
group of rows is sum(a) / sum(b), or sum(a). A row where a part cannot be worked out is left out
and counted, with the reason. Which rows are kept is also written down as an ordinary Filter
(`keep`), so that a chart built from the same measure with that filter shows the same numbers.

    count [of col] [where w]        a = 1 on the rows counted                      family "sum"
    sum of x [where w]              a = x                 left out: x blank        family "sum"
    avg of x [where w]              a = x, b = 1          left out: x blank, or outside w
    ratio of two sums / counts      a = top, b = bottom   left out: a blank cell, or outside both parts
    % of rows where c               a = 1 if c, b = 1     left out: a compared cell is blank

Anything else (median, percentiles, lowest, highest, different values) does not add up across
segments and is a UserError that suggests "% of rows where".
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, NamedTuple

from app import measures
from app.errors import UserError
from app.filters import compile_filter, describe_filter
from app.sqlutil import blank_sql, check_expression, find_column, missing_column, norm, qi, shorten

LOWER_IS_BETTER = (  # a measure whose name has a word starting like this is better when it is lower
    "late", "cost", "damage", "delay", "exception", "return", "detention", "error",
    "overdue", "defect", "complaint", "penalt", "loss", "fail", "reject", "scrap", "cancel", "claim", "refund",
)  # fmt: skip
_NOT_ADDITIVE = {
    "median": "a median",
    "p90": "a 90th percentile",
    "min": "a lowest value",
    "max": "a highest value",
    "count_distinct": "a count of different values",
}
_BLANK_AWARE = ("is_blank", "not_blank")
_FLOATS = ("DOUBLE", "FLOAT")


class Reason(NamedTuple):
    """Why a row is left out of a measure."""

    sql: str  # true on such a row; it reads the table's own columns
    words: str  # "delivered_date is blank"
    chosen: bool = False  # True when the measure's own condition leaves the row out, not a blank


@dataclass(frozen=True)
class Part:
    """One side of a measure, per row."""

    sql: str  # the row's value as DOUBLE; NULL when it cannot be worked out
    words: str  # "rows where status is "Delivered"", "total freight_cost"
    where_sql: str | None  # the rows this part counts at all (its own condition); None = every row
    where: Any  # the same as a Filter
    column: str | None  # the number column it adds up
    counts: bool  # True when the part is 0 or 1 on every row


@dataclass(frozen=True)
class MeasureModel:
    """A measure ready for the scan (see the module docstring)."""

    spec: dict  # the measure as asked for
    name: str
    format: str  # "percent" | "currency" | "number"
    family: str  # "sum" | "rate"
    better: str  # "lower" | "higher"
    words: str  # how it is worked out, in plain words
    top_words: str  # what the top part counts: "rows where ...", "total freight_cost"
    volume_words: str  # what a share of volume is a share of: "rows", "total units"
    a: str  # per-row SQL of the top part; NULL on a row that is left out
    b: str | None  # per-row SQL of the bottom part; NULL on a row that is left out
    keep: Any  # Filter: the rows the measure can judge; None = every row
    reasons: tuple[Reason, ...]  # why rows are left out; the first that is true on a row counts
    centre: bool  # sums of a number column: the scan sums a - R*b to keep precision
    columns: frozenset[str]  # normalised names of the columns it is built from (never dimensions, last choice of timeline)
    amount: str | None  # the number column the top part adds up (a few giant rows can dominate it)
    counted: bool  # the top part counts rows (0 or 1 on each): an amount of it is told whole

    def as_dict(self) -> dict:
        """The `measure` object of the response."""
        return {
            "name": self.name,
            "format": self.format,
            "family": self.family,
            "better": self.better,
            "words": self.words,
            "keep": self.keep,
        }


def cannot_break_down(name: str, what: str) -> UserError:
    return UserError(
        f"Explore cannot break down {name}: {what} does not add up across segments.",
        'Use a count, a total, an average or "% of rows where" instead, '
        "for example the % of rows where the value is above a limit.",
    )


def guess_better(name: str) -> str:
    """ "lower" when the name says the measure counts something bad (late, cost, damage, ...)."""
    words = re.findall(r"[a-z]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).lower())
    return "lower" if any(word.startswith(LOWER_IS_BETTER) for word in words) else "higher"


def _number_sql(column: dict) -> str:
    """The column as a DOUBLE that can be added up; a blank or a value that is not finite gives NULL."""
    ref = qi(column["name"])
    if column["type"].upper() in _FLOATS:
        return f"(CASE WHEN isfinite({ref}) THEN CAST({ref} AS DOUBLE) END)"
    return f"CAST({ref} AS DOUBLE)"


def _mentions(sql: str, name: str) -> bool:
    """True when a free condition names a column, bare or in double quotes."""
    quoted = '"' + name.replace('"', '""') + '"'
    return quoted.lower() in sql.lower() or re.search(rf'(?<![\w"]){re.escape(name)}(?![\w"])', sql, re.IGNORECASE) is not None


def _filter_columns(model: Any, columns: list[dict]) -> set[str]:
    """The columns a Filter compares; for a free SQL condition, the columns of the table it names."""
    if not isinstance(model, dict):
        return set()
    for key in ("all", "any"):
        if key in model:
            return set().union(*(_filter_columns(part, columns) for part in model[key] or []))
    if "not" in model:
        return _filter_columns(model["not"], columns)
    if "sql" in model:
        return {norm(column["name"]) for column in columns if _mentions(str(model["sql"]), column["name"])}
    return {norm(model["col"])} if isinstance(model.get("col"), str) else set()


def _agg(part: Any) -> str | None:
    """What an AggPart calculates, when it says so in a word."""
    agg = part.get("agg") if isinstance(part, dict) else None
    return agg if isinstance(agg, str) else None


def _part(part: Any, columns: list[dict], table: str | None) -> Part:
    """An AggPart (a count or a sum) as a per-row value."""
    if _agg(part) not in measures.AGGS:
        raise UserError(f"Pick what to calculate: one of {', '.join(measures.AGGS)}.")
    agg, name, where = part["agg"], part.get("col"), part.get("where")
    where_sql = compile_filter(where, columns, table)
    told = f" where {describe_filter(where)}" if where_sql else ""
    if agg == "count" and not name:
        sql = f"(CASE WHEN {where_sql} THEN 1.0 ELSE 0.0 END)" if where_sql else "1.0"
        return Part(sql, f"rows{told}", where_sql, where, None, True)
    column = find_column(columns, name)
    if column is None:
        raise UserError("Pick a column to calculate with.") if not name else missing_column(name, table)
    if agg == "count":
        filled = f"(NOT {blank_sql(qi(column['name']), column['family'])})"
        counted = f"({filled} AND {where_sql})" if where_sql else filled
        return Part(
            f"(CASE WHEN {counted} THEN 1.0 ELSE 0.0 END)",
            f"rows with {column['name']} filled in{told}",
            where_sql,
            where,
            None,
            True,
        )
    if agg in ("sum", "avg"):
        if column["family"] not in ("int", "decimal"):
            done = "added up" if agg == "sum" else "averaged"
            raise UserError(f'"{name}" is not a number, so it cannot be {done}.', "Cast it to a number first.")
        number = _number_sql(column)
        sql = f"(CASE WHEN {where_sql} THEN {number} ELSE 0.0 END)" if where_sql else number
        return Part(sql, f"total {column['name']}{told}", where_sql, where, column["name"], False)
    raise cannot_break_down(measures.part_name(part, 1), _NOT_ADDITIVE[agg])


def _blank_reason(part: Part, columns: list[dict]) -> Reason | None:
    """The reason for the rows where a sum part has no number to add."""
    if part.column is None:
        return None
    blank = f"({_number_sql(find_column(columns, part.column))} IS NULL)"
    sql = f"({part.where_sql} AND {blank})" if part.where_sql else blank
    return Reason(sql, f"{part.column} is blank")


def _filled(part: Part) -> Any:
    """Filter: the rows where a sum part has a number (or does not need one)."""
    if part.column is None:
        return None
    filled = {"col": part.column, "op": "not_blank"}
    return {"any": [filled, {"not": part.where}]} if part.where_sql else filled


def _open(model: dict) -> Any:
    """Filter: the rows on which one comparison can be judged; None when that is every row. A
    comparison with a blank cell cannot be judged, unless the comparison asks about blanks."""
    if "sql" in model:
        return {"sql": f"{check_expression(model['sql'], 'condition')} IS NOT NULL"}
    op, value = model.get("op"), model.get("value")
    asks_blank = op in _BLANK_AWARE or (op in ("=", "!=") and (value is None or (isinstance(value, str) and not value.strip())))
    if asks_blank or (op in ("in", "not_in") and isinstance(value, list) and any(item is None for item in value)):
        return None
    return {"col": model.get("col"), "op": "not_blank"} if isinstance(model.get("col"), str) else None


def _joined(model: dict) -> tuple[str, list] | None:
    """("all" | "any", its parts) of a condition that joins others; None for any other condition."""
    for key in ("all", "any"):
        if key in model:
            return key, [part for part in model[key] or [] if part is not None]
    return None


def _settled(model: Any, truth: bool) -> Any:
    """Filter: the rows on which a condition can be judged and comes out `truth`. "and" is true
    when every part is true and false as soon as one part is false; "or" the other way round. Each
    part of the condition appears once, so the filter stays as small as the condition."""
    if not isinstance(model, dict):
        return model
    joined = _joined(model)
    if joined is not None:
        found = [_settled(part, truth) for part in joined[1]]
        return {"all": found} if (joined[0] == "all") == truth else {"any": found}
    if "not" in model:
        return _settled(model["not"], not truth)
    judged = _open(model)
    outcome = model if truth else {"not": model}
    return outcome if judged is None else {"all": [judged, outcome]}


def _judged(model: Any) -> Any:
    """Filter: the rows on which a condition can be judged at all; None when that is every row.

    One comparison can be judged where its cell is filled in (`_open`). Joined conditions can be
    judged where they come out true or come out false (`_settled`): a blank part does not matter
    once another part has settled the outcome.
    """
    if not isinstance(model, dict):
        return None
    joined = _joined(model)
    if joined is not None:
        found = [_judged(part) for part in joined[1]]
        if all(item is None for item in found):
            return None
        return found[0] if len(found) == 1 else {"any": [_settled(model, True), _settled(model, False)]}
    if "not" in model:
        return _judged(model["not"])
    return _open(model)


def _unjudged_reasons(model: Any, columns: list[dict]) -> list[Reason]:
    """One reason per thing that can keep a condition from being judged, in the order written."""
    if not isinstance(model, dict):
        return []
    for key in ("all", "any"):
        if key in model:
            return [reason for part in model[key] or [] for reason in _unjudged_reasons(part, columns)]
    if "not" in model:
        return _unjudged_reasons(model["not"], columns)
    if "sql" in model:
        expr = check_expression(model["sql"], "condition")
        return [Reason(f"({expr} IS NULL)", f"{shorten(str(model['sql']), 60)} has a blank value")]
    column = find_column(columns, model.get("col"))
    if column is None or _open(model) is None:
        return []
    return [Reason(blank_sql(qi(column["name"]), column["family"]), f"{column['name']} is blank")]


def _format(measure: dict, counts: bool) -> str:
    """The number format; "auto" is a percentage for a ratio of two counts and a plain number otherwise."""
    shown = measure.get("format") or "auto"
    if shown not in measures.FORMATS:
        raise UserError(f'"{shown}" is not a number format. Use one of: {", ".join(measures.FORMATS)}.')
    return ("percent" if counts else "number") if shown == "auto" else shown


def _dedupe(reasons: list[Reason]) -> tuple[Reason, ...]:
    seen, out = set(), []
    for reason in reasons:
        if reason.words not in seen:
            seen.add(reason.words)
            out.append(reason)
    return tuple(out)


def measure_model(measure: Any, columns: list[dict], table: str | None = None) -> MeasureModel:
    """The measure as per-row parts over a relation with these columns; UserError when Explore
    cannot break it down or it does not fit the table."""
    if not isinstance(measure, dict):
        raise UserError("Pick something to measure.")
    kind = measure.get("kind", "agg")
    reasons: list[Reason] = []
    keep: list[Any] = []
    numbers: list[str] = []  # the per-row values that are NULL where a number is blank
    b = None
    volume = "rows"
    used: set[str] = set()
    amount = None
    if kind == "agg":
        agg = _agg(measure)
        if agg in _NOT_ADDITIVE:
            raise cannot_break_down(measures.measure_name(measure, 1), _NOT_ADDITIVE[agg])
        top = _part(measure, columns, table)
        used |= _filter_columns(top.where, columns) | ({norm(top.column)} if top.column else set())
        if agg == "count" and measure.get("col"):
            used.add(norm(measure["col"]))
        amount = top.column
        a = top.sql
        numbers += [top.sql] if top.column else []
        told = f" where {describe_filter(top.where)}" if top.where_sql else ""
        if agg == "avg":
            number = _number_sql(find_column(columns, top.column))
            a, b = number, "1.0"
            if top.where_sql:
                outside = f"outside the rows the measure counts ({describe_filter(top.where)})"
                reasons.append(Reason(f"(NOT {top.where_sql})", outside, chosen=True))
                keep.append(top.where)
            reasons.append(Reason(f"({number} IS NULL)", f"{top.column} is blank"))
            keep.append({"col": top.column, "op": "not_blank"})
            words = f"the average of {top.column}{told}"
        else:
            blank = _blank_reason(top, columns)
            if blank:
                reasons.append(blank)
                keep.append(_filled(top))
            words = f"the number of {top.words}" if agg == "count" else f"the total of {top.column}{told}"
        counts, centre = False, top.column is not None
    elif kind == "ratio":
        for spec in (measure.get("num"), measure.get("den")):
            agg = _agg(spec)
            if agg in _NOT_ADDITIVE or agg == "avg":
                raise cannot_break_down(measures.measure_name(measure, 1), f"a ratio built on {_NOT_ADDITIVE.get(agg, 'an average')}")
        top, low = _part(measure.get("num"), columns, table), _part(measure.get("den"), columns, table)
        for part, spec in ((top, measure["num"]), (low, measure["den"])):
            used |= _filter_columns(part.where, columns) | ({norm(part.column)} if part.column else set())
            if spec["agg"] == "count" and spec.get("col"):
                used.add(norm(spec["col"]))
        if top.where_sql and low.where_sql:
            told = describe_filter(low.where)
            outside = f"outside the rows the measure counts ({told})"
            reasons.append(Reason(f"(NOT {top.where_sql} AND NOT {low.where_sql})", outside, chosen=True))
            within = isinstance(top.where, dict) and low.where in (top.where.get("all") or [])
            keep.append(low.where if within else {"any": [top.where, low.where]})
        for part in (top, low):
            blank = _blank_reason(part, columns)
            if blank:
                reasons.append(blank)
                keep.append(_filled(part))
        a, b, amount, volume = top.sql, low.sql, top.column, low.words
        numbers += [part.sql for part in (top, low) if part.column]
        words = f"{top.words} divided by {low.words}"
        counts, centre = top.counts and low.counts, not (top.counts and low.counts)
    elif kind == "share":
        where = measure.get("where")
        condition = compile_filter(where, columns, table)
        if condition is None:
            raise UserError("A share needs a condition: the share of rows where what?")
        used |= _filter_columns(where, columns)
        judged = _judged(where)
        if judged is not None:
            keep.append(judged)
            reasons.extend(_unjudged_reasons(where, columns))
        told = describe_filter(where)
        top = Part(f"(CASE WHEN {condition} THEN 1.0 ELSE 0.0 END)", f"rows where {told}", None, None, None, True)
        a, b = top.sql, "1.0"
        words = f"rows where {told} divided by all rows" + (" that can be judged" if judged is not None else "")
        counts, centre = True, False
    else:
        raise UserError(f'"{kind}" is not a kind of measure. Use agg, ratio or share.')

    kept = {"all": keep} if len(keep) > 1 else (keep[0] if keep else None)
    kept_sql = compile_filter(kept, columns, table)
    live = " AND ".join(([kept_sql] if kept_sql else []) + [f"{number} IS NOT NULL" for number in numbers])
    if live:  # both parts of a row that is left out are NULL, so no sum ever sees half a row
        a = f"(CASE WHEN {live} THEN {a} END)"
        b = None if b is None else f"(CASE WHEN {live} THEN {b} END)"
        reasons.append(Reason("TRUE", "the measure cannot be worked out"))
    name = measure.get("name") if isinstance(measure.get("name"), str) and measure["name"].strip() else None
    name = name or measures.measure_name(measure, 1)
    better = measure.get("better")
    if better not in ("lower", "higher"):
        if better is not None:
            raise UserError('"better" says which direction is good: use "lower" or "higher".')
        better = guess_better(name)
    return MeasureModel(
        spec=measure,
        name=name,
        format=_format(measure, counts),
        family="sum" if b is None else "rate",
        better=better,
        words=words,
        top_words=top.words,
        volume_words=volume,
        a=a,
        b=b,
        keep=kept,
        reasons=_dedupe(reasons),
        centre=centre,
        columns=frozenset(used),
        amount=amount,
        counted=top.counts,
    )
