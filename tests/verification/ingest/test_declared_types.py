"""G08 (.build/generality-blind.md, agent infer): a type the file declares wins over the name rule.

A Parquet / Arrow type, a JSON number or true / false, and a number, date or yes/no cell of a workbook (Excel, Numbers)
keep their family whatever the column is called; the name ("Kundennummer", "n° client", "注文_id") only breaks a tie
the values of TEXT cells leave, and not even then when the values are quantities (below zero, decimals, or repeating
from single digits up and spread thin over their range). Every decision says why in one short note.

Every dataset here is made up for this file (German, French, Japanese, Greek, Korean, Turkish names; stock, payroll,
lab, ferry data) - none is a test dataset that found the gap. Expected types are worked out from the rule above.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import random
import warnings
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import xlsxwriter
from numbers_parser import Document

from app import declared
from app import typeparse as tp
from app.config import limits
from app.infer import infer_types
from app.sqlutil import qi
from tests.verification.ingest.test_infer import check_shape, connect, kinds, load, note
from tests.verification.ingest_api.test_ingest_kit import drop, new_case


@pytest.fixture()
def con():
    con = connect()
    yield con
    con.close()


def infer(con, columns: dict[str, list], declared_types: dict[str, str] | None = None) -> dict:
    load(con, columns)
    out = infer_types(con.cursor(), "t", list(columns), declared=declared_types)
    check_shape(con, out, columns)
    return out


# ---------------------------------------------------------------- what the reader keeps per column


def test_one_typed_block_with_other_kinds_above_and_below_is_declared():
    cells = declared.Cells()
    rows = [
        ["Lager", "Menge", "Preis", "Geprüft", "Datum", "Zeit"],  # the names
        [None, None, None, None, None, None],
        ["Nord", 3.0, 2.5, True, dt.date(2026, 3, 1), dt.datetime(2026, 3, 1, 8, 30)],
        ["Süd", 12.0, float("nan"), False, dt.date(2026, 3, 2), dt.datetime(2026, 3, 2)],
        ["West", "", 7.25, None, "", dt.datetime(2026, 3, 3)],
        ["Quelle: Inventur", None, None, None, None, None],  # a footnote
    ]
    for number, row in enumerate(rows, start=1):
        if any(value not in (None, "") for value in row):
            cells.add(number, row)
    got = declared.columns(cells, [1, 2, 3, 4, 5, 6], shift=10)
    assert got == [
        None,  # text only
        ["int", 13, 14, 11, None],  # 3 and 12; the blank of row 5 says nothing
        ["decimal", 13, 15, 11, None],  # NaN is a blank, as the reader writes it
        ["bool", 13, 14, 11, None],
        ["date", 13, 14, 11, None],
        ["datetime", 13, 15, 11, None],  # one cell with a time of day
    ]
    assert declared.columns(cells, [2, 5], shift=0) == [["int", 3, 4, 1, None], ["date", 3, 4, 1, None]]


def test_a_column_whose_kinds_change_more_than_once_declares_nothing():
    cells = declared.Cells()
    for number, value in enumerate(["Betrag", 10.0, "n/a", 12.0, 13.0], start=1):
        cells.add(number, [value])
    assert declared.columns(cells, [1]) == [None]  # a number again after a text below the numbers
    two = declared.Cells()
    for number, value in enumerate(["Wert", 1.0, dt.date(2026, 1, 1), 2.0], start=1):
        two.add(number, [value])
    assert declared.columns(two, [1]) == [None]  # numbers and dates
    tail = declared.Cells()
    for number, value in enumerate(["Wert", 1.0, 2.0, dt.date(2026, 1, 1)], start=1):
        tail.add(number, [value])
    assert declared.columns(tail, [1]) == [["int", 2, 3, 1, 4]]  # a date below the numbers counts as another kind


def test_the_data_rows_decide_whether_the_declaration_holds():
    sheet = {"declared": [["int", 3, 40, 2, 42], None, ["decimal", 3, 40, 1, None]]}
    base = {"header_row": 2, "first_row": 3, "last_row": 40, "columns": ["Kundennummer", "Name", "Saldo"]}
    assert declared.of_table(sheet, base) == {"Kundennummer": "int", "Saldo": "decimal"}
    assert declared.of_table(sheet, {**base, "last_row": None}) == {"Saldo": "decimal"}  # the footnote of row 42 is data
    assert declared.of_table(sheet, {**base, "last_row": 41}) == {"Kundennummer": "int", "Saldo": "decimal"}
    assert declared.of_table(sheet, {**base, "header_row": None, "first_row": 2}) == {"Saldo": "decimal"}  # the names are data
    assert declared.of_table(sheet, {**base, "first_row": 41, "last_row": None}) == {}  # past the numbers: nothing typed
    assert declared.of_table(sheet, {**base, "columns": [None, "Name", "Saldo"]}) == {"Saldo": "decimal"}
    assert declared.of_table({}, base) == {} and declared.of_table({"declared": "x"}, base) == {}
    assert declared.of_table({"declared": [["text", 1, 2, None, None]]}, base) == {}  # not a family a file declares


def test_parquet_declares_every_type_json_only_numbers_and_yes_no():
    kinds_ = ["BIGINT", "DOUBLE", "DECIMAL(18,2)", "BOOLEAN", "DATE", "TIMESTAMP WITH TIME ZONE", "VARCHAR", "STRUCT(a INTEGER)"]
    parquet = declared.columns(declared.Cells.of_types(kinds_, json=False, first=2), list(range(1, 9)))
    assert [entry and entry[0] for entry in parquet] == ["int", "decimal", "decimal", "bool", "date", "datetime", None, None]
    assert parquet[0] == ["int", 2, None, 1, None]  # row 1 holds the names; every row after it is the column's
    json_ = declared.columns(declared.Cells.of_types(kinds_, json=True, first=2), list(range(1, 9)))
    assert [entry and entry[0] for entry in json_] == ["int", "decimal", "decimal", "bool", None, None, None, None]


# ---------------------------------------------------------------- the decision (infer.py)


def test_a_declared_number_stays_a_number_under_any_name(con):
    customers = [str(i) for i in random.Random("kunden").sample(range(1, 121), 120)]
    out = infer(con, {
        "Kundennummer": customers,  # an identifier's name, every value different: text when the file declares nothing
        "n° client": [str(483_210 + i * 7) for i in range(120)],  # one length of 6 digits, all different: the shape rule
        "注文_id": [str(i % 9 + 1) for i in range(120)],
        "Lieferdatum": [str(46_000 + i) for i in range(120)],  # spreadsheet day numbers under a date's name
        "Stichtag": [f"2026{(i % 12) + 1:02d}{(i % 28) + 1:02d}" for i in range(120)],  # packed dates, by their digits
        "Konto": [str(10**16 + i) for i in range(120)],  # 17 digits: more than a number keeps exactly
    }, {name: "int" for name in ("Kundennummer", "n° client", "注文_id", "Lieferdatum", "Stichtag", "Konto")})
    assert out["types"] == {
        "Kundennummer": {"to": "int"}, "n° client": {"to": "int"}, "注文_id": {"to": "int"}, "Lieferdatum": {"to": "int"},
        "Stichtag": {"to": "int"}, "Konto": {"to": "text", "id": True},
    }  # fmt: skip
    said = note(out, "declared", "Kundennummer")
    assert said["text"] == "Kundennummer: Whole number, as the file declares it." and said["level"] == "note"
    assert said["fixes"][0]["step"]["params"]["columns"] == {"Kundennummer": {"to": "text", "id": True}}
    assert note(out, "declared", "n° client")["text"] == "n° client: Whole number, as the file declares it."
    assert [n["col"] for n in out["notes"] if n["kind"] == "declared"] == ["Kundennummer", "n° client", "注文_id"]
    assert note(out, "identifier", "Konto")["text"] == "Konto stays text: its values have up to 17 digits, more than a number keeps exactly."
    # the same text cells from a text file: the name and the shape decide as before
    plain = infer(con, {"Kundennummer": customers, "n° client": [str(483_210 + i * 7) for i in range(120)]})
    assert plain["types"] == {"Kundennummer": {"to": "text", "id": True}, "n° client": {"to": "text", "id": True}}
    assert kinds(plain["notes"]) == ["identifier", "identifier"]


def test_declared_numbers_are_written_with_a_point_and_take_no_part_in_the_tables_decimal_sign(con):
    # a workbook's number cells (written 1.125 by the reader) beside text cells with a decimal comma: 1.125 stays 1.125
    out = infer(con, {"Gewicht": ["1.125", "2.5", "3.375", "1.000"], "Preis": ["3,50", "12,75", "0,99", "1.234,00"]},
                {"Gewicht": "decimal"})
    assert out["types"] == {"Gewicht": {"to": "decimal"}, "Preis": {"to": "decimal", "clean": True, "decimal_comma": True}}
    got = con.execute(f"SELECT list({tp.parse_sql(qi('Gewicht'), out['types']['Gewicht'])} ORDER BY __rid) FROM t").fetchone()[0]
    assert got == [1.125, 2.5, 3.375, 1.0] and out["notes"] == []
    # the same text cells from a text file follow the table's decimal comma (SPEC 30)
    plain = infer(con, {"Gewicht": ["1.125", "2.250", "3.375", "1.000"], "Preis": ["3,50", "12,75", "0,99", "1.234,00"]})
    assert plain["types"]["Gewicht"] == {"to": "int", "clean": True, "decimal_comma": True}


def test_declared_dates_yes_no_and_decimals_are_read_as_such(con):
    out = infer(con, {
        "ημερομηνία_id": ["2026-03-01", "2026-03-02 14:30:00", None],
        "확인": ["TRUE", "FALSE", "TRUE"],
        "Tutar No": ["12.5", "-3", "7"],
    }, {"ημερομηνία_id": "datetime", "확인": "bool", "Tutar No": "decimal"})
    assert out["types"] == {
        "ημερομηνία_id": {"to": "datetime", "formats": ["%Y-%m-%d", "%Y-%m-%d %H:%M:%S"]},
        "확인": {"to": "bool"}, "Tutar No": {"to": "decimal"},
    }  # fmt: skip


# ---------------------------------------------------------------- text cells: the name breaks a tie, quantities aside


def test_values_that_are_quantities_beat_an_identifiers_name(con):
    out = infer(con, {
        "Bestellnummer": [str(i % 40 + 1) for i in range(60)] + ["-5"],  # one value below zero
        "n° commande": [str(i) for i in range(1, 41)] + ["2.5"],  # one value with decimals
        "注文_id": ["7", "3", "99", "12"] * 25,  # four values from 3 to 99, each 25 times: spread thin
    })
    assert out["types"] == {"Bestellnummer": {"to": "int"}, "n° commande": {"to": "decimal"}, "注文_id": {"to": "int"}}
    assert note(out, "measures", "Bestellnummer")["text"] == (
        "Bestellnummer: Whole number although its name reads as an identifier: 1 value is below zero."
    )
    assert note(out, "measures", "n° commande")["text"].endswith(": 1 value has decimals.")
    assert note(out, "measures", "注文_id")["text"] == (
        "注文_id: Whole number although its name reads as an identifier: 4 different values from 3 to 99 repeat."
    )
    assert note(out, "measures", "注文_id")["fixes"][0]["step"]["params"]["columns"] == {"注文_id": {"to": "text", "id": True}}


def test_keys_and_codes_keep_the_tie_break_of_their_name(con):
    rng = random.Random("ferry")
    out = infer(con, {
        "customer_id": [str(rng.randint(1, 50)) for _ in range(500)] + [str(i) for i in range(1, 51)],  # repeats, fills 1..50
        "Kundennummer": [str(i) for i in rng.sample(range(1, 121), 120)],  # every value once
        "posta_kodu": ["34710", "06420", "35210"] * 20,  # Turkish postal codes: a leading zero
        "zip": ["94105"] * 5 + ["2134"] * 5,  # 2134 lost the zero of 02134: one length of its own, no single digits
        "item_no": [str(i % 20 + 1) for i in range(400)],  # 1 to 20, every one used: a tie, the name decides
    })
    assert out["types"] == {name: {"to": "text", "id": True} for name in out["types"]}
    assert {n["kind"] for n in out["notes"]} <= {"identifier", "lost_zeros"}


def test_how_thin_spread_thin_is_is_a_setting(con, monkeypatch):
    cells = {"注文_id": ["7", "3", "99", "12"] * 25}  # 4 different values over the 97 whole numbers from 3 to 99
    assert infer(con, cells)["types"]["注文_id"] == {"to": "int"}
    monkeypatch.setattr(limits, "ID_FILL_PERCENT", 4)  # 4 of 97 is more than 4 % of them is not
    assert infer(con, cells)["types"]["注文_id"] == {"to": "text", "id": True}


# ---------------------------------------------------------------- through the import, file by file


def _families(client, cid: str, nid: str) -> dict[str, str]:
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    return {column["name"]: column["family"] for column in state["nodes"][nid]["columns"]}


def _types_step(answer: dict, nid: str) -> dict:
    steps = [step for step in answer["recipe"]["nodes"][nid]["steps"] if step["op"] == "set_types"]
    return steps[0]["params"]["columns"] if steps else {}


def test_an_excel_sheet_declares_its_number_cells(client):
    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    sheet = book.add_worksheet("Personal")
    day = book.add_format({"num_format": "dd.mm.yyyy"})
    sheet.write_row(0, 0, ["Lohnabrechnung März 2026"])  # a title line
    sheet.write_row(2, 0, ["Personalnummer", "Kostenstelle Nr.", "Brutto", "Eintritt", "Aktiv"])
    rng = random.Random("lohn")
    for r in range(3, 43):
        sheet.write_number(r, 0, 7000 + r)  # number cells under an identifier's name
        sheet.write_string(r, 1, str(rng.choice([110, 120, 130])))  # text cells under one: the name decides
        sheet.write_number(r, 2, rng.randint(250_000, 900_000) / 100)
        sheet.write_datetime(r, 3, dt.datetime(2020, 1, 1) + dt.timedelta(days=r * 30), day)
        sheet.write_boolean(r, 4, r % 3 == 0)
    sheet.write_row(44, 0, ["Quelle: Lohnbuchhaltung"])  # a footnote
    book.close()
    cid = new_case(client)
    answer = drop(client, cid, ("lohn.xlsx", out.getvalue()))
    (nid,) = answer["added"]
    assert _families(client, cid, nid) == {
        "Personalnummer": "int", "Kostenstelle Nr.": "text", "Brutto": "decimal", "Eintritt": "date", "Aktiv": "bool",
    }  # fmt: skip
    assert _types_step(answer, nid)["Kostenstelle Nr."] == {"to": "text", "id": True}


def test_parquet_and_json_numbers_keep_their_type_and_json_strings_do_not(client, tmp_path):
    rng = random.Random("laboratorio")
    n = 60
    table = pa.table({
        "id": pa.array(range(1, n + 1), pa.int64()),
        "αριθμός_δείγματος": pa.array([500_000 + i * 13 for i in range(n)], pa.int64()),  # 6 digits, all different
        "μέτρηση": pa.array([rng.randint(1, 999) / 10 for _ in range(n)], pa.float64()),
        "κωδικός": pa.array([f"{rng.randint(1, 999):05d}" for _ in range(n)], pa.string()),  # text with zeros
    })
    buffer = io.BytesIO()
    pq.write_table(table, buffer)
    records = [{"pedido_id": 9000 + i, "ref_no": str(100 + i), "importe": round(rng.uniform(1, 500), 2), "pagado": i % 2 == 0}
               for i in range(n)]  # fmt: skip
    cid = new_case(client)
    answer = drop(client, cid, ("muestras.parquet", buffer.getvalue()), ("pedidos.json", json.dumps(records)))
    parquet_nid, json_nid = answer["added"]
    assert _families(client, cid, parquet_nid) == {"id": "int", "αριθμός_δείγματος": "int", "μέτρηση": "decimal", "κωδικός": "text"}
    assert _families(client, cid, json_nid) == {"pedido_id": "int", "ref_no": "text", "importe": "decimal", "pagado": "bool"}
    assert _types_step(answer, json_nid)["ref_no"] == {"to": "text", "id": True}  # a JSON string declares nothing


def test_a_numbers_table_declares_its_number_cells(client, tmp_path):
    doc = Document(num_rows=1, num_cols=1)
    table = doc.sheets[0].tables[0]
    rows = [["Bilet No", "Sefer", "Ücret", "Kalkış"]] + [
        [40_000 + i, f"S{i % 4}", 125.5 + i, dt.datetime(2026, 5, 1) + dt.timedelta(hours=i)] for i in range(30)
    ]  # Turkish ferry tickets
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.write(r, c, value)
    path = Path(tmp_path) / "feribot.numbers"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        doc.save(str(path))
    cid = new_case(client)
    answer = drop(client, cid, ("feribot.numbers", path.read_bytes()))
    (nid,) = answer["added"]
    assert _families(client, cid, nid) == {"Bilet No": "int", "Sefer": "text", "Ücret": "decimal", "Kalkış": "datetime"}
