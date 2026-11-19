"""pandas for the steps of app/ops_window.py, ops_values.py, ops_math.py, ops_dates.py, ops_text.py,
ops_units.py, ops_reshape.py (json_fields) and ops_combine.py (add_rows): emitters that register in
app/codegen_pandas.py (SPEC 33). Each writes the body of `def node(df):` into a Cell and returns
what the cell returns ("df" unless said otherwise)."""

from __future__ import annotations

from app import ops_window
from app.codegen_pandas import (
    Cell,
    NoPandas,
    _wrap,
    blank,
    col,
    dtype,
    emits,
    group_keys,
    grouped,
    present,
    py,
    q,
    sort_call,
)
from app.ops_base import StepCtx, _strings, amount, new_name, number_column, sort_keys, whole

_IN = " " * 4


# ---------------------------------------------------------------- along the rows (ops_window)


def _walked(p: dict, ctx: StepCtx, cell: Cell) -> str:
    """The frame in the order the rows are walked: `walked` when the step has an order, else df."""
    if p.get("order"):
        cell.add(f"walked = {sort_call(p['order'], ctx, cell)}")
        return "walked"
    return "df"


def _by(p: dict, ctx: StepCtx, cell: Cell, frame: str) -> str | None:
    """The partitions of the step's `by` columns as one number per row (`partition`), or None
    without groups. Blank cells are a partition of their own, blank text with them."""
    keys = group_keys(p, ctx, frame)
    if not keys:
        return None
    cell.add(f"partition = {grouped(keys, frame)}.ngroup()  # one number per partition")
    return "partition"


def _over(x: str, groups: str | None) -> str:
    """`x` grouped by the partitions, or `x` itself without them."""
    return f"{x}.groupby({groups})" if groups else x


def _new(p: dict, ctx: StepCtx, cell: Cell, value: str, default: str, after: str | None, natural: str | None) -> str:
    name = new_name(p, ctx, default)
    cell.place(name, cell.typed(value, name, natural), after)
    return "df"


_RUN = {  # fn -> (what each partition does with its values s, the type pandas gives)
    "sum": ("s.cumsum().ffill()", None),
    "min": ("s.cummin().ffill()", None),
    "max": ("s.cummax().ffill()", None),
    "product": ("s.cumprod().ffill() + 0", None),
    "avg": ("s.expanding().mean()", "DOUBLE"),
    "median": ("s.expanding().median()", "DOUBLE"),
    "count": ("s.notna().cumsum()", "BIGINT"),
    "distinct": ("(s.notna() & ~s.duplicated()).cumsum()", "BIGINT"),
}  # a blank cell adds nothing: the value so far stands next to it (ffill)


def _apply(x: str, groups: str | None, body: str) -> str:
    """`body` (written over `s`) for each partition of `x`, or for `x` as a whole."""
    if groups:
        return f"{x}.groupby({groups}).transform(lambda s: {body})"
    return body.replace("s.", f"{x}.").replace("(s)", f"({x})")


@emits("running")
def _running(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = number_column(ctx, p.get("col"))
    fn = p.get("fn", "sum")
    frame = _walked(p, ctx, cell)
    groups = _by(p, ctx, cell, frame)
    x = col(column["name"], frame)
    body, natural = _RUN["sum" if fn == "pct" else fn]
    value = _apply(x, groups, body)
    if fn == "pct":  # the running total as a share of the partition's total, 0 to 100
        cell.add(f"total = {_over(x, groups)}.transform(\"sum\")" if groups else f"total = {x}.sum()")
        guard = "total.where(total != 0)" if groups else "(total or None)"
        value = f'100 * {_wrap(value)}.astype("double[pyarrow]") / {guard}'
        natural = "DOUBLE"
    word = {"sum": "total", "avg": "average", "count": "count", "min": "lowest", "max": "highest", "pct": "pct", "median": "median", "product": "product", "distinct": "different"}[fn]
    return _new(p, ctx, cell, value, f"{column['name']}_running_{word}", column["name"], natural)


@emits("number_rows")
def _number_rows(p: dict, ctx: StepCtx, cell: Cell) -> str:
    frame = _walked(p, ctx, cell)
    groups = _by(p, ctx, cell, frame)
    value = f"{frame}.groupby({groups}).cumcount() + 1" if groups else f'pd.Series(range(1, len({frame}) + 1), index={frame}.index, dtype="int64[pyarrow]")'
    return _new(p, ctx, cell, value, "row_number", None, "BIGINT")


_ROLL = {"avg": "mean", "sum": "sum", "min": "min", "max": "max", "count": "count", "median": "median", "spread": "std"}


@emits("moving")
def _moving(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = number_column(ctx, p.get("col"))
    fn = p.get("fn", "avg")
    if p.get("span", "rows") == "time":
        raise NoPandas("A rolling window over a span of time has no pandas form yet.")
    n = whole(p, "n", "the number of rows")
    centred = bool(p.get("centre", False))
    back, ahead = (n // 2, (n - 1) // 2) if centred else (n - 1, 0)
    frame = _walked(p, ctx, cell)
    groups = _by(p, ctx, cell, frame)
    name = column["name"]
    x = col(name, frame)
    if ahead and n % 2 == 0:  # the window of the engine: n // 2 rows before, (n - 1) // 2 after
        roll = f"s.shift(-{ahead}).rolling({n}, min_periods=1).{_ROLL[fn]}()"
        cell.add(f"# {n} rows: {back} before the row, the row and {ahead} after")
    elif ahead:
        roll = f"s.rolling({n}, min_periods=1, center=True).{_ROLL[fn]}()"
    else:
        roll = f"s.rolling({n}, min_periods=1).{_ROLL[fn]}()"
    value = _apply(x, groups, roll)
    if not p.get("partial", False):  # only where all N rows are there
        if groups:
            cell.add(f"place = {frame}.groupby({groups}).cumcount()")
            cell.add(f"size = {groups}.map({groups}.value_counts())")
        else:
            cell.add(f"place = pd.Series(range(len({frame})), index={frame}.index)")
            cell.add(f"size = len({frame})")
        window = f"place >= {back}" if not ahead else f"(place >= {back}) & (size - 1 - place >= {ahead})"
        value = f"{_wrap(value)}.where({window})"
    return _new(p, ctx, cell, value, f"{name}_moving_{dict(ops_window._MOVING)[fn][1]}", name, "DOUBLE")


@emits("shift")
def _shift(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ctx.col(p.get("col"))
    fn = p.get("fn", "prev")
    frame = _walked(p, ctx, cell)
    groups = _by(p, ctx, cell, frame)
    name = column["name"]
    x = col(name, frame)
    if fn in ("prev", "next"):
        n = whole(p, "n", "the number of rows", 1)
        value = f"{_over(x, groups)}.shift({n if fn == 'prev' else -n})"
        natural = column["type"]
    else:
        n = whole(p, "n", "which row", 1) if fn == "nth" else 1
        pick = {"first": "s.iloc[0]", "last": "s.iloc[-1]", "nth": f"s.iloc[{n - 1}] if len(s) >= {n} else None"}[fn]
        if groups:
            value = f"{x}.groupby({groups}).transform(lambda s: {pick})"
        else:
            value = f"pd.Series({pick.replace('s.', x + '.').replace('len(s)', f'len({frame})')}, index={frame}.index)"
        natural = None
    return _new(p, ctx, cell, value, f"{name}_{ops_window._SHIFTS[fn]}", name, natural)


@emits("change")
def _change(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = number_column(ctx, p.get("col"))
    percent = p.get("fn", "amount") == "percent"
    n = whole(p, "n", "the number of rows", 1)
    frame = _walked(p, ctx, cell)
    groups = _by(p, ctx, cell, frame)
    name = column["name"]
    x = col(name, frame)
    cell.add(f"before = {_over(x, groups)}.shift({n})")
    if percent:
        value = f'100 * ({x}.astype("double[pyarrow]") - before) / before.where(before != 0)'
        natural = "DOUBLE"
    else:
        value = f"{x} - before"
        natural = column["type"] if column["family"] == "int" else None
    return _new(p, ctx, cell, value, f"{name}_{'pct_change' if percent else 'change'}", name, natural)


_RANK = {"share": "min", "dense": "dense", "row": "first"}


@emits("rank")
def _rank(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ctx.col(p.get("col"))
    order = "True" if p.get("dir", "desc") == "asc" else "False"
    ties = p.get("ties", "share")
    name = column["name"]
    groups = _by(p, ctx, cell, "df")
    cell.add(f"value = {_wrap(present(column))}.str.lower()  # text ranks case-insensitive" if column["family"] == "text" else f"value = {col(name)}")
    by = _over("value", groups)
    count = f'{by}.transform("count")' if groups else "pd.Series(value.count(), index=value.index)"
    if ties in _RANK:
        value = f'{by}.rank(method="{_RANK[ties]}", ascending={order})'
    elif ties == "percent":  # 0 for the first row to 100 for the last
        cell.add(f'ranks, counts = {by}.rank(method="min", ascending={order}), {count}')
        value = "100 * ((ranks - 1) / (counts - 1)).where(counts > 1, 0).where(value.notna())"
    elif ties == "cumulative":  # the share of rows at or before this one, equal values counted in
        value = f'100 * {by}.rank(method="max", ascending={order}, pct=True)'
    else:
        n = whole(p, "n", "the number of groups", 4)
        cell.helper(_NTILE)
        cell.add(f'places, counts = {by}.rank(method="first", ascending={order}), {count}')
        value = f'pd.Series([ntile(place, count, {n}) for place, count in zip(places, counts)], index=value.index, dtype="int64[pyarrow]")'
        return _new(p, ctx, cell, value, f"{name}_rank", name, "BIGINT")
    return _new(p, ctx, cell, value, f"{name}_rank", name, "DOUBLE")


_NTILE = """def ntile(place, count, n):
    \"\"\"Row `place` of `count` rows dealt into n groups numbered from 1, the bigger groups first (SQL's ntile).\"\"\"
    if pd.isna(place):
        return None
    size, more = divmod(int(count), n)
    first = int(place) - 1
    if first < more * (size + 1):
        return first // (size + 1) + 1
    return more + (first - more * (size + 1)) // size + 1"""


@emits("top_rows")
def _top_rows(p: dict, ctx: StepCtx, cell: Cell) -> str:
    order = p.get("order")
    if order is None:  # a recipe saved before the step took several keys: top = largest
        first = ctx.col(p.get("col"))
        order = [{"col": first["name"], "dir": "desc" if p.get("which", "top") == "top" else "asc"}]
    sort_keys(order, ctx)
    first = ctx.col(order[0].get("col"))
    n = whole(p, "n", "the number of rows")
    cell.add(f"walked = {sort_call(order, ctx, cell, 'df[~' + _wrap(blank(first)) + ']')}  # a blank first key is never kept")
    groups = _by(p, ctx, cell, "walked")
    cell.add(f"kept = walked.groupby({groups}).head({n})" if groups else f"kept = walked.head({n})")
    return "df[df.index.isin(kept.index)]"


_GROUP_FN = {"sum": "sum", "avg": "mean", "count": "count", "min": "min", "max": "max", "median": "median"}


@emits("share")
def _share(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = number_column(ctx, p.get("col"))
    fn = p.get("fn", "percent")
    name = column["name"]
    x = col(name)
    groups = _by(p, ctx, cell, "df")

    def whole_group(call: str) -> str:
        extra = ", min_count=1" if call == "sum" else ""
        if groups:
            return f"{x}.groupby({groups}).transform({q(call)}{extra})"
        return f"pd.Series({x}.{call}({extra[2:]}), index=df.index)"

    if fn in _GROUP_FN:
        word = dict(ops_window._WHOLE_GROUP)[fn][1]
        return _new(p, ctx, cell, whole_group(_GROUP_FN[fn]), f"{name}_group_{word}", name, None)
    if fn == "percent":
        cell.add(f"total = {whole_group('sum')}")
        value = f'100 * {x}.astype("double[pyarrow]") / total.where(total != 0)'
        return _new(p, ctx, cell, value, f"{name}_pct_of_total", name, "DOUBLE")
    return _new(p, ctx, cell, f"{x} - {whole_group('mean')}", f"{name}_vs_average", name, "DOUBLE")


def _stats(groups: str | None, *calls: str) -> str:
    """Statistics of x for each partition (next to every row), or of the whole column."""
    return ", ".join(f"x.groupby({groups}).transform({call if call.startswith('lambda') else q(call)})" if groups else (f"x.{call}()" if not call.startswith("lambda") else f"({call})(x)") for call in calls)


@emits("scale")
def _scale(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = number_column(ctx, p.get("col"))
    spread = p.get("how", "range") == "spread"
    name = column["name"]
    groups = _by(p, ctx, cell, "df")
    cell.add(f'x = {col(name)}.astype("double[pyarrow]")')
    if spread:
        cell.add(f"mean, spread = {_stats(groups, 'mean', 'std')}")
        value = "(x - mean) / spread.where(spread != 0)" if groups else "(x - mean) / (spread or None)"
    else:
        cell.add(f"low, high = {_stats(groups, 'min', 'max')}")
        value = "(x - low) / (high - low).where(high != low)" if groups else "(x - low) / ((high - low) or None)"
    return _new(p, ctx, cell, value, f"{name}_{'spreads' if spread else 'scaled'}", name, "DOUBLE")


@emits("flag_unusual")
def _flag_unusual(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = number_column(ctx, p.get("col"))
    how = p.get("how", "spread")
    k = amount(p, "k", "how many spreads", 3)
    name = column["name"]
    groups = _by(p, ctx, cell, "df")
    cell.add(f'x = {col(name)}.astype("double[pyarrow]")')
    if how == "spread":
        cell.add(f"mean, spread = {_stats(groups, 'mean', 'std')}")
        far = f"(x - mean).abs() > {py(k)} * spread"
    else:
        cell.add(f"low, high = {_stats(groups, 'lambda s: s.quantile(0.25)', 'lambda s: s.quantile(0.75)')}")
        fence = ops_window.FENCE
        far = f"(x < low - {fence} * (high - low)) | (x > high + {fence} * (high - low))"
    value = f"({far}).fillna(False).where(x.notna())"
    return _new(p, ctx, cell, value, f"{name}_unusual", name, None)


@emits("sample")
def _sample(p: dict, ctx: StepCtx, cell: Cell) -> str:
    how = p.get("how", "rows")
    seed = whole(p, "seed", "the seed", 1, low=0)
    cell.need("import hashlib")
    cell.add(f'shuffled = df.index.map(lambda rid: hashlib.md5(f"{{rid}}:{seed}".encode()).hexdigest())  # the same rows every time')
    cell.add('walked = df.iloc[shuffled.argsort(kind="stable")]')
    groups = _by(p, ctx, cell, "walked")
    if how == "rows":
        n = whole(p, "n", "the number of rows")
        cell.add(f"kept = walked.groupby({groups}).head({n})" if groups else f"kept = walked.head({n})")
    else:
        share = amount(p, "n", "the % of rows to keep")
        cell.need("import numpy as np")
        if groups:
            cell.add(f"place, size = walked.groupby({groups}).cumcount(), {groups}.map({groups}.value_counts())")
            cell.add(f"kept = walked[place < np.floor(size * {py(float(share))} / 100 + 0.5)]")
        else:
            cell.add(f"kept = walked.head(int(np.floor(len(walked) * {py(float(share))} / 100 + 0.5)))")
    return "df[df.index.isin(kept.index)]"


@emits("keep_frequent")
def _keep_frequent(p: dict, ctx: StepCtx, cell: Cell) -> str:
    column = ctx.col(p.get("col"))
    n = whole(p, "n", "the number of values")
    name = column["name"]
    cell.add(f"counts = {col(name)}[~{_wrap(blank(column))}].value_counts()")
    cell.add(f'top = counts.sort_index().sort_values(ascending=False, kind="stable").head({n}).index  # of equally common values, the smaller first')
    return f"df[{col(name)}.isin(top)]"


del _strings, dtype
