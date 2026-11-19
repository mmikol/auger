"""The words the code editors complete, colour and explain (SPEC 50), read from the libraries themselves, so
that no list in Auger has to be kept in step with them by hand.

    words() -> {"python": {"keywords", "builtins"},
                "pandas": {"DataFrame": [member], "Series": [member]},
                "duckdb": {"keywords": [{"name", "category"}], "types": [name], "functions": [fn]},
                "versions": {"python", "pandas", "duckdb"}}

    member  {"name", "kind": "method" | "property", "signature": "(other, how='left')" | "", "doc": first line}
    fn      {"name", "type": "scalar" | "aggregate" | "macro" | "table" | "table_macro", "forms": [form],
             "description", "examples": [text]}: one entry per name; DuckDB lists a function once per form, its
            forms are gathered here, each written "left(string VARCHAR, count BIGINT) → VARCHAR"

Python's keywords come from the `keyword` module, its builtins from `builtins`; pandas' members from
`pandas.DataFrame` / `pandas.Series` and `inspect`; DuckDB's keywords, types and functions from
`duckdb_keywords()`, `duckdb_types()` and `duckdb_functions()` of an in-memory database of the DuckDB that
runs the EDAs. Names that cannot be typed as a call (operators, `__internal` ones) are left out. The answer is
the same for the life of the process and is made once.
"""

from __future__ import annotations

import builtins
import inspect
import keyword
import platform
import re
from functools import lru_cache
from typing import Any

import duckdb
import pandas as pd

_CALLABLE_NAME = re.compile(r"[a-z_][a-z0-9_]*")
_FUNCTION_TYPES = ("scalar", "aggregate", "macro", "table", "table_macro")


def _first_line(doc: str | None) -> str:
    for line in (doc or "").strip().splitlines():
        if line.strip():
            return line.strip()
    return ""


def _signature(member: Any) -> str:
    try:
        sig = inspect.signature(member)
    except (TypeError, ValueError):
        return "()"
    params = [p.replace(annotation=inspect.Parameter.empty) for name, p in sig.parameters.items() if name != "self"]
    return str(sig.replace(parameters=params, return_annotation=inspect.Signature.empty))


def _members(cls: type) -> list[dict[str, str]]:
    out = []
    for name in sorted(n for n in dir(cls) if not n.startswith("_")):
        try:
            attr = inspect.getattr_static(cls, name)
        except AttributeError:
            continue
        if isinstance(attr, property) or not callable(getattr(cls, name, None)):
            out.append({"name": name, "kind": "property", "signature": "", "doc": _first_line(getattr(attr, "__doc__", None))})
        else:
            member = getattr(cls, name)
            out.append({"name": name, "kind": "method", "signature": _signature(member), "doc": _first_line(member.__doc__)})
    return out


def _duckdb() -> dict[str, Any]:
    con = duckdb.connect()
    try:
        keywords = [{"name": name, "category": category} for name, category in con.sql(
            "SELECT keyword_name, keyword_category FROM duckdb_keywords() ORDER BY keyword_name").fetchall()]
        types = [row[0] for row in con.sql("SELECT DISTINCT upper(type_name) FROM duckdb_types() ORDER BY 1").fetchall()]
        rows = con.sql(
            "SELECT function_name, function_type, parameters, parameter_types, return_type, description, examples "
            "FROM duckdb_functions() WHERE function_type IN ('scalar', 'aggregate', 'macro', 'table', 'table_macro') "
            "ORDER BY function_name, function_type"
        ).fetchall()
    finally:
        con.close()
    functions: dict[str, dict[str, Any]] = {}
    for name, kind, params, param_types, returns, description, examples in rows:
        if not _CALLABLE_NAME.fullmatch(name) or name.startswith("__") or kind not in _FUNCTION_TYPES:
            continue
        entry = functions.setdefault(name, {"name": name, "type": kind, "forms": [], "description": "", "examples": []})
        form = _form(name, params or [], param_types or [], returns)
        if form not in entry["forms"]:
            entry["forms"].append(form)
        entry["description"] = entry["description"] or description or ""
        entry["examples"] = entry["examples"] or list(examples or [])[:2]
    return {"keywords": keywords, "types": types, "functions": list(functions.values())}


def _form(name: str, params: list[str], types: list[str], returns: str | None) -> str:
    """One form of a DuckDB function as it reads in a hover: left(string VARCHAR, count BIGINT) → VARCHAR."""
    written = [f"{param} {kind}" if kind and kind != "ANY" else param for param, kind in zip(params, [*types, *[None] * len(params)])]
    return f"{name}({', '.join(written)})" + (f" → {returns}" if returns else "")


@lru_cache(maxsize=1)
def words() -> dict[str, Any]:
    return {
        "python": {
            "keywords": sorted({*keyword.kwlist, *keyword.softkwlist} - {"_"}),
            "builtins": sorted(name for name in dir(builtins) if not name.startswith("_")),
        },
        "pandas": {"DataFrame": _members(pd.DataFrame), "Series": _members(pd.Series)},
        "duckdb": _duckdb(),
        "versions": {"python": platform.python_version(), "pandas": pd.__version__, "duckdb": duckdb.__version__},
    }
