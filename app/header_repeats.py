"""Rows that repeat the header inside the data (agent readers, 2026-11-18; generality-blind G02).

Logs glued together, a report printed page by page and pasted into one sheet, an export that writes the column names
again every so many rows: the header comes back between the data rows. Such a row is no data: its number and date
cells would be read as blanks, and its text cells would turn up as one more value in every group and filter.

A row repeats the header when, in every column the table keeps, its cell is the cell of one row of the header (the
header row, or a row of names or units under it before the first data row), compared the way column names are made:
white space at both ends dropped, every run of white space one space, composed (NFC). A header of fewer than two
filled cells is not looked for: one cell equal to a column's name may well be a value of that column. A row that
equals the header in some cells only is data and stays.

app/readers.py counts such rows in the receipt ("+ 7 repeated header"); app/ingest.py removes them with the
automatic Delete rows step, together with a totals row.

    normal(cell) -> str | None
    find(cur, table, header_row, first_row, last_row, columns) -> list[int]
        The __rid of the rows from first_row to last_row (None: to the end) of the raw table `table` that repeat a row
        of the header (header_row and the rows under it before first_row, three at most) in every column whose entry
        in `columns` is not None, in order. At most AUGER_HEADER_REPEATS_MAX + 1 are returned: the caller says so when
        more than the limit were found.
"""

from __future__ import annotations

import unicodedata
from typing import Any

from app.config import limits
from app.sqlutil import RID, lit, qi
from app.typeparse import WHITE

_PREFILTER = 16  # header cells the database checks before Python compares whole rows
_LAYERS = 3  # rows of a header: the names, a second row of names, a row of units (app/readers.py finds no more)


def normal(cell: Any) -> str | None:
    """A cell as a column name is made from it; None when nothing is left."""
    if cell is None:
        return None
    text = " ".join(unicodedata.normalize("NFC", str(cell)).strip(WHITE).split())
    return text or None


def find(cur: Any, table: str, header_row: int | None, first_row: int, last_row: int | None, columns: list) -> list[int]:
    """The rows between first_row and last_row that repeat a row of the header (see the module docstring)."""
    if header_row is None:
        return []
    play = [j for j, name in enumerate(columns) if name is not None]
    width = len(cur.execute(f"DESCRIBE {table}").fetchall()) - 1
    play = [j for j in play if j < width]
    if not play:
        return []
    cells = ", ".join(qi(f"c{j + 1}") for j in play)
    rid = qi(RID)
    top = max(min(int(first_row) - 1, int(header_row) + _LAYERS - 1), int(header_row))
    layers = [
        [normal(cell) for cell in row[1:]]
        for row in cur.execute(f"SELECT {rid}, {cells} FROM {table} WHERE {rid} BETWEEN {int(header_row)} AND {top} ORDER BY {rid}").fetchall()
    ]
    layers = [layer for layer in layers if sum(cell is not None for cell in layer) >= 2]
    if not layers:
        return []
    most = int(limits.HEADER_REPEATS_MAX)
    where = [f"{rid} >= {int(first_row)}"] + ([f"{rid} <= {int(last_row)}"] if last_row is not None else [])
    tests = []
    for layer in layers:  # each filled header cell's longest word must be in its column: few rows pass
        words = [(play[k], max(cell.split(" "), key=len)) for k, cell in enumerate(layer) if cell is not None][:_PREFILTER]
        tests.append(" AND ".join(f"contains(nfc_normalize({qi(f'c{j + 1}')}), {lit(word)})" for j, word in words))
    query = cur.execute(
        f"SELECT {rid}, {cells} FROM {table} WHERE {' AND '.join(where)} AND (({') OR ('.join(tests)})) ORDER BY {rid}"
    )
    found: list[int] = []
    while batch := query.fetchmany(1000):
        for row in batch:
            said = [normal(cell) for cell in row[1:]]
            if any(said == layer for layer in layers):
                found.append(int(row[0]))
                if len(found) > most:
                    return found
    return found
