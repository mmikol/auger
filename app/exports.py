"""Getting a table out as a file (SPEC 4, 14): CSV or Excel.

    export(case, nid, fmt="csv", filter=None, at=None, stamp=None) -> Export(path, filename, media_type)

The file holds the visible columns of the table `nid` (never the hidden __rid and __ord), its
rows in display order, and with `filter` (a Filter of SPEC 2.1; it may name "__rid") only the rows
the filter keeps. `at` is a step id: the table as it was after that step. The file is written
under DATA_DIR/tmp/exports and is the caller's to delete once it is sent; its download name is
"<table>_<yyyymmdd_hhmm>.<csv|xlsx>", with `stamp` (the browser's own "yyyymmdd_hhmm") when given
and the server's clock otherwise.

What a file holds, in both formats: a blank cell for a blank value and for a number or date that
is not finite (as on screen); columns of other types (lists, times, ...) as text.

CSV   UTF-8 with a byte order mark, so that Excel reads accents right; commas, quotes doubled,
      one "\\n" after every row, the column names in the first row. Numbers and dates are plain
      (1234.5, 2026-03-09, 2026-03-09 14:30:00, true / false). No row is ever an empty line (a
      blank cell of a one-column table is written as ""), so no program drops it on the way in.
      DuckDB writes the file in one go: a million rows take about half a second.
Excel one sheet named after the table: real numbers, dates and yes/no values, the header row
      bold and frozen, column widths fitted to the first rows. Text is always written as text
      ("=1+1" and "00123" stay what they are); a whole number of more than 15 digits and a date
      Excel cannot hold (before 1900) are written as text too, so that not a digit changes. A
      table with more rows than a sheet holds (1,048,575 under the header), or with a cell of
      more than 32,767 characters, is refused in plain words that offer CSV (code "excel_limit").
      The rows are first written out by DuckDB (the case is held for that moment only), then
      read back one by one into the workbook, which goes straight to disk: a million rows work,
      nothing is held in memory, and the app stays usable while a big workbook is written -
      whatever happens to the case meanwhile, the file holds the table as it was when asked for.
"""

from __future__ import annotations

import csv
import io
import re
import secrets
import shutil
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable

import duckdb
import xlsxwriter

from app import engine, filters, nodes
from app.case import Case
from app.config import limits, settings
from app.errors import UserError
from app.sqlutil import ORD, RID, db_error, lit, qi, time_limit

FORMATS = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
EXCEL_ROWS = 1_048_576  # rows of a sheet, the header row included
EXCEL_COLUMNS = 16_384
EXCEL_CELL = 32_767  # characters one cell holds, as Excel counts them (see `_excel_length`)
EXCEL_SHEET_NAME = 31
EXCEL_WHOLE = 10**15 - 1  # the largest whole number Excel keeps every digit of
EXCEL_FIRST_DAY = date(1900, 1, 1)
WIDTH_ROWS = 1000  # rows looked at to fit the column widths
WIDTH_MIN, WIDTH_MAX = 8, 60  # in characters
STATEMENT_LIMIT_S = limits.EXPORT_SECONDS  # one statement of an export may run this long (AUGER_EXPORT_SECONDS)
STALE_S = 3600  # files left behind by an export that never finished are removed after this long
RID_COLUMN = {"name": RID, "type": "VARCHAR", "family": "text"}  # lets a filter name the hidden row id
BOM = "\N{BYTE ORDER MARK}"  # U+FEFF, spelled out so that no editor can lose it
_STAMP = re.compile(r"\d{8}_\d{4}")
_NOT_IN_FILE_NAMES = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]+')
_NOT_IN_SHEET_NAMES = re.compile(r"[\[\]:*?/\\\x00-\x1f]")


@dataclass
class Export:
    """A finished export: the file on disk, the name it downloads as and its media type."""

    path: Path
    filename: str
    media_type: str


def _folder() -> Path:
    """Where exports are written; what an export that never finished left there is removed."""
    folder = settings.DATA_DIR / "tmp" / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    for stale in folder.iterdir():
        try:
            if time.time() - stale.stat().st_mtime > STALE_S:
                shutil.rmtree(stale) if stale.is_dir() else stale.unlink()
        except OSError:
            pass  # another request removed it first
    return folder


def _file_stem(name: str) -> str:
    """The table's name as the start of a file name on any system."""
    return _NOT_IN_FILE_NAMES.sub("_", name).strip(" .") or "table"


def _sheet_name(name: str) -> str:
    """The table's name as Excel accepts it for a sheet: at most 31 characters as Excel counts
    them, none of []:*?/\\, no apostrophe at either end, and not the name Excel keeps for itself."""
    text, room = "", EXCEL_SHEET_NAME
    for char in _NOT_IN_SHEET_NAMES.sub("_", name):
        room -= 2 if ord(char) > 0xFFFF else 1
        if room < 0:
            break
        text += char
    text = text.strip("'").strip() or "Sheet1"
    return "History_" if text.lower() == "history" else text


def export(case: Case, nid: str, fmt: Any = "csv", filter: Any = None, at: str | None = None, stamp: Any = None) -> Export:
    """Write the table to a file (see the module docstring) and say where it is and what to call it.

    NotFound for a table or step that is not there; UserError for an unknown format, a filter
    that does not fit the table, a table that cannot be built, and for what Excel cannot hold."""
    asked, fmt = fmt, fmt.strip().lower() if isinstance(fmt, str) else None
    if fmt not in FORMATS:
        raise UserError(f'"{asked}" is not a format a table can be saved in. Use csv or xlsx.')
    path = _folder() / f"{case.id}-{secrets.token_hex(6)}.{fmt}"
    rows = path.with_name(f"{path.name}.rows")  # for a workbook: its rows, written out by DuckDB first
    try:
        with case.db() as cur:  # held until the rows are written out: one recipe for the name, the columns and the rows
            name = nodes.get_node(case.recipe, nid)["name"]
            table, columns = engine.ensure_at(case, nid, at or None), engine.columns_at(case, nid, at or None)
            if not columns:
                raise UserError(f"{name} has no columns to save.")
            where = filters.compile_filter(filter, [*columns, RID_COLUMN], name)
            source, filtered = f"{table} WHERE {where}" if where else table, where is not None
            if fmt == "csv":
                _write_csv(cur, source, columns, path, filtered)
            else:
                _check_fits(cur, name, source, columns, filtered)
                _copy(cur, source, columns, rows, None, filtered)
        if fmt == "xlsx":  # the case is free again: nothing done to it meanwhile reaches the workbook or waits for it
            _fill_workbook(name, columns, rows, path)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    finally:
        rows.unlink(missing_ok=True)
    when = stamp if isinstance(stamp, str) and _STAMP.fullmatch(stamp) else datetime.now().strftime("%Y%m%d_%H%M")
    return Export(path, f"{_file_stem(name)}_{when}.{fmt}", FORMATS[fmt])


# ---------------------------------------------------------------- the rows, written by DuckDB


def _value(column: dict) -> str:
    """SQL for a column as it goes into a file: blank when it is not finite, text when it is of
    a type neither format knows."""
    ref = qi(column["name"])
    if column["family"] in ("date", "datetime") or column["type"] in ("DOUBLE", "FLOAT"):
        return f"CASE WHEN isfinite({ref}) THEN {ref} END"
    return f"CAST({ref} AS VARCHAR)" if column["family"] == "other" else ref


def _run(cur: duckdb.DuckDBPyConnection, sql: str, filtered: bool) -> duckdb.DuckDBPyConnection:
    """One statement of an export, stopped when it runs too long, its errors in plain words."""
    try:
        with time_limit(cur, STATEMENT_LIMIT_S, "EXPORT_SECONDS"):
            return cur.execute(sql)
    except (duckdb.InternalException, duckdb.FatalException):
        raise
    except duckdb.InterruptException as exc:
        raise db_error(exc) from None
    except duckdb.Error as exc:
        raise db_error(exc, "The filter" if filtered else None) from None


def _copy(
    cur: duckdb.DuckDBPyConnection, source: str, columns: list[dict], path: Path, start: str | None, filtered: bool
) -> int:
    """Have DuckDB write the rows of `source` to `path` as CSV, in display order, after the text
    `start` when there is one; returns how many rows it wrote. Every row ends with one "\\n"."""
    items = ", ".join(f"{_value(column)} AS {qi(column['name'])}" for column in columns)
    if len(columns) == 1:  # a blank cell would leave an empty line, which many programs skip: write "" instead
        items = f"coalesce(CAST({_value(columns[0])} AS VARCHAR), '') AS {qi(columns[0]['name'])}"
    options = "FORMAT csv, HEADER false, DELIMITER ',', QUOTE '\"', ESCAPE '\"', NULLSTR ''"
    if start is not None:  # with a PREFIX, DuckDB puts the line break between the rows and the SUFFIX after the last one
        options += f", PREFIX {lit(start)}, SUFFIX {lit(chr(10))}"
    copy = f"COPY (SELECT {items} FROM {source} ORDER BY {ORD}) TO {lit(str(path))} ({options})"
    return _run(cur, copy, filtered).fetchone()[0]


def _write_csv(cur: duckdb.DuckDBPyConnection, source: str, columns: list[dict], path: Path, filtered: bool) -> None:
    """The byte order mark and the header row, then the rows as DuckDB writes them."""
    header = io.StringIO()
    csv.writer(header, lineterminator="\n").writerow([column["name"] for column in columns])
    start = BOM + header.getvalue()
    if not _copy(cur, source, columns, path, start, filtered):
        path.write_bytes(start.encode("utf-8"))  # no rows: the header row alone, without the line the SUFFIX would add


# ---------------------------------------------------------------- Excel


def _too_much(message: str) -> UserError:
    return UserError(message, "Save it as CSV instead, or filter it down first.", code="excel_limit")


def _excel_length(text: str) -> str:
    """SQL for the length of a text as Excel counts it: a character outside the basic plane (an
    emoji, say) counts twice. A text of no more bytes than a cell holds characters fits whatever
    it is made of, so only longer ones are counted that closely."""
    beyond = f"len(regexp_extract_all({text}, '[\\x{{10000}}-\\x{{10FFFF}}]'))"
    return f"CASE WHEN strlen({text}) <= {EXCEL_CELL} THEN length({text}) ELSE length({text}) + {beyond} END"


def _check_fits(cur: duckdb.DuckDBPyConnection, name: str, source: str, columns: list[dict], filtered: bool) -> None:
    """Refuse, before anything is written, what an Excel sheet cannot hold (the library that
    writes the workbook would cut a cell that is too long without a word)."""
    if len(columns) > EXCEL_COLUMNS:
        raise _too_much(f"{name} has {len(columns):,} columns, and an Excel sheet holds at most {EXCEL_COLUMNS:,}.")
    texts = [column for column in columns if column["family"] in ("text", "other")]
    longest = "".join(f", max({_excel_length(_value(column))})" for column in texts)
    rows, *lengths = _run(cur, f"SELECT count(*){longest} FROM {source}", filtered).fetchone()
    if rows > EXCEL_ROWS - 1:
        counted = f"The filter keeps {rows:,} rows of {name}" if filtered else f"{name} has {rows:,} rows"
        raise _too_much(f"{counted}, and an Excel sheet holds at most {EXCEL_ROWS - 1:,} under its header.")
    for column, length in zip(texts, lengths):
        if length is not None and length > EXCEL_CELL:
            raise _too_much(
                f'The column "{column["name"]}" has a cell of {length:,} characters, '
                f"and an Excel cell holds at most {EXCEL_CELL:,}."
            )


def _shown_length(text: str, family: str) -> int:
    """About how many characters a cell takes on screen in Excel, given the text DuckDB wrote for it."""
    if family == "datetime":
        return 19
    if family == "decimal":
        return min(len(text), 12)
    return max(len(line) for line in text.split("\n"))


def _writers(sheet: Any, book: Any, columns: list[dict]) -> list[Callable[[int, int, str], Any]]:
    """Per column, the call that writes one cell, given as the text DuckDB wrote, as the Excel type it is."""
    whole, day = book.add_format({"num_format": "0"}), book.add_format({"num_format": "yyyy-mm-dd"})
    moment = book.add_format({"num_format": "yyyy-mm-dd hh:mm:ss"})
    first_moment = datetime(EXCEL_FIRST_DAY.year, 1, 1)

    def write_whole(row: int, col: int, text: str) -> Any:
        if -EXCEL_WHOLE <= int(text) <= EXCEL_WHOLE:
            return sheet.write_number(row, col, int(text), whole)
        return sheet.write_string(row, col, text)  # Excel would change its last digits

    def write_decimal(row: int, col: int, text: str) -> Any:
        return sheet.write_number(row, col, float(text))

    def write_yes_no(row: int, col: int, text: str) -> Any:
        return sheet.write_boolean(row, col, text == "true")

    def write_day(row: int, col: int, text: str) -> Any:
        try:
            value = date.fromisoformat(text)
        except ValueError:  # a year Excel has no number for
            return sheet.write_string(row, col, text)
        return sheet.write_datetime(row, col, value, day) if value >= EXCEL_FIRST_DAY else sheet.write_string(row, col, text)

    def write_moment(row: int, col: int, text: str) -> Any:
        try:
            value = datetime.fromisoformat(text)
        except ValueError:
            return sheet.write_string(row, col, text)
        return sheet.write_datetime(row, col, value, moment) if value >= first_moment else sheet.write_string(row, col, text)

    by_family = {"int": write_whole, "decimal": write_decimal, "bool": write_yes_no, "date": write_day, "datetime": write_moment}
    return [by_family.get(column["family"], sheet.write_string) for column in columns]


def _fill_workbook(name: str, columns: list[dict], rows: Path, path: Path) -> None:
    """Write the workbook at `path` from the rows DuckDB wrote to the file `rows` (`_copy`)."""
    book = xlsxwriter.Workbook(str(path), {"constant_memory": True, "tmpdir": str(path.parent)})
    book.use_zip64()  # a sheet of a million rows can pass 4 GB before it is packed
    try:
        sheet = book.add_worksheet(_sheet_name(name))
        bold = book.add_format({"bold": True})
        for position, column in enumerate(columns):
            sheet.write_string(0, position, column["name"], bold)
        sheet.freeze_panes(1, 0)
        write, families = _writers(sheet, book, columns), [column["family"] for column in columns]
        widths = [len(column["name"]) for column in columns]
        with open(rows, newline="", encoding="utf-8") as handle:
            for number, cells in enumerate(csv.reader(handle), start=1):
                for position, text in enumerate(cells):
                    if text:
                        if write[position](number, position, text):  # the library says it left the cell out or cut it
                            raise _too_much(f'Excel cannot hold the cell in row {number:,} of the column "{columns[position]["name"]}".')
                        if number <= WIDTH_ROWS:
                            widths[position] = max(widths[position], _shown_length(text, families[position]))
        for position, width in enumerate(widths):
            sheet.set_column(position, position, min(WIDTH_MAX, max(WIDTH_MIN, width + 2)))
    finally:
        book.close()
