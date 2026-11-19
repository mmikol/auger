"""Steps that look at neighbouring rows or at whole groups (SPEC 15.1).

Each adds one column, except the three that keep some rows (top_rows, sample, keep_frequent).
"Within groups of" (`by`) restarts the calculation for every combination of those columns, the
blank cells being a group of their own; "ordered by" (`order`) is the order the rows are walked in, the table's
own order when left out and always its tie-break. A blank cell gives a blank result and never
counts towards a total, an average or a rank.

    running        running total / average / count / lowest / highest / median / product / different values / %
    moving         average / total / lowest / highest / count / median / spread over the last N rows, or over
                   a span of time (the last 7 days), looking back or centred on the row
    number_rows    1, 2, 3 ... down the rows
    rank           1 = largest or smallest; or as a % from 0 to 100, as the % of rows so far, or as N equal groups
    top_rows       the N largest or smallest rows
    shift          the value N rows back or ahead, or of the first / last / Nth row of the group
    change         amount or % against N rows back
    share          % of the total, minus the average, or the group's total / average / count / lowest /
                   highest / median next to every row
    scale          0 to 1, or spreads from the average
    flag_unusual   true / false: far from the rest       sample      N rows or a %, the same every time
    keep_frequent  rows whose value is among the N most common

Percentages are 0 to 100. The spread is the sample one (n - 1); quartiles are interpolated.
"""

from __future__ import annotations

from app.errors import UserError
from app.ops_base import (
    StepCtx,
    _choice,
    _mapped,
    _op,
    _strings,
    _with_new,
    _words,
    amount,
    new_name,
    number_column,
    present,
    sort_keys,
    whole,
    within,
)
from app.sqlutil import ORD, RID, blank_sql, listing, lit, qi

_DATES = ("date", "datetime")


def _groups(p: dict, ctx: StepCtx, *more: str) -> str:
    """"PARTITION BY ... " for the step's `by` columns (and any further keys), or nothing."""
    keys = [present(ctx.col(name)) for name in _strings(p["by"], "column")] if p.get("by") else []
    keys += more
    return f"PARTITION BY {', '.join(keys)} " if keys else ""


def _ordered(p: dict, ctx: StepCtx) -> str:
    keys = sort_keys(p["order"], ctx) if p.get("order") else []
    return f"ORDER BY {', '.join([*keys, ORD])}"


def _walk(p: dict) -> str:
    """The end of a sentence for a step that walks the rows in an order."""
    return f", order by {listing([item['col'] for item in p['order']])}" if p.get("order") else ""


def _double(column: dict) -> str:
    return f"CAST({qi(column['name'])} AS DOUBLE)"


def _sortable(column: dict) -> str:
    """A column's value to rank by: text without regard to capitals, blank text as no value."""
    return f"lower({present(column)})" if column["family"] == "text" else qi(column["name"])


# ---------------------------------------------------------------- along the rows

_RUNNING = {
    "sum": ("sum({})", "total"), "avg": ("avg({})", "average"), "count": ("count({})", "count"),
    "min": ("min({})", "lowest"), "max": ("max({})", "highest"), "pct": ("sum({})", "%"),
    "median": ("median({})", "median"), "product": ("product({})", "product"), "distinct": ("count(DISTINCT {})", "different values"),
}  # fmt: skip


@_op("running")
def _running(p: dict, ctx: StepCtx) -> str:
    column = number_column(ctx, p.get("col"))
    call, word = _RUNNING[_choice(p, "fn", tuple(_RUNNING), "sum")]
    groups = _groups(p, ctx)
    value = f"{call.format(qi(column['name']))} OVER ({groups}{_ordered(p, ctx)} ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)"
    if word == "%":  # the running total as a share of the group's total, 0 to 100
        value = f"100 * CAST({value} AS DOUBLE) / nullif(sum({qi(column['name'])}) OVER ({groups.rstrip()}), 0)"
    if word == "product":  # 0 times a negative number is "-0" to the database: adding 0 makes it 0
        value = f"({value}) + 0"
    name = new_name(p, ctx, f"{column['name']}_running_{ {'%': 'pct', 'different values': 'different'}.get(word, word)}")
    return _with_new(ctx, [(value, name)], after=column["name"])


_RUNNING_SAID = {
    "sum": "sum", "avg": "mean", "count": "count", "min": "min", "max": "max", "pct": "percent of total",
    "median": "median", "product": "product", "distinct": "count distinct",
}  # fmt: skip


@_words("running")
def _say_running(p: dict) -> str:
    return f"Cumulative {_RUNNING_SAID[p.get('fn', 'sum')]} of {p['col']}{within(p)}{_walk(p)}"


@_op("number_rows")
def _number_rows(p: dict, ctx: StepCtx) -> str:
    """1, 2, 3 ... in the table's order or the one given, starting again in every group."""
    value = f"row_number() OVER ({_groups(p, ctx)}{_ordered(p, ctx)})"
    return _with_new(ctx, [(value, new_name(p, ctx, "row_number"))])


@_words("number_rows")
def _say_number_rows(p: dict) -> str:
    return f"Row number{within(p)}{_walk(p)}"


_MOVING = {
    "avg": ("avg({})", "average"), "sum": ("sum({})", "total"), "min": ("min({})", "lowest"), "max": ("max({})", "highest"),
    "count": ("count({})", "count"), "median": ("median({})", "median"), "spread": ("stddev_samp({})", "spread"),
}  # fmt: skip
_SPANS = {"minutes": "MINUTE", "hours": "HOUR", "days": "DAY", "weeks": "WEEK", "months": "MONTH"}
_TICK = "INTERVAL 1 MICROSECOND"  # the smallest step of time: what keeps the far end of a span of time out of it


def _clock(p: dict, ctx: StepCtx) -> tuple[dict, str]:
    """The one date column a span of time is measured along, and its moment as SQL."""
    order = p.get("order")
    if not isinstance(order, list) or len(order) != 1 or not isinstance(order[0], dict):
        raise UserError("A span of time needs one date to order by.", 'Pick one date in "Order by".')
    column = ctx.col(order[0].get("col"))
    if column["family"] not in _DATES:
        raise UserError(f'"{column["name"]}" is not a date.', "Order by a date column, or count in rows.")
    return column, f"CAST({qi(column['name'])} AS TIMESTAMP)"


def _moving_rows(p: dict, ctx: StepCtx, n: int) -> tuple[str, str]:
    """(the frame of N rows, SQL that is true where all N rows are there)."""
    back, ahead = (n // 2, (n - 1) // 2) if p.get("centre", False) else (n - 1, 0)
    over = f"OVER ({_groups(p, ctx)}{_ordered(p, ctx)} ROWS BETWEEN {back} PRECEDING AND {ahead} FOLLOWING)"
    return over, f"count(*) {over} = {n}"


def _moving_time(p: dict, ctx: StepCtx, n: int) -> tuple[str, str]:
    """(the frame of a span of time, SQL that is true where the group's dates cover all of it).

    The span ends at the row's own moment and holds that moment; the moment exactly one span
    earlier is outside it, so 7 days on daily rows are 7 rows. Centred, half the span lies
    before the row and half after. Rows of the same moment are all in. The span always looks
    back in time, whichever way the date is ordered."""
    column, moment = _clock(p, ctx)
    unit = _SPANS[_choice(p, "unit", tuple(_SPANS), "days")]
    span = f"INTERVAL {n} {unit}"
    back, ahead = (f"({span} / 2)", f"({span} / 2)") if p.get("centre", False) else (span, None)
    groups = _groups(p, ctx)
    frame = f"RANGE BETWEEN ({back} - {_TICK}) PRECEDING AND {ahead + ' FOLLOWING' if ahead else 'CURRENT ROW'}"
    over = f"OVER ({groups}ORDER BY {moment} ASC NULLS LAST {frame})"
    whole_group = f"OVER ({groups.rstrip()})"
    day = column["family"] == "date"  # a date stands for its whole day
    first = f"date_trunc('day', {moment} - {back}) + INTERVAL 1 DAY" if day else f"{moment} - {back} + {_TICK}"
    covered = f"min({moment}) {whole_group} <= {first}"
    if ahead:
        last = f"date_trunc('day', {moment} + {ahead})" if day else f"{moment} + {ahead}"
        covered += f" AND max({moment}) {whole_group} >= {last}"
    return over, covered


@_op("moving")
def _moving(p: dict, ctx: StepCtx) -> str:
    """Over N rows, or over a span of time along one date. Blank until the N rows (the whole span)
    are there, unless `partial` asks for a value from what there is; blank cells inside are
    skipped. A row whose date is blank gets no value over a span of time."""
    column = number_column(ctx, p.get("col"))
    call, word = _MOVING[_choice(p, "fn", tuple(_MOVING), "avg")]
    timed = _choice(p, "span", ("rows", "time"), "rows") == "time"
    _choice(p, "unit", tuple(_SPANS), "days")
    n = whole(p, "n", "the number of days, hours ..." if timed else "the number of rows")
    over, full = _moving_time(p, ctx, n) if timed else _moving_rows(p, ctx, n)
    value = f"{call.format(qi(column['name']))} {over}"
    if not p.get("partial", False):
        value = f"CASE WHEN {full} THEN {value} END"
    if timed:
        value = f"CASE WHEN {_clock(p, ctx)[1]} IS NOT NULL THEN {value} END"
    return _with_new(ctx, [(value, new_name(p, ctx, f"{column['name']}_moving_{word}"))], after=column["name"])


_MOVING_SAID = {"avg": "mean", "sum": "sum", "min": "min", "max": "max", "count": "count", "median": "median", "spread": "std dev"}


@_words("moving")
def _say_moving(p: dict) -> str:
    over = f"{p['n']} {p.get('unit', 'days')}" if p.get("span") == "time" else f"{p['n']} rows"
    centred = ", centered" if p.get("centre") else ""
    return f"Rolling {_MOVING_SAID[p.get('fn', 'avg')]} of {p['col']} over {over}{centred}{within(p)}{_walk(p)}"


_WHOLE = "ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING"
_SHIFTS = {"prev": "previous", "next": "next", "first": "first", "last": "last", "nth": "nth"}  # the end of the made-up name


@_op("shift")
def _shift(p: dict, ctx: StepCtx) -> str:
    """The value N rows back or ahead; or the value of the group's first, last or Nth row in the
    order given, next to every row of the group (blank when that row's cell is blank, or when
    the group has fewer than N rows)."""
    column = ctx.col(p.get("col"))
    fn = _choice(p, "fn", tuple(_SHIFTS), "prev")
    ref, window = qi(column["name"]), f"{_groups(p, ctx)}{_ordered(p, ctx)}"
    if fn in ("prev", "next"):
        n = whole(p, "n", "the number of rows", 1)
        value = f"{'lag' if fn == 'prev' else 'lead'}({ref}, {n}) OVER ({window})"
    elif fn == "nth":
        value = f"nth_value({ref}, {whole(p, 'n', 'which row', 1)}) OVER ({window} {_WHOLE})"
    else:
        value = f"{fn}_value({ref}) OVER ({window} {_WHOLE})"
    return _with_new(ctx, [(value, new_name(p, ctx, f"{column['name']}_{_SHIFTS[fn]}"))], after=column["name"])


@_words("shift")
def _say_shift(p: dict) -> str:
    n, fn = p.get("n", 1), p.get("fn", "prev")
    if fn in ("first", "last"):
        return f"{fn.capitalize()} value of {p['col']}{within(p)}{_walk(p)}"
    if fn == "nth":
        return f"Nth value ({n}) of {p['col']}{within(p)}{_walk(p)}"
    return f"{'Lag' if fn == 'prev' else 'Lead'} {p['col']} by {n}{within(p)}{_walk(p)}"


@_op("change")
def _change(p: dict, ctx: StepCtx) -> str:
    """Against a blank or missing earlier row the change is blank; a % against 0 is blank too."""
    column = number_column(ctx, p.get("col"))
    percent = _choice(p, "fn", ("amount", "percent"), "amount") == "percent"
    n = whole(p, "n", "the number of rows", 1)
    ref = qi(column["name"])
    before = f"lag({ref}, {n}) OVER ({_groups(p, ctx)}{_ordered(p, ctx)})"
    value = f"100 * ({_double(column)} - {before}) / nullif({before}, 0)" if percent else f"{ref} - {before}"
    name = new_name(p, ctx, f"{column['name']}_{'pct_change' if percent else 'change'}")
    return _with_new(ctx, [(value, name)], after=column["name"])


@_words("change")
def _say_change(p: dict) -> str:
    n = p.get("n", 1)
    return f"{'Percent change' if p.get('fn') == 'percent' else 'Difference'} of {p['col']}, periods {n}{within(p)}{_walk(p)}"


# ---------------------------------------------------------------- against the group

_RANKS = {
    "share": "rank()", "dense": "dense_rank()", "row": "row_number()",
    "percent": "100 * percent_rank()", "cumulative": "100 * cume_dist()", "groups": "ntile({})",
}  # fmt: skip


@_op("rank")
def _rank(p: dict, ctx: StepCtx) -> str:
    """Blank cells get no rank and take none. Equal values share a rank; numbered row by row, the
    earlier row comes first. As a %: 0 for the first row to 100 for the last (0 when there is one
    row). % of rows so far: the share of the rows that come at or before this one, equal values
    counted in. N equal groups: the rows in order, dealt into N groups numbered from 1, the
    earlier row of equal values first; with fewer rows than groups the last groups stay empty."""
    column = ctx.col(p.get("col"))
    direction = "DESC" if _choice(p, "dir", ("desc", "asc"), "desc") == "desc" else "ASC"
    ties = _choice(p, "ties", tuple(_RANKS), "share")
    call = _RANKS[ties].format(whole(p, "n", "the number of groups", 4)) if ties == "groups" else _RANKS[ties]
    blank = blank_sql(qi(column["name"]), column["family"])
    order = f"{_sortable(column)} {direction}" + (f", {ORD}" if ties in ("row", "groups") else "")
    value = f"CASE WHEN {blank} THEN NULL ELSE {call} OVER ({_groups(p, ctx, blank)}ORDER BY {order}) END"
    return _with_new(ctx, [(value, new_name(p, ctx, f"{column['name']}_rank"))], after=column["name"])


@_words("rank")
def _say_rank(p: dict) -> str:
    how = {
        "dense": "Dense rank by", "row": "Row number by", "percent": "Percent rank by", "cumulative": "Cumulative distribution of",
        "groups": f"Ntile {p.get('n', 4)} by",
    }.get(p.get("ties"), "Rank by")  # fmt: skip
    return f"{how} {p['col']}{'' if p.get('dir') == 'asc' else ' desc'}{within(p)}"


@_op("top_rows")
def _top_rows(p: dict, ctx: StepCtx) -> str:
    """The first `n` rows in the order of `order` (several sort keys, each up or down), per group.
    Rows with a blank in the first sort column are never kept. Of equal rows, the earlier one wins.
    A recipe saved before the step took several keys holds `col` and `which` (top = largest)."""
    order = p.get("order")
    if order is None:
        column = ctx.col(p.get("col"))
        keys = [f"{_sortable(column)} {'DESC' if _choice(p, 'which', ('top', 'bottom'), 'top') == 'top' else 'ASC'}"]
    else:
        keys = sort_keys(order, ctx)
        column = ctx.col(order[0].get("col"))
    n = whole(p, "n", "the number of rows")
    filled = f"NOT {blank_sql(qi(column['name']), column['family'])}"
    numbered = f"row_number() OVER ({_groups(p, ctx)}ORDER BY {', '.join(keys)}, {ORD})"
    return f"{_mapped(ctx, {}, filled)} QUALIFY {numbered} <= {n}"


@_words("top_rows")
def _say_top_rows(p: dict) -> str:
    n, order = p["n"], p.get("order")
    if order is None:  # saved before the step took several keys: top = largest
        order = [{"col": p["col"], "dir": "asc" if p.get("which") == "bottom" else "desc"}]
    by = ", ".join(f"{key['col']} {'desc' if key.get('dir') == 'desc' else 'asc'}" for key in order)
    return f"Top {n} by {by}{within(p)}"


_WHOLE_GROUP = {
    "sum": ("sum({})", "total"), "avg": ("avg({})", "average"), "count": ("count({})", "count"),
    "min": ("min({})", "lowest"), "max": ("max({})", "highest"), "median": ("median({})", "median"),
}  # fmt: skip


@_op("share")
def _share(p: dict, ctx: StepCtx) -> str:
    """% of the total, the value minus the average, or one number about the whole group written
    next to every one of its rows (also the rows whose own cell is blank)."""
    column = number_column(ctx, p.get("col"))
    fn = _choice(p, "fn", ("percent", "diff", *_WHOLE_GROUP), "percent")
    over, ref = f"OVER ({_groups(p, ctx).rstrip()})", qi(column["name"])
    if fn in _WHOLE_GROUP:
        call, word = _WHOLE_GROUP[fn]
        return _with_new(ctx, [(f"{call.format(ref)} {over}", new_name(p, ctx, f"{column['name']}_group_{word}"))], after=column["name"])
    percent = fn == "percent"
    value = f"100 * {_double(column)} / nullif(sum({ref}) {over}, 0)" if percent else f"{ref} - avg({ref}) {over}"
    name = new_name(p, ctx, f"{column['name']}_{'pct_of_total' if percent else 'vs_average'}")
    return _with_new(ctx, [(value, name)], after=column["name"])


@_words("share")
def _say_share(p: dict) -> str:
    if p.get("fn") == "diff":
        return f"Deviation from mean of {p['col']}{within(p)}"
    if p.get("fn") in _WHOLE_GROUP:
        said = {"sum": "sum", "avg": "mean", "count": "count", "min": "min", "max": "max", "median": "median"}[p["fn"]]
        return f"Group {said} of {p['col']}{within(p)}"
    return f"Percent of total of {p['col']}{within(p)}"


@_op("scale")
def _scale(p: dict, ctx: StepCtx) -> str:
    """Blank where every value of the group is the same (there is nothing to scale by)."""
    column = number_column(ctx, p.get("col"))
    spread = _choice(p, "how", ("range", "spread"), "range") == "spread"
    over, x = f"OVER ({_groups(p, ctx).rstrip()})", _double(column)
    if spread:
        value = f"({x} - avg({x}) {over}) / nullif(stddev_samp({x}) {over}, 0)"
    else:
        value = f"({x} - min({x}) {over}) / nullif(max({x}) {over} - min({x}) {over}, 0)"
    name = new_name(p, ctx, f"{column['name']}_{'spreads' if spread else 'scaled'}")
    return _with_new(ctx, [(value, name)], after=column["name"])


@_words("scale")
def _say_scale(p: dict) -> str:
    return f"Normalize {p['col']}: {'z-score' if p.get('how') == 'spread' else 'min-max'}{within(p)}"


FENCE = 1.5  # how many middle-half widths beyond the quarter points a value must lie to be flagged


@_op("flag_unusual")
def _flag_unusual(p: dict, ctx: StepCtx) -> str:
    """True / false; blank for a blank cell. A group too small or too even to have a spread flags nothing."""
    column = number_column(ctx, p.get("col"))
    how = _choice(p, "how", ("spread", "fence"), "spread")
    k = amount(p, "k", "how many spreads", 3)
    if k <= 0:
        raise UserError("The number of spreads must be more than 0.")
    over, x = f"OVER ({_groups(p, ctx).rstrip()})", _double(column)
    if how == "spread":
        far = f"abs({x} - avg({x}) {over}) > {lit(k)} * stddev_samp({x}) {over}"
    else:
        low, high = f"quantile_cont({x}, 0.25) {over}", f"quantile_cont({x}, 0.75) {over}"
        far = f"({x} < {low} - {FENCE} * ({high} - {low}) OR {x} > {high} + {FENCE} * ({high} - {low}))"
    value = f"CASE WHEN {x} IS NULL THEN NULL ELSE coalesce({far}, false) END"
    return _with_new(ctx, [(value, new_name(p, ctx, f"{column['name']}_unusual"))], after=column["name"])


@_words("flag_unusual")
def _say_flag_unusual(p: dict) -> str:
    if p.get("how") == "fence":
        return f"Flag outliers in {p['col']}: IQR{within(p)}"
    return f"Flag outliers in {p['col']}: z-score over {p.get('k', 3)}{within(p)}"


# ---------------------------------------------------------------- keeping some rows


def _seed(p: dict) -> int:
    return whole(p, "seed", "the seed", 1, low=0)


@_op("sample")
def _sample(p: dict, ctx: StepCtx) -> str:
    """The rows are shuffled by their identity and the seed, so the same rows come back every
    time, whatever else changes. A % keeps that share of each group, rounded to whole rows."""
    how = _choice(p, "how", ("rows", "percent"), "rows")
    shuffled = f"ORDER BY md5({RID} || {lit(':' + str(_seed(p)))}), {ORD}"
    groups = _groups(p, ctx)
    numbered = f"row_number() OVER ({groups}{shuffled})"
    if how == "rows":
        return f"{_mapped(ctx, {})} QUALIFY {numbered} <= {whole(p, 'n', 'the number of rows')}"
    share = amount(p, "n", "the % of rows to keep")
    if not 0 < share <= 100:
        raise UserError("The % of rows to keep must be more than 0 and at most 100.")
    return f"{_mapped(ctx, {})} QUALIFY {numbered} <= floor(count(*) OVER ({groups.rstrip()}) * {lit(float(share))} / 100 + 0.5)"


@_words("sample")
def _say_sample(p: dict) -> str:
    size = f"{p['n']}%" if p.get("how") == "percent" else f"{p['n']} rows"
    return f"Sample {size}{within(p)}"


@_op("keep_frequent")
def _keep_frequent(p: dict, ctx: StepCtx) -> str:
    """Blank is not a value here. Of equally common values, the smaller comes first."""
    column = ctx.col(p.get("col"))
    n = whole(p, "n", "the number of values")
    ref = qi(column["name"])
    filled = f"NOT {blank_sql(ref, column['family'])}"
    top = f"SELECT {ref} FROM {ctx.src} WHERE {filled} GROUP BY {ref} ORDER BY count(*) DESC, {ref} LIMIT {n}"
    return _mapped(ctx, {}, f"{ref} IN ({top})")


@_words("keep_frequent")
def _say_keep_frequent(p: dict) -> str:
    return f"Most frequent {p['n']} of {p['col']}"
