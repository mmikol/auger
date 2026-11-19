"""Files and pasted cells into raw tables, and the first reading of their layout.

A raw table holds one sheet exactly as it was read: columns c1..cN, all VARCHAR, plus `__rid BIGINT`,
the row's position in the original (the Excel row number; for text files the n-th row of the file,
blank lines counted, a quoted cell over several lines being one row). Rows and columns without any
content are left out and counted, so `__rid` has gaps where blank rows were. Nothing is interpreted
in the table itself: which row holds the names, where the data starts and ends and what the columns
are called is a *guess* returned next to it, in the shape of a source table's settings (SPEC 3.4).

Public API (SPEC 6)
-------------------
load_file(cur, path, original_name, table_for, include_hidden=False, encoding=None) -> list[dict]
    One dict per sheet (text files: exactly one). `table_for(index)` names the raw table to create;
    it is only called for sheets that are loaded. Spreadsheets are told by their content, not their
    name (.xlsx .xlsm .xlsb .xls .ods); everything else is read as delimited text. A file with a
    spreadsheet's name that holds something else is a UserError when that is a web page, anything
    that is not text, or text without columns; a text table under such a name (a renamed CSV, a
    tab-separated export called .xls) is read, and its first warning says so.
    {"index": int,               # the sheet's position in the workbook, 0 for text files
     "name": str,                # sheet name; for text files the file name without its ending
     "hidden": bool,             # hidden sheets are listed, and loaded only with include_hidden=True
     "table": str | None,        # None when nothing was loaded: a hidden sheet not asked for, a sheet
                                 # or file without cells, a sheet that could not be read
     "rows": int, "cols": int,   # size of the raw table (0, 0 when there is none)
     "guess": {"header_row": int | None,   # __rid of the row holding the names; None = no header
               "first_row": int,           # __rid of the first data row (always after the header rows)
               "last_row": int | None,     # __rid of the last data row; None = to the end; never < first_row
               "columns": [str | None]},   # one name per raw column c1..cN; None = leave the column out
     "titles": [str], "footnotes": [str],  # the rows above the header and under the data, one text per row
     "totals_rid": int | None,   # __rid of a totals row at the bottom (label and sums both agree); the
                                 # row is inside first_row..last_row: removing it is the caller's step
     "warnings": [str],          # plain sentences: several blocks, stray quotes, unreadable lines
     "receipt": {"rows_in_file", "title_rows", "header_rows", "data_rows", "totals_rows",
                 "footnote_rows", "blank_rows_dropped", "blank_cols_dropped",
                 "other_rows",                              # rows of other blocks, left out
                 "rejected_rows", "repaired_rows",          # how many; the two lists show the first 50
                 "rejects": [{"line": int, "text": str}],   # lines that are not in the table
                 "repaired": [{"line": int, "text": str}],  # lines read without quoting (stray quote)
                 "encoding": str | None,    # "UTF-8", "UTF-16 LE", "UTF-16 BE", "UTF-32", or a code page of
                                            # app/code_pages.py ("Windows-1250", "GB18030 (GBK)" ...); None: no text file
                 "lost_bytes": int,         # bytes that encoding has no character for, read as \ufffd (a warning says so)
                 "repeated_header_rows": int,  # rows repeating the header inside the data (app/header_repeats.py)
                 "rejected_limits": [{"setting", "limit", "unit", "lines", "most", "least"}],  # what the rejected lines
                                            # went over: AUGER_FILE_COLUMNS (fields), AUGER_LINE_CHARS, AUGER_RECORD_CHARS
                 "delimiter": str | None,   # comma, tab, semicolon or pipe; None for a text of one column
                 "header_in_doubt": bool,   # the header row holds numbers or dates: it may be data
                 "sentence": str},          # "5,024 rows = 3 title + 1 header + 5,018 data + 1 totals + 1 footnote. ..."
     "declared": [...]}          # workbooks, Parquet and JSON only: per raw column the type the file declares,
                                 # None or [family, first row, last row, row above, row below] (app/declared.py)
    rows_in_file = title_rows + header_rows + data_rows + repeated_header_rows + totals_rows + footnote_rows
    + blank_rows_dropped + other_rows + rejected_rows, always.
    Names are the original header text with white space collapsed, unique ignoring case (_2, _3),
    never empty ("Column C" = the letter the column has in the file) and never starting with "__";
    sqlutil.clean_names leaves them as they are. Two header rows give "Upper - Lower", a row of
    units is appended as "Weight (kg)", merged header cells repeat across.
    A sheet that failed also carries "error": str (a plain sentence) and "detail": str (the technical
    reason, for the log). A file that cannot be opened at all is a UserError.
    A Parquet file (told by its first bytes) and a JSON file (.json, .jsonl, .ndjson: a list of
    records, one record per line, or one object that wraps such a list) give one table each: DuckDB
    reads the file, the column names become row 1 and every value is written as the text a cell
    would hold (1200.0 as 1200, TRUE / FALSE, a nested list or object as JSON), so header, types and
    row range are found the same way as for any other file.
load_text(cur, text, table) -> dict
    Pasted cells (tab-separated as copied from a spreadsheet, or CSV) -> the same dict for one table
    (index 0, name "Pasted data", encoding None).
raw_rows(cur, table, limit=60) -> list[list]
    The first rows of a raw table for the import settings dialog: [__rid, cell 1, ..., cell N] each,
    cells as text or None.
detect_layout(cur, table) -> dict
    The "guess" for a raw table. For a table made by load_file / load_text it is the same guess:
    what only the file knew (where the columns stood, merged header cells) is kept in the table's
    comment. Any other table with c1..cN and __rid works too.

How a text file is read: the encoding comes from a fixed ladder (byte order mark, UTF-16 by its NUL
bytes, strict UTF-8 over the whole file, else the code page that reads it best, app/code_pages.py;
`encoding` overrides it); the delimiter is the one of comma, tab,
semicolon and pipe that gives most of the first 200 lines the same number of fields. Python then
streams the file into a temporary UTF-8 copy in which every row starts with its position, and
DuckDB reads that copy with explicit settings only (no detection of any kind). A row whose quotes
do not add up (a stray quote that would swallow the rows after it) is read without quoting and
reported; `="00123"` is unwrapped; a line of dashes counts as blank. Excel sheets (python-calamine)
go through the same copy and loader: whole numbers lose their ".0", dates read 2026-03-15,
date-times 2026-03-15 14:30:00 (midnight as a date), yes/no TRUE / FALSE, error cells are blank.
An Apple Numbers file (numbers-parser) is read the same way, one entry per table in the order of
the document: a sheet with one table is called by the sheet's name, a sheet with several gives
"<sheet> - <table>" each. Formulas, merged cells, currencies and durations are read as their values.
"""

from __future__ import annotations

import codecs
import csv
import datetime as dt
import itertools
import json
import os
import re
import shutil
import tempfile
import threading
import unicodedata
import warnings
import zipfile
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from python_calamine import CalamineWorkbook, PasswordError, SheetTypeEnum, SheetVisibleEnum

from app import code_pages  # agent readers: the code page of a text file that is not UTF-8 (G01)
from app import declared  # agent infer: the types a workbook, Parquet or JSON file declares (G08)
from app import header_repeats  # agent readers: rows that repeat the header inside the data (G02)
from app import locale_words as lw
from app import typeparse
from app.config import LIMIT_BY_NAME, limits
from app.errors import UserError
from app.sqlutil import RID, listing, lit, qi, shorten, tidy_name, unique_name

_WHITE = typeparse.WHITE  # what counts as nothing in a cell: spaces, tabs, line breaks, non-breaking and zero-width characters
_END_MARK = "\x1a"  # Ctrl-Z, which DOS programs write after the last line of a text file
_NOTHING = _WHITE + "-=_+*~|:" + _END_MARK  # a row of these only is blank: an empty line, or a rule drawn with dashes
_DELIMITERS = (",", "\t", ";", "|")
_RARITY = {",": 0, ";": 1, "|": 2, "\t": 3}  # between two equally good delimiters the one rarer in ordinary text wins
_ONE_COLUMN = "\x1f"  # the delimiter used for a text without one: a character no cell contains
# limits (app/config.py, read when the app starts): AUGER_SNIFF_LINES, _FILE_COLUMNS, _RECORD_CHARS, _LINE_CHARS,
# _LAYOUT_ROWS, _HEADER_ROWS, _SHEET_BLOCKS; AUGER_TOTALS_COLUMNS is read at the time of use
_SAMPLE_LINES = int(limits.SNIFF_LINES)  # lines that decide the delimiter
_MAX_COLUMNS = int(limits.FILE_COLUMNS)  # a row with more fields than this is not loaded
_MAX_SPAN = 1000  # lines one quoted cell may run over before its opening quote counts as stray
_MAX_RECORD = int(limits.RECORD_CHARS)  # characters of one row, same purpose
_MAX_LINE = int(limits.LINE_CHARS)  # characters of one line of text; a longer one is not loaded
_TOO_LONG = '\x00"'  # marks such a line: NUL never survives in a line, and the quote sends it down the careful path
_HEAD = int(limits.LAYOUT_ROWS)  # rows read from the top of a table to understand it
_CANDIDATES = int(limits.HEADER_ROWS)  # rows that may be the header
_AHEAD = 20  # rows under a candidate that show what its columns hold
_TAIL = 60  # rows read from the bottom (footnotes, totals row)
_LONG = 60  # a cell longer than this is a sentence, not a column name
_MAX_BLOCKS = int(limits.SHEET_BLOCKS)  # more gaps than this and the sheet is taken as one block
_LISTED = 50  # rejected / repaired lines listed in a receipt
_WORKBOOK_ENDINGS = (".xlsx", ".xlsm", ".xlsb", ".xls", ".ods")  # names that promise a spreadsheet
_NUMBERS_ENDING = ".numbers"  # the name of an Apple Numbers file, which is told by what it holds
_JSON_ENDINGS = (".json", ".jsonl", ".ndjson")  # names read as JSON; a Parquet file is told by its first bytes
_REJECT_TABLES = ("auger_rejects", "auger_reject_scans")  # made and dropped during one read
_LINE_BYTES = max(64 << 20, 16 * _MAX_RECORD)  # bytes one row of a spool file may have: _MAX_RECORD and one more line, in UTF-8 with quotes doubled
_READ_OPTIONS = (  # buffer_size is named because DuckDB otherwise books 16 times max_line_size (1 GiB) for a read of any size
    "auto_detect=false, header=false, all_varchar=true, null_padding=true, quote='\"', escape='\"', "
    f"new_line='\\n', max_line_size={_LINE_BYTES}, buffer_size={_LINE_BYTES}, store_rejects=true, "
    f"rejects_table={lit(_REJECT_TABLES[0])}, rejects_scan={lit(_REJECT_TABLES[1])}"
)
_NOTE_MARK = "auger.readers"  # marks the table comment in which a raw table keeps what its file knew
_NOTE_MARKS = (_NOTE_MARK, "crossdock.readers")  # the mark written before the rename (2026-11-18), still read in saved EDAs
_QUOTED = re.compile(r'"[^"]*(?:""[^"]*)*"')
_NAME_PART = re.compile(r'"((?:[^"]|"")*)"|([^".]+)')
_PLAIN_NUMBER = "-?[0-9]+(\\.[0-9]+)?"

csv.field_size_limit(max(csv.field_size_limit(), _MAX_LINE))


# ---------------------------------------------------------------- text into lines


def _encoding(head: bytes) -> tuple[str, str]:
    """(Python codec, the name the user sees) from the first bytes; plain UTF-8 still has to pass a strict read."""
    if head.startswith(codecs.BOM_UTF8):
        return "utf-8-sig", "UTF-8"
    if head.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return "utf-32", "UTF-32"
    if head.startswith(codecs.BOM_UTF16_LE):
        return "utf-16", "UTF-16 LE"
    if head.startswith(codecs.BOM_UTF16_BE):
        return "utf-16", "UTF-16 BE"
    nul = head.count(0)  # UTF-16 without a mark passes a UTF-8 read: tell it by its NUL bytes
    if head and nul >= 0.3 * len(head):
        little = head[1::2].count(0) >= head[0::2].count(0)
        return ("utf-16-le", "UTF-16 LE") if little else ("utf-16-be", "UTF-16 BE")
    if head and nul >= 0.05 * len(head):  # fewer, as in a text of another script: all on one side, and it reads as text
        for codec, label, side in (("utf-16-le", "UTF-16 LE", head[1::2]), ("utf-16-be", "UTF-16 BE", head[0::2])):
            if side.count(0) >= 0.95 * nul and _reads_as_text(head[: len(head) // 2 * 2].decode(codec, "replace")):
                return codec, label
    return "utf-8", "UTF-8"


_LOST = threading.local()  # bytes the reading of this thread could not decode (agent readers)


def _count_lost(error: UnicodeError) -> tuple[str, int]:
    """Decode a byte that does not belong to the encoding as \ufffd, and count it."""
    _LOST.bytes = getattr(_LOST, "bytes", 0) + (error.end - error.start)  # type: ignore[attr-defined]
    return "\ufffd", error.end  # type: ignore[attr-defined]


codecs.register_error("auger.lost", _count_lost)
_LOSING = "auger.lost"  # the errors= of a reading that keeps what it can and counts the rest


def _reads_as_text(text: str) -> bool:
    """True for characters that a text is written with: at most one in fifty a control, unassigned, private or
    undecodable character (agent readers: UTF-16 of a script beyond Latin has few NUL bytes)."""
    odd = sum(1 for ch in text if ch == "\ufffd" or (unicodedata.category(ch) in ("Cc", "Cn", "Co", "Cs") and ch not in "\t\n\r"))
    return bool(text) and odd * 50 <= len(text)


def _decoded(path: Path, codec: str, errors: str, compose: bool = False) -> Iterator[str]:
    """The file as text, a megabyte at a time. `compose`: in composed form (NFC), a line at a time, for a code page
    that writes accents as marks of their own (code_pages.combining)."""
    decoder = codecs.getincrementaldecoder(codec)(errors=errors)
    held = ""
    with open(path, "rb") as handle:
        while block := handle.read(1 << 20):
            if text := decoder.decode(block):
                if compose:  # whole lines only: a mark is never cut from its letter
                    body, cut, held = (held + text).rpartition("\n")
                    if not cut:
                        continue
                    text = unicodedata.normalize("NFC", body + cut)
                yield text
    text = held + decoder.decode(b"", final=True)
    if text:
        yield unicodedata.normalize("NFC", text) if compose else text


def _without_end_mark(chunks: Iterable[str]) -> Iterator[str]:
    """The text without the end-of-file mark of DOS: after the last line, whether or not line ends
    follow it, the mark is no row and no part of the last cell. Anywhere else it stays what it is."""
    tail = ""  # the marks and line ends seen last: they are the end of the file unless more text follows
    for text in chunks:
        text = tail + text
        body = text.rstrip(_END_MARK + "\r\n")
        tail = text[len(body) :]
        if body:
            yield body
    if tail := tail.partition(_END_MARK)[0]:  # the file ends at its mark
        yield tail


def _lines(chunks: Iterable[str]) -> Iterator[str]:
    """Lines without their line ends. \\r\\n and \\r count as \\n; NUL characters are dropped, and so
    is the end-of-file mark of DOS.

    A line longer than _MAX_LINE is not a row of a table: only its first 200 characters come
    back, behind the mark _TOO_LONG and its length ("<mark><length>\x00<text>"), so that a file without
    line breaks cannot fill the memory.
    """
    carry, held, skipping, size = "", "", False, 0
    for text in _without_end_mark(chunks):
        text = held + text
        held = ""
        if text.endswith("\r"):  # may be the first half of a \r\n cut in two
            text, held = text[:-1], "\r"
        if "\x00" in text:
            text = text.replace("\x00", "")
        if "\r" in text:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        if skipping:  # inside a line that is too long: wait for its end
            before, ended, text = text.partition("\n")
            size += len(before)
            if not ended:
                continue
            yield f"{_TOO_LONG}{size}\x00{carry}"
            carry, skipping = "", False
        parts = (carry + text).split("\n")
        carry = parts.pop()
        for part in parts:
            yield part if len(part) <= _MAX_LINE else f"{_TOO_LONG}{len(part)}\x00{part[:200]}"
        if len(carry) > _MAX_LINE:
            carry, skipping, size = carry[:200], True, len(carry)
    if skipping:
        yield f"{_TOO_LONG}{size}\x00{carry}"
    elif held or carry:
        yield carry


def _sample_rows(sample: list[str]) -> list[str]:
    """The first lines as rows: a quoted cell that runs over a few lines is one row."""
    rows, number = [], 0
    while number < len(sample):
        row, quotes, reach = sample[number], sample[number].count('"'), number + 1
        while quotes % 2 and reach < min(len(sample), number + 20):
            quotes += sample[reach].count('"')
            reach += 1
        if quotes % 2 == 0 and reach > number + 1:
            row, number = "\n".join(sample[number:reach]), reach
        else:
            number += 1
        if row.strip(_WHITE):
            rows.append(row)
    return rows


def _delimiter(sample: list[str], tab_first: bool) -> tuple[str, int]:
    """(delimiter, the usual number of fields) from the first lines; (_ONE_COLUMN, 1) for a text of one column.

    A delimiter counts when at least 80% of the rows have the same number of fields, or at least
    half of them do, either in one unbroken run (a small table under a few title lines) or with
    the delimiter in at least 80% of the rows (ragged rows). Pasted cells
    (`tab_first`) are split at tabs whenever there are any; without tabs another delimiter needs
    three fields in a row, so that a pasted column of "1,234" or "Smith, John" stays one column.
    """
    rows = _sample_rows([line for line in sample if not line.startswith(_TOO_LONG)])
    found = []
    for delim in _DELIMITERS:
        fields = [_QUOTED.sub("", row).count(delim) + 1 for row in rows]
        counts = Counter(count for count in fields if count > 1)
        if not counts:
            continue
        usual, hits = max(counts.items(), key=lambda item: (item[1], item[0]))
        spots = [number for number, count in enumerate(fields) if count == usual]
        half = hits >= 0.5 * len(rows)
        one_run = half and hits >= 2 and spots[-1] - spots[0] + 1 == hits
        ragged = half and sum(count > 1 for count in fields) >= 0.8 * len(rows)
        fits = hits >= 0.8 * len(rows) or one_run or ragged
        if tab_first:
            fits = delim == "\t" or usual >= 3 and fits
        if fits:
            found.append((hits, usual, _RARITY[delim], delim))
    if tab_first and any(entry[3] == "\t" for entry in found):
        found = [entry for entry in found if entry[3] == "\t"]
    if not found:
        return _ONE_COLUMN, 1
    _, usual, _, delim = max(found)
    return delim, usual


def _write_records(lines: Iterator[str], delim: str, modal: int, out: Any) -> dict:
    """Write every row of a delimited text as `position, fields...` and report what was odd.

    A line without quotes, or with quotes that are in order, is copied as it stands. Any other line
    is read with Python's csv module: a quoted cell may run over several lines, `="00123"` is
    unwrapped, and a quote that would swallow whole rows is taken as an ordinary character.
    Returns {"width", "rejects", "repaired", "repairs", "multiline"}.
    """
    plain_blank = _NOTHING + delim
    quoted_blank = plain_blank + '"'
    escaped = re.escape(delim)
    field = f'(?:"[^"]*(?:""[^"]*)*"|[^"{escaped}]*)'
    in_order = re.compile(f"{field}(?:{escaped}{field})*").fullmatch
    write = out.write
    writer = csv.writer(out, delimiter=delim, lineterminator="\n")
    given_back: list[str] = []  # lines a stray quote had swallowed, to be read again (last one first)

    def source() -> Iterator[str]:
        while True:
            while given_back:
                yield given_back.pop()
            for line in lines:
                yield line
                if given_back:
                    break
            else:
                return

    feed = source()

    def full_row(line: str) -> bool:
        return modal in (line.count(delim) + 1, _QUOTED.sub("", line).count(delim) + 1)

    def look(line: str) -> str:
        """One letter per field of a line read without quoting: b(lank), n(umber or date), t(ext)."""
        fields = (field.strip(quoted_blank) for field in line.split(delim))
        return "".join("b" if not field else "n" if field.lstrip("$(+-")[:1].isdigit() else "t" for field in fields)

    def alike(one: str, other: str) -> bool:
        return len(one) == len(other) and sum(a == b or "b" in (a, b) for a, b in zip(one, other)) >= 0.8 * len(one)

    def by_hand(line: str) -> tuple[list[str], int, bool]:
        """(fields, further lines the row runs over, True when a stray quote was read as an ordinary character)."""
        taken, size = [line], len(line)
        spaced = f'{delim} "' in line  # 1, "Smith, John": the quote opens a cell although a space comes first

        def more() -> Iterator[str]:
            nonlocal size
            yield line + "\n"
            while len(taken) < _MAX_SPAN and size < _MAX_RECORD:
                following = next(feed, None)
                if following is None:
                    return
                taken.append(following)
                size += len(following)
                yield following + "\n"

        try:
            fields = next(csv.reader(more(), delimiter=delim, strict=True, skipinitialspace=spaced))
            sound = True
        except csv.Error:
            fields, sound = [], False
        if sound and len(taken) > 1 and modal > 1:  # a cell over several lines, or rows swallowed by a stray quote?
            rows = [one for one in taken if full_row(one)]
            if len(rows) == len(taken) or len(taken) >= 5 and len(rows) >= 0.8 * len(taken):
                if ordinary[1] > 1:  # they count like rows: do they also look like the last ordinary row?
                    usual = look(ordinary[0])
                    sound = sum(alike(look(one), usual) for one in rows) < 0.8 * len(taken)
                else:
                    sound = len(taken) < 5
        if sound:
            return fields, len(taken) - 1, False
        given_back.extend(reversed(taken[1:]))
        split = line.split(delim)  # read without quoting when that gives a full row
        lenient = next(csv.reader([line], delimiter=delim, skipinitialspace=spaced), [])
        return (split if len(split) == modal else lenient), 0, True

    position = extra = width = repairs = 0  # extra: lines that were the second, third, ... line of a row
    ordinary = ["", 0]  # the last row copied as it stood, and its position
    rejects: list[dict] = []
    repaired: list[dict] = []
    while True:
        for line in feed:
            position += 1
            if '"' not in line:
                if not line.strip(plain_blank):
                    continue
                count = line.count(delim) + 1
            elif '="' not in line and in_order(line):
                if not line.strip(quoted_blank):
                    continue
                count = line.count(delim) + 1
                if count > width:
                    count = _QUOTED.sub("", line).count(delim) + 1
            else:
                started = position + extra
                if line.startswith(_TOO_LONG):
                    size, _, text = line[len(_TOO_LONG) :].partition("\x00")
                    rejects.append({"line": started, "text": shorten(text + " ...", 200), "position": position, "why": "long", "size": int(size)})
                    continue
                fields, further, stray = by_hand(line)
                stray = stray and delim != _ONE_COLUMN  # in a text of one column the line simply stands as it is
                extra += further
                fields = [f[2:-1].replace('""', '"') if f.startswith('="') and f.endswith('"') and len(f) > 2 else f for f in fields]
                if stray:
                    repairs += 1
                    if len(repaired) < _LISTED:
                        repaired.append({"line": started, "text": shorten(line, 200)})
                if not "".join(fields).strip(_NOTHING):
                    continue
                if len(fields) > _MAX_COLUMNS:
                    rejects.append({"line": started, "text": shorten(line, 200), "position": position, "why": "wide", "size": len(fields)})
                    continue
                width = max(width, len(fields))
                writer.writerow([position, *fields])
                continue
            if count > width:
                if count > _MAX_COLUMNS:
                    rejects.append({"line": position + extra, "text": shorten(line, 200), "position": position, "why": "wide", "size": count})
                    continue
                width = count
            ordinary[0], ordinary[1] = line, position
            write(f"{position}{delim}{line}\n")
        if not given_back:
            break
        feed = source()  # lines given back after the file ran out
    return {"width": width, "rejects": rejects, "repaired": repaired, "repairs": repairs, "multiline": extra > 0}


def _spool() -> str:
    """An empty temporary file for the UTF-8 copy DuckDB reads; the caller removes it."""
    handle, name = tempfile.mkstemp(prefix="auger-", suffix=".csv")
    os.close(handle)
    return name


def _spool_text(lines: Callable[[], Iterator[str]], spool: str, tab_first: bool) -> dict:
    """Find the delimiter of a text and write its rows to the spool file."""
    delim, modal = _delimiter(list(itertools.islice(lines(), _SAMPLE_LINES)), tab_first)
    _LOST.bytes = 0  # counted again by the whole reading below
    with open(spool, "w", encoding="utf-8", errors="replace", newline="", buffering=1 << 20) as out:
        facts = _write_records(lines(), delim, modal, out)
    return {"delim": delim, "delimiter": None if delim == _ONE_COLUMN else delim, **facts, "lost": _LOST.bytes}


def _picked(encoding: str, head: bytes) -> str:
    """The Python codec for an encoding picked in the import settings (a label of code_pages.options()); a byte
    order mark of that encoding is not read as a character."""
    codec = code_pages.codec(encoding)
    if codec is None:
        raise UserError(f"{encoding} is not an encoding this app reads.", f"Pick one of: {listing(code_pages.options())}.")
    if codec == "utf-16-le" and head.startswith(codecs.BOM_UTF16_LE) or codec == "utf-16-be" and head.startswith(codecs.BOM_UTF16_BE):
        return "utf-16"
    return codec


def _spool_file(path: Path, spool: str, tab_first: bool, encoding: str | None = None) -> dict:
    """A text file through the encoding ladder into the spool file: a byte order mark, UTF-16 by its NUL bytes,
    UTF-8 when every byte reads so, else the code page that reads it best (app/code_pages.py; a file that is UTF-8
    but for a few bytes stays UTF-8). `encoding` (a label of code_pages.options()) reads it so instead."""
    with open(path, "rb") as handle:
        head = handle.read(4096)
    codec, label = _encoding(head)

    def read(codec: str, errors: str, compose: bool = False) -> dict:
        return _spool_text(lambda: _lines(_decoded(path, codec, errors, compose)), spool, tab_first)

    if encoding is not None:
        return {"encoding": encoding, **read(_picked(encoding, head), _LOSING, code_pages.combining(encoding))}
    if not codec.startswith("utf-8"):
        return {"encoding": label, **read(codec, _LOSING)}
    try:
        return {"encoding": label, **read(codec, "strict")}
    except UnicodeDecodeError:
        if codec == "utf-8-sig":  # marked as UTF-8 but not clean: keep what can be read
            return {"encoding": label, **read(codec, _LOSING)}
        label = code_pages.guess(code_pages.sample(path), utf8=True)
        return {"encoding": label, **read(code_pages.codec(label) or "utf-8", _LOSING, code_pages.combining(label))}


# ---------------------------------------------------------------- spreadsheets into the same copy


def _cell_text(value: Any) -> str:
    """One spreadsheet cell as text: 1200.0 -> 1200, dates as 2026-03-15, TRUE / FALSE, nothing as ''."""
    kind = type(value)
    if kind is str:
        return value.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    if kind is float:
        if value != value or value in (float("inf"), float("-inf")):
            return ""
        if value == 0:
            return "0"
        text = format(value, ".15g")  # the 15 digits a spreadsheet keeps: 0.30000000000000004 -> 0.3
        return format(Decimal(text), "f") if "e" in text else text
    if kind is bool:
        return "TRUE" if value else "FALSE"
    if kind is dt.datetime:
        moment = (value + dt.timedelta(microseconds=500_000)).replace(microsecond=0, tzinfo=None)
        return moment.date().isoformat() if moment.time() == dt.time(0) else moment.isoformat(sep=" ")
    if kind is dt.date:
        return value.isoformat()
    if kind is dt.time:
        return value.replace(microsecond=0).isoformat()
    if kind is dt.timedelta:
        seconds = round(value.total_seconds())
        sign, seconds = ("-" if seconds < 0 else ""), abs(seconds)
        return f"{sign}{seconds // 3600}:{seconds % 3600 // 60:02}:{seconds % 60:02}"
    return "" if value is None else str(value)


def _spool_sheet(sheet: Any, spool: str) -> dict:
    """Write the rows of one sheet to the spool file.

    {"width", "keep" (the columns with content, counted from 1), "left", "shift", "merges", "multiline"};
    width 0 = no cells.
    """
    if sheet.start is None or sheet.end is None:
        return {"width": 0}
    yielded, width, multiline = 0, 0, False
    blank: set[int] = set()  # columns in which no cell has had content so far
    kinds = declared.Cells()  # number, date and yes/no cells per column (agent infer, G08)
    with open(spool, "w", encoding="utf-8", errors="replace", newline="", buffering=1 << 20) as out:
        writer = csv.writer(out, lineterminator="\n")
        for yielded, row in enumerate(sheet.iter_rows(), start=1):
            if row.count("") == len(row):  # an empty row, told without looking at each cell in Python
                continue
            cells = [v if type(v) is str and "\r" not in v and "\x00" not in v else _cell_text(v) for v in row]
            text = "".join(cells)
            if text.strip(_NOTHING):
                if len(cells) > width:
                    blank.update(range(width, len(cells)))
                    width = len(cells)
                if blank:  # empty again after the first rows of an ordinary sheet
                    blank.difference_update([j for j in blank if j < len(cells) and cells[j].strip(_WHITE)])
                multiline = multiline or "\n" in text
                kinds.add(yielded, row)
                writer.writerow([yielded, *cells])
    if not width:
        return {"width": 0}
    try:
        ranges = sheet.merged_cell_ranges or []
    except Exception:  # not every file format knows merged cells
        ranges = []
    merges = [[top + 1, left + 1, bottom + 1, right + 1] for (top, left), (bottom, right) in ranges if top < _HEAD]
    return {
        "width": width,
        "keep": [j + 1 for j in range(width) if j not in blank],
        "left": sheet.start[1],  # columns before the first one that has cells: rows come without them
        "shift": sheet.end[0] + 1 - yielded,  # rows before the first one yielded (none: rows start at row 1)
        "merges": merges[:_MAX_COLUMNS],
        "multiline": multiline,
        "cells": kinds,
    }


# ---------------------------------------------------------------- the copy into a raw table


def _c(number: int) -> str:
    """The quoted name of the n-th column of a raw table."""
    return qi(f"c{number}")


def _fill_table(
    cur: Any, spool: str, delim: str, width: int, table: str, shift: int, multiline: bool, keep: list[int] | None
) -> list[dict]:
    """Create the raw table from a spool file. Returns the rows DuckDB could not read, as {"line", "text", "position"}.

    `keep` names the columns of the file to load (None = all of them); they become c1..cN.
    `multiline` says that some cell holds a line break: DuckDB cannot read those on several threads
    while it pads short rows, so such a file is read on one.
    """
    numbers = list(range(1, width + 1))
    columns = ", ".join(f"{lit(name)}: 'VARCHAR'" for name in ["r", *(f"c{number}" for number in numbers)])
    cells = ", ".join(f"{_c(old)} AS {_c(new)}" for new, old in enumerate(numbers if keep is None else keep, start=1))
    for name in _REJECT_TABLES:
        cur.execute(f"DROP TABLE IF EXISTS {qi(name)}")
    try:
        cur.execute(
            f"CREATE OR REPLACE TABLE {table} AS SELECT {cells}, CAST({qi('r')} AS BIGINT) + {int(shift)} AS {qi(RID)} "
            f"FROM read_csv({lit(spool)}, delim={lit(delim)}, columns={{{columns}}}, parallel={lit(not multiline)}, {_READ_OPTIONS})"
        )
        lost = cur.execute(f"SELECT DISTINCT csv_line FROM {qi(_REJECT_TABLES[0])}").fetchall()
    finally:
        for name in _REJECT_TABLES:
            cur.execute(f"DROP TABLE IF EXISTS {qi(name)}")
    rejects = []
    for (text,) in lost:
        number, _, rest = (text or "").partition(delim)
        position = int(number) + shift if number.isdigit() else 0
        rejects.append({"line": position, "text": shorten(rest, 200), "position": position})
    return rejects


def _drop_blank_columns(cur: Any, table: str, width: int) -> list[int]:
    """Remove the columns without any content and renumber the rest c1..cN. Returns the old numbers of those kept."""
    every = list(range(1, width + 1))
    first = cur.execute(f"SELECT * EXCLUDE ({qi(RID)}) FROM {table} LIMIT 500").fetchall()  # most columns show content at once
    kept = {number for number, cells in zip(every, zip(*first)) if any(cell is not None and cell.strip(_WHITE) for cell in cells)}
    unsure = [number for number in every if number not in kept]
    if unsure:
        counts = ", ".join(f"count(nullif(trim({_c(number)}, {lit(_WHITE)}), ''))" for number in unsure)
        kept.update(number for number, count in zip(unsure, cur.execute(f"SELECT {counts} FROM {table}").fetchone()) if count)
    order = sorted(kept)
    moved = [(old, new) for new, old in enumerate(order, start=1) if new != old]
    if width - len(order) + len(moved) > 30:  # many changes: write the table once more instead
        cells = ", ".join(f"{_c(old)} AS {_c(new)}" for new, old in enumerate(order, start=1))
        # no ORDER BY: the rows keep their order (preserve_insertion_order), and sorting rows of many columns
        # holds a great deal of memory
        cur.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT {cells}, {qi(RID)} FROM {table}")
        return order
    for number in every:
        if number not in kept:
            cur.execute(f"ALTER TABLE {table} DROP COLUMN {_c(number)}")
    for old, new in moved:
        cur.execute(f"ALTER TABLE {table} RENAME COLUMN {_c(old)} TO {_c(new)}")
    return order


def _keep_notes(cur: Any, table: str, positions: list[int], merges: list[list[int]]) -> None:
    """Store on the table what only its file knew: where its columns stood and which header cells were merged."""
    if positions != list(range(1, len(positions) + 1)) or merges:
        note = json.dumps({"by": _NOTE_MARK, "cols": positions, "merges": merges}, separators=(",", ":"))
        cur.execute(f"COMMENT ON TABLE {table} IS {lit(note)}")


def _notes(cur: Any, table: str, width: int) -> tuple[list[int], list[list[int]]]:
    """(the original position of every column, merged ranges as [top, left, bottom, right]) of a raw table."""
    plain = list(range(1, width + 1))
    parts = [a.replace('""', '"') if b == "" else b for a, b in _NAME_PART.findall(table)]
    if not parts:
        return plain, []
    sql, values = "SELECT comment FROM duckdb_tables() WHERE lower(table_name) = lower(?)", [parts[-1]]
    if len(parts) > 1:
        sql, values = sql + " AND lower(schema_name) = lower(?)", values + [parts[-2]]
    found = cur.execute(sql + " AND comment IS NOT NULL LIMIT 2", values).fetchall()
    try:
        note = json.loads(found[0][0]) if len(found) == 1 else {}
    except ValueError:
        note = {}
    if not isinstance(note, dict) or note.get("by") not in _NOTE_MARKS:
        return plain, []
    cols, merges = note.get("cols"), note.get("merges")
    whole = lambda items: isinstance(items, list) and all(type(item) is int and item > 0 for item in items)  # noqa: E731
    if not (whole(cols) and len(cols) == width and cols == sorted(set(cols))):
        cols = plain
    if not (isinstance(merges, list) and all(whole(item) and len(item) == 4 for item in merges)):
        merges = []
    return cols, merges


# ---------------------------------------------------------------- reading the layout


def _and(items: list[str]) -> str:
    """ "a", "a and b", "a, b and c"; a long list is cut with "and N more"."""
    if len(items) < 2 or len(items) > 4:
        return listing(items)
    return f"{', '.join(items[:-1])} and {items[-1]}"


def _letters(position: int) -> str:
    """The spreadsheet name of a column: 1 -> A, 27 -> AA."""
    text = ""
    while position > 0:
        position, rest = divmod(position - 1, 26)
        text = chr(65 + rest) + text
    return text


def _kind(text: str | None) -> str:
    """ "blank", "number", "date", "text", or "word" for a cell that says "nothing here" (N/A, -, ---, ...)."""
    if text is None:
        return "blank"
    if len(text) > _LONG:
        return "text"
    if typeparse.is_blank_word(text) or not any(character.isalnum() for character in text):
        return "word"
    return typeparse.kind_of(text)


def _is_unit(text: str) -> bool:
    """True for a cell that only names a unit: kg, (kg), USD, $/kg, per day, Stk., €/Stück, pro Tag. Unit words
    of every language of app/locale_words.py, currency signs (Unicode Sc) and ISO 4217 codes count."""
    words = lw.table()
    core = lw.norm(text.strip("()[] "))
    for lead in ("per ", "in ", "pro ", "je ", "par ", "por ", "per ", "w ", "à "):
        core = core[len(lead):] if core.startswith(lead) else core
    parts = [part for part in re.split(r"[/ ]", core) if part]
    return 0 < len(parts) <= 2 and all(
        part in words.units or part.upper() in words.currency_codes or (len(part) == 1 and part in typeparse.SIGNS) or part == "$"
        for part in parts
    )


class _Grid:
    """Some rows of a raw table, limited to the columns in play, with what each cell looks like."""

    def __init__(self, rows: list[tuple], use: list[int] | None) -> None:
        use = list(range(len(rows[0]) - 1 if rows else 0)) if use is None else use
        self.use = use
        self.rids = [row[0] for row in rows]
        self.cells = [[self._tidy(row[j + 1]) for j in use] for row in rows]
        self.filled = [sum(cell is not None for cell in row) for row in self.cells]
        self._kinds: dict[int, list[str]] = {}
        self._sums: list[tuple[list[int], list[int], list[int]]] | None = None

    @staticmethod
    def _tidy(cell: str | None) -> str | None:
        text = cell.strip(_WHITE) if cell is not None else ""
        return text or None

    def __len__(self) -> int:
        return len(self.rids)

    def kinds(self, i: int) -> list[str]:
        if i not in self._kinds:
            self._kinds[i] = [_kind(cell) for cell in self.cells[i]]
        return self._kinds[i]

    def usual_width(self) -> int:
        """W: the number of filled cells most of the first rows have (the larger one on a tie)."""
        counts = Counter(count for count in self.filled[:_SAMPLE_LINES] if count)
        return max(counts, key=lambda count: (counts[count], count)) if counts else 1

    def below(self, i: int) -> tuple[list[bool], list[bool]]:
        """Per column, from the rows under row i: (at least 80% of the cells are numbers or dates, most of those are dates)."""
        if self._sums is None:  # running totals per column: (numbers and dates, dates, cells that say something)
            width = len(self.cells[0]) if self.cells else 0
            typed, dated, seen = [0] * width, [0] * width, [0] * width
            self._sums = [(typed, dated, seen)]
            for row in range(min(len(self), _CANDIDATES + _AHEAD + 1)):
                kinds = self.kinds(row)
                typed = [total + (kind in ("number", "date")) for total, kind in zip(typed, kinds)]
                dated = [total + (kind == "date") for total, kind in zip(dated, kinds)]
                seen = [total + (kind not in ("blank", "word")) for total, kind in zip(seen, kinds)]
                self._sums.append((typed, dated, seen))
        start, end = min(i + 1, len(self._sums) - 1), min(i + 1 + _AHEAD, len(self._sums) - 1)
        (typed_a, dated_a, seen_a), (typed_b, dated_b, seen_b) = self._sums[start], self._sums[end]
        typed = [sb - sa > 0 and tb - ta >= 0.8 * (sb - sa) for ta, sa, tb, sb in zip(typed_a, seen_a, typed_b, seen_b)]
        dated = [2 * (db - da) > tb - ta for da, ta, db, tb in zip(dated_a, typed_a, dated_b, typed_b)]
        return typed, dated

    def evidence(self, i: int) -> tuple[int, int, int]:
        """(names over number columns, numbers over number columns, how many of the names are not text) for row i.

        Not every name is text: 2021, 2022, 2023 across a row are column names, and so are dates
        across columns of plain numbers (one column per week).
        """
        kinds, (typed, dated) = self.kinds(i), self.below(i)
        names = sum(1 for j, kind in enumerate(kinds) if typed[j] and kind == "text")
        weeks = [j for j, kind in enumerate(kinds) if typed[j] and kind == "date" and not dated[j]]
        weeks = weeks if len(weeks) >= 2 else []
        values = [self.cells[i][j] for j, kind in enumerate(kinds) if typed[j] and kind in ("number", "date") and j not in weeks]
        if len(values) >= 2 and all(len(v) == 4 and v.isdigit() and 1900 <= int(v) <= 2100 for v in values):
            steps = [int(b) - int(a) for a, b in zip(values, values[1:])]
            if all(step > 0 for step in steps) or all(step < 0 for step in steps):
                return names + len(weeks) + len(values), 0, len(weeks) + len(values)
        return names + len(weeks), len(values), len(weeks)

    def score(self, i: int, usual: int) -> tuple[float, bool]:
        """(the header score of the design document, True when the row reads like the data under it)."""
        filled = self.filled[i]
        if not filled:
            return 0.0, False
        cells = [cell for cell in self.cells[i] if cell is not None]
        if all(len(cell) > _LONG or cell[-1] in ".!?" and cell.count(" ") >= 3 for cell in cells):
            return 0.0, False  # nothing but sentences: notes, not column names
        names, numbers, years = self.evidence(i)
        kinds = self.kinds(i)
        texts = kinds.count("text") + years
        if not texts or i == len(self) - 1 and texts < filled - kinds.count("word"):
            return 0.0, numbers > 0  # no name in it, or numbers with nothing under them: data
        distinct = len({cell.casefold() for cell in cells}) == filled
        long = any(len(cell) > _LONG for cell in cells)
        score = 3 * (filled >= 0.7 * usual) + 2 * texts / filled + distinct + 2 * names / filled - 2 * long
        return score, numbers > 0 and numbers >= names

    def is_names(self, i: int) -> bool:
        """True for a row of short texts only."""
        return self.filled[i] > 0 and all(
            kind == "text" and len(cell) <= _LONG for kind, cell in zip(self.kinds(i), self.cells[i]) if cell is not None
        )

    def has_gap(self, i: int) -> bool:
        """True when a blank cell sits between two filled ones."""
        spots = [j for j, cell in enumerate(self.cells[i]) if cell is not None]
        return bool(spots) and spots[-1] - spots[0] + 1 > len(spots)

    def is_units(self, i: int, usual: int) -> bool:
        """True for a row that only names units (at least 60% of its cells)."""
        cells = [cell for cell in self.cells[i] if cell is not None]
        enough = len(cells) >= 2 or usual == 1
        return bool(cells) and enough and sum(_is_unit(cell) for cell in cells) >= 0.6 * len(cells)

    def text(self, i: int) -> str:
        return " ".join(cell for cell in self.cells[i] if cell is not None)


def rows_by_rid(cur: Any, table: str, cells: str, where: str = "TRUE", newest_first: bool = False, limit: int = 60) -> list[tuple]:
    """The first (or last) `limit` rows of a raw table that pass `where`, as (__rid, cells...) in the
    order of __rid. Only the row ids are sorted; the rows are then read by their range of ids, so
    that a sheet of 2,000 columns is not sorted whole (DuckDB books memory per column to sort)."""
    rid = qi(RID)
    order = "DESC" if newest_first else "ASC"
    low, high = cur.execute(
        f"SELECT min(r), max(r) FROM (SELECT {rid} AS r FROM {table} WHERE {where} ORDER BY {rid} {order} LIMIT {max(int(limit), 0)})"
    ).fetchone()
    if low is None:
        return []
    rows = cur.execute(f"SELECT {rid}, {cells} FROM {table} WHERE ({where}) AND {rid} BETWEEN {low} AND {high}").fetchall()
    return sorted(rows, key=lambda row: row[0])


def _goes_on(cur: Any, table: str, cells: str, above: int, here: int) -> bool:
    """True when row `here`, under a gap of blank rows, reads like more of the table that ends at row `above`."""
    rid = qi(RID)
    upper = _Grid(rows_by_rid(cur, table, cells, f"{rid} <= {above}", True, 8)[::-1], None)
    lower = _Grid(cur.execute(f"SELECT {rid}, {cells} FROM {table} WHERE {rid} = {here}").fetchall(), None)
    usual = sorted(upper.filled)[len(upper) // 2]
    if lower.filled[0] < 0.5 * usual or lower.filled[0] == 1 and usual >= 2:  # a lone cell under a gap: the title of what follows
        return False
    clash = 0
    for j, kind in enumerate(lower.kinds(0)):
        seen = [kinds[j] for kinds in map(upper.kinds, range(len(upper))) if kinds[j] not in ("blank", "word")]
        typed = sum(one in ("number", "date") for one in seen)
        if len(seen) >= 2 and typed >= 0.7 * len(seen) and kind == "text":
            return False  # a name over a column of numbers: a new header
        clash += bool(seen) and not typed and kind in ("number", "date")
    return clash * 2 <= lower.filled[0]


def _blocks(cur: Any, table: str, cells: str, total: int, top: int, bottom: int, warnings: list[str] | None = None) -> list[tuple[int, int, int]]:
    """(first row, last row, rows) of each block of a sheet.

    Two or more blank rows end a block, unless the rows under them read like the same table going on.
    A sheet with AUGER_SHEET_BLOCKS gaps or more is one block, and `warnings` says so.
    """
    rid = qi(RID)
    if bottom - top + 1 - total < 2:
        return [(top, bottom, total)]
    cuts = cur.execute(
        f"SELECT rid_above, rid_here FROM (SELECT {rid} AS rid_here, lag({rid}) OVER (ORDER BY {rid}) AS rid_above FROM {table}) "
        f"WHERE rid_here - rid_above >= 3 ORDER BY rid_here LIMIT {_MAX_BLOCKS}"
    ).fetchall()
    if len(cuts) == _MAX_BLOCKS:
        if warnings is not None:
            warnings.append(f"{_MAX_BLOCKS:,}+ gaps of blank rows: read as one block (AUGER_SHEET_BLOCKS).")
        return [(top, bottom, total)]
    cuts = [(above, here) for above, here in cuts if not _goes_on(cur, table, cells, above, here)]
    if not cuts:
        return [(top, bottom, total)]
    starts = [top, *(here for _, here in cuts)]
    ends = [*(above for above, _ in cuts), bottom]
    counts = ", ".join(f"count(*) FILTER (WHERE {rid} BETWEEN {a} AND {b})" for a, b in zip(starts, ends))
    return list(zip(starts, ends, cur.execute(f"SELECT {counts} FROM {table}").fetchone()))


def _columns_in_play(rows: list[tuple], positions: list[int], warnings: list[str], parts: list[list[int]] | None = None) -> list[int]:
    """The columns (0-based) of the table proper. A blank column in the original with a block of
    different height beside it means two tables side by side: the larger one is this table; each other
    block of two columns or more and two rows or more (names and a row) is put in `parts` (read as a table of its own),
    and the warning says so; a smaller one is left out."""
    groups: list[list[int]] = [[0]]
    for j in range(1, len(positions)):
        if positions[j] == positions[j - 1] + 1:
            groups[-1].append(j)
        else:
            groups.append([j])
    if len(groups) == 1:
        return groups[0]
    blank = lambda cell: cell is None or not cell.strip(_WHITE)  # noqa: E731
    marks = [{row[0] for row in rows if any(not blank(row[j + 1]) for j in group)} for group in groups]
    sizes = [sum(not blank(row[j + 1]) for row in rows for j in group) for group in groups]
    main = sizes.index(max(sizes))
    use, apart = [], []
    for number, group in enumerate(groups):
        both, either = len(marks[number] & marks[main]), len(marks[number] | marks[main])
        if number == main or either and both >= 0.9 * either:
            use.extend(group)
        else:
            apart.append(group)
    if apart:
        span = lambda group: (  # noqa: E731
            f"column {_letters(positions[group[0]])}"
            if len(group) == 1
            else f"columns {_letters(positions[group[0]])} to {_letters(positions[group[-1]])}"
        )
        kept = [j for j in range(len(positions)) if j in use]
        tables = [group for group in apart if parts is not None and len(group) >= 2 and len(marks[groups.index(group)]) >= 2]
        left = [group for group in apart if group not in tables]
        said = f"Blocks side by side: this table is {span(kept)}"
        if tables:
            said += f"; {'table' if len(tables) == 1 else 'tables'} of {'its' if len(tables) == 1 else 'their'} own: {_and([span(group) for group in tables])}"
            parts.extend(tables)  # type: ignore[union-attr]
        if left:
            said += f"; left out: {_and([span(group) for group in left])}"
        warnings.append(said + ".")
    return sorted(use)


def _find_header(grid: _Grid, usual: int) -> tuple[int | None, int]:
    """(the header row, or None; the first data row when there is no header) among the first rows of a grid.

    The header is the first row with the top score (at least 4). Two things end the search: a row
    that reads like the data under it, and the end of the header block - once a full row of names
    is found, only the next two rows can still be the header, and only while they hold names too
    and stand over columns of numbers (in a table of text only, the first row of names stays).
    """
    best, best_score, full, stop = None, 0.0, None, None
    for i in range(min(len(grid), _CANDIDATES)):
        score, like_data = grid.score(i, usual)
        if like_data and grid.filled[i] >= 0.5 * usual:
            stop = i
            break
        if full is not None and not (i - full <= 2 and grid.is_names(i) and grid.rids[i] - grid.rids[i - 1] == 1):
            break
        if score >= 4:
            better = best is None or score > best_score + 1e-9
            if better and (full is None or grid.evidence(i)[0] > 0):  # under a full row of names, only names over numbers
                best, best_score = i, score
            if full is None and grid.filled[i] >= 0.7 * usual:
                full = i
    if best is not None:
        above = best - 1  # a row of units scores like a header: the names are the row above it
        if above >= 0 and grid.is_units(best, usual) and grid.rids[best] - grid.rids[above] == 1:
            if grid.is_names(above) and grid.filled[above] >= grid.filled[best]:
                best = above
        return best, best
    if stop is None:  # no header and no number column: the data starts at the first full row
        stop = next((i for i in range(len(grid)) if grid.filled[i] >= 0.7 * usual), 0)
    return None, stop


def _header_parts(grid: _Grid, head: int, usual: int, merges: list[list[int]]) -> tuple[int | None, int | None, int | None]:
    """(a second header row above, one below, a row of units) around the header row; None where there is none."""
    joined = lambda i, j: grid.rids[j] - grid.rids[i] == 1  # noqa: E731
    wide = lambda i: [m for m in merges if m[0] <= grid.rids[i] <= m[2] and m[3] > m[1]]  # noqa: E731
    above = below = units = None
    i = head - 1
    if i >= 0 and joined(i, head) and grid.is_names(i):
        several = grid.filled[i] >= 2 and (grid.has_gap(i) or bool(wide(i)) or grid.filled[i] >= 0.5 * usual)
        group = grid.filled[i] == 1 and any(2 <= m[3] - m[1] + 1 <= len(grid.cells[i]) / 2 for m in wide(i))
        if several or group:
            above = i
    last = head
    i = head + 1
    if above is None and i < len(grid) and joined(head, i) and grid.is_names(i) and not grid.is_units(i, usual):
        names, numbers, _ = grid.evidence(i)
        if names and not numbers:
            below = last = i
    i = last + 1
    if i < len(grid) and joined(last, i) and grid.is_units(i, usual):
        units = i
    return above, below, units


def _names(grid: _Grid, rows: list[int | None], units: int | None, positions: list[int], merges: list[list[int]]) -> list[str]:
    """Column names from one or two header rows (upper first) and a units row: "Upper - Lower (kg)"."""
    rows = [row for row in rows if row is not None]
    spot = {position: j for j, position in enumerate(positions)}
    line = {rid: i for i, rid in enumerate(grid.rids)}

    def across(i: int) -> list[str | None]:
        """Row i with every merged header cell repeated over the columns it spans."""
        cells = list(grid.cells[i])
        for top, left, bottom, right in merges:
            if top <= grid.rids[i] <= bottom and top in line and left in spot:
                value = grid.cells[line[top]][spot[left]]
                for position in range(left, right + 1):
                    if position in spot and cells[spot[position]] is None:
                        cells[spot[position]] = value
        return cells

    layers = [across(i) for i in rows]
    if len(layers) == 2 and not any(m[0] <= grid.rids[rows[0]] <= m[2] for m in merges):
        upper, lower, carried = layers[0], layers[1], None  # no merge known (a text file): a label runs on over the gap
        for j, cell in enumerate(upper):
            if cell is not None:
                carried = cell
            elif lower[j] is not None:
                upper[j] = carried
    names: list[str] = []
    seen: set[str] = set()  # the names so far, ignoring case: unique_name is asked only on a clash (2,000 columns)
    for j, position in enumerate(positions):
        parts: list[str] = []
        for layer in layers:
            if layer[j] is not None and layer[j].casefold() not in [part.casefold() for part in parts]:
                parts.append(layer[j])
        text = " - ".join(parts)
        unit = grid.cells[units][j] if units is not None else None
        if unit is not None:
            unit = unit.strip("()[] ")
            text = f"{text} ({unit})" if text else f"Column {_letters(position)} ({unit})"
        name = tidy_name(text, f"Column {_letters(position)}")
        name = unique_name(name, names) if name.casefold() in seen else name
        names.append(name)
        seen.add(name.casefold())
    return names


def _total_label(text: str) -> bool:
    """True for a cell that names a totals row in any language of app/locale_words.py: Total, Grand total,
    Summe, Gesamt, Total général, Suma, Razem, Toplam, Yhteensä ... (at its start, as a whole word)."""
    words = lw.table().totals
    if _TOTAL_RE[0] is not words:
        _TOTAL_RE[:] = [words, re.compile("^(?:" + "|".join(re.escape(word) for word in words) + r")(?!\w)")]
    return bool(_TOTAL_RE[1].search(lw.norm(text).strip()))


_TOTAL_RE: list = [None, None]  # (the words, their pattern), built on first use and again when the words change
_SUMS_EXACT = 0.005  # a row found by its sums alone: off by at most this (half a cent: totals written with two decimals)


def _totals(cur: Any, table: str, grid: _Grid, tail: _Grid, at: int, first_row: int, names: list[str]) -> tuple[bool, list[str], list[str]]:
    """Is row `at` of the tail a totals row? Either its label says so in a language of app/locale_words.py (or
    its text cells are blank) and its numbers are the sums of the rows above it, within 0.5%, in at least half
    of the number columns; or, whatever its label, its numbers are those sums exactly (to half a cent) in every
    number column it fills, two of them at least where the table has two, under three rows or more, with at
    most one text cell filled. Returns (yes, the columns whose sums agree, a sentence for each that does not)."""
    start = next((i for i, rid in enumerate(grid.rids) if rid >= first_row), len(grid))
    rows = [i for i in range(start, min(len(grid), start + _SAMPLE_LINES)) if grid.rids[i] != tail.rids[at]]
    known: dict[int, bool] = {}

    def numbers(j: int) -> bool:
        """True for a column of numbers (at least 80% of what its cells in the first rows say)."""
        if j not in known:
            said = [kind for kind in (_kind(grid.cells[i][j]) for i in rows) if kind not in ("blank", "word")]
            known[j] = bool(said) and said.count("number") >= 0.8 * len(said)
        return known[j]

    kinds, cells = tail.kinds(at), tail.cells[at]
    labelled = any(kind == "text" and _total_label(cell) for kind, cell in zip(kinds, cells) if cell is not None)
    texts = [j for j, cell in enumerate(cells) if cell is not None and not numbers(j)]
    if tail.rids[at] <= first_row:
        return False, [], []
    every_number = [j for j in range(len(names)) if numbers(j)]
    numeric = every_number[: int(limits.TOTALS_COLUMNS)]
    check = [j for j in numeric if kinds[j] == "number"]
    by_sums = not labelled and (texts or len(numeric) == len(names))  # no label to go by: the sums alone decide
    if not check or by_sums and (len(texts) > 1 or len(check) < min(2, len(numeric))):
        return False, [], []
    rid, row = qi(RID), tail.rids[at]
    # agent memory: CASE inside the aggregate, not FILTER (...): DuckDB gives each FILTER a chunk of every input of the
    # query, so 40 columns read two ways held 795 MB for one 300-row table; the same numbers in a few MB
    parts = [f"count(CASE WHEN {rid} < {row} THEN 1 END)"]
    for j in check:  # each column read with a decimal point and with a decimal comma: the reading that takes more cells counts
        column = _c(grid.use[j] + 1)
        for comma in (False, True):
            careful = typeparse.parse_sql(column, {"to": "decimal", "clean": True, "decimal_comma": comma})
            value = careful if comma else (
                f"CASE WHEN regexp_full_match({column}, {lit(_PLAIN_NUMBER)}) THEN TRY_CAST({column} AS DOUBLE) ELSE {careful} END"
            )
            parts.append(
                f"sum(CASE WHEN {rid} < {row} THEN {value} END), max(CASE WHEN {rid} = {row} THEN {value} END), count({value})"
            )
    found = cur.execute(f"SELECT {', '.join(parts)} FROM {table} WHERE {rid} BETWEEN {first_row} AND {row}").fetchone()
    above_rows, sums = found[0], []
    for at in range(1, len(found), 6):
        point, comma = found[at : at + 3], found[at + 3 : at + 6]
        sums += list(comma[:2] if comma[2] > point[2] else point[:2])
    agree, differ = [], []
    number = lambda value: f"{value:,.0f}" if value == int(value) else f"{value:,.2f}"  # noqa: E731
    for j, above, own in zip(check, sums[0::2], sums[1::2]):
        if above is None or own is None or above == 0 and own == 0:
            continue
        close = _SUMS_EXACT + 1e-9 * abs(above) if by_sums else 0.005 * abs(above)
        if abs(own - above) <= close:
            agree.append(names[j])
        else:
            differ.append(f"{names[j]}: sum {number(above)}, totals row {number(own)}.")
    if len(every_number) > len(numeric) and agree:
        differ.append(f"Sums checked in {len(numeric):,} of {len(every_number):,} number columns (AUGER_TOTALS_COLUMNS).")
    if by_sums:
        return above_rows >= 3 and len(agree) == len(check) >= min(2, len(numeric)), agree, differ
    return len(agree) > 0 and len(agree) * 2 >= len(numeric), agree, differ


def _plain_layout(names: list[str], first_row: int, rows: int, warnings: list[str]) -> dict:
    """The layout that is always possible: no header, every row is data."""
    counts = {"title": 0, "header": 0, "data": rows, "totals": 0, "footnote": 0, "other": 0, "repeated": 0}
    guess = {"header_row": None, "first_row": first_row, "last_row": None, "columns": names}
    found = {"guess": guess, "titles": [], "footnotes": [], "totals_rid": None, "warnings": warnings, "counts": counts}
    return {**found, "agree": [], "differ": [], "header_in_doubt": False}


def _read_layout(cur: Any, table: str) -> dict:
    """The layout of a raw table. If working it out fails, the table is still usable: every row is taken as data."""
    try:
        return _layout(cur, table)
    except Exception:
        width = len(cur.execute(f"DESCRIBE {table}").fetchall()) - 1
        rows, top = cur.execute(f"SELECT count(*), min({qi(RID)}) FROM {table}").fetchone()
        warning = "The layout of this table could not be worked out, so every row is taken as data. Set the header row yourself."
        return _plain_layout([f"Column {_letters(number)}" for number in range(1, width + 1)], top or 1, rows, [warning])


def _layout(cur: Any, table: str, part: dict | None = None) -> dict:
    """Everything read off a raw table: the guess, title and footnote lines, the totals row, row counts.

    Without `part`: the largest block of the sheet, and in "parts" the other blocks that are tables of
    their own ({"rows": (first, last), "cols": [column indices] | None}). With `part`: that block."""
    rid = qi(RID)
    columns = [row[0] for row in cur.execute(f"DESCRIBE {table}").fetchall() if row[0] != RID]
    width = len(columns)
    positions, merges = _notes(cur, table, width)
    total, top, bottom = cur.execute(f"SELECT count(*), min({rid}), max({rid}) FROM {table}").fetchone()
    warnings: list[str] = []
    result = _plain_layout([f"Column {_letters(position)}" for position in positions], 1, 0, warnings)
    guess, counts = result["guess"], result["counts"]
    if not total:
        return result

    cells = ", ".join(qi(name) for name in columns)

    def fetch(where: str, newest_first: bool, limit: int) -> list[tuple]:
        return rows_by_rid(cur, table, cells, where, newest_first, limit)

    # the block of rows to load, and what stands above and under it
    result["parts"] = parts = []
    if part is not None:
        first, last = part["rows"]
        size = cur.execute(f"SELECT count(*) FROM {table} WHERE {rid} BETWEEN {first} AND {last}").fetchone()[0]
        blocks = [(first, last, size)]
        top, bottom = first, last
    else:
        blocks = _blocks(cur, table, cells, total, top, bottom, warnings)
        first, last, size = max(blocks, key=lambda block: block[2])
    around = (fetch(f"{rid} < {first}", True, _HEAD) if first > top else []) + (
        fetch(f"{rid} > {last}", False, _HEAD) if last < bottom else []
    )
    every = list(range(width))
    outside = _Grid(around, every)
    titles: list[str] = []
    footnotes: list[str] = []
    apart = []
    for block in blocks:
        if block[0] == first:
            continue
        inside = [i for i, row in enumerate(outside.rids) if block[0] <= row <= block[1]]
        if block[2] >= 3 and (not inside or sum(outside.filled[i] >= 2 for i in inside) >= 3):  # rows of two cells or more
            apart.append(block)
            parts.append({"rows": (block[0], block[1]), "cols": None})
            counts["other"] += block[2]
        elif block[0] < first:
            titles.extend(outside.text(i) for i in inside)
            counts["title"] += block[2]
        else:
            footnotes.extend(outside.text(i) for i in inside)
            counts["footnote"] += block[2]
    if apart:
        spans = [f"rows {a:,} to {b:,}" for a, b, _ in apart]
        warnings.append(f"{len(apart) + 1} blocks of rows: this table is rows {first:,} to {last:,}; {'table' if len(spans) == 1 else 'tables'} of {'its' if len(spans) == 1 else 'their'} own: {_and(spans)}.")
    head = fetch(f"{rid} BETWEEN {first} AND {last}", False, _HEAD)
    foot = head[-_TAIL:] if size <= _HEAD else fetch(f"{rid} BETWEEN {first} AND {last}", True, _TAIL)
    if part is not None and part.get("cols") is not None:
        use = list(part["cols"])
    else:
        sides: list[list[int]] = []
        use = _columns_in_play(head + foot if size > _HEAD else head, positions, warnings, sides)
        parts.extend({"rows": (first, last), "cols": group} for group in sides)
    grid, tail = _Grid(head, use), _Grid(foot, use)
    usual = grid.usual_width()
    in_play = [positions[j] for j in use]

    # header rows, names, title lines
    header, data_from = _find_header(grid, usual)
    if header is None:
        names = [f"Column {_letters(position)}" for position in in_play]
        header_rows: list[int] = []
        result["header_rows_looked_at"] = min(len(grid), _CANDIDATES)  # the notes name AUGER_HEADER_ROWS
        first_row = grid.rids[data_from]
        title_end = data_from
    else:
        above, below, units = _header_parts(grid, header, usual, merges)
        names = _names(grid, [above, header, below], units, in_play, merges)
        header_rows = [i for i in (above, header, below, units) if i is not None]
        first_row = grid.rids[max(header_rows)] + 1
        title_end = min(header_rows)
        guess["header_row"] = grid.rids[header]
        odd = [cell for cell, kind in zip(grid.cells[header], grid.kinds(header)) if kind in ("number", "date")]
        if 2 * len(odd) >= grid.filled[header]:
            result["header_in_doubt"] = True
            warnings.append(f"Header row {grid.rids[header]:,} holds numbers or dates: {listing(odd)}.")
    whole = _Grid(head[:title_end], every)
    titles.extend(whole.text(i) for i in range(title_end))
    counts["header"] = len(header_rows)

    # footnotes: sparse lines of text under the last full row
    end, floor = len(tail), 0 if size <= _TAIL else 1
    while end > floor and tail.rids[end - 1] >= first_row:
        i = end - 1
        sparse = 0 < tail.filled[i] < 0.5 * usual
        if not (sparse and (tail.filled[i] == 1 or all(kind in ("text", "word", "blank") for kind in tail.kinds(i)))):
            break
        end = i
    if end == 0 or tail.rids[end - 1] < first_row:
        end = len(tail)  # nothing but sparse lines under the header: they are the data, not footnotes
    notes = _Grid(foot[end:], every)
    footnotes[0:0] = [notes.text(i) for i in range(len(notes))]
    data_end = tail.rids[end - 1] if end > 0 and tail.rids[end - 1] >= first_row else first_row - 1
    before, data = cur.execute(
        f"SELECT count(*) FILTER (WHERE {rid} BETWEEN {first} AND {first_row - 1}), "
        f"count(*) FILTER (WHERE {rid} BETWEEN {first_row} AND {data_end}) FROM {table}"
    ).fetchone()
    counts["title"] += before - len(header_rows)
    counts["footnote"] += size - before - data
    counts["data"] = data

    # a totals row at the bottom
    if data >= 2 and end > 0:
        try:
            found, agree, differ = _totals(cur, table, grid, tail, end - 1, first_row, names)
        except Exception:  # an odd column must not cost the whole reading
            found = False
        if found:
            result.update(totals_rid=data_end, agree=agree, differ=differ)
            counts["totals"], counts["data"] = 1, data - 1

    guess["first_row"] = first_row
    guess["last_row"] = max(data_end, first_row) if data_end < bottom else None  # never before the first row
    named = dict(zip(use, names))
    guess["columns"] = [named.get(j) for j in range(width)]
    result["titles"], result["footnotes"] = titles, footnotes

    # rows that repeat the header between the data rows (agent readers, G02): counted here, removed by app/ingest.py
    if guess["header_row"] is not None and counts["data"] >= 2:
        repeats = header_repeats.find(cur, table, guess["header_row"], first_row, data_end, guess["columns"])
        most = int(limits.HEADER_REPEATS_MAX)
        repeats = repeats[:most]  # more stay data: app/ingest.py says so in its note
        counts["repeated"] = len(repeats)
        counts["data"] -= len(repeats)
    return result


# ---------------------------------------------------------------- results


def _sentence(receipt: dict, layout: dict | None) -> str:
    """The receipt in words: what the rows of the file are, and whatever else the user should know."""
    lost = receipt["rejected_rows"]
    if layout is None:
        if not lost:
            return "No cells with content."
        if receipt.get("rejected_limits"):
            return f"No row read: {over_limits(receipt['rejected_limits'])}."
        return f"No row read: {lost:,} {'line' if lost == 1 else 'lines'} too long or too wide."
    parts = [
        (receipt["title_rows"], "title"),
        (receipt["header_rows"], "header"),
        (receipt["data_rows"], "data"),
        (receipt.get("repeated_header_rows", 0), "repeated header"),
        (receipt["totals_rows"], "totals"),
        (receipt["footnote_rows"], "footnote"),
        (receipt["blank_rows_dropped"], "blank"),
        (receipt["other_rows"], "in other blocks"),
        (lost, "unreadable"),
    ]
    shown = " + ".join(f"{count:,} {word}" for count, word in parts if count or word == "data")
    rows = receipt["rows_in_file"]
    text = [f"{rows:,} {'row' if rows == 1 else 'rows'} = {shown}."]
    if layout["guess"]["header_row"] is None:
        text.append("No header row.")
    if layout["agree"]:
        text.append(f"Totals row {layout['totals_rid']:,} = sum of {_and(layout['agree'])}.")
        text.extend(layout["differ"])
    dropped = receipt["blank_cols_dropped"]
    if dropped:
        text.append(f"{dropped:,} blank {'column' if dropped == 1 else 'columns'} dropped.")
    repairs = receipt["repaired_rows"]
    if repairs:
        text.append(f"{repairs:,} {'line' if repairs == 1 else 'lines'} with a stray quote read unquoted.")
    return " ".join(text)


def _entry(index: int, name: str, hidden: bool) -> dict:
    """The result for a sheet of which nothing was loaded."""
    receipt = {
        "rows_in_file": 0, "title_rows": 0, "header_rows": 0, "data_rows": 0, "totals_rows": 0, "footnote_rows": 0,
        "blank_rows_dropped": 0, "blank_cols_dropped": 0, "other_rows": 0, "rejected_rows": 0, "repaired_rows": 0,
        "rejects": [], "repaired": [], "encoding": None, "delimiter": None, "header_in_doubt": False,
        "repeated_header_rows": 0, "rejected_limits": [], "lost_bytes": 0,
    }  # fmt: skip
    receipt["sentence"] = "Hidden sheet, not loaded." if hidden else _sentence(receipt, None)
    guess = {"header_row": None, "first_row": 1, "last_row": None, "columns": []}
    return {
        "index": index, "name": name, "hidden": hidden, "table": None, "rows": 0, "cols": 0, "guess": guess,
        "titles": [], "footnotes": [], "totals_rid": None, "warnings": [], "receipt": receipt,
    }  # fmt: skip


def _limits_hit(rejects: list[dict]) -> list[dict]:
    """The limits the rejected lines went over, each with the largest size found (agent readers, G12):
    [{"setting", "limit", "unit", "lines", "most"}]."""
    found = []
    for why, setting, limit, unit in (("wide", "FILE_COLUMNS", _MAX_COLUMNS, "fields"), ("long", "LINE_CHARS", _MAX_LINE, "characters")):
        sizes = [reject.get("size") or 0 for reject in rejects if reject.get("why") == why]
        if sizes:
            found.append({"setting": LIMIT_BY_NAME[setting].setting, "limit": limit, "unit": unit, "lines": len(sizes), "most": max(sizes), "least": min(sizes)})
    other = [reject for reject in rejects if reject.get("why") not in ("wide", "long")]
    if other:
        found.append({"setting": LIMIT_BY_NAME["RECORD_CHARS"].setting, "limit": _MAX_RECORD, "unit": "characters", "lines": len(other), "most": None, "least": None})
    return found


def over_limits(found: list[dict]) -> str:
    """The limits rejected lines went over, with what was found: "61 lines of 3,000 fields, over 2,000
    (AUGER_FILE_COLUMNS)"; several are joined by "; " (G12: the refusal names the limit the file hit)."""
    said = []
    for item in found:
        lines = f"{item['lines']:,} {'line' if item['lines'] == 1 else 'lines'}"
        if item.get("most") is None:
            said.append(f"{lines} over {item['limit']:,} {item['unit']} ({item['setting']})")
            continue
        size = f"{item['most']:,}" if item["most"] == item.get("least") else f"up to {item['most']:,}"
        said.append(f"{lines} of {size} {item['unit']}, over {item['limit']:,} ({item['setting']})")
    return "; ".join(said)


def _finish(cur: Any, entry: dict, table: str, spool: str, facts: dict) -> dict:
    """Load a spool file into `table`, read its layout and complete the entry of the sheet."""
    width, keep = facts["width"], facts.get("keep")  # a sheet knows its blank columns; a text file is asked once loaded
    rejects, rows = list(facts.get("rejects", [])), 0
    if width:
        rejects += _fill_table(cur, spool, facts.get("delim", ","), width, table, facts.get("shift", 0), facts["multiline"], keep)
        rows = cur.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        if not rows:
            cur.execute(f"DROP TABLE {table}")
    rejects.sort(key=lambda reject: reject["position"])
    repairs = facts.get("repairs", 0)
    receipt = entry["receipt"]
    receipt.update(
        rejects=[{"line": reject["line"], "text": reject["text"]} for reject in rejects[:_LISTED]], rejected_rows=len(rejects),
        repaired=facts.get("repaired", []), repaired_rows=repairs, encoding=facts.get("encoding"), delimiter=facts.get("delimiter"),
        rejected_limits=_limits_hit(rejects), lost_bytes=facts.get("lost", 0),
    )  # fmt: skip
    warnings = []
    if facts.get("lost"):  # bytes the encoding has no character for (agent readers)
        lost = facts["lost"]
        warnings.append(f"{lost:,} {'byte' if lost == 1 else 'bytes'} not {facts.get('encoding')}: shown as \ufffd.")
    if rejects:
        lines = listing([f"{reject['line']:,}" for reject in rejects])
        one = len(rejects) == 1
        why = {reject.get("why") for reject in rejects}
        reasons = [said for key, said in (
            ("long", f"over {_MAX_LINE:,} characters, AUGER_LINE_CHARS"),
            ("wide", f"over {_MAX_COLUMNS:,} fields, AUGER_FILE_COLUMNS"),
        ) if key in why] or [f"row over {_MAX_RECORD:,} characters, AUGER_RECORD_CHARS"]  # fmt: skip
        warnings.append(f"{len(rejects):,} {'line' if one else 'lines'} not read ({'; '.join(reasons)}): {'line' if one else 'lines'} {lines}.")
    if repairs:
        lines = listing([f"{repair['line']:,}" for repair in receipt["repaired"]])
        one = repairs == 1
        warnings.append(f"Stray quote, read unquoted: {'line' if one else 'lines'} {lines}.")
    if not rows:
        in_file = max((reject["position"] for reject in rejects), default=0)
        receipt.update(rows_in_file=in_file, blank_rows_dropped=in_file - len(rejects))
        receipt["sentence"] = _sentence(receipt, None)
        entry["warnings"] = warnings
        return entry
    kept = _drop_blank_columns(cur, table, width) if keep is None else keep
    _keep_notes(cur, table, [facts.get("left", 0) + number for number in kept], facts.get("merges", []))
    layout = _read_layout(cur, table)
    in_file = max([cur.execute(f"SELECT max({qi(RID)}) FROM {table}").fetchone()[0], *(reject["position"] for reject in rejects)])
    counts = layout["counts"]
    receipt.update(
        rows_in_file=in_file, title_rows=counts["title"], header_rows=counts["header"], data_rows=counts["data"],
        totals_rows=counts["totals"], footnote_rows=counts["footnote"], other_rows=counts["other"],
        repeated_header_rows=counts.get("repeated", 0),
        blank_rows_dropped=in_file - rows - len(rejects), blank_cols_dropped=width - len(kept),
        header_in_doubt=layout["header_in_doubt"],
    )  # fmt: skip
    receipt["sentence"] = _sentence(receipt, layout)
    blocks = _blocks_of(cur, table, layout.get("parts") or [], warnings)
    entry.update(
        table=table, rows=rows, cols=len(kept), guess=layout["guess"], titles=layout["titles"],
        footnotes=layout["footnotes"], totals_rid=layout["totals_rid"], warnings=layout["warnings"] + warnings,
        blocks=blocks,
    )  # fmt: skip
    if layout.get("header_rows_looked_at"):  # no header row was found among this many rows (AUGER_HEADER_ROWS)
        entry["header_rows_looked_at"] = layout["header_rows_looked_at"]
    if facts.get("cells") is not None:  # the types the file declares, per raw column (app/declared.py; agent infer, G08)
        entry["declared"] = declared.columns(facts["cells"], kept, facts.get("shift", 0))
    return entry


def _blocks_of(cur: Any, table: str, parts: list[dict], warnings: list[str]) -> list[dict]:
    """The other blocks of a sheet, each read as a table of its own: [{"number" (2, 3, ...), "name" (its
    title line, or None), "guess", "titles", "footnotes", "totals_rid", "warnings", "rows", "cols",
    "sentence"}]. At most AUGER_SHEET_BLOCKS; more are named in a warning of the sheet."""
    most = int(limits.SHEET_BLOCKS)
    found: list[dict] = []
    columns = [row[0] for row in cur.execute(f"DESCRIBE {table}").fetchall() if row[0] != RID]
    for number, part in enumerate(parts, start=2):
        if len(found) >= most:
            warnings.append(
                f"{len(parts) - most:,} more blocks of this sheet were left out: a sheet gives at most {most:,} tables "
                "besides the first (AUGER_SHEET_BLOCKS)."
            )
            break
        try:
            if part["cols"] is not None:  # side by side: only the rows that hold something in its columns
                said = " OR ".join(f"nullif(trim({qi(columns[j])}, {lit(_WHITE)}), '') IS NOT NULL" for j in part["cols"])
                low, high = cur.execute(
                    f"SELECT min({qi(RID)}), max({qi(RID)}) FROM {table} WHERE {qi(RID)} BETWEEN {part['rows'][0]} AND {part['rows'][1]} AND ({said})"
                ).fetchone()
                if low is None:
                    continue
                part = {"rows": (low, high), "cols": part["cols"]}
            layout = _layout(cur, table, part)
        except Exception:  # noqa: BLE001 - a block that cannot be read leaves the others and the sheet
            continue
        title = next((line for line in layout["titles"] if 0 < len(line) <= 60), None)
        guess = layout["guess"]
        if guess["last_row"] is None:
            guess["last_row"] = part["rows"][1]  # a block ends where it ends, not at the end of the sheet
        kept = [name for name in guess["columns"] if name is not None]
        counts = layout["counts"]
        found.append({
            "number": number, "name": title, "guess": guess, "titles": layout["titles"], "footnotes": layout["footnotes"],
            "totals_rid": layout["totals_rid"], "warnings": layout["warnings"], "rows": counts["data"], "cols": len(kept),
            "sentence": f"Rows {part['rows'][0]:,} to {part['rows'][1]:,}: {counts['data']:,} data rows; header = "
                        + (f"row {guess['header_row']:,}: {listing(kept)}." if guess["header_row"] is not None else "none."),
        })  # fmt: skip
    return found


def _is_workbook(path: Path) -> bool:
    """True for a spreadsheet file, told by its first bytes (a zip container or the old Excel format)."""
    with open(path, "rb") as handle:
        return handle.read(8).startswith((b"PK\x03\x04", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"))


def _load_workbook(cur: Any, path: Path, original_name: str, table_for: Callable[[int], str], include_hidden: bool) -> list[dict]:
    try:
        book = CalamineWorkbook.from_path(os.fspath(path))
    except PasswordError:
        raise UserError(f'"{original_name}" is protected with a password.', "Save a copy without the password.") from None
    except Exception:
        raise UserError(
            f'"{original_name}" could not be opened as a spreadsheet.', "Save it again as .xlsx or .csv."
        ) from None
    entries = []
    for index, sheet in enumerate(book.sheets_metadata):
        if sheet.typ != SheetTypeEnum.WorkSheet:
            continue
        entry = _entry(index, sheet.name, sheet.visible != SheetVisibleEnum.Visible)
        entries.append(entry)
        if entry["hidden"] and not include_hidden:
            continue
        entry["receipt"]["sentence"] = _sentence(entry["receipt"], None)
        spool = _spool()
        try:
            _finish(cur, entry, table_for(index), spool, _spool_sheet(book.get_sheet_by_name(sheet.name), spool))
        except Exception as error:  # one sheet that cannot be read must not cost the other sheets
            entry["error"] = f'The sheet "{sheet.name}" could not be read. Copy it into a new workbook and add that one.'
            entry["detail"] = shorten(f"{type(error).__name__}: {error}", 300)  # for the log, not for the user
            entry["receipt"]["sentence"] = entry["error"]
        finally:
            os.unlink(spool)
    return entries


def _numbers_parts(path: Path) -> list[str] | None:
    """The names of the parts of an Apple Numbers file; None for any other file."""
    try:
        with zipfile.ZipFile(path) as box:
            names = box.namelist()
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        return None
    return names if any(name.endswith("Index/Document.iwa") for name in names) else None


def _spool_numbers(table: Any, spool: str) -> dict:
    """Write the rows of one table of a Numbers file to the spool file; the same facts as _spool_sheet."""
    from numbers_parser import xl_cell_to_rowcol

    width, multiline = 0, False
    blank: set[int] = set()  # columns in which no cell has had content so far
    kinds = declared.Cells()  # number, date and yes/no cells per column (agent infer, G08)
    with open(spool, "w", encoding="utf-8", errors="replace", newline="", buffering=1 << 20) as out:
        writer = csv.writer(out, lineterminator="\n")
        for position, row in enumerate(table.iter_rows(values_only=True), start=1):
            cells = [_cell_text(value) for value in row]  # a merged, an empty and an error cell hold None
            text = "".join(cells)
            if text.strip(_NOTHING):
                if len(cells) > width:
                    blank.update(range(width, len(cells)))
                    width = len(cells)
                if blank:
                    blank.difference_update([j for j in blank if j < len(cells) and cells[j].strip(_WHITE)])
                multiline = multiline or "\n" in text
                kinds.add(position, row)
                writer.writerow([position, *cells])
    if not width:
        return {"width": 0}
    merges = []
    for area in table.merge_ranges:
        first, _, last = area.partition(":")
        (top, left), (bottom, right) = xl_cell_to_rowcol(first), xl_cell_to_rowcol(last or first)
        if top < _HEAD:
            merges.append([top + 1, left + 1, bottom + 1, right + 1])
    keep = [j + 1 for j in range(width) if j not in blank]
    return {"width": width, "keep": keep, "left": 0, "shift": 0, "merges": merges[:_MAX_COLUMNS], "multiline": multiline, "cells": kinds}


def _load_numbers(cur: Any, path: Path, original_name: str, table_for: Callable[[int], str], parts: list[str]) -> list[dict]:
    """An Apple Numbers file: one entry per table, numbered in the order of the document."""
    if any(name.rpartition("/")[2] == ".iwpv2" for name in parts):  # the part that checks a password
        raise UserError(f'"{original_name}" is protected with a password.', "Save a copy without the password.")
    copy = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # the library warns about features it does not know; cells are read all the same
            from numbers_parser import Document  # here, not at the top: it takes a second to load and few cases need it

            if path.suffix != _NUMBERS_ENDING:  # the library only opens a file of that name
                handle, copy = tempfile.mkstemp(prefix="auger-", suffix=_NUMBERS_ENDING)
                os.close(handle)
                shutil.copyfile(path, copy)
            found = [(sheet.name, list(sheet.tables)) for sheet in Document(copy or os.fspath(path)).sheets]
    except Exception:
        raise UserError(
            f'"{original_name}" could not be opened as a Numbers file.',
            "Export it as .xlsx or .csv (File > Export To).",
        ) from None
    finally:
        if copy:
            os.unlink(copy)
    entries = []
    for sheet_name, tables in found:
        for table in tables:
            name = f"{sheet_name} - {table.name}" if len(tables) > 1 else sheet_name
            entry = _entry(len(entries), name, False)
            entries.append(entry)
            spool = _spool()
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    facts = _spool_numbers(table, spool)
                _finish(cur, entry, table_for(entry["index"]), spool, facts)
            except Exception as error:  # one table that cannot be read must not cost the other tables
                entry["error"] = f'The table "{name}" could not be read. Copy it into a new spreadsheet and add that one.'
                entry["detail"] = shorten(f"{type(error).__name__}: {error}", 300)  # for the log, not for the user
                entry["receipt"]["sentence"] = entry["error"]
            finally:
                os.unlink(spool)
    return entries


def _not_a_workbook(path: Path, original_name: str) -> None:
    """Refuse a file that is named like a spreadsheet but holds a web page or something that is not text."""
    with open(path, "rb") as handle:
        head = handle.read(4096)
    codec, _ = _encoding(head)
    named = f'"{original_name}" is named like a spreadsheet, but it'
    if head.decode(codec, "replace").lstrip("\ufeff" + _WHITE)[:1] == "<":
        raise UserError(
            f"{named} holds a web page.",
            "Download it again, or save it as .xlsx or .csv.",
        )
    odd = sum(1 for byte in head if byte < 32 and byte not in b"\t\n\r\f\x1a")  # bytes no text is written with
    if codec.startswith("utf-8") and (b"\x00" in head or 100 * odd > len(head)):
        raise UserError(
            f"{named} is not one.",
            "Cut off or damaged: download it again.",
        )


def _is_parquet(path: Path) -> bool:
    """True for a Parquet file, told by its first bytes."""
    with open(path, "rb") as handle:
        return handle.read(4) == b"PAR1"


def _as_text(name: str, kind: str) -> str:
    """SQL for one column of a JSON or Parquet file as the text a spreadsheet cell would hold:
    1200.0 -> 1200, yes/no TRUE / FALSE, a list or an object as JSON, a time without its zone."""
    ref, kind = qi(name), kind.upper()
    if kind in ("DOUBLE", "FLOAT"):
        whole = f"isfinite({ref}) AND {ref} = trunc({ref}) AND abs({ref}) < 1e15"
        text = f"CASE WHEN {whole} THEN CAST(CAST({ref} AS BIGINT) AS VARCHAR) WHEN isfinite({ref}) THEN CAST({ref} AS VARCHAR) END"
    elif kind == "BOOLEAN":
        text = f"upper(CAST({ref} AS VARCHAR))"
    elif kind == "TIMESTAMP WITH TIME ZONE":
        text = f"CAST(CAST({ref} AS TIMESTAMP) AS VARCHAR)"
    elif kind.endswith("]") or kind.startswith(("STRUCT", "MAP", "UNION")):
        text = f"CAST(to_json({ref}) AS VARCHAR)"
    else:
        text = f"CAST({ref} AS VARCHAR)"
    return f"replace(replace(replace({text}, chr(13) || chr(10), chr(10)), chr(13), chr(10)), chr(0), '')"


def _spool_rows(cur: Any, source: str, spool: str, position: str | None = None) -> dict:
    """Write the rows of a table DuckDB reads by itself (`source`, a table function call) to the
    spool file: the column names as row 1, then the rows, each cell as text. `position` names a
    column of `source` that holds the place of each row, counted from 0, and is no column of the
    table; without one the rows are numbered as they are read."""
    numbered = f"{qi(position)} + 1" if position else "row_number() OVER ()"
    described = [row for row in cur.execute(f"DESCRIBE SELECT * FROM {source}").fetchall() if row[0] != position]
    lists = [name for name, kind, *_ in described if kind.startswith("STRUCT") and kind.endswith("[]")]
    if len(lists) == 1 and cur.execute(f"SELECT count(*) FROM (SELECT 1 FROM {source} LIMIT 2)").fetchone()[0] == 1:
        # one object that wraps the list of records ({"data": [...]}): the records are the rows
        source = f"(SELECT s.* FROM (SELECT unnest({qi(lists[0])}) AS s FROM {source}))"
        described, numbered = cur.execute(f"DESCRIBE SELECT * FROM {source}").fetchall(), "row_number() OVER ()"
    columns = [(name, kind) for name, kind, *_ in described][:_MAX_COLUMNS]
    if not columns:
        return {"width": 0}
    names = ", ".join(f"{lit(name)} AS {_c(number)}" for number, (name, _) in enumerate(columns, start=1))
    cells = ", ".join(f"{_as_text(name, kind)} AS {_c(number)}" for number, (name, kind) in enumerate(columns, start=1))
    cur.execute(
        f"COPY (SELECT 1 AS r, {names} UNION ALL SELECT r + 1, * EXCLUDE (r) FROM (SELECT {numbered} AS r, {cells} FROM {source})) "
        f"TO {lit(spool)} (FORMAT csv, HEADER false, DELIMITER ',', QUOTE '\"', ESCAPE '\"')"
    )
    return {"width": len(columns), "delim": ",", "delimiter": None, "encoding": None, "multiline": True, "shift": 0,
            "types": [kind for _, kind in columns]}  # fmt: skip


def _load_records(cur: Any, path: Path, original_name: str, table: str, parquet: bool) -> dict:
    """A Parquet or JSON file as one raw table whose first row holds the column names. JSON is a
    list of objects, one object per line, or one object that wraps such a list."""
    entry = _entry(0, Path(original_name).stem or original_name or "data", False)
    spool = _spool()
    try:
        if parquet:
            facts = _spool_rows(cur, f"read_parquet({lit(os.fspath(path))}, file_row_number = true)", spool, "file_row_number")
        else:
            facts = _spool_rows(cur, f"read_json_auto({lit(os.fspath(path))}, sample_size = -1)", spool)
        if facts["width"]:  # what the file declares (app/declared.py; agent infer, G08): the names are row 1
            facts["cells"] = declared.Cells.of_types(facts["types"], json=not parquet, first=2)
        return _finish(cur, entry, table, spool, facts)
    except UserError:
        raise
    except Exception:
        if parquet:
            raise UserError(f'"{original_name}" could not be read as a Parquet file.', "Save it as .csv.") from None
        raise UserError(
            f'"{original_name}" could not be read as JSON.',
            "JSON needs a list of records, or one record per line.",
        ) from None
    finally:
        os.unlink(spool)


def load_file(
    cur: Any, path: Any, original_name: str, table_for: Callable[[int], str], include_hidden: bool = False, encoding: str | None = None
) -> list[dict]:
    """Read a file into raw tables, one per sheet, and describe each (see the module docstring). `encoding` (a label of
    code_pages.options(), picked in the import settings) reads a text file in it; other files do not use it."""
    path = Path(path)
    ending = Path(original_name).suffix.lower()
    parts = _numbers_parts(path) if _is_workbook(path) or ending == _NUMBERS_ENDING else None
    if parts is not None:
        return _load_numbers(cur, path, original_name, table_for, parts)
    if ending == _NUMBERS_ENDING:
        raise UserError(
            f'"{original_name}" is not a readable Numbers file.',
            "Export it as .xlsx or .csv (File > Export To).",
        )
    if _is_workbook(path):
        return _load_workbook(cur, path, original_name, table_for, include_hidden)
    if _is_parquet(path):
        return [_load_records(cur, path, original_name, table_for(0), True)]
    if ending in _JSON_ENDINGS:
        return [_load_records(cur, path, original_name, table_for(0), False)]
    named_workbook = ending in _WORKBOOK_ENDINGS
    if named_workbook:
        _not_a_workbook(path, original_name)
    entry = _entry(0, Path(original_name).stem or original_name or "data", False)
    spool = _spool()
    try:
        facts = _spool_file(path, spool, ending in (".tsv", ".tab"), encoding)
        if named_workbook and facts["width"] and facts["delimiter"] is None:
            raise UserError(
                f'"{original_name}" holds plain text, not a table.',
                "Save it as .xlsx or .csv.",
            )
        entry = _finish(cur, entry, table_for(0), spool, facts)
        if named_workbook and entry["table"]:
            entry["warnings"].insert(0, "plain text in a spreadsheet's name: read as a text file.")
        return [entry]
    finally:
        os.unlink(spool)


def load_text(cur: Any, text: str, table: str) -> dict:
    """Read pasted cells (tab-separated, or CSV) into the raw table `table` and describe it."""
    entry = _entry(0, "Pasted data", False)
    spool = _spool()
    try:
        pieces = lambda: (text[start : start + (1 << 20)] for start in range(0, len(text), 1 << 20))  # noqa: E731
        return _finish(cur, entry, table, spool, _spool_text(lambda: _lines(pieces()), spool, True))
    finally:
        os.unlink(spool)


def raw_rows(cur: Any, table: str, limit: int = 60) -> list[list]:
    """The first rows of a raw table as [row number in the original, cell 1, ..., cell N]."""
    rid = qi(RID)
    rows = rows_by_rid(cur, table, f"* EXCLUDE ({rid})", "TRUE", False, limit)
    return [list(row) for row in rows]


def detect_layout(cur: Any, table: str) -> dict:
    """The guess for a raw table: {"header_row", "first_row", "last_row", "columns"}."""
    return _read_layout(cur, table)["guess"]
