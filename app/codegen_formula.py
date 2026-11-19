"""The formula language of Auger (DuckDB SQL expressions, SPEC 19) written as pandas (SPEC 33).

What a user types in Computed column, a Filter's row condition, Case when, Set values ... is a
DuckDB expression. In the Map's pandas view it is translated, never wrapped: DuckDB's own parser
reads it (json_serialize_sql), DuckDB says the type of every part of it (DESCRIBE on a table of
the same columns), and each part becomes the pandas that gives the same values: operators, CASE,
CAST, IN, BETWEEN, IS NULL, LIKE / ILIKE, COALESCE, window calls, column names (quoted ones too),
literals of every type, and the functions the formula box offers (app/functions.py). Where pandas
has no one-line form, a small plain-Python helper of app/codegen_formula_kit.py is written into
the code; what has no pandas form at all is refused with one line naming it.

Public API (.build/code-contract.md, section 5):

    to_pandas(expr, columns, frame="df", recipe=None) -> Translation(code, helpers)
        `code` is one pandas expression over `frame` that gives a Series on frame.index with the
        engine's type; `helpers` the texts to write once above it (whole `def`s, or an import).
    condition(expr, columns, frame="df", recipe=None) -> Translation   the same as a yes / no mask
        where a blank counts as no (what WHERE and CASE WHEN do), ready for df[mask]
    result_type(expr, columns, recipe=None) -> str      the DuckDB type the engine gives the formula
    column(name, frame="df") -> str                      how a column is written: df["a b"]
    dtype_code(sql_type) -> str                          the pandas dtype of a DuckDB type, as code
    literal(value) -> str                                a Python value as code
    NoPandas                                             the refusal (a UserError)

`columns` are the columns of the table the formula reads, [{"name", "type", ...}]. Named values
({name}) and saved formulas of the recipe are written in, as the engine does.
"""

from __future__ import annotations

import copy
import datetime as _dt
import decimal
import json
import math
import re
import threading
import uuid
from typing import Any, Callable, NamedTuple, NoReturn

import duckdb

from app import codegen_formula_kit as kit
from app.errors import UserError
from app.sqlutil import ORD, RID, connect, find_column, qi, shorten


class NoPandas(UserError):
    """A formula, or a part of it, that has no pandas form; the sentence names it."""


class Translation(NamedTuple):
    code: str
    helpers: list[str]


# ---------------------------------------------------------------- writing Python


def q(text: str) -> str:
    """A Python string literal, in double quotes when the text allows."""
    written = repr(text)
    if written.startswith("'") and '"' not in text:
        written = '"' + written[1:-1].replace("\\'", "'") + '"'
    return written


def column(name: str, frame: str = "df") -> str:
    return f"{frame}[{q(name)}]"


def _wrap(value: str) -> str:
    """`value` in brackets when something written after it would bind to only a part of it."""
    depth, quote, escaped = 0, "", False
    for char in value:
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
        elif char in "'\"":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
        elif depth == 0 and char in " +-*/%<>=&|~^!":
            return f"({value})"
    return value


_ARROW = {
    "VARCHAR": "pa.string()", "UUID": "pa.string()", "BIGINT": "pa.int64()", "INTEGER": "pa.int32()",
    "SMALLINT": "pa.int16()", "TINYINT": "pa.int8()", "UBIGINT": "pa.uint64()", "UINTEGER": "pa.uint32()",
    "USMALLINT": "pa.uint16()", "UTINYINT": "pa.uint8()", "DOUBLE": "pa.float64()", "FLOAT": "pa.float32()",
    "BOOLEAN": "pa.bool_()", "DATE": "pa.date32()", "TIMESTAMP": 'pa.timestamp("us")', "TIMESTAMP_NS": 'pa.timestamp("ns")',
    "TIMESTAMP_MS": 'pa.timestamp("ms")', "TIMESTAMP_S": 'pa.timestamp("s")', "TIMESTAMP WITH TIME ZONE": 'pa.timestamp("us", tz="UTC")',
    "TIME": 'pa.time64("us")', "BLOB": "pa.binary()", "JSON": "pa.string()", "HUGEINT": "pa.decimal128(38, 0)", "INTERVAL": "pa.month_day_nano_interval()",
}  # fmt: skip
_ALIAS = {
    "BIGINT": "int64", "INTEGER": "int32", "SMALLINT": "int16", "TINYINT": "int8", "UBIGINT": "uint64", "UINTEGER": "uint32",
    "USMALLINT": "uint16", "UTINYINT": "uint8", "DOUBLE": "double", "FLOAT": "float", "BOOLEAN": "bool", "DATE": "date32",
    "TIMESTAMP": "timestamp[us]", "TIMESTAMP_NS": "timestamp[ns]", "TIMESTAMP_MS": "timestamp[ms]", "TIMESTAMP_S": "timestamp[s]",
    "TIME": "time64[us]", "BLOB": "binary",
}  # fmt: skip


def _type_tree(text: str) -> tuple[str, Any]:
    """A DuckDB type name as DESCRIBE writes it, read into (kind, parts)."""
    text = text.strip()
    found = re.fullmatch(r"(.*)\[(\d*)\]", text, re.S)
    if found:
        return ("LIST", _type_tree(found[1]))
    head = re.match(r"([A-Z_ ]+?)\s*\((.*)\)$", text, re.S)
    if head and head[1].upper() in ("STRUCT", "MAP", "DECIMAL", "NUMERIC", "UNION"):
        parts, depth, start, quote = [], 0, 0, False
        body = head[2]
        for at, char in enumerate(body):
            if char == '"':
                quote = not quote
            elif not quote and char == "(":
                depth += 1
            elif not quote and char == ")":
                depth -= 1
            elif not quote and depth == 0 and char == ",":
                parts.append(body[start:at].strip())
                start = at + 1
        parts.append(body[start:].strip())
        kind = head[1].upper()
        if kind in ("DECIMAL", "NUMERIC"):
            return ("DECIMAL", (int(parts[0]), int(parts[1]) if len(parts) > 1 else 0))
        if kind == "MAP":
            return ("MAP", (_type_tree(parts[0]), _type_tree(parts[1])))
        if kind == "STRUCT":
            fields = []
            for part in parts:
                named = re.match(r'"((?:[^"]|"")*)"\s+(.*)$|(\S+)\s+(.*)$', part, re.S)
                if not named:
                    raise NoPandas(f"Values of type {text} have no pandas form here.")
                name = named[1].replace('""', '"') if named[1] is not None else named[3]
                fields.append((name, _type_tree(named[2] if named[1] is not None else named[4])))
            return ("STRUCT", fields)
        raise NoPandas(f"Values of type {text} have no pandas form here.")
    return (text.upper(), None)


def _arrow_code(tree: tuple[str, Any]) -> str:
    kind, parts = tree
    if kind == "LIST":
        return f"pa.list_({_arrow_code(parts)})"
    if kind == "DECIMAL":
        return f"pa.decimal128({parts[0]}, {parts[1]})"
    if kind == "MAP":
        return f"pa.map_({_arrow_code(parts[0])}, {_arrow_code(parts[1])})"
    if kind == "STRUCT":
        return "pa.struct([" + ", ".join(f"({q(name)}, {_arrow_code(inner)})" for name, inner in parts) + "])"
    if kind in _ARROW:
        return _ARROW[kind]
    raise NoPandas(f"Values of type {kind} have no pandas form here.")


def dtype_code(sql_type: str) -> str:
    """The pandas dtype of a DuckDB type, as code: "int64[pyarrow]", pd.ArrowDtype(pa.string()) ..."""
    tree = _type_tree(sql_type)
    if tree[0] in _ALIAS:
        return q(f"{_ALIAS[tree[0]]}[pyarrow]")
    return f"pd.ArrowDtype({_arrow_code(tree)})"


def _family(sql_type: str | None) -> str:
    kind = (sql_type or "").upper()
    if kind in ("VARCHAR", "UUID", "JSON"):
        return "text"
    if kind in ("BIGINT", "INTEGER", "SMALLINT", "TINYINT", "UBIGINT", "UINTEGER", "USMALLINT", "UTINYINT", "HUGEINT"):
        return "int"
    if kind in ("DOUBLE", "FLOAT"):
        return "float"
    if kind.startswith("DECIMAL"):
        return "decimal"
    if kind == "BOOLEAN":
        return "bool"
    if kind == "DATE":
        return "date"
    if kind == "TIMESTAMP WITH TIME ZONE":
        return "zoned"
    if kind.startswith("TIMESTAMP"):
        return "datetime"
    if kind.endswith("]"):
        return "list"
    if kind.startswith("STRUCT"):
        return "struct"
    if kind.startswith("MAP"):
        return "map"
    if kind == "INTERVAL":
        return "interval"
    if kind == "BLOB":
        return "blob"
    return "other"


_NUMERIC = ("int", "float", "decimal")


def literal(value: Any, helpers: list[str] | None = None) -> str:
    """A Python value as code (dates as pd.Timestamp(...).date(), text in double quotes)."""
    if value is None:
        return "pd.NA"
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value):
            return 'float("nan")'
        if math.isinf(value):
            return 'float("inf")' if value > 0 else '-float("inf")'
        return repr(value)
    if isinstance(value, decimal.Decimal):
        if helpers is not None and "import decimal" not in helpers:
            helpers.append("import decimal")
        return f"decimal.Decimal({q(str(value))})"
    if isinstance(value, str):
        return q(value)
    if isinstance(value, _dt.datetime):
        return f"pd.Timestamp({q(value.isoformat(sep=' '))})"
    if isinstance(value, _dt.date):
        return f"pd.Timestamp({q(value.isoformat())}).date()"
    if isinstance(value, _dt.time):
        return f"pd.Timestamp({q('2000-01-01 ' + value.isoformat())}).time()"
    if isinstance(value, _dt.timedelta):
        return f"pd.Timedelta(microseconds={value // _dt.timedelta(microseconds=1)})"
    if isinstance(value, uuid.UUID):
        return q(str(value))
    if isinstance(value, (bytes, bytearray)):
        return repr(bytes(value))
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(literal(item, helpers) for item in value) + "]"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{literal(key, helpers)}: {literal(item, helpers)}" for key, item in value.items()) + "}"
    raise NoPandas(f"The value {shorten(str(value))} has no pandas form here.")


# ---------------------------------------------------------------- DuckDB: the parser and the types

_lock = threading.RLock()
_con: duckdb.DuckDBPyConnection | None = None


def _db() -> duckdb.DuckDBPyConnection:
    global _con
    if _con is None:
        _con = connect(threads=1)
    return _con


def _query(sql: str, params: list | None = None) -> list[tuple]:
    with _lock:
        return _db().execute(sql, params or []).fetchall()


def _parse(expr: str) -> dict:
    """The statement `SELECT (expr)` as DuckDB's parser writes it in JSON."""
    found = json.loads(_query("SELECT json_serialize_sql(?)", [f"SELECT (\n{expr}\n)"])[0][0])
    if found.get("error"):
        raise UserError(f'The formula "{shorten(expr)}" could not be read: {found.get("error_message", "")}'.strip())
    statements = found.get("statements") or []
    node = statements[0]["node"] if statements else {}
    if len(statements) != 1 or node.get("type") != "SELECT_NODE" or len(node.get("select_list") or []) != 1:
        raise UserError(f'The formula "{shorten(expr)}" must be a single expression.')
    return found


def _sql_of(statement: dict, nodes: list[dict]) -> str:
    """`SELECT node AS c0, ...` written back as SQL from the parsed nodes."""
    whole = copy.deepcopy(statement)
    listed = []
    for number, node in enumerate(nodes):
        item = copy.deepcopy(node)
        item["alias"] = f"c{number}"
        listed.append(item)
    whole["statements"][0]["node"]["select_list"] = listed
    return _query("SELECT json_deserialize_sql(?)", [json.dumps(whole)])[0][0]


def _table(columns: list[dict]) -> str:
    """A temporary empty table of these columns (and the hidden ones) to ask DuckDB for types."""
    listed = [f"{qi(one['name'])} {one['type']}" for one in columns if one["name"] not in (RID, ORD)]
    listed += [f"{RID} VARCHAR", f"{ORD} BIGINT"]
    _db().execute(f"CREATE OR REPLACE TEMP TABLE __formula_types ({', '.join(listed)})")
    return "__formula_types"


_CHILD_KEYS = ("children", "left", "right", "child", "input", "lower", "upper", "else_expr", "partitions", "start_expr",
               "end_expr", "offset_expr", "default_expr", "filter_expr")  # fmt: skip


def _kids(node: dict) -> list[dict]:
    """The expressions right under a node (a lambda's are left out: they read its arguments)."""
    found = []
    for key in _CHILD_KEYS:
        value = node.get(key)
        if isinstance(value, dict) and "class" in value:
            found.append(value)
        elif isinstance(value, list):
            found += [item for item in value if isinstance(item, dict) and "class" in item]
    for check in node.get("case_checks") or []:
        found += [check["when_expr"], check["then_expr"]]
    for order in node.get("orders") or []:
        if isinstance(order.get("expression"), dict):
            found.append(order["expression"])
    return [item for item in found if item.get("class") != "LAMBDA"]


def _every(node: dict) -> list[dict]:
    listed = [node]
    for kid in _kids(node):
        listed += _every(kid)
    return listed


def _types(statement: dict, nodes: list[dict], columns: list[dict]) -> dict[int, str | None]:
    """{id(node): its DuckDB type} for the nodes DuckDB can type on their own."""
    found: dict[int, str | None] = {}
    wanted = [node for node in nodes if node.get("class") not in ("LAMBDA",)]
    if not wanted:
        return found
    with _lock:
        table = _table(columns)

        def describe(group: list[dict]) -> list[str]:
            select = _sql_of(statement, group)
            return [row[1] for row in _db().execute(f"DESCRIBE {select} FROM {table}").fetchall()]

        try:
            for node, kind in zip(wanted, describe(wanted)):
                found[id(node)] = kind
        except duckdb.Error:
            for node in wanted:
                try:
                    found[id(node)] = describe([node])[0]
                except duckdb.Error:
                    found[id(node)] = None
    return found


# ---------------------------------------------------------------- saved formulas and named values


def _prepared(expr: str, recipe: dict | None) -> str:
    """The formula with the recipe's named values written in."""
    if recipe and recipe.get("values") and "{" in expr:
        from app import values

        expr = values.fill({"expr": expr}, recipe.get("values"))["expr"]
    return expr


def _inline(node: Any, saved: dict[str, tuple[tuple[str, ...], dict]], depth: int = 0) -> Any:
    """Calls of saved formulas replaced by their bodies, the arguments written in."""
    if isinstance(node, list):
        return [_inline(item, saved, depth) for item in node]
    if not isinstance(node, dict):
        return node
    node = {key: _inline(value, saved, depth) for key, value in node.items()}
    if node.get("class") == "FUNCTION" and str(node.get("function_name", "")).lower() in saved and depth < 20:
        args, body = saved[node["function_name"].lower()]
        given = node.get("children") or []
        if len(given) != len(args):
            return node
        bound = {name.lower(): value for name, value in zip(args, given)}

        def put(part: Any) -> Any:
            if isinstance(part, list):
                return [put(item) for item in part]
            if not isinstance(part, dict):
                return part
            names = part.get("column_names")
            if part.get("class") == "COLUMN_REF" and names and len(names) == 1 and names[0].lower() in bound:
                return copy.deepcopy(bound[names[0].lower()])
            return {key: put(value) for key, value in part.items()}

        return _inline(put(copy.deepcopy(body)), saved, depth + 1)
    return node


def _saved(recipe: dict | None) -> dict[str, tuple[tuple[str, ...], dict]]:
    if not recipe or not recipe.get("functions"):
        return {}
    from app import functions

    found = {}
    for name, (args, body) in functions.definitions(recipe).items():
        try:
            found[name.lower()] = (args, _parse(body)["statements"][0]["node"]["select_list"][0])
        except (UserError, KeyError, IndexError, TypeError):
            continue
    return found


# ---------------------------------------------------------------- one translated part


class _E:
    """A translated part: its code, whether it is a Series on the frame's index (else one value),
    the type the engine gives it, and the type pandas gives it (None when not known)."""

    __slots__ = ("code", "series", "type", "ptype", "full", "interval")

    def __init__(self, code: str, series: bool, type_: str | None, ptype: str | None = None, full: bool = False, interval: Any = None):
        self.code = code
        self.series = series
        self.type = type_
        self.ptype = ptype
        self.full = full  # never blank (a Series of isna(), a count ...)
        self.interval = interval  # ("delta" | "months", code of the amount, the amount when it is a literal)


_COMPARE = {"COMPARE_EQUAL": "==", "COMPARE_NOTEQUAL": "!=", "COMPARE_LESSTHAN": "<", "COMPARE_GREATERTHAN": ">",
            "COMPARE_LESSTHANOREQUALTO": "<=", "COMPARE_GREATERTHANOREQUALTO": ">="}  # fmt: skip
_CLOCK = {"current_date", "current_timestamp", "now", "get_current_timestamp", "current_localtimestamp", "today", "current_time",
          "localtimestamp", "transaction_timestamp", "get_current_time"}  # fmt: skip
_INTERVALS = {"to_years": ("months", 12), "to_months": ("months", 1), "to_decades": ("months", 120), "to_centuries": ("months", 1200),
              "to_millennia": ("months", 12000), "to_weeks": ("weeks", 1), "to_days": ("days", 1), "to_hours": ("hours", 1),
              "to_minutes": ("minutes", 1), "to_seconds": ("seconds", 1), "to_milliseconds": ("milliseconds", 1),
              "to_microseconds": ("microseconds", 1)}  # fmt: skip
_TD_UNIT = {"weeks": "W", "days": "D", "hours": "h", "minutes": "min", "seconds": "s", "milliseconds": "ms", "microseconds": "us"}
_TEXT = "pd.ArrowDtype(pa.string())"


class _Translator:
    def __init__(self, columns: list[dict], frame: str, recipe: dict | None):
        self.columns = columns
        self.frame = frame
        self.recipe = recipe
        self.kit: list[str] = []  # names of kit helpers used
        self.extra: list[str] = []  # other helper texts (imports)
        self.types: dict[int, str | None] = {}
        self.scope: dict[str, tuple[str, str | None]] = {}  # lambda argument -> (its Python name, its type)
        self.statement: dict = {}

    # ---- reading
    def read(self, expr: str) -> dict:
        if not isinstance(expr, str) or not expr.strip():
            raise UserError("The formula is empty.")
        self.statement = _parse(_prepared(expr, self.recipe))
        root = self.statement["statements"][0]["node"]["select_list"][0]
        saved = _saved(self.recipe)
        if saved:
            root = _inline(root, saved)
            self.statement["statements"][0]["node"]["select_list"] = [root]
        self.types = _types(self.statement, _every(root), self.columns)
        if self.types.get(id(root)) is None:
            self._bind_error(root)
        return root

    def _bind_error(self, root: dict) -> None:
        with _lock:
            table = _table(self.columns)
            try:
                _db().execute(f"DESCRIBE {_sql_of(self.statement, [root])} FROM {table}")
            except duckdb.Error as exc:
                from app.sqlutil import db_error

                raise db_error(exc, "The formula") from None

    # ---- pieces
    def use(self, *names: str) -> None:
        for name in names:
            if name not in self.kit:
                self.kit.append(name)

    def need(self, text: str) -> None:
        if text not in self.extra:
            self.extra.append(text)

    def helpers(self) -> list[str]:
        return [*self.extra, *kit.source(self.kit)]

    def index(self) -> str:
        return f"{self.frame}.index"

    def s(self, e: _E, type_: str | None = None) -> _E:
        """`e` as a Series on the frame's index."""
        if e.series:
            return e
        kind = type_ or e.type
        dtype = f", dtype={dtype_code(kind)}" if kind and kind != '"NULL"' and _family(kind) != "other" else ""
        return _E(f"pd.Series({e.code}, index={self.index()}{dtype})", True, kind, kind if dtype else None, e.full)

    def typed(self, e: _E, kind: str | None) -> _E:
        """`e` with pandas holding it in the type `kind` (a cast only where pandas would give another)."""
        if kind is None or not e.series:
            return e
        if e.ptype == kind:
            return e
        return _E(f"{_wrap(e.code)}.astype({dtype_code(kind)})", True, kind, kind, e.full)

    def r(self, e: _E) -> str:
        """`e`'s code ready to have a method called on it."""
        return _wrap(e.code)

    def refuse(self, what: str) -> NoReturn:
        raise NoPandas(f"No pandas for {what}.")

    def row_wise(self, function: str, args: list[_E], type_: str | None, strict: bool = True) -> _E:
        """A plain-Python function worked out row by row (helper each_row), typed as the engine types it."""
        self.use("each_row")
        if not any(arg.series for arg in args):
            args = [self.s(args[0]), *args[1:]] if args else args
        listed = ", ".join(arg.code for arg in args)
        extra = "" if strict else ", strict=False"
        e = _E(f"each_row({function}, {listed}{extra})", True, type_, None)
        return self.typed(e, type_) if type_ else e

    # ---- the walk
    def t(self, node: dict, truthy: bool = False) -> _E:
        kind = node.get("class")
        method = getattr(self, f"_{str(kind).lower()}", None)
        if method is None:
            self.refuse(f"{str(kind).lower().replace('_', ' ')} expressions")
        return method(node, truthy)

    def type_of(self, node: dict) -> str | None:
        return self.types.get(id(node))

    # constants
    def value_of(self, node: dict) -> Any:
        """The Python value of a constant (also DATE '...' and the like); raises KeyError otherwise."""
        if node.get("class") == "CONSTANT":
            value = node["value"]
            if value.get("is_null"):
                return None
            kind = value["type"]["id"]
            raw = value.get("value")
            if kind == "HUGEINT" or kind == "UHUGEINT":
                return (int(raw["upper"]) << 64) + int(raw["lower"])
            if kind == "DECIMAL":
                return decimal.Decimal(int(raw)).scaleb(-int(value["type"]["type_info"]["scale"]))
            if kind in ("INTEGER", "BIGINT", "SMALLINT", "TINYINT", "UBIGINT", "UINTEGER", "USMALLINT", "UTINYINT"):
                return int(raw)
            if kind in ("DOUBLE", "FLOAT"):
                return float(raw)
            if kind == "BOOLEAN":
                return bool(raw)
            if kind == "VARCHAR":
                return str(raw)
            raise KeyError(kind)
        if node.get("class") == "CAST" and node["child"].get("class") == "CONSTANT" and not node.get("try_cast"):
            kind = self.type_of(node)
            if _family(kind) in ("date", "datetime", "bool", "int", "float", "decimal", "text") or kind in ("TIME", "UUID"):
                with _lock:
                    return _db().execute(_sql_of(self.statement, [node])).fetchone()[0]
        if node.get("class") == "FUNCTION" and node.get("function_name") == "-" and len(node.get("children") or []) == 1:
            inner = self.value_of(node["children"][0])
            if isinstance(inner, (int, float, decimal.Decimal)) and not isinstance(inner, bool):
                return -inner
        raise KeyError(node.get("class"))

    def constant(self, node: dict) -> tuple[bool, Any]:
        try:
            return True, self.value_of(node)
        except KeyError:
            return False, None

    def _constant(self, node: dict, truthy: bool) -> _E:
        value = self.value_of(node)
        kind = self.type_of(node)
        if isinstance(value, decimal.Decimal):
            value = float(value)  # written as a decimal by the operations that keep decimals (see _exact)
        return _E(literal(value, self.extra), False, kind, kind, value is not None)

    def _exact(self, node: dict, e: _E) -> _E:
        """A decimal literal kept exact (decimal.Decimal) where the engine works in decimals."""
        found, value = self.constant(node)
        if found and isinstance(value, decimal.Decimal):
            return _E(literal(value, self.extra), False, e.type, e.type, True)
        return e

    def _cast(self, node: dict, truthy: bool) -> _E:
        found, value = self.constant(node)
        kind = self.type_of(node)
        if found:
            if isinstance(value, decimal.Decimal):
                value = float(value)
            return _E(literal(value, self.extra), False, kind, kind, value is not None)
        child = self.t(node["child"])
        return self.cast(child, kind, bool(node.get("try_cast")))

    def cast(self, e: _E, kind: str | None, try_: bool = False) -> _E:
        if kind is None:
            self.refuse("this CAST")
        source, target = _family(e.type), _family(kind)
        if e.type == kind:
            return e
        if e.type == '"NULL"' or (not e.series and e.code == "pd.NA"):
            return self.s(_E("pd.NA", False, kind, kind))
        e = self.s(e)
        strict = "" if not try_ else ", strict=False"
        if kind == "UUID" and source == "text":
            self.use("cast_as")
            return self.typed(_E(f"cast_as({e.code}, {q(kind)}{strict})", True, kind, None), kind)
        if target == "text":
            if source == "text":
                return _E(e.code, True, kind, e.ptype)
            if source in ("int", "bool", "date") or source == "decimal":
                return _E(f"{self.r(e)}.astype({_TEXT})", True, kind, kind)
            self.use("as_text")
            return _E(f"as_text({e.code})", True, kind, kind)
        if target in ("int", "float", "decimal") and source in ("int", "bool", "float", "decimal"):
            if target == "decimal" and source in ("int", "bool"):
                self.use("cast_as")
                return self.typed(_E(f"cast_as({e.code}, {q(kind)})", True, kind, None), kind)
            if target == "int" and source == "float":
                return _E(f"{self.r(e)}.round().astype({dtype_code(kind)})", True, kind, kind)  # a tie goes to the even number, as in DuckDB
            if target in ("int", "decimal") and source == "decimal" or (target == "decimal" and source == "float"):
                self.use("cast_as")
                return self.typed(_E(f"cast_as({e.code}, {q(kind)}{strict})", True, kind, None), kind)
            return _E(f"{self.r(e)}.astype({dtype_code(kind)})", True, kind, kind)
        if target == "bool" and source in _NUMERIC:
            return _E(f"({self.r(e)} != 0)", True, kind, kind)
        if target == "datetime" and source == "date" and kind == "TIMESTAMP":
            return _E(f"{self.r(e)}.astype({dtype_code(kind)})", True, kind, kind)
        if target == "date" and source in ("datetime",):
            return _E(f"{self.r(e)}.astype({dtype_code(kind)})", True, kind, kind)
        if target == "date" and source == "zoned":
            return _E(f'{self.r(e)}.dt.tz_convert("UTC").dt.tz_localize(None).astype({dtype_code(kind)})', True, kind, kind)
        if kind == "TIMESTAMP" and source == "zoned":
            return _E(f'{self.r(e)}.dt.tz_convert("UTC").dt.tz_localize(None)', True, kind, kind)
        if target == "zoned" and source in ("datetime", "date"):
            stamps = e.code if source == "datetime" else f'{self.r(e)}.astype("timestamp[us][pyarrow]")'
            return _E(f'{_wrap(stamps)}.dt.tz_localize("UTC")', True, kind, kind)
        if source == "text" and (target in _NUMERIC or target in ("bool", "date", "datetime") or kind == "UUID"):
            self.use("cast_as")
            return self.typed(_E(f"cast_as({e.code}, {q(kind)}{strict})", True, kind, None), kind)
        if target == "list" and source == "list":
            return self.typed(e, kind)
        self.refuse(f"CAST from {e.type} to {kind}")

    # column names
    def _column_ref(self, node: dict, truthy: bool) -> _E:
        names = node["column_names"]
        kind = self.type_of(node)
        if len(names) == 1:
            name = names[0]
            if name in self.scope:
                variable, typed = self.scope[name]
                return _E(variable, True, typed, typed)
            if name.lower() in self.scope:
                variable, typed = self.scope[name.lower()]
                return _E(variable, True, typed, typed)
            found = find_column(self.columns, name)
            if found is not None:
                return _E(column(found["name"], self.frame), True, found["type"], found["type"])
            if name == RID:
                return _E(f"pd.Series({self.index()}.astype(str), index={self.index()}, dtype={_TEXT})", True, "VARCHAR", "VARCHAR", True)
            if name == ORD:
                return _E(f'pd.Series(range(1, len({self.frame}) + 1), index={self.index()}, dtype="int64[pyarrow]")', True, "BIGINT", "BIGINT", True)
            if name.lower() in _CLOCK:
                return self.clock(name.lower(), kind)
            raise UserError(f'There is no column called "{name}".')
        base = {"class": "COLUMN_REF", "column_names": names[:1]}
        head = names[0]
        if head in self.scope or head.lower() in self.scope or find_column(self.columns, head) is not None:
            record = self._column_ref(base, False)
            for field in names[1:]:
                record = self.field(record, field, None)
            return _E(record.code, True, kind, None if record.ptype is None else kind)
        self.refuse(f"the name {'.'.join(names)}")

    def field(self, record: _E, name: str, kind: str | None) -> _E:
        if _family(record.type) == "map":
            return self.row_wise(f"lambda pairs: dict(pairs).get({q(name)})", [record], kind)
        return _E(f"{self.r(record)}.struct.field({q(name)})", True, kind, kind)

    def clock(self, name: str, kind: str | None) -> _E:
        if name in ("current_date", "today"):
            return _E('pd.Timestamp.now(tz="UTC").date()', False, "DATE", "DATE", True)
        if name in ("current_localtimestamp", "localtimestamp"):
            return _E('pd.Timestamp.now(tz="UTC").tz_localize(None)', False, "TIMESTAMP", "TIMESTAMP", True)
        if name in ("current_time", "get_current_time"):
            self.refuse(name)
        return _E('pd.Timestamp.now(tz="UTC")', False, kind or "TIMESTAMP WITH TIME ZONE", kind, True)

    # AND, OR, NOT, IS NULL, IN
    def _conjunction(self, node: dict, truthy: bool) -> _E:
        joiner = " & " if node["type"] == "CONJUNCTION_AND" else " | "
        parts = [self.s(self.t(kid, truthy)) for kid in node["children"]]
        full = all(part.full for part in parts)
        return _E(joiner.join(_wrap(part.code) for part in parts), True, "BOOLEAN", "BOOLEAN" if all(p.ptype == "BOOLEAN" for p in parts) else None, full)

    def _operator(self, node: dict, truthy: bool) -> _E:
        kind = node["type"]
        kids = node.get("children") or []
        if kind == "OPERATOR_NOT":
            inner = self.s(self.t(kids[0]))
            return _E(f"~{_wrap(inner.code)}", True, "BOOLEAN", inner.ptype, inner.full)
        if kind in ("OPERATOR_IS_NULL", "OPERATOR_IS_NOT_NULL"):
            inner = self.t(kids[0])
            if not inner.series:
                return _E("True" if (inner.code == "pd.NA") == (kind == "OPERATOR_IS_NULL") else "False", False, "BOOLEAN", "BOOLEAN", True)
            word = "isna" if kind == "OPERATOR_IS_NULL" else "notna"
            return _E(f"{self.r(inner)}.{word}()", True, "BOOLEAN", None, True)
        if kind in ("COMPARE_IN", "COMPARE_NOT_IN"):
            return self.within(node, kids, kind == "COMPARE_NOT_IN", truthy)
        if kind == "OPERATOR_COALESCE":
            want = self.type_of(node)
            parts = [self.t(kid) for kid in kids]
            first = self.typed(self.s(parts[0], want), want)
            code = self.r(first)
            for part in parts[1:]:
                part = self.typed(part, want) if part.series else part
                code = f"{code}.fillna({part.code})"
            return _E(code, True, want, first.ptype, any(part.full for part in parts))
        if kind == "ARRAY_EXTRACT":
            return self.extract(node, kids)
        if kind == "ARRAY_SLICE":
            return self.call("list_slice", node, kids)
        if kind == "STRUCT_EXTRACT":
            return self.call("struct_extract", node, kids)
        self.refuse(kind.lower().replace("_", " "))

    def within(self, node: dict, kids: list[dict], negate: bool, truthy: bool) -> _E:
        """x IN (...) / NOT IN with SQL's three values: no match and a blank on either side is blank."""
        subject = self.s(self.t(kids[0]))
        values, others = [], []
        for kid in kids[1:]:
            found, value = self.constant(kid)
            if found:
                values.append(self.fit(value, subject.type))
            else:
                others.append(self.t(kid))
        if others:  # x IN (a, b) with columns: equal to one of them
            parts = [self.compare(subject, "==", other) for other in others]
            known = [value for value in values if value is not None]
            if known:
                parts.append(_E(f"{self.r(subject)}.isin({literal(known, self.extra)})", True, "BOOLEAN", None))
            e = _E(" | ".join(_wrap(part.code) for part in parts), True, "BOOLEAN", None)
            return _E(f"~{_wrap(e.code)}", True, "BOOLEAN", None) if negate else e
        known = [value for value in values if value is not None]
        has_blank = len(known) < len(values)
        test = f"{self.r(subject)}.isin({literal(known, self.extra)})"
        blank = f'pd.Series(pd.NA, index={self.index()}, dtype="bool[pyarrow]")'
        if not negate:
            if truthy:
                return _E(test, True, "BOOLEAN", None, True)
            if has_blank:
                return _E(f"{blank}.mask({test}, True)", True, "BOOLEAN", "BOOLEAN")
            return _E(f'{test}.astype("bool[pyarrow]").mask({self.r(subject)}.isna())', True, "BOOLEAN", "BOOLEAN")
        if has_blank:  # NOT IN a list with a blank in it is never true
            return _E(f"{blank}.mask({test}, False)", True, "BOOLEAN", "BOOLEAN")
        if truthy:
            return _E(f"~{test} & {self.r(subject)}.notna()", True, "BOOLEAN", None, True)
        return _E(f'(~{test}).astype("bool[pyarrow]").mask({self.r(subject)}.isna())', True, "BOOLEAN", "BOOLEAN")

    def fit(self, value: Any, kind: str | None) -> Any:
        """A literal as the engine reads it next to a value of type `kind` ('2026-01-01' next to a date)."""
        family = _family(kind)
        if not isinstance(value, str):
            if isinstance(value, decimal.Decimal):
                return float(value) if family == "float" else value if family == "decimal" else float(value) if value != int(value) else int(value)
            return value
        try:
            if family == "date":
                return _dt.date.fromisoformat(value.strip()[:10])
            if family == "datetime":
                return _dt.datetime.fromisoformat(value.strip())
            if family == "int":
                return int(value.strip())
            if family in ("float", "decimal"):
                return float(value.strip())
            if family == "bool":
                return value.strip().lower() in ("true", "t", "yes", "y", "1", "on")
        except ValueError:
            self.refuse(f"comparing {kind} with the text {shorten(value)}")
        return value

    # comparisons
    def _comparison(self, node: dict, truthy: bool) -> _E:
        kind = node["type"]
        left, right = self.t(node["left"]), self.t(node["right"])
        if kind in ("COMPARE_DISTINCT_FROM", "COMPARE_NOT_DISTINCT_FROM"):
            left, right = self.pair(left, right, node["left"], node["right"])
            left = self.s(left)
            self.use("same")
            e = _E(f"same({left.code}, {right.code})", True, "BOOLEAN", None, True)
            return _E(f"~{e.code}", True, "BOOLEAN", None, True) if kind == "COMPARE_DISTINCT_FROM" else e
        if kind not in _COMPARE:
            self.refuse(kind.lower().replace("_", " "))
        left, right = self.pair(left, right, node["left"], node["right"])
        return self.compare(left, _COMPARE[kind], right)

    def pair(self, left: _E, right: _E, left_node: dict, right_node: dict) -> tuple[_E, _E]:
        """Two sides made comparable the way DuckDB makes them: a text literal read as the other
        side's type, a date next to a date-time read as a date-time."""
        for one, other, node in ((left, right, left_node), (right, left, right_node)):
            found, value = self.constant(node)
            if found and isinstance(value, str) and _family(other.type) not in ("text", "other", ""):
                fitted = _E(literal(self.fit(value, other.type), self.extra), False, other.type, other.type, True)
                if one is left:
                    left = fitted
                else:
                    right = fitted
        families = {_family(left.type), _family(right.type)}
        if families == {"date", "datetime"}:
            for side in (left, right):
                if not side.series and _family(side.type) == "date" and side.code.endswith(".date()"):
                    stamp = _E(side.code[: -len(".date()")], False, "TIMESTAMP", "TIMESTAMP", side.full)
                    left, right = (stamp, right) if side is left else (left, stamp)
            left, right = (self.cast(side, "TIMESTAMP") if _family(side.type) == "date" and side.series else side for side in (left, right))
        elif "text" in families and families & {"int", "float", "decimal", "date", "datetime", "bool"} and len(families) == 2:
            text_side = left if _family(left.type) == "text" else right
            other_side = right if text_side is left else left
            if text_side.series:
                cast = self.cast(text_side, other_side.type)
                left, right = (cast, right) if text_side is left else (left, cast)
        return left, right

    def compare(self, left: _E, op: str, right: _E) -> _E:
        if not left.series and not right.series:
            left = self.s(left)
        return _E(f"{_wrap(left.code)} {op} {_wrap(right.code)}", True, "BOOLEAN", "BOOLEAN" if left.ptype and right.ptype else None)

    def _between(self, node: dict, truthy: bool) -> _E:
        subject = self.s(self.t(node["input"]))
        low, high = self.t(node["lower"]), self.t(node["upper"])
        subject, low = self.pair(subject, low, node["input"], node["lower"])
        subject, high = self.pair(subject, high, node["input"], node["upper"])
        return _E(f"{self.r(subject)}.between({low.code}, {high.code})", True, "BOOLEAN", None)

    # CASE and if()
    def _case(self, node: dict, truthy: bool) -> _E:
        want = self.type_of(node)
        default = self.t(node["else_expr"]) if node.get("else_expr") else _E("pd.NA", False, want)
        start = self.typed(self.s(default if default.code != "pd.NA" else _E("pd.NA", False, want), want), want)
        pairs = []
        for check in node["case_checks"]:
            when = self.mask(check["when_expr"])
            then = self.t(check["then_expr"])
            then = self.typed(then, want) if then.series else self._exact(check["then_expr"], then)
            if not then.series and then.code == "pd.NA":
                then = self.s(then, want)
            pairs.append(f"({when}, {then.code})")
        return _E(f"{self.r(start)}.case_when([{', '.join(pairs)}])", True, want, None)  # case_when may widen the type: cast after

    def mask(self, node: dict) -> str:
        """A yes / no condition where a blank counts as no."""
        e = self.t(node, truthy=True)
        if not e.series:
            return self.s(e, "BOOLEAN").code + (".fillna(False)" if e.code == "pd.NA" else "")
        return e.code if e.full else f"{_wrap(e.code)}.fillna(False)"

    # functions and operators
    def _function(self, node: dict, truthy: bool) -> _E:
        name = str(node["function_name"]).lower()
        return self.call(name, node, node.get("children") or [], truthy)

    def call(self, name: str, node: dict, kids: list[dict], truthy: bool = False) -> _E:
        if node.get("distinct") and name not in ("count", "list", "array_agg"):
            self.refuse(f"{name}(DISTINCT ...)")
        method = _FUNCTIONS.get(name)
        if method is None:
            self.refuse(name)
        return method(self, node, kids, self.type_of(node))

    def args(self, kids: list[dict]) -> list[_E]:
        return [self.t(kid) for kid in kids]

    def literal_arg(self, kids: list[dict], at: int, what: str, default: Any = KeyError) -> Any:
        if at >= len(kids):
            if default is KeyError:
                self.refuse(what)
            return default
        found, value = self.constant(kids[at])
        if not found:
            self.refuse(what)
        return value

    def extract(self, node: dict, kids: list[dict]) -> _E:
        subject = self.t(kids[0])
        kind = self.type_of(node)
        found, value = self.constant(kids[1])
        family = _family(subject.type)
        if family == "struct" and found:
            return self.field(subject, str(value), kind)
        if family == "map":
            key = self.t(kids[1])
            return self.row_wise("lambda pairs, key: dict(pairs).get(key)", [subject, key], kind)
        if family == "text":
            position = self.t(kids[1])
            self.use("substring")
            return self.row_wise("lambda text, at: substring(text, at, 1)", [subject, position], kind)
        position = self.t(kids[1])
        self.use("list_item")
        return self.row_wise("list_item", [subject, position], kind)


# ---------------------------------------------------------------- the functions

_FUNCTIONS: dict[str, Callable[[_Translator, dict, list[dict], str | None], _E]] = {}


def _register(*names: str) -> Callable:
    def add(function: Callable) -> Callable:
        for name in names:
            _FUNCTIONS[name] = function
        return function

    return add


def _vector(method: str, ptype: str | None = "same") -> Callable:
    """A function that is one pandas method on its first argument: name(x, a, b) -> x.method(a, b)."""

    def make(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
        args = tr.args(kids)
        subject = tr.s(args[0])
        rest = ", ".join(arg.code for arg in args[1:])
        given = subject.type if ptype == "same" else ptype
        del rest
        e = _E(f"{tr.r(subject)}{method}", True, kind, given)
        return tr.typed(e, kind)

    return make


# -- arithmetic


@_register("+")
def _plus(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    if len(kids) == 1:
        return tr.t(kids[0])
    left, right = tr.args(kids)
    if right.interval or left.interval or "INTERVAL" in (left.type, right.type) and _family(kind) in ("datetime", "date", "zoned"):
        moment, span = (left, right) if (right.interval or right.type == "INTERVAL") else (right, left)
        return _shift(tr, moment, span, 1, kind)
    if _family(left.type) == "date" and _family(right.type) == "int" or _family(right.type) == "date" and _family(left.type) == "int":
        day, count = (left, right) if _family(left.type) == "date" else (right, left)
        day = tr.s(day)
        return _E(f'({tr.r(day)}.astype("timestamp[s][pyarrow]") + {_wrap(count.code)} * pd.Timedelta(days=1)).astype("date32[pyarrow]")', True, kind, "DATE")
    return _arith(tr, node, kids, left, right, "+", kind)


@_register("-")
def _minus(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    if len(kids) == 1:
        inner = tr.t(kids[0])
        if not inner.series:
            return _E(f"-{_wrap(inner.code)}", False, kind, kind, inner.full)
        return tr.typed(_E(f"-{_wrap(inner.code)}", True, kind, inner.ptype), kind)
    left, right = tr.args(kids)
    families = (_family(left.type), _family(right.type))
    if right.interval or (right.type == "INTERVAL" and _family(kind) in ("datetime", "date", "zoned")):
        return _shift(tr, left, right, -1, kind)
    if families == ("date", "date"):
        left = tr.s(left)
        later = f'{tr.r(left)}.astype("timestamp[s][pyarrow]")'
        earlier = f'{tr.r(right)}.astype("timestamp[s][pyarrow]")' if right.series else f"pd.Timestamp({right.code})"
        return tr.typed(_E(f"({later} - {earlier}).dt.days", True, kind, None), kind)
    if families == ("date", "int"):
        left = tr.s(left)
        return _E(f'({tr.r(left)}.astype("timestamp[s][pyarrow]") - {_wrap(right.code)} * pd.Timedelta(days=1)).astype("date32[pyarrow]")', True, kind, "DATE")
    if "datetime" in families or "date" in families or "zoned" in families:
        tr.refuse("subtracting date-times (a time span)")
    return _arith(tr, node, kids, left, right, "-", kind)


def _shift(tr: _Translator, moment: _E, span: _E, sign: int, kind: str | None) -> _E:
    """A date or date-time moved by an interval: a fixed time span, or whole months."""
    moment = tr.s(moment)
    if span.interval is None:  # a column of time spans: months, then days, then the rest, row by row
        step = "+" if sign > 0 else "-"
        stamps = moment.code if _family(moment.type) != "date" else f'{tr.r(moment)}.astype("timestamp[us][pyarrow]")'
        moved = f"lambda when, span: when {step} pd.DateOffset(months=span.months, days=span.days) {step} pd.Timedelta(nanoseconds=span.nanoseconds)"
        return tr.row_wise(moved, [_E(stamps, True, "TIMESTAMP"), span], kind)
    family = _family(moment.type)
    if family not in ("date", "datetime", "zoned"):
        tr.refuse(f"adding a time span to {moment.type}")
    stamps = moment.code if family != "date" else f'{tr.r(moment)}.astype("timestamp[us][pyarrow]")'
    what, amount = span.interval[0], span.interval[1]
    if what == "months":
        tr.use("months_after")
        moved = f"months_after({stamps}, {amount if sign > 0 else '-' + _wrap(amount)})"
        return tr.typed(_E(moved, True, kind, "TIMESTAMP" if family != "zoned" else None), kind)
    op = "+" if sign > 0 else "-"
    return tr.typed(_E(f"{_wrap(stamps)} {op} {span.code}", True, kind, "TIMESTAMP" if family != "zoned" else kind), kind)


def _interval(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    """INTERVAL n UNIT (DuckDB writes it as to_days(n) ...)."""
    name = node["function_name"].lower()
    unit, times = _INTERVALS[name]
    inner = kids[0]
    while inner.get("class") == "CAST" or (inner.get("class") == "FUNCTION" and inner.get("function_name") == "trunc"):
        inner = inner["child"] if inner.get("class") == "CAST" else inner["children"][0]
    found, value = tr.constant(inner)
    amount = tr.t(inner) if not found else None
    if unit == "months":
        count = (f"{int(value) * times}" if found else f"{_wrap(amount.code)} * {times}" if times != 1 else amount.code)
        return _E(f"pd.DateOffset(months={count})", False, "INTERVAL", None, True, ("months", count))
    if found:
        number = int(value) if float(value).is_integer() else float(value)
        return _E(f"pd.Timedelta({unit}={number})", False, "INTERVAL", None, True, ("delta", str(number)))
    return _E(f"{_wrap(amount.code)} * pd.Timedelta({unit}=1)", True, "INTERVAL", None, False, ("delta", amount.code))


for _name in _INTERVALS:
    _FUNCTIONS[_name] = _interval


def _huge(tr: _Translator, left: _E, right: _E, op: str, kind: str | None) -> _E | None:
    """Whole numbers past 64 bits travel as decimals of 38 digits, which Arrow's arithmetic would widen
    past what it holds: worked out with Python's exact numbers instead."""
    if "HUGEINT" not in (kind, left.type, right.type) or _family(kind) not in ("int", "decimal", "float"):
        return None
    body = {"//": "None if b == 0 else a // b", "%": "None if b == 0 else a % b", "/": "None if b == 0 else a / b"}.get(op, f"a {op} b")
    return tr.row_wise(f"lambda a, b: {body}", [left, right], kind)


def _arith(tr: _Translator, node: dict, kids: list[dict], left: _E, right: _E, op: str, kind: str | None) -> _E:
    huge = _huge(tr, left, right, op, kind)
    if huge is not None:
        return huge
    if _family(kind) == "decimal":
        left, right = tr._exact(kids[0], left), tr._exact(kids[1], right)
    if not left.series and not right.series:
        left = tr.s(left)
    return tr.typed(_E(f"{_wrap(left.code)} {op} {_wrap(right.code)}", True, kind, _arith_type(left, right, kind)), kind)


def _arith_type(left: _E, right: _E, kind: str | None) -> str | None:
    """The type pandas gives `left op right` when it is sure to be the engine's (else None: cast)."""
    sides = (left, right)
    if kind == "DOUBLE" and all(_family(side.type) in ("int", "float") for side in sides):
        if any(side.series and side.ptype == "DOUBLE" for side in sides):
            return "DOUBLE"
    if kind == "BIGINT" and all((side.series and side.ptype == "BIGINT") or (not side.series and _family(side.type) == "int") for side in sides):
        return "BIGINT"
    return None


@_register("*")
def _times(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    left, right = tr.args(kids)
    return _arith(tr, node, kids, left, right, "*", kind)


@_register("/")
def _divide(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    left, right = tr.args(kids)
    guarded = kids[1].get("function_name") == "nullif" and tr.constant(kids[1]["children"][1]) in ((True, 0), (True, 0.0))
    if right.series and not guarded and not re.fullmatch(r'\w+\["(?:[^"\\]|\\.)*"\]', right.code):
        tr.use("divide")  # by zero is blank, as in Auger
        left = tr.s(left) if not left.series else left
        return tr.typed(_E(f"divide({left.code}, {right.code})", True, kind, None), kind)
    if right.series and not guarded:
        right = _E(f"{tr.r(right)}.mask({tr.r(right)} == 0)", True, right.type, right.ptype)  # by zero is blank, as in Auger
    elif right.code in ("0", "0.0"):
        return tr.s(_E("pd.NA", False, kind, kind))
    if not left.series and not right.series:
        left = tr.s(left)
    if _family(left.type) in ("int",) and _family(right.type) in ("int",) and _family(kind) == "float":
        return tr.typed(_E(f"{_wrap(left.code)} / {_wrap(right.code)}", True, kind, "DOUBLE"), kind)
    return _arith(tr, node, kids, left, right, "/", kind)


@_register("//", "divide")
def _whole_divide(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    left, right = tr.args(kids)
    huge = _huge(tr, left, right, "//", kind)
    if huge is not None:
        return huge
    if _family(left.type) == "int" and _family(right.type) == "int":
        tr.use("int_divide")
        left = tr.s(left) if not right.series else left
        return tr.typed(_E(f"int_divide({left.code}, {right.code})", True, kind, None), kind)
    return _divide(tr, node, kids, kind)


@_register("%", "mod")
def _remainder(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    left, right = tr.args(kids)
    huge = _huge(tr, left, right, "%", kind)
    if huge is not None:
        return huge
    tr.use("remainder")
    left = tr.s(left) if not right.series else left
    return tr.typed(_E(f"remainder({left.code}, {right.code})", True, kind, None), kind)


@_register("**", "^", "pow", "power")
def _power(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    left, right = tr.args(kids)
    left = tr.s(left)
    base = left.code if _family(left.type) == "float" else f'{tr.r(left)}.astype("double[pyarrow]")'
    return tr.typed(_E(f"{_wrap(base)} ** {_wrap(right.code)}", True, kind, "DOUBLE"), kind)


def _bits(op: str) -> Callable:
    def make(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
        args = tr.args(kids)
        if len(args) == 1:
            return tr.row_wise("lambda a: ~a", args, kind)
        return tr.row_wise(f"lambda a, b: a {op} b", args, kind)

    return make


for _op, _python in (("<<", "<<"), (">>", ">>"), ("&", "&"), ("|", "|"), ("xor", "^"), ("~", "~")):
    _FUNCTIONS[_op] = _bits(_python)


# -- numbers


def _numpy(function: str) -> Callable:
    """A numpy function on a column of numbers; a value that is not defined (log of 0) is blank."""

    def make(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
        args = [tr.s(arg) if at == 0 else arg for at, arg in enumerate(tr.args(kids))]
        listed = ", ".join(arg.code for arg in args)
        return tr.typed(_E(f"{function}({listed})", True, kind, None), kind)

    return make


for _name, _function in (("sqrt", "np.sqrt"), ("exp", "np.exp"), ("ln", "np.log"), ("log10", "np.log10"), ("log2", "np.log2"),
                         ("sin", "np.sin"), ("cos", "np.cos"), ("tan", "np.tan"), ("asin", "np.arcsin"), ("acos", "np.arccos"),
                         ("atan", "np.arctan"), ("atan2", "np.arctan2"), ("sinh", "np.sinh"), ("cosh", "np.cosh"), ("tanh", "np.tanh"),
                         ("degrees", "np.degrees"), ("radians", "np.radians"), ("cbrt", "np.cbrt"), ("cot", "1 / np.tan")):  # fmt: skip
    _FUNCTIONS[_name] = _numpy(_function)


@_register("log")
def _log(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    args = tr.args(kids)
    if len(args) == 1:
        return _numpy("np.log10")(tr, node, kids, kind)
    base, value = args
    value = tr.s(value)
    return tr.typed(_E(f"np.log({value.code}) / np.log({base.code})", True, kind, None), kind)


def _clock_call(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.clock(node["function_name"].lower(), kind)


for _name in _CLOCK:
    _FUNCTIONS[_name] = _clock_call


@_register("pi")
def _pi(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return _E("np.pi", False, "DOUBLE", "DOUBLE", True)


@_register("abs")
def _abs(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    return tr.typed(_E(f"{tr.r(value)}.abs()", True, kind, value.ptype), kind)


@_register("sign")
def _sign(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return _numpy("np.sign")(tr, node, kids, kind)


@_register("round")
def _round(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    digits = tr.literal_arg(kids, 1, "round() with a number of digits that is not written out", 0)
    if _family(value.type) == "int" and digits >= 0:
        return tr.typed(value, kind)
    tr.use("round_half_away")
    return tr.typed(_E(f"round_half_away({value.code}, {digits})", True, kind, None), kind)


@_register("ceil", "ceiling")
def _ceil(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    if _family(value.type) == "int":
        return tr.typed(value, kind)
    return tr.typed(_E(f"np.ceil({value.code})", True, kind, None), kind)


@_register("floor")
def _floor(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    if _family(value.type) == "int":
        return tr.typed(value, kind)
    return tr.typed(_E(f"np.floor({value.code})", True, kind, None), kind)


@_register("trunc")
def _trunc(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    if _family(value.type) == "int":
        return tr.typed(value, kind)
    return tr.typed(_E(f"np.trunc({value.code})", True, kind, None), kind)


@_register("greatest", "least")
def _extreme(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    args = [tr.typed(tr.s(arg, kind), kind) if arg.series else arg for arg in tr.args(kids)]
    args = [arg if arg.series else tr.s(arg, kind) for arg in args]
    which = "max" if node["function_name"].lower() == "greatest" else "min"
    listed = ", ".join(arg.code for arg in args)
    return tr.typed(_E(f"pd.concat([{listed}], axis=1).{which}(axis=1)", True, kind, None), kind)  # blanks are left out, as in DuckDB


@_register("isnan")
def _isnan(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    return _E(f"{tr.r(value)}.ne({value.code})", True, "BOOLEAN", None)  # only NaN differs from itself; a blank stays blank


@_register("isinf")
def _isinf(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    return tr.typed(_E(f"{tr.r(value)}.abs() == np.inf", True, "BOOLEAN", "BOOLEAN"), kind)


@_register("random")
def _random(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return _E(f'pd.Series(np.random.random(len({tr.frame})), index={tr.index()}, dtype="double[pyarrow]")', True, "DOUBLE", "DOUBLE", True)


@_register("uuid", "gen_random_uuid")
def _uuid(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.need("import uuid")
    return tr.typed(_E(f"pd.Series([str(uuid.uuid4()) for _ in range(len({tr.frame}))], index={tr.index()}, dtype={_TEXT})", True, kind, "VARCHAR", True), kind)


@_register("hex", "to_hex")
def _hex(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.t(kids[0])
    if _family(value.type) == "text":
        return tr.row_wise('lambda text: text.encode("utf-8").hex().upper()', [value], kind)
    return tr.row_wise('lambda number: f"{number & 0xFFFFFFFFFFFFFFFF:X}"', [value], kind)


@_register("to_base")
def _to_base(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.need(_TO_BASE)
    return tr.row_wise("to_base", tr.args(kids), kind)


_TO_BASE = '''def to_base(number, base):
    """A whole number written in another base (2 to 36), as DuckDB's to_base."""
    digits = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    text = ""
    while True:
        number, rest = divmod(number, base)
        text = digits[rest] + text
        if number == 0:
            return text'''


# -- text


@_register("||", "concat")
def _concat(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    args = tr.args(kids)
    if node["function_name"].lower() == "concat":  # concat() leaves blanks out
        texts = [tr.cast(arg, "VARCHAR") if arg.series else arg for arg in args]
        texts = [arg if arg.series else tr.s(arg, "VARCHAR") for arg in texts]
        listed = ", ".join(arg.code for arg in texts)
        return tr.typed(_E(f'pd.concat([{listed}], axis=1).fillna("").sum(axis=1)', True, kind, None), kind)
    if _family(kind) == "list":
        return tr.row_wise("lambda a, b: [*a, *b]", args, kind)
    if _family(kind) == "blob":
        return tr.row_wise("lambda a, b: a + b", args, kind)
    texts = []
    for kid, arg in zip(kids, args):
        if arg.series and _family(arg.type) != "text":
            arg = tr.cast(arg, "VARCHAR")
        elif not arg.series and _family(arg.type) != "text" and arg.code != "pd.NA":
            found, value = tr.constant(kid)
            if not found:
                arg = tr.cast(tr.s(arg), "VARCHAR")
            else:
                arg = _E(q(kit.text_of(value)), False, "VARCHAR", "VARCHAR", True)
        texts.append(arg)
    if not any(arg.series for arg in texts):
        texts[0] = tr.s(texts[0], "VARCHAR")
    return tr.typed(_E(" + ".join(_wrap(arg.code) for arg in texts), True, kind, "VARCHAR"), kind)


@_register("concat_ws")
def _concat_ws(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    separator, *rest = tr.args(kids)
    texts = [tr.cast(arg, "VARCHAR") if arg.series else arg for arg in rest]
    texts = [arg if arg.series else tr.s(arg, "VARCHAR") for arg in texts]
    if separator.series:
        return tr.row_wise("lambda separator, *texts: separator.join(text for text in texts if text is not None) if separator is not None else None",
                           [separator, *texts], kind, strict=False)  # fmt: skip
    listed = ", ".join(arg.code for arg in texts)
    return tr.row_wise(f"lambda *texts: {separator.code}.join(text for text in texts if text is not None)", [*texts], kind, strict=False) if len(texts) > 1 else tr.typed(texts[0], kind)


@_register("lower", "lcase")
def _lower(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return _vector(".str.lower()")(tr, node, kids, kind)


@_register("upper", "ucase")
def _upper(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return _vector(".str.upper()")(tr, node, kids, kind)


@_register("length", "len", "char_length", "character_length", "strlen", "array_length")
def _length(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    if _family(value.type) == "list":
        return tr.typed(_E(f"{tr.r(value)}.list.len()", True, kind, None), kind)
    if node["function_name"].lower() == "strlen":
        return tr.row_wise('lambda text: len(text.encode("utf-8"))', [value], kind)
    return tr.typed(_E(f"{tr.r(value)}.str.len()", True, kind, None), kind)


@_register("trim", "ltrim", "rtrim")
def _trim(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    characters = tr.literal_arg(kids, 1, "trim() with characters that are not written out", " ")
    method = {"trim": "strip", "ltrim": "lstrip", "rtrim": "rstrip"}[node["function_name"].lower()]
    return tr.typed(_E(f"{tr.r(value)}.str.{method}({q(characters)})", True, kind, value.ptype), kind)


@_register("left")
def _left(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    found, count = tr.constant(kids[1])
    if found and count is not None:
        return tr.typed(_E(f"{tr.r(value)}.str.slice(0, {int(count)})", True, kind, value.ptype), kind)
    return tr.row_wise("lambda text, count: text[:count]", [value, tr.t(kids[1])], kind)


@_register("right")
def _right(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    found, count = tr.constant(kids[1])
    if found and count is not None:
        count = int(count)
        cut = f".str.slice({-count})" if count > 0 else f".str.slice({-count})" if count < 0 else '.str.slice(0, 0)'
        return tr.typed(_E(f"{tr.r(value)}{cut}", True, kind, value.ptype), kind)
    return tr.row_wise("lambda text, count: text[-count:] if count > 0 else text[-count:] if count < 0 else ''", [value, tr.t(kids[1])], kind)


@_register("lpad", "rpad")
def _pad(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, width, filler = tr.args(kids)
    value = tr.s(value)
    side = "left" if node["function_name"].lower() == "lpad" else "right"
    found_width, count = tr.constant(kids[1])
    found_fill, fill = tr.constant(kids[2])
    if found_width and found_fill and isinstance(fill, str) and len(fill) == 1 and count is not None:
        return tr.typed(_E(f'{tr.r(value)}.str.slice(0, {int(count)}).str.pad({int(count)}, side="{side}", fillchar={q(fill)})', True, kind, value.ptype), kind)
    fill_code = "(filler * width)[: width - len(text)]"
    joined = f"{fill_code} + text" if side == "left" else f"text + {fill_code}"
    return tr.row_wise(f"lambda text, width, filler: text[:width] if len(text) >= width else {joined}", [value, width, filler], kind)


@_register("substr", "substring")
def _substr(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    args = tr.args(kids)
    value = tr.s(args[0])
    found_start, start = tr.constant(kids[1])
    found_size, size = tr.constant(kids[2]) if len(kids) > 2 else (True, None)
    if found_start and found_size and start is not None and int(start) > 0 and (size is None or int(size) >= 0):
        first = int(start) - 1
        end = "" if size is None else f", {first + int(size)}"
        return tr.typed(_E(f"{tr.r(value)}.str.slice({first}{end})", True, kind, value.ptype), kind)
    tr.use("substring")
    return tr.row_wise("substring", [value, *args[1:]], kind)


@_register("instr", "strpos", "position")
def _instr(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, part = tr.args(kids)
    value = tr.s(value)
    if part.series:
        return tr.row_wise("lambda text, part: text.find(part) + 1", [value, part], kind)
    return tr.typed(_E(f"{tr.r(value)}.str.find({part.code}) + 1", True, kind, None), kind)


@_register("replace")
def _replace(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, old, new = tr.args(kids)
    value = tr.s(value)
    if old.series or new.series:
        return tr.row_wise("lambda text, old, new: text.replace(old, new) if old else text", [value, old, new], kind)
    found, text = tr.constant(kids[1])
    if found and text == "":
        return tr.typed(value, kind)
    return tr.typed(_E(f"{tr.r(value)}.str.replace({old.code}, {new.code}, regex=False)", True, kind, value.ptype), kind)


@_register("repeat")
def _repeat(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, count = tr.args(kids)
    value = tr.s(value)
    if _family(value.type) == "list":
        return tr.row_wise("lambda items, count: items * max(count, 0)", [value, count], kind)
    if count.series:
        return tr.row_wise("lambda text, count: text * max(count, 0)", [value, count], kind)
    return tr.typed(_E(f"{tr.r(value)}.str.repeat({count.code})", True, kind, value.ptype), kind)


@_register("reverse")
def _reverse(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return _vector(".str[::-1]")(tr, node, kids, kind)


@_register("starts_with", "prefix", "^@")
def _starts(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, part = tr.args(kids)
    if part.series:
        return tr.row_wise("lambda text, part: text.startswith(part)", [value, part], kind)
    return tr.typed(_E(f"{tr.r(tr.s(value))}.str.startswith({part.code})", True, kind, "BOOLEAN"), kind)


@_register("ends_with", "suffix")
def _ends(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, part = tr.args(kids)
    if part.series:
        return tr.row_wise("lambda text, part: text.endswith(part)", [value, part], kind)
    return tr.typed(_E(f"{tr.r(tr.s(value))}.str.endswith({part.code})", True, kind, "BOOLEAN"), kind)


@_register("contains")
def _contains(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, part = tr.args(kids)
    if _family(value.type) == "list":
        return _list_contains(tr, node, kids, kind)
    if part.series:
        return tr.row_wise("lambda text, part: part in text", [value, part], kind)
    return tr.typed(_E(f"{tr.r(tr.s(value))}.str.contains({part.code}, regex=False)", True, kind, "BOOLEAN"), kind)


@_register("nullif")
def _nullif(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, other = tr.args(kids)
    value = tr.typed(tr.s(value, kind), kind)
    value, other = tr.pair(value, other, kids[0], kids[1])
    same = f"{_wrap(value.code)} == {_wrap(other.code)}"
    return _E(f"{tr.r(value)}.mask(({same}).fillna(False))", True, kind, value.ptype)


@_register("split_part")
def _split_part(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.use("split_part")
    return tr.row_wise("split_part", tr.args(kids), kind)


@_register("str_split", "string_split", "string_to_array", "split")
def _str_split(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, separator = tr.args(kids)
    found, text = tr.constant(kids[1])
    if found and text:
        return tr.typed(_E(f"{tr.r(tr.s(value))}.str.split({separator.code}, regex=False)", True, kind, None), kind)
    return tr.row_wise("lambda text, separator: text.split(separator) if separator else list(text)", [value, separator], kind)


@_register("translate")
def _translate(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, old, new = tr.args(kids)
    found_old, before = tr.constant(kids[1])
    found_new, after = tr.constant(kids[2])
    if found_old and found_new and before is not None and after is not None:
        table = f"str.maketrans({q(before[: len(after)])}, {q(after[: len(before)])}, {q(before[len(after) :])})"
        return tr.row_wise(f"lambda text: text.translate({table})", [value], kind)
    return tr.row_wise("lambda text, old, new: text.translate(str.maketrans(old[: len(new)], new[: len(old)], old[len(new) :]))", [value, old, new], kind)


@_register("levenshtein", "editdist3")
def _levenshtein(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.use("levenshtein")
    return tr.row_wise("levenshtein", tr.args(kids), kind)


@_register("jaro_winkler_similarity")
def _jaro(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.use("jaro_winkler")
    return tr.row_wise("jaro_winkler", tr.args(kids), kind)


@_register("strip_accents")
def _strip_accents(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.need(_STRIP_ACCENTS)
    return tr.row_wise("strip_accents", tr.args(kids), kind)


_STRIP_ACCENTS = '''def strip_accents(text):
    """The text without accents: each letter split from its marks, the marks left out."""
    import unicodedata

    return unicodedata.normalize("NFC", "".join(char for char in unicodedata.normalize("NFD", text) if not unicodedata.combining(char)))'''


@_register("nfc_normalize")
def _nfc(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return _vector('.str.normalize("NFC")')(tr, node, kids, kind)


@_register("url_encode")
def _url_encode(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.need("import urllib.parse")
    return tr.row_wise('lambda text: urllib.parse.quote(text, safe="~")', tr.args(kids), kind)


@_register("url_decode")
def _url_decode(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.need("import urllib.parse")
    return tr.row_wise("urllib.parse.unquote", tr.args(kids), kind)


@_register("format", "printf")
def _format(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    if node["function_name"].lower() == "printf":
        tr.refuse("printf")
    pattern = tr.literal_arg(kids, 0, "format() with a pattern that is not written out")
    args = tr.args(kids[1:])
    if not any(arg.series for arg in args):
        args[0] = tr.s(args[0])
    return tr.row_wise(f"{q(pattern)}.format", args, kind)


@_register("md5", "sha256", "sha1")
def _digest(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.need("import hashlib")
    name = node["function_name"].lower()
    return tr.row_wise(f'lambda text: hashlib.{name}(text.encode("utf-8")).hexdigest()', tr.args(kids), kind)


@_register("encode")
def _encode(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise('lambda text: text.encode("utf-8")', tr.args(kids), kind)


@_register("decode")
def _decode(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise('lambda data: data.decode("utf-8")', tr.args(kids), kind)


@_register("to_base64", "base64")
def _to_base64(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.need("import base64")
    return tr.row_wise("lambda data: base64.b64encode(data).decode()", tr.args(kids), kind)


@_register("from_base64")
def _from_base64(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.need("import base64")
    return tr.row_wise("base64.b64decode", tr.args(kids), kind)


@_register("unhex", "from_hex")
def _unhex(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("bytes.fromhex", tr.args(kids), kind)


# -- patterns (DuckDB's patterns are RE2; the common part reads the same in Python's re)


def _flags(tr: _Translator, kids: list[dict], at: int) -> str:
    options = tr.literal_arg(kids, at, "pattern options that are not written out", "") or ""
    unknown = set(options) - set("gicsn")
    if unknown:
        tr.refuse(f"the pattern option {''.join(sorted(unknown))}")
    return options


@_register("regexp_matches")
def _regexp_matches(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, pattern = tr.args(kids[:2])
    options = _flags(tr, kids, 2)
    if pattern.series:
        tr.need("import re")
        return tr.row_wise("lambda text, pattern: re.search(pattern, text) is not None", [value, pattern], kind)
    case = ", case=False" if "i" in options else ""
    return tr.typed(_E(f"{tr.r(tr.s(value))}.str.contains({pattern.code}, regex=True{case})", True, kind, "BOOLEAN"), kind)


@_register("regexp_full_match")
def _regexp_full(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, pattern = tr.args(kids[:2])
    options = _flags(tr, kids, 2)
    if pattern.series:
        tr.need("import re")
        return tr.row_wise("lambda text, pattern: re.fullmatch(pattern, text) is not None", [value, pattern], kind)
    case = ", case=False" if "i" in options else ""
    return tr.typed(_E(f"{tr.r(tr.s(value))}.str.fullmatch({pattern.code}{case})", True, kind, "BOOLEAN"), kind)


@_register("regexp_replace")
def _regexp_replace(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, pattern, new = tr.args(kids[:3])
    options = _flags(tr, kids, 3)
    found, replacement = tr.constant(kids[2])
    if pattern.series or not found:
        tr.refuse("regexp_replace() with a pattern or replacement that is not written out")
    replacement = re.sub(r"\\(\d)", r"\\g<\1>", replacement.replace("\\\\", "\x00")).replace("\x00", "\\\\")
    count = "" if "g" in options else ", n=1"
    case = ", case=False" if "i" in options else ""
    return tr.typed(_E(f"{tr.r(tr.s(value))}.str.replace({pattern.code}, {q(replacement)}, regex=True{count}{case})", True, kind, "VARCHAR"), kind)


@_register("regexp_extract")
def _regexp_extract(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.t(kids[0])
    pattern = tr.literal_arg(kids, 1, "regexp_extract() with a pattern that is not written out")
    tr.need("import re")
    if len(kids) > 2 and kids[2].get("class") == "FUNCTION" and kids[2].get("function_name") == "list_value":
        names = [tr.value_of(kid) for kid in kids[2]["children"]]
        listed = ", ".join(f"{q(name)}: found.group({number})" if True else "" for number, name in enumerate(names, start=1))
        empty = ", ".join(f"{q(name)}: ''" for name in names)
        return tr.row_wise(f"lambda text: {{{listed}}} if (found := re.search({q(pattern)}, text)) else {{{empty}}}", [value], kind)
    group = tr.literal_arg(kids, 2, "regexp_extract() with a group that is not written out", 0)
    return tr.row_wise(f"lambda text: (found.group({int(group)}) or '') if (found := re.search({q(pattern)}, text)) else ''", [value], kind)


@_register("regexp_extract_all")
def _regexp_extract_all(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.t(kids[0])
    pattern = tr.literal_arg(kids, 1, "regexp_extract_all() with a pattern that is not written out")
    group = tr.literal_arg(kids, 2, "regexp_extract_all() with a group that is not written out", 0)
    tr.need("import re")
    return tr.row_wise(f"lambda text: [found.group({int(group)}) or '' for found in re.finditer({q(pattern)}, text)]", [value], kind)


def _like(pattern: str) -> str:
    """A LIKE pattern as a Python pattern for the whole text."""
    out = []
    for char in pattern:
        out.append(".*" if char == "%" else "." if char == "_" else re.escape(char))
    return "".join(out)


def _like_call(negate: bool, case: bool) -> Callable:
    def make(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
        value = tr.s(tr.t(kids[0]))
        found, pattern = tr.constant(kids[1])
        if not found or pattern is None or len(kids) > 2:
            tr.refuse("LIKE with a pattern that is not written out")
        inner = pattern[1:-1] if len(pattern) > 1 else ""
        plain = lambda text: "%" not in text and "_" not in text  # noqa: E731
        if not case and pattern.endswith("%") and plain(pattern[:-1]):
            code = f"{tr.r(value)}.str.startswith({q(pattern[:-1])})"
        elif not case and pattern.startswith("%") and plain(pattern[1:]):
            code = f"{tr.r(value)}.str.endswith({q(pattern[1:])})"
        elif not case and pattern.startswith("%") and pattern.endswith("%") and plain(inner):
            code = f"{tr.r(value)}.str.contains({q(inner)}, regex=False)"
        elif not case and plain(pattern):
            code = f"{tr.r(value)} == {q(pattern)}"
        else:
            code = f"{tr.r(value)}.str.fullmatch({q(_like(pattern))}{', case=False' if case else ''})"
        if case and "(?s)" not in code:
            code = code.replace(".str.fullmatch('", ".str.fullmatch('(?s)").replace('.str.fullmatch("', '.str.fullmatch("(?s)')
        elif "fullmatch" in code:
            code = code.replace('.str.fullmatch("', '.str.fullmatch("(?s)').replace(".str.fullmatch('", ".str.fullmatch('(?s)")
        e = _E(code, True, "BOOLEAN", "BOOLEAN")
        return _E(f"~{_wrap(code)}", True, "BOOLEAN", "BOOLEAN") if negate else e

    return make


_FUNCTIONS["~~"] = _like_call(False, False)
_FUNCTIONS["!~~"] = _like_call(True, False)
_FUNCTIONS["~~*"] = _like_call(False, True)
_FUNCTIONS["!~~*"] = _like_call(True, True)
_FUNCTIONS["like"] = _like_call(False, False)
_FUNCTIONS["ilike"] = _like_call(False, True)


# -- logic


@_register("if", "iif")
def _if(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    fake = {"class": "CASE", "case_checks": [{"when_expr": kids[0], "then_expr": kids[1]}], "else_expr": kids[2]}
    tr.types[id(fake)] = kind
    return tr._case(fake, False)


@_register("coalesce", "ifnull")
def _coalesce(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    fake = {"class": "OPERATOR", "type": "OPERATOR_COALESCE", "children": kids}
    tr.types[id(fake)] = kind
    return tr._operator(fake, False)


# -- dates and times


def _moments(tr: _Translator, e: _E) -> str:
    e = tr.s(e)
    return e.code if _family(e.type) != "date" else f'{tr.r(e)}.astype("timestamp[us][pyarrow]")'


_PARTS = {"year": ".dt.year", "month": ".dt.month", "day": ".dt.day", "hour": ".dt.hour", "minute": ".dt.minute", "second": ".dt.second",
          "dayofyear": ".dt.day_of_year", "doy": ".dt.day_of_year", "quarter": ".dt.quarter", "isodow": ".dt.day_of_week + 1",
          "week": ".dt.isocalendar().week",
          "weekofyear": ".dt.isocalendar().week", "isoyear": ".dt.isocalendar().year", "decade": ".dt.year // 10"}  # fmt: skip


def _part(tr: _Translator, part: str, value: _E, kind: str | None) -> _E:
    part = part.lower()
    value = tr.s(value)
    if part in _PARTS and part not in ("week", "weekofyear", "isoyear", "dow", "dayofweek"):
        found = _PARTS[part]
        return tr.typed(_E(f"{tr.r(value)}{found}" if not found.startswith(" ") else f"{tr.r(value)}{found}", True, kind, None), kind)
    if part in ("dow", "dayofweek"):  # Sunday is 0
        return tr.typed(_E(f"({tr.r(value)}.dt.day_of_week + 1).replace(7, 0)", True, kind, None), kind)
    tr.use("date_part")
    return tr.typed(_E(f"date_part({q(part)}, {value.code})", True, kind, None), kind)


@_register("date_part", "datepart", "extract")
def _date_part(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    part = tr.literal_arg(kids, 0, "date_part() with a part that is not written out")
    return _part(tr, str(part), tr.t(kids[1]), kind)


for _name in ("year", "month", "day", "hour", "minute", "second", "dayofyear", "quarter", "isodow", "dayofweek", "week", "weekofyear", "isoyear", "decade"):
    _FUNCTIONS[_name] = (lambda part: lambda tr, node, kids, kind: _part(tr, part, tr.t(kids[0]), kind))(_name)


@_register("dayname", "monthname")
def _dayname(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    method = "day_name" if node["function_name"].lower() == "dayname" else "month_name"
    return tr.typed(_E(f"{_wrap(_moments(tr, value))}.dt.{method}()", True, kind, None), kind)


@_register("strftime")
def _strftime(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, pattern = tr.args(kids)
    if pattern.series or _family(value.type) == "text":
        tr.refuse("strftime() with a format that is not written out")
    return tr.typed(_E(f"{_wrap(_moments(tr, value))}.dt.strftime({pattern.code})", True, kind, None), kind)


@_register("strptime", "try_strptime")
def _strptime(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value, pattern = tr.args(kids)
    if pattern.series:
        tr.refuse("strptime() with a format that is not written out")
    errors = "coerce" if node["function_name"].lower() == "try_strptime" else "raise"
    return tr.typed(_E(f"pd.to_datetime({tr.s(value).code}, format={pattern.code}, errors={q(errors)})", True, kind, None), kind)


@_register("date_trunc", "datetrunc")
def _date_trunc(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    part = str(tr.literal_arg(kids, 0, "date_trunc() with a part that is not written out")).lower()
    value = tr.s(tr.t(kids[1]))
    floors = {"day": "D", "hour": "h", "minute": "min", "second": "s"}
    if part in floors:
        return tr.typed(_E(f"{_wrap(_moments(tr, value))}.dt.floor({q(floors[part])})", True, kind, "TIMESTAMP"), kind)
    tr.use("date_trunc")
    return tr.typed(_E(f"date_trunc({q(part)}, {value.code})", True, kind, "TIMESTAMP"), kind)


@_register("time_bucket")
def _time_bucket(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    width, value = tr.args(kids[:2])
    if len(kids) > 2 or not width.interval:
        tr.refuse("time_bucket() with an origin or a width that is not written out")
    if width.interval[0] == "delta" and width.interval[1].isdigit():
        tr.use("time_bucket")
    else:
        tr.use("time_bucket")
    return tr.typed(_E(f"time_bucket({width.code}, {_moments(tr, value)})", True, kind, "TIMESTAMP"), kind)


@_register("last_day")
def _last_day(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    value = tr.s(tr.t(kids[0]))
    tr.use("date_trunc", "months_after")
    return tr.typed(_E(f'months_after(date_trunc("month", {value.code}), 1) - pd.Timedelta(days=1)', True, kind, "TIMESTAMP"), kind)


@_register("date_diff", "datediff", "date_sub", "datesub")
def _date_diff(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    part = str(tr.literal_arg(kids, 0, "date_diff() with a part that is not written out")).lower()
    start, end = tr.args(kids[1:])
    if node["function_name"].lower() in ("date_sub", "datesub"):
        tr.refuse("date_sub")
    start, end = tr.s(start), tr.s(end)
    if part in ("day", "days", "d"):
        return tr.typed(_E(f'({_wrap(_moments(tr, end))}.dt.floor("D") - {_wrap(_moments(tr, start))}.dt.floor("D")).dt.days', True, kind, None), kind)
    tr.use("date_diff")
    return tr.typed(_E(f"date_diff({q(part)}, {start.code}, {end.code})", True, kind, None), kind)


@_register("epoch_ms", "epoch_us", "epoch_ns", "epoch", "make_timestamp", "to_timestamp")
def _epoch(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    name = node["function_name"].lower()
    value = tr.s(tr.t(kids[0]))
    unit = {"epoch_ms": "ms", "epoch_us": "us", "epoch_ns": "ns", "epoch": "s", "to_timestamp": "s", "make_timestamp": "us"}[name]
    if _family(value.type) in ("datetime", "date", "zoned"):
        if name == "make_timestamp":
            tr.refuse(name)
        moments = _moments(tr, value)
        if name == "epoch":
            return tr.typed(_E(f'({_wrap(moments)} - pd.Timestamp("1970-01-01")).dt.total_seconds()', True, kind, None), kind)
        return tr.typed(_E(f'({_wrap(moments)} - pd.Timestamp("1970-01-01")) // pd.Timedelta(1, unit={q(unit)})', True, kind, None), kind)
    if name == "epoch" or len(kids) > 1:
        tr.refuse(name)
    stamps = f"pd.to_datetime({value.code}, unit={q(unit)})"
    if name == "to_timestamp":
        return tr.typed(_E(f'{stamps}.dt.tz_localize("UTC")', True, kind, None), kind)
    return tr.typed(_E(stamps, True, kind, None), kind)


@_register("timezone")
def _timezone(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    zone = tr.literal_arg(kids, 0, "timezone() with a zone that is not written out")
    value = tr.s(tr.t(kids[1]))
    if _family(value.type) == "zoned":  # a moment shown as the clock of that zone reads
        return tr.typed(_E(f"{tr.r(value)}.dt.tz_convert({q(zone)}).dt.tz_localize(None)", True, kind, "TIMESTAMP"), kind)
    if _family(value.type) in ("datetime", "date"):  # a clock reading of that zone, as a moment
        return tr.typed(_E(f'{_wrap(_moments(tr, value))}.dt.tz_localize({q(zone)}).dt.tz_convert("UTC")', True, kind, kind), kind)
    tr.refuse(f"timezone() on {value.type}")


@_register("generate_series", "range")
def _series_of(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    args = tr.args(kids)
    name = node["function_name"].lower()
    if args and any(arg.interval for arg in args):
        step = args[2] if len(args) > 2 else None
        if step is None or step.interval[0] != "delta":
            tr.refuse(f"{name}() of dates by months")
        last = "both" if name == "generate_series" else "left"
        return tr.row_wise(f'lambda start, end: list(pd.date_range(start, end, freq={step.code}, inclusive={q(last)}))', [_E(_moments(tr, args[0]), True, "TIMESTAMP"), _E(_moments(tr, args[1]), True, "TIMESTAMP")], kind)
    stop = " + 1" if name == "generate_series" else ""
    if len(args) == 1:
        return tr.row_wise(f"lambda end: list(range(end{stop}))", args, kind)
    if len(args) == 2:
        return tr.row_wise(f"lambda start, end: list(range(start, end{stop}))", args, kind)
    return tr.row_wise(f"lambda start, end, step: list(range(start, end + (1 if step > 0 else -1){'' if stop else ' - (1 if step > 0 else -1)'}, step))", args, kind)


# -- lists


@_register("list_value", "list_pack")
def _list_value(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    args = tr.args(kids)
    if not args:
        return _E(f"pd.Series([[] for _ in range(len({tr.frame}))], index={tr.index()}, dtype={dtype_code(kind or 'INTEGER[]')})", True, kind, kind, True)
    item = re.sub(r"\[\]$", "", kind or "")
    args = [tr.typed(arg, item) if arg.series else arg for arg in args]
    return tr.row_wise("lambda *items: list(items)", args, kind, strict=False)


@_register("list_extract", "list_element", "array_extract")
def _list_extract(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.extract(node, kids)


@_register("list_append", "array_append", "array_push_back")
def _list_append(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda items, item: [*(items or []), item]", tr.args(kids), kind, strict=False)


@_register("list_prepend", "array_prepend", "array_push_front")
def _list_prepend(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda item, items: [item, *(items or [])]", tr.args(kids), kind, strict=False)


@_register("list_concat", "array_concat", "list_cat", "array_cat")
def _list_concat(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda *lists: [item for items in lists if items is not None for item in items]", tr.args(kids), kind, strict=False)


@_register("list_contains", "array_contains", "list_has", "array_has")
def _list_contains(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda items, item: item in items", tr.args(kids), kind)


@_register("list_count")
def _list_count(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda items: sum(item is not None for item in items)", tr.args(kids), kind)


@_register("list_distinct", "array_distinct")
def _list_distinct(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    # DuckDB gives the different values in an order of its own; here they keep their first place
    return tr.row_wise("lambda items: list(dict.fromkeys(item for item in items if item is not None))", tr.args(kids), kind)


@_register("flatten")
def _flatten(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda lists: [item for items in lists if items is not None for item in items]", tr.args(kids), kind)


@_register("list_intersect", "array_intersect")
def _list_intersect(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    # DuckDB gives the common values in an order of its own; here they keep their first place
    return tr.row_wise("lambda items, other: None if items is None else list(dict.fromkeys(item for item in items if item is not None and item in (other or [])))",
                       tr.args(kids), kind, strict=False)  # fmt: skip


@_register("list_has_any", "array_has_any", "&&")
def _list_has_any(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda items, other: any(item is not None and item in other for item in items)", tr.args(kids), kind)


@_register("list_has_all", "array_has_all", "@>")
def _list_has_all(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda items, other: all(item in items for item in other if item is not None)", tr.args(kids), kind)


for _name, _body in (("list_max", "max"), ("list_min", "min"), ("list_sum", "sum")):
    _FUNCTIONS[_name] = (lambda body: lambda tr, node, kids, kind: tr.row_wise(
        f"lambda items: {body}(known) if (known := [item for item in items if item is not None]) else None", tr.args(kids), kind))(_body)  # fmt: skip
_FUNCTIONS["array_max"], _FUNCTIONS["array_min"], _FUNCTIONS["array_sum"] = _FUNCTIONS["list_max"], _FUNCTIONS["list_min"], _FUNCTIONS["list_sum"]


@_register("list_avg", "array_avg")
def _list_avg(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda items: sum(known) / len(known) if (known := [item for item in items if item is not None]) else None", tr.args(kids), kind)


@_register("list_position", "list_indexof", "array_position", "array_indexof")
def _list_position(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda items, item: items.index(item) + 1 if item in items else None", tr.args(kids), kind)


@_register("list_reverse", "array_reverse")
def _list_reverse(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda items: items[::-1]", tr.args(kids), kind)


@_register("list_sort", "array_sort", "list_reverse_sort", "array_reverse_sort")
def _list_sort(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    down = "reverse" in node["function_name"].lower()
    if len(kids) > 1:
        order = str(tr.literal_arg(kids, 1, "list_sort() with an order that is not written out")).upper()
        down = order.startswith("DESC") != down
        if len(kids) > 2:
            tr.refuse("list_sort() with an order of blanks")
    reverse = ", reverse=True" if down else ""
    return tr.row_wise(f"lambda items: sorted((item for item in items if item is not None){reverse}) + [None] * items.count(None)", tr.args(kids[:1]), kind)


@_register("list_zip", "array_zip")
def _list_zip(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    try:
        names = [name for name, _ in (_type_tree(re.sub(r"\[\]$", "", kind or ""))[1] or [])] if kind and kind.startswith("STRUCT") else []
    except NoPandas:
        names = []
    if not names or len(names) != len(kids):
        tr.refuse("list_zip")
    pairs = ", ".join(f"{q(name)}: (lists[{at}][place] if place < len(lists[{at}]) else None)" for at, name in enumerate(names))
    return tr.row_wise(f"lambda *lists: [{{{pairs}}} for place in range(max(len(items) for items in lists))]", tr.args(kids), kind)


@_register("list_slice", "array_slice")
def _list_slice(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    args = tr.args(kids)
    if len(args) > 3:
        tr.refuse("list_slice() with a step")
    tr.need(_SLICE)
    return tr.row_wise("list_slice", args, kind)


_SLICE = '''def list_slice(items, begin, end):
    """items[begin:end] counted from 1 with both ends kept (negative: from the end), as DuckDB."""
    size = len(items)
    begin = begin + size + 1 if begin < 0 else max(begin, 1)
    end = end + size + 1 if end < 0 else min(end, size)
    return items[begin - 1 : end]'''


@_register("array_to_string", "list_aggr_string", "array_join", "list_to_string")
def _array_to_string(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.use("text_of")
    return tr.row_wise("lambda items, separator: separator.join(text_of(item) for item in items if item is not None)", tr.args(kids), kind)


# lambdas: the body is worked out on every item at once (each_item / keep_items / fold_items)


def _lambda(tr: _Translator, lam: dict, items: _E, names: int) -> tuple[list[str], dict]:
    if lam.get("class") != "LAMBDA":
        tr.refuse("a list function without a lambda")
    lhs = lam["lhs"]
    params = [part["column_names"][0] for part in (lhs["children"] if lhs.get("class") == "FUNCTION" else [lhs])]
    if len(params) != names:
        tr.refuse(f"a lambda of {len(params)} arguments here")
    return params, lam["expr"]


def _body(tr: _Translator, params: list[str], item: str | None, body: dict, kids: list[dict], extra: dict[str, str] | None = None) -> _E:
    """A lambda's body translated with its arguments as Series of items; its parts typed by DuckDB
    with each argument read as a blank of the item type."""
    names = {param: re.sub(r"\W", "_", param) for param in params}
    typed = {**{param: item for param in params}, **(extra or {})}
    stand_in = _stand_in(body, typed)
    saved_types = dict(tr.types)
    try:
        extra = [{"name": f"__lambda_{param}", "type": kind or "VARCHAR"} for param, kind in typed.items()]
        found = _types(tr.statement, _every(stand_in), [*tr.columns, *extra])
        for original, copied in _pairs(body, stand_in):
            tr.types[id(original)] = found.get(id(copied))
    except duckdb.Error:
        pass
    outer = dict(tr.scope)
    outer_frame = tr.frame
    for param in params:
        tr.scope[param] = (names[param], typed[param])
    try:
        e = tr.t(body)
    finally:
        tr.scope = outer
        tr.frame = outer_frame
        tr.types = {**saved_types, **{key: value for key, value in tr.types.items() if key not in saved_types}}
    return e


def _stand_in(node: Any, typed: dict[str, str | None]) -> Any:
    """A lambda's body with each argument read from a column of its own (__lambda_<name>), so
    that DuckDB can type every part of it (a blank in its place would be folded away)."""
    if isinstance(node, list):
        return [_stand_in(item, typed) for item in node]
    if not isinstance(node, dict):
        return node
    names = node.get("column_names")
    if node.get("class") == "COLUMN_REF" and names and names[0] in typed:
        return {**node, "column_names": [f"__lambda_{names[0]}", *names[1:]]}
    return {key: _stand_in(value, typed) for key, value in node.items()}


def _pairs(original: dict, copied: dict) -> list[tuple[dict, dict]]:
    """The parts of a lambda's body next to the parts of its stand-in (where an argument became a blank)."""
    found = [(original, copied)]
    for one, two in zip(_kids(original), _kids(copied)):
        found += _pairs(one, two)
    return found


@_register("list_transform", "array_transform", "list_apply", "array_apply", "apply")
def _list_transform(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    items = tr.s(tr.t(kids[0]))
    params, body = _lambda(tr, kids[1], items, 1)
    item = re.sub(r"\[\]$", "", items.type or "")
    previous = tr.frame
    tr.frame = f"{previous}.loc[{re.sub(chr(92) + 'W', '_', params[0])}.index]"
    try:
        done = _body(tr, params, item, body, kids)
    finally:
        tr.frame = previous
    out = re.sub(r"\[\]$", "", kind or "")
    done = tr.typed(tr.s(done, out), out) if out else done
    tr.use("each_item")
    variable = re.sub(r"\W", "_", params[0])
    return tr.typed(_E(f"each_item({items.code}, lambda {variable}: {done.code})", True, kind, None), kind)


@_register("list_filter", "array_filter", "filter")
def _list_filter(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    items = tr.s(tr.t(kids[0]))
    params, body = _lambda(tr, kids[1], items, 1)
    item = re.sub(r"\[\]$", "", items.type or "")
    previous = tr.frame
    variable = re.sub(r"\W", "_", params[0])
    tr.frame = f"{previous}.loc[{variable}.index]"
    try:
        keep = _body(tr, params, item, body, kids)
    finally:
        tr.frame = previous
    code = keep.code if keep.full else f"{_wrap(keep.code)}.fillna(False)"
    tr.use("keep_items")
    return tr.typed(_E(f"keep_items({items.code}, lambda {variable}: {code})", True, kind, items.type), kind)


@_register("list_reduce", "array_reduce", "reduce")
def _list_reduce(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    items = tr.s(tr.t(kids[0]))
    if len(kids) > 2:
        tr.refuse("list_reduce() with a start value")
    params, body = _lambda(tr, kids[1], items, 2)
    item = re.sub(r"\[\]$", "", items.type or "")
    previous = tr.frame
    first = re.sub(r"\W", "_", params[0])
    tr.frame = f"{previous}.loc[{first}.index]"
    try:
        done = _body(tr, params, item, body, kids)
    finally:
        tr.frame = previous
    done = tr.typed(tr.s(done, item), item) if item else done
    tr.use("fold_items")
    second = re.sub(r"\W", "_", params[1])
    return tr.typed(_E(f"fold_items({items.code}, lambda {first}, {second}: {done.code})", True, kind, None), kind)


# -- records, lookups, JSON


@_register("struct_pack", "row")
def _struct_pack(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    names = [name for name, _ in (_type_tree(kind)[1] or [])] if kind and kind.startswith("STRUCT") else []
    if len(names) != len(kids):
        tr.refuse("a record without field names")
    variables = [f"v{at}" for at in range(len(names))]
    pairs = ", ".join(f"{q(name)}: {variable}" for name, variable in zip(names, variables))
    return tr.row_wise(f"lambda {', '.join(variables)}: {{{pairs}}}", tr.args(kids), kind, strict=False)


@_register("struct_extract", "struct_extract_at")
def _struct_extract(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    record = tr.t(kids[0])
    name = tr.literal_arg(kids, 1, "struct_extract() with a field that is not written out")
    if isinstance(name, int):
        tr.refuse("struct_extract() by position")
    return tr.field(tr.s(record), str(name), kind)


@_register("struct_insert")
def _struct_insert(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    record, *rest = tr.args(kids)
    names = [kid.get("alias") for kid in kids[1:]]
    if not all(names):
        tr.refuse("struct_insert() without field names")
    keys = ", ".join(f"{q(name)}: v{at}" for at, name in enumerate(names))
    variables = ", ".join(f"v{at}" for at in range(len(names)))
    return tr.row_wise(f"lambda record, {variables}: {{**(record or {{}}), {keys}}}", [record, *rest], kind, strict=False)


@_register("map")
def _map(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    if not kids:
        tr.refuse("an empty map()")
    return tr.row_wise("lambda keys, values: list(zip(keys, values))", tr.args(kids), kind)


@_register("map_keys")
def _map_keys(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda pairs: [key for key, _ in pairs]", tr.args(kids), kind)


@_register("map_values")
def _map_values(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda pairs: [value for _, value in pairs]", tr.args(kids), kind)


@_register("map_contains", "map_contains_key")
def _map_contains(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda pairs, key: key in dict(pairs)", tr.args(kids), kind)


@_register("map_extract", "element_at", "map_extract_value")
def _map_extract(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    if node["function_name"].lower() in ("map_extract", "element_at") and _family(kind) == "list":
        return tr.row_wise("lambda pairs, key: [dict(pairs)[key]] if key in dict(pairs) else []", tr.args(kids), kind)
    return tr.row_wise("lambda pairs, key: dict(pairs).get(key)", tr.args(kids), kind)


@_register("map_concat")
def _map_concat(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise("lambda *maps: list({key: value for pairs in maps if pairs is not None for key, value in pairs}.items())", tr.args(kids), kind, strict=False)


@_register("map_entries")
def _map_entries(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise('lambda pairs: [{"key": key, "value": value} for key, value in pairs]', tr.args(kids), kind)


@_register("map_from_entries")
def _map_from_entries(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    return tr.row_wise('lambda entries: [(entry["key"], entry["value"]) for entry in entries]', tr.args(kids), kind)


@_register("json_extract_string", "json_extract_path_text", "->>")
def _json_text(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    document, path = tr.args(kids)
    tr.use("json_text")
    return tr.row_wise("json_text", [document, path], kind)


@_register("to_json")
def _to_json(tr: _Translator, node: dict, kids: list[dict], kind: str | None) -> _E:
    tr.need("import json")
    tr.need(_JSONABLE)
    return tr.row_wise('lambda value: json.dumps(jsonable(value), separators=(",", ":"), ensure_ascii=False)', tr.args(kids), kind)


_JSONABLE = '''def jsonable(value):
    """A value as JSON writes it: dates and moments as text, numbers as they are."""
    import datetime
    import decimal

    if isinstance(value, dict):
        return {key: jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, type(()))):
        return [jsonable(item) for item in value]
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (datetime.date, datetime.datetime, pd.Timestamp)):
        return str(value)
    return value'''


# -- over the rows of a group (window functions)

_TRANSFORM = {"sum": '"sum", min_count=1', "avg": '"mean"', "mean": '"mean"', "min": '"min"', "max": '"max"', "count": '"count"',
              "median": '"median"', "stddev_samp": '"std"', "stddev": '"std"', "var_samp": '"var"', "variance": '"var"',
              "stddev_pop": '"std", ddof=0', "var_pop": '"var", ddof=0'}  # fmt: skip
_FOLDS = {"approx_quantile": "quantile_cont", "array_agg": "list", "group_concat": "string_agg", "argmax": "arg_max", "argmin": "arg_min",
          "max_by": "arg_max", "min_by": "arg_min", "any_value": "first", "listagg": "string_agg"}  # fmt: skip
_OVER_ONLY = {"row_number", "rank", "dense_rank", "percent_rank", "cume_dist", "ntile", "lag", "lead", "first_value", "last_value", "nth_value",
              "first", "last", "list", "string_agg", "mode", "product", "arg_max", "arg_min", "covar_pop", "covar_samp", "regr_slope", "corr",
              "quantile_cont", "quantile_disc", "quantile", "count_star", "bool_and", "bool_or"}  # fmt: skip


def _window(tr: _Translator, node: dict, truthy: bool) -> _E:
    name = _FOLDS.get(node["function_name"].lower(), node["function_name"].lower())
    kind = tr.type_of(node)
    if node.get("filter_expr") or node.get("exclude_clause", "NO_OTHER") != "NO_OTHER" or node.get("ignore_nulls") or node.get("arg_orders"):
        tr.refuse(f"{name}() OVER with FILTER, EXCLUDE, IGNORE NULLS or an order of its own")
    args = [tr.t(kid) for kid in node.get("children") or []]
    by = [tr.t(kid) for kid in node.get("partitions") or []]
    orders = node.get("orders") or []
    distinct = bool(node.get("distinct"))
    start, end = node.get("start"), node.get("end")
    default_frame = start == "UNBOUNDED_PRECEDING" and end == "CURRENT_ROW_RANGE"
    whole = start == "UNBOUNDED_PRECEDING" and end in ("UNBOUNDED_FOLLOWING",)
    if name == "count" and not args:
        name = "count_star"
    plain = name in _TRANSFORM or name == "count_star" or (name == "count" and distinct)
    if plain and not orders and (default_frame or whole) and (not distinct or name == "count"):
        values = tr.s(args[0]) if args else None
        if not by:
            if name == "count_star":
                return tr.typed(_E(f'pd.Series(len({tr.frame}), index={tr.index()}, dtype="int64[pyarrow]")', True, kind, "BIGINT", True), kind)
            how = "nunique()" if distinct else {"sum": "sum(min_count=1)", "stddev_pop": "std(ddof=0)", "var_pop": "var(ddof=0)"}.get(
                name, _TRANSFORM[name].strip('"').split('"')[0] + "()")
            return tr.typed(tr.s(_E(f"{tr.r(values)}.{how}", False, kind, None), kind), kind)
        keys = by[0].code if len(by) == 1 else "[" + ", ".join(part.code for part in by) + "]"
        if len(by) == 1 and not by[0].series:
            keys = tr.s(by[0]).code
        if name == "count_star":
            subject = tr.s(by[0]) if by[0].series else tr.s(by[0])
            return tr.typed(_E(f"{tr.r(subject)}.groupby({keys}, dropna=False).transform(\"size\")", True, kind, None, True), kind)
        how = '"nunique"' if distinct else _TRANSFORM[name]
        if distinct and name != "count":
            tr.refuse(f"{name}(DISTINCT ...) OVER")
        return tr.typed(_E(f"{tr.r(values)}.groupby({keys}, dropna=False).transform({how})", True, kind, None), kind)
    if name not in _TRANSFORM and name not in _OVER_ONLY and name != "count":
        tr.refuse(f"{name}() OVER")
    extra = None
    values = args
    if name in ("lag", "lead"):
        offset = tr.literal_arg(node.get("children") or [], 1, "lag / lead with an offset that is not written out", 1)
        default = None
        if node.get("offset_expr"):
            found, offset = tr.constant(node["offset_expr"])
            if not found:
                tr.refuse("lag / lead with an offset that is not written out")
        if node.get("default_expr"):
            found, default = tr.constant(node["default_expr"])
            if not found:
                tr.refuse("lag / lead with a default that is not written out")
        values = args[:1]
        extra = f"({int(offset)}, {literal(default, tr.extra)})"
    elif name == "ntile":
        extra = str(int(tr.value_of(node["children"][0])))
        values = []
    elif name in ("quantile_cont", "quantile_disc", "quantile"):
        extra = repr(float(tr.value_of(node["children"][1])))
        values = args[:1]
        name = "quantile_cont" if name == "quantile" else name
    elif name == "string_agg":
        extra = q(tr.value_of(node["children"][1])) if len(args) > 1 else None
        values = args[:1]
    elif name == "nth_value":
        extra = str(int(tr.value_of(node["children"][1])))
        values = args[:1]
    frame = "None"
    if not default_frame:
        bounds = []
        for which, side in (("start", start), ("end", end)):
            if side in ("UNBOUNDED_PRECEDING", "UNBOUNDED_FOLLOWING"):
                bounds.append("None")
            elif side == "CURRENT_ROW_ROWS":
                bounds.append("0")
            elif side in ("EXPR_PRECEDING_ROWS", "EXPR_FOLLOWING_ROWS"):
                found, count = tr.constant(node[f"{which}_expr"])
                if not found:
                    tr.refuse("a frame of rows that is not written out")
                bounds.append(str(-int(count) if side == "EXPR_PRECEDING_ROWS" else int(count)))
            else:
                tr.refuse("a RANGE or GROUPS frame")
        frame = f"({bounds[0]}, {bounds[1]})"
    order_codes, downs, firsts = [], [], []
    for order in orders:
        e = tr.s(tr.t(order["expression"]))
        order_codes.append(e.code)
        down = order["type"] == "DESCENDING"
        downs.append("True" if down else "False")
        null_order = order.get("null_order", "ORDER_DEFAULT")
        firsts.append("True" if null_order == "NULLS_FIRST" or null_order == "NULLS FIRST" else "False")  # DuckDB puts blanks last by default
    tr.use("over")
    parts = [q(name), *(value.code for value in values)]
    if by:
        parts.append("by=[" + ", ".join(tr.s(part).code for part in by) + "]")
    if order_codes:
        parts.append("order=[" + ", ".join(order_codes) + "]")
        if "True" in downs:
            parts.append("descending=[" + ", ".join(downs) + "]")
        if "True" in firsts:
            parts.append("nulls_first=[" + ", ".join(firsts) + "]")
    if frame != "None":
        parts.append(f"frame={frame}")
    if extra is not None:
        parts.append(f"extra={extra}")
    if distinct:
        parts.append("distinct=True")
    if not any(value.series for value in values) and not by and not order_codes:
        parts.append(f"index={tr.index()}")
    return tr.typed(_E(f"over({', '.join(parts)})", True, kind, None), kind)


_Translator._window = lambda self, node, truthy: _window(self, node, truthy)  # type: ignore[attr-defined]
_Translator._constant = _Translator._constant  # noqa: PLW0127


# ---------------------------------------------------------------- the public API


def to_pandas(expr: str, columns: list[dict], frame: str = "df", recipe: dict | None = None) -> Translation:
    """A formula as one pandas expression over `frame` (see the top of this file)."""
    tr = _Translator(columns, frame, recipe)
    root = tr.read(expr)
    kind = tr.type_of(root)
    e = tr.t(root)
    if not e.series:
        e = tr.s(e, kind)
    e = tr.typed(e, kind)
    return Translation(e.code, tr.helpers())


def condition(expr: str, columns: list[dict], frame: str = "df", recipe: dict | None = None) -> Translation:
    """A formula as a mask: True where it is true, False where it is false or blank."""
    tr = _Translator(columns, frame, recipe)
    root = tr.read(expr)
    return Translation(tr.mask(root), tr.helpers())


def result_type(expr: str, columns: list[dict], recipe: dict | None = None) -> str:
    """The DuckDB type the engine gives the formula on these columns."""
    tr = _Translator(columns, "df", recipe)
    root = tr.read(expr)
    return str(tr.type_of(root))
