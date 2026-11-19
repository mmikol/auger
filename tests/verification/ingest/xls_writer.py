"""A small writer of old binary Excel files (.xls, BIFF8 in an OLE2 compound file), for tests only (agent readers).

No package writes .xls any more, so the tests write one by hand, following the published formats ([MS-CFB] for the
container, [MS-XLS] for the workbook): one "Workbook" stream holding the workbook's globals (BOF, CODEPAGE, one
FONT, one XF, a BOUNDSHEET8 per sheet, the shared strings SST, EOF) and one substream per sheet (BOF, DIMENSIONS,
LABELSST for text, NUMBER for numbers, BOOLERR for yes / no, EOF).

    xls(sheets, hidden=()) -> bytes      sheets: {name: rows}, a cell is str, int, float, bool or None
"""

from __future__ import annotations

import struct

_SECTOR = 512
_FREE, _END, _FAT = 0xFFFFFFFF, 0xFFFFFFFE, 0xFFFFFFFD


def _record(kind: int, data: bytes) -> bytes:
    assert len(data) <= 8224, "a record this long needs CONTINUE records, which this writer does not write"
    return struct.pack("<HH", kind, len(data)) + data


def _bof(kind: int) -> bytes:
    return _record(0x0809, struct.pack("<HHHHII", 0x0600, kind, 0x0DBB, 0x07CC, 0, 0x06))


def _unicode(text: str, length_bytes: int) -> bytes:
    """An XLUnicodeString: its length in characters, a flag byte (1: UTF-16), the characters."""
    data = text.encode("utf-16-le")
    head = struct.pack("<B" if length_bytes == 1 else "<H", len(data) // 2)
    return head + b"\x01" + data


def _workbook(sheets: dict[str, list[list]], hidden: tuple[str, ...]) -> bytes:
    strings: list[str] = []
    seen: dict[str, int] = {}
    for rows in sheets.values():
        for row in rows:
            for cell in row:
                if isinstance(cell, str) and cell not in seen:
                    seen[cell] = len(strings)
                    strings.append(cell)
    font = struct.pack("<HHHHHBBBB", 200, 0, 0x7FFF, 400, 0, 0, 0, 0, 0) + _unicode("Arial", 1)
    xf = struct.pack("<HHHBBBBIIH", 0, 0, 0xFFF5, 0x20, 0, 0, 0, 0, 0, 0x20C0)  # a cell style record, format General
    cell_xf = struct.pack("<HHHBBBBIIH", 0, 0, 0x0001, 0x20, 0, 0, 0, 0, 0, 0x20C0)
    total = sum(1 for rows in sheets.values() for row in rows for cell in row if isinstance(cell, str))
    sst = struct.pack("<II", total, len(strings)) + b"".join(_unicode(text, 2) for text in strings)
    head = [_bof(0x0005), _record(0x0042, struct.pack("<H", 1200))]
    head += [_record(0x0031, font)] * 5 + [_record(0x00E0, xf)] * 15 + [_record(0x00E0, cell_xf)]
    bodies = []
    for rows in sheets.values():
        width = max((len(row) for row in rows), default=0)
        cells = [_bof(0x0010), _record(0x0200, struct.pack("<IIHHH", 0, len(rows), 0, width, 0))]
        for r, row in enumerate(rows):
            for c, cell in enumerate(row):
                if cell is None:
                    continue
                if isinstance(cell, bool):
                    cells.append(_record(0x0205, struct.pack("<HHHBB", r, c, 15, int(cell), 0)))
                elif isinstance(cell, (int, float)):
                    cells.append(_record(0x0203, struct.pack("<HHHd", r, c, 15, float(cell))))
                else:
                    cells.append(_record(0x00FD, struct.pack("<HHHI", r, c, 15, seen[cell])))
        cells.append(_record(0x000A, b""))
        bodies.append(b"".join(cells))
    names = list(sheets)
    bound_size = [len(_record(0x0085, struct.pack("<IBB", 0, 0, 0) + _unicode(name, 1))) for name in names]
    globals_size = sum(map(len, head)) + sum(bound_size) + len(_record(0x00FC, sst)) + len(_record(0x000A, b""))
    offset, bound = globals_size, []
    for name, body in zip(names, bodies):
        bound.append(_record(0x0085, struct.pack("<IBB", offset, 1 if name in hidden else 0, 0) + _unicode(name, 1)))
        offset += len(body)
    return b"".join([*head, *bound, _record(0x00FC, sst), _record(0x000A, b""), *bodies])


def _entry(name: str, kind: int, child: int, start: int, size: int) -> bytes:
    data = name.encode("utf-16-le") + b"\x00\x00" if name else b""
    return (
        data.ljust(64, b"\x00")
        + struct.pack("<HBB", len(data), kind, 1 if kind else 0)
        + struct.pack("<III", _FREE, _FREE, child)
        + b"\x00" * 16 + b"\x00" * 4 + b"\x00" * 16
        + struct.pack("<IQ", start, size)
    )


def xls(sheets: dict[str, list[list]], hidden: tuple[str, ...] = ()) -> bytes:
    """The bytes of an .xls file holding `sheets` ({name: rows}); `hidden` names sheets to hide."""
    stream = _workbook(sheets, hidden)
    size = max(len(stream), 4096)  # a stream under 4096 bytes would belong in the mini stream, which this writer does not write
    stream = stream.ljust(-(-size // _SECTOR) * _SECTOR, b"\x00")
    count = len(stream) // _SECTOR
    fat_sectors = 1
    while (fat_sectors + count + 1) > fat_sectors * (_SECTOR // 4):
        fat_sectors += 1
    assert fat_sectors <= 109, "a workbook this large needs DIFAT sectors, which this writer does not write"
    first_stream = fat_sectors
    directory = first_stream + count
    fat = [_FAT] * fat_sectors + [first_stream + k + 1 for k in range(count - 1)] + [_END, _END]
    fat += [_FREE] * (fat_sectors * (_SECTOR // 4) - len(fat))
    header = (
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 16
        + struct.pack("<HHHHH", 0x003E, 0x0003, 0xFFFE, 9, 6) + b"\x00" * 6
        + struct.pack("<IIIIIIIII", 0, fat_sectors, directory, 0, 4096, _END, 0, _END, 0)
        + b"".join(struct.pack("<I", k) for k in range(fat_sectors))
        + struct.pack("<I", _FREE) * (109 - fat_sectors)
    )
    assert len(header) == _SECTOR
    entries = _entry("Root Entry", 5, 1, _END, 0) + _entry("Workbook", 2, _FREE, first_stream, size) + _entry("", 0, _FREE, 0, 0) * 2
    return header + b"".join(struct.pack("<I", value) for value in fat) + stream + entries
