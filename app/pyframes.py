"""What Python code of an Auger pipeline works with: tables as pandas DataFrames, and `sql`.

This file is used twice, word for word: the worker that runs a Python step imports it
(`app/pyworker.py`), and a downloaded script carries a copy of it at its top (`app/codegen.py`), so
that the script runs on its own with pandas, pyarrow and duckdb installed.

A table is a DataFrame whose columns keep the exact type they have in Auger (Arrow-backed
columns: whole numbers stay whole numbers when some cells are blank, a blank is <NA>). Its index
is the identity of each row, the hidden `__rid` of the app, and its order is the order of the rows.

    sql(query, df=df)             run DuckDB SQL over one or more tables; the names given are the
    sql(query, left, right)       tables the query reads (tables passed without a name are t1, t2, ...).
                                  Inside the query every table also has `__rid` (the row's identity)
                                  and `__ord` (its position); the query gives both back, as every
                                  step of Auger does, and they become the index and the order.
    frame(arrow_table)            an Arrow table as such a DataFrame
    read_cells(path, ...)         a file as Auger first reads it: every cell as text (delimited text,
                                  workbooks, Parquet, JSON / JSON lines, and Apple Numbers files when
                                  the numbers-parser package is installed)
    guard(memory_mb, threads)     what a script calls first: DuckDB may use that much memory and that
                                  many threads, and the process stops itself once it holds more than
                                  `memory_mb` megabytes, so a script never takes the whole computer
"""

import csv
import io
import os
import sys
import threading
import time
from pathlib import Path

import duckdb
import pandas as pd
import pyarrow as pa

RID, ORD = "__rid", "__ord"
_HUGE = pa.decimal128(38, 0)  # how a whole number too large for 64 bits travels
WHITE = " \t\r\n\xa0  ​‌‍﻿"  # what counts as nothing in a cell (Auger's typeparse.WHITE)
NOTHING = WHITE + "-=_+*~|:\x1a"  # a row of these only is blank: an empty line, or a rule drawn with dashes
COLUMNS_MAX = 2000  # columns of a Parquet or JSON file Auger reads (AUGER_FILE_COLUMNS; the worker and a script set it)
SAMPLE = None  # rows with content read_cells keeps: set only while Auger checks reading code, never in a script
_CHUNK = 65_536  # rows turned into Arrow at a time, so a long file never sits in memory as Python text

for _setting in (  # DuckDB set the way Auger runs it: no extension is fetched, x / 0 is blank, clocks read UTC
    "SET autoinstall_known_extensions = false",
    "SET autoload_known_extensions = false",
    "SET preserve_insertion_order = true",
    "SET ieee_floating_point_ops = false",
    "SET TimeZone = 'UTC'",
):
    duckdb.execute(_setting)


def guard(memory_mb, threads):
    """Hold this process to `memory_mb` megabytes and DuckDB to `threads` threads. DuckDB may use
    three quarters of it (beyond that it spills to disk or says it ran out); the process as a whole
    is looked at many times a second and ends with a message once it has held more."""
    import resource

    memory_mb, threads = int(memory_mb), max(1, int(threads))
    duckdb.execute(f"SET memory_limit = '{max(64, memory_mb * 3 // 4)}MB'")  # the rest is room for the frames
    duckdb.execute(f"SET threads = {threads}")
    unit = 1 if sys.platform == "darwin" else 1024  # ru_maxrss is in bytes on a Mac, in kilobytes elsewhere

    def watch():
        while True:
            time.sleep(0.05)
            if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit > memory_mb * 1e6:
                sys.stderr.write(
                    f"Stopped: the script used more than {memory_mb:,} MB of memory (AUGER_PY_MB). "
                    f"Run it with AUGER_PY_MB set to more megabytes to let it use more.\n"
                )
                sys.stderr.flush()
                os._exit(3)

    threading.Thread(target=watch, daemon=True).start()


def _zeroed(column):
    """A column of whole numbers, dates or moments whose blank cells hold zero underneath. DuckDB
    may leave any bits there, and pandas' checked arithmetic on Arrow columns (x + 1, a moment
    plus an hour) would take them for an overflow."""
    kind = column.type
    simple = pa.types.is_integer(kind) or pa.types.is_timestamp(kind) or pa.types.is_date(kind) or pa.types.is_duration(kind)
    if column.null_count == 0 or not simple:
        return column
    import pyarrow.compute as pc

    filled = pc.fill_null(column, pa.scalar(0, kind) if not pa.types.is_date(kind) else pa.array([0], pa.int32()).view(kind)[0])
    blank = pc.is_null(column).to_numpy(zero_copy_only=False)
    return pa.array(filled.to_numpy(zero_copy_only=False), type=kind, mask=blank)


def frame(table):
    """An Arrow table as a DataFrame with exact types; `__ord` gives the order of the rows and
    `__rid` becomes the index."""
    if any(column.null_count for column in table.columns):  # code: formulas (pandas | SQL phase)
        table = pa.table({name: _zeroed(table.column(name)) for name in table.column_names})
    df = table.to_pandas(types_mapper=pd.ArrowDtype)
    if ORD in df.columns:
        df = df.sort_values(ORD, kind="stable").drop(columns=ORD)
    if RID in df.columns:
        df = df.set_index(RID)
        df.index.name = None
    return df


def _stored(df):
    """A DataFrame as the table SQL reads: its columns, `__rid` from the index, `__ord` from the order."""
    table = pa.Table.from_pandas(df, preserve_index=False)
    if RID not in table.column_names:
        table = table.append_column(RID, pa.array([str(label) for label in df.index], pa.string()))
    if ORD not in table.column_names:
        table = table.append_column(ORD, pa.array(range(1, len(df) + 1), pa.int64()))
    return table


def sql(query, *tables, **named):
    """Run DuckDB SQL over DataFrames and give the result back as one (see the top of this file)."""
    named = {**{f"t{number}": table for number, table in enumerate(tables, start=1)}, **named}
    try:
        for name, df in named.items():
            stored = _stored(df)
            columns = []
            for field in stored.schema:
                quoted = '"' + field.name.replace('"', '""') + '"'
                columns.append(f"CAST({quoted} AS HUGEINT) AS {quoted}" if field.type == _HUGE else quoted)
            duckdb.from_arrow(stored).project(", ".join(columns)).create_view(name, replace=True)
        found = duckdb.sql(f"SELECT * EXCLUDE ({ORD}) FROM (\n{query}\n) ORDER BY {ORD}").to_arrow_table()
    finally:
        for name in named:
            duckdb.execute(f'DROP VIEW IF EXISTS "{name}"')
    return frame(found)


FILES = {}  # where a file of the case is on this computer, by its name; a name that is not listed is a path


def read_cells(name, sheet=0, encoding="utf-8-sig", delimiter=","):
    """A file as Auger first reads it: every cell as text in columns c1, c2, ..., with `__rid`,
    the number of the row in the file. Rows and columns without any content are left out. A
    Parquet or JSON file gives its column names as row 1; `sheet` is the table of a Numbers file."""
    path = Path(FILES.get(name, name))
    with path.open("rb") as file:
        start = file.read(8)
    if start.startswith(b"PAR1"):
        return _cells(_records(path, True), 1)
    if path.suffix.lower() in (".json", ".jsonl", ".ndjson") and not start.startswith(b"PK"):
        return _cells(_records(path, False), 1)
    if start.startswith(b"PK") and _is_numbers(path):
        return _cells(_numbers_rows(path, sheet), 1)
    if start.startswith(b"PK") or start.startswith(b"\xd0\xcf\x11\xe0"):  # a workbook
        from python_calamine import CalamineWorkbook

        page = CalamineWorkbook.from_path(str(path)).get_sheet_by_index(sheet)
        if page.end is None:
            return _cells(iter(()), 1)
        counted = []
        cells = _cells(_counted(([_cell(value) for value in row] for row in page.iter_rows()), counted), 0)
        cells[RID] = cells[RID] + (page.end[0] + 2 - counted[0])  # the number, in the sheet, of the first row that came
        return cells
    with path.open("r", encoding=encoding, newline="") as text:
        return _cells(([value if value != "" else None for value in row] for row in csv.reader(text, delimiter=delimiter)), 1)


def _counted(rows, counted):
    """The rows, and their number in `counted` once they are all read."""
    number = 0
    for number, row in enumerate(rows, start=1):  # noqa: B007 - the last number is the count
        yield row
    counted.append(number)


def _cells(rows, first):
    """Cells from rows of text (None for nothing): columns c1..cN of the columns with content, rows
    with content only, `__rid` = `first` + the place of the row. Built as Arrow a chunk at a time."""
    width, filled, chunks = 0, set(), []
    kept_rows, numbers, taken = [], [], 0

    def flush():
        if kept_rows:
            columns = [pa.array([row[at] if at < len(row) else None for row in kept_rows], pa.string()) for at in range(width)]
            chunks.append((columns, pa.array(numbers, pa.int64())))
            kept_rows.clear()
            numbers.clear()

    for place, row in enumerate(rows):
        if not "".join(value for value in row if value).strip(NOTHING):
            continue
        if len(row) > width:
            flush()  # the chunks before stay narrower: their missing columns are blank
            width = len(row)
        filled.update(at for at, value in enumerate(row) if value and value.strip(WHITE))
        if SAMPLE is not None and taken >= SAMPLE:
            continue  # the check of reading code: the columns are still worked out from the whole file
        kept_rows.append(row)
        numbers.append(first + place)
        taken += 1
        if len(kept_rows) >= _CHUNK:
            flush()
    flush()
    kept = sorted(filled)
    data = {}
    for number, at in enumerate(kept, start=1):
        parts = [columns[at] if at < len(columns) else pa.nulls(len(rids), pa.string()) for columns, rids in chunks]
        data[f"c{number}"] = pa.chunked_array(parts, pa.string())
    data[RID] = pa.chunked_array([rids for _, rids in chunks], pa.int64())
    return pa.table(data).to_pandas(types_mapper=pd.ArrowDtype)


def _as_text(name, kind):
    """SQL for one column of a Parquet or JSON file as the text a spreadsheet cell would hold
    (Auger's readers._as_text): 1200.0 -> 1200, TRUE / FALSE, a list or an object as JSON."""
    ref, kind = '"' + name.replace('"', '""') + '"', kind.upper()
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


def _records(path, parquet):
    """The rows of a Parquet or JSON file as Auger reads them: the column names, then every row as
    text. JSON is a list of objects, one object per line, or one object that wraps such a list."""
    where = "'" + os.fspath(path).replace("'", "''") + "'"
    if parquet:
        source, position = f"read_parquet({where}, file_row_number = true)", "file_row_number"
    else:
        source, position = f"read_json_auto({where}, sample_size = -1)", None
    described = [row for row in duckdb.sql(f"DESCRIBE SELECT * FROM {source}").fetchall() if row[0] != position]
    lists = [row[0] for row in described if row[1].startswith("STRUCT") and row[1].endswith("[]")]
    if len(lists) == 1 and duckdb.sql(f"SELECT count(*) FROM (SELECT 1 FROM {source} LIMIT 2)").fetchone()[0] == 1:
        quoted = '"' + lists[0].replace('"', '""') + '"'
        source, position = f"(SELECT s.* FROM (SELECT unnest({quoted}) AS s FROM {source}))", None
        described = duckdb.sql(f"DESCRIBE SELECT * FROM {source}").fetchall()
    columns = [(row[0], row[1]) for row in described][:COLUMNS_MAX]
    if not columns:
        return
    yield [name for name, _ in columns]
    order = f' ORDER BY "{position}"' if position else ""
    reader = duckdb.sql(f"SELECT {', '.join(_as_text(name, kind) for name, kind in columns)} FROM {source}{order}").fetch_record_batch(_CHUNK)
    for batch in reader:
        for row in zip(*(column.to_pylist() for column in batch.columns)):
            yield [value if value != "" else None for value in row]


def _is_numbers(path):
    """Whether a zip file is an Apple Numbers document."""
    import zipfile

    try:
        with zipfile.ZipFile(path) as box:
            return any(name.endswith("Index/Document.iwa") for name in box.namelist())
    except (zipfile.BadZipFile, OSError, ValueError, NotImplementedError):
        return False


def _numbers_rows(path, table):
    """The rows of one table of a Numbers file (tables counted through every sheet, in order)."""
    import shutil
    import tempfile
    import warnings

    try:
        from numbers_parser import Document
    except ImportError:
        raise RuntimeError(f"Reading {path.name} needs the numbers-parser package: pip install numbers-parser") from None
    copy = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            if path.suffix != ".numbers":  # the library only opens a file of that name
                handle, copy = tempfile.mkstemp(suffix=".numbers")
                os.close(handle)
                shutil.copyfile(path, copy)
            found = [one for sheet in Document(copy or os.fspath(path)).sheets for one in sheet.tables]
            rows = [[_cell(value) for value in row] for row in found[table].iter_rows(values_only=True)]
    finally:
        if copy:
            os.unlink(copy)
    return iter(rows)


def _cell(value):
    """A cell of a workbook as the text Auger keeps: 1200.0 as 1200, the 15 digits a
    spreadsheet shows, midnight as a date, TRUE / FALSE."""
    import datetime
    from decimal import Decimal

    kind = type(value)
    if kind is str:
        text = value.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    elif kind is bool:
        text = "TRUE" if value else "FALSE"
    elif kind is float:
        if value != value or value in (float("inf"), float("-inf")):
            return None
        text = "0" if value == 0 else format(value, ".15g")
        text = format(Decimal(text), "f") if "e" in text else text
    elif kind is datetime.datetime:
        moment = (value + datetime.timedelta(microseconds=500_000)).replace(microsecond=0, tzinfo=None)
        text = moment.date().isoformat() if moment.time() == datetime.time(0) else moment.isoformat(sep=" ")
    elif kind is datetime.date:
        text = value.isoformat()
    elif kind is datetime.time:
        text = value.replace(microsecond=0).isoformat()
    elif kind is datetime.timedelta:
        seconds = round(value.total_seconds())
        sign, seconds = ("-" if seconds < 0 else ""), abs(seconds)
        text = f"{sign}{seconds // 3600}:{seconds % 3600 // 60:02}:{seconds % 60:02}"
    else:
        text = "" if value is None else str(value)
    return text if text != "" else None
