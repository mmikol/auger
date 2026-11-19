"""Through the HTTP API (agent readers, 2026-11-18): files in a code page (generality-blind G01), header rows repeated
inside the data (G02), and the refusal of a file over a limit (G12).

Every file is made here; its expected rows are the rows it was made from, never what the reader says.
- G01: one import note names an encoding that is not UTF-8; the import settings list the encodings, show the rows in
  the one picked and keep the pick in the table's settings (recipe), so Undo, a rebuild from the file and the
  downloaded script read the same.
- G02: rows equal to the header (after the white space a column name loses) are removed by the automatic Delete rows
  step and counted in one note; in text files, workbooks and Numbers files; a row that equals the header in some cells
  only stays.
- G12: a refusal names the limit the file went over (fields or characters), the size found and the setting.
"""

from __future__ import annotations

import io
import random
import warnings

import xlsxwriter

from app import cases, config, readers
from tests.verification.ingest_api.test_ingest_kit import drop, families, layout, new_case, node_named, plain, post_files, refused, rows_of

# ---------------------------------------------------------------- G01: code pages

POLISH = [["Imię", "Miasto", "Towar", "Ilość"]] + [
    [name, town, ware, str(n)]
    for n, (name, town, ware) in enumerate(
        [("Łukasz", "Łódź", "żelazko"), ("Małgorzata", "Wrocław", "śrubokręt"), ("Paweł", "Gdańsk", "czajnik"),
         ("Józef", "Białystok", "lodówka"), ("Michał", "Częstochowa", "zmywarka"), ("Zofia", "Kraków", "żarówka")] * 4, start=1)
]  # fmt: skip


def text(rows: list[list[str]], delimiter: str = ";") -> str:
    return "".join(delimiter.join(row) + "\r\n" for row in rows)


def test_a_code_page_file_reads_right_and_one_note_names_it(client) -> None:
    cid = new_case(client)
    answer = drop(client, cid, ("ludzie.csv", text(POLISH).encode("cp1250")))
    assert [note for note in answer["notes"] if "encoding" in note] == ["ludzie.csv: encoding Windows-1250"]
    nid = answer["added"][0]
    assert rows_of(cases.get(cid), nid, "Imię", "Miasto", "Towar") == [tuple(row[:3]) for row in POLISH[1:]]
    assert families(answer, nid)["Ilość"] == "int"


def test_utf_8_and_plain_ascii_get_no_note_and_utf_16_gets_one(client) -> None:
    cid = new_case(client)
    answer = drop(client, cid, ("a.csv", text(POLISH).encode("utf-8")), ("b.csv", b"code;qty\r\nX1;3\r\nX2;4\r\n"),
                  ("c.csv", b"\xff\xfe" + text(POLISH).encode("utf-16-le")))
    assert [note for note in answer["notes"] if "encoding" in note] == ["c.csv: encoding UTF-16 LE"]


def test_the_import_settings_list_the_encodings_and_show_the_rows_in_the_one_picked(client) -> None:
    cid = new_case(client)
    data = text(POLISH).encode("cp1250")
    answer = drop(client, cid, ("ludzie.csv", data))
    fid = next(iter(answer["files"]))
    raw = client.get(f"/api/cases/{cid}/files/{fid}/raw").json()
    assert raw["encoding"] == "Windows-1250" and raw["encodings"][:4] == ["UTF-8", "UTF-16 LE", "UTF-16 BE", "UTF-32"]
    assert "Windows-1250" in raw["encodings"] and "ISO-8859-2" in raw["encodings"]
    assert [row[1:] for row in raw["rows"]] == POLISH
    other = client.get(f"/api/cases/{cid}/files/{fid}/raw", params={"encoding": "Windows-1252"}).json()
    assert other["encoding"] == "Windows-1252"
    assert [row[1:] for row in other["rows"]] == [line.split(";") for line in data.decode("cp1252").splitlines()]
    assert other["guess"]["header_row"] == 1 and other["guess"]["columns"] == data.decode("cp1252").splitlines()[0].split(";")
    message = refused(client.get(f"/api/cases/{cid}/files/{fid}/raw", params={"encoding": "Klingon"}))
    assert "Klingon" in message
    book = drop(client, cid, ("book.xlsx", _workbook({"S": [["a", "b"], ["x", 1]]})))
    book_fid = [fid for fid in book["files"] if book["files"][fid]["name"] == "book.xlsx"][0]
    raw = client.get(f"/api/cases/{cid}/files/{book_fid}/raw").json()
    assert raw["encodings"] == [] and raw["encoding"] is None
    assert "not a text file" in refused(client.get(f"/api/cases/{cid}/files/{book_fid}/raw", params={"encoding": "Windows-1250"}))


def test_a_picked_encoding_is_kept_in_the_recipe_undone_and_read_again_the_same(client) -> None:
    cid = new_case(client)
    data = text(POLISH).encode("iso8859_2")
    answer = drop(client, cid, ("ludzie.csv", data))
    nid = answer["added"][0]
    found = answer["recipe"]["nodes"][nid]["params"]
    assert "encoding" not in found and node_named(answer, "ludzie")[0] == nid
    wrong = data.decode("cp1252").splitlines()
    answer = layout(client, cid, nid, encoding="Windows-1252")
    params = answer["recipe"]["nodes"][nid]["params"]
    assert params["encoding"] == "Windows-1252" and params["columns"] == wrong[0].split(";")
    case = cases.get(cid)
    assert rows_of(case, nid, *params["columns"][:3]) == [tuple(line.split(";")[:3]) for line in wrong[1:]]
    # the database thrown away (SPEC 14: an EDA rebuilds from its files): the file is read again, in the encoding picked
    folder = case.dir
    cases.close_all()
    for name in ("db.duckdb", "db.duckdb.wal"):
        (folder / name).unlink(missing_ok=True)
    assert client.get(f"/api/cases/{cid}/state?wait=1").status_code == 200
    assert rows_of(cases.get(cid), nid, *params["columns"][:3]) == [tuple(line.split(";")[:3]) for line in wrong[1:]]
    # picking the encoding the reader found takes the pick away
    answer = layout(client, cid, nid, encoding="ISO-8859-2", header_row=1, first_row=2)
    params = answer["recipe"]["nodes"][nid]["params"]
    assert "encoding" not in params and params["columns"] == POLISH[0]
    # Undo brings the pick back, Redo takes it away again
    undone = client.post(f"/api/cases/{cid}/undo")
    assert undone.status_code == 200, undone.text[:300]
    assert undone.json()["recipe"]["nodes"][nid]["params"]["encoding"] == "Windows-1252"
    assert rows_of(cases.get(cid), nid, *undone.json()["recipe"]["nodes"][nid]["params"]["columns"][:1]) == [(line.split(";")[0],) for line in wrong[1:]]
    message = refused(client.post(f"/api/cases/{cid}/nodes/{nid}/layout", json={"encoding": "Klingon"}))
    assert "Klingon" in message


def test_the_downloaded_pandas_code_reads_the_file_in_the_encoding_picked(client) -> None:
    cid = new_case(client)
    data = text(POLISH).encode("cp1250")
    nid = drop(client, cid, ("ludzie.csv", data))["added"][0]
    code = client.get(f"/api/cases/{cid}/nodes/{nid}/code").json()
    said = repr(code)
    assert "cp1250" in said, said[:600]
    layout(client, cid, nid, encoding="ISO-8859-2", header_row=1, first_row=2)
    said = repr(client.get(f"/api/cases/{cid}/nodes/{nid}/code").json())
    assert "iso8859-2" in said or "iso8859_2" in said, said[:600]


# ---------------------------------------------------------------- G02: the header repeated inside the data

READINGS = ["station", "reading", "unit", "taken"]


def readings(n: int, seed: int = 3) -> list[list[str]]:
    rng = random.Random(seed)
    return [[rng.choice(["Ost", "Nord", "Süd", "West"]), str(rng.randint(0, 9999)), rng.choice(["hPa", "mm", "°C"]),
             f"2025-11-{rng.randint(1, 28):02d} {rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}"] for _ in range(n)]  # fmt: skip


def test_glued_logs_lose_their_repeated_headers_with_one_note(client) -> None:
    rows = readings(120)
    lines = []
    for at, row in enumerate(rows):
        if at % 30 == 0:  # four logs glued together, each with its own header line
            lines.append(READINGS if at == 0 else [f" {READINGS[0]}", f"{READINGS[1]} ", READINGS[2], READINGS[3]])
        lines.append(row)
    cid = new_case(client)
    answer = drop(client, cid, ("weather.log", text(lines, ",").encode()))
    nid = answer["added"][0]
    assert [note for note in answer["notes"] if "header" in note] == ["weather.log: 3 repeated header rows removed"]
    assert rows_of(cases.get(cid), nid, *READINGS[:3]) == [(a, int(b), c) for a, b, c, _ in rows]
    assert families(answer, nid)["reading"] == "int"
    assert not any("not a number" in note or "not numbers" in note for note in answer["notes"])
    receipt = answer["files"][next(iter(answer["files"]))]["sheets"][0]["receipt"]
    assert receipt["repeated_header_rows"] == 3 and receipt["data_rows"] == 120
    assert receipt["sentence"].startswith("124 rows = 1 header + 120 data + 3 repeated header.")
    steps = answer["recipe"]["nodes"][nid]["steps"]
    deleted = [step for step in steps if step["op"] == "delete_rows"]
    assert len(deleted) == 1 and deleted[0]["auto"] and deleted[0]["params"]["rids"] == ["32", "63", "94"]


def test_a_row_equal_to_the_header_in_some_cells_only_stays(client) -> None:
    rows = readings(40)
    near = ["station", "reading", "mm", "2025-11-03 10:00"]  # two cells are names, two are data: a row of data
    lines = [READINGS, *rows[:20], near, *rows[20:]]
    cid = new_case(client)
    answer = drop(client, cid, ("near.csv", text(lines, ",").encode()))
    nid = answer["added"][0]
    assert not any("repeated header" in note for note in answer["notes"])
    assert len(rows_of(cases.get(cid), nid, "station")) == 41
    assert not [step for step in answer["recipe"]["nodes"][nid]["steps"] if step["op"] == "delete_rows"]


def test_a_header_of_one_cell_is_not_looked_for(client) -> None:
    words = ["word", "hello", "word", "world", "word"]  # one column: "word" may well be a value
    cid = new_case(client)
    answer = drop(client, cid, ("words.csv", text([[w] for w in words], ",").encode() + b"x\r\n"))
    if answer["added"]:
        nid = answer["added"][0]
        assert not any("repeated header" in note for note in answer["notes"])
        assert [row[0] for row in rows_of(cases.get(cid), nid, answer["recipe"]["nodes"][nid]["params"]["columns"][0])].count("word") == 2


def _workbook(sheets: dict[str, list[list]]) -> bytes:
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    for name, rows in sheets.items():
        sheet = book.add_worksheet(name)
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                if value is not None:
                    sheet.write(r, c, value)
    book.close()
    return out.getvalue()


PAGE = ["Produkt", "Menge", "Preis"]


def paged(pages: int, per_page: int) -> tuple[list[list], list[tuple]]:
    """A report printed page by page and pasted into one sheet: the header on top of every page."""
    rng = random.Random(pages * per_page)
    rows, data = [], []
    for page in range(pages):
        rows.append(PAGE)
        for _ in range(per_page):
            row = (rng.choice(["Mutter", "Schraube", "Dübel", "Nagel"]), rng.randint(1, 500), rng.randint(1, 9999) / 100)
            rows.append(list(row))
            data.append(row)
    return rows, data


def test_a_workbook_with_the_header_on_every_page(client) -> None:
    rows, data = paged(5, 18)
    cid = new_case(client)
    answer = drop(client, cid, ("bericht.xlsx", _workbook({"Seiten": rows})))
    nid = answer["added"][0]
    assert [note for note in answer["notes"] if "header" in note] == ["bericht.xlsx: 4 repeated header rows removed"]
    assert rows_of(cases.get(cid), nid, *PAGE) == [(name, qty, price) for name, qty, price in data]
    assert families(answer, nid)["Menge"] == "int" and families(answer, nid)["Preis"] == "decimal"


def test_a_numbers_file_with_the_header_on_every_page(client, tmp_path) -> None:
    from numbers_parser import Document

    rows, data = paged(3, 12)
    doc = Document(num_rows=len(rows), num_cols=3)
    table = doc.sheets[0].tables[0]
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.write(r, c, value)
    path = tmp_path / "bericht.numbers"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        doc.save(str(path))
    cid = new_case(client)
    answer = drop(client, cid, ("bericht.numbers", path.read_bytes()))
    nid = answer["added"][0]
    assert [note for note in answer["notes"] if "header" in note] == [f"bericht.numbers: 2 repeated header rows removed"]
    assert rows_of(cases.get(cid), nid, *PAGE) == [(name, qty, price) for name, qty, price in data]


def test_a_header_of_names_and_units_repeated_goes_whole(client) -> None:
    head = [["Ort", "Regen", "Wind"], ["", "mm", "km/h"]]
    rng = random.Random(9)
    body = [[rng.choice(["Bern", "Chur", "Sion"]), str(rng.randint(0, 80)), str(rng.randint(0, 120))] for _ in range(30)]
    lines = [*head, *body[:15], *head, *body[15:]]
    cid = new_case(client)
    answer = drop(client, cid, ("wetter.csv", text(lines, ",").encode()))
    nid = answer["added"][0]
    columns = answer["recipe"]["nodes"][nid]["params"]["columns"]
    assert columns == ["Ort", "Regen (mm)", "Wind (km/h)"]
    assert [note for note in answer["notes"] if "header" in note] == ["wetter.csv: 2 repeated header rows removed"]
    assert rows_of(cases.get(cid), nid, *columns) == [(a, int(b), int(c)) for a, b, c in body]


def test_another_header_row_looks_again(client) -> None:
    rows = readings(30)
    lines = [["Log of the stations"], READINGS, *rows[:10], READINGS, *rows[10:]]
    cid = new_case(client)
    answer = drop(client, cid, ("titled.csv", text(lines, ",").encode()))
    nid = answer["added"][0]
    assert answer["recipe"]["nodes"][nid]["params"]["header_row"] == 2
    assert len(rows_of(cases.get(cid), nid, "station")) == 30
    answer = layout(client, cid, nid, header_row=None, first_row=2)  # no header: every row is data, nothing repeats
    assert not [step for step in answer["recipe"]["nodes"][nid]["steps"] if step["op"] == "delete_rows"]
    assert len(rows_of(cases.get(cid), nid, "Column A")) == 32
    answer = layout(client, cid, nid, header_row=2, first_row=3)
    assert [step["params"]["rids"] for step in answer["recipe"]["nodes"][nid]["steps"] if step["op"] == "delete_rows"] == [["13"]]
    assert len(rows_of(cases.get(cid), nid, "station")) == 30


def test_more_repeats_than_the_limit_are_kept_and_said(client, monkeypatch) -> None:
    monkeypatch.setattr(config.limits, "HEADER_REPEATS_MAX", 2)
    rows = readings(50)
    lines = []
    for at, row in enumerate(rows):
        if at % 10 == 0:
            lines.append(READINGS)
        lines.append(row)
    cid = new_case(client)
    answer = drop(client, cid, ("many.csv", text(lines, ",").encode()))
    nid = answer["added"][0]
    said = [note for note in answer["notes"] if "header" in note.lower()]
    assert said == ["many.csv: header repeated over 2 times; first 2 removed (AUGER_HEADER_REPEATS_MAX)"]
    assert len(rows_of(cases.get(cid), nid, "station")) == 52


# ---------------------------------------------------------------- G12: the refusal names the limit hit


def test_a_file_too_wide_is_refused_naming_fields_the_number_and_the_setting(client, monkeypatch) -> None:
    monkeypatch.setattr(readers, "_MAX_COLUMNS", 40)
    cid = new_case(client)
    wide = "".join(",".join(f"v{r}_{c}" for c in range(55)) + "\n" for r in range(6)).encode()
    message = post_files(client, cid, ("wide.csv", wide)).json()["failed"][0]["message"]
    assert message == '"wide.csv": no row read: 6 lines of 55 fields, over 40 (AUGER_FILE_COLUMNS).'
    plain(message)


def test_a_file_of_long_lines_is_refused_naming_characters_the_number_and_the_setting(client, monkeypatch) -> None:
    monkeypatch.setattr(readers, "_MAX_LINE", 2_000)
    cid = new_case(client)
    lines = [("x" * size) + ",1" for size in (2_500, 3_998)]
    message = post_files(client, cid, ("long.csv", "\n".join(lines).encode())).json()["failed"][0]["message"]
    assert message == '"long.csv": no row read: 2 lines of up to 4,000 characters, over 2,000 (AUGER_LINE_CHARS).'


def test_a_file_over_both_limits_names_both(client, monkeypatch) -> None:
    monkeypatch.setattr(readers, "_MAX_COLUMNS", 40)
    monkeypatch.setattr(readers, "_MAX_LINE", 2_000)
    cid = new_case(client)
    data = (",".join(["w"] * 50) + "\n" + "y" * 2_100 + "\n").encode()
    message = post_files(client, cid, ("both.csv", data)).json()["failed"][0]["message"]
    assert message == '"both.csv": no row read: 1 line of 50 fields, over 40 (AUGER_FILE_COLUMNS); 1 line of 2,100 characters, over 2,000 (AUGER_LINE_CHARS).'


# ---------------------------------------------------------------- old binary Excel (.xls): read by python-calamine


def test_an_old_binary_excel_file_reads_like_a_workbook(client) -> None:
    from tests.verification.ingest.xls_writer import xls

    rows, data = paged(3, 10)
    sheets = {"Seiten": rows, "Notizen": [["intern", "x"], ["nur für uns", "y"]]}
    cid = new_case(client)
    answer = drop(client, cid, ("bericht.xls", xls(sheets, hidden=("Notizen",))))
    nid = answer["added"][0]
    assert "bericht.xls: hidden sheet skipped: Notizen" in answer["notes"]
    assert "bericht.xls: 2 repeated header rows removed" in answer["notes"]
    assert rows_of(cases.get(cid), nid, *PAGE) == [(name, qty, price) for name, qty, price in data]
    assert families(answer, nid) == {"Produkt": "text", "Menge": "int", "Preis": "decimal"}
    flags = {"Ware": ["Dübel", "Żarówka", "Σφήνα", "Шуруп"], "Aktiv": [True, False, True, None]}
    answer = drop(client, cid, ("flags.xls", xls({"S": [list(flags), *zip(*flags.values())]})))
    nid = answer["added"][0]
    assert rows_of(cases.get(cid), nid, "Ware", "Aktiv") == [("Dübel", True), ("Żarówka", False), ("Σφήνα", True), ("Шуруп", None)]
