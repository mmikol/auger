"""What Explore breaks a measure down by (design 2.2, SPEC 8): the facts of a table, the
dimensions picked automatically, and the timeline with its grain.

The facts (what each column is for, how many values it has, clean ranges for its numbers, which
columns say the same thing) are read once per table and remembered, so every later request only
pays for its own scan. Thresholds come from ``app/explore.py`` as a ``DimRules``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, NamedTuple

from app import dims, profile, stats
from app.case import Case
from app.errors import UserError
from app.explore_measure import MeasureModel
from app.sqlutil import find_column, missing_column, norm, qi, time_limit

TIMELINE_GRAINS = ("day", "week", "month", "quarter", "year")
_NUMBERS = ("int", "decimal")
_DATES = ("date", "datetime")
_PERIOD_DAYS = {"day": 1, "week": 7}
CODE_WORDS = frozenset("id code key no nr num number sku ref".split())  # a column called one of these holds codes


def reads_as_code(column: str, values: list) -> bool:
    """The column holds codes ("C01") and not names a person would say on a slide ("Harbor"): it is
    called an id, a code or a number, or the values given all have a digit in them."""
    words = set(re.split(r"[^a-z0-9]+", column.lower()))
    return bool(words & CODE_WORDS) or (bool(values) and all(any(char.isdigit() for char in str(value)) for value in values))


class DimRules(NamedTuple):
    """The thresholds of design 2.2 (set in ``app/explore.py``)."""

    max_dims: int  # dimensions scanned at most
    long_list_max: int  # more different values than this cannot be broken down
    numbers_as_is: int  # a number column with at most this many values is used value by value
    bands: int  # ranges a number column is cut into
    id_rows_per_value: float  # fewer rows per value than this: the column identifies rows
    weekday_min_days: int  # a weekday dimension needs this many days of data
    grain_min_points: int
    grain_max_points: int
    rows_per_point: float  # the automatic grain keeps about this many rows in a period
    max_points: int  # longest trend drawn
    twin_pairs: int  # pairs of columns checked for saying the same thing


@dataclass
class Facts:
    """What is known about a table as a whole (remembered per table)."""

    rows: int
    columns: dict[str, dict]  # profile of each column by name: family, role, distinct, blank, min, max, ...
    bins: dict[str, list] = field(default_factory=dict)  # clean range edges per number column, as asked for
    same: dict[tuple[str, str], bool] = field(default_factory=dict)  # pairs of columns compared: twins or not


@dataclass(frozen=True)
class DimPlan:
    """One dimension of the scan."""

    dim: dict  # the Dim of SPEC 2.2, as the response and the drill filters carry it
    label: str  # "carrier", "weekday of ship_date", "weight range"
    expr: str  # SQL of the segment value (NULL = blank)
    family: str
    kind: str  # "category" | "bands" | "period" | "part" (weekday, hour)
    values: int  # different values in the whole table, as far as known (0 = unknown)

    @property
    def ordered(self) -> bool:
        """Segments have a natural order (ranges, periods, weekdays, small whole numbers)."""
        return self.kind != "category" or self.family in _NUMBERS


@dataclass(frozen=True)
class TimePlan:
    """The timeline of the trend."""

    col: str
    grain: str
    expr: str  # SQL of the period a row falls in (a DATE)
    day: str  # SQL of the row's calendar day
    history_grain: str  # the grain segments are compared over time on (the trend's, unless it is very fine)
    history: str
    first: date | None  # the days the table covers, narrowed by date conditions of the request
    last: date | None


def table_facts(case: Case, table: str, columns: list[dict], lane: str | None = None) -> Facts:
    """The facts of a table, read on first use (one profile pass) and remembered on the case.
    `lane` is the lane of the request that asks, so a newer request can stop the reading."""
    store = case.memo.setdefault("explore_facts", {})
    with case.lock:
        known = store.get(table)
    if known is not None:
        return known
    with case.db(lane) as cur, time_limit(cur):
        profiled = profile.profile_table(cur, table, columns)
    facts = Facts(profiled["rows"], {column["name"]: column for column in profiled["columns"]})
    with case.lock:
        while len(store) >= 8:
            store.pop(next(iter(store)))
        store[table] = facts
    return facts


def _bins(case: Case, table: str, facts: Facts, name: str, bands: int, lane: str | None) -> list:
    """Clean range edges of a number column (remembered). An edge that is a whole number beyond 64
    bits is kept as a decimal number, which every later step can write and compare."""
    if name not in facts.bins:
        with case.db(lane) as cur, time_limit(cur):
            edges = profile.bins(cur, table, name, bands)
        facts.bins[name] = [float(edge) if isinstance(edge, int) and abs(edge) >= 2**63 else edge for edge in edges]
    return facts.bins[name]


def _segments(column: dict) -> int:
    """Different values a column shows as segments, a blank one included."""
    return column["distinct"] + (1 if column["blank"] else 0)


def _plan(dim: dict, columns: list[dict], table_name: str, kind: str, values: int) -> DimPlan:
    expr, fam = dims.dim_sql(dim, columns, table_name)
    if fam == "other":  # lists, durations, raw bytes: segments by their text, which is also what a filter compares
        expr, fam = f"CAST({expr} AS VARCHAR)", "text"
    return DimPlan(dim, dims.dim_title(dim), expr, fam, kind, values)


def _number_dim(
    case: Case, table: str, facts: Facts, column: dict, columns: list[dict], table_name: str, rules: DimRules, lane: str | None
) -> DimPlan | None:
    """A number column as a dimension: value by value when it has few, else in clean ranges."""
    name = column["name"]
    if column["distinct"] <= rules.numbers_as_is:
        return _plan({"col": name}, columns, table_name, "category", _segments(column))
    edges = _bins(case, table, facts, name, rules.bands, lane)
    if not edges:
        return None
    return _plan({"col": name, "bins": edges}, columns, table_name, "bands", len(edges) + 1)


def _day(text: Any) -> date | None:
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _period_end(start: date, grain: str) -> date:
    """The last day of the period that starts on `start`."""
    if grain in _PERIOD_DAYS:
        return start + timedelta(days=_PERIOD_DAYS[grain] - 1)
    months = {"month": 1, "quarter": 3, "year": 12}[grain]
    index = start.year * 12 + start.month - 1 + months
    return date(index // 12, index % 12 + 1, 1) - timedelta(days=1)


def _narrow(first: date, last: date, col: str, model: Any) -> tuple[date, date]:
    """The days left after the date conditions a request puts on the time column (those joined by
    "and" at the top of a filter; anything else leaves the range as it is)."""
    if not isinstance(model, dict):
        return first, last
    if "all" in model:
        for part in model["all"] or []:
            first, last = _narrow(first, last, col, part)
        return first, last
    if norm(str(model.get("col"))) != norm(col) or model.get("bins"):
        return first, last
    try:
        return _narrowed(first, last, model)
    except (OverflowError, ValueError):  # a date at the very edge of the calendar (year 1 or 9999)
        return first, last


def _narrowed(first: date, last: date, model: dict) -> tuple[date, date]:
    """`_narrow` for one condition on the time column."""
    op, value, grain = model.get("op"), model.get("value"), model.get("grain")
    if op == "between" and isinstance(value, list) and len(value) == 2 and not grain:
        low, high = _day(value[0]), _day(value[1])
        return (max(first, low) if low else first), (min(last, high) if high else last)
    day = _day(value)
    if day is None or (grain and grain not in TIMELINE_GRAINS):
        return first, last
    if op == "=":
        return max(first, day), min(last, _period_end(day, grain or "day"))
    if grain:
        return first, last
    if op in (">=", ">"):
        return max(first, day + timedelta(days=op == ">")), last
    if op in ("<=", "<"):
        return first, min(last, day - timedelta(days=op == "<"))
    return first, last


def on_timeline(model: Any, col: str) -> bool:
    """True for a filter that only picks dates of the time column (whole days or periods of it)."""
    if not isinstance(model, dict):
        return False
    for key in ("all", "any"):
        if key in model:
            parts = [part for part in model[key] or [] if part is not None]
            return bool(parts) and all(on_timeline(part, col) for part in parts)
    if "not" in model:
        return on_timeline(model["not"], col)
    if "sql" in model or model.get("bins") or not isinstance(model.get("col"), str):
        return False
    return norm(model["col"]) == norm(col) and (model.get("grain") or "day") in TIMELINE_GRAINS


def date_window(path: tuple | list, col: str) -> list:
    """The conditions of a drill path that only pick dates of the time column (a step, or a part of
    a step joined by "and"). Together they are the window of dates the path looks at: the trend runs
    inside it, since outside it the path has no rows by its own choice."""
    found = []
    for step in path:
        parts = step["all"] or [] if isinstance(step, dict) and set(step) == {"all"} else [step]
        found += [part for part in parts if on_timeline(part, col)]
    return found


def pick_grain(days: int, rows: float, rules: DimRules) -> str:
    """The grain of a trend over `days` days holding about `rows` rows: the finest that gives at
    most 60 points (it leaves the time verdict the most to work with), coarser when its periods
    would be thin, as long as 8 points remain."""
    points = stats.grain_points(days)
    fits = [g for g in stats.GRAINS if rules.grain_min_points <= points[g] <= rules.grain_max_points]
    for grain in fits:
        if rows / points[grain] >= rules.rows_per_point:
            return grain
    if fits:
        return fits[-1]
    return stats.auto_grain(points, least=rules.grain_min_points, most=rules.grain_max_points)


def time_columns(facts: Facts, measure: MeasureModel) -> list[str]:
    """The date columns of a table, the one with the most different values first - after the date
    columns the measure is not worked out from. A rate of "delivered after it was promised" by
    delivery date rises by itself (the last days only hold what arrived late), so such a column is
    offered as a timeline, never picked as one."""
    dated = [column for column in facts.columns.values() if column["role"] == "time" and column["distinct"] > 0]
    return [column["name"] for column in sorted(dated, key=lambda column: (norm(column["name"]) in measure.columns, -column["distinct"]))]


def time_plan(
    asked: Any, columns: list[dict], facts: Facts, table_name: str, filters: list[Any], rules: DimRules, measure: MeasureModel
) -> TimePlan | None:
    """The timeline a request asks for. `asked` is None (pick the first of `time_columns`), False or
    {"col": None} (no trend), or {"col", "grain"} with grain None = automatic."""
    if asked is False:
        return None
    if asked is None:
        candidates = time_columns(facts, measure)
        if not candidates:
            return None
        asked = {"col": candidates[0], "grain": None}
    if not isinstance(asked, dict):
        raise UserError("The time column of the trend cannot be read.")
    if asked.get("col") is None:
        return None
    column = find_column(columns, asked["col"])
    if column is None:
        raise missing_column(asked["col"], table_name)
    if column["family"] not in _DATES:
        raise UserError(
            f'"{column["name"]}" is not a date, so it cannot be the timeline of the trend.', "Cast it to Date first."
        )
    grain = asked.get("grain") or None
    if grain is not None and grain not in TIMELINE_GRAINS:
        raise UserError(f'A trend runs by {", ".join(TIMELINE_GRAINS[:-1])} or {TIMELINE_GRAINS[-1]}, not by "{grain}".')
    known = facts.columns.get(column["name"], {})
    first, last = _day(known.get("min")), _day(known.get("max"))
    span_all = (last - first).days + 1 if first and last else 0
    if first and last:
        for model in filters:
            first, last = _narrow(first, last, column["name"], model)
    days = max(1, (last - first).days + 1) if first and last else 1
    automatic = pick_grain(days, facts.rows * days / span_all if span_all else facts.rows, rules)
    grain = grain or automatic
    points = stats.grain_points(days)
    if points[grain] > rules.max_points:
        raise UserError(
            f'"{column["name"]}" covers {days:,} days: too many points for a trend by {grain}.',
            f"Use {automatic} instead, or narrow the dates first.",
        )
    history = grain if points[grain] <= rules.grain_max_points else automatic
    ref = qi(column["name"])
    return TimePlan(
        col=column["name"],
        grain=grain,
        expr=dims.dim_sql({"col": column["name"], "grain": grain}, columns, table_name)[0],
        day=f"CAST({ref} AS DATE)",
        history_grain=history,
        history=dims.dim_sql({"col": column["name"], "grain": history}, columns, table_name)[0],
        first=first,
        last=last,
    )


def _pair(one: DimPlan, other: DimPlan) -> tuple[str, str]:
    first, second = sorted((one.dim["col"], other.dim["col"]))
    return first, second


def _twins(case: Case, table: str, facts: Facts, plans: list[DimPlan], rules: DimRules, lane: str | None) -> dict[int, int]:
    """{position of a dimension that says the same thing as another: position of the one kept}
    (design 2.2: as many combinations as either has values). The text column of a pair is kept; of
    two text columns the name and not the code (`reads_as_code`); of two alike, the first."""
    pairs = []
    for i, one in enumerate(plans):
        for j in range(i + 1, len(plans)):
            other = plans[j]
            if one.kind == other.kind == "category" and one.values == other.values and one.values > 1:
                pairs.append((i, j))
    pairs = pairs[: rules.twin_pairs]
    unknown = [(i, j) for i, j in pairs if _pair(plans[i], plans[j]) not in facts.same]
    if unknown:
        counts = ", ".join(
            f"(SELECT count(*) FROM (SELECT DISTINCT {plans[i].expr} AS a, {plans[j].expr} AS b FROM {table}))"
            for i, j in unknown
        )
        with case.db(lane) as cur, time_limit(cur):
            found = cur.execute(f"SELECT {counts}").fetchone()
        for (i, j), combinations in zip(unknown, found):
            facts.same[_pair(plans[i], plans[j])] = combinations == plans[i].values
    dropped: dict[int, int] = {}
    for i, j in pairs:
        if i in dropped or j in dropped or not facts.same[_pair(plans[i], plans[j])]:
            continue
        both_text = plans[i].family == plans[j].family == "text"
        if plans[i].family != "text" and plans[j].family == "text" or both_text and _code(plans[i], facts) and not _code(plans[j], facts):
            dropped[i] = j
        else:
            dropped[j] = i
    return dropped


def _code(plan: DimPlan, facts: Facts) -> bool:
    column = plan.dim["col"]
    return reads_as_code(column, [item["value"] for item in facts.columns.get(column, {}).get("top") or []])


def automatic_dims(
    case: Case,
    table: str,
    table_name: str,
    columns: list[dict],
    facts: Facts,
    measure: MeasureModel,
    time: TimePlan | None,
    rules: DimRules,
    lane: str | None = None,
) -> tuple[list[DimPlan], list[dict]]:
    """The dimensions scanned when the request names none, best filled first, and what was skipped.

    Dimension-role columns as they are, number columns in clean ranges, the trend's period and
    weekday. Skipped: columns that identify rows, columns the measure is built from, columns with
    one value, and the twin of a column already taken.
    """
    found: list[tuple[float, DimPlan]] = []
    skipped: list[dict] = []
    rows = max(1, facts.rows)
    for column in columns:
        known = facts.columns.get(column["name"])
        if known is None:
            continue
        name, role, filled = column["name"], known["role"], 1.0 - known["blank"] / rows
        if norm(name) in measure.columns:
            if role in ("dimension", "measure"):
                skipped.append({"col": name, "why": "measure", "text": f"{name} is part of how {measure.name} is worked out."})
            continue
        plan = None
        if role == "dimension":
            if _segments(known) < 2:
                continue
            if known["distinct"] * rules.id_rows_per_value > rows:
                skipped.append({"col": name, "why": "id", "text": f"{name} has almost as many values as there are rows."})
                continue
            plan = _plan({"col": name}, columns, table_name, "category", _segments(known))
        elif role == "measure" and known["distinct"] >= 2:
            plan = _number_dim(case, table, facts, known, columns, table_name, rules, lane)
        if plan is not None:
            found.append((filled, plan))
    parts = []
    if time is not None:
        if time.first and time.last and (time.last - time.first).days + 1 >= rules.weekday_min_days:
            parts.append(_plan({"col": time.col, "grain": "dow"}, columns, table_name, "part", 7))
        parts.append(_plan({"col": time.col, "grain": time.grain}, columns, table_name, "period", 0))
    found.sort(key=lambda item: -item[0])
    plans = [plan for _, plan in found]
    twins = _twins(case, table, facts, plans, rules, lane)
    for gone, kept in sorted(twins.items()):
        text = f"{plans[gone].label} says the same as {plans[kept].label}."
        skipped.append({"col": plans[gone].dim["col"], "why": "twin", "text": text})
    plans = [plan for i, plan in enumerate(plans) if i not in twins]
    return plans[: rules.max_dims - len(parts)] + parts, skipped


def explicit_dims(
    case: Case,
    table: str,
    table_name: str,
    columns: list[dict],
    facts: Facts,
    asked: list,
    time: TimePlan | None,
    rules: DimRules,
    lane: str | None = None,
) -> list[DimPlan]:
    """The dimensions a request names. A date without a grain gets the trend's (or an automatic)
    grain and a number with many values gets clean ranges, so no breakdown explodes into one
    segment per row; a column with more values than can be broken down is a UserError."""
    if len(asked) > rules.max_dims:
        raise UserError(f"Explore breaks a number down by at most {rules.max_dims} columns at a time.")
    plans = []
    for dim in asked:
        dim = {"col": dim} if isinstance(dim, str) else dim
        dims.dim_sql(dim, columns, table_name)  # the checks of SPEC 2.2, in plain words
        column = find_column(columns, dim["col"])
        known = facts.columns[column["name"]]
        shown = {key: dim[key] for key in ("col", "grain", "bins") if dim.get(key) is not None}
        shown["col"] = column["name"]
        if shown.get("bins"):
            plans.append(_plan(shown, columns, table_name, "bands", len(shown["bins"]) + 1))
        elif shown.get("grain"):
            kind = "period" if shown["grain"] in TIMELINE_GRAINS else "part"
            plans.append(_plan(shown, columns, table_name, kind, 0))
        elif column["family"] in _DATES:
            span = known.get("span_days") or 0
            grain = time.grain if time is not None and time.col == column["name"] else pick_grain(span + 1, facts.rows, rules)
            plans.append(_plan({**shown, "grain": grain}, columns, table_name, "period", 0))
        elif column["family"] in _NUMBERS and known["distinct"] > rules.numbers_as_is:
            plan = _number_dim(case, table, facts, known, columns, table_name, rules, lane)
            if plan is None:
                raise UserError(f'"{column["name"]}" has no numbers to split into ranges.')
            plans.append(plan)
        elif known["distinct"] > rules.long_list_max:
            raise UserError(
                f'"{column["name"]}" has {known["distinct"]:,} different values, too many to break down.',
                "Pick a column with fewer values.",
            )
        else:
            plans.append(_plan(shown, columns, table_name, "category", _segments(known)))
    return plans
