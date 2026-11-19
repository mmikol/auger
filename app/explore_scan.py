"""The one-pass scan of Explore (design 2.3, SPEC 8) and how its result is read.

Every statement reads the same source: the table's rows inside the scope, each with its
dimension values, its period, the two per-row parts of the measure (NULL on a row that is left
out) and how far along the drill path it gets::

    WITH src AS (SELECT <dimensions> AS __d1.., <period> AS __t, <a> AS __a, <b> AS __b,
                        <path conditions passed in a row> AS __p, <why left out> AS __w,
                        <the path's date conditions> AS __in
                 FROM x.m_<hash> WHERE <scope>)

    scan_sql      THE scan: the rows of scope AND path, GROUP BY GROUPING SETS ((), (period),
                  (d1), .., (period, d1), ..) - rows, kept rows and the six sums of the total,
                  of every period, of every segment and of every segment in every period.
    context_sql   the whole scope by path depth and by (depth, period): what "everything else"
                  (scope AND NOT path) adds up to, each path step's share, the rows left out
                  per reason, and the first and last day of each period.
    extras_sql    the extra measures of the trend, per period (plain aggregates).
    tops_sql      quartiles and the largest values of the top part (a few giant rows).
    ref_sql       the reference R of a centred measure, read before the scan.
    overlap_sql   how many rows any two standout candidates share.
    grouped_sql   any further GROUPING SETS over the kept rows of `src` (pair tables, the cells of
                  a like-for-like guard, the two sides of a comparison), read by `read_grouped`.

Sums of a number column are taken around R, the overall value of the path rows: e = a - R*b, so
squares of huge values lose no precision (design pitfall 6). Aliases start with "__", which no
column of a table can.

The statements are sent one by one on the request's cursor, never glued together with UNION ALL:
DuckDB 1.5.6 hangs for good, deaf to interrupts, on a UNION ALL of three branches with a
GROUPING SETS branch in the middle (seen at 2M rows; each branch alone takes milliseconds).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.explore_dims import DimPlan, TimePlan
from app.explore_measure import MeasureModel
from app.sqlutil import lit
from app.stats import Sums

# positions in a row of the scan and of the context
DEPTH, NO_PERIOD, DIM_BITS, PERIOD, ROWS, KEPT, SA, SB, S1, S2, S3, SE, DAY_LO, DAY_HI = range(14)
HEAD = 14  # then: scan - one key column per dimension; context - one count per left-out reason


@dataclass(frozen=True)
class ScanPlan:
    """What one request scans."""

    table: str  # x.m_<hash>
    scope_sql: str | None
    path_sql: tuple[str, ...]
    measure: MeasureModel
    dims: tuple[DimPlan, ...]
    time: TimePlan | None
    extras: tuple[str, ...] = ()  # aggregate SQL of each extra measure of the trend
    top_values: int = 0  # how many of the largest top-part values to bring back (0 = none)
    window_sql: str | None = None  # the path's conditions on the dates of the timeline alone (None = it has none)
    more: tuple[str, ...] = ()  # further columns of `src`, each "<SQL over the table's columns> AS __name"

    @property
    def depth(self) -> int:
        return len(self.path_sql)

    @property
    def centred(self) -> bool:
        return self.measure.centre

    def key(self, position: int) -> str:
        return f"__d{position + 1}"


@dataclass
class Scan:
    """The results of a request's statements, grouped for reading. Rows stay as fetched; `sums`
    turns one into Sums."""

    plan: ScanPlan
    ref: float | None = None  # the reference R of a centred measure
    here: tuple | None = None  # the path rows as a whole
    here_periods: dict[date, tuple] = field(default_factory=dict)  # the path rows per period of the trend
    segments: list[dict[Any, tuple]] = field(default_factory=list)  # per dimension: key -> row
    history: list[dict[Any, dict[date, tuple]]] = field(default_factory=list)  # per dimension: key -> period -> row
    depth: dict[int, tuple] = field(default_factory=dict)  # context: path depth -> totals row
    periods: dict[int, dict[date, tuple]] = field(default_factory=dict)  # context: path depth -> period -> row
    undated: dict[int, tuple] = field(default_factory=dict)  # context: path depth -> the rows without a date
    extras: dict[date, tuple] = field(default_factory=dict)  # period -> the extra measures' values
    quartiles: tuple[float | None, float | None] = (None, None)
    tops: list[float] = field(default_factory=list)  # the largest top-part values, largest first

    @property
    def family(self) -> str:
        return self.plan.measure.family

    def sums(self, row: tuple | None) -> Sums:
        """One result row as Sums; no row (an empty group) gives empty Sums of the measure's family."""
        if row is None:
            return Sums.of(0, family=self.family)
        if self.ref is None:
            return Sums.of(row[KEPT], row[SA], row[SB], row[S1], row[S2], row[S3], family=self.family)
        bottom = None if self.family == "sum" else (row[SB] or 0.0)
        return Sums.centred(row[KEPT], row[SE], bottom, row[S1], row[S2], row[S3], self.ref, sa=row[SA] or 0.0)

    def body(self, group: Sums) -> dict:
        """{"value", "n", "a", "b"} of a group, as the response carries them."""
        return group.as_dict()

    def total(self, rows: Any) -> Sums:
        """Several result rows, or several Sums, added up."""
        out = self.sums(None)
        for row in rows:
            out = out + (row if isinstance(row, Sums) else self.sums(row))
        return out

    def reach(self, row: tuple) -> int:
        """The rows of a context row whose dates the path lets through (all of them when the path
        puts no condition on the dates of the timeline)."""
        if self.plan.time is None or not self.plan.window_sql:
            return int(row[ROWS])
        return int(row[HEAD + len(self.plan.measure.reasons)] or 0)

    def reasons(self, row: tuple | None) -> list[int]:
        """Rows left out per reason of the measure, in the measure's order (a context row)."""
        count = len(self.plan.measure.reasons)
        return [0] * count if row is None else [int(value or 0) for value in row[HEAD : HEAD + count]]


def _depth_sql(conditions: tuple[str, ...]) -> str:
    """How many conditions of the path a row passes in a row, from the first."""
    if not conditions:
        return "0"
    whens = " ".join(f"WHEN NOT {condition} THEN {i}" for i, condition in enumerate(conditions))
    return f"(CASE {whens} ELSE {len(conditions)} END)"


def source_sql(plan: ScanPlan) -> str:
    """The WITH clause every statement reads: `src`, one row per row of the scope, with __d1..,
    __t (period of the trend), __h (period segments are compared on), __day, __in (inside the dates
    the path picks), __a, __b, __p (path depth) and __w (0 = kept, else the number of the reason it
    is left out for)."""
    measure, time = plan.measure, plan.time
    columns = [f"{dim.expr} AS {plan.key(i)}" for i, dim in enumerate(plan.dims)]
    if time is not None:
        columns += [f"{time.expr} AS __t", f"{time.history} AS __h", f"{time.day} AS __day"]
        if plan.window_sql:
            columns.append(f"{plan.window_sql} AS __in")
    columns.append(f"{measure.a} AS __a")
    if measure.b is not None:
        columns.append(f"{measure.b} AS __b")
    columns.append(f"{_depth_sql(plan.path_sql)} AS __p")
    if measure.reasons:
        whens = " ".join(f"WHEN {reason.sql} THEN {i}" for i, reason in enumerate(measure.reasons, 1))
        columns.append(f"(CASE WHEN {measure.a} IS NOT NULL THEN 0 {whens} END) AS __w")
    columns += plan.more
    where = f"\nWHERE {plan.scope_sql}" if plan.scope_sql else ""
    return f"WITH src AS NOT MATERIALIZED (\nSELECT {', '.join(columns)}\nFROM {plan.table}{where})"


def sums_sql(plan: ScanPlan, ref: float | None) -> str:
    """The aggregates rows, kept, sa, sb, s1, s2, s3, se over `src`, in result order. With a
    reference the squares are taken of e = a - ref*b (s1 = sum of e*e, s2 = sum of e*b, se = sum of e)."""
    rate = plan.measure.b is not None
    if ref is not None:
        r = lit(float(ref))
        e = f"(__a - {r} * __b)" if rate else f"(__a - {r})"
        bottom = f"sum(__b), sum({e} * {e}), sum({e} * __b), sum(__b * __b)" if rate else f"NULL, sum({e} * {e}), NULL, NULL"
        return f"count(*), count(__a), sum(__a), {bottom}, sum({e})"
    if rate:
        return "count(*), count(__a), sum(__a), sum(__b), sum(__a * __a), sum(__a * __b), sum(__b * __b), NULL"
    return "count(*), count(__a), sum(__a), NULL, sum(__a * __a), NULL, NULL, NULL"


def ref_sql(plan: ScanPlan) -> str:
    """One row, one column: the overall value of the path rows, the reference of a centred measure."""
    overall = "avg(__a)" if plan.measure.b is None else "sum(__a) / nullif(sum(__b), 0)"
    return f"{source_sql(plan)}\nSELECT {overall} FROM src WHERE __p = {plan.depth}"


def scan_sql(plan: ScanPlan, ref: float | None = None) -> str:
    """THE scan (design 2.3): one statement over scope AND path giving rows, kept rows and the six
    sums for the total, every period, every segment of every dimension and its history."""
    time = plan.time
    keys = [plan.key(i) for i in range(len(plan.dims))]
    bits = f"GROUPING({', '.join(keys)})" if keys else "0"
    sets = ["()", *(f"({key})" for key in keys)]
    if time is None:
        period = f"1, {bits}, CAST(NULL AS DATE)"
    elif time.history == time.expr or not keys:  # the history belongs to the segments: none, no history
        sets += ["(__t)", *(f"(__t, {key})" for key in keys)]
        period = f"CAST(GROUPING(__t) AS INTEGER), {bits}, __t"
    else:
        sets += ["(__t)", *(f"(__h, {key})" for key in keys)]
        period = f"CAST(GROUPING(__t) * GROUPING(__h) AS INTEGER), {bits}, coalesce(__t, __h)"
    return (
        f"{source_sql(plan)}\nSELECT NULL, {period}, {sums_sql(plan, ref)}, NULL, NULL"
        f"{''.join(f', {key}' for key in keys)}\nFROM src WHERE __p = {plan.depth} "
        f"GROUP BY GROUPING SETS ({', '.join(sets)})"
    )


def context_sql(plan: ScanPlan, ref: float | None = None) -> str:
    """The whole scope by path depth, and by depth and period: the same sums, plus the first and
    last day of each group, the rows left out per reason and, when the path picks dates, the rows
    whose dates it lets through."""
    counted = "".join(f", count_if(__w = {i})" for i in range(1, len(plan.measure.reasons) + 1))
    if plan.time is not None and plan.window_sql:
        counted += ", count_if(__in)"
    if plan.time is not None:
        period, days, by = "CAST(GROUPING(__t) AS INTEGER), 0, __t", "min(__day), max(__day)", "GROUPING SETS ((__p), (__p, __t))"
    else:
        period, days, by = "1, 0, CAST(NULL AS DATE)", "CAST(NULL AS DATE), CAST(NULL AS DATE)", "__p"
    return f"{source_sql(plan)}\nSELECT __p, {period}, {sums_sql(plan, ref)}, {days}{counted}\nFROM src GROUP BY {by}"


def extras_sql(plan: ScanPlan) -> str:
    """The extra measures of the trend per period, over the rows of scope AND path."""
    on_path = " AND ".join(condition for condition in (plan.scope_sql, *plan.path_sql) if condition)
    where = f" WHERE {on_path}" if on_path else ""
    values = ", ".join(f"CAST({extra} AS DOUBLE)" for extra in plan.extras)
    return f"SELECT __t, {values}\nFROM (SELECT *, {plan.time.expr} AS __t FROM {plan.table}{where}) GROUP BY __t"


def tops_sql(plan: ScanPlan) -> str:
    """One row: the quartiles of the top part over the kept path rows, and its largest values."""
    return (
        f"{source_sql(plan)}\nSELECT quantile_cont(__a, 0.25), quantile_cont(__a, 0.75), max(__a, {int(plan.top_values)})\n"
        f"FROM src WHERE __p = {plan.depth} AND __a IS NOT NULL"
    )


def read_scan(scan: Scan, rows: list[tuple]) -> None:
    """Take in the fetched rows of `scan_sql`. A segment with no kept row is not a segment."""
    count = len(scan.plan.dims)
    scan.segments = [{} for _ in range(count)]
    scan.history = [{} for _ in range(count)]
    every = (1 << count) - 1
    position = {every & ~(1 << (count - 1 - i)): i for i in range(count)}
    for row in rows:
        i = position.get(row[DIM_BITS]) if count else None
        if i is None:
            if row[NO_PERIOD]:
                scan.here = row
            elif row[PERIOD] is not None:
                scan.here_periods[row[PERIOD]] = row
        elif row[KEPT]:
            key = row[HEAD + i]
            if row[NO_PERIOD]:
                scan.segments[i][key] = row
            elif row[PERIOD] is not None:
                scan.history[i].setdefault(key, {})[row[PERIOD]] = row


def read_context(scan: Scan, rows: list[tuple]) -> None:
    """Take in the fetched rows of `context_sql`."""
    for row in rows:
        if row[NO_PERIOD]:
            scan.depth[row[DEPTH]] = row
        elif row[PERIOD] is None:
            scan.undated[row[DEPTH]] = row
        else:
            scan.periods.setdefault(row[DEPTH], {})[row[PERIOD]] = row


def read_extras(scan: Scan, rows: list[tuple]) -> None:
    scan.extras = {row[0]: row[1:] for row in rows if row[0] is not None}


def read_tops(scan: Scan, rows: list[tuple]) -> None:
    if rows:
        scan.quartiles = (rows[0][0], rows[0][1])
        scan.tops = [float(value) for value in rows[0][2] or []]


def flag_sql(plan: ScanPlan, position: int, keys: list) -> str:
    """SQL over `src` that is true on the rows of some segments of one dimension (a blank key is None)."""
    column = plan.key(position)
    filled = [key for key in keys if key is not None]
    tests = [f"{column} IN ({', '.join(lit(key) for key in filled)})"] if filled else []
    if len(filled) < len(keys):
        tests.append(f"{column} IS NULL")
    return f"coalesce({' OR '.join(tests)}, FALSE)" if tests else "FALSE"


def overlap_sql(plan: ScanPlan, ref: float | None, flags: list[str]) -> str:
    """A follow-up statement on the kept path rows: the sums of every combination of the flags
    (each a condition over `src`, see `flag_sql`) that occurs. Result columns: one boolean per flag,
    then rows, kept, sa, sb, s1, s2, s3, se - centred on the same `ref` as the scan."""
    named = ", ".join(f"{flag} AS f{i}" for i, flag in enumerate(flags))
    return (
        f"{source_sql(plan)}\nSELECT {named}, {sums_sql(plan, ref)}\n"
        f"FROM src WHERE __p = {plan.depth} AND __a IS NOT NULL GROUP BY ALL"
    )


def read_overlap(scan: Scan, flags: int, rows: list[tuple]) -> list[tuple[tuple[bool, ...], Sums]]:
    """The rows of `overlap_sql` as (which flags hold, Sums of those rows)."""
    out = []
    for row in rows:
        lined_up = (None,) * ROWS + tuple(row[flags:])  # the sums where a scan row has them
        out.append((tuple(bool(flag) for flag in row[:flags]), scan.sums(lined_up)))
    return out


def grouped_sql(plan: ScanPlan, ref: float | None, columns: list[str], sets: list[tuple[str, ...]], where: str,
                extra: tuple[str, ...] = ()) -> str:  # fmt: skip
    """A follow-up statement on the kept rows of `src` that `where` picks: the sums of every group
    of each of `sets` (tuples of names out of `columns`, which are columns of `src` or of `extra`,
    "<SQL over src> AS name"). Result columns: which set the row belongs to (GROUPING), rows, kept,
    sa, sb, s1, s2, s3, se - centred on the same `ref` as the scan - then `columns`."""
    listed = ", ".join(columns)
    rows = f"(SELECT *, {', '.join(extra)} FROM src WHERE {where})" if extra else f"src WHERE {where}"
    return (
        f"{source_sql(plan)}\nSELECT CAST(GROUPING({listed}) AS BIGINT), {sums_sql(plan, ref)}, {listed}\n"
        f"FROM {rows} GROUP BY GROUPING SETS ({', '.join('(' + ', '.join(names) + ')' for names in sets)})"
    )


def read_grouped(scan: Scan, columns: list[str], sets: list[tuple[str, ...]], rows: list[tuple]) -> list[dict[tuple, Sums]]:
    """The rows of `grouped_sql` as one table per set: (the values of the set's columns) -> Sums."""
    count = len(columns)
    place = {name: i for i, name in enumerate(columns)}
    every = (1 << count) - 1
    which = {}
    for number, names in enumerate(sets):
        bits = every
        for name in names:
            bits &= ~(1 << (count - 1 - place[name]))
        which[bits] = number
    out: list[dict[tuple, Sums]] = [{} for _ in sets]
    for row in rows:
        number = which[row[0]]
        lined_up = (None,) * ROWS + tuple(row[1:9])  # the sums where a scan row has them
        out[number][tuple(row[9 + place[name]] for name in sets[number])] = scan.sums(lined_up)
    return out
