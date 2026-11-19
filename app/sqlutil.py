"""Helpers every module shares: SQL quoting, type families, names, the JSON shape of cell values,
reading what a user typed into a cell, checks on free SQL, and DuckDB errors in plain words.

    connections         connect(database=":memory:", threads=None, temp_directory=None) -> a DuckDB
                        connection with the settings of SPEC 1.4; every connection the app opens comes from here
    quoting and types   qi(name), lit(value), family(type_name), blank_sql(expr, family),
                        columns_of(cur, sql) -> [{"name", "type", "family"}];  RID, ORD, HIDDEN, FAMILIES,
                        FAMILY_LABEL, FAMILY_SQL, WS, MAX_SAFE_INT
    names               norm(name), find_column(columns, name), missing_column(name, table=None),
                        unique_name(name, taken), check_new_name(name, what="column"),
                        tidy_name(raw, fallback), clean_names(names)
    JSON                cell(value), cells(rows), json_response(data, status=200)
    words               say(value), is_iso_date(value), listing(items, limit=4), shorten(text, width=80)
    typed cells         parse_cell(text, family, column=None) -> value for an edit_cells step;
                        read_moment(text) -> "YYYY-MM-DD HH:MM:SS" for a date compared with the data (any year)
    free SQL            check_expression(expr, what="formula") -> the expression in parentheses,
                        check_select(sql) -> the statement without its semicolon,
                        table_names(sql), prefixed_tables(sql), check_regex(pattern),
                        time_limit(cur, seconds=None, setting="READ_SECONDS", said=None) context manager (several
                        statements, stopped until it ends; the message names the setting).
                        Free SQL reads the tables of the case and nothing else: both checks refuse
                        every table function outside SAFE_TABLE_FUNCTIONS (range, generate_series,
                        unnest), and an expression may not name a table at all, not even in a subquery
    errors              db_error(exc, subject=None, renamed=None) -> UserError in plain words;
                        damaged(exc) -> the error says the database file itself is damaged
"""

from __future__ import annotations

import difflib
import json
import logging
import math
import re
import threading
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any, Iterable, Iterator

import duckdb
import orjson
from fastapi import Response

from app.config import limit_said, limits, settings
from app.errors import UserError

log = logging.getLogger("auger")

RID = "__rid"  # hidden column: the row's identity, stable across recipe changes (VARCHAR)
ORD = "__ord"  # hidden column: the display order (BIGINT)
HIDDEN = (RID, ORD)

FAMILIES = ("text", "int", "decimal", "bool", "date", "datetime")
FAMILY_LABEL = {  # the names the user sees
    "text": "Text",
    "int": "Whole number",
    "decimal": "Decimal",
    "bool": "Yes/No",
    "date": "Date",
    "datetime": "Date & time",
    "other": "Other",
}
FAMILY_SQL = {  # the type a family is stored as when a column is converted to it
    "text": "VARCHAR",
    "int": "BIGINT",
    "decimal": "DOUBLE",
    "bool": "BOOLEAN",
    "date": "DATE",
    "datetime": "TIMESTAMP",
}
WS = "' \t\n\r\u00a0'"  # SQL literal of the characters that count as white space around a value
MAX_SAFE_INT = 2**53 - 1  # larger whole numbers travel as text so JavaScript does not round them
SAFE_TABLE_FUNCTIONS = ("range", "generate_series", "unnest")  # the only table functions free SQL may call (`check_select`)

_INT_TYPES = frozenset(
    "TINYINT SMALLINT INTEGER BIGINT HUGEINT UTINYINT USMALLINT UINTEGER UBIGINT UHUGEINT".split()
)
_ISO_DATE = re.compile(r"\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?)?")


# ---------------------------------------------------------------- connections


def connect(
    database: str = ":memory:", *, threads: int | None = None, temp_directory: str | None = None
) -> duckdb.DuckDBPyConnection:
    """A DuckDB connection with the settings of SPEC 1.4. Every connection the app opens comes from here.

    No extension is ever installed or loaded (there is no internet), a division by zero gives blank
    instead of infinity, time is kept in UTC whatever the computer's own zone, rows keep their order,
    and threads and memory stay within the configured limits (`threads` can only ask for fewer).
    The settings belong to the database, so every cursor of the connection has them.
    """
    config = {
        "threads": settings.THREADS if threads is None else max(1, min(threads, settings.THREADS)),
        "memory_limit": settings.MEMORY,
        "autoinstall_known_extensions": False,
        "autoload_known_extensions": False,
        "preserve_insertion_order": True,
        "ieee_floating_point_ops": False,
    }
    if temp_directory is not None:
        config["temp_directory"] = temp_directory
    con = duckdb.connect(database, config=config)
    try:  # not a connect option: it belongs to the built-in ICU extension; GLOBAL reaches every cursor
        con.execute("SET GLOBAL TimeZone = 'UTC'")
    except duckdb.Error:  # a build without ICU has no time zones to get wrong
        log.warning("this DuckDB has no time zone setting")
    return con


# ---------------------------------------------------------------- quoting and types


def qi(name: str) -> str:
    """A quoted SQL identifier. Every table and column name goes through here."""
    return '"' + str(name).replace('"', '""') + '"'


def lit(value: Any) -> str:
    """A SQL literal for a Python value. Every value that is not a query parameter goes through here.

    Text that holds a NUL character cannot be written between quotes (DuckDB stops reading the
    statement there), so it comes back as its pieces joined with chr(0), in parentheses: an
    expression with the same value that can stand wherever the literal could.
    """
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, Decimal)):
        return str(value)
    if isinstance(value, float):
        return repr(value) if math.isfinite(value) else "NULL"
    if isinstance(value, datetime):
        return f"TIMESTAMP '{value.replace(tzinfo=None).isoformat(sep=' ')}'"
    if isinstance(value, date):
        return f"DATE '{value.isoformat()}'"
    text = str(value).replace("'", "''")
    if "\x00" in text:
        return "(" + " || chr(0) || ".join(f"'{piece}'" for piece in text.split("\x00")) + ")"
    return f"'{text}'"


def family(type_name: str) -> str:
    """The value family (SPEC 1.5) of a DuckDB type name as DESCRIBE prints it."""
    kind = type_name.upper()
    if kind == "VARCHAR":
        return "text"
    if kind in _INT_TYPES:
        return "int"
    if kind in ("DOUBLE", "FLOAT") or kind.startswith("DECIMAL"):
        return "decimal"
    if kind == "BOOLEAN":
        return "bool"
    if kind == "DATE":
        return "date"
    if kind.startswith("TIMESTAMP"):
        return "datetime"
    return "other"


def blank_sql(expr: str, fam: str) -> str:
    """SQL that is true when the value is blank: NULL, or for text also empty / only white space."""
    if fam == "text":
        return f"({expr} IS NULL OR trim({expr}, {WS}) = '')"
    return f"({expr} IS NULL)"


def columns_of(cur: duckdb.DuckDBPyConnection, sql: str) -> list[dict]:
    """The visible columns of a SELECT or table as {"name", "type", "family"}; binds without running."""
    described = cur.execute(f"DESCRIBE {sql}").fetchall()
    return [{"name": row[0], "type": row[1], "family": family(row[1])} for row in described if row[0] not in HIDDEN]


# ---------------------------------------------------------------- names


def norm(name: str) -> str:
    """The form in which two names count as the same (names are unique ignoring case)."""
    return name.casefold()


def find_column(columns: list[dict], name: Any) -> dict | None:
    """The column with this name: the exact spelling first, then ignoring case."""
    if not isinstance(name, str):
        return None
    for column in columns:
        if column["name"] == name:
            return column
    return next((column for column in columns if norm(column["name"]) == norm(name)), None)


def missing_column(name: Any, table: str | None = None) -> UserError:
    """The error for a column that a filter, step or table setting names but that is not there."""
    where = f" in {table}" if table else ""
    return UserError(
        f'The column "{name}" no longer exists{where}.', None
    )


def unique_name(name: str, taken: Iterable[str]) -> str:
    """The name itself, or name_2, name_3, ... when it is taken already (ignoring case)."""
    used = {norm(other) for other in taken}
    candidate, number = name, 1
    while norm(candidate) in used:
        number += 1
        candidate = f"{name}_{number}"
    return candidate


def check_new_name(name: Any, what: str = "column") -> str:
    """A name the user typed for something new: white space tidied, not empty, not reserved."""
    text = " ".join(name.split()) if isinstance(name, str) else ""
    if not text:
        raise UserError(f"Give the {what} a name.")
    if text.startswith("__"):
        raise UserError(f'A {what} name cannot start with "__".', "Auger keeps those names for itself.")
    return text


def tidy_name(raw: Any, fallback: str) -> str:
    """Text as a usable name: white space collapsed, no leading "__", `fallback` when nothing is left."""
    name = " ".join(str(raw).split())
    if name.startswith("__"):
        name = name.lstrip("_")
    return name or fallback


def clean_names(names: Iterable[str | None]) -> list[str | None]:
    """Usable column names from raw header cells.

    White space is collapsed, an empty cell becomes column_<position>, a leading "__" is dropped
    and names that differ only by case get _2, _3. A None entry (a column to drop) stays None.
    """
    cleaned: list[str | None] = []
    for position, raw in enumerate(names, start=1):
        if raw is None:
            cleaned.append(None)
        else:
            taken = [name for name in cleaned if name is not None]
            cleaned.append(unique_name(tidy_name(raw, f"column_{position}"), taken))
    return cleaned


# ---------------------------------------------------------------- JSON


def cell(value: Any) -> Any:
    """One cell value in the JSON shape of SPEC 1.5."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, int):
        return value if -MAX_SAFE_INT <= value <= MAX_SAFE_INT else str(value)
    if isinstance(value, (float, Decimal)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, datetime):  # "YYYY-MM-DD HH:MM:SS", and the fraction of a second when there is one (".123")
        if not value.microsecond:
            return value.replace(tzinfo=None).isoformat(sep=" ", timespec="seconds")
        return value.replace(tzinfo=None).isoformat(sep=" ", timespec="microseconds").rstrip("0")
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def cells(rows: Iterable[Iterable[Any]]) -> list[list[Any]]:
    """Rows fetched from DuckDB as JSON-ready lists."""
    return [[cell(value) for value in row] for row in rows]


def _json_default(value: Any) -> Any:
    """What orjson cannot write itself: dates in our format, Decimals, sets, paths."""
    return sorted(value, key=str) if isinstance(value, (set, frozenset)) else cell(value)


def json_response(data: Any, status: int = 200) -> Response:
    """Every API answer is written here, so dates and odd values always look the same."""
    body = orjson.dumps(data, default=_json_default, option=orjson.OPT_PASSTHROUGH_DATETIME | orjson.OPT_NON_STR_KEYS)
    return Response(body, status_code=status, media_type="application/json")


# ---------------------------------------------------------------- words


def say(value: Any) -> str:
    """A value as it reads in a sentence: text in quotes, numbers and dates bare, nothing as blank."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return "blank"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, (int, float)):
        return str(value)
    return value if is_iso_date(value) else f'"{value}"'


def is_iso_date(value: Any) -> bool:
    """True for text shaped like 2026-03-15 or 2026-03-15 14:30 (dates read better without quotes)."""
    return isinstance(value, str) and _ISO_DATE.fullmatch(value) is not None


def listing(items: Iterable[str], limit: int = 4) -> str:
    """"a, b, c", cut after `limit` items with "and N more"."""
    items = list(items)
    if len(items) <= limit:
        return ", ".join(items)
    return ", ".join(items[:limit]) + f" and {len(items) - limit} more"


def shorten(text: str, width: int = 80) -> str:
    """Text on one line, cut to a width that fits a message."""
    flat = " ".join(str(text).split())
    return flat if len(flat) <= width else flat[: width - 3].rstrip() + "..."


# ---------------------------------------------------------------- typed cells

_CELL_KIND = {
    "int": "whole numbers",
    "decimal": "numbers",
    "bool": "yes/no values",
    "date": "dates",
    "datetime": "dates with times",
}
_TRUE, _FALSE = {"yes", "true", "y", "1"}, {"no", "false", "n", "0"}
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _number_text(raw: str) -> str:
    """Digits without currency signs, thousands separators and spaces; (5) is read as -5. The Arabic decimal
    sign ٫ is a point and the Arabic group mark ٬ goes (digits of any script are 0-9 already: `parse_cell`)."""
    if raw.startswith("(") and raw.endswith(")"):
        raw = "-" + raw[1:-1]
    return re.sub(r"[\s\u00a0$€£¥,\u066c]", "", raw).replace("\u066b", ".")


def _parse_int(raw: str) -> int:
    match = re.fullmatch(r"([+-]?\d+)(\.0*)?", _number_text(raw))
    if not match:
        raise ValueError(raw)
    return int(match[1])


def _parse_decimal(raw: str) -> float:
    text = _number_text(raw)
    percent = text.endswith("%")
    text = text[:-1] if percent else text
    if not re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", text):
        raise ValueError(raw)
    number = float(text) / 100 if percent else float(text)
    if not math.isfinite(number):
        raise ValueError(raw)
    return number


def _parse_bool(raw: str) -> bool:
    """A yes / no typed into a cell: y / n, 1 / 0, true / false, and the words of every language of
    app/locale_words.py ("ja", "oui", "sí", "nein"; AUGER_WORDS adds more). Single letters other than
    y / n are not taken alone: in one cell they say nothing (H24)."""
    word = raw.strip().lower()
    if word in _TRUE or word in _FALSE:
        return word in _TRUE
    from app import typeparse  # it imports this module

    if len(word) > 1 and word in typeparse.TRUE_WORDS:
        return True
    if len(word) > 1 and word in typeparse.FALSE_WORDS:
        return False
    raise ValueError(raw)


def _parse_date(raw: str, any_year: bool = False) -> date:
    """ISO, m/d/yyyy, m/d/yy (20yy) or d-Mon-yyyy. In a typed cell a year outside 1900-2100 is a
    typing mistake; with `any_year` every year a date can hold (1 to 9999) is read."""
    if match := re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", raw):
        year, month, day = int(match[1]), int(match[2]), int(match[3])
    elif match := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})", raw):
        month, day, year = int(match[1]), int(match[2]), int(match[3])
        year += 2000 if len(match[3]) == 2 else 0
    elif (match := re.fullmatch(r"(\d{1,2})-([A-Za-z]{3,9})-(\d{4})", raw)) and match[2][:3].lower() in _MONTHS:
        day, month, year = int(match[1]), _MONTHS.index(match[2][:3].lower()) + 1, int(match[3])
    else:
        raise ValueError(raw)
    if not any_year and not 1900 <= year <= 2100:
        raise ValueError(raw)
    return date(year, month, day)


def _parse_datetime(raw: str, any_year: bool = False) -> str:
    match = re.fullmatch(r"(\S+?)(?:[T ]+(\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?", raw)
    if not match:
        raise ValueError(raw)
    day = _parse_date(match[1], any_year)
    clock = (int(match[2] or 0), int(match[3] or 0), int(match[4] or 0))
    return datetime(day.year, day.month, day.day, *clock).isoformat(sep=" ")


def read_moment(text: str) -> str:
    """Text as a date and time, "YYYY-MM-DD HH:MM:SS", for a value that is compared with the data
    (a filter) rather than typed into it: the forms `parse_cell` reads, in every year a date can
    hold (1 to 9999), since the data may well hold a stray 9999-12-31. ValueError for text that
    is not a date. Digits of any script are read as 0-9."""
    from app.scripts import plain

    return _parse_datetime(plain(text).strip(), any_year=True)


_PARSERS = {
    "int": _parse_int,
    "decimal": _parse_decimal,
    "bool": _parse_bool,
    "date": lambda raw: _parse_date(raw).isoformat(),
    "datetime": _parse_datetime,
}


def parse_cell(text: str | None, family: str, column: str | None = None) -> Any:
    """What the user typed into a cell, as the JSON value an edit_cells step stores.

    Nothing typed means blank (None). Whole numbers and decimals accept "1,234", "$12" and "(5)";
    "45%" is 0.45; dates come back as "YYYY-MM-DD" and date-times as "YYYY-MM-DD HH:MM:SS"; text is
    kept as typed. Text that does not fit the column's family is a UserError that says so.
    """
    if text is None or text == "":
        return None
    if family not in _PARSERS:
        return text
    from app.scripts import plain  # digits of any script (٣, ３, ३) and full-width marks as ASCII (SPEC 48)

    raw = plain(text).strip()
    if not raw:
        return None
    try:
        return _PARSERS[family](raw)
    except ValueError:
        subject = f'Column "{column}"' if column else "This column"
        raise UserError(
            f'{subject} holds {_CELL_KIND[family]}; "{text}" is not one. '
            "Cast it to Text to type that."
        ) from None


# ---------------------------------------------------------------- free SQL

_scratch_lock = threading.RLock()
_scratch: duckdb.DuckDBPyConnection | None = None


def _on_scratch(method: str, *args: Any) -> Any:
    """Call a parser method on a private in-memory database that never holds data."""
    global _scratch
    with _scratch_lock:
        if _scratch is None:
            _scratch = connect(threads=1)
        return getattr(_scratch, method)(*args)


def check_expression(expr: Any, what: str = "formula") -> str:
    """One free-SQL expression typed by the user, ready to paste into a query.

    It must parse as exactly one expression, so it cannot end the statement around it; it comes
    back on its own lines inside parentheses, so a trailing comment cannot swallow what follows.

    It works on the columns of the row and table it is written for and reads nothing else: a
    subquery inside it that names a table (any table: the table's hash would not cover it, so the
    result could go stale) or calls a table function outside SAFE_TABLE_FUNCTIONS is refused.
    """
    if not isinstance(expr, str) or not expr.strip():
        raise UserError(f"The {what} is empty.")
    subject = f'The {what} "{shorten(expr)}"'
    for probe in (f"SELECT {expr}", f"SELECT (\n{expr}\n)"):
        try:
            statements = _on_scratch("extract_statements", probe)
        except duckdb.Error as exc:
            raise db_error(exc, subject) from None
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            raise UserError(f"{subject} must be a single expression.")
    try:
        tables, sources = _reads(f"SELECT (\n{expr}\n)")
    except UserError:
        raise UserError(f"{subject} must be a single expression.") from None
    own, other = f"A {what} can only use the columns of its own table", _foreign(sources)
    if other is not None:
        raise UserError(f"{subject} uses {other}. {own}; {other} is not available.")
    if tables:
        name = min(".".join(part for part in ref if part) for ref in tables)
        hint = "Join the tables first; for a total: sum(x) OVER ()."
        raise UserError(f'{subject} reads the table "{name}". {own}.', hint)
    return f"(\n{expr}\n)"


def check_select(sql: Any) -> str:
    """The text of one SELECT statement; the SQL table and the SQL console accept nothing else.

    It may read tables by name (which ones exist is the caller's business: `table_names`) and call
    the table functions of SAFE_TABLE_FUNCTIONS, which make rows out of their own arguments. Every
    other table function is refused by name, wherever in the query it stands - read_csv, read_text
    and glob read files of this computer; query_table, duckdb_tables and their like read what the
    hash of a table does not cover, so a result could go stale - and so is a listing of the tables
    there are (SHOW TABLES).
    """
    text = sql.strip() if isinstance(sql, str) else ""
    while text.endswith(";"):
        text = text[:-1].rstrip()
    if not text:
        raise UserError("The SQL is empty.", "Write one SELECT over a table.")
    try:
        statements = _on_scratch("extract_statements", text)
    except duckdb.Error as exc:
        raise db_error(exc, "The SQL") from None
    if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
        raise UserError("The SQL must be one SELECT statement.", "It can read tables but cannot change them.")
    other = _foreign(_reads(text)[1])
    if other is not None:
        reads_files = other.lower().startswith(("read_", "parquet_", "sniff_")) or other.lower() == "glob"
        hint = "Add the file to the EDA first." if reads_files else None
        raise UserError(f"SQL here can only read the tables of this EDA; {other} is not available.", hint)
    return text


STOP_EVERY_S = 0.02  # past its time, a block is stopped again this often until it has ended
_RAN_OUT = threading.local()  # .what = (setting, seconds) of the last time_limit of this thread that ran out


@contextmanager
def time_limit(
    cur: duckdb.DuckDBPyConnection, seconds: float | None = None, setting: str | None = "READ_SECONDS", said: float | None = None
) -> Iterator[threading.Event]:
    """Stop what runs on `cur` once the block has taken longer than `seconds` (default: the setting
    AUGER_READ_SECONDS). `setting` names the limit and `said` the number a message gives (the
    whole limit when `seconds` is what is left of it).

    DuckDB then raises an error that `db_error` words as "That took longer than 30 seconds
    (AUGER_READ_SECONDS). Narrow it down with a filter first." The block may run several statements: past its time the cursor is stopped
    again and again until the block ends, since a stop that falls between two statements is lost
    on the next one. Nothing is stopped after the block has ended, so the cursor can be used
    again at once. Yields an event that is set when the time ran out, which tells that error
    from one with another cause (a newer call on the lane, a real failure).
    """
    seconds = limits.READ_SECONDS if seconds is None else seconds
    _RAN_OUT.what = None
    ended, out_of_time = threading.Event(), threading.Event()

    def watch() -> None:
        if not ended.wait(max(seconds, 0.0)):
            out_of_time.set()
            while True:
                cur.interrupt()
                if ended.wait(STOP_EVERY_S):
                    return

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        yield out_of_time
    finally:
        ended.set()
        watcher.join()
        if out_of_time.is_set() and setting:  # setting None: a budget that runs out quietly, not a limit
            _RAN_OUT.what = (setting, seconds if said is None else said)


def _collect_reads(tree: Any) -> tuple[list[tuple[str, str, str]], list[str]]:
    """What a parse tree reads: every table it names, as (database, schema, table), and everything
    else it takes rows from - the name of each table function it calls (read_csv, duckdb_tables,
    range ...) and "SHOW" for a listing of the tables or databases there are. A name that stands
    for one of the query's own WITH parts where it is used is not a table. No recursion: a long
    formula nests deeper than Python likes."""
    found: list[tuple[str, str, str]] = []
    others: list[str] = []
    todo: list[tuple[Any, frozenset[str]]] = [(tree, frozenset())]
    while todo:
        node, scope = todo.pop()
        if isinstance(node, list):
            todo.extend((item, scope) for item in node)
        elif isinstance(node, dict):
            if isinstance(node.get("cte_map"), dict):  # a query: each WITH part sees the parts before it
                for part in node["cte_map"].get("map") or []:
                    todo.append((part.get("value"), scope))
                    scope = scope | {norm(part.get("key") or "")}
            first = scope  # what the first half of a recursive WITH part sees: its own name is still a table (or a file) there
            if node.get("type") == "RECURSIVE_CTE_NODE":  # only the half after UNION reads the part itself
                scope = scope | {norm(node.get("cte_name") or "")}
            if node.get("type") == "BASE_TABLE":
                database, schema, table = (node.get(key) or "" for key in ("catalog_name", "schema_name", "table_name"))
                if database or schema or norm(table) not in scope:
                    found.append((database, schema, table))
            elif node.get("type") == "TABLE_FUNCTION":  # FROM read_csv(...), FROM range(10): rows from a function
                function = node.get("function")
                others.append(str(function.get("function_name") or "") if isinstance(function, dict) else "")
            elif node.get("type") == "SHOW_REF" and not node.get("query"):  # SHOW TABLES; DESCRIBE t reads only t
                others.append("SHOW")
            todo.extend((value, first if key == "left" else scope) for key, value in node.items() if key != "cte_map")
    return found, others


@lru_cache(maxsize=256)
def _reads(sql: str) -> tuple[tuple[tuple[str, str, str], ...], tuple[str, ...]]:
    """(tables, other sources) of a SELECT, as `_collect_reads` finds them. Read from the parse
    tree, so the tables need not exist (DuckDB's own get_table_names binds the query, and fails on
    JOIN ... USING and others when they do not). Kept per text: the same query and the same
    formula are looked at again every time their table is planned."""
    try:
        with _scratch_lock:
            _on_scratch("execute", "SELECT json_serialize_sql(?)", [sql])
            tree = json.loads(_scratch.fetchone()[0])  # not orjson: it gives up on deeply nested trees
    except duckdb.Error as exc:
        raise db_error(exc, "The SQL") from None
    if tree.get("error"):
        if tree.get("error_type") != "parser":  # DuckDB only serializes SELECT statements
            raise UserError("The SQL must be one SELECT statement.", "It can read tables but cannot change them.")
        raise db_error(Exception(f"Parser Error: {tree.get('error_message')}"), "The SQL")
    tables, others = _collect_reads(tree.get("statements"))
    return tuple(tables), tuple(others)


def _tables(sql: str) -> tuple[tuple[str, str, str], ...]:
    """(database, schema, table) for every table a SELECT names."""
    return _reads(sql)[0]


def _foreign(sources: Iterable[str]) -> str | None:
    """The name of one thing free SQL takes rows from that is neither a table nor one of
    SAFE_TABLE_FUNCTIONS (the first by name, so the answer does not depend on the order found)."""
    found = sorted({name or "that function" for name in sources if name.lower() not in SAFE_TABLE_FUNCTIONS})
    return found[0] if found else None


def table_names(sql: str) -> set[str]:
    """The table names a SELECT reads (its own WITH names left out)."""
    return {table for _, _, table in _tables(sql)}


def prefixed_tables(sql: str) -> list[str]:
    """The tables a SELECT names with a schema or database in front, as "main.orders"."""
    return sorted({".".join(part for part in ref if part) for ref in _tables(sql) if ref[0] or ref[1]})


def check_regex(pattern: Any) -> str:
    """A pattern DuckDB can use; told apart here so a bad one fails when it is typed, not later."""
    if not isinstance(pattern, str) or not pattern:
        raise UserError("The pattern is empty.")
    try:
        _on_scratch("execute", "SELECT regexp_matches('', ?)", [pattern])
    except duckdb.Error as exc:
        reason = str(exc).split(":", 1)[-1].strip()
        raise UserError(f'The pattern "{shorten(pattern)}" is not valid: {reason}.') from None
    return pattern


# ---------------------------------------------------------------- DuckDB errors in plain words


def _type_word(type_name: str) -> str:
    kind = type_name.strip().upper().replace("_LITERAL", "")
    if kind in ("VARCHAR", "STRING"):
        return "text"
    if kind.strip('"') == "NULL":  # the database's word for it is not ours
        return "a blank value"
    if re.fullmatch(r"U?(TINY|SMALL|BIG|HUGE)?INT(EGER)?\d*", kind):
        return "a whole number"
    if kind.startswith(("DOUBLE", "FLOAT", "DECIMAL")):
        return "a decimal number"
    if kind.startswith("BOOL"):
        return "a yes/no value"
    if kind == "DATE":
        return "a date"
    if kind.startswith("TIMESTAMP"):
        return "a date and time"
    return type_name.strip().lower()


CLOSE_NAME = 0.7  # how alike (0 to 1) a name must be to what was typed to be offered as "Did you mean"


def _did_you_mean(typed: str, names: list[str]) -> str | None:
    """A hint naming the one of `names` closest to what was typed, or None when none is close:
    the database offers its nearest name however far away it is, and a wrong name misleads."""
    by_lower = {name.lower(): name for name in reversed(names)}
    close = difflib.get_close_matches(typed.lower(), list(by_lower), n=1, cutoff=CLOSE_NAME)
    return f'Did you mean "{by_lower[close[0]]}"?' if close else None


def _reason(text: str) -> tuple[str, str | None]:
    """(what went wrong, what to try) for a DuckDB error message."""
    head = text.split("\n\nLINE", 1)[0].strip()
    first = head.split("\n", 1)[0]
    if match := re.search(r'Referenced column "(.+?)" not found', head):
        candidates = re.search(r"Candidate bindings: (.+)", head)
        names = [n.split(".")[-1] for n in re.findall(r'"([^"]+)"', candidates[1])] if candidates else []
        names = [n for n in names if not n.startswith("__")]
        return f'there is no column called "{match[1]}"', _did_you_mean(match[1], names)
    if match := re.search(r'Table with name (.+?) does not exist|Referenced table "(.+?)" not found', head):
        return f'there is no table called "{match[1] or match[2]}"', None
    if match := re.search(r'Referenced column "(.+?)" was not found because the FROM clause is missing', head):
        return f'it uses "{match[1]}", which is not there', None
    if match := re.search(r"Macro (\w+)\(\) does not support the supplied arguments", head):
        takes = re.search(r"Candidate macros:\s*\w+\((.*?)\)", head)
        count = len([arg for arg in takes[1].split(",") if arg.strip()]) if takes else None
        return f'"{match[1]}" is given the wrong number of values', None if count is None else f"It takes {count}: {match[1]}({takes[1]})."
    if "syntax error at end of input" in first:
        return "it stops too early, something is missing at the end", None
    if "unterminated quoted" in first:
        return "a quote is opened but never closed", None
    if match := re.search(r'syntax error at or near "(.*)"', first):
        return f'there is a typing mistake near "{match[1]}"', None
    if match := re.search(r"No function matches the given name and argument types '(.+?)\((.*?)\)'", head):
        kinds = " and ".join(_type_word(arg) for arg in match[2].split(",") if arg.strip())
        return (
            f'"{match[1]}" cannot be used with {kinds}',
            "Cast the column first.",
        )
    if match := re.search(r"Function with name (\S+) does not exist", head):
        offered = re.search(r"Did you mean (.+)", head)
        names = re.findall(r'"([^"]+)"', offered[1]) if offered else []
        return f'there is no function called "{match[1]}"', _did_you_mean(match[1], names)
    if match := re.search(r"Cannot (?:compare|mix) values of type (.+?) and (?:type )?(.+?)(?: in | - |$)", first):
        return (
            f"it mixes {_type_word(match[1])} with {_type_word(match[2])}",
            "Cast one of them first.",
        )
    if match := re.search(r"Could not convert string '(.*?)' to (\w+)", head):
        return f'the value "{match[1]}" cannot be read as {_type_word(match[2])}', None
    if "must appear in the GROUP BY clause" in head:
        return (
            "it mixes a total (such as sum or count) with values from single rows",
            "For a total on every row: sum(x) OVER ().",
        )
    if match := re.search(r"WHERE clause cannot contain (aggregates|window functions)", head):
        across = "a total (such as sum or count)" if match[1] == "aggregates" else "a calculation across rows (OVER)"
        return f"a condition is tried on one row at a time, so it cannot hold {across}", None
    if match := re.search(r'(?:Table|Values list) "(.+?)" does not have a column named "(.+?)"', head):
        return f'there is no column called "{match[2]}" in "{match[1]}"', None
    if match := re.search(r'invalid (date|timestamp) field format: "(.*?)", expected|(date|timestamp) field value out of range: "(.*?)"', head):
        kind = "a date" if (match[1] or match[3]) == "date" else "a date and time"
        return f'the value "{match[2] if match[1] else match[4]}" cannot be read as {kind}', None
    if match := re.search(r'Could not parse string "(.*?)" according to format specifier "(.*?)"', head):
        return f'the value "{match[1]}" does not fit the date pattern "{match[2]}"', None
    if match := re.search(r'Ambiguous reference to table "(.+?)"', head):
        name = match[1].split(".")[-1]
        return f'the table "{name}" is used twice', f'Alias one of them: "{name} AS b".'
    if match := re.search(r'Ambiguous reference to column name "(.+?)" \(use: (.+?)\)', head):
        return f'more than one table has a column called "{match[1]}"', f"Write the table's name in front of it: {match[2]}."
    if re.search(r"Overflow in \w+ of|out of range for the destination type|(?i:failed to cast decimal value)", head):
        return "a number became too large to work with", OVERFLOW_HINT
    if re.search(r"(?i)date out of range|not in timestamp range", head):
        return "a date falls outside the calendar", None
    if match := re.search(r'(?i)function "(.+?)" is a table function', head):
        return f'"{match[1]}" makes a table, not one value', None
    if "Out of Memory" in head:
        return f"it needs more memory than the {settings.MEMORY} Auger may use (AUGER_MEMORY)", "Filter the table down first."
    if "No space left on device" in head:
        return "the disk is full", "Nothing saved is lost. Free disk space, then do it again."
    if "INTERRUPT" in head:
        return "that took too long", "Narrow it down with a filter first."
    plain = re.sub(r"^[A-Za-z ]+ Error: ", "", first).rstrip(".!")
    # a message of the database's own: its word for a blank is not ours (what stands in quotes is the user's)
    plain = re.sub(r"""("[^"]*"|'[^']*')|\bNULL\b""", lambda found: found[1] or "blank", plain)
    if plain[1:2].islower():  # a sentence, to follow "... does not work: "; a word in capitals (GROUP BY) stays
        plain = plain[:1].lower() + plain[1:]
    return plain or "the database could not run it", None


_DAMAGE = ("Corrupt database file", "has been invalidated")  # what DuckDB says of a file it can no longer trust ...
_DAMAGE_OF_FILE = ("Could not read enough bytes", "not a valid DuckDB database")  # ... and what it says naming the file
DATABASE_FILE = "db.duckdb"  # the cache of a case (app.case)


def damaged(exc: BaseException) -> bool:
    """True for a DuckDB error that says the database file of a case is damaged (a block that
    fails its checksum, a file cut short) or that the database shut itself after a fatal error
    and must be opened again. Told by what the error says, never by its kind: a fault of the
    database's own stays unexpected. The file is only a cache: `Case.db` throws it away and the
    tables are built again from the files."""
    if not isinstance(exc, duckdb.Error):
        return False
    text = str(exc)
    cut_short = DATABASE_FILE in text and any(mark in text for mark in _DAMAGE_OF_FILE)
    return cut_short or any(mark in text for mark in _DAMAGE)


_NO_COLUMN = re.compile(r'Referenced column "(.+?)" not found|does not have a column named "(.+?)"')


OVERFLOW_HINT = "Cast to a decimal first: CAST(column AS DOUBLE)."  # for SQL the user typed


def db_error(exc: Exception, subject: str | None = None, renamed: dict[str, str] | None = None, typed: bool = True) -> UserError:
    """A DuckDB error as a UserError in plain words.

    `subject` names what the user wrote, for example 'The formula "units *"'; the reason follows it.
    `renamed` is {old name: new name} for columns renamed since that was written: when the error
    is about a column under its old name, it says what the column is called now. `typed` False: the
    subject is a step made by a form, so hints about changing typed SQL are left out.

    A damaged database (`damaged`) is nobody's mistake and is never put into words here: the
    error is raised on as it is, so it reaches `Case.db`, which starts the cache afresh.
    """
    if damaged(exc):
        raise exc
    missing = _NO_COLUMN.search(str(exc)) if renamed else None
    if missing:
        name = missing[1] or missing[2]
        new = next((new for old, new in renamed.items() if norm(old) == norm(name)), None)
        if new is not None:
            return UserError(f'There is no column called "{name}" any more: it was renamed to "{new}".', "Use that instead.")
    reason, hint = _reason(str(exc))
    ran_out = getattr(_RAN_OUT, "what", None)
    if reason == "that took too long" and ran_out:
        _RAN_OUT.what = None
        reason = f"that took longer than {limit_said(*ran_out)}"
    if not typed and hint == OVERFLOW_HINT:
        hint = None  # a step made by a form: there is no SQL of the user's to change, and no other column to name
    message = f"{subject} does not work: {reason}." if subject else f"{reason[:1].upper()}{reason[1:]}."
    return UserError(message, hint)
