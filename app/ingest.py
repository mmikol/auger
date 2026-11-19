"""Getting files in: uploads and pasted cells become raw tables, registry entries and source tables.

A raw table is `x.raw_<file id>_<sheet index>`: the cells of one sheet as app.readers read them, in
columns c1..cN (all VARCHAR) plus `__rid BIGINT`, the row's position in the original. Nothing is
interpreted in it: headers, types and row ranges belong to the source table that reads it. The
original of every file stays under files/ as `<file id>_<safe name>` and is never changed; a raw
table that is missing (db.duckdb deleted, a case imported from a zip) is read again from there.

Public API (`case` is the open Case)

    add_files(case, uploads) -> {"added": [node id], "notes": [sentence], "failed": [{"name", "message"}]}
        One drop: `uploads` is [(file name, binary file object)]. Every file is read on its own, so one
        that cannot be read is listed in "failed" while the others are added, and nothing of it is
        kept. All new tables arrive in ONE undoable commit ("Added orders.csv, stores.csv"); when
        no file gives a table there is no commit. The same file twice gives two tables.
    add_paste(case, text, name=None) -> the same dict
        A table from cells copied in a spreadsheet (tab-separated, or CSV), called `name` or "pasted".
        The text is kept under files/ like an upload. Text that gives no table is a UserError.
    raw_preview(case, file_id, sheet=None, limit=60, tail=20, lane=None, encoding=None)
        -> {"sheet", "rows", "tail", "n_rows", "n_cols", "letters", "guess", "encoding", "encodings"} for the import settings
        dialog: the first `limit` raw rows and, when the sheet is longer, its last `tail` rows (at most
        1,000 each, no row twice), each row as [row number in the original, cell 1, ..., cell N], cells
        as text; "letters" are the spreadsheet letters of the columns (columns without content are
        not loaded, so they can read A, B, D); "guess" is what the reader found ({"header_row",
        "first_row", "last_row", "columns"}). `sheet` defaults to the first one loaded; a hidden
        sheet is read for the look without changing the case. With a lane, a newer call on it stops
        this one (errors.Cancelled) - never while a file is being read again. A text file has
        "encodings" (code_pages.options()) and "encoding", the one its rows are shown in: `encoding`
        when given (the file is read in it), else the one the reader found; other files [] and None.
    set_layout(case, nid, changes) -> {"notes": [sentence]}
        Another sheet, header row, first row or last row for a table read from a file (SPEC 14), in
        one undoable commit; `changes` holds any of "sheet", "header_row" (None = no header row),
        "first_row", "last_row" (None = to the end), "encoding" (a text file only: one of
        code_pages.options(); the one the reader found = none picked), and a key that is left out
        keeps its value. A picked encoding is kept in the table's settings ("encoding"), so every
        later reading of the file (a rebuild, an EDA from a zip, the downloaded scripts) uses it;
        the columns are named again from the file read so.
        Column names: the reader's own for the header row it found (two rows of names, units and
        merged cells worked in; the data then starts where the reader said); for any other row its
        cells, "Column C" for an empty one, data from the row after it; without a header row
        "Column A", "Column B" ... and the row that held the names is data; when only rows change
        the names stay as they are. The automatic steps are made again for the new layout: each
        takes the place of the step it replaces (switched on or off as that was), steps the user
        added or edited stay, and what uses renamed columns follows (engine.follow_renames).
        Settings that change nothing are no undo step.
    raw_table(file_id, sheet) -> "x.raw_<file id>_<sheet>"
    ensure_raw(case, file_id, sheet) -> that name; the table is read again from files/ when the cache
        lost it. UserError when there is no original to read (rows registered with load_rows).
    load_rows(case, filename, rows, sheet_name=None) -> file id
        Rows that are already in memory as a file of one sheet (the test helpers); no original is kept.

What a drop does unasked (SPEC 6), each as a visible step flagged "auto", in this order: the totals
row the reader confirmed and the rows that repeat the header inside the data (app/header_repeats.py)
are removed (one delete_rows), types are set (set_types, from infer.infer_types on
the rows without that totals row; it lists every column that is not plain text, identifiers kept as
text included), spaces are tidied (text / clean on the columns infer names). An automatic step that
does not work on its table is left out and mentioned, never left behind as an error.

Which sheets become tables: every sheet that has cells, except hidden ones (listed in the registry,
mentioned in "notes", read when picked in the import settings) and sheets that are text rather than
a table - one column of at most 40 rows, most of them sentences (a "Notes" or "Read me" sheet). The
lines of such a sheet are quoted in "notes" and added, with the sheet's name in front, to the
footnotes of the tables of the same workbook, so they show wherever titles and footnotes do. A
workbook whose visible sheets give no table has its hidden sheets read instead. A table is named
after its file, or "<file> <sheet>" when the file gives several, made unique (_2, _3).

What is refused, in plain words, without holding up the rest of a drop: a file over the size limit
(settings.MAX_UPLOAD_MB), an empty file, a PDF, a picture, an archive or other bytes that are no
text, a workbook that cannot be opened, a file or paste that is sentences rather than a table, a
pasted single cell.

A file's registry entry is {"id", "name", "size", "sha256", "sheets": [the reader's dict per sheet]}
(SPEC 14; see app.readers for the dict), plus "pasted": true for pasted cells.
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
import tempfile
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Sequence

import duckdb
import orjson

from app import declared, engine, infer, nodes, readers, steps, typeparse
from app import code_pages, header_repeats  # agent readers: code pages (G01), repeated header rows (G02)
from app.case import Case, check_table_name, validate_graph
from app.config import limits as _limits  # agent limits: AUGER_BUILD_WAIT_SECONDS
from app.config import limits, settings
from app.errors import NotFound, UserError
from app.sqlutil import RID, clean_names, listing, lit, qi, shorten, time_limit

log = logging.getLogger("auger")

PROSE_MAX_ROWS = 40  # a one-column sheet longer than this is a list of values, not a page of notes
PROSE_WORDS = 4  # a cell with this many words that ends like a sentence is one ...
PROSE_LONG = 8  # ... and so is a cell with this many words, however it ends
SENTENCE_ENDS = (".", "!", "?", ":", ";")
QUOTED_LINES = 5  # lines of a text sheet, titles or footnotes quoted in one note
REMARKS_PER_TABLE = 6  # things type detection found that are passed on per table
INFER_LIMIT_S = float(limits.TYPES_SECONDS)  # type detection of one table may take this long (AUGER_TYPES_SECONDS)
BUILD_BUDGET_S = _limits.BUILD_WAIT_SECONDS  # how long a drop keeps starting builds of its new tables, smallest first (AUGER_BUILD_WAIT_SECONDS)
RAW_ROWS_MAX = int(limits.RAW_ROWS_MAX)  # most rows one call of raw_preview returns from either end (AUGER_RAW_ROWS_MAX)
NAME_MAX = int(limits.FILE_NAME_CHARS)  # characters kept of a file's name (AUGER_FILE_NAME_CHARS)
STORED_MAX_BYTES = 150  # bytes kept of it in the name of the copy under files/
PASTE_NAME = "pasted cells"  # what a paste is called as a file
PASTE_TABLE = "pasted"  # ... and as a table
READS = "Reads .xlsx, .xls, .ods, .numbers, .csv, .tsv, .txt, .json and .parquet."
_SNIFF = 4096  # bytes from the start of a file that tell what cannot hold a table
_NOT_TEXT = (  # how pictures, archives and databases begin
    b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"\x1f\x8b", b"\xfd7zXZ\x00", b"7z\xbc\xaf\x27\x1c",
    b"Rar!\x1a\x07", b"SQLite format 3\x00",
)  # fmt: skip
LAYOUT_KEYS = ("sheet", "header_row", "first_row", "last_row", "encoding")
_BLOCK = 1 << 20  # bytes copied at a time
STALE_S = 3600.0  # a half-copied upload older than this belongs to no request any more
_INSERT_ROWS = 500  # rows per INSERT statement in load_rows


@dataclass
class _Staged:
    """One upload on disk under files/, not yet part of the case."""

    name: str  # the file's name as the user knows it
    path: Path
    size: int
    sha256: str
    pasted: bool = False
    table: str | None = None  # the name asked for its table (a paste); None = named after the file

    @property
    def said(self) -> str:
        """How a message names it."""
        return "What you pasted" if self.pasted else f'"{self.name}"'


@dataclass
class _Table:
    """A table about to be added: the settings of its source node and its automatic steps."""

    file: str  # the name of the file it comes from
    label: str  # how notes call it: "stores.xlsx", or "book.xlsx (Sales)" when the file gives several
    name: str  # what it will be called, before it is made unique
    params: dict
    steps: list[tuple[str, dict]]  # (op, params)
    rows: int  # rows of its sheet: small tables are built first


# ---------------------------------------------------------------- raw tables


def raw_table(file_id: str, sheet: int, encoding: str | None = None) -> str:
    """The qualified name of the raw table of one sheet: x.raw_<file id>_<sheet index>; read in an encoding picked in
    the import settings (a label of code_pages.options()), x.raw_<file id>_<sheet index>_e<its Python codec>."""
    if not (isinstance(file_id, str) and re.fullmatch(r"f\d+", file_id)) or type(sheet) is not int or sheet < 0:
        raise UserError("That file is not part of this EDA.", "Add the file again.")
    if encoding is None:
        return f"x.raw_{file_id}_{sheet}"
    codec = code_pages.codec(encoding)
    if codec is None:
        raise UserError(f"{encoding} is not an encoding this app reads.", f"Pick one of: {listing(code_pages.options())}.")
    return f"x.raw_{file_id}_{sheet}_e{re.sub(r'[^a-z0-9]', '_', codec.lower())}"


def _original(case: Case, file_id: str) -> Path | None:
    """The copy of a file kept under files/, or None when the case holds none (load_rows)."""
    kept = sorted(path for path in (case.dir / "files").glob(f"{file_id}_*") if path.is_file())
    return kept[0] if kept else None


def _read(cur: Any, file_id: str, path: Path, name: str, pasted: bool, include_hidden: bool = False, encoding: str | None = None) -> list[dict]:
    """Load an original into its raw tables; returns the reader's dict for each sheet. `encoding`: a text file read in
    that encoding, into the raw tables named for it (raw_table).

    All of it or nothing: the reader makes a raw table in several statements (it loads the cells,
    then drops and renumbers the columns without content), and a table that exists is trusted from
    then on. So the tables only appear once every one of them is complete - also when the app is
    stopped half way, or the reading fails."""
    cur.execute("BEGIN")
    try:
        if pasted:
            sheets = [readers.load_text(cur, path.read_bytes().decode("utf-8"), raw_table(file_id, 0))]
        else:
            sheets = readers.load_file(cur, path, name, lambda index: raw_table(file_id, index, encoding), include_hidden, encoding)
        cur.execute("COMMIT")
    except BaseException:
        try:
            cur.execute("ROLLBACK")
        except duckdb.Error:  # the failure ended the transaction already
            pass
        raise
    return sheets


def ensure_raw(case: Case, file_id: str, sheet: int, encoding: str | None = None) -> str:
    """The raw table of a sheet, e.g. "x.raw_f1_0". When the cache does not have it (the database
    was deleted, the case came from a zip, or the sheet is a hidden one that was skipped), the
    file is read again from its original under files/. UserError when that cannot be done.
    `encoding` (a source table's "encoding", picked in the import settings): the text file read in it."""
    entry = case.files.get(file_id) or {}
    if encoding is not None and not _is_text(entry):
        encoding = None  # only a text file is read in an encoding
    table = raw_table(file_id, sheet, encoding)
    exists = "SELECT 1 FROM duckdb_tables() WHERE schema_name = 'x' AND table_name = ?"
    with case.lock:
        if case.query(exists, [table[2:]])[1]:
            return table
        name = entry.get("name", "this file")
        info = next((listed for listed in entry.get("sheets") or [] if listed.get("index") == sheet), {})
        missing = UserError(f'The data of "{name}" is not loaded.', "Add the file to the EDA again.")
        empty = UserError(f'The sheet "{info.get("name", sheet)}" of "{name}" has no cells with content.')
        if "table" in info and info["table"] is None and not info.get("hidden"):  # known since the file came in
            raise UserError(info["error"]) if info.get("error") else empty
        path = _original(case, file_id)
        if path is None:
            raise missing
        hidden = info.get("hidden") or any(listed.get("hidden") and listed.get("table") for listed in entry.get("sheets") or [])
        try:
            with case.db() as cur:  # one reading brings back every sheet of the file that is in use
                sheets = _read(cur, file_id, path, name, bool(entry.get("pasted")), bool(hidden), encoding)
        except UserError as error:
            if error.code == "damaged":  # not the file's doing: the cache was thrown away, the next look reads the file
                raise
            raise missing from None
        except Exception:  # noqa: BLE001 - whatever stops the reading, the table says that its data is missing
            log.warning("case %s: %s could not be read again", case.id, path.name, exc_info=True)
            raise missing from None
        if not case.query(exists, [table[2:]])[1]:
            raise empty if any(found["index"] == sheet and not found.get("error") for found in sheets) else missing
        return table


def _is_text(entry: dict) -> bool:
    """True for a file read as text (not a workbook, Numbers, Parquet or JSON file, not pasted cells): it has an encoding."""
    return not entry.get("pasted") and any((sheet.get("receipt") or {}).get("encoding") for sheet in entry.get("sheets") or [])


def load_rows(case: Case, filename: str, rows: Sequence[Sequence[Any]], sheet_name: str | None = None) -> str:
    """Register `filename` in the case's files registry and store `rows` as its only sheet.

    `rows` are lists of text or None, one per row of the sheet (the header row included, if there
    is one); short rows are padded with blanks. Returns the new file id.
    """
    width = max((len(row) for row in rows), default=0) or 1
    table = [[None if v is None else str(v) for v in row] + [None] * (width - len(row)) for row in rows]
    payload = orjson.dumps(table)
    sheet = {"index": 0, "name": sheet_name or "Sheet1", "rows": len(table), "cols": width}
    entry = {"name": filename, "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest(), "sheets": [sheet]}

    def register(registry: dict) -> str:
        file_id = case.next_id(registry, "file")
        registry["files"][file_id] = {"id": file_id, **entry}
        return file_id

    with case.db() as cur:
        file_id = case.update_files(register)
        target = raw_table(file_id, 0)
        columns = ", ".join(f"{qi(f'c{i + 1}')} VARCHAR" for i in range(width))
        cur.execute(f"CREATE OR REPLACE TABLE {target} ({columns}, {RID} BIGINT)")
        for start in range(0, len(table), _INSERT_ROWS):
            values = ", ".join(
                f"({', '.join(lit(v) for v in row)}, {start + offset + 1})"
                for offset, row in enumerate(table[start : start + _INSERT_ROWS])
            )
            cur.execute(f"INSERT INTO {target} VALUES {values}")
    return file_id


# ---------------------------------------------------------------- uploads onto the disk


def _cut(text: str, limit: int) -> str:
    """`text` shortened to at most `limit` bytes of UTF-8."""
    while len(text.encode("utf-8", "replace")) > limit:
        text = text[:-1]
    return text


def _file_name(raw: Any) -> str:
    """The name of an upload as it is shown: no folders, one line, nothing unprintable, and its
    accents written the way a keyboard writes them (a Mac may hand over "e" + accent as two
    characters, and a table named so could not be found by typing its name)."""
    name = unicodedata.normalize("NFC", str(raw or "")).replace("\\", "/").rsplit("/", 1)[-1]
    name = " ".join("".join(ch if ch.isprintable() else " " for ch in name).split())
    stem, dot, ending = name.rpartition(".")
    if len(name) > NAME_MAX and dot and len(ending) <= 10:
        name = f"{stem[: NAME_MAX - len(ending) - 1]}.{ending}"
    return name[:NAME_MAX] or "file"


def _stored_name(file_id: str, name: str) -> str:
    """The name of a file's copy under files/: its id, then its own name made safe for any disk."""
    safe = re.sub(r"[^\w.()-]+", "_", name).strip("._") or "file"
    stem, dot, ending = safe.rpartition(".")
    if dot and stem and len(ending) <= 10:
        safe = f"{_cut(stem, STORED_MAX_BYTES)}.{_cut(ending, 40)}"
    else:
        safe = _cut(safe, STORED_MAX_BYTES)
    if safe.lower().endswith(".tmp"):  # that ending marks files in the making, which an export leaves out
        safe += "_"
    return f"{file_id}_{safe}"


def _stage(case: Case, name: str, source: BinaryIO, pasted: bool = False, table: str | None = None) -> _Staged:
    """Copy an upload into files/ under a temporary name, a block at a time, measuring it on the way."""
    item = _Staged(name, Path(), 0, "", pasted, table)
    limit = settings.MAX_UPLOAD_MB * 1024 * 1024
    folder = case.dir / "files"
    folder.mkdir(parents=True, exist_ok=True)
    for stale in folder.glob(".incoming-*.tmp"):  # what an upload left that was cut off (the app was stopped half way)
        try:
            if time.time() - stale.stat().st_mtime > STALE_S:
                stale.unlink(missing_ok=True)
        except OSError:  # another drop took its own file away meanwhile
            continue
    handle, temp = tempfile.mkstemp(dir=folder, prefix=".incoming-", suffix=".tmp")
    digest, size = hashlib.sha256(), 0
    try:
        with os.fdopen(handle, "wb") as out:
            while block := source.read(_BLOCK):
                size += len(block)
                if size > limit:
                    raise UserError(
                        f"{item.said} is over {settings.MAX_UPLOAD_MB:,} MB (AUGER_MAX_UPLOAD_MB).",
                        None,
                    )
                digest.update(block)
                out.write(block)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    item.path, item.size, item.sha256 = Path(temp), size, digest.hexdigest()
    return item


# ---------------------------------------------------------------- one file: sheets, tables, notes


def _quoted(lines: Sequence[str]) -> str:
    """The first few lines in quotes, for a note."""
    shown = " ".join(f'"{shorten(line, 200)}"' for line in lines[:QUOTED_LINES])
    more = len(lines) - QUOTED_LINES
    return f"{shown} +{more:,}" if more > 0 else shown


def _prose(cur: Any, sheet: dict) -> list[str] | None:
    """The lines of a sheet that is text rather than a table, else None: one column, few rows, and
    most of them sentences. A list of names or addresses has several words per cell too, but its
    cells neither end like sentences nor run that long."""
    if sheet["table"] is None or sheet["cols"] != 1 or sheet["rows"] > PROSE_MAX_ROWS:
        return None
    lines = [row[1] or "" for row in readers.raw_rows(cur, sheet["table"], PROSE_MAX_ROWS)]
    words = [(len(line.split()), line.rstrip().endswith(SENTENCE_ENDS)) for line in lines]
    sentences = sum(count >= PROSE_LONG or (count >= PROSE_WORDS and ends) for count, ends in words)
    return lines if lines and sentences * 5 >= len(lines) * 3 else None


def _garbled(head: bytes) -> bool:
    """True for the start of a file that is no text at all (a picture, a program, an archive): more
    than one byte in twenty is a control character that text does not use."""
    return sum(byte < 9 or 13 < byte < 32 for byte in head) * 20 > len(head)


def _why_nothing(item: _Staged, sheets: list[dict], prose: dict[int, list[str]]) -> UserError:
    """Why an upload that was read gave no table."""
    if prose:
        way_out = "If it is a list of values after all, give it a second column (a number per row will do) and add it again."
        return UserError(f"{item.said} is text, not a table, so there was nothing to add.", way_out)
    broken = [sheet["error"] for sheet in sheets if sheet.get("error")]
    if broken:
        return UserError(f"{item.said} could not be read.", broken[0])
    if any(sheet["receipt"]["rejected_rows"] for sheet in sheets):  # the limit each line went over, with its size (G12)
        hit = [found for sheet in sheets for found in sheet["receipt"].get("rejected_limits") or []]
        if hit:
            return UserError(f"{item.said}: no row read: {readers.over_limits(hit)}.")
        lines = sum(sheet["receipt"]["rejected_rows"] for sheet in sheets)
        return UserError(f"{item.said}: no row read: {lines:,} {'line' if lines == 1 else 'lines'} unreadable.")
    return UserError(f"{item.said} is empty: there are no cells with content in it.")


def _remarks(label: str, found: list[dict]) -> list[str]:
    """What type detection found that the user should hear once: everything that can change a
    number or needs a decision, and cells that were read as blank."""
    worth = [note["text"] for note in found if note["level"] in ("red", "amber") or note["kind"] == "stray_cells"]
    lines = [f"{label}: {text}" for text in worth[:REMARKS_PER_TABLE]]
    more = len(worth) - REMARKS_PER_TABLE
    if more > 0:
        lines.append(f"{label}: +{more:,} column notes")
    return lines


def _totals_label(cur: Any, table: str, rid: int) -> str:
    """What the totals row calls itself ("TOTAL", "Grand total"), or "totals"."""
    found = cur.execute(f"SELECT * EXCLUDE ({qi(RID)}) FROM {table} WHERE {qi(RID)} = {int(rid)}").fetchone() or ()
    first = next((cell.strip() for cell in found if cell and cell.strip()), "")
    return first if 0 < len(first) <= 24 and not any(ch.isdigit() for ch in first) else "totals"


def _auto_steps(case: Case, cur: Any, params: dict, sheet: dict, label: str, notes: list[str]) -> list[tuple[str, dict]]:
    """The automatic steps for a source table with these settings, as (op, params) in the order they run.
    `sheet` is the registry's dict of the sheet it reads: its totals row, and the delimiter of a text file."""
    totals_rid = sheet.get("totals_rid")
    found: list[tuple[str, dict]] = []
    source = nodes.base_sql({"kind": "source", "params": params}, nodes.NodeCtx(case, cur, []))
    first, last, header = params["first_row"], params["last_row"], params["header_row"]
    raw = ensure_raw(case, params["file_id"], params["sheet"], params.get("encoding"))
    gone = _repeated_headers(cur, raw, params, label, notes)  # rows repeating the header (agent readers, G02)
    if totals_rid is not None and totals_rid >= first and (last is None or totals_rid <= last) and totals_rid != header:
        gone.append(totals_rid)
        word = _totals_label(cur, raw, totals_rid)
        notes.append(f"{label}: totals row {totals_rid:,}{'' if word == 'totals' else f' ({word})'} removed")
    if gone:  # one Delete rows step: the totals row and the rows repeating the header
        rids = [str(rid) for rid in sorted(set(gone))]
        found.append(("delete_rows", {"rids": rids}))
        source = f"SELECT * FROM ({source}) WHERE {qi(RID)} NOT IN ({', '.join(lit(rid) for rid in rids)})"
    names = [name for name in params["columns"] if name is not None]
    seconds = float(limits.TYPES_SECONDS)
    try:
        with time_limit(cur, seconds):
            read = infer.infer_types(
                cur, source, names, delimiter=sheet.get("receipt", {}).get("delimiter"),
                declared=declared.of_table(sheet, params),  # the types the file itself declares (agent infer, G08)
            )  # fmt: skip
    except duckdb.InterruptException:
        log.warning("case %s: the types of %s took longer than %s s", case.id, label, seconds)
        notes.append(f"{label}: all columns text, types over {seconds:,.0f} s (AUGER_TYPES_SECONDS)")
        return found
    except Exception:  # noqa: BLE001 - a table whose types cannot be worked out is still a table
        log.warning("case %s: the types of %s could not be worked out", case.id, label, exc_info=True)
        notes.append(f"{label}: all columns text, types not read")
        return found
    types = {name: spec for name, spec in read["types"].items() if spec != {"to": "text"}}
    if types:
        found.append(("set_types", {"columns": types}))
    if read["tidy"]:
        found.append(("text", {"cols": read["tidy"], "fn": "clean"}))
    notes.extend(_remarks(label, read["notes"]))
    return found


def _repeated_headers(cur: Any, raw: str, params: dict, label: str, notes: list[str]) -> list[int]:
    """The rows of a source table's data that repeat its header (app/header_repeats.py), said in one note; at most
    AUGER_HEADER_REPEATS_MAX, and the note says so when there were more."""
    try:
        rids = header_repeats.find(cur, raw, params["header_row"], params["first_row"], params["last_row"], params["columns"])
    except duckdb.Error:  # an odd raw table must not cost the table
        log.warning("the repeated header rows of %s could not be looked for", label, exc_info=True)
        return []
    most = int(limits.HEADER_REPEATS_MAX)
    if len(rids) > most:
        notes.append(f"{label}: header repeated over {most:,} times; first {most:,} removed (AUGER_HEADER_REPEATS_MAX)")
        return rids[:most]
    if rids:
        notes.append(f"{label}: {len(rids):,} repeated header {'row' if len(rids) == 1 else 'rows'} removed")
    return rids


def _layout_notes(label: str, sheet: dict) -> list[str]:
    """What the reader made of the rows around the table, said once."""
    notes = []
    guess, titles, footnotes = sheet["guess"], sheet["titles"], sheet["footnotes"]
    above = f"; skipped above: {_quoted(titles)}" if titles else ""
    if guess["header_row"] is None:
        looked = sheet.get("header_rows_looked_at")
        where = f" in first {looked:,} rows (AUGER_HEADER_ROWS)" if looked and looked >= int(limits.HEADER_ROWS) else ""
        notes.append(f"{label}: no header row{where}{above}")
    elif titles or guess["header_row"] > 1:
        notes.append(f"{label}: header row {guess['header_row']:,}{above}")
    if footnotes:
        notes.append(f"{label}: {len(footnotes):,} footnote {'line' if len(footnotes) == 1 else 'lines'} skipped: {_quoted(footnotes)}")
    return notes + [f"{label}: {warning}" for warning in sheet["warnings"]]


def _take(case: Case, file_id: str, item: _Staged, notes: list[str]) -> tuple[dict, list[_Table]]:
    """Make a staged upload part of the case: its copy under files/, its raw tables, its registry
    entry and the tables it gives. UserError when it gives none."""
    stored = case.dir / "files" / _stored_name(file_id, item.name)
    os.replace(item.path, stored)
    said: list[str] = []
    with open(stored, "rb") as handle:
        head = handle.read(_SNIFF)
    no_table = UserError(f"{item.said} is not a spreadsheet or a text file.", READS)
    if head.startswith(b"%PDF") and not item.pasted:
        way_out = f"{READS} Copy the table out of it into a spreadsheet, or paste its cells."
        raise UserError(f"{item.said} is a PDF, not a table.", way_out)
    if head.startswith(_NOT_TEXT) and not item.pasted:
        raise no_table
    with case.db() as cur:
        sheets = _read(cur, file_id, stored, item.name, item.pasted)
        encoding = next((sheet["receipt"]["encoding"] for sheet in sheets if sheet["receipt"].get("encoding")), None)
        if encoding not in (None, *code_pages.UNICODE) and _garbled(head):  # a code page was the reader's last resort
            raise no_table
        if encoding not in (None, "UTF-8") and not item.pasted:  # one line naming the encoding (agent readers, G01)
            said.append(f"{item.name}: encoding {encoding}")
        if item.pasted and (sheets[0]["rows"], sheets[0]["cols"]) == (1, 1):  # a word or a number copied for something else
            way_out = "Copy the cells of a table together with the row that names its columns."
            raise UserError(f"{item.said} is a single cell, not a table.", way_out)
        prose = {sheet["index"]: lines for sheet in sheets if (lines := _prose(cur, sheet)) is not None}
        usable = [sheet for sheet in sheets if sheet["table"] is not None and sheet["index"] not in prose]
        if not usable and any(sheet["hidden"] and sheet["table"] is None for sheet in sheets):
            sheets = _read(cur, file_id, stored, item.name, item.pasted, include_hidden=True)
            prose = {sheet["index"]: lines for sheet in sheets if (lines := _prose(cur, sheet)) is not None}
            usable = [sheet for sheet in sheets if sheet["table"] is not None and sheet["index"] not in prose]
            if usable:
                said.append(f"{item.name}: hidden sheets read (no table in the visible ones)")
        if not usable:
            raise _why_nothing(item, sheets, prose)
        stem = PurePosixPath(item.name).stem or item.name
        tables = []
        for sheet in usable:
            several = len(usable) > 1
            label = f"{item.name} ({sheet['name']})" if several else item.name
            guess = sheet["guess"]
            params = {
                "file_id": file_id, "sheet": sheet["index"], "header_row": guess["header_row"],
                "first_row": guess["first_row"], "last_row": guess["last_row"], "columns": clean_names(guess["columns"]),
            }  # fmt: skip
            said.extend(_layout_notes(label, sheet))
            auto = _auto_steps(case, cur, params, sheet, label, said)
            name = item.table or (f"{stem} {sheet['name']}" if several else stem)
            tables.append(_Table(item.name, label, name, params, auto, sheet["rows"]))
            for block in sheet.get("blocks") or []:  # the other blocks of the sheet, each a table of its own
                called = block["name"] or f"{sheet['name']} - {block['number']}"
                part = {**sheet, **{key: block[key] for key in ("guess", "titles", "footnotes", "totals_rid", "warnings")}}
                guess = block["guess"]
                params = {
                    "file_id": file_id, "sheet": sheet["index"], "header_row": guess["header_row"],
                    "first_row": guess["first_row"], "last_row": guess["last_row"], "columns": clean_names(guess["columns"]),
                }  # fmt: skip
                label = f"{item.name} ({called})"
                said.extend(_layout_notes(label, part))
                auto = _auto_steps(case, cur, params, part, label, said)
                name = f"{item.table} - {block['number']}" if item.table else called
                tables.append(_Table(item.name, label, name, params, auto, block["rows"]))
        skipped = [sheet["name"] for sheet in sheets if sheet["hidden"] and sheet["table"] is None]
        if skipped:
            said.append(f"{item.name}: hidden {'sheet' if len(skipped) == 1 else 'sheets'} skipped: {listing(skipped)}")
        for sheet in sheets:
            if sheet.get("error"):
                log.warning("case %s: %s, sheet %s: %s", case.id, item.name, sheet["name"], sheet.get("detail"))
                said.append(f"{item.name}: {sheet['error']}")
        for sheet in sheets:
            lines = prose.get(sheet["index"])
            if lines:
                said.append(f'{item.name}: text sheet "{sheet["name"]}" skipped: {_quoted(lines)}')
                for other in usable:  # shown wherever the titles and footnotes of the tables are
                    other["footnotes"] = [*other["footnotes"], *(f"{sheet['name']}: {shorten(line, 500)}" for line in lines)]
    entry = {"id": file_id, "name": item.name, "size": item.size, "sha256": item.sha256, "sheets": sheets}
    if item.pasted:
        entry["pasted"] = True
    notes.extend(said)
    return entry, tables


def _forget(case: Case, file_id: str) -> None:
    """Remove what a file that was not added left behind: its raw tables and its copy under files/."""
    with case.db() as cur:
        names = "SELECT table_name FROM duckdb_tables() WHERE schema_name = 'x' AND starts_with(table_name, ?)"
        for (name,) in cur.execute(names, [f"raw_{file_id}_"]).fetchall():
            cur.execute(f"DROP TABLE IF EXISTS x.{qi(name)}")
    for path in (case.dir / "files").glob(f"{file_id}_*"):
        path.unlink(missing_ok=True)


# ---------------------------------------------------------------- one drop: one commit


def _new_step(case: Case, recipe: dict, op: str, params: dict) -> dict:
    return {"id": case.next_id(recipe, "step"), "op": op, "params": params, "auto": True, "enabled": True}


def _drop_failing(case: Case, recipe: dict, nid: str, label: str, notes: list[str]) -> None:
    """Leave out the automatic steps that do not work on their table: nothing the app added by
    itself may be the reason a table shows an error."""
    node = recipe["nodes"][nid]
    for step in [step for step in node["steps"] if step.get("auto")]:
        try:
            engine.check_step(case, recipe, nid, step["id"])
        except UserError:
            node["steps"].remove(step)
            notes.append(f'{label}: step "{steps.describe(step)}" left out (fails here)')


def _build_small_first(case: Case, sizes: dict[str, int]) -> None:
    """Build the new tables ({node id: rows of its sheet}), the small ones first, for as long as
    the budget lasts: a large file never keeps the small tables of its drop from being ready in
    the answer."""
    deadline = time.monotonic() + BUILD_BUDGET_S
    for nid in sorted(sizes, key=sizes.get):
        if time.monotonic() >= deadline:
            break
        engine.node_status(case, nid)


def _place(case: Case, recipe: dict, table: _Table) -> str:
    """Add a table with its automatic steps to a recipe that is being changed; returns its node id."""
    params = nodes.clean_params(case, recipe, "source", [], table.params)[1]
    nid = case.next_id(recipe, "node")
    node = {"id": nid, "name": nodes.unique_table_name(recipe, table.name), "kind": "source", "inputs": []}
    auto = [_new_step(case, recipe, op, values) for op, values in table.steps]
    recipe["nodes"][nid] = {**node, "params": params, "steps": auto, "pos": None, "note": ""}
    return nid


def _try_out(case: Case, tables: list[_Table], notes: list[str], failed: list[dict]) -> list[_Table]:
    """The tables that can be added, each left with the automatic steps that work on it. They are
    tried on a copy of the recipe, so the commit that follows holds what works and nothing else."""
    trial = orjson.loads(orjson.dumps(case.recipe))
    good = []
    for table in tables:
        before = orjson.dumps(trial)
        try:
            nid = _place(case, trial, table)
            validate_graph(trial)  # before the engine walks the graph
            engine.check_node(case, trial, nid)
        except UserError as exc:
            trial = orjson.loads(before)
            failed.append({"name": table.file, "message": exc.sentence()})
            continue
        _drop_failing(case, trial, nid, table.label, notes)
        table.steps = [(step["op"], step["params"]) for step in trial["nodes"][nid]["steps"]]
        good.append(table)
    return good


def _ingest(case: Case, staged: list[_Staged], failed: list[dict]) -> dict:
    """Take the staged uploads of one drop into the case: each file on its own, then one commit."""
    notes: list[str] = []
    added: list[str] = []
    if not staged:
        return {"added": added, "notes": notes, "failed": failed}
    with case.lock:
        ids = case.update_files(lambda registry: [case.next_id(registry, "file") for _ in staged])  # ids are never reused
        entries: dict[str, dict] = {}
        tables: list[_Table] = []
        for file_id, item in zip(ids, staged):
            try:
                entry, found = _take(case, file_id, item, notes)
            except UserError as exc:
                _forget(case, file_id)
                if item.pasted:
                    raise  # a paste is one table: why it gave none is the answer
                failed.append({"name": item.name, "message": exc.sentence()})
            except Exception:  # noqa: BLE001 - one file that cannot be read never holds up the others
                log.exception("case %s: %s could not be added", case.id, item.name)
                hint = "" if item.pasted else " Open it, save it again as .xlsx or .csv and add that file."
                failed.append({"name": item.name, "message": f"{item.said} could not be read.{hint}"})
                _forget(case, file_id)
            else:
                entries[file_id] = entry
                tables.extend(found)
        if entries:
            case.update_files(lambda registry: registry["files"].update(entries))
            tables = _try_out(case, tables, notes, failed)
            used = {table.params["file_id"] for table in tables}
            unused = [file_id for file_id in entries if file_id not in used]
            if unused:  # nothing is kept of a file that gives no table
                case.update_files(lambda registry: [registry["files"].pop(file_id) for file_id in unused])
                for file_id in unused:
                    _forget(case, file_id)
        if tables:

            def mutate(recipe: dict) -> list[str]:
                made = [_place(case, recipe, table) for table in tables]
                nodes.relink_queries(recipe)  # a query may have been waiting for a table of one of these names
                return made

            added = case.commit(f"Added {listing(list(dict.fromkeys(table.file for table in tables)))}", mutate)
            _build_small_first(case, {nid: table.rows for nid, table in zip(added, tables)})
    return {"added": added, "notes": notes, "failed": failed}


def add_files(case: Case, uploads: Sequence[tuple[Any, BinaryIO]]) -> dict:
    """Add the files of one drop to the case (see the module docstring)."""
    if not uploads:
        raise UserError("There is no file to add.", "Drop one or more spreadsheets or CSV files.")
    staged: list[_Staged] = []
    failed: list[dict] = []
    shortened: list[str] = []
    try:
        for raw_name, source in uploads:
            name = _file_name(raw_name)
            if len(" ".join(unicodedata.normalize("NFC", str(raw_name or "")).replace("\\", "/").rsplit("/", 1)[-1].split())) > NAME_MAX:
                shortened.append(name)
            try:
                staged.append(_stage(case, name, source))
            except UserError as exc:
                failed.append({"name": name, "message": exc.sentence()})
            except OSError:
                log.exception("case %s: %s could not be saved", case.id, name)
                failed.append({"name": name, "message": f'"{name}" could not be saved on this computer. The disk may be full.'})
        result = _ingest(case, staged, failed)
        result["notes"] = [
            *(f"{name}: the file name was shortened to {NAME_MAX:,} characters (AUGER_FILE_NAME_CHARS)." for name in shortened),
            *result["notes"],
        ]
        return result
    finally:
        for item in staged:  # whatever was not taken into the case
            item.path.unlink(missing_ok=True)


def add_paste(case: Case, text: Any, name: Any = None) -> dict:
    """Add cells copied from a spreadsheet as a table (see the module docstring)."""
    if not isinstance(text, str) or not text.strip():
        raise UserError("There is nothing to paste.")
    table = PASTE_TABLE if name in (None, "") else check_table_name(name)
    shown = PASTE_NAME if name in (None, "") else table
    item = _stage(case, shown, io.BytesIO(text.encode("utf-8", "replace")), pasted=True, table=table)  # half a character pair becomes "?"
    try:
        result = _ingest(case, [item], [])
    finally:
        item.path.unlink(missing_ok=True)
    if result["failed"]:
        raise UserError(result["failed"][0]["message"])
    return result


# ---------------------------------------------------------------- import settings


def _listed(case: Case, file_id: Any) -> dict:
    entry = case.files.get(file_id) if isinstance(file_id, str) else None
    if entry is None:
        raise NotFound("That file is not part of this EDA.", "Add the file again.")
    return entry


def _sheet(entry: dict, index: Any) -> dict:
    """The registry's record of one sheet of a file."""
    found = next((sheet for sheet in entry.get("sheets") or [] if type(index) is int and sheet.get("index") == index), None)
    if found is None:
        raise UserError(f'"{entry.get("name")}" has no sheet number {index}.')
    return found


def _letters(cur: Any, table: str) -> list[str]:
    """The spreadsheet letter of every column of a raw table: where the column stood in its file
    (A, B, ... Z, AA). app.readers leaves out the columns without content and keeps the places of
    the others in the table's comment; a table without that note has its columns in file order."""
    width = len(cur.execute(f"DESCRIBE {table}").fetchall()) - 1
    found = cur.execute("SELECT comment FROM duckdb_tables() WHERE schema_name = 'x' AND table_name = ?", [table[2:]]).fetchone()
    try:
        note = orjson.loads(found[0]) if found and found[0] else {}
    except orjson.JSONDecodeError:
        note = {}
    places = note.get("cols") if isinstance(note, dict) else None
    if not (isinstance(places, list) and len(places) == width and all(type(place) is int and place > 0 for place in places)):
        places = list(range(1, width + 1))
    letters = []
    for place in places:
        text = ""
        while place > 0:
            place, rest = divmod(place - 1, 26)
            text = chr(65 + rest) + text
        letters.append(text)
    return letters


def raw_preview(
    case: Case, file_id: str, sheet: int | None = None, limit: int = 60, tail: int = 20, lane: str | None = None, encoding: str | None = None
) -> dict:
    """The raw rows of a sheet for the import settings dialog (see the module docstring). `encoding`: a text file's
    rows read in that encoding (one of "encodings"), with the reader's guess for them; "encoding" says which is shown."""
    entry = _listed(case, file_id)
    if sheet is None:
        listed = entry.get("sheets") or [{"index": 0}]
        sheet = next((item["index"] for item in listed if item.get("table")), listed[0]["index"])
    info = _sheet(entry, sheet)
    picked = _picked_encoding(entry, info, encoding)
    limit, tail = (max(0, min(int(count), RAW_ROWS_MAX)) for count in (limit, tail))
    rid = qi(RID)
    with case.db(lane) as cur:  # the lane first: a newer call on it stops the statements below at once ...
        table = ensure_raw(case, file_id, sheet, picked)  # ... but never the reading of a file, which has a cursor of its own
        rows = readers.raw_rows(cur, table, limit)
        n_rows = cur.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        after = rows[-1][0] if rows else 0
        last = readers.rows_by_rid(cur, table, f"* EXCLUDE ({rid})", f"{rid} > {int(after)}", True, tail)[::-1]
        letters = _letters(cur, table)
        own = picked is None and info.get("table") and info.get("guess")
        guess = info["guess"] if own else readers.detect_layout(cur, table)
    found = {"sheet": sheet, "rows": rows, "tail": [list(row) for row in reversed(last)], "n_rows": n_rows}
    shown = {"encoding": picked or (info.get("receipt") or {}).get("encoding"), "encodings": code_pages.options() if _is_text(entry) else []}
    return {**found, "n_cols": len(letters), "letters": letters, "guess": guess, **shown}


def _picked_encoding(entry: dict, info: dict, encoding: Any) -> str | None:
    """The encoding a text file is to be read in, picked in the import settings; None when it is the one the reader
    found (or nothing was picked). UserError for an encoding this app does not read, or for a file that is no text."""
    if encoding is None or encoding == (info.get("receipt") or {}).get("encoding"):
        return None
    return nodes._source_encoding(entry, encoding)


def _read_in(case: Case, entry: dict, index: int, encoding: str) -> dict:
    """What the reader finds in sheet `index` of a text file read in `encoding` (its raw tables made on the way)."""
    path = _original(case, entry["id"])
    if path is None:
        raise UserError(f'The data of "{entry.get("name")}" is not loaded.', "Add the file to the EDA again.")
    with case.db() as cur:
        sheets = _read(cur, entry["id"], path, entry["name"], False, False, encoding)
    found = next((sheet for sheet in sheets if sheet["index"] == index), None)
    if found is None or found["table"] is None:
        raise UserError(f'"{entry["name"]}" read as {encoding} has no cells with content.')
    return found


def _row_number(value: Any, what: str) -> int | None:
    if value is not None and (type(value) is not int or value < 1):
        raise UserError(f"The {what} must be a row number, 1 or higher.")
    return value


def _read_hidden(case: Case, entry: dict, index: int) -> dict:
    """Read a hidden sheet that was skipped when its file came in; returns what the reader found."""
    path = _original(case, entry["id"])
    if path is None:
        raise UserError(f'The data of "{entry.get("name")}" is not loaded.', "Add the file to the EDA again.")
    with case.db() as cur:
        sheets = _read(cur, entry["id"], path, entry["name"], False, include_hidden=True)
    found = next((sheet for sheet in sheets if sheet["index"] == index), None)
    if found is None or found["table"] is None:
        name = found["name"] if found else index
        raise UserError(f'The sheet "{name}" of "{entry["name"]}" has no cells with content, so there is nothing to read.')
    return found


def _header_names(case: Case, table: str, header: int | None, guess: dict) -> list[str | None]:
    """One name per raw column for a header row the user picked: the cells of that row, and for a
    cell that says nothing "Column C", after the letter the column has in the file (the names the
    reader gives when it finds no header). A column the reader left out stays out unless the row
    names it."""
    with case.db() as cur:
        letters = _letters(cur, table)
        cells: Sequence[Any] = [None] * len(letters)
        if header is not None:
            found = cur.execute(f"SELECT * EXCLUDE ({qi(RID)}) FROM {table} WHERE {qi(RID)} = {int(header)}").fetchone()
            if found is None:
                nothing = f"Row {header:,} has no cells with content, so it cannot hold the column names."
                raise UserError(nothing, "Pick a row that has the names in it.")
            cells = found
    said = [(cell or "").strip(typeparse.WHITE) for cell in cells]
    left_out = [name is None for name in guess.get("columns") or []]
    left_out += [False] * (len(letters) - len(left_out))
    return [None if out and not text else text or f"Column {letter}" for text, out, letter in zip(said, left_out, letters)]


def _layout_params(case: Case, old: dict, info: dict, table: str, changes: dict, encoding: str | None = None) -> dict:
    """The settings of a source table after `changes` to its layout, checked and tidied. Another encoding reads other
    names: like another sheet, the columns are named again."""
    sheet, guess = info["index"], info.get("guess") or {}
    same = sheet == old["sheet"] and encoding == old.get("encoding")
    base = old if same else {key: guess.get(key) for key in ("header_row", "first_row", "last_row")}
    header = _row_number(changes.get("header_row", base["header_row"]), "header row")
    if "first_row" in changes:
        first = changes["first_row"]
    elif header == base["header_row"]:
        first = base["first_row"] or (header or 0) + 1
    elif header is None:  # the row that held the names is data now
        first = min(row for row in (base["header_row"], base["first_row"]) if row)
    elif header == guess.get("header_row") and guess.get("first_row"):
        first = guess["first_row"]  # the reader knows how many rows the names take
    else:
        first = header + 1
    if same and header == old["header_row"]:
        columns = old["columns"]  # only the rows change: the columns keep the names they have
    elif guess.get("columns") and header == guess.get("header_row"):
        columns = guess["columns"]  # the reader's names: merged cells, two header rows and units are worked in
    else:
        columns = _header_names(case, table, header, guess)
    params = {"file_id": old["file_id"], "sheet": sheet, "header_row": header, "first_row": first}
    params.update(last_row=changes.get("last_row", base["last_row"]), columns=columns)
    if encoding is not None:
        params["encoding"] = encoding
    return nodes.clean_params(case, case.recipe, "source", [], params)[1]


def _replace_auto(old: list[dict], fresh: list[dict]) -> list[dict]:
    """The steps of a table with its automatic steps made again. Each new one takes the place of
    the old automatic step of its kind, switched on or off as that one was; one that had none goes
    right after the new step that runs before it, or in front. Old automatic steps without a
    successor go. Steps the user added or edited stay where they are and as they are. That
    includes a delete_rows step the user's own deletions joined (app.steps takes "auto" off it):
    a new automatic deletion of rows that such a step already names is left out, so the totals
    row stays the business of the step the user can switch on and off."""
    by_hand = {str(rid) for step in old if step["op"] == "delete_rows" and not step.get("auto") for rid in step["params"]["rids"]}
    fresh = [step for step in fresh if step["op"] != "delete_rows" or not {str(rid) for rid in step["params"]["rids"]} <= by_hand]
    made = {step["op"]: step for step in fresh}
    result: list[dict] = []
    for step in old:
        if not step.get("auto"):
            result.append(step)
        elif step["op"] in made:
            result.append({**made.pop(step["op"]), "enabled": step.get("enabled", True)})
    at = 0
    for step in fresh:
        found = next((index for index, other in enumerate(result) if other["id"] == step["id"]), None)
        if found is None:
            result.insert(at, step)
            found = at
        at = found + 1
    return result


def set_layout(case: Case, nid: str, changes: Any) -> dict:
    """Change where a table read from a file finds its sheet, header row and data rows (see the module docstring)."""
    if not isinstance(changes, dict) or set(changes) - set(LAYOUT_KEYS):
        raise UserError("The import settings are the sheet, the header row, the first row, the last row and the encoding.")
    with case.lock:
        node = nodes.get_node(case.recipe, nid)
        if node["kind"] != "source":
            raise UserError(f'"{node["name"]}" is not read from a file, so it has no import settings.')
        old = node["params"]
        entry = _listed(case, old["file_id"])
        info = _sheet(entry, changes.get("sheet", old["sheet"]))
        encoding = _picked_encoding(entry, info, changes.get("encoding", old.get("encoding")))  # agent readers (G01)
        opened = None
        if info.get("hidden") and info.get("table") is None:
            info = opened = _read_hidden(case, entry, info["index"])
        if encoding is not None:  # the file read in the encoding picked: its own guess, totals row and receipt
            info = _read_in(case, entry, info["index"], encoding)
        table = ensure_raw(case, entry["id"], info["index"], encoding)
        params = _layout_params(case, old, info, table, changes, encoding)
        notes: list[str] = []
        if params == old:
            return {"notes": notes}
        with case.db() as cur:
            auto = _auto_steps(case, cur, params, info, node["name"], notes)

        def mutate(recipe: dict) -> None:
            target = recipe["nodes"][nid]
            target["params"] = params
            target["steps"] = _replace_auto(target["steps"], [_new_step(case, recipe, op, values) for op, values in auto])
            validate_graph(recipe)  # before the engine walks the graph
            engine.check_node(case, recipe, nid)
            engine.follow_renames(case, recipe, nid)  # other names for its columns: what uses them follows
            _drop_failing(case, recipe, nid, node["name"], notes)

        case.commit(f"{node['name']}: Changed the import settings", mutate)
        if opened is not None:  # the registry says what the reader found in a sheet, as for the sheets read at the drop

            def keep(registry: dict) -> None:
                record = registry["files"][entry["id"]]
                record["sheets"] = [opened if sheet.get("index") == opened["index"] else sheet for sheet in record["sheets"]]

            case.update_files(keep)
        return {"notes": notes}
