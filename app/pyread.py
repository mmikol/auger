"""How a pandas script reads the files of an EDA: the cells as Auger first reads them, without DuckDB.

A downloaded script.py (app/codegen.py `script`) carries this file, word for word, at its top, so
that it runs with pandas and pyarrow only (python-calamine for a workbook, numbers-parser for an
Apple Numbers file). It repeats what Auger's readers (app/readers.py) and app/pyframes.py's
read_cells keep of a file: every cell as text, the rows and columns with content, the number of each
row in the file. The table's own reading (header row, first and last row, the columns, then Cast
type) comes after it, in the code of the table.

    read_cells(name, sheet=0, encoding="utf-8-sig", delimiter=",") -> DataFrame
        columns c1, c2, ... (text) and __rid (the number of the row in the file); a Parquet or JSON
        file gives its column names as row 1; `sheet` is the sheet of a workbook or the table of a
        Numbers file
    guard_memory(memory_mb)    the process stops itself once it holds more than that many megabytes

Every reading is checked by Auger against the table it holds before a script reads a file this way
(app/codegen.py `_verified`); a file read differently says so instead.
"""

import csv
import json
import math
import os
import sys
import threading
import time
from pathlib import Path

import pandas as pd
import pyarrow as pa

RID = "__rid"
WHITE = " \t\r\n\xa0\u2007\u202f\u200b\u200c\u200d\ufeff"  # what counts as nothing in a cell (Auger's typeparse.WHITE)
NOTHING = WHITE + "-=_+*~|:\x1a"  # a row of these only is blank: an empty line, or a rule drawn with dashes
FILES = {}  # where a file of the EDA is on this computer, by its name; a name that is not listed is a path
COLUMNS_MAX = 2000  # columns of a Parquet or JSON file Auger reads (AUGER_FILE_COLUMNS)
SAMPLE = None  # rows with content read_cells keeps: set only while Auger checks reading code, never in a script
CHUNK = 65_536  # rows turned into Arrow at a time, so a long file never sits in memory as Python text


def guard_memory(memory_mb):
    """Stop this process with a message once it holds more than `memory_mb` megabytes."""
    import resource

    memory_mb = int(memory_mb)
    unit = 1 if sys.platform == "darwin" else 1024  # ru_maxrss is in bytes on a Mac, in kilobytes elsewhere

    def check():
        if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * unit > memory_mb * 1e6:
            sys.stderr.write(
                f"Stopped: the script used more than {memory_mb:,} MB of memory (AUGER_PY_MB). "
                f"Run it with AUGER_PY_MB set to more megabytes to let it use more.\n"
            )
            sys.stderr.flush()
            os._exit(3)

    def watch():
        while True:
            time.sleep(0.05)
            check()

    import atexit

    atexit.register(check)  # a run that ends between two looks is looked at once more
    threading.Thread(target=watch, daemon=True).start()


def read_cells(name, sheet=0, encoding="utf-8-sig", delimiter=","):
    """A file as Auger first reads it: every cell as text in columns c1, c2, ..., with `__rid`,
    the number of the row in the file. Rows and columns without any content are left out."""
    path = Path(FILES.get(name, name))
    with path.open("rb") as file:
        start = file.read(8)
    if start.startswith(b"PAR1"):
        return _cells(_parquet_rows(path), 1)
    if path.suffix.lower() in (".json", ".jsonl", ".ndjson") and not start.startswith(b"PK"):
        return _cells(_json_rows(path), 1)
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
    with content only, `__rid` = `first` + the place of the row. Built as Arrow CHUNK rows at a time:
    a row is held as Python text only until its chunk is full (3,000,000 rows of two columns took
    1.2 GB as Python lists, see Auger's docs/SETTINGS.md)."""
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
        if len(kept_rows) >= CHUNK:
            flush()
    flush()
    data = {}
    for number, at in enumerate(sorted(filled), start=1):
        parts = [columns[at] if at < len(columns) else pa.nulls(len(rids), pa.string()) for columns, rids in chunks]
        data[f"c{number}"] = pa.chunked_array(parts, pa.string())
    data[RID] = pa.chunked_array([rids for _, rids in chunks], pa.int64())
    return pa.table(data).to_pandas(types_mapper=pd.ArrowDtype)


def _text(value):
    """One value of a Parquet or JSON file as the text a spreadsheet cell would hold (Auger's
    readers._as_text): 1200.0 as 1200, TRUE / FALSE, a list or an object as JSON."""
    import datetime
    import decimal
    import math

    if value is None:
        return None
    if isinstance(value, bool):
        text = "TRUE" if value else "FALSE"
    elif isinstance(value, float):
        if not math.isfinite(value):
            return None
        text = str(int(value)) if value == int(value) and abs(value) < 1e15 else repr(value)
    elif isinstance(value, (dict, list, tuple)):
        text = json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)
    elif isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        text = value.strftime("%Y-%m-%d %H:%M:%S") + (f".{value.microsecond:06d}".rstrip("0") if value.microsecond else "")
    elif isinstance(value, (datetime.date, datetime.time, decimal.Decimal)):
        text = value.isoformat() if not isinstance(value, decimal.Decimal) else format(value, "f")  # 0.00000010, never 1.0E-7
    elif isinstance(value, (bytes, bytearray)):
        text = "".join(chr(byte) if 32 <= byte < 127 and byte != 92 else f"\\x{byte:02X}" for byte in value)
    else:
        text = str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return text if text != "" else None


def _parquet_rows(path):
    """The column names, then every row of a Parquet file as text, read CHUNK rows at a time. A list,
    an object or a map is written as JSON the way Auger's database writes it (a map as an object)."""
    import pyarrow.parquet

    found = pyarrow.parquet.ParquetFile(path)
    schema = found.schema_arrow
    names = schema.names[:COLUMNS_MAX]
    if not names:
        return
    yield names
    for batch in found.iter_batches(batch_size=CHUNK, columns=names, use_threads=False):
        texts = [_column_text(column) for column in batch.columns]
        for row in zip(*texts):
            yield list(row)


def _column_text(column):
    """One column of a batch of a Parquet file as text, a value at a time (`_text`), by its type."""
    import pyarrow.types as kinds

    kind = column.type
    if kinds.is_dictionary(kind):
        column, kind = column.dictionary_decode(), kind.value_type
    values = column.to_pylist()
    if kinds.is_map(kind) or kinds.is_struct(kind) or kinds.is_list(kind) or kinds.is_large_list(kind) or kinds.is_fixed_size_list(kind):
        return [None if value is None else _text(_json(value, kind)) for value in values]
    if kinds.is_float32(kind) or kinds.is_float16(kind):
        import numpy

        return [_text(value) if value is None or not math.isfinite(value) or value == int(value) and abs(value) < 1e15 else str(numpy.float32(value)) for value in values]
    return [_text(value) for value in values]


def _json(value, kind):
    """A value of a Parquet column as the JSON Auger's database writes for it (DuckDB's to_json): an object
    for a struct and for a map (its keys as text), numbers as numbers (12.50 for a decimal), times as text."""
    import datetime
    import decimal
    import pyarrow.types as kinds

    if value is None:
        return "null"
    if kinds.is_dictionary(kind):
        kind = kind.value_type
    if kinds.is_map(kind):
        return "{" + ",".join(json.dumps(_key(key), ensure_ascii=False) + ":" + _json(item, kind.item_type) for key, item in value) + "}"
    if kinds.is_struct(kind):
        return "{" + ",".join(json.dumps(field.name, ensure_ascii=False) + ":" + _json(value.get(field.name), field.type) for field in kind) + "}"
    if kinds.is_list(kind) or kinds.is_large_list(kind) or kinds.is_fixed_size_list(kind):
        return "[" + ",".join(_json(item, kind.value_type) for item in value) + "]"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return _json_number(value)
    if isinstance(value, decimal.Decimal):  # DuckDB writes a decimal of up to 15 digits as a double, a wider one as written
        return _json_number(float(value)) if getattr(kind, "precision", 38) <= 15 else format(value, "f")
    if isinstance(value, datetime.datetime):
        zoned = value.tzinfo is not None
        return json.dumps(_moment(value) + ("+00" if zoned else ""))
    if isinstance(value, datetime.time):
        return json.dumps(_clock(value))
    if isinstance(value, datetime.date):
        return json.dumps(value.isoformat())
    if isinstance(value, (bytes, bytearray)):
        return json.dumps(_text(value) or "", ensure_ascii=False)
    return json.dumps(str(value), ensure_ascii=False)  # text as it is: a line break inside stays escaped, as in Auger


def _json_number(value):
    """A float as DuckDB writes it in JSON: the shortest digits that read back the same, positional from
    0.000001 to below 1e21 (with ".0" when whole), else 1e21, 2.5e-10; NaN, Infinity."""
    import decimal

    if value != value:
        return "NaN"
    if value in (float("inf"), float("-inf")):
        return "Infinity" if value > 0 else "-Infinity"
    if value == 0:
        return "-0.0" if math.copysign(1.0, value) < 0 else "0.0"
    exact = decimal.Decimal(repr(value))
    sign, digits, exponent = exact.as_tuple()
    digits = "".join(map(str, digits)).rstrip("0") or "0"
    power = len("".join(map(str, exact.as_tuple()[1]))) + exponent - 1  # the exponent of d.ddd
    if -6 <= power < 21:
        text = format(exact, "f")
        text = text if "." in text else text + ".0"
    else:
        text = digits[0] + ("." + digits[1:] if len(digits) > 1 else "") + f"e{power}"
        text = ("-" if sign else "") + text
    return text


def _key(key):
    """A map's key as DuckDB writes it as text."""
    import datetime

    if isinstance(key, bool):
        return "true" if key else "false"
    if isinstance(key, float):
        return repr(key)
    if isinstance(key, datetime.datetime):
        return _moment(key)
    if isinstance(key, datetime.time):
        return _clock(key)
    if isinstance(key, datetime.date):
        return key.isoformat()
    return _text(key) or ""


def _moment(value):
    """A date and time as Auger writes it: UTC, without its zone, the fraction of a second without trailing zeros."""
    import datetime

    if value.tzinfo is not None:
        value = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return value.strftime("%Y-%m-%d %H:%M:%S") + (f".{value.microsecond:06d}".rstrip("0") if value.microsecond else "")


def _clock(value):
    """A time of day as Auger writes it: the fraction of a second without trailing zeros."""
    return value.strftime("%H:%M:%S") + (f".{value.microsecond:06d}".rstrip("0") if value.microsecond else "")


def _json_rows(path):
    """The column names, then every row of a JSON file as text: a list of records, one record per
    line, or one record that wraps such a list."""
    with path.open("r", encoding="utf-8-sig") as file:
        content = file.read()
    try:
        found = json.loads(content)
        records = found if isinstance(found, list) else [found]
    except ValueError:
        records = [json.loads(line) for line in content.splitlines() if line.strip()]
    if len(records) == 1 and isinstance(records[0], dict):
        lists = [key for key, value in records[0].items() if isinstance(value, list) and value and all(isinstance(item, dict) for item in value)]
        if len(lists) == 1:
            records = records[0][lists[0]]
    names = []
    for record in records:
        for key in record if isinstance(record, dict) else ():
            if key not in names:
                names.append(key)
    names = names[:COLUMNS_MAX]
    if not names:
        return
    yield names
    columns = [[record.get(name) if isinstance(record, dict) else None for record in records] for name in names]
    columns = [_json_column(values) for values in columns]
    for row in zip(*columns):
        yield [_text(value) for value in row]


def _json_column(values):
    """A column of a JSON file as DuckDB's reader types it: text that is all ISO dates or moments
    becomes dates or moments (2026-02-28T18:38:00 reads 2026-02-28 18:38:00), and records get
    every field any record of the column has (a missing one is null), in the order first seen."""
    import datetime
    import re

    filled = [value for value in values if value is not None]
    if filled and all(isinstance(value, str) for value in filled):
        if all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) for value in filled):
            return values
        moment = r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}(:?\d{2})?)?"
        if all(re.fullmatch(moment, value) for value in filled):
            try:
                return [None if value is None else datetime.datetime.fromisoformat(value.replace("Z", "+00:00")) for value in values]
            except ValueError:
                return values
    if filled and all(isinstance(value, (dict, list)) for value in filled):
        shape = _shape(filled)
        return [None if value is None else _shaped(value, shape) for value in values]
    return values


def _shape(values):
    """The fields of the records among `values` (and of the records inside them), in the order first seen."""
    fields = {}
    items = []
    for value in values:
        if isinstance(value, dict):
            for key, inner in value.items():
                fields.setdefault(key, []).append(inner)
        elif isinstance(value, list):
            items += value
    return {
        "fields": {key: _shape([inner for inner in inner_values if inner is not None]) for key, inner_values in fields.items()},
        "items": _shape([item for item in items if item is not None]) if items else None,
    }


def _shaped(value, shape):
    if isinstance(value, dict) and shape["fields"]:
        return {key: None if value.get(key) is None else _shaped(value[key], inner) for key, inner in shape["fields"].items()}
    if isinstance(value, list) and shape["items"]:
        return [None if item is None else _shaped(item, shape["items"]) for item in value]
    return value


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
            found = [one for page in Document(copy or os.fspath(path)).sheets for one in page.tables]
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
