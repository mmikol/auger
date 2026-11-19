"""The Metric view (SPEC 45; agent metric, 2026-11-18): a view step (steps.VIEW, type "metric") that shows one or more
numbers worked out over the rows that flow into it, each as a card. Like every view it changes nothing and stays
outside every hash and plan (SPEC 16.1).

Its spec: {"metrics": [metric, ...]}, at most AUGER_METRIC_CARDS of them (limits.METRIC_CARDS). A metric is one of

    {"id"?, "name"?, "agg", "col"?, "p"?, "weight"?, "by"?, "with"?, "sep"?, "where"?, "format"?}
        an aggregation of the list Group by offers (measures.AGGS, worked out by measures.part_sql, so a sum over no
        rows is 0 and a count of a text column leaves blank cells out), over the rows where `where` holds: a DuckDB
        boolean formula; left out, every row
    {"id"?, "name"?, "formula", "format"?}
        a DuckDB aggregate expression over the rows, as typed: sum(revenue) / count(DISTINCT customer). Its
        conditions go inside it: sum(x) FILTER (WHERE ...)

    format  {"style": "number" | "percent" | "currency" | "compact", "decimals": 0 to AUGER_PLACES_MAX | null,
            "currency": text | null}: how the page writes the value, with the browser's digits and separators;
            left out, the value as the page writes any number
    name    left out: the formal default of measures NAMING 2 (count, sum_units, count_distinct_region, p25_price) or
            "formula", made unique among the view's metrics (sum_units_2)
    id      the page's own key for a card, kept as it is

What is checked on the way in (`clean_spec`, called by steps.view_params): the shape, the kinds of every setting, the
names (unique) and the number of metrics. Formulas, conditions and names are kept as typed (the page saves a draft
while it is typed: a pause must not change what is in the box). What can only fail on the rows or while typing - a
formula that does not read or reads a table, a column that is not there, a column not picked yet, an empty formula, a
formula that does not aggregate - is the error of that one card (`compute`), and the other cards are worked out.

Public API:

    STYLES, START
    clean_spec(spec) -> spec                 UserError naming what is wrong
    names(spec) -> [name]                    the name each metric shows
    part_of(metric) -> AggPart               an aggregation metric as measures reads it (checked; no condition)
    metric_sql(metric, columns, table, recipe=None) -> str    the aggregate SQL of one metric over a relation with
                                             these columns (UserError); a condition goes into its FILTER clause
    compute(case, nid, spec, at=None, lane=None) -> {"rows", "metrics": [{"id", "name", "value", "type", "family",
                                             "col", "error"}]}: one DuckDB query for every metric that binds
    moved(spec, renames) -> spec             the columns a spec names moved to their new names, inside formulas and
                                             conditions too (`rename_sql`)
    rename_sql(text, renames) -> text        a formula with its column references renamed; the rest stays as typed
"""

from __future__ import annotations

import json
import re
import threading
from typing import Any, Mapping

import duckdb

from app import measures, values
from app.config import limit_said, limits
from app.errors import UserError
from app.sqlutil import cell, check_expression, check_new_name, connect, damaged, db_error, family, norm, qi, unique_name

STYLES = ("number", "percent", "currency", "compact")
START = {"metrics": [{"agg": "count"}]}  # a new Metric view: one card, the count of rows
_PART_KEYS = ("agg", "col", "p", "weight", "by", "with", "sep")
_OWN_KEYS = ("id", "name", "format")
_FORMAT_KEYS = ("style", "decimals", "currency")
_ID_CHARS = 64
_FORMULA_NAME = "formula"


def _said(number: int) -> str:
    return f"Metric {number}"


# ---------------------------------------------------------------- on the way in


def _format(value: Any, number: int) -> dict | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - set(_FORMAT_KEYS):
        raise UserError(f"{_said(number)}: a format has a style, decimals and a currency.")
    style = value.get("style") or "number"
    if style not in STYLES:
        raise UserError(f'{_said(number)}: "{style}" is not a format. Use one of: {", ".join(STYLES)}.')
    decimals = value.get("decimals")
    most = limits.PLACES_MAX
    if decimals is not None and (type(decimals) is not int or not 0 <= decimals <= most):
        raise UserError(f"{_said(number)}: decimals are a whole number from 0 to {limit_said('PLACES_MAX')}.")
    currency = value.get("currency")
    if currency is not None and not isinstance(currency, str):
        raise UserError(f"{_said(number)}: a currency is a text, such as EUR or kr.")
    out: dict = {"style": style}
    if decimals is not None:
        out["decimals"] = decimals
    if isinstance(currency, str) and currency.strip():
        out["currency"] = currency.strip()
    return out


def _metric(metric: Any, number: int) -> dict:
    if not isinstance(metric, dict):
        raise UserError(f"{_said(number)} cannot be read.")
    formula = "formula" in metric and metric["formula"] is not None
    if formula and metric.get("agg") is not None:
        raise UserError(f"{_said(number)} is an aggregation or a formula, not both.")
    if formula and metric.get("where") not in (None, ""):
        raise UserError(f"{_said(number)}: a formula takes its conditions inside it.", "sum(x) FILTER (WHERE ...)")
    allowed = {*_OWN_KEYS, "formula"} if formula else {*_OWN_KEYS, *_PART_KEYS, "where"}
    extra = sorted(set(metric) - allowed - {"where"} if formula else set(metric) - allowed)
    if extra:
        raise UserError(f"{_said(number)} has settings it does not take: {', '.join(extra)}.")
    out: dict = {}
    ident = metric.get("id")
    if ident is not None:
        if not isinstance(ident, str) or not 0 < len(ident) <= _ID_CHARS:
            raise UserError(f"{_said(number)}: its id is a text of 1 to {_ID_CHARS} characters.")
        out["id"] = ident
    name = metric.get("name")
    if name is not None and (not isinstance(name, str) or name.strip()):
        check_new_name(name, "metric")  # kept as typed (a pause in typing saves it), refused when it is a name Auger keeps
        if len(name) > limits.NAME_TABLE_CHARS:
            raise UserError(f"{_said(number)}: a name has at most {limit_said('NAME_TABLE_CHARS')}.")
        out["name"] = name
    if formula:
        text = metric["formula"]
        if not isinstance(text, str):
            raise UserError(f"{_said(number)}: the formula is a text.")
        out["formula"] = text  # as typed: what does not read is the card's error when it is read (a draft is saved as it is typed)
    else:
        agg = metric.get("agg")
        if agg not in measures.AGGS:
            raise UserError(f"{_said(number)}: pick what to calculate, one of {', '.join(measures.AGGS)}.")
        out["agg"] = agg
        for key in ("col", *measures.OTHER_COLUMN.values(), "sep"):
            item = metric.get(key)
            if item is None or item == "":
                continue
            if not isinstance(item, str):
                raise UserError(f"{_said(number)}: {key} is a column name." if key != "sep" else f"{_said(number)}: the separator is a text.")
            out[key] = item
        if metric.get("p") is not None and metric.get("p") != "":
            out["p"] = measures.percent_of({"p": metric["p"]})
        where = metric.get("where")
        if where is not None and not isinstance(where, str):
            raise UserError(f"{_said(number)}: the condition is a formula, as text.")
        if isinstance(where, str) and where.strip():
            out["where"] = where
    shown = _format(metric.get("format"), number)
    if shown:
        out["format"] = shown
    return out


def clean_spec(spec: Any) -> dict:
    """The spec of a Metric view, checked (see the top). An empty spec is a new view: START."""
    if spec is None or spec == {}:
        return json.loads(json.dumps(START))
    if not isinstance(spec, dict) or set(spec) - {"metrics"} or not isinstance(spec.get("metrics"), list):
        raise UserError('A Metric view holds a list of metrics: {"metrics": [...]}.')
    listed = spec["metrics"]
    if len(listed) > limits.METRIC_CARDS:
        raise UserError(f"A Metric view shows at most {limit_said('METRIC_CARDS')}; this one has {len(listed):,}.")
    cleaned = [_metric(metric, number) for number, metric in enumerate(listed, start=1)]
    seen: dict[str, str] = {}
    for metric in cleaned:
        name = metric.get("name")
        if name is not None:
            if norm(name.strip()) in seen:
                raise UserError(f'Two metrics are named "{name.strip()}".', "Give each its own name.")
            seen[norm(name.strip())] = name
    ids = [metric["id"] for metric in cleaned if "id" in metric]
    if len(ids) != len(set(ids)):
        raise UserError("Two metrics have the same id.")
    return {"metrics": cleaned}


# ---------------------------------------------------------------- names and SQL


def part_of(metric: dict) -> dict:
    """An aggregation metric as measures reads it: its AggPart, checked (no condition: that is SQL here)."""
    return measures.clean_part({key: metric[key] for key in _PART_KEYS if key in metric})


def _default_name(metric: dict) -> str:
    if "formula" in metric:
        return _FORMULA_NAME
    try:
        return measures.part_name(part_of(metric))
    except UserError:  # not complete yet (no column picked): the aggregation's own word
        return metric["agg"]


def names(spec: dict) -> list[str]:
    """The name each metric shows: its own, else its formal default, made unique among the view's metrics."""
    listed = spec.get("metrics") or []
    taken = [metric["name"] for metric in listed if metric.get("name")]
    shown = []
    for metric in listed:
        if metric.get("name"):
            shown.append(metric["name"])
        else:
            name = unique_name(_default_name(metric), taken)
            taken.append(name)
            shown.append(name)
    return shown


def filled(text: str, recipe: dict | None) -> str:
    """A formula with the named values of the recipe written in; UserError for one that is not there."""
    found = values.fill({"sql": text}, (recipe or {}).get("values"))["sql"]
    values.refuse_missing({"sql": found})
    return found


def metric_sql(metric: dict, columns: list[dict], table: str, recipe: dict | None = None) -> str:
    """The aggregate SQL of one metric over a relation with these columns (and the hidden __ord). UserError
    when it cannot be worked out: no column picked, a column that is not there, an empty formula ..."""
    if "formula" in metric:
        text = (metric.get("formula") or "").strip()
        if not text:
            raise UserError("The formula is empty.")
        return check_expression(filled(text, recipe), "formula")
    where = metric.get("where")
    condition = check_expression(filled(where, recipe), "condition") if where else None
    return measures.part_sql(part_of(metric), columns, table, condition)


# ---------------------------------------------------------------- the values


_FAULTS = (duckdb.InterruptException, duckdb.InternalException, duckdb.FatalException)


def _own(exc: duckdb.Error) -> bool:
    """A failure of one metric's SQL, not of the database or of the read (stopped, replaced, damaged)."""
    return not isinstance(exc, _FAULTS) and not damaged(exc)


def _short(error: UserError) -> str:
    return error.message


def compute(case: Any, nid: str, spec: Any, at: str | None = None, lane: str | None = None) -> dict:
    """The values of a Metric view over the rows as they leave the step `at` (its own step: the rows flowing in).
    Every metric that can be worked out is, in one query; one that cannot has its error, one short line."""
    from app import rows

    spec = clean_spec(spec)
    listed = spec["metrics"]
    shown = names(spec)
    with rows._open(case, nid, lane, at) as (cur, view):
        recipe = case.recipe
        table = view.node["name"]
        sql: list[str | None] = []
        errors: list[str | None] = []
        for metric in listed:
            try:
                sql.append(metric_sql(metric, view.columns, table, recipe))
                errors.append(None)
            except UserError as exc:
                sql.append(None)
                errors.append(_short(exc))

        def select(indexes: list[int]) -> str:
            items = "".join(f", {sql[index]} AS {qi(f'm{index}')}" for index in indexes)
            return f"SELECT count(*) AS n{items} FROM {view.table}"

        def subject(index: int) -> str:
            return "The formula" if "formula" in listed[index] else "The metric"

        good = [index for index, text in enumerate(sql) if text is not None]
        try:
            described = cur.execute(f"DESCRIBE {select(good)}").fetchall()
        except duckdb.Error as exc:
            if not _own(exc):
                raise
            kept = []
            for index in good:
                try:
                    cur.execute(f"DESCRIBE {select([index])}").fetchall()
                    kept.append(index)
                except duckdb.Error as one:
                    if not _own(one):
                        raise
                    errors[index] = _short(db_error(one, subject(index)))
            good = kept
            described = cur.execute(f"DESCRIBE {select(good)}").fetchall()
        types = {index: described[place + 1][1] for place, index in enumerate(good)}
        found: dict[int, Any] = {}
        count = None
        try:
            row = cur.execute(select(good)).fetchone()
            count = row[0]
            found = {index: row[place + 1] for place, index in enumerate(good)}
        except duckdb.Error as exc:
            if not _own(exc):
                raise
            for index in good:
                try:
                    one = cur.execute(select([index])).fetchone()
                    count, found[index] = one[0], one[1]
                except duckdb.Error as failed:
                    if not _own(failed):
                        raise
                    errors[index] = _short(db_error(failed, subject(index)))
            if count is None:
                count = cur.execute(f"SELECT count(*) FROM {view.table}").fetchone()[0]
    out = []
    for index, metric in enumerate(listed):
        kind = types.get(index) if errors[index] is None else None
        out.append({
            "id": metric.get("id"), "name": shown[index], "value": cell(found.get(index)) if errors[index] is None else None,
            "type": kind, "family": family(kind) if kind else None, "col": metric.get("col"), "error": errors[index],
        })  # fmt: skip
    return {"rows": count, "metrics": out}


# ---------------------------------------------------------------- renames


_lock = threading.RLock()
_con: duckdb.DuckDBPyConnection | None = None
_KEYWORDS: frozenset[str] | None = None
_BARE = re.compile(r"[^\W\d]\w*")
_PREFIX = "SELECT "


def _query(sql: str, params: list | None = None) -> list[tuple]:
    global _con
    with _lock:
        if _con is None:
            _con = connect(threads=1)
        return _con.execute(sql, params or []).fetchall()


def _keywords() -> frozenset[str]:
    global _KEYWORDS
    if _KEYWORDS is None:
        _KEYWORDS = frozenset(row[0].lower() for row in _query("SELECT keyword_name FROM duckdb_keywords()"))
    return _KEYWORDS


def _written(name: str, quoted: bool) -> str:
    """A column name as a formula writes it: bare when it can be, else in double quotes."""
    if not quoted and _BARE.fullmatch(name) and name.isascii() and name.lower() not in _keywords():
        return name
    return '"' + name.replace('"', '""') + '"'


def _refs(node: Any, hidden: frozenset[str], found: list[tuple[int, str]]) -> None:
    """(byte position, name) of every column reference of one part, outside the arguments of lambdas."""
    if isinstance(node, list):
        for item in node:
            _refs(item, hidden, found)
        return
    if not isinstance(node, dict):
        return
    if node.get("class") == "LAMBDA":  # lambda x: ... (lhs a COLUMN_REF) or lambda x, y: ... (lhs row(x, y))
        lhs = node.get("lhs") if isinstance(node.get("lhs"), dict) else {}
        params = [lhs] if lhs.get("class") == "COLUMN_REF" else [kid for kid in lhs.get("children") or [] if isinstance(kid, dict)]
        own = hidden | {norm(param["column_names"][-1]) for param in params if param.get("column_names")}
        _refs(node.get("expr"), own, found)
        return
    if node.get("class") == "COLUMN_REF":
        parts = node.get("column_names") or []
        where = node.get("query_location")
        if len(parts) == 1 and isinstance(where, int) and where < 2**62 and norm(parts[0]) not in hidden:
            found.append((where, parts[0]))
        return
    for value in node.values():
        if isinstance(value, (dict, list)):
            _refs(value, hidden, found)


def rename_sql(text: str, renames: Mapping[str, str]) -> str:
    """`text` (one formula) with every reference to a renamed column written with its new name. DuckDB's own
    parser finds the references (not texts in quotes, not function names, not the arguments of a lambda); the
    rest of the formula stays exactly as typed. A formula that does not read is handed back as it is."""
    if not text or not renames:
        return text
    known = {norm(old): new for old, new in renames.items() if norm(old) != norm(new)}
    if not known:
        return text
    whole = (_PREFIX + text).encode("utf-8")
    try:
        tree = json.loads(_query("SELECT json_serialize_sql(?)", [whole.decode("utf-8")])[0][0])
    except duckdb.Error:
        return text
    if tree.get("error"):
        return text
    found: list[tuple[int, str]] = []
    _refs(tree.get("statements"), frozenset(), found)
    edits = []
    for where, name in found:
        new = known.get(norm(name))
        if new is None:
            continue
        start = where
        if whole[start : start + 1] == b'"':
            end = start + 1
            while end < len(whole):
                if whole[end : end + 1] == b'"':
                    if whole[end + 1 : end + 2] == b'"':
                        end += 2
                        continue
                    break
                end += 1
            edits.append((start, end + 1, _written(new, True)))
        else:
            match = _BARE.match(whole[start:].decode("utf-8", "replace"))
            if not match or norm(match[0]) != norm(name):
                continue
            edits.append((start, start + len(match[0].encode("utf-8")), _written(new, False)))
    if not edits:
        return text
    out = whole
    for start, end, new in sorted(set(edits), reverse=True):
        out = out[:start] + new.encode("utf-8") + out[end:]
    return out.decode("utf-8")[len(_PREFIX) :]


def moved(spec: Any, renames: Mapping[str, str]) -> Any:
    """The spec of a Metric view with the columns it names moved to their new names: the column of each
    aggregation and its second column (weight, by, with), and the columns inside formulas and conditions."""
    if not isinstance(spec, dict) or not isinstance(spec.get("metrics"), list) or not renames:
        return spec
    known = {norm(old): new for old, new in renames.items()}
    out = []
    for metric in spec["metrics"]:
        if not isinstance(metric, dict):
            out.append(metric)
            continue
        metric = dict(metric)
        for key in ("col", *dict.fromkeys(measures.OTHER_COLUMN.values())):
            if isinstance(metric.get(key), str):
                metric[key] = known.get(norm(metric[key]), metric[key])
        for key in ("formula", "where"):
            if isinstance(metric.get(key), str):
                metric[key] = rename_sql(metric[key], renames)
        out.append(metric)
    return {**spec, "metrics": out}

