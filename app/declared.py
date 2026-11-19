"""The types a file declares for its columns (agent infer, 2026-11-18; finding G08 of .build/generality-blind.md).

A text file (CSV, TSV, a paste) declares nothing: every cell is text and app.infer reads its type from the values. Other
files say what a cell is: a Parquet column has a type, JSON writes numbers and true / false without quotes, and a
workbook (Excel, Numbers) holds number, date and yes/no cells beside text cells. That declaration wins over every guess
about the column (its name, the shape of its digits); app.infer still reads the values, and keeps a whole number of more
digits than AUGER_ID_DIGITS as text (precision, SPEC 30).

Public API
----------
Cells()                       what the reader of a workbook passes every row through: `add(row, values)` with the row's
                              number as the raw table counts it before `shift` and the cells as the library gives
                              them (float, int, Decimal, bool, date, datetime, str, time, timedelta, None).
Cells.typed(families, first)  the same for a file that types whole columns (Parquet, JSON): one family or None per
                              column, every row from `first` on.
columns(cells, kept, shift)   -> one entry per raw column c1..cN (`kept`: the file's column numbers, from 1), stored in
                              the sheet's dict as "declared":
                              None (nothing declared: no typed cell, typed cells of two kinds, or a typed cell again
                              after a cell of another kind that follows them) or [family, first, last, above, below]:
                              the rows (raw row ids) of the first and last typed cell (last None: to the end), and of
                              the nearest cell of any other kind above the first and below the last (None: none).
of_table(sheet, params)       -> {column name: family} for a source table's columns whose every filled cell in its data
                              rows (first_row to last_row, the header row left out) is of the declared kind.

A typed block is one run of rows: the cells of another kind (the header, title lines, footnotes, an "n/a") may stand
above or below it, never inside it. A column whose kinds change more often than that declares nothing and is read from
its values alone, like a column of a text file.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import Any, Iterable

from app.sqlutil import family as sql_family
from app.typeparse import WHITE as _WHITE  # what counts as nothing in a cell

_NUMBER, _DATE, _BOOL, _OTHER, _MIXED = 1, 2, 3, 0, -1
_KIND = {float: _NUMBER, int: _NUMBER, Decimal: _NUMBER, bool: _BOOL, dt.date: _DATE, dt.datetime: _DATE}
_FAMILY_KIND = {"int": _NUMBER, "decimal": _NUMBER, "bool": _BOOL, "date": _DATE, "datetime": _DATE}
FAMILIES = tuple(_FAMILY_KIND)  # what a file can declare; "text" is no declaration


class Cells:
    """Per column: [kind, first, last, above, below, whole, timed]; kind None until a typed cell is seen."""

    __slots__ = ("state",)

    def __init__(self) -> None:
        self.state: list[list] = []

    @classmethod
    def of_types(cls, types: Iterable[str], json: bool, first: int) -> "Cells":
        """Columns DuckDB read with these types (DESCRIBE): every type of a Parquet file is the file's; of a JSON
        file only numbers and true / false are (a date in quotes is text that DuckDB recognised)."""
        said = ("int", "decimal", "bool") if json else FAMILIES
        return cls.typed([family if (family := sql_family(kind)) in said else None for kind in types], first)

    @classmethod
    def typed(cls, families: Iterable[str | None], first: int) -> "Cells":
        """A file that types whole columns: every row from `first` on holds the column's family (blank or of it);
        the rows above it (the names) are of another kind."""
        cells = cls()
        for family in families:
            kind = _FAMILY_KIND.get(family or "")
            cells.state.append(
                [kind, first, None, first - 1 if first > 1 else None, None, family != "decimal", family == "datetime"]
                if kind else [_MIXED, 0, 0, None, None, True, False]
            )
        return cells

    def add(self, row: int, values: Iterable[Any]) -> None:
        state = self.state
        for j, value in enumerate(values):
            if j >= len(state):
                state.append([None, 0, 0, None, None, True, False])
            kind = _KIND.get(type(value))
            if kind is None:
                if value is None or type(value) is str and not value.strip(_WHITE):
                    continue  # a blank cell says nothing
                kind = _OTHER
            elif kind == _NUMBER and type(value) is float and value - value != 0:
                continue  # NaN or an infinity: the reader writes a blank
            column = state[j]
            seen = column[0]
            if seen == _MIXED:
                continue
            if kind == _OTHER or seen is not None and kind != seen:
                if seen is None:
                    column[3] = row  # the nearest cell of another kind above the typed block (so far)
                elif column[4] is None:
                    column[4] = row  # the first cell of another kind below it
                continue
            if seen is None:
                column[0], column[1], column[2] = kind, row, row
            elif column[4] is not None:
                column[0] = _MIXED  # typed again after a cell of another kind below the block: no one block
                continue
            else:
                column[2] = row
            if kind == _NUMBER and column[5] and not _whole(value):
                column[5] = False
            elif kind == _DATE and not column[6] and type(value) is dt.datetime and value.time() != dt.time(0):
                column[6] = True


def _whole(value: Any) -> bool:
    if type(value) is int:
        return True
    if type(value) is float:
        return value.is_integer()
    return value == value.to_integral_value()  # Decimal


def _family(column: list) -> str:
    kind = column[0]
    if kind == _NUMBER:
        return "int" if column[5] else "decimal"
    if kind == _DATE:
        return "datetime" if column[6] else "date"
    return "bool"


def columns(cells: Cells | None, kept: list[int], shift: int = 0) -> list[list | None]:
    """One entry per raw column (see the module docstring); `kept` names the file's columns that became c1..cN."""
    state = cells.state if cells is not None else []
    out: list[list | None] = []
    for number in kept:
        column = state[number - 1] if 0 < number <= len(state) else None
        if column is None or column[0] in (None, _MIXED, _OTHER):
            out.append(None)
            continue
        moved = lambda row: None if row is None else row + shift  # noqa: E731
        out.append([_family(column), moved(column[1]), moved(column[2]), moved(column[3]), moved(column[4])])
    return out


def of_table(sheet: dict | None, params: dict) -> dict[str, str]:
    """{column name: declared family} for the columns of a source table read from `sheet` with `params`."""
    found = (sheet or {}).get("declared")
    if not isinstance(found, list):
        return {}
    first, last, header = params.get("first_row") or 1, params.get("last_row"), params.get("header_row")
    inside = lambda row: row >= first and (last is None or row <= last) and row != header  # noqa: E731
    out: dict[str, str] = {}
    for position, name in enumerate(params.get("columns") or []):
        entry = found[position] if position < len(found) else None
        if name is None or not isinstance(entry, list) or len(entry) != 5 or entry[0] not in FAMILIES:
            continue
        family, low, high, above, below = entry
        if (high is not None and high < first) or (last is not None and low > last):
            continue  # its typed cells are all outside the data rows
        if above is not None and (inside(above) or above == header and header > first):
            continue  # a cell of another kind among the data rows (or, above the header, maybe)
        if below is not None and (last is None or below <= last):
            continue
        out[str(name)] = family
    return out
