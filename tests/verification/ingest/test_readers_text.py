"""app.readers on text files (SPEC 6): encodings, delimiters, quoting, blank parts, odd lines.

Every expectation is written out by hand or computed with Python's csv module, never with the
reader under test.
"""

from __future__ import annotations

import csv
import io
import re

import pytest

from app import readers
from app.sqlutil import clean_names
from tests.verification.ingest import make_fixtures as fx

BANNED = re.compile(r"\b(null|tuple|cardinality|predicate|p-value|significant|standard deviation|outlier|regex)\b", re.I)


@pytest.fixture()
def cur():
    con = fx.connect()
    yield con.cursor()
    con.close()


def load(cur, path, name=None, table="raw_t"):
    (sheet,) = readers.load_file(cur, path, name or path.name, lambda index: f"{table}_{index}")
    return sheet


def cells(cur, sheet) -> list[list]:
    return [row[1:] for row in fx.table_rows(cur, sheet["table"])]


def rids(cur, sheet) -> list[int]:
    return [row[0] for row in fx.table_rows(cur, sheet["table"])]


def blank_to_none(rows: list[list[str]]) -> list[list]:
    width = max(len(row) for row in rows)
    return [[cell or None for cell in row] + [None] * (width - len(row)) for row in rows]


# ---------------------------------------------------------------- encodings and delimiters


@pytest.mark.parametrize("kind", list(fx.ENCODINGS))
def test_every_encoding_of_the_ladder_reads_the_same_cells(cur, tmp_path, kind):
    sheet = load(cur, fx.encoded(tmp_path, kind))
    assert cells(cur, sheet) == fx.ACCENTS
    assert sheet["receipt"]["encoding"] == fx.ENCODINGS[kind][2]
    assert sheet["receipt"]["delimiter"] == ","
    assert sheet["guess"]["columns"] == ["id", "city", "note"]


def test_one_windows_byte_deep_in_the_file_makes_the_whole_file_windows_1252(cur, tmp_path):
    path = tmp_path / "late_accent.csv"
    path.write_bytes(b"id,city\n" + b"".join(b"%d,Reno\n" % n for n in range(3000)) + "9999,Z\xfcrich\n".encode("latin-1"))
    sheet = load(cur, path)
    assert sheet["receipt"]["encoding"] == "Windows-1252"
    assert cells(cur, sheet)[-1] == ["9999", "Zürich"]
    assert sheet["rows"] == 3002


def test_bytes_that_exist_in_no_encoding_do_not_stop_the_load(cur, tmp_path):
    path = tmp_path / "broken.csv"
    path.write_bytes(b"id,name\n1,caf\xe9 \x81 end\n")  # 0x81 is undefined in Windows-1252
    sheet = load(cur, path)
    # agent readers (G01): two bytes beyond ASCII decide nothing for sure; whatever code page reads them best, the
    # cell is the line in it, and a byte it has no character for is counted and shown as U+FFFD
    from app import code_pages

    said = sheet["receipt"]["encoding"]
    assert cells(cur, sheet)[1] == ["1", b"caf\xe9 \x81 end".decode(code_pages.codec(said), "replace")]
    assert sheet["receipt"]["lost_bytes"] == b"caf\xe9 \x81 end".decode(code_pages.codec(said), "replace").count("�")
    marked = tmp_path / "marked.csv"
    marked.write_bytes(b"\xef\xbb\xbfid,name\n1,caf\xe9\n")  # says UTF-8 but is not clean
    assert cells(cur, load(cur, marked))[1] == ["1", "caf�"]


@pytest.mark.parametrize("kind", list(fx.DELIMITERS))
def test_the_delimiter_is_found_even_when_cells_hold_the_other_delimiters(cur, tmp_path, kind):
    path = fx.delimited(tmp_path, kind)
    sheet = load(cur, path)
    delimiter = fx.DELIMITERS[kind]
    assert sheet["receipt"]["delimiter"] == delimiter
    assert cells(cur, sheet) == list(csv.reader(io.StringIO(path.read_text()), delimiter=delimiter))
    assert sheet["guess"]["columns"] == fx.ORDERS[0]


def test_semicolons_win_over_decimal_commas(cur, tmp_path):
    path = tmp_path / "european.csv"
    path.write_text("name;price;weight\nbolt;1,5;0,2\nnut;0,75;0,1\nplate;12,0;4,5\n")
    sheet = load(cur, path)
    assert sheet["receipt"]["delimiter"] == ";"
    assert cells(cur, sheet)[1] == ["bolt", "1,5", "0,2"]


def test_a_comma_file_with_a_semicolon_in_every_row_stays_a_comma_file(cur, tmp_path):
    path = tmp_path / "notes.csv"
    path.write_text("id,site,note,units\n1,Reno,a; b,5\n2,Dallas,c; d,6\n3,Reno,e; f,7\n")
    sheet = load(cur, path)
    assert sheet["receipt"]["delimiter"] == ","
    assert sheet["cols"] == 4


def test_prose_is_one_column(cur, tmp_path):
    path = tmp_path / "prose.txt"
    path.write_text("Dear all,\nplease find the numbers; they are late.\nRegards, Ann | Ops\nBye\nP.S. nothing, really\n")
    sheet = load(cur, path)
    assert sheet["cols"] == 1 and sheet["rows"] == 5
    assert cells(cur, sheet)[0] == ["Dear all,"]
    assert sheet["receipt"]["delimiter"] is None
    # quotes in prose are just characters: nothing to repair, nothing to warn about
    path.write_text('"Late" is relative.\nShe said "hi" twice\n"A whole line in quotes"\nit ends with a quote"\n')
    sheet = load(cur, path)
    assert cells(cur, sheet) == [['"Late" is relative.'], ['She said "hi" twice'], ["A whole line in quotes"], ['it ends with a quote"']]
    assert sheet["receipt"]["repaired_rows"] == 0 and sheet["warnings"] == []


# ---------------------------------------------------------------- quoting


def test_quoted_fields_keep_delimiters_quotes_and_line_breaks(cur, tmp_path):
    sheet = load(cur, fx.quoted(tmp_path))
    assert cells(cur, sheet) == blank_to_none(fx.QUOTED)
    assert rids(cur, sheet) == [1, 2, 3, 4, 5, 6]  # rows of the file, not lines of text
    assert sheet["receipt"]["rows_in_file"] == 6
    assert sheet["receipt"]["rejects"] == [] and sheet["receipt"]["repaired"] == []


def test_ragged_rows_are_padded_and_none_is_lost(cur, tmp_path):
    sheet = load(cur, fx.ragged(tmp_path))
    assert cells(cur, sheet) == [
        ["a", "b", "c", None, None],
        ["1", "2", "3", None, None],
        ["4", "5", None, None, None],
        ["6", None, None, None, None],
        ["7", "8", "9", "10", "11"],
        ["12", "13", "14", None, None],
    ]
    assert sheet["receipt"]["rejects"] == []
    assert sheet["guess"]["columns"] == ["a", "b", "c", "Column D", "Column E"]


def test_a_stray_quote_costs_one_cell_not_the_rows_after_it(cur, tmp_path):
    sheet = load(cur, fx.stray_quote(tmp_path))
    assert cells(cur, sheet) == [
        ["id", "name", "units"],
        ["1", "Acme", "5"],
        ["2", '"Beta Corp', "7"],
        ["3", "Gamma", "9"],
        ["4", "Delta", "11"],
        ["5", "Smith, John", "13"],
        ["6", '5" pipe', "15"],
        ["7", "Omega", "17"],
    ]
    assert sheet["receipt"]["repaired"] == [{"line": 3, "text": '2,"Beta Corp,7'}]
    assert sheet["receipt"]["rejects"] == []
    assert sheet["warnings"] == ["Stray quote, read unquoted: line 3."]
    assert "1 line with a stray quote read unquoted." in sheet["receipt"]["sentence"]


def test_a_stray_quote_closed_by_another_stray_quote_does_not_swallow_the_rows_between(cur, tmp_path):
    path = tmp_path / "two_strays.csv"
    body = [f"{n},name {n},{n * 2}" for n in range(1, 41)]
    body[4] = '5,"name 5,10'  # opens
    body[29] = '30,name 30",60'  # closes, 25 lines later: a well-formed quoted cell by the book
    path.write_text("id,name,units\n" + "\n".join(body) + "\n")
    sheet = load(cur, path)
    assert sheet["rows"] == 41
    got = cells(cur, sheet)
    assert got[5] == ["5", '"name 5', "10"] and got[30] == ["30", 'name 30"', "60"]
    assert got[17] == ["17", "name 17", "34"]
    assert [entry["line"] for entry in sheet["receipt"]["repaired"]] == [6]


def test_a_cell_over_several_lines_is_one_row_and_later_lines_keep_their_numbers(cur, tmp_path):
    path = tmp_path / "address.csv"
    path.write_text('id,address,units\n1,"12 Main St\nSuite 4\nReno, NV",5\n2,"Elm Rd,7\n3,Oak Ave,9\n')
    sheet = load(cur, path)
    assert cells(cur, sheet) == [
        ["id", "address", "units"],
        ["1", "12 Main St\nSuite 4\nReno, NV", "5"],
        ["2", '"Elm Rd', "7"],
        ["3", "Oak Ave", "9"],
    ]
    assert rids(cur, sheet) == [1, 2, 3, 4]
    assert sheet["receipt"]["repaired"] == [{"line": 5, "text": '2,"Elm Rd,7'}]  # the fifth line of the text


def test_a_cell_whose_lines_count_like_rows_is_still_one_cell(cur, tmp_path):
    # the address sits in the last of two columns and its second line has one comma: by the count
    # alone both lines are full rows, but they do not look like the rows around them
    path = tmp_path / "two_columns.csv"
    path.write_text('id,address\n1,"5 Oak Ave\nDallas, TX"\n2,"12 Main St\nReno, NV 89501"\n3,"7 Elm Rd\nMemphis, TN"\n')
    sheet = load(cur, path)
    assert cells(cur, sheet) == [
        ["id", "address"],
        ["1", "5 Oak Ave\nDallas, TX"],
        ["2", "12 Main St\nReno, NV 89501"],
        ["3", "7 Elm Rd\nMemphis, TN"],
    ]
    assert sheet["receipt"]["repaired"] == [] and sheet["warnings"] == []


def test_an_unclosed_quote_on_the_last_line_keeps_every_row(cur, tmp_path):
    path = tmp_path / "tail.csv"
    path.write_text('id,name\n1,Ann\n2,"Bob\n3,Cy\n4,Di')
    sheet = load(cur, path)
    assert cells(cur, sheet) == [["id", "name"], ["1", "Ann"], ["2", '"Bob'], ["3", "Cy"], ["4", "Di"]]


def test_formula_wrappers_are_unwrapped_and_long_numbers_stay_text(cur, tmp_path):
    sheet = load(cur, fx.numbers_as_text(tmp_path))
    assert cells(cur, sheet) == [
        ["zip", "tracking_no", "account", "squashed", "amount"],
        ["00501", "123456789012345678", "000123", "1.23E+11", "$1,234.50"],
        ["02134", "987654321098765432", "000456", "4.56E+12", "(12.00)"],
        ["90210", "111111111111111111", "000789", "7.89E+10", "N/A"],
    ]


# ---------------------------------------------------------------- blank parts, small files, limits


def test_blank_rows_and_columns_are_dropped_and_counted_and_rows_keep_their_place(cur, tmp_path):
    sheet = load(cur, fx.blank_parts(tmp_path))
    assert fx.table_rows(cur, sheet["table"]) == [
        [1, "id", "name", "units"],
        [3, "1", "Ann", "5"],
        [6, "2", "Bob", "6"],
        [7, "3", "Cy", "7"],
    ]
    receipt = sheet["receipt"]
    assert (receipt["rows_in_file"], receipt["blank_rows_dropped"], receipt["blank_cols_dropped"]) == (7, 3, 3)
    assert (sheet["rows"], sheet["cols"]) == (4, 3)
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": ["id", "name", "units"]}
    assert receipt["sentence"] == (
        "7 rows = 1 header + 3 data + 3 blank. 3 blank columns dropped."
    )


def test_an_empty_file_gives_no_table(cur, tmp_path):
    for data in (None, b"\n\n  \n", b"\xef\xbb\xbf", b",,,\n,,\n"):
        path = fx.empty(tmp_path) if data is None else tmp_path / "nothing.csv"
        if data is not None:
            path.write_bytes(data)
        sheet = load(cur, path)
        assert (sheet["table"], sheet["rows"], sheet["cols"]) == (None, 0, 0)
        assert sheet["guess"]["columns"] == [] and sheet["receipt"]["rows_in_file"] == 0
        assert sheet["receipt"]["sentence"] == "No cells with content."
        assert cur.execute("SELECT count(*) FROM duckdb_tables()").fetchone()[0] == 0


def test_a_header_only_file(cur, tmp_path):
    sheet = load(cur, fx.header_only(tmp_path))
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": ["order_id", "site", "units"]}
    assert sheet["receipt"]["sentence"] == "1 row = 1 header + 0 data."


def test_a_one_column_file(cur, tmp_path):
    sheet = load(cur, fx.one_column(tmp_path))
    assert fx.table_rows(cur, sheet["table"]) == [[1, "sku"], [2, "AB-100"], [3, "AB-200"], [5, "AB-300"]]
    assert sheet["guess"]["columns"] == ["sku"] and sheet["guess"]["header_row"] == 1
    assert sheet["receipt"]["blank_rows_dropped"] == 1


def test_a_200_column_file(cur, tmp_path):
    path = fx.wide(tmp_path)
    sheet = load(cur, path)
    assert (sheet["rows"], sheet["cols"]) == (6, 200)
    assert cells(cur, sheet) == list(csv.reader(io.StringIO(path.read_text())))
    assert sheet["guess"]["columns"] == [f"col_{number}" for number in range(1, 201)]
    described = cur.execute(f"DESCRIBE {sheet['table']}").fetchall()
    assert [row[0] for row in described] == [f"c{number}" for number in range(1, 201)] + ["__rid"]
    assert {row[1] for row in described[:-1]} == {"VARCHAR"} and described[-1][1] == "BIGINT"


def test_line_ends_of_every_kind(cur, tmp_path):
    for name, text in (("mac.csv", "a,b\r1,2\r3,4\r"), ("mixed.csv", "a,b\r\n1,2\n3,4\r5,6")):
        path = tmp_path / name
        path.write_bytes(text.encode())
        sheet = load(cur, path)
        assert cells(cur, sheet)[:3] == [["a", "b"], ["1", "2"], ["3", "4"]]
        assert rids(cur, sheet) == list(range(1, sheet["rows"] + 1))  # no line counted twice
    assert list(readers._lines(["a,b\r", "\nc,d\r\n", "e\x00,f"])) == ["a,b", "c,d", "e,f"]  # \r\n cut in two by a read
    assert list(readers._lines(["a\r"])) == ["a"] and list(readers._lines(["a\r", "\r"])) == ["a", ""]


def test_a_row_with_too_many_fields_is_reported_and_the_rest_loads(cur, tmp_path):
    path = tmp_path / "burst.csv"
    path.write_text("id,name\n1,Ann\n" + ",".join(["x"] * 2500) + "\n3,Cy\n")
    sheet = load(cur, path)
    assert fx.table_rows(cur, sheet["table"]) == [[1, "id", "name"], [2, "1", "Ann"], [4, "3", "Cy"]]
    (reject,) = sheet["receipt"]["rejects"]
    assert reject["line"] == 3 and reject["text"].startswith("x,x,x") and len(reject["text"]) <= 200
    assert sheet["receipt"]["rows_in_file"] == 4 and fx.parts_add_up(sheet["receipt"])
    assert "1 unreadable" in sheet["receipt"]["sentence"]
    assert any("line 3" in warning for warning in sheet["warnings"])


def test_a_very_long_cell_and_emoji_survive(cur, tmp_path):
    long = "long text " * 40_000  # 400,000 characters
    path = tmp_path / "long.csv"
    path.write_text(f'id,note\n1,"{long}"\n2,"say ""{long}"" twice"\n3,🚚 delivered 😀\n', encoding="utf-8")
    sheet = load(cur, path)
    got = cells(cur, sheet)
    assert got[1] == ["1", long] and got[2] == ["2", f'say "{long}" twice'] and got[3] == ["3", "🚚 delivered 😀"]


# ---------------------------------------------------------------- every fixture: the books balance


TEXT_FIXTURES = ["quoted", "ragged", "stray_quote", "titled", "no_header", "two_row_header", "unit_row", "wide",
                 "header_only", "one_column", "blank_parts", "numbers_as_text"]  # fmt: skip


@pytest.mark.parametrize("name", TEXT_FIXTURES)
def test_receipts_add_up_and_use_plain_words(cur, tmp_path, name):
    sheet = load(cur, getattr(fx, name)(tmp_path))
    receipt = sheet["receipt"]
    assert fx.parts_add_up(receipt)
    assert receipt["rows_in_file"] - receipt["blank_rows_dropped"] - len(receipt["rejects"]) == sheet["rows"]
    assert sheet["rows"] == cur.execute(f"SELECT count(*) FROM {sheet['table']}").fetchone()[0]
    assert len(sheet["guess"]["columns"]) == sheet["cols"]
    assert readers.detect_layout(cur, sheet["table"]) == sheet["guess"]
    for text in [receipt["sentence"], *sheet["warnings"]]:
        assert not BANNED.search(text), text
    kept = [name for name in sheet["guess"]["columns"] if name is not None]
    assert len({name.casefold() for name in kept}) == len(kept) and all(kept)
    assert not any(name.startswith("__") for name in kept)
    assert clean_names(sheet["guess"]["columns"]) == sheet["guess"]["columns"]  # a source node takes them as they are


def test_table_names_with_spaces_and_quotes(cur, tmp_path):
    table = '"my ""raw"" table; drop"'
    (sheet,) = readers.load_file(cur, fx.blank_parts(tmp_path), "blank_parts.csv", lambda index: table)
    assert sheet["table"] == table and sheet["rows"] == 4
    assert readers.detect_layout(cur, table) == sheet["guess"]
    assert readers.raw_rows(cur, table, 2) == [[1, "id", "name", "units"], [3, "1", "Ann", "5"]]
    assert readers.raw_rows(cur, table, 0) == []


# ---------------------------------------------------------------- found by attacking the module


def test_a_line_break_in_a_cell_of_a_three_line_file(cur, tmp_path):
    # DuckDB refuses quoted line breaks on several threads while it pads short rows ("The parallel
    # scanner does not support null_padding in conjunction with quoted new lines"): such files are
    # read on one thread
    path = tmp_path / "break.csv"
    path.write_text('1,a,b\n2,"x\ny",c\n3,d\n')
    sheet = load(cur, path)
    assert cells(cur, sheet) == [["1", "a", "b"], ["2", "x\ny", "c"], ["3", "d", None]]


PIECES = ["a", "Zürich", "x y", " lead", "trail ", '"', '""', "'", "it's", ",", ";", "|", "\t", '5"', "=1+1", "NULL", "N/A",
          "🚚", " ", "日本", "--", "#", "\\", "\\n", "%", "$1,234.50", "(12)", "1e3", "0x1F", "select", "ÿ"]  # fmt: skip


@pytest.mark.parametrize("seed", range(60))
def test_any_well_formed_file_reads_like_pythons_csv_module(cur, tmp_path, seed):
    import random

    rng = random.Random(seed)
    delimiter = rng.choice([",", "\t", ";", "|"])
    columns = rng.choice([2, 3, 5, 9])
    rows = [[f"h{number}" for number in range(columns)]]
    for number in range(rng.choice([1, 2, 5, 40, 300])):
        row = [str(number + 1)]
        for _ in range(columns - 1):
            text = "".join(rng.choice(PIECES) for _ in range(rng.choice([0, 1, 1, 2, 3, 6])))
            if rng.random() < 0.08:  # a cell over several lines
                text = "w" + text.replace(delimiter, "") + rng.choice(["\n", "\r\n", "\n\n"]) + "z"
            row.append(text)
        rows.append(row)
    buffer = io.StringIO(newline="")
    quoting = rng.choice([csv.QUOTE_MINIMAL, csv.QUOTE_ALL])
    csv.writer(buffer, delimiter=delimiter, quoting=quoting, lineterminator=rng.choice(["\n", "\r\n"])).writerows(rows)
    path = tmp_path / "fuzz.csv"
    path.write_bytes(buffer.getvalue().encode(rng.choice(["utf-8", "utf-8-sig", "utf-16"])))
    sheet = load(cur, path)
    expected = [[cell.replace("\r\n", "\n") or None for cell in row] for row in rows]
    kept = [c for c in range(columns) if any(row[c] is not None and row[c].strip(readers._WHITE) for row in expected)]
    assert cells(cur, sheet) == [[row[c] for c in kept] for row in expected]
    assert rids(cur, sheet) == list(range(1, len(rows) + 1))
    receipt = sheet["receipt"]
    assert receipt["delimiter"] == delimiter and receipt["repaired"] == [] and receipt["rejects"] == []
    assert fx.parts_add_up(receipt) and receipt["blank_cols_dropped"] == columns - len(kept)


def test_many_blank_columns_between_the_filled_ones(cur, tmp_path):
    # 120 columns of which every third has content: the table is rewritten once, not altered 80 times
    header = ",".join(f"col_{n}" if n % 3 == 0 else "" for n in range(120))
    rows = [",".join(str(row * n) if n % 3 == 0 else "" for n in range(120)) for row in range(1, 4)]
    path = tmp_path / "gaps.csv"
    path.write_text("\n".join([header, *rows]) + "\n")
    sheet = load(cur, path)
    assert (sheet["cols"], sheet["receipt"]["blank_cols_dropped"]) == (40, 80)
    assert sheet["guess"]["columns"] == [f"col_{n}" for n in range(0, 120, 3)]
    assert fx.table_rows(cur, sheet["table"])[2] == [3, *(str(2 * n) for n in range(0, 120, 3))]
    assert [row[0] for row in cur.execute(f"DESCRIBE {sheet['table']}").fetchall()] == [f"c{n}" for n in range(1, 41)] + ["__rid"]
    assert readers.detect_layout(cur, sheet["table"]) == sheet["guess"]


def test_no_temporary_copy_is_left_behind(cur, tmp_path, monkeypatch):
    spools = tmp_path / "spools"
    spools.mkdir()
    monkeypatch.setattr(readers.tempfile, "tempdir", str(spools))
    load(cur, fx.titled(tmp_path))
    readers.load_file(cur, fx.workbook(tmp_path), "trouble.xlsx", lambda index: f"raw_w_{index}")
    readers.load_text(cur, "a\tb\n1\t2\n", "raw_p")
    monkeypatch.setattr(readers, "_fill_table", lambda *args: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        load(cur, fx.titled(tmp_path))
    with pytest.raises(ZeroDivisionError):
        readers.load_text(cur, "a\tb\n1\t2\n", "raw_p")
    assert list(spools.iterdir()) == []


def test_a_line_too_long_to_be_a_row_is_reported_and_the_rest_loads(cur, tmp_path, monkeypatch):
    monkeypatch.setattr(readers, "_MAX_LINE", 5_000)
    path = tmp_path / "long_line.csv"
    path.write_text("id,note\n1," + "z" * 2_500_000 + "\n2,short\n3,fine\n")  # longer than several reads of the file
    sheet = load(cur, path)
    assert fx.table_rows(cur, sheet["table"]) == [[1, "id", "note"], [3, "2", "short"], [4, "3", "fine"]]
    receipt = sheet["receipt"]
    assert receipt["rejects"] == [{"line": 2, "text": "1," + "z" * 195 + "..."}] and receipt["rejected_rows"] == 1
    assert receipt["sentence"] == "4 rows = 1 header + 2 data + 1 unreadable."
    assert sheet["warnings"] == [
        "1 line not read (over 5,000 characters, AUGER_LINE_CHARS): line 2."
    ]
    assert fx.parts_add_up(receipt)


def test_a_file_without_line_breaks_or_with_nothing_but_overwide_rows_says_so(cur, tmp_path, monkeypatch):
    monkeypatch.setattr(readers, "_MAX_LINE", 5_000)
    path = tmp_path / "blob.csv"
    path.write_text("abc," * 600_000)
    sheet = load(cur, path)
    assert (sheet["table"], sheet["rows"]) == (None, 0)
    assert sheet["receipt"]["sentence"] == "No row read: 1 line of 2,400,000 characters, over 5,000 (AUGER_LINE_CHARS)."  # G12
    assert sheet["receipt"]["rejected_rows"] == 1 and sheet["receipt"]["rows_in_file"] == 1 and fx.parts_add_up(sheet["receipt"])
    assert cur.execute("SELECT count(*) FROM duckdb_tables()").fetchone()[0] == 0
    wide = tmp_path / "wide_only.csv"
    wide.write_text("\n".join(",".join(["x"] * 2100) for _ in range(60)) + "\n")
    sheet = load(cur, wide)
    assert sheet["table"] is None and sheet["receipt"]["rejected_rows"] == 60 and len(sheet["receipt"]["rejects"]) == 50
    assert sheet["receipt"]["sentence"] == "No row read: 60 lines of 2,100 fields, over 2,000 (AUGER_FILE_COLUMNS)."  # G12
    assert fx.parts_add_up(sheet["receipt"])


def test_a_space_between_the_comma_and_the_opening_quote(cur, tmp_path):
    path = tmp_path / "spaced.csv"
    path.write_text('"id", "name", "note"\n1, "Smith, John", "said ""hi"""\n2, "Lee, Ann", "two\nlines"\n3, plain, x\n')
    sheet = load(cur, path)
    assert cells(cur, sheet) == [
        ["id", "name", "note"],
        ["1", "Smith, John", 'said "hi"'],
        ["2", "Lee, Ann", "two\nlines"],
        ["3", " plain", " x"],
    ]
    assert sheet["guess"]["columns"] == ["id", "name", "note"] and sheet["receipt"]["repaired"] == []


def test_text_that_looks_like_numbers_and_dates_is_handed_on_untouched(cur, tmp_path):
    # money, percent, K/M, brackets, decimal commas, yes/no, every date layout, day numbers, padded
    # labels: reading changes none of it; typing is a later, visible step
    sheet = load(cur, fx.typed_text(tmp_path))
    assert cells(cur, sheet) == [[cell or None for cell in row] for row in fx.TYPED_TEXT]
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": fx.TYPED_TEXT[0]}
    assert sheet["totals_rid"] is None and sheet["warnings"] == [] and sheet["receipt"]["data_rows"] == 4


def test_a_very_wide_file_does_not_take_long(cur, tmp_path):
    import time

    width = 1500
    rows = [",".join(f"col {n}" for n in range(width))]
    rows += [",".join(str(row * n % 977) if n % 3 else f"t{n}" for n in range(width)) for row in range(1, 300)]
    rows.append("Total," + ",".join(str(sum(row * n % 977 for row in range(1, 300))) if n % 3 else "" for n in range(1, width)))
    path = tmp_path / "very_wide.csv"
    path.write_text("\n".join(rows) + "\n")
    started = time.perf_counter()
    sheet = load(cur, path)
    seconds = time.perf_counter() - started
    assert (sheet["rows"], sheet["cols"]) == (301, width) and sheet["guess"]["header_row"] == 1
    assert sheet["totals_rid"] == 301 and sheet["receipt"]["data_rows"] == 299
    assert seconds < 5, f"loading a table of {width} columns took {seconds:.1f} s"


# ---------------------------------------------------------------- memory, and the end-of-file mark of DOS


@pytest.mark.parametrize("memory", ["200MB", "1GB"])
def test_a_read_books_no_more_memory_than_a_small_setting_allows(tmp_path, monkeypatch, memory):
    """DuckDB booked 16 x max_line_size = 1 GiB for every read, so under 1 GB no file could be read at all."""
    from app import sqlutil
    from app.config import settings

    monkeypatch.setattr(settings, "MEMORY", memory)
    con = sqlutil.connect()
    try:
        cur = con.cursor()
        path = tmp_path / "many.csv"
        path.write_text("id,site,note\n" + "".join(f"{n},Reno,row {n}\n" for n in range(30_000)))
        sheet = load(cur, path)
        assert sheet["rows"] == 30_001 and cells(cur, sheet)[-1] == ["29999", "Reno", "row 29999"]
        cell = "wide cell " * 600_000  # one row of 6 MB
        long = tmp_path / "long.csv"
        long.write_text(f'id,note\n1,"{cell}"\n2,short\n')
        assert cells(cur, load(cur, long, table="raw_long")) == [["id", "note"], ["1", cell], ["2", "short"]]
        pasted = readers.load_text(cur, "a\tb\n1\t2\n", "raw_pasted")
        assert fx.table_rows(cur, pasted["table"]) == [[1, "a", "b"], [2, "1", "2"]]
    finally:
        con.close()


@pytest.mark.parametrize(
    "data",
    [b"a,b\r\n1,2\r\n3,4\r\n\x1a", b"a,b\r\n1,2\r\n3,4\x1a", b"a,b\n1,2\n3,4\n\x1a\r\n", b"a,b\n1,2\n3,4\n\x1a\x1a", b'a,b\n1,2\n3,"4"\x1a',
     b"a,b\r\n1,2\r\n3,4\x1a\r\n", b"a,b\r1,2\r3,4\r\x1a\r\r"],
    ids=["after the last line end", "after the last cell", "on a line of its own", "twice", "after a closing quote",
         "between the last cell and its line end", "with old Mac line ends"],
)
def test_the_end_of_file_mark_of_dos_is_not_a_row(cur, tmp_path, data):
    path = tmp_path / "old.csv"
    path.write_bytes(data)
    sheet = load(cur, path)
    assert fx.table_rows(cur, sheet["table"]) == [[1, "a", "b"], [2, "1", "2"], [3, "3", "4"]]
    receipt = sheet["receipt"]
    assert receipt["data_rows"] == 2 and receipt["rows_in_file"] == 3 and sheet["warnings"] == [] and fx.parts_add_up(receipt)


def test_the_end_of_file_mark_in_utf_16_and_in_a_paste(cur, tmp_path):
    path = tmp_path / "old16.csv"
    path.write_bytes(b"\xff\xfe" + "a,b\r\n1,2\r\n\x1a".encode("utf-16-le"))
    assert fx.table_rows(cur, load(cur, path)["table"]) == [[1, "a", "b"], [2, "1", "2"]]
    pasted = readers.load_text(cur, "a\tb\n1\t2\n\x1a", "raw_pasted")
    assert fx.table_rows(cur, pasted["table"]) == [[1, "a", "b"], [2, "1", "2"]]


def test_the_end_of_file_mark_is_found_wherever_the_reads_of_the_file_fall():
    whole = "a,b\r\n1,2\r\n3,4\r\n\x1a\r\n"
    for cut in range(len(whole) + 1):
        assert list(readers._lines([whole[:cut], whole[cut:]])) == ["a,b", "1,2", "3,4"], cut
    assert list(readers._lines(["a\n\n", "\n", "b\x1a", "c\n\x1a"])) == ["a", "", "", "b\x1ac"]  # blank lines inside stay lines
    assert list(readers._lines(["\x1a"])) == [] and list(readers._lines([])) == []


def test_a_control_character_inside_the_file_stays_a_cell(cur, tmp_path):
    path = tmp_path / "mid.csv"
    path.write_bytes(b"a,b\n1,x\x1ay\n3,4\n")
    assert fx.table_rows(cur, load(cur, path)["table"]) == [[1, "a", "b"], [2, "1", "x\x1ay"], [3, "3", "4"]]
