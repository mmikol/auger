"""The step `sql` (SPEC 35): one DuckDB query the user wrote over `input`, the table just before the step.

It runs inside the engine like any step (no worker): its SELECT is the query wrapped so that the
rows come out with the two hidden columns of SPEC 1.3.

    OP = KIND = "sql"                       a step op and a kind of table share the id, as "python" does
    INPUT = "input"                         what a step's query calls the table before it
    check_query(sql) -> sql                 one SELECT or WITH statement that reads only `input`; UserError
    keep_identity(query, reads="") -> SELECT
        the rows of a query in the query's own order, with __rid and __ord: a row keeps the identity
        the query hands on in a column __rid when that column is filled and different on every row
        (a query over `input` that keeps `*` does), else the rows are numbered 1..n; __ord is
        numbered again from the result's order. `reads` is a WITH clause put in front of the query
        (ending in a space).
    title(sql) -> str                       the first `--` comment, "" when there is none
    line_of(exc, text, query) -> int | None the line of the user's query a DuckDB error points at
    sql_error(reason, line) -> UserError    "The SQL did not run. Line 3: <reason>." (code "sql_error")

`input` holds the table's columns only, in the table's order; the engine keeps row identities and order
around the query by itself (app/sqlcarry.py, SPEC 35.8). A query written before that, which names
__rid or __ord, still runs as it was written: its `input` holds them too (`keep_identity`, `input_sql`).
"""

from __future__ import annotations

import re
from typing import Any

import duckdb

from app.errors import UserError
from app.ops_base import StepCtx, _op, _words
from app.sqlutil import ORD, RID, check_select, norm, prefixed_tables, qi, shorten, table_names

OP = KIND = "sql"
INPUT = "input"
_N = "__sql_n"  # the place of a row in the result
_KEEP = "__sql_keep"  # the result hands on an identity that is filled and different on every row
_LINE = re.compile(r"\bLINE (\d+):")


def check_query(sql: Any) -> str:
    """The text of a step's query: one SELECT (or WITH ... SELECT) that reads no table but `input`."""
    text = check_select(sql)
    prefixed = prefixed_tables(text)
    if prefixed:
        raise UserError(f"The SQL names a table as {prefixed[0]}.", f"A step's SQL reads one table: {INPUT}.")
    other = sorted(name for name in table_names(text) if norm(name) != INPUT)
    if other:
        raise UserError(
            f'An SQL step reads only {INPUT}, not "{other[0]}".',
            "Use a Join or an SQL table.",
        )
    return text


def check_typed(sql: Any) -> str:
    """A query typed by the user: there, and within AUGER_CODE_CHARS (as Python code is)."""
    from app.config import limit_said, limits

    if not isinstance(sql, str) or not sql.strip():
        raise UserError("Write the SQL.", f"Start it with: SELECT * FROM {INPUT}")
    if len(sql) > limits.CODE_CHARS:
        raise UserError(f"The SQL has {len(sql):,} characters; code typed into one node may have {limit_said('CODE_CHARS')}.")
    return sql


def keep_identity(query: str, reads: str = "") -> str:
    """See the module's description. The query stands on lines of its own, after a line that ends
    in "(", so a DuckDB error's line can be counted back (`line_of`)."""
    hidden = ", ".join(f"'{name}'" for name in (RID, ORD, _N, _KEEP))
    return (
        f"SELECT COLUMNS(c -> c NOT IN ({hidden})), CASE WHEN {_KEEP} THEN CAST({RID} AS VARCHAR) ELSE CAST({_N} AS VARCHAR) END AS {RID}, "
        f"{_N} AS {ORD} FROM (SELECT *, row_number() OVER () AS {_N}, count(DISTINCT {RID}) OVER () = count(*) OVER () AS {_KEEP} "
        f"FROM (SELECT * FROM (SELECT NULL AS {RID} WHERE false) UNION ALL BY NAME SELECT * FROM ({reads}SELECT * FROM (\n{query}\n))))"
    )


def input_sql(ctx: StepCtx) -> str:
    """The WITH clause that names the table before a step `input`: its columns, then __rid and __ord, in order."""
    listed = "".join(f"{qi(column['name'])}, " for column in ctx.columns)
    return f"WITH {INPUT} AS (SELECT {listed}{RID}, {ORD} FROM {ctx.src} ORDER BY {ORD}) "


@_op(OP)
def _sql(p: dict, ctx: StepCtx) -> str:
    """`input` holds only the table's columns; the engine keeps identities and order (app/sqlcarry.py,
    agent sqlclean). A query that names __rid or __ord runs the old way: `input` then holds them too."""
    from app import sqlcarry

    return sqlcarry.wrap(check_query(p.get("sql")), ctx)


def title(sql: Any) -> str:
    """The first `--` comment of a query (what it says it does), or "" when it has none."""
    for line in str(sql or "").splitlines():
        text = line.strip()
        if text.startswith("--") and text.lstrip("- ").strip():
            return shorten(text.lstrip("- ").strip(), 80)
    return ""


@_words(OP)
def _say_sql(p: dict) -> str:
    said = title(p.get("sql"))
    return f"SQL: {said}" if said else "SQL"


def line_of(exc: BaseException, text: str, query: str) -> int | None:
    """The line, counted in `query`, of a DuckDB error about `text` (the statement that holds the
    query as it stands, once). None when DuckDB names no line or the line is not one of the query's."""
    found = _LINE.search(str(exc))
    at = text.find(query)
    if found is None or at < 0:
        return None
    line = int(found[1]) - text[:at].count("\n")
    return line if 1 <= line <= query.count("\n") + 1 else None


def sql_error(reason: str, line: int | None) -> UserError:
    """What a query that did not run is told as: one line, with the line of the query."""
    where = f" Line {line}:" if line else ":"
    reason = reason.rstrip(".")
    return UserError(f"The SQL did not run.{where} {reason}.", code="sql_error", line=line)


def reason(exc: duckdb.Error) -> str:
    """A DuckDB error in the plain words of `sqlutil.db_error`, without its subject."""
    from app.sqlutil import db_error

    error = db_error(exc)
    said = error.message.rstrip(".")
    said = said[:1].lower() + said[1:] if said[1:2].islower() else said
    hint = getattr(error, "hint", None)
    return f"{said}. {hint}" if hint and str(hint).startswith("Did you mean") else said
