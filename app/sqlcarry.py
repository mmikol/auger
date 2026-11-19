"""How the engine runs SQL a user wrote for a step (SPEC 35.8, agent sqlclean): `input` holds only the
table's own columns, in the table's order, and the engine keeps row identities and order around the
query by itself.

The query is read with DuckDB's own parser (json_serialize_sql). Where it takes its rows from `input`
one for one - it filters, sorts, numbers, computes columns, windows, takes the first rows, puts
`input` beside rows of its own with UNION ALL - the parse tree is changed so that the query also hands
on each row's __rid and __ord, read from a copy of `input` that has them (CARRY); every `*` there
leaves them out, so what the user sees is unchanged. Then (`wrap`):

- a row keeps the identity of the row of `input` it comes from; a row that comes from none (a group,
  a VALUES row) or from a row already given out (a row that UNNEST made twice) gets a new one, "+n",
  counted on from the highest "+n" of `input`, as Insert rows does;
- a query without ORDER BY keeps the input's order: its rows are put in the order of the rows they
  come from, the others after them in the order DuckDB gives them; a query with ORDER BY keeps its
  own, and rows that tie stay in the input's order.

A query that names __rid or __ord (written before this; SPEC 35.3) runs the old way (`legacy`).

    legacy(query) -> bool
    carried(query) -> str | None    the query handing on __rid / __ord, or None (it is then numbered)
    ordered(query) -> bool          it ends in ORDER BY
    wrap(query, ctx) -> SELECT      what the engine runs
    plain_check(query, ctx) -> SELECT   the query over `input` as written (for errors with the line)
"""

from __future__ import annotations

import copy
import json
from functools import lru_cache
from typing import Any

from app.sqlutil import ORD, RID, _on_scratch, _scratch_lock, norm, qi

CARRY = "__sql_carry"  # the copy of `input` that holds __rid and __ord
INPUT = "input"
_HIDDEN = (RID, ORD)
_DEPTH = 200  # deeper parse trees than this are not changed (the query is numbered instead)


def legacy(query: str) -> bool:
    """Whether a query names __rid or __ord outside its texts and comments: SQL written before input
    lost them, run as it was written then."""
    from app.sqlplain import tokens

    listed = tokens(query) or []
    return any(kind in ("w", "q") and (value if kind == "w" else value[1:-1]).lower() in _HIDDEN for kind, value in listed)


def _parse(query: str) -> dict | None:
    with _scratch_lock:
        try:
            _on_scratch("execute", "SELECT json_serialize_sql(?)", [query])
            from app import sqlutil

            tree = json.loads(sqlutil._scratch.fetchone()[0])
        except Exception:  # noqa: BLE001 - a query the parser does not take is simply not carried
            return None
    if tree.get("error") or len(tree.get("statements") or []) != 1:
        return None
    return tree


def _deparse(tree: dict) -> str | None:
    with _scratch_lock:
        try:
            _on_scratch("execute", "SELECT json_deserialize_sql(?)", [json.dumps(tree)])
            from app import sqlutil

            return sqlutil._scratch.fetchone()[0]
        except Exception:  # noqa: BLE001
            return None


@lru_cache(maxsize=1)
def _aggregates() -> frozenset[str]:
    with _scratch_lock:
        _on_scratch("execute", "SELECT DISTINCT lower(function_name) FROM duckdb_functions() WHERE function_type = 'aggregate'")
        from app import sqlutil

        return frozenset(row[0] for row in sqlutil._scratch.fetchall())


_QUERY_NODES = ("SELECT_NODE", "SET_OPERATION_NODE", "RECURSIVE_CTE_NODE", "CTE_NODE")


def _expressions(node: dict) -> list[Any]:
    """The parts of a SELECT node that hold its own expressions (not its FROM, not other queries)."""
    parts = [node.get("select_list"), node.get("where_clause"), node.get("qualify"), node.get("having")]
    parts += [node.get("group_expressions")]
    for modifier in node.get("modifiers") or []:
        parts.append(modifier)
    return parts


def _walk(value: Any):
    """Every dict inside `value` that is an expression, not going into other queries (subqueries)."""
    todo = [(value, 0)]
    while todo:
        item, depth = todo.pop()
        if depth > _DEPTH:
            raise RecursionError
        if isinstance(item, list):
            todo.extend((one, depth + 1) for one in item)
        elif isinstance(item, dict):
            if item.get("type") in _QUERY_NODES or item.get("class") == "SUBQUERY":
                continue
            yield item
            todo.extend((one, depth + 1) for key, one in item.items() if isinstance(one, (dict, list)))


def _column(name: str) -> dict:
    return {"class": "COLUMN_REF", "type": "COLUMN_REF", "alias": name, "query_location": 18446744073709551615, "column_names": [name]}


def _null(name: str, type_id: str) -> dict:
    constant = {"class": "CONSTANT", "type": "VALUE_CONSTANT", "alias": "", "query_location": 18446744073709551615, "value": {"type": {"id": "NULL", "type_info": None}, "is_null": True}}
    return {
        "class": "CAST", "type": "OPERATOR_CAST", "alias": name, "query_location": 18446744073709551615, "child": constant,
        "cast_type": {"id": type_id, "type_info": None}, "try_cast": False,
    }  # fmt: skip


def _tie(modifiers: list[dict]) -> None:
    """Rows that tie in an ORDER BY stay in the input's order: __ord after its keys (not after ORDER BY ALL)."""
    for modifier in modifiers:
        if modifier.get("type") == "ORDER_MODIFIER":
            orders = modifier.get("orders") or []
            if orders and not any((order.get("expression") or {}).get("class") == "STAR" for order in orders):
                orders.append({"type": "ORDER_DEFAULT", "null_order": "ORDER_DEFAULT", "expression": _column(ORD) | {"alias": ""}})


def _shadowed(node: dict, scope: frozenset[str]) -> frozenset[str]:
    names = {norm(part.get("key") or "") for part in (node.get("cte_map") or {}).get("map") or []}
    return scope | names


def _carry(node: dict, scope: frozenset[str]) -> bool:
    """Make `node` hand on __rid and __ord of the rows it takes from `input` one for one, in place;
    False (and `node` left as it may be: the caller works on a copy) when it does not take them so."""
    scope = _shadowed(node, scope)
    if norm(INPUT) in scope:
        return False  # its own WITH part called input
    kind = node.get("type")
    if kind == "SET_OPERATION_NODE":
        if node.get("setop_type") not in ("UNION", "UNION_BY_NAME") or not node.get("setop_all"):
            return False
        sides = [node.get("left"), node.get("right")]
        done = [isinstance(side, dict) and _carry(side, scope) for side in sides]
        if not any(done):
            return False
        for side, ok in zip(sides, done):
            if not ok and not _nulls(side):
                return False
        _tie(node.get("modifiers") or [])
        return True
    if kind != "SELECT_NODE":
        return False
    if node.get("group_expressions") or node.get("group_sets") or node.get("having") is not None:
        return False
    if node.get("aggregate_handling") != "STANDARD_HANDLING":
        return False
    for modifier in node.get("modifiers") or []:
        if modifier.get("type") == "DISTINCT_MODIFIER" and not modifier.get("distinct_on_targets"):
            return False
    aggregates = _aggregates()
    try:
        expressions = list(_walk(_expressions(node)))
    except RecursionError:
        return False
    if any(item.get("class") == "FUNCTION" and str(item.get("function_name") or "").lower() in aggregates for item in expressions):
        return False
    alias = _carry_from(node.get("from_table") or {}, scope)
    if alias is None:
        return False
    for item in expressions:
        if item.get("class") != "STAR":
            continue
        if item.get("expr") is not None:
            return False  # COLUMNS('regex') / COLUMNS(lambda): it could pick __rid
        relation = str(item.get("relation_name") or "")
        if relation and norm(relation) != norm(alias):
            continue
        if item.get("columns") and any(item is (order.get("expression")) for modifier in node.get("modifiers") or [] for order in modifier.get("orders") or []):
            continue  # ORDER BY ALL
        listed = item.setdefault("exclude_list", [])
        listed += [name for name in _HIDDEN if name not in listed]
    node["select_list"] = list(node.get("select_list") or []) + [_column(RID), _column(ORD)]
    _tie(node.get("modifiers") or [])
    return True


def _carry_from(source: dict, scope: frozenset[str]) -> str | None:
    """The name the rows of `input` go by in a FROM that takes them one for one (its alias, "" for a
    subquery without one), with that relation made to hand on __rid / __ord; None when it does not.
    In a join only the first relation hands them on (a row of the result keeps the identity of its
    row there; one that comes twice gets a new one, see `wrap`)."""
    kind = source.get("type")
    alias = str(source.get("alias") or "")
    if kind == "BASE_TABLE":
        if source.get("schema_name") or source.get("catalog_name") or norm(source.get("table_name") or "") != norm(INPUT) or norm(INPUT) in scope:
            return None
        alias = alias or str(source.get("table_name"))
        source.update(table_name=CARRY, alias=alias)
        return alias
    if kind == "SUBQUERY":
        inner = ((source.get("subquery") or {}).get("node")) or {}
        return alias if _carry(inner, scope) else None
    if kind == "JOIN" and isinstance(source.get("left"), dict):
        return _carry_from(source["left"], scope)
    return None


def _nulls(node: Any) -> bool:
    """A side of UNION ALL that hands on no row of `input`: blank __rid and __ord."""
    if not isinstance(node, dict):
        return False
    if node.get("type") == "SELECT_NODE":
        node["select_list"] = list(node.get("select_list") or []) + [_null(RID, "VARCHAR"), _null(ORD, "BIGINT")]
        return True
    if node.get("type") == "SET_OPERATION_NODE" and node.get("setop_type") in ("UNION", "UNION_BY_NAME") and node.get("setop_all"):
        return _nulls(node.get("left")) and _nulls(node.get("right"))
    return False


def _bare(value: Any) -> Any:
    """A parse tree without the places of its parts in the text (to compare two trees)."""
    if isinstance(value, dict):
        return {key: _bare(one) for key, one in value.items() if key != "query_location"}
    if isinstance(value, list):
        return [_bare(one) for one in value]
    return value


@lru_cache(maxsize=512)
def carried(query: str) -> str | None:
    """The query changed to hand on __rid and __ord (see the module), or None."""
    tree = _parse(query)
    if tree is None:
        return None
    changed = copy.deepcopy(tree)
    try:
        if not _carry(changed["statements"][0]["node"], frozenset()):
            return None
    except (RecursionError, KeyError, TypeError, AttributeError):
        return None
    text = _deparse(changed)
    if not text:
        return None
    if _parse(text) is None:  # DuckDB writes the tree back as SQL (as it does for a view); it must read again
        return None
    return text


@lru_cache(maxsize=512)
def ordered(query: str) -> bool:
    """Whether the query's own rows come in an order it gives (ORDER BY at its end)."""
    tree = _parse(query)
    if tree is None:
        return False
    node = tree["statements"][0]["node"]
    return any(modifier.get("type") == "ORDER_MODIFIER" and modifier.get("orders") for modifier in node.get("modifiers") or [])


def _columns(ctx: Any) -> str:
    return "".join(f"{qi(column['name'])}, " for column in ctx.columns)


def reads(ctx: Any) -> str:
    """The WITH clause that names the table before the step `input` (its columns, in order) and CARRY."""
    listed = _columns(ctx).rstrip(", ") or f"* EXCLUDE ({RID}, {ORD})"
    clean = f"{INPUT} AS (SELECT {listed} FROM {ctx.src} ORDER BY {ORD})"
    return f"WITH {clean}, {CARRY} AS (SELECT {_columns(ctx)}{RID}, {ORD} FROM {ctx.src} ORDER BY {ORD}) "


def plain_check(query: str, ctx: Any) -> str:
    """The query over `input` as the user wrote it, on lines of its own after a line that ends in "("
    (so an error's line can be counted back: sqlstep.line_of)."""
    return f"SELECT * FROM ({reads(ctx)}SELECT * FROM (\n{query}\n))"


def wrap(query: str, ctx: Any) -> str:
    """The SELECT the engine runs for a step that holds `query` (see the module)."""
    from app import sqlstep

    if legacy(query):
        return sqlstep.keep_identity(query, sqlstep.input_sql(ctx))
    body = carried(query)
    if body is None:
        body = f"SELECT *, CAST(NULL AS VARCHAR) AS {RID}, CAST(NULL AS BIGINT) AS {ORD} FROM (\n{query}\n)"
    order = "__sql_n" if ordered(query) else f"{ORD} NULLS LAST, __sql_n"
    hidden = ", ".join(f"'{name}'" for name in (RID, ORD, "__sql_n", "__sql_first", "__sql_k", "__sql_base"))
    marked = f"max(TRY_CAST(substr({RID}, 2) AS BIGINT)) FILTER (WHERE starts_with({RID}, '+'))"
    return (
        f"SELECT COLUMNS(lambda c: c NOT IN ({hidden})), "
        f"CASE WHEN __sql_first THEN {RID} ELSE '+' || CAST(__sql_base + __sql_k AS VARCHAR) END AS {RID}, "
        f"row_number() OVER (ORDER BY {order}) AS {ORD} "
        f"FROM (SELECT *, sum(CASE WHEN __sql_first THEN 0 ELSE 1 END) OVER (ORDER BY __sql_n ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS __sql_k "
        f"FROM (SELECT *, coalesce({RID} IS NOT NULL AND row_number() OVER (PARTITION BY {RID} ORDER BY __sql_n) = 1, false) AS __sql_first "
        f"FROM (SELECT *, row_number() OVER () AS __sql_n FROM ({reads(ctx)}SELECT * FROM (\n{body}\n))))), "
        f"(SELECT coalesce({marked}, 0) AS __sql_base FROM {ctx.src})"
    )
