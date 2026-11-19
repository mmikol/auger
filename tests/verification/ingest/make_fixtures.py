"""Nasty input files, written on demand into a folder (a pytest tmp_path).

Every function writes one file and returns its path. Nothing here depends on the app: text files
are written byte by byte, workbooks with xlsxwriter. Tests import this module as
`from tests.verification.ingest import make_fixtures`.
"""

from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

import xlsxwriter

ACCENTS = [  # the same cells in every encoding fixture; all of it exists in Windows-1252
    ["id", "city", "note"],
    ["1", "São Paulo", "“quoted” – dash"],
    ["2", "Zürich", "café €5"],
    ["3", "Málaga", "naïve façade"],
]
ENCODINGS = {  # name -> (codec, byte order mark, the label a receipt shows)
    "utf8": ("utf-8", b"", "UTF-8"),
    "utf8_bom": ("utf-8", b"\xef\xbb\xbf", "UTF-8"),
    "utf16_le_bom": ("utf-16-le", b"\xff\xfe", "UTF-16 LE"),
    "utf16_be_bom": ("utf-16-be", b"\xfe\xff", "UTF-16 BE"),
    "utf16_le": ("utf-16-le", b"", "UTF-16 LE"),
    "utf16_be": ("utf-16-be", b"", "UTF-16 BE"),
    "cp1252": ("cp1252", b"", "Windows-1252"),
}
DELIMITERS = {"comma": ",", "tab": "\t", "semicolon": ";", "pipe": "|"}
ORDERS = [  # a small clean table reused wherever the content does not matter
    ["order_id", "site", "units", "cost"],
    ["A-001", "Reno", "12", "30.50"],
    ["A-002", "Memphis", "7", "18.25"],
    ["A-003", "Reno", "20", "51.00"],
    ["A-004", "Dallas", "3", "9.75"],
]


def _write(folder: Path, name: str, data: bytes) -> Path:
    path = Path(folder) / name
    path.write_bytes(data)
    return path


def _lines(rows: list[list[str]], delimiter: str = ",") -> str:
    return "".join(delimiter.join(row) + "\n" for row in rows)


def encoded(folder: Path, kind: str) -> Path:
    """ACCENTS as a comma-separated file in one of ENCODINGS."""
    codec, mark, _ = ENCODINGS[kind]
    return _write(folder, f"accents_{kind}.csv", mark + _lines(ACCENTS).encode(codec))


def delimited(folder: Path, kind: str) -> Path:
    """ORDERS with one of DELIMITERS; the site of the first order holds every other delimiter."""
    delimiter = DELIMITERS[kind]
    rows = [list(row) for row in ORDERS]
    rows[1][1] = "".join(other for other in ",;|" if other != delimiter) + " Reno"
    ending = {"comma": "csv", "tab": "tsv"}.get(kind, "txt")
    return _write(folder, f"orders_{kind}.{ending}", _lines(rows, delimiter).encode())


QUOTED = [
    ["id", "name", "note"],
    ["1", "Smith, John", 'said "hello"'],
    ["2", "two\nlines", "a;b|c\td"],
    ["3", "", "last, one"],
    ["4", 'ends with a quote"', "x"],
    ["5", "three\n\nlines, with a blank one", ""],
]


def quoted(folder: Path) -> Path:
    """Fields with delimiters, quotes and line breaks inside, written the standard way."""
    path = Path(folder) / "quoted.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        csv.writer(handle, lineterminator="\r\n").writerows(QUOTED)
    return path


def ragged(folder: Path) -> Path:
    """Rows shorter and longer than the header."""
    text = "a,b,c\n1,2,3\n4,5\n6\n7,8,9,10,11\n12,13,14\n"
    return _write(folder, "ragged.csv", text.encode())


def stray_quote(folder: Path) -> Path:
    """Row 3 opens a quote that never closes; row 6 has a proper quoted cell that would end the damage."""
    text = (
        "id,name,units\n"
        "1,Acme,5\n"
        '2,"Beta Corp,7\n'
        "3,Gamma,9\n"
        "4,Delta,11\n"
        '5,"Smith, John",13\n'
        '6,5" pipe,15\n'
        "7,Omega,17\n"
    )
    return _write(folder, "stray_quote.csv", text.encode())


def titled(folder: Path) -> Path:
    """Three title lines, a header, 12 data rows, a totals row, a blank line and two footnotes."""
    lines = ["Weekly shipments report", "Region: West", "Printed 2026-03-02,,,", "site,week,units,cost"]
    units = cost = 0
    for number in range(12):
        lines.append(f"Site {number % 3 + 1},2026-W{number + 1:02d},{100 + number},{25.5 * (number + 1):.2f}")
        units += 100 + number
        cost += 25.5 * (number + 1)
    lines += [f"Total,,{units},{cost:.2f}", "", "* units are cartons of 10", "Source: WMS export"]
    return _write(folder, "titled.csv", ("\n".join(lines) + "\n").encode())


def no_header(folder: Path) -> Path:
    """Data from the first line on."""
    text = "".join(f"SH{number:04d},2026-01-{number + 1:02d},{number * 3},{number * 1.5:.1f}\n" for number in range(1, 9))
    return _write(folder, "no_header.csv", text.encode())


def two_row_header(folder: Path) -> Path:
    """A group label over several columns, the column names under it (as a text file writes merged cells)."""
    text = (
        "Region,Sales,,,Costs,\n"
        ",Q1,Q2,Q3,Q1,Q2\n"
        "West,10,20,30,4,5\n"
        "East,11,21,31,6,7\n"
        "North,12,22,32,8,9\n"
    )
    return _write(folder, "two_row_header.csv", text.encode())


def unit_row(folder: Path) -> Path:
    """A row of units under the header."""
    text = "item,weight,price,lead time\n,kg,USD,days\nbolt,0.2,1.50,3\nnut,0.1,0.75,2\nplate,4.5,12.00,7\n"
    return _write(folder, "unit_row.csv", text.encode())


def wide(folder: Path, columns: int = 200) -> Path:
    """A file with 200 columns."""
    rows = [[f"col_{number}" for number in range(1, columns + 1)]]
    rows += [[str(row * 1000 + number) for number in range(1, columns + 1)] for row in range(1, 6)]
    return _write(folder, "wide.csv", _lines(rows).encode())


def empty(folder: Path) -> Path:
    return _write(folder, "empty.csv", b"")


def header_only(folder: Path) -> Path:
    return _write(folder, "header_only.csv", b"order_id,site,units\n")


def one_column(folder: Path) -> Path:
    return _write(folder, "one_column.csv", b"sku\nAB-100\nAB-200\n\nAB-300\n")


def blank_parts(folder: Path) -> Path:
    """Blank lines, lines of delimiters only, a blank column in the middle and trailing delimiters."""
    text = "id,,name,units,,\n\n1,,Ann,5,,\n,,,,,\n   \n2,,Bob,6,,\n3,,Cy,7,,\n"
    return _write(folder, "blank_parts.csv", text.encode())


def numbers_as_text(folder: Path) -> Path:
    """Cells a spreadsheet would damage: leading zeros, 18-digit numbers, =\"...\" wrappers, 1.23E+11."""
    text = (
        'zip,tracking_no,account,squashed,amount\n'
        '00501,123456789012345678,="000123",1.23E+11,"$1,234.50"\n'
        '02134,987654321098765432,="000456",4.56E+12,(12.00)\n'
        '90210,111111111111111111,"=""000789""",7.89E+10,N/A\n'
    )
    return _write(folder, "numbers_as_text.csv", text.encode())


TYPED_TEXT = [  # "numbers as text" of every kind, one kind per column; readers must hand every cell on as written
    ["order_id", "zip", "tracking_no", "squashed", "units", "amount", "refund", "balance", "volume", "share", "price_eu",
     "rush", "ship_date", "mixed_date", "day_first", "either_way", "stamp", "day_number", "status"],
    ["A-001", "00501", "123456789012345678", "1.23E+11", "1,200", "$1,234.50", "(12.00)", "15-", "1.5K", "45%", "1.234,50",
     "yes", "3/15/2026", "3/15/2026", "15/03/2026", "3/4/2026", "2026-03-15 14:30", "46096", "Delivered"],
    ["A-002", "02134", "987654321098765432", "4.56E+12", "7", "USD 20", "(1,000.25)", "7", "2M", "7.5 %", "0,75",
     "No", "12/1/2026", "2026-03-16", "28/02/2026", "5/6/2026", "2026-03-16 09:05:10", "46097", " delivered "],
    ["A-003", "90210", "111111111111111111", "7.89E+10", "N/A", "€ 9.99", "-", "3-", "250", "100%", "12",
     "Y", "1/9/2026", "3/17/2026", "01/03/2026", "7/8/2026", "3/17/2026 2:15 PM", "46098", "In Transit"],
    ["A-004", "10001", "222222222222222222", "1.00E+10", "35", "$0.50", "(0.75)", "", "TBD", "0.5%", "1.000",
     "n", "11/30/2026", "2026-03-18", "13/03/2026", "9/10/2026", "2026-03-18T07:00:00", "", "Cancelled"],
]


def typed_text(folder: Path) -> Path:
    """TYPED_TEXT as a comma-separated file: the raw material for type inference."""
    path = Path(folder) / "typed_text.csv"
    with open(path, "w", newline="", encoding="utf-8") as handle:
        csv.writer(handle).writerows(TYPED_TEXT)
    return path


def workbook(folder: Path) -> Path:
    """One workbook with the usual spreadsheet trouble, one case per sheet.

    Report: titles in B1:B2, a two-row header in rows 4-5 with merged cells, data from row 6 in
    columns B-G (column A is empty), formats (currency, percent, dates), a footnote.
    Hidden: a hidden sheet. Empty: no cells. Blocks: two tables, three blank rows apart.
    Side: two tables next to each other with a blank column between them. Plain: ORDERS.
    """
    path = Path(folder) / "trouble.xlsx"
    book = xlsxwriter.Workbook(path)
    money = book.add_format({"num_format": "$#,##0.00"})
    percent = book.add_format({"num_format": "0.0%"})
    day = book.add_format({"num_format": "yyyy-mm-dd"})
    moment = book.add_format({"num_format": "yyyy-mm-dd hh:mm"})

    report = book.add_worksheet("Report")
    report.write("B1", "Carrier scorecard")
    report.write("B2", "Period: March 2026")
    report.merge_range("B4:B5", "Carrier")
    report.merge_range("C4:D4", "Volume")
    report.merge_range("E4:G4", "Service")
    report.write_row("C5", ["Shipments", "Spend", "On time", "First day", "Last scan"])
    data = [
        ("KES", 1200, 15400.5, 0.945, dt.date(2026, 3, 1), dt.datetime(2026, 3, 31, 14, 30)),
        ("SUM", 800, 9100.0, 0.981, dt.date(2026, 3, 2), dt.datetime(2026, 3, 30, 0, 0)),
        ("BLE", 455, 6020.25, 0.9, dt.date(2026, 3, 3), dt.datetime(2026, 3, 29, 23, 59, 59)),
    ]
    for offset, (code, count, spend, share, first, last) in enumerate(data):
        row = 5 + offset
        report.write(row, 1, code)
        report.write(row, 2, count)
        report.write(row, 3, spend, money)
        report.write(row, 4, share, percent)
        report.write_datetime(row, 5, first, day)
        report.write_datetime(row, 6, last, moment)
    report.write("B10", "* On time = delivered by the promised date")

    hidden = book.add_worksheet("Hidden")
    hidden.write_row("A1", ["secret", "value"])
    hidden.write_row("A2", ["x", 1])
    hidden.hide()

    book.add_worksheet("Empty")

    blocks = book.add_worksheet("Blocks")
    for offset, row in enumerate(ORDERS):
        blocks.write_row(offset, 0, [row[0], row[1], float(row[2]) if offset else row[2], float(row[3]) if offset else row[3]])
    blocks.write_row("A9", ["code", "meaning", "owner"])
    blocks.write_row("A10", ["R", "Reno", "Ann"])
    blocks.write_row("A11", ["M", "Memphis", "Bob"])
    blocks.write_row("A12", ["D", "Dallas", "Cy"])

    side = book.add_worksheet("Side")
    for offset, row in enumerate(ORDERS):
        side.write_row(offset, 0, [row[0], row[1], float(row[2]) if offset else row[2], float(row[3]) if offset else row[3]])
    side.write_row("F1", ["code", "meaning"])
    side.write_row("F2", ["R", "Reno"])

    plain = book.add_worksheet("Plain")
    for offset, row in enumerate(ORDERS):
        plain.write_row(offset, 0, row)
    plain.write("A6", True)
    plain.write_formula("B6", "=1/0", None, "#DIV/0!")
    plain.write("C6", 0.1 + 0.2)
    plain.write("D6", 1e15)
    book.close()
    return path


def ods(folder: Path) -> Path:
    """A minimal OpenDocument spreadsheet, written by hand: a header, a number, a date."""
    import zipfile

    cell = '<table:table-cell office:value-type="{kind}"{value}><text:p>{text}</text:p></table:table-cell>'
    text = lambda value: cell.format(kind="string", value="", text=value)  # noqa: E731
    rows = [
        text("id") + text("units") + text("day"),
        text("A1") + cell.format(kind="float", value=' office:value="5"', text="5")
        + cell.format(kind="date", value=' office:date-value="2026-03-01"', text="2026-03-01"),
        text("A2") + cell.format(kind="float", value=' office:value="7.25"', text="7.25")
        + cell.format(kind="date", value=' office:date-value="2026-03-02"', text="2026-03-02"),
    ]
    content = (
        '<?xml version="1.0" encoding="UTF-8"?><office:document-content '
        'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
        'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
        'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" office:version="1.2">'
        '<office:body><office:spreadsheet><table:table table:name="Stock">'
        + "".join(f"<table:table-row>{row}</table:table-row>" for row in rows)
        + "</table:table></office:spreadsheet></office:body></office:document-content>"
    )
    manifest = (
        '<?xml version="1.0" encoding="UTF-8"?><manifest:manifest '
        'xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" manifest:version="1.2">'
        '<manifest:file-entry manifest:full-path="/" manifest:media-type="application/vnd.oasis.opendocument.spreadsheet"/>'
        '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/></manifest:manifest>'
    )
    path = Path(folder) / "stock.ods"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), "application/vnd.oasis.opendocument.spreadsheet")
        archive.writestr("content.xml", content)
        archive.writestr("META-INF/manifest.xml", manifest)
    return path


def big(folder: Path, rows: int, quoted_cells: bool = True) -> Path:
    """A generated shipments-like file with `rows` data rows, for timing."""
    path = Path(folder) / f"big_{rows}.csv"
    block = []
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write("shipment_id,order_id,ship_date,origin_dc,carrier,units,weight,freight_cost,status,note\n")
        for number in range(1, rows + 1):
            cost = f'"${number % 3000 + 1000:,}.50"' if quoted_cells else f"{number % 3000 + 1000}.50"
            block.append(
                f"SH{number:07d},ORD-{number // 2:07d},2026-{number % 12 + 1:02d}-{number % 28 + 1:02d},Reno NV,"
                f"Summit Parcel,{number % 40 + 1},{number % 97 / 7:.2f},{cost},Delivered,note {number % 11}\n"
            )
            if len(block) == 50_000:
                handle.write("".join(block))
                block.clear()
        handle.write("".join(block))
    return path


# ---------------------------------------------------------------- shared by the tests of this folder


def connect():
    """An in-memory DuckDB connection with the settings of a case's database (SPEC 1.4), its memory limit included."""
    from app import sqlutil

    return sqlutil.connect()


def table_rows(cur, table: str) -> list[list]:
    """Every row of a raw table in file order: [__rid, c1, ..., cN]."""
    return [list(row) for row in cur.execute(f'SELECT "__rid", * EXCLUDE ("__rid") FROM {table} ORDER BY "__rid"').fetchall()]


def parts_add_up(receipt: dict) -> bool:
    """The identity every receipt keeps: the rows of the file are exactly the parts it names."""
    keys = ("title_rows", "header_rows", "data_rows", "totals_rows", "footnote_rows", "blank_rows_dropped", "other_rows",
            "rejected_rows", "repeated_header_rows")  # fmt: skip
    return receipt["rows_in_file"] == sum(receipt.get(key, 0) for key in keys) and min(receipt.get(key, 0) for key in keys) >= 0
