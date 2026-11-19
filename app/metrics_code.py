"""The code of a Metric view (SPEC 45.4; agent metric, 2026-11-18): what the Map shows for it, read only, and how
script.py / script.sql end on it when asked for that node.

    pandas   `def node(df)` that returns a pd.Series of the metrics, one plain pandas line each: len(df),
             df["units"].sum(), df["price"].quantile(0.25) ...; a condition is `rows = df[mask]` through the formula
             translator (app/codegen_formula.py); a formula over aggregates works out each aggregate on the rows, then
             the formula over them (`parts`), so it gives what DuckDB gives
    SQL      one SELECT of the aggregates FROM input, plain (SPEC 35.8: no hidden name; the order of the rows, which
             First / Last / List read, is `row_no`)

A metric that cannot be worked out (no column picked, a column that is not there) is a comment line naming why, and
is left out of the code; a metric that has no pandas form makes the pandas cell raise NotImplementedError naming it
(the SQL cell has it).

    step_pandas(step, columns, table, recipe=None) -> (code, "view" | "none")
    step_sql(step, columns, table, recipe=None, source="input") -> (code, "view" | "none")
    pandas_end(case, nid, sid, frame) -> (block, tail lines)     the end of script.py: the metrics of that view
    sql_end(case, nid, sid, source) -> text                      the end of script.sql: the SELECT of that view
    is_metric(step) -> bool
"""

from __future__ import annotations

from typing import Any

import duckdb

from app import codegen_formula as cf
from app import codegen_pandas_tables as cpt
from app import measures, metrics, sqlplain, steps
from app.errors import UserError
from app.sqlutil import ORD, find_column, norm, qi

_IN = " " * 4
_POSITION = "row_no"
_AGGREGATES: frozenset[str] | None = None


def is_metric(step: dict | None) -> bool:
    return bool(step) and step.get("op") == steps.VIEW and (step.get("params") or {}).get("type") == "metric"


def check_at(case: Any, nid: str, sid: str) -> dict:
    """The Metric view `sid` of the table `nid`; NotFound for a step that is not there, UserError for another step."""
    from app import nodes

    step = steps.get_step(nodes.get_node(case.recipe, nid), sid)
    if not is_metric(step):
        raise UserError("That node is not a Metric view.", "A script ends on a Metric view or on the whole table.")
    return step


def _said(step: dict) -> str:
    return " ".join(str(steps.describe(step)).split())


def _spec(step: dict) -> dict:
    try:
        return metrics.clean_spec((step.get("params") or {}).get("spec"))
    except UserError:
        return {"metrics": []}


# ---------------------------------------------------------------- SQL


def _one_line(text: str) -> bool:
    return "\n" not in text and "--" not in text and "/*" not in text


def _metric_sql(metric: dict, columns: list[dict], table: str, recipe: dict | None) -> str:
    """The aggregate of one metric as the SQL cell writes it: the formula as typed when it fits on one line."""
    sql = metrics.metric_sql(metric, columns, table, recipe)  # the engine's own checks and SQL
    text = (metric.get("formula") or "").strip()
    if "formula" in metric and _one_line(text):
        return metrics.filled(text, recipe)
    if metric.get("where") and _one_line(metric["where"]):
        return measures.part_sql(metrics.part_of(metric), columns, table, f"({metrics.filled(metric['where'], recipe)})")
    return sql


def _numbered(text: str, columns: list[dict]) -> tuple[str, str | None]:
    """The SELECT list with the hidden order written as a plain row number (None when it is not read)."""
    listed = sqlplain.tokens(text)
    if listed is None or not any(kind in ("w", "q") and sqlplain._name([kind, value]) == ORD for kind, value in listed):
        return text, None
    taken = {norm(column["name"]) for column in columns}
    name, number = _POSITION, 2
    while norm(name) in taken:
        name, number = f"{_POSITION}_{number}", number + 1
    swapped = [[kind, name if kind in ("w", "q") and sqlplain._name([kind, value]) == ORD else value] for kind, value in listed]
    return sqlplain.text(swapped), name


def _unbound(sql: str, columns: list[dict], recipe: dict | None) -> None:
    """UserError when an aggregate does not bind over a table of these columns (a formula that names a column
    that is not there, or one outside an aggregate), asked of DuckDB on an empty table of the same types."""
    from app.sqlutil import db_error

    with cf._lock:
        empty = cf._table(columns)
        db = cf._db()
        for name, (args, body) in functions_of(recipe).items():
            try:
                db.execute(f"CREATE OR REPLACE TEMP MACRO {qi(name)}({', '.join(qi(arg) for arg in args)}) AS ({body})")
            except duckdb.Error:
                continue
        try:
            db.execute(f"DESCRIBE SELECT count(*), {sql} FROM {empty}").fetchall()
        except duckdb.Error as exc:
            raise db_error(exc, "The formula") from None


def functions_of(recipe: dict | None) -> dict:
    from app import functions

    return functions.definitions(recipe) if recipe else {}


def _select(spec: dict, columns: list[dict], table: str, recipe: dict | None, source: str) -> tuple[list[str], str | None]:
    """(comment lines of the metrics that cannot be worked out, the SELECT of the others or None)."""
    shown = metrics.names(spec)
    notes, items = [], []
    for name, metric in zip(shown, spec["metrics"]):
        try:
            sql = _metric_sql(metric, columns, table, recipe)
            if "formula" in metric:
                _unbound(sql, columns, recipe)
            items.append(f"{sql} AS {qi(name)}")
        except UserError as exc:
            notes.append(f"-- {name}: {' '.join(exc.message.split())}")
    if not items:
        return notes, None
    body, position = _numbered((",\n" + _IN).join(items), columns)
    reads = f"(SELECT *, row_number() OVER () AS {position} FROM {source})" if position else source
    return notes, f"SELECT\n{_IN}{body}\nFROM {reads}"


def step_sql(step: dict, columns: list[dict], table: str, recipe: dict | None = None, source: str = "input") -> tuple[str, str]:
    """(the SQL of a Metric view, how): one SELECT of its aggregates over the rows that flow into it."""
    notes, select = _select(_spec(step), columns, table, recipe, source)
    head = [f"-- {_said(step)}: {', '.join(metrics.names(_spec(step))) or 'no metrics'}", *notes]
    if select is None:
        return "\n".join(head) + "\n", "none"
    return "\n".join([*head, select]) + "\n", "view"


def sql_end(case: Any, nid: str, sid: str, source: str) -> str:
    """The last statement of script.sql when it is asked for a Metric view: its SELECT over `source`."""
    from app import engine, nodes

    node = nodes.get_node(case.recipe, nid)
    step = check_at(case, nid, sid)
    columns = engine.columns_at(case, nid, sid)
    notes, select = _select(_spec(step), columns, node["name"], case.recipe, source)
    if select is None:
        raise UserError("The Metric view has no metric that can be worked out.")
    return "\n".join([f"-- {_said(step)}", *notes, select]) + ";\n"


# ---------------------------------------------------------------- pandas


def _aggregates() -> frozenset[str]:
    """The names of DuckDB's aggregate functions, asked of DuckDB itself."""
    global _AGGREGATES
    if _AGGREGATES is None:
        listed = cf._query("SELECT DISTINCT lower(function_name) FROM duckdb_functions() WHERE function_type = 'aggregate'")
        _AGGREGATES = frozenset(row[0] for row in listed) | {"count_star"}
    return _AGGREGATES


class _Code:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.helpers: list[str] = []

    def helper(self, *texts: str) -> None:
        for text in texts:
            if text not in self.helpers:
                self.helpers.append(text)

    def formula(self, expr: str, columns: list[dict], frame: str, recipe: dict | None, mask: bool = False) -> str:
        found = (cf.condition if mask else cf.to_pandas)(expr, columns, frame, recipe)
        self.helper(*found.helpers)
        return found.code


def _column(columns: list[dict], name: Any, table: str) -> dict:
    found = find_column(columns, name)
    if found is None:
        raise UserError("Pick a column to calculate with.") if not name else UserError(f'The column "{name}" no longer exists in {table}.')
    return found


def _aggregation(code: _Code, number: int, metric: dict, columns: list[dict], table: str, frame: str) -> str:
    """One aggregation metric as a pandas value over `frame`; lines it needs go into `code`."""
    part = metrics.part_of(metric)
    measures.part_sql(part, columns, table)  # the same refusals as the engine (a text column summed ...)
    agg = part["agg"]
    if agg == "count" and not part.get("col"):
        return f"len({frame})"
    column = _column(columns, part["col"], table)
    raw = cpt.col(column["name"], frame)
    value = cpt._present(column, frame)
    if agg in ("min", "max"):
        return f"{raw}.{agg}()"
    simple = {"sum": "sum()", "count": "count()", "count_distinct": "nunique()", "avg": "mean()", "median": "median()", "stddev": "std()", "var": "var()"}
    if agg in simple:
        return f"{cf._wrap(value)}.{simple[agg]}"
    if agg in ("p90", "pct"):
        share = 0.9 if agg == "p90" else measures.percent_of(part) / 100
        return f"{cf._wrap(value)}.astype(\"float64\").quantile({share!r})"
    held = f"v{number}"
    if agg in ("product", "first", "last", "mode", "list", "list_distinct"):
        code.lines.append(f"{held} = {value}" + (".dropna()" if agg in ("first", "last", "list", "list_distinct") else ""))
        if agg == "product":
            return f"{held}.prod() if {held}.notna().any() else None"
        if agg in ("first", "last"):
            return f"{held}.iloc[{0 if agg == 'first' else -1}] if len({held}) else None"
        if agg == "mode":
            return f"{held}.value_counts().sort_index(kind=\"stable\").idxmax() if {held}.notna().any() else None"
        code.helper(*cf.kit.source(["text_of"]))
        separator = cf.q(part.get("sep") or measures.SEP)
        if agg == "list":
            return f"{separator}.join(text_of(value) for value in {held}) if len({held}) else None"
        return f"{separator}.join(text_of(value) for value in sorted({held}.unique())) if len({held}) else None"
    other = _column(columns, part.get(measures.OTHER_COLUMN[agg]), table)
    second = f"w{number}"
    code.lines += [f"{held} = {value}", f"{second} = {cpt._present(other, frame)}"]
    if agg == "wavg":
        code.lines.append(f"both{number} = {held}.notna() & {second}.notna()")
        return (f"({held}.astype(\"float64\") * {second}.astype(\"float64\"))[both{number}].sum() / "
                f"({second}.astype(\"float64\")[both{number}].sum() or float(\"nan\"))")
    if agg in ("at_max", "at_min"):
        return f"{held}.loc[{second}.{'idxmax' if agg == 'at_max' else 'idxmin'}()] if {second}.notna().any() else None"
    if agg == "corr":
        return f"{held}.astype(\"float64\").corr({second}.astype(\"float64\"))"
    code.lines.append(f"pair{number} = pd.concat([{held}, {second}], axis=1).astype(\"float64\").dropna()")
    return f"pair{number}.cov().iloc[0, 1] / pair{number}.iloc[:, 1].var() if len(pair{number}) > 1 and pair{number}.iloc[:, 1].var() else None"


def _expr_sql(tree: dict, node: dict) -> str:
    """One part of a parsed formula written back as SQL."""
    written = cf._sql_of(tree, [node]).strip()
    if written.upper().startswith("SELECT "):
        written = written[7:]
    if written.endswith(" AS c0"):
        written = written[: -len(" AS c0")]
    return written


def _reduction(code: _Code, tree: dict, node: dict, columns: list[dict], frame: str, recipe: dict | None) -> str:
    """One aggregate call of a formula as pandas over `frame`, with DuckDB's meaning (blank for no values)."""
    name = str(node.get("function_name") or "").lower()
    kids = [kid for kid in node.get("children") or [] if isinstance(kid, dict)]
    mask = code.formula(_expr_sql(tree, node["filter"]), columns, frame, recipe, mask=True) if node.get("filter") else None
    if name == "count_star" or (name == "count" and not kids):
        return f"int({cf._wrap(mask)}.sum())" if mask else f"len({frame})"
    if not kids:
        raise cf.NoPandas(f"{name}() has no pandas form in a metric yet.")
    values = code.formula(_expr_sql(tree, kids[0]), columns, frame, recipe)
    values = f"{cf._wrap(values)}[{mask}]" if mask else values
    if node.get("distinct"):
        if name in ("count",):
            return f"{cf._wrap(values)}.nunique()"
        values = f"{cf._wrap(values)}.drop_duplicates()"
    plain = {
        "count": "count()", "sum": "sum(min_count=1)", "avg": "mean()", "mean": "mean()", "min": "min()", "max": "max()",
        "median": "median()", "stddev": "std()", "stddev_samp": "std()", "stddev_pop": "std(ddof=0)",
        "variance": "var()", "var_samp": "var()", "var_pop": "var(ddof=0)",
    }  # fmt: skip
    if name in plain and len(kids) == 1:
        return f"{cf._wrap(values)}.{plain[name]}"
    if name == "quantile_cont" and len(kids) == 2 and kids[1].get("class") == "CONSTANT":
        share = (kids[1].get("value") or {}).get("value")
        if isinstance(share, (int, float)) and not isinstance(share, bool):
            return f"{cf._wrap(values)}.astype(\"float64\").quantile({float(share)!r})"
    if name == "product" and len(kids) == 1:
        return f"(lambda items: items.prod() if items.notna().any() else None)({values})"
    if name in ("bool_and", "bool_or") and len(kids) == 1:
        test = "all" if name == "bool_and" else "any"
        return f"(lambda items: bool(items.dropna().{test}()) if items.notna().any() else None)({values})"
    raise cf.NoPandas(f"{name}() has no pandas form in a metric yet.")


def _swap(node: Any, found: dict[int, str]) -> Any:
    """A copy of a parsed formula with each aggregate call (by id) as a reference to the column holding its value."""
    if isinstance(node, list):
        return [_swap(item, found) for item in node]
    if not isinstance(node, dict):
        return node
    if id(node) in found:
        return {"class": "COLUMN_REF", "type": "COLUMN_REF", "alias": "", "query_location": node.get("query_location"), "column_names": [found[id(node)]]}
    return {key: _swap(value, found) for key, value in node.items()}


def _calls(node: Any, found: list[dict]) -> None:
    if isinstance(node, list):
        for item in node:
            _calls(item, found)
        return
    if not isinstance(node, dict):
        return
    if node.get("class") == "WINDOW":
        raise cf.NoPandas("A window (OVER) in a metric's formula has no pandas form.")
    if node.get("class") == "FUNCTION" and not node.get("is_operator") and str(node.get("function_name") or "").lower() in _aggregates():
        found.append(node)
        return
    for value in node.values():
        if isinstance(value, (dict, list)):
            _calls(value, found)


def _held(kind: str) -> str:
    """The type an aggregate's value is held in for the formula over it: a sum's 128-bit whole number as BIGINT and a
    wide decimal as DOUBLE (pyarrow cannot divide decimals of 38 digits; DuckDB divides them as DOUBLE too)."""
    upper = kind.upper()
    if upper in ("HUGEINT", "UHUGEINT"):
        return "BIGINT"
    if upper.startswith("DECIMAL(") and int(upper[8:].split(",")[0]) > 18:
        return "DOUBLE"
    return kind


def _formula(code: _Code, number: int, metric: dict, columns: list[dict], table: str, frame: str, recipe: dict | None) -> str:
    """A formula over aggregates: each aggregate worked out on the rows, then the formula over those values."""
    _unbound(metrics.metric_sql(metric, columns, table, recipe), columns, recipe)  # the same refusals as the engine
    text = metrics.filled(metric["formula"], recipe)
    tree = cf._parse(text)
    root = tree["statements"][0]["node"]["select_list"][0]
    root = cf._inline(root, cf._saved(recipe))
    calls: list[dict] = []
    _calls(root, calls)
    if len(calls) == 1 and calls[0] is root:
        return _reduction(code, tree, root, columns, frame, recipe)
    names = {id(call): f"a{place}" for place, call in enumerate(calls)}
    kinds = []
    with cf._lock:
        empty = cf._table(columns)
        for call in calls:
            kinds.append(_held(cf._db().execute(f"DESCRIBE SELECT {_expr_sql(tree, call)} FROM {empty}").fetchall()[0][1]))
    parts = f"parts{number}"
    cells = ", ".join(f"{cf.q(names[id(call)])}: [{_reduction(code, tree, call, columns, frame, recipe)}]" for call in calls)
    typed = ", ".join(f"{cf.q(names[id(call)])}: {cf.dtype_code(kind)}" for call, kind in zip(calls, kinds))
    code.lines.append(f"{parts} = pd.DataFrame({{{cells}}}).astype({{{typed}}})" if calls else f"{parts} = pd.DataFrame(index=[0])")
    outer = _expr_sql(tree, _swap(root, names))
    found = code.formula(outer, [{"name": names[id(call)], "type": kind} for call, kind in zip(calls, kinds)], parts, recipe)
    return f"{cf._wrap(found)}.iloc[0]"


def step_pandas(step: dict, columns: list[dict], table: str, recipe: dict | None = None) -> tuple[str, str]:
    """(the pandas of a Metric view, how): `def node(df)` that returns the metrics as a pd.Series."""
    spec = _spec(step)
    shown = metrics.names(spec)
    code = _Code()
    items, notes = [], []
    try:
        for number, (name, metric) in enumerate(zip(shown, spec["metrics"])):
            lines_before = len(code.lines)
            try:
                frame = "df"
                if metric.get("where"):
                    frame = f"rows{number}"
                    mask = code.formula(metrics.filled(metric["where"], recipe), columns, "df", recipe, mask=True)
                    metrics.metric_sql(metric, columns, table, recipe)
                    code.lines.append(f"{frame} = df[{mask}]")
                value = (_formula(code, number, metric, columns, table, frame, recipe) if "formula" in metric
                         else _aggregation(code, number, metric, columns, table, frame))
                items.append(f"{cf.q(name)}: {value},")
            except cf.NoPandas as exc:
                raise cf.NoPandas(f"{name}: {exc.message}") from None
            except UserError as exc:
                del code.lines[lines_before:]
                notes.append(f"# {name}: {' '.join(exc.message.split())}")
    except cf.NoPandas as exc:
        reason = exc.sentence()
        return f"def node(df):\n{_IN}# {_said(step)}\n{_IN}raise NotImplementedError({cf.q(reason)})\n", "none"
    body = [f"# {_said(step)}: {', '.join(shown) or 'no metrics'}", *notes]
    for text in code.helpers:
        body += text.splitlines()
    body += code.lines
    if items:
        body += ["return pd.Series({", *(_IN + item for item in items), "}, dtype=\"object\")"]
    else:
        body.append("return pd.Series(dtype=\"object\")")
    return "def node(df):\n" + "\n".join(_IN + line if line else "" for line in body) + "\n", "view"


def pandas_end(case: Any, nid: str, sid: str, frame: str) -> tuple[str, list[str]]:
    """(the block that works the metrics out at the end of script.py, the lines that print and save them)."""
    from app import engine, nodes

    node = nodes.get_node(case.recipe, nid)
    step = check_at(case, nid, sid)
    code, how = step_pandas(step, engine.columns_at(case, nid, sid), node["name"], case.recipe)
    block = f"# ---- {node['name']}: {_said(step)}\n{code.rstrip()}\nmetrics = node({frame})\n"
    tail = [
        "result = metrics",
        "",
        'if __name__ == "__main__":',
        f"{_IN}print(result.to_string())",
        f"{_IN}if len(sys.argv) > 1 and sys.argv[1].endswith('.parquet'):",
        f"{_IN}{_IN}import pyarrow.parquet",
        "",
        f"{_IN}{_IN}pyarrow.parquet.write_table(pa.Table.from_pandas(pd.DataFrame([result.to_dict()]), preserve_index=False), sys.argv[1])",
        f"{_IN}elif len(sys.argv) > 1:",
        f"{_IN}{_IN}pd.DataFrame([result.to_dict()]).to_csv(sys.argv[1], index=False)",
        "",
    ]
    return block, tail
