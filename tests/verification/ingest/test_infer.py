"""app.infer (SPEC 6): which type each column of an all-text table gets, and what the user is told.

Every count a note states is checked against an independent count (Python, or a hand-written
query); the practice case in tests/fixtures/late_deliveries must come out right.
"""

from __future__ import annotations

import csv
import json
import re
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import duckdb
import pytest
from python_calamine import CalamineWorkbook

from app import infer
from app import typeparse as tp
from app.infer import infer_types
from app.sqlutil import lit, qi

CASE = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "late_deliveries"
BANNED = re.compile(r"\b(null|tuple|cardinality|predicate|p-value|significant|standard deviation|outlier|regex)\b", re.I)
KINDS = {"stray_cells", "mostly", "identifier", "lost_zeros", "squashed_numbers", "mixed_currencies", "date_formats",
         "day_or_month", "two_date_orders", "time_zones", "day_numbers", "spaces", "not_checked", "decimal_sign",
         "declared", "measures"}  # fmt: skip
STEP_PARAMS = {"set_types": {"columns"}, "formula": {"name", "expr"}}  # SPEC 3.5


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(
        ":memory:", config={"autoinstall_known_extensions": False, "autoload_known_extensions": False, "threads": 2}
    )
    con.execute("SET ieee_floating_point_ops = false")
    con.execute("SET TimeZone = 'UTC'")
    return con


@pytest.fixture()
def con():
    con = connect()
    yield con
    con.close()


def load(con, columns: dict[str, list], table: str = "t", rid: bool = True, first_rid: int = 1) -> None:
    """An all-text table with one column per key and the hidden row id column (the row's number as BIGINT)."""
    names = list(columns)
    height = max(len(cells) for cells in columns.values()) if columns else 0
    defs = [f"{qi(name)} VARCHAR" for name in names] + (["__rid BIGINT"] if rid else [])
    con.execute(f"CREATE OR REPLACE TABLE {qi(table)} ({', '.join(defs)})")
    rows = [
        [columns[name][i] if i < len(columns[name]) else None for name in names] + ([first_rid + i] if rid else [])
        for i in range(height)
    ]
    if rows:
        con.executemany(f"INSERT INTO {qi(table)} VALUES ({', '.join('?' * len(defs))})", rows)


def run(con, columns: dict[str, list], delimiter: str | None = None, **kwargs) -> dict:
    load(con, columns, **kwargs)
    out = infer_types(con.cursor(), "t", list(columns), delimiter=delimiter)
    check_shape(con, out, columns)
    return out


def one(con, cells: list, name: str = "x") -> tuple[dict, list[dict]]:
    """(TypeSpec, notes) of a single column."""
    out = run(con, {name: cells})
    return out["types"][name], out["notes"]


def note(out_or_notes, kind: str, col: str | None = None) -> dict:
    notes = out_or_notes["notes"] if isinstance(out_or_notes, dict) else out_or_notes
    found = [n for n in notes if n["kind"] == kind and (col is None or n["col"] == col)]
    assert len(found) == 1, (kind, col, [(n["kind"], n["col"]) for n in notes])
    return found[0]


def kinds(notes: list[dict]) -> list[str]:
    return [n["kind"] for n in notes]


def check_shape(con, out: dict, columns: dict[str, list]) -> None:
    """What every result must satisfy: the documented fields, plain words, filters and steps of the SPEC,
    and counts that match what the type really does to the cells."""
    assert set(out) == {"types", "tidy", "notes"}
    assert list(out["types"]) == [name for name in columns if name not in ("__rid", "__ord")]
    for name, spec in out["types"].items():
        assert spec["to"] in ("text", "int", "decimal", "bool", "date", "datetime"), name
        assert set(spec) <= {"to", "formats", "clean", "percent", "decimal_comma", "multipliers", "blanks", "day_first",
                             "excel_serial", "id", "currency", "currencies"}, spec  # fmt: skip
        con.execute(f"SELECT {tp.parse_sql(qi(name), spec)} FROM t").fetchall()  # the spec compiles and runs
    assert all(out["types"][name]["to"] == "text" for name in out["tidy"])
    assert set(out["tidy"]) == {n["col"] for n in out["notes"] if n["kind"] == "spaces"}
    for n in out["notes"]:
        assert {"col", "kind", "level", "text"} <= set(n) and n["kind"] in KINDS and n["level"] in ("red", "amber", "note"), n
        assert n["col"] in columns and n["col"] in n["text"], n
        assert not BANNED.search(n["text"].replace('"NULL"', "").replace('"null"', "")), n["text"]
        assert n["text"].endswith("."), n["text"]
        assert n["kind"] == "spaces" or "  " not in n["text"].replace(n["col"], ""), n["text"]  # spaces shows them
        if n.get("show") is not None:
            show = n["show"]
            assert set(show) == {"col", "op", "value"} and show["col"] == "__rid" and show["op"] == "in", show
            assert show["value"] and all(isinstance(rid, str) for rid in show["value"]) and len(show["value"]) <= 5000
        for fix in n.get("fixes", []):
            assert set(fix) == {"label", "step", "assumption"} and set(fix["step"]) == {"op", "params"}, fix
            assert set(fix["step"]["params"]) == STEP_PARAMS[fix["step"]["op"]], fix
            assert not BANNED.search(fix["label"] + fix["assumption"])
        col = qi(n["col"])
        said = f"{col} IS NOT NULL AND trim({col}, {lit(tp.WHITE)}) <> ''"
        if n["kind"] == "stray_cells":  # the cells that say something and come out blank, counted by hand
            spec = out["types"][n["col"]]
            lost = con.execute(f"SELECT count(*) FROM t WHERE {tp.parse_sql(col, spec)} IS NULL AND {said}").fetchone()[0]
            assert n["rows"] == lost and (n["show"] is None or len(n["show"]["value"]) == min(lost, 5000)), n
            assert sum(example["rows"] for example in n["examples"]) <= lost and n["blank_words"] <= lost
        if n["kind"] == "mostly":  # the cells the suggested type would turn blank, blank words aside
            words = ", ".join(lit(word.lower()) for word in n["spec"].get("blanks", [])) or "''"
            lost = con.execute(
                f"SELECT count(*) FROM t WHERE {tp.parse_sql(col, n['spec'])} IS NULL AND {said} "
                f"AND lower(trim({col}, {lit(tp.WHITE)})) NOT IN ({words})"
            ).fetchone()[0]
            assert n["rows"] == lost and (n["show"] is None or len(n["show"]["value"]) == min(lost, 5000)), n
        if n["kind"] in ("mixed_currencies", "two_date_orders") and n["show"] is not None:
            assert len(n["show"]["value"]) == min(n["rows"], 5000), n
        if n["kind"] == "spaces" and columns.get(n["col"]):  # counted in Python, cell by cell
            assert n["rows"] == sum(untidy(cell) for cell in columns[n["col"]]), n


def untidy(cell: str | None) -> bool:
    """A cell that says something and has spaces at either end, doubled spaces, or invisible characters."""
    if cell is None or not cell.strip(tp.WHITE):
        return False
    odd = "\u00a0\u202f\u2007\u200b\ufeff"
    return cell != cell.strip(tp.WHITE) or "  " in cell or any(ch in cell for ch in odd)


# ---------------------------------------------------------------- the practice case


def read_csv_rows(name: str) -> tuple[list[str], list[list[str]]]:
    with open(CASE / name, newline="", encoding="utf-8") as handle:
        rows = list(csv.reader(handle))
    return rows[0], rows[1:]


def load_file(con, name: str) -> tuple[list[str], list[list[str]]]:
    """A practice file as readers.py hands it over: all text, empty cells missing, __rid = the line in the file.

    DuckDB reads the file with explicit settings; the rows come back from Python's csv module as well,
    so every expectation is worked out without DuckDB.
    """
    header, rows = read_csv_rows(name)
    columns = ", ".join(f"{lit(h)}: 'VARCHAR'" for h in header)
    con.execute(
        f"CREATE OR REPLACE TABLE t AS SELECT *, row_number() OVER () + 1 AS __rid FROM read_csv({lit(str(CASE / name))}, "
        f"auto_detect=false, header=true, all_varchar=true, delim=',', quote='\"', escape='\"', columns={{{columns}}})"
    )
    first = qi(header[0])
    loaded = con.execute(f"SELECT list(coalesce({first}, '') ORDER BY __rid), max(__rid) FROM t").fetchone()
    assert loaded == ([row[0] for row in rows], len(rows) + 1)  # same rows, same order, as the csv module reads
    return header, rows


def test_practice_shipments_come_out_with_the_right_types(con):
    header, rows = load_file(con, "shipments.csv")
    out = infer_types(con.cursor(), "t", header)
    check_shape(con, out, dict.fromkeys(header, []))
    both = {"to": "date", "formats": ["%Y-%m-%d", "%m/%d/%Y"], "day_first": False}
    assert out["types"] == {
        "shipment_id": {"to": "text", "id": True}, "order_id": {"to": "text", "id": True},
        "ship_date": both, "promised_date": both, "delivered_date": both,
        "origin_dc": {"to": "text"}, "dest_region": {"to": "text"}, "carrier": {"to": "text"},
        "service_level": {"to": "text"}, "product_family": {"to": "text"}, "units": {"to": "int"},
        "weight": {"to": "decimal"}, "weight_uom": {"to": "text"},
        "freight_cost": {"to": "decimal", "clean": True, "blanks": ["N/A"], "currency": "$"}, "status": {"to": "text"},
    }  # fmt: skip
    col = {h: [row[i] for row in rows] for i, h in enumerate(header)}

    # freight_cost: the "N/A" cells are reported, with their rows, and are the only cells that turn blank
    na_lines = [str(i + 2) for i, cell in enumerate(col["freight_cost"]) if cell == "N/A"]
    stray = note(out, "stray_cells")
    assert stray["col"] == "freight_cost" and stray["rows"] == stray["blank_words"] == len(na_lines) == 58
    assert stray["examples"] == [{"text": "N/A", "rows": 58, "blank_word": True}] and stray["level"] == "note"
    assert stray["show"] == {"col": "__rid", "op": "in", "value": na_lines}
    assert stray["text"] == 'freight_cost: 58 of 24,070 filled cells are not numbers: "N/A" x58; read as blank.'
    money = [Decimal(cell.replace("$", "").replace(",", "")) for cell in col["freight_cost"] if cell != "N/A"]
    total, filled = con.execute(
        f"SELECT sum(x), count(x) FROM (SELECT {tp.parse_sql('freight_cost', out['types']['freight_cost'])} AS x FROM t)"
    ).fetchone()
    assert filled == len(money) == 24012 and round(Decimal(repr(total)), 2) == sum(money)

    # dates: both ways of writing are read, month first, and the m/d/yyyy rows are the Reno rows (truth.json)
    truth = json.loads((CASE / "truth.json").read_text())
    assert any("Reno rows use m/d/yyyy" in trap for trap in truth["traps"])
    for name in ("ship_date", "promised_date", "delivered_date"):
        slashed = [i for i, cell in enumerate(col[name]) if "/" in cell]
        assert slashed and all(col["origin_dc"][i] == "Reno NV" for i in slashed)
        formats = note(out, "date_formats", name)["formats"]
        assert [(f["format"], f["rows"]) for f in formats] == [
            ("%Y-%m-%d", sum("-" in cell for cell in col[name])), ("%m/%d/%Y", len(slashed)),
        ]  # fmt: skip
        got = [row[0] for row in con.execute(f"SELECT {tp.parse_sql(name, out['types'][name])} FROM t ORDER BY __rid").fetchall()]
        want = []
        for cell in col[name]:
            if "/" in cell:
                month, day, year = (int(part) for part in cell.split("/"))
                want.append(date(year, month, day))
            else:
                want.append(date.fromisoformat(cell) if cell else None)
        assert got == want
    assert sum(cell == "" for cell in col["delivered_date"]) == 542

    # units stays a whole number with its planted 4000 and its negatives; the ids keep every character
    units = f"SELECT sum(x), max(x), count(*) FILTER (WHERE x < 0) FROM (SELECT {tp.parse_sql('units', 'int')} AS x FROM t)"
    assert con.execute(units).fetchone() == (sum(int(cell) for cell in col["units"]), 4000, 5)

    # spaces: carrier and status have label variants with a trailing space
    assert out["tidy"] == ["carrier", "status"]
    for name in out["tidy"]:
        untidy = sum(cell != cell.strip() or "  " in cell for cell in col[name])
        assert note(out, "spaces", name)["rows"] == untidy > 0
    assert kinds(out["notes"]) == ["date_formats"] * 3 + ["spaces", "stray_cells", "spaces"]


def test_practice_shipments_read_with_the_inferred_types_give_the_planted_truth(con):
    """truth.json, worked out by the generator from its own records, against one hand-written query over
    the columns as infer_types says to read them: both date formats read, day and month the right way round.
    (The carrier is matched by its first word: its spelling variants are a trap for the checks, not for types.)"""
    header, _ = load_file(con, "shipments.csv")
    types = infer_types(con.cursor(), "t", header)["types"]
    truth = json.loads((CASE / "truth.json").read_text())
    change = truth["period"]["change_date"]
    ship, promised, delivered = (tp.parse_sql(name, types[name]) for name in ("ship_date", "promised_date", "delivered_date"))
    got = con.execute(
        f"""WITH typed AS (SELECT shipment_id, {ship} AS ship, {promised} AS promised, {delivered} AS delivered,
                                  lower(trim(status)) AS status, lower(trim(carrier)) AS carrier, origin_dc, __rid FROM t),
                 latest AS (SELECT * FROM typed QUALIFY row_number() OVER (PARTITION BY shipment_id ORDER BY __rid DESC) = 1),
                 done AS (SELECT *, CAST(delivered > promised AS INTEGER) AS late FROM latest WHERE status = 'delivered')
            SELECT (SELECT count(*) FROM latest), count(*), round(avg(late), 4),
                   round(avg(late) FILTER (WHERE ship < DATE '{change}'), 4),
                   round(avg(late) FILTER (WHERE ship >= DATE '{change}'), 4),
                   count(*) FILTER (WHERE ship >= DATE '{change}' AND origin_dc = 'Reno NV' AND carrier LIKE 'kestrel%'),
                   CAST(min(ship) AS VARCHAR), CAST(max(ship) AS VARCHAR) FROM done"""
    ).fetchone()
    assert got == (
        truth["files"]["shipments.csv"]["true_shipments"], truth["delivered_shipments"], truth["late_rate"]["overall"],
        truth["late_rate"]["before"], truth["late_rate"]["after"], truth["planted_segment"]["delivered_after"],
        truth["period"]["start"], truth["period"]["end"],
    )  # fmt: skip


def test_practice_lanes_dc_daily_and_carriers(con):
    header, _ = load_file(con, "lanes.csv")
    out = infer_types(con.cursor(), "t", header)
    assert out == {"types": {"origin_dc": {"to": "text"}, "dest_region": {"to": "text"}, "std_transit_days": {"to": "int"},
                             "cost_per_kg_usd": {"to": "decimal"}}, "tidy": [], "notes": []}  # fmt: skip

    header, rows = load_file(con, "dc_daily.csv")  # the TOTAL row still in: its date is blank and its sums are numbers
    assert rows[-1][0] == "TOTAL"
    out = infer_types(con.cursor(), "t", header)
    assert out == {"types": {"dc": {"to": "text"}, "date": {"to": "date", "formats": ["%Y-%m-%d"]},
                             "planned_capacity": {"to": "int"}, "capacity_uom": {"to": "text"},
                             "units_shipped": {"to": "int"}}, "tidy": [], "notes": []}  # fmt: skip

    sheet = CalamineWorkbook.from_path(str(CASE / "carriers.xlsx")).get_sheet_by_name("Carriers").to_python()
    header, body = sheet[3], sheet[4:]  # the header is on row 4, under two title rows and a blank row
    assert header[0] == "Carrier Code"
    cells = {h: [None if row[i] == "" else str(row[i]) for row in body] for i, h in enumerate(header)}
    out = run(con, cells)
    assert out["types"] == {"Carrier Code": {"to": "text", "id": True}, "Carrier Name": {"to": "text"},
                            "Contract Type": {"to": "text"}, "On-Time Target": {"to": "decimal"},
                            "Penalty per Late Shipment": {"to": "decimal"}}  # fmt: skip
    assert out["tidy"] == [] and out["notes"] == []


# ---------------------------------------------------------------- numbers, money, percent


def test_numbers_as_text_of_every_kind(con):
    out = run(con, {
        "whole": ["1", "22", "-3", "+4", " 5 ", "0"],
        "plain": ["1.5", "22", "-3.25", ".5", "0.10", "7."],
        "money": ["$1,234.50", "$5.00", "($12.00)", "$0.99", "-$3", "$ 7"],
        "thousands": ["1,234", "12", "1,234,567", "-45", "(1,000)", "7-"],
        "share": ["45%", "94.5%", "100%", "0%", "-5%", "12 %"],
        "short": ["1.5K", "2M", "300", "4.25MM", "1B", "950"],
        "euro": ["1.234,56", "12,5", "0,99", "-3,00", "7", "1.000"],
        "euro money": ["€ 1.234,56", "12,50 €", "€0,99", "(3,00 €)", "7 EUR", "1 000,00"],
    })  # fmt: skip
    assert out["types"] == {
        "whole": {"to": "int"}, "plain": {"to": "decimal"}, "money": {"to": "decimal", "clean": True, "currency": "$"},
        "thousands": {"to": "int", "clean": True}, "share": {"to": "decimal", "percent": True},
        "short": {"to": "decimal", "multipliers": True}, "euro": {"to": "decimal", "clean": True, "decimal_comma": True},
        "euro money": {"to": "decimal", "clean": True, "decimal_comma": True, "currency": "\u20ac"},  # € x4 and EUR: one currency
    }  # fmt: skip
    assert out["notes"] == [] and out["tidy"] == []
    lists = ", ".join(f"list({tp.parse_sql(qi(name), spec)} ORDER BY __rid)" for name, spec in out["types"].items())
    got = con.execute(f"SELECT {lists} FROM t").fetchone()
    assert got == (
        [1, 22, -3, 4, 5, 0], [1.5, 22.0, -3.25, 0.5, 0.1, 7.0], [1234.5, 5.0, -12.0, 0.99, -3.0, 7.0],
        [1234, 12, 1234567, -45, -1000, -7], [0.45, 0.945, 1.0, 0.0, -0.05, 0.12], [1500.0, 2e6, 300.0, 4.25e6, 1e9, 950.0],
        [1234.56, 12.5, 0.99, -3.0, 7.0, 1000.0], [1234.56, 12.5, 0.99, -3.0, 7.0, 1000.0],
    )  # fmt: skip


def test_decimal_comma_is_decided_per_column(con):
    assert one(con, ["1,234", "2,500", "10,000"])[0] == {"to": "int", "clean": True}  # thousands: nothing says otherwise
    assert one(con, ["1,5", "2,25", "10,000"])[0] == {"to": "decimal", "decimal_comma": True}
    spec, notes = one(con, ["1,5"] * 30 + ["2.5"])  # the minority way of writing is a stray cell
    assert spec == {"to": "decimal", "decimal_comma": True} and note(notes, "stray_cells")["examples"][0]["text"] == "2.5"
    spec, notes = one(con, ["1.5"] * 30 + ["2,5"])
    assert spec == {"to": "decimal"} and note(notes, "stray_cells")["examples"][0]["text"] == "2,5"


def values(con, name: str, spec: dict) -> list:
    """The column as the set_types step reads it with this spec, in row order."""
    return [row[0] for row in con.execute(f"SELECT {tp.parse_sql(qi(name), spec)} FROM t ORDER BY __rid").fetchall()]


GERMAN = {
    "Stadt": ["Köln", "München", "Zürich", "Bonn"],
    "Umsatz": ["1.234,56", "987,10", "10.000,00", "5,5"],
    "Menge": ["1.000", "2.500", "300", "12.000"],
}


def test_a_point_between_groups_of_three_is_thousands_where_the_table_writes_decimal_commas(con):
    """Was a wrong number: Menge came out as 1.0, 2.5, 300.0, 12.0 without a word."""
    out = run(con, GERMAN)
    assert out["types"]["Umsatz"] == {"to": "decimal", "clean": True, "decimal_comma": True}
    assert out["types"]["Menge"] == {"to": "int", "clean": True, "decimal_comma": True}
    assert values(con, "Menge", out["types"]["Menge"]) == [1000, 2500, 300, 12000]
    assert values(con, "Umsatz", out["types"]["Umsatz"]) == [1234.56, 987.1, 10000.0, 5.5]
    said = note(out, "decimal_sign")
    assert said["col"] == "Menge" and said["level"] == "amber" and said["decimal_comma"] is True
    assert said["text"] == (
        'Menge: the point is read as a thousands separator ("1.000" is 1000): Umsatz writes decimals with a comma.'
    )
    assert said["assumption"] == 'Read Menge so that "1.000" is 1000: Umsatz writes decimals with a comma'
    (fix,) = said["fixes"]  # one click back to the other reading
    assert fix["label"] == 'Read "1.000" as 1 in Menge' and fix["step"] == {"op": "set_types", "params": {"columns": {"Menge": {"to": "decimal"}}}}
    assert values(con, "Menge", fix["step"]["params"]["columns"]["Menge"]) == [1.0, 2.5, 300.0, 12.0]


def test_the_same_column_in_a_decimal_point_table_stays_as_it_is(con):
    """The opposite mistake: three decimals written out ("1.000") must not become thousands."""
    american = {"city": GERMAN["Stadt"], "sales": ["1,234.56", "987.10", "10,000.00", "5.5"], "units": GERMAN["Menge"]}
    out = run(con, american)
    assert out["types"]["units"] == {"to": "decimal"} and values(con, "units", out["types"]["units"]) == [1.0, 2.5, 300.0, 12.0]
    assert out["types"]["sales"] == {"to": "decimal", "clean": True} and out["notes"] == []
    alone = run(con, {"units": GERMAN["Menge"]})  # nothing else in the table says anything
    assert alone["types"]["units"] == {"to": "decimal"} and alone["notes"] == []
    whole = run(con, {"n": ["5", "12", "300"], "units": GERMAN["Menge"]})  # whole numbers say nothing either
    assert whole["types"]["units"] == {"to": "decimal"} and whole["notes"] == []
    for delimiter in (",", "\t", "|", None):
        assert run(con, {"units": GERMAN["Menge"]}, delimiter=delimiter)["types"]["units"] == {"to": "decimal"}


def test_a_cell_that_starts_with_a_single_zero_settles_the_sign_in_its_own_column(con):
    """0.125 is an eighth and never 125, whatever the rest of the table writes."""
    table = {"Umsatz": GERMAN["Umsatz"], "share": ["0.125", "1.250", "12.375", "3"], "Menge": GERMAN["Menge"]}
    out = run(con, table)
    assert out["types"]["share"] == {"to": "decimal"} and values(con, "share", out["types"]["share"]) == [0.125, 1.25, 12.375, 3.0]
    assert out["types"]["Menge"] == {"to": "int", "clean": True, "decimal_comma": True}  # Umsatz still decides Menge
    assert [n["col"] for n in out["notes"]] == ["Menge"]
    for cells in (["0.125", "1.250", "2.000"], ["-0.125", "1.250", "2.000"], ["$0.500", "$1.250", "$2.000"]):
        out = run(con, {"x": cells}, delimiter=";")  # also in a file separated by semicolons
        assert out["types"]["x"]["to"] == "decimal" and "decimal_comma" not in out["types"]["x"] and out["notes"] == []
        assert values(con, "x", out["types"]["x"])[0] == pytest.approx(float(cells[0].replace("$", "")))
    spec, notes = one(con, ["0,250", "1,500", "12,000"])  # ... and 0,250 is a quarter, never 250
    assert spec == {"to": "decimal", "decimal_comma": True} and notes == []
    assert values(con, "x", spec) == [0.25, 1.5, 12.0]


def test_a_comma_between_groups_of_three_is_the_decimal_sign_where_the_table_writes_decimal_commas(con):
    out = run(con, {"Umsatz": GERMAN["Umsatz"], "Gewicht": ["1,500", "2,250", "300", "12,125"]})
    assert out["types"]["Gewicht"] == {"to": "decimal", "decimal_comma": True}
    assert values(con, "Gewicht", out["types"]["Gewicht"]) == [1.5, 2.25, 300.0, 12.125]
    said = note(out, "decimal_sign")
    assert said["text"] == (
        'Gewicht: the comma is read as the decimal sign ("1,500" is 1.5): Umsatz writes decimals with a comma.'
    )
    assert said["fixes"][0]["label"] == 'Read "1,500" as 1500 in Gewicht'
    assert said["fixes"][0]["step"]["params"]["columns"] == {"Gewicht": {"to": "int", "clean": True}}


def test_semicolons_say_decimal_comma_unless_a_column_writes_a_decimal_point(con):
    out = run(con, {"Stadt": GERMAN["Stadt"], "Menge": GERMAN["Menge"]}, delimiter=";")
    assert out["types"]["Menge"] == {"to": "int", "clean": True, "decimal_comma": True}
    assert note(out, "decimal_sign")["text"] == (
        'Menge: the point is read as a thousands separator ("1.000" is 1000): the file is separated by semicolons.'
    )
    pointed = run(con, {"rate": ["1.25", "0.5", "12.75", "3"], "units": GERMAN["Menge"]}, delimiter=";")
    assert pointed["types"]["units"] == {"to": "decimal"} and pointed["notes"] == []  # a decimal-point file with semicolons
    both = run(con, {"Umsatz": GERMAN["Umsatz"], "Kurs": ["1.25", "0.5", "12.75", "3"], "Menge": GERMAN["Menge"]}, delimiter=";")
    assert both["types"]["Menge"] == {"to": "int", "clean": True, "decimal_comma": True}  # a decimal comma in the table decides
    assert both["types"]["Kurs"] == {"to": "decimal"} and [n["col"] for n in both["notes"]] == ["Menge"]


def test_the_decimal_sign_follows_the_table_in_every_spelling_of_such_a_column(con):
    table = {
        "Preis": ["3,50", "12,75", "0,99", "1.234,00"],
        "blanks": ["1.000", "N/A", "", "2.500"],
        "money": ["€ 1.000", "€ 2.500", "€ 300", "€ 12.000"],
        "minus": ["-1.000", "2.500", "(3.000)", "40"],
        "kept id": ["1.000", "2.000", "3.000", "x"],
        "millions": ["1.000.000", "2.500.000", "300", "12.000"],
        "plain": ["1000", "2500", "300", "12000"],
    }
    out = run(con, table)
    read = {name: values(con, name, spec) for name, spec in out["types"].items()}
    assert read["blanks"] == [1000, None, None, 2500] and out["types"]["blanks"]["blanks"] == ["N/A"]
    assert read["money"] == [1000, 2500, 300, 12000] and read["minus"] == [-1000, 2500, -3000, 40]
    assert out["types"]["kept id"] == {"to": "text"}  # three of four: not a number column, nothing to settle
    assert read["millions"] == [1000000, 2500000, 300, 12000] and read["plain"] == [1000, 2500, 300, 12000]
    assert sorted(n["col"] for n in out["notes"] if n["kind"] == "decimal_sign") == ["blanks", "minus", "money"]
    assert {n["kind"] for n in out["notes"] if n["col"] in ("millions", "plain", "Preis")} == set()


def test_one_odd_cell_in_another_column_does_not_turn_a_decimal_point_column_into_thousands(con):
    table = {"sold": ["1,234"] * 40 + ["12,5"], "share": ["1.000", "2.500", "300"] * 13 + ["4.000", "5.000"]}
    out = run(con, table)
    assert out["types"]["share"] == {"to": "decimal"} and out["notes"] == []
    assert values(con, "share", out["types"]["share"])[:3] == [1.0, 2.5, 300.0]
    enough = {"sold": ["1,234"] * 38 + ["12,5"] * 3, "share": table["share"]}  # three of 41 is no slip of the hand
    assert run(con, enough)["types"]["share"] == {"to": "int", "clean": True, "decimal_comma": True}


def test_many_decimal_comma_columns_are_named_briefly_and_nasty_names_survive(con):
    table = {f'c"{n}': ["1,5", "2,25"] for n in range(5)} | {"it's a; select": ["1.000", "2.500"]}
    out = run(con, table)
    said = note(out, "decimal_sign")
    assert said["text"].startswith(
        'it\'s a; select: the point is read as a thousands separator ("1.000" is 1000): '
        'c"0, c"1, c"2 and 2 other columns write decimals with a comma.'
    )
    assert values(con, "it's a; select", out["types"]["it's a; select"]) == [1000, 2500]


def test_mixed_currencies_stay_text_and_say_which(con):
    """G13: money in several currencies is no one number column; it stays text (for Standardize units with rates)."""
    spec, notes = one(con, ["$5.00"] * 6 + ["\u20ac6.50"] * 3 + ["7.25 GBP", "\u00a38"], name="price")
    assert spec == {"to": "text"}
    mixed = note(notes, "mixed_currencies")
    assert mixed["level"] == "amber" and mixed["rows"] == 5 and mixed["show"]["value"] == ["7", "8", "9", "10", "11"]
    assert mixed["currencies"] == [
        {"currency": "USD", "sign": "$", "rows": 6}, {"currency": "EUR", "sign": "\u20ac", "rows": 3},
        {"currency": "GBP", "sign": "GBP", "rows": 2},
    ]  # fmt: skip
    assert mixed["text"] == "price stays text: 3 currencies, $ (6 cells), \u20ac (3 cells), GBP (2 cells)."
    fix = mixed["fixes"][0]
    assert fix["step"]["params"]["columns"]["price"] == {"to": "decimal", "clean": True}  # signs dropped, numbers as written
    assert con.execute(f"SELECT sum({tp.parse_sql('price', fix['step']['params']['columns']['price'])}) FROM t").fetchone() == (64.75,)
    # one currency in several spellings ($, US$, USD, usd) and a cell without a sign: a number, the commonest sign kept
    assert one(con, ["$5", "US$6", "7 USD", "usd 8", "$9", "10"], name="price") == ({"to": "int", "clean": True, "currency": "$"}, [])
    _, notes = one(con, ["CA$5"] * 4 + ["$6", "7"], name="price")  # the $ of CA$ is not the US dollar
    mixed = note(notes, "mixed_currencies")
    assert mixed["rows"] == 1 and mixed["show"]["value"] == ["5"] and "CA$ (4 cells), $ (1 cell)" in mixed["text"]


def test_what_try_cast_would_take_stays_text(con):
    for cells in (["1e3", "2e4", "5e1"], ["0x1F", "0x2A"], ["nan", "inf", "-inf"], ["1_000", "2_000"]):
        assert one(con, cells) == ({"to": "text"}, [])
    assert one(con, ["12.7", "3.2", "8"])[0] == {"to": "decimal"}


def test_scientific_notation_damage(con):
    spec, notes = one(con, ["1.23457E+11", "9.87654E+11", "123456789012", "5.5E+12"] * 3, name="tracking_no")
    assert spec == {"to": "text", "id": True}
    squashed = note(notes, "squashed_numbers")
    assert squashed["rows"] == 9 and squashed["level"] == "red" and '"1.23457E+11"' in squashed["text"]
    assert "digits lost; stays text." in squashed["text"]
    assert one(con, ["1.5E+03", "2.25E+06", "7E-02"], name="reading") == ({"to": "decimal", "clean": True}, [])


# ---------------------------------------------------------------- the fit share


def cells_with_strays(good: int, strays: int) -> list[str]:
    return [str(i) for i in range(good)] + ["TBD"] * strays


@pytest.mark.parametrize("good, strays, outcome", [
    (20, 0, "applied"), (19, 1, "applied"), (95, 5, "applied"), (18, 1, "mostly"), (94, 6, "mostly"),
    (3, 2, "mostly"), (60, 40, "mostly"), (59, 41, "text"), (1, 1, "text"), (0, 5, "text"),
])  # fmt: skip
def test_fit_share_decides(con, good, strays, outcome):
    spec, notes = one(con, cells_with_strays(good, strays), name="qty")
    if outcome == "applied":
        assert spec == {"to": "int"} and kinds(notes) == (["stray_cells"] if strays else [])
    elif outcome == "mostly":
        assert spec == {"to": "text"} and kinds(notes) == ["mostly"]
        mostly = notes[0]
        assert mostly["rows"] == strays and mostly["spec"] == {"to": "int"} and mostly["level"] == "amber"
        assert mostly["examples"] == [{"text": "TBD", "rows": strays, "blank_word": False}]
        assert mostly["show"]["value"] == [str(good + i + 1) for i in range(strays)]
        assert mostly["fixes"][0]["step"] == {"op": "set_types", "params": {"columns": {"qty": {"to": "int"}}}}
        assert f"{good:,} of {good + strays:,} filled cells are whole numbers" in mostly["text"]
    else:
        assert spec == {"to": "text"} and notes == []


def test_stray_cells_are_reported_with_their_rows(con):
    cells = [str(i) for i in range(1, 97)] + ["12 boxes", " TBD ", "TBD", "n/a"]
    spec, notes = one(con, cells, name="units")
    assert spec == {"to": "int", "blanks": ["n/a"]}
    stray = note(notes, "stray_cells")
    assert stray["rows"] == 4 and stray["blank_words"] == 1 and stray["level"] == "red"  # a stray with digits in it
    assert stray["examples"] == [
        {"text": "TBD", "rows": 2, "blank_word": False}, {"text": "12 boxes", "rows": 1, "blank_word": False},
        {"text": "n/a", "rows": 1, "blank_word": True},
    ]  # fmt: skip
    assert stray["show"] == {"col": "__rid", "op": "in", "value": ["97", "98", "99", "100"]}
    assert stray["text"] == (
        'units: 4 of 100 filled cells are not whole numbers: "TBD" x2, "12 boxes" x1, "n/a" x1; read as blank.'
    )
    spec, notes = one(con, [str(i) for i in range(40)] + ["TBD"], name="units")
    assert note(notes, "stray_cells")["level"] == "amber"
    assert note(notes, "stray_cells")["text"] == 'units: 1 of 41 filled cells is not a whole number: "TBD" x1; read as blank.'
    many = [str(i) for i in range(200)] + [f"lot {chr(97 + i)}" for i in range(8)]
    assert ' and 5 other texts; read as blank.' in note(one(con, many, name="units")[1], "stray_cells")["text"]


def test_blank_words_do_not_count_against_the_fit(con):
    cells = ["N/A"] * 50 + ["n/a"] * 3 + ["-"] * 10 + ["#DIV/0!", "NULL", " ? "] + ["5.5"] * 10 + [None, "", "  "]
    spec, notes = one(con, cells, name="rate")
    assert spec == {"to": "decimal", "blanks": ["N/A", "-", "?", "#DIV/0!", "NULL"]}  # commonest first, each once
    stray = note(notes, "stray_cells")
    assert stray["rows"] == stray["blank_words"] == 66 and stray["level"] == "note"
    assert stray["text"] == (
        'rate: 66 of 76 filled cells are not numbers: "N/A" x50, "-" x10, "n/a" x3 and 3 other texts; read as blank.'
    )
    assert con.execute(f"SELECT count({tp.parse_sql('rate', spec)}) FROM t").fetchone() == (10,)
    # a text column keeps its blank words and says nothing about them; a column of nothing else stays text
    assert one(con, ["N/A", "Reno", "Dallas", "-"]) == ({"to": "text"}, [])
    assert one(con, ["N/A", "-", None, "?"]) == ({"to": "text"}, [])


# ---------------------------------------------------------------- identifiers


def test_identifiers_stay_text(con):
    out = run(con, {
        "zip": ["02134", "10001", "94105", "60601"],
        "tracking": ["123456789012345678", "923456789012345671"] * 3,
        "order_no": [str(1000 + i) for i in range(6)],
        "PO #": ["77", "78", "79"],
        "ticket": [str(48200000 + i * 7) for i in range(25)],
        "shipment_id": [f"SH{500000 + i}" for i in range(25)],
        "Carrier Code": ["KES", "SUM", "BLE"],
        "Phone": ["5551234567", "5559876543"],
    })  # fmt: skip
    assert out["types"] == {name: {"to": "text", "id": True} for name in out["types"]}
    assert kinds(out["notes"]) == ["identifier"] * 6
    assert [n["col"] for n in out["notes"]] == ["zip", "tracking", "order_no", "PO #", "ticket", "Phone"]
    texts = {n["col"]: n["text"] for n in out["notes"]}
    assert texts["zip"] == 'zip stays text: 1 value starts with a zero (such as "02134"), which a number would drop.'
    assert texts["tracking"] == "tracking stays text: its values have up to 18 digits, more than a number keeps exactly."
    assert texts["order_no"] == "order_no stays text: its name says it identifies something, so it is not a quantity to add up."
    assert texts["ticket"] == (
        "ticket stays text: identifier: 8 digits, 25 of 25 different."
    )
    fixes = {n["col"]: n["fixes"] for n in out["notes"]}
    assert fixes["tracking"] == []  # no number holds 18 digits
    assert fixes["zip"][0]["step"] == {"op": "set_types", "params": {"columns": {"zip": {"to": "int"}}}}
    assert fixes["zip"][0]["label"] == "Read zip as Whole number"


def test_quantities_are_not_taken_for_identifiers(con):
    big = [str(100000 + i * 37) for i in range(25)]
    out = run(con, {
        "revenue": big,  # one length, all different, but the name says it is a measure
        "few": big[:19],  # too few rows to tell
        "repeats": [str(100000 + i % 5) for i in range(25)],  # one length, but the values repeat
        "mixed": [str(10 ** (i % 4 + 3) + i) for i in range(25)],  # lengths differ
        "year": ["2024", "2025", "2026"] * 9,
        "Number of units": ["5", "12", "7"],
        "No": ["1", "2", "3"],  # a bare "No" is not a name like "Order No"
        "Approved Yes/No": ["1", "0", "1"],  # nor is the "No" of "Yes/No"
        "units": ["0", "10", "200"],  # a lone zero is not a leading zero
    })  # fmt: skip
    assert out["types"] == {name: {"to": "int"} for name in out["types"]} and out["notes"] == []


def test_identifier_rules_look_at_the_digits_not_at_the_odd_cell(con):
    zips = ["02134", "10001", "94105"] * 10
    spec, notes = one(con, zips + ["94105.0"], name="postal")  # one cell came through a spreadsheet as a decimal
    assert spec == {"to": "text", "id": True} and "10 values start with a zero" in note(notes, "identifier")["text"]
    assert note(notes, "identifier")["fixes"][0]["step"]["params"] == {"columns": {"postal": {"to": "decimal"}}}
    # under a name that says quantity, zeros in front are careless typing or a fixed-width export
    assert one(con, ["007", "12", "5"] * 5, name="units") == ({"to": "int"}, [])
    assert one(con, ["0000012345", "0000000042"] * 15, name="amount") == ({"to": "int"}, [])
    assert con.execute(f"SELECT max({tp.parse_sql('amount', 'int')}) FROM t").fetchone() == (12345,)
    # a column that is not digits only is not an identifier: thousands separators, decimals
    assert one(con, ["1,234", "5,678", "007"], name="stock") == ({"to": "int", "clean": True}, [])
    assert one(con, ["0.5", "12.25", "007", "3.1"], name="ratio") == ({"to": "decimal"}, [])
    assert one(con, ["1234567890123456", "12.5", "7", "8", "9"], name="reading")[0] == {"to": "text"}  # 80%: mostly numbers


def test_lost_zeros(con):
    cells = ["94105"] * 60 + ["10001"] * 35 + ["2134", "501", "2134"]
    spec, notes = one(con, cells, name="ship_zip")
    assert spec == {"to": "text", "id": True} and kinds(notes) == ["identifier", "lost_zeros"]
    lost = notes[1]
    assert lost["rows"] == 3 and lost["level"] == "amber"
    assert lost["text"] == (
        'ship_zip: 3 values under 5 digits (such as "2134").'
    )
    step = lost["fixes"][0]["step"]
    assert step["op"] == "formula" and step["params"]["name"] == "ship_zip"
    fixed = con.execute(f"SELECT list({step['params']['expr']} ORDER BY __rid)[-3:] FROM t").fetchone()[0]
    assert fixed == ["02134", "00501", "02134"]
    assert kinds(one(con, ["94105"] * 5 + ["2134"] * 5, name="zip")[1]) == ["identifier"]  # no usual length
    assert kinds(one(con, ["94105"] * 95 + ["941050"] * 5, name="zip")[1]) == ["identifier"]  # longer, not shorter


# ---------------------------------------------------------------- dates


def test_dates_in_the_common_formats(con):
    out = run(con, {
        "iso": ["2026-03-15", "2026-01-02", "2025-12-31"],
        "us": ["3/15/2026", "1/2/2026", "12/31/2025"],
        "eu": ["15/03/2026", "02/01/2026", "31/12/2025"],
        "short year": ["3/15/26", "1/2/26", "12/31/25"],
        "named": ["15-Mar-2026", "02-Jan-2026", "31-Dec-2025"],
        "long": ["March 15, 2026", "January 2, 2026", "December 31, 2025"],
        "abbr": ["Mar 15 2026", "Jan 2 2026", "Dec 31 2025"],
        "packed": ["20260315", "20260102", "20251231"],
        "stamp": ["2026-03-15 14:30:00", "2026-01-02 08:05:59", "2025-12-31 23:59:59"],
        "am pm": ["3/15/2026 2:30 PM", "1/2/2026 8:05 AM", "12/31/2025 11:59 PM"],
        "midnight": ["2026-03-15 00:00:00", "2026-01-02 00:00:00", "2025-12-31 00:00:00"],
        "long date": ["Sunday, March 15, 2026", "Friday, January 2, 2026", "Wednesday, December 31, 2025"],
        "mail date": ["Sun, 15 Mar 2026", "Fri, 02 Jan 2026", "Wed, 31 Dec 2025"],
    })  # fmt: skip
    assert out["types"] == {
        "iso": {"to": "date", "formats": ["%Y-%m-%d"]},
        "us": {"to": "date", "formats": ["%m/%d/%Y"], "day_first": False},
        "eu": {"to": "date", "formats": ["%d/%m/%Y"], "day_first": True},
        "short year": {"to": "date", "formats": ["%m/%d/%y"], "day_first": False},
        "named": {"to": "date", "formats": ["%d-%b-%Y"]},
        "long": {"to": "date", "formats": ["%B %d, %Y"]},
        "abbr": {"to": "date", "formats": ["%b %d %Y"]},
        "packed": {"to": "date", "formats": ["%Y%m%d"]},
        "stamp": {"to": "datetime", "formats": ["%Y-%m-%d %H:%M:%S"]},
        "am pm": {"to": "datetime", "formats": ["%m/%d/%Y %I:%M %p"], "day_first": False},
        "midnight": {"to": "date", "formats": ["%Y-%m-%d %H:%M:%S"]},
        "long date": {"to": "date", "formats": ["%A, %B %d, %Y"]},
        "mail date": {"to": "date", "formats": ["%a, %d %b %Y"]},
    }  # fmt: skip
    assert out["notes"] == []
    days = [date(2026, 3, 15), date(2026, 1, 2), date(2025, 12, 31)]
    for name, spec in out["types"].items():
        got = [row[0] for row in con.execute(f"SELECT {tp.parse_sql(qi(name), spec)} FROM t ORDER BY __rid").fetchall()]
        assert [value.date() if isinstance(value, datetime) else value for value in got] == days, name
    latest = con.execute(f"SELECT max({tp.parse_sql(qi('am pm'), out['types']['am pm'])}) FROM t").fetchone()
    assert latest == (datetime(2026, 3, 15, 14, 30),)


def test_several_date_formats_in_one_column_are_read_together(con):
    cells = ["2026-02-03"] * 5 + ["2/13/2026"] * 3 + ["14-Feb-2026"] * 2 + ["2026-02-15 10:30:00"]
    spec, notes = one(con, cells, name="ship_date")
    assert spec == {"to": "datetime", "formats": ["%Y-%m-%d", "%m/%d/%Y", "%d-%b-%Y", "%Y-%m-%d %H:%M:%S"], "day_first": False}
    formats = note(notes, "date_formats")
    assert [(f["format"], f["rows"], f["example"]) for f in formats["formats"]] == [
        ("%Y-%m-%d", 5, "2026-02-03"), ("%m/%d/%Y", 3, "2/13/2026"), ("%d-%b-%Y", 2, "14-Feb-2026"),
        ("%Y-%m-%d %H:%M:%S", 1, "2026-02-15 10:30:00"),
    ]  # fmt: skip
    assert formats["text"] == (
        'ship_date is written in 4 date formats: "2026-02-03" (5 cells), "2/13/2026" (3 cells), "14-Feb-2026" (2 cells) '
        "and 1 other."
    )
    assert con.execute(f"SELECT count({tp.parse_sql('ship_date', spec)}) FROM t").fetchone() == (11,)
    spec, notes = one(con, ["15/03/2026"] * 3 + ["2026-03-14"] * 2, name="ship_date")  # the format is named as it is read
    assert spec == {"to": "date", "formats": ["%d/%m/%Y", "%Y-%m-%d"], "day_first": True}
    assert [(f["format"], f["rows"]) for f in note(notes, "date_formats")["formats"]] == [("%d/%m/%Y", 3), ("%Y-%m-%d", 2)]


def test_day_or_month_first_by_the_parts_above_12(con):
    only_b = ["3/4/2026", "3/25/2026", "11/12/2026"]  # a second part above 12: month/day
    only_a = ["3/4/2026", "25/3/2026", "11/12/2026"]  # a first part above 12: day/month
    assert one(con, only_b) == ({"to": "date", "formats": ["%m/%d/%Y"], "day_first": False}, [])
    assert one(con, only_a) == ({"to": "date", "formats": ["%d/%m/%Y"], "day_first": True}, [])
    got = con.execute(f"SELECT list({tp.parse_sql('x', {'to': 'date', 'formats': ['%d/%m/%Y']})} ORDER BY __rid) FROM t").fetchone()[0]
    assert got == [date(2026, 4, 3), date(2026, 3, 25), date(2026, 12, 11)]


def test_a_column_written_two_ways(con):
    cells = ["25/03/2026"] * 3 + ["03/25/2026"] * 5 + ["04/05/2026"] * 4
    spec, notes = one(con, cells, name="ship_date")
    assert spec == {"to": "date", "formats": ["%m/%d/%Y", "%d/%m/%Y"], "day_first": False}
    two = note(notes, "two_date_orders")
    assert two["level"] == "red" and two["rows"] == 3 and two["show"] == {"col": "__rid", "op": "in", "value": ["1", "2", "3"]}
    assert two["text"] == (
        'ship_date is written two ways: 3 cells day/month only (such as "25/03/2026"), 5 month/day only '
        '(such as "03/25/2026"); 4 either way, read as month/day.'
    )
    got = con.execute(f"SELECT list(DISTINCT {tp.parse_sql('ship_date', spec)} ORDER BY 1) FROM t").fetchone()[0]
    assert got == [date(2026, 3, 25), date(2026, 4, 5)]  # every cell is read; 04/05 as April 5
    flipped, notes = one(con, ["25/03/2026"] * 5 + ["03/25/2026"] * 3 + ["04/05/2026"] * 4, name="ship_date")
    assert flipped["formats"] == ["%d/%m/%Y", "%m/%d/%Y"] and flipped["day_first"] is True
    assert note(notes, "two_date_orders")["show"]["value"] == ["6", "7", "8"]


def test_an_undecided_order_stays_text_unless_the_file_says(con):
    spec, notes = one(con, ["3/4/2026", "1/2/2026", "11/12/2026"], name="order_date")
    assert spec == {"to": "text"}  # never guessed: the user picks the order in Cast type
    kept = note(notes, "day_or_month")
    assert kept["level"] == "amber" and kept["day_first"] is None and kinds(notes) == ["day_or_month"]
    assert kept["text"] == (
        'order_date stays text: every date reads both ways ("1/2/2026" is February 1 or '
        "January 2)."
    )
    readings = {fix["step"]["params"]["columns"]["order_date"]["day_first"]: fix for fix in kept["fixes"]}
    assert readings[True]["step"]["params"]["columns"]["order_date"]["formats"] == ["%d/%m/%Y"]
    assert readings[False]["step"]["params"]["columns"]["order_date"]["formats"] == ["%m/%d/%Y"]
    dotted, notes = one(con, ["3.4.2026", "1.2.2026"], name="datum")  # written with dots: day first
    assert dotted == {"to": "date", "formats": ["%d.%m.%Y"], "day_first": True}
    assert note(notes, "day_or_month")["text"] == (
        'datum: every date reads both ways; read as day/month ("1.2.2026" is February 1): its dates are written with points.'
    )
    load(con, {"Datum": ["03/04/2026", "01/02/2026", "11/12/2026"]})
    semicolons = infer_types(con.cursor(), "t", ["Datum"], delimiter=";")  # a ';' file: day first
    assert semicolons["types"]["Datum"] == {"to": "date", "formats": ["%d/%m/%Y"], "day_first": True}
    assert "the file is separated by semicolons" in note(semicolons, "day_or_month")["text"]
    load(con, {"fecha": ["03/04/2026", "01/02/2026"], "importe": ["12,50", "3,75"]})  # a decimal comma: day first
    out = infer_types(con.cursor(), "t", ["fecha", "importe"])
    assert out["types"]["fecha"]["day_first"] is True and out["types"]["importe"] == {"to": "decimal", "decimal_comma": True}
    assert "writes decimals with a comma" in note(out, "day_or_month", "fecha")["text"]
    load(con, {"a": ["03/04/2026", "01/02/2026"], "b": ["25/04/2026", "13/02/2026"]})  # another column settles it by its values
    out = infer_types(con.cursor(), "t", ["a", "b"])
    assert out["types"]["a"]["day_first"] is True and "b is written day/month" in note(out, "day_or_month", "a")["text"]


def test_an_undecided_order_is_settled_by_the_other_date_columns(con):
    # shipped a few days after ordering: read day/month the order dates fall before the ship dates, month/day they do not
    shipped = [date(2026, m, d) for m, d in ((1, 5), (2, 9), (3, 12), (4, 8), (5, 11), (6, 6), (7, 10), (8, 4))]
    out = run(con, {
        "order_date": [f"{d.day - 2}/{d.month}/2026" for d in shipped],
        "ship_date": [d.isoformat() for d in shipped],
        "note_date": [f"{d.month}/{d.day - 1}/2026" for d in shipped],
    })  # fmt: skip
    assert out["types"]["order_date"] == {"to": "date", "formats": ["%d/%m/%Y"], "day_first": True}
    assert out["types"]["note_date"] == {"to": "date", "formats": ["%m/%d/%Y"], "day_first": False}
    first = note(out, "day_or_month", "order_date")
    assert first["day_first"] is True and "the other order goes against ship_date on 2 rows, this one on 0" in first["text"]
    assert first["assumption"] == "Read order_date as day/month/year: the other order goes against ship_date on 2 rows, this one on 0"
    assert note(out, "day_or_month", "note_date")["day_first"] is False
    got = con.execute(f"SELECT list({tp.parse_sql('order_date', out['types']['order_date'])} ORDER BY __rid) FROM t").fetchone()[0]
    assert got == [date(2026, d.month, d.day - 2) for d in shipped]


def test_the_order_note_is_written_even_when_the_other_columns_cannot_be_compared(con, monkeypatch):
    def broken(*args):
        raise duckdb.Error("boom")

    monkeypatch.setattr(infer, "_against", broken)
    out = run(con, {"order_date": ["3/4/2026", "1/2/2026"], "ship_date": ["2026-03-06", "2026-01-05"]})
    assert out["types"]["order_date"] == {"to": "text"}
    assert "every date reads both ways" in note(out, "day_or_month")["text"]


def test_a_month_that_reads_short_and_long_follows_the_rest_of_the_column(con):
    assert one(con, ["15 March 2026", "2 May 2026", "30 June 2026"], name="day") == ({"to": "date", "formats": ["%d %B %Y"]}, [])
    assert one(con, ["15 Mar 2026", "2 May 2026", "30 Jun 2026"], name="day") == ({"to": "date", "formats": ["%d %b %Y"]}, [])
    assert one(con, ["2 May 2026", "9 May 2026"], name="day") == ({"to": "date", "formats": ["%d %b %Y"]}, [])


def test_years_are_range_checked(con):
    spec, notes = one(con, ["3/15/2026"] * 30 + ["3/15/0026"], name="d")  # a four-digit year outside 1900-2100
    assert spec["to"] == "date" and note(notes, "stray_cells")["examples"][0]["text"] == "3/15/0026"
    assert one(con, ["0026-03-15", "0027-03-15", "1899-01-01", "2101-05-05"]) == ({"to": "text"}, [])
    assert one(con, ["2026-13-45", "2026-99-99"]) == ({"to": "text"}, [])  # the shape of a date, but no such day


def test_time_zones_are_converted_to_utc_and_reported(con):
    cells = ["2026-03-15T14:30:59Z", "2026-03-15T09:00:00+02:00", "2026-03-16T10:00:00"]
    spec, notes = one(con, cells, name="scanned_at")
    assert spec == {"to": "datetime", "formats": ["%Y-%m-%dT%H:%M:%S%z"]}
    assert kinds(notes) == ["time_zones"]  # with or without its zone, it is one format
    zones = notes[0]
    assert zones["rows"] == 2 and zones["level"] == "amber" and zones["kept"] == 0
    assert zones["text"] == 'scanned_at: 2 cells name a time zone (such as "2026-03-15T09:00:00+02:00"); read as UTC.'
    got = con.execute(f"SELECT list({tp.parse_sql('scanned_at', spec)} ORDER BY __rid) FROM t").fetchone()[0]
    assert got == [datetime(2026, 3, 15, 14, 30, 59), datetime(2026, 3, 15, 7), datetime(2026, 3, 16, 10)]


def test_packed_dates_and_identifiers(con):
    days = ["20260315", "20260102", "20251231"] * 8
    assert one(con, days, name="posted")[0] == {"to": "date", "formats": ["%Y%m%d"]}
    assert one(con, days, name="date_key")[0] == {"to": "date", "formats": ["%Y%m%d"]}  # a date word beats "key"
    assert one(con, days, name="order_no")[0] == {"to": "text", "id": True}
    assert one(con, [str(20260001 + i) for i in range(30)], name="batch")[0] == {"to": "text", "id": True}  # month 00
    assert one(con, [str(20260101 + i * 3) for i in range(9)], name="amount")[0] == {"to": "date", "formats": ["%Y%m%d"]}


def test_spreadsheet_day_numbers_under_a_date_like_header(con):
    spec, notes = one(con, ["46096", "46097", "45231"], name="Ship Date")
    assert spec == {"to": "date", "formats": ["%Y-%m-%d"], "excel_serial": True}
    numbers = note(notes, "day_numbers")
    assert numbers["rows"] == 3 and numbers["text"] == (
        "Ship Date: 3 cells hold a spreadsheet day number; read as dates (45231 is 2023-11-01)."
    )
    assert con.execute(f"SELECT list({tp.parse_sql(qi('Ship Date'), spec)} ORDER BY __rid) FROM t").fetchone()[0] == [
        date(2026, 3, 15), date(2026, 3, 16), date(2023, 11, 1),
    ]  # fmt: skip
    timed, _ = one(con, ["46096.75", "46097.5"], name="delivered_at")
    assert timed == {"to": "datetime", "formats": ["%Y-%m-%d"], "excel_serial": True}
    mixed, notes = one(con, ["2026-03-15"] * 4 + ["46097"], name="ship_date")  # a few cells lost their format
    assert mixed == {"to": "date", "formats": ["%Y-%m-%d"], "excel_serial": True} and note(notes, "day_numbers")["rows"] == 1
    assert one(con, ["46096", "46097", "45231"], name="units")[0] == {"to": "int"}  # not a date-like name
    assert one(con, ["46096", "46097", "120"], name="ship_date")[0] == {"to": "int"}  # 120 is no day number of our time
    assert one(con, ["2026", "2025"], name="date")[0] == {"to": "int"}


# ---------------------------------------------------------------- yes/no


def test_yes_no(con):
    out = run(con, {
        "flag": ["Y", "N", "Y", None], "paid": ["yes", "No", "TRUE", "false"], "bit": ["1", "0", "1", "1"],
        "letters": ["N", "S", "E", "W"], "mixed": ["Y", "N", "1", "0"],
    })  # fmt: skip
    assert out["types"] == {"flag": {"to": "bool"}, "paid": {"to": "bool"}, "bit": {"to": "int"}, "letters": {"to": "text"},
                            "mixed": {"to": "text"}}  # fmt: skip
    assert out["notes"] == []
    # t and f, the way a database prints yes and no; a lone F or an M/F column is not that
    assert one(con, ["t", "f", "t", "f"], name="late") == ({"to": "bool"}, [])
    assert one(con, ["T", "F", "N", "Y"], name="late") == ({"to": "bool"}, [])
    assert one(con, ["F", "F", "F"], name="sex") == ({"to": "text"}, [])
    assert one(con, ["M", "F", "F"], name="sex") == ({"to": "text"}, [])
    spec, notes = one(con, ["Y"] * 30 + ["N"] * 9 + ["maybe"], name="late")
    assert spec == {"to": "bool"} and note(notes, "stray_cells")["text"] == (
        'late: 1 of 40 filled cells is not yes or no: "maybe" x1; read as blank.'
    )


# ---------------------------------------------------------------- spaces


def test_columns_to_tidy(con):
    nbsp, zero_width = " ", "​"
    out = run(con, {
        "carrier": ["UPS", "UPS ", " FedEx", "DHL  Express", f"Blue{nbsp}Line", f"Kestrel{zero_width}", "Summit Parcel"],
        "clean": ["UPS", "Fed Ex", "a b c", "x\ty", "line\nbreak", "DHL", "é"],
        "amount": [" 12 ", "7", f"{nbsp}8", "9  ", "1", "2", "3"],
        "when": [" 2026-03-15", "2026-03-16 ", "2026-03-17", "2026-03-18", "2026-03-19", "2026-03-20", "2026-03-21"],
    })  # fmt: skip
    assert out["tidy"] == ["carrier"] and kinds(out["notes"]) == ["spaces"]
    spaces = out["notes"][0]
    assert spaces["rows"] == 5 and spaces["level"] == "note"
    assert spaces["text"].startswith("carrier: 5 cells have stray spaces, such as ")
    assert out["types"]["amount"] == {"to": "int"} and out["types"]["when"] == {"to": "date", "formats": ["%Y-%m-%d"]}
    assert one(con, ["a", " "], name="c") == ({"to": "text"}, [])  # a cell of spaces only is blank, not untidy


def test_spaces_are_counted_in_full_when_the_shapes_are_not(con, monkeypatch):
    words = [f"name {i}" for i in range(300)] + ["Reno ", " Dallas", "x" * 200 + " ", "y" * 200, "a  b"]
    spec, notes = one(con, words, name="who")  # two cells are too long to be grouped by their text
    assert spec == {"to": "text"} and note(notes, "spaces")["rows"] == 4
    monkeypatch.setattr(infer.limits, "TYPE_SHAPES", 10)  # more shapes than are looked at (AUGER_TYPE_SHAPES)
    pairs = [(chr(97 + i % 26), chr(97 + i // 26)) for i in range(60)]
    many = [f"{a}{b} " for a, b in pairs] + [f"{a}-{b}" for a, b in pairs]
    spec, notes = one(con, many, name="who")
    assert spec == {"to": "text"} and note(notes, "spaces")["rows"] == 60


# ---------------------------------------------------------------- nasty names, values and sources


NASTY_NAMES = ["order date", 'say "hi"', "it's", "naïve café ☕", "select", "from", "table", "%Y-%m-%d", "{x}", "a;b--c",
               "back\\slash", " lead", "x\ny", "ünïts", "Größe (kg)", "v", "c", "s", "n"]  # fmt: skip


def test_nasty_column_names(con):
    columns = {name: ["1", "2", "x"] if i % 2 else ["2026-03-15", "2026-03-16", "2026-03-17"] for i, name in enumerate(NASTY_NAMES)}
    out = run(con, columns)
    for i, name in enumerate(NASTY_NAMES):
        if i % 2:
            assert out["types"][name] == {"to": "text"} and note(out, "mostly", name)["rows"] == 1, name
            assert note(out, "mostly", name)["text"].startswith(f"{name} stays text: 2 of 3 filled cells are whole numbers")
        else:
            assert out["types"][name] == {"to": "date", "formats": ["%Y-%m-%d"]}, name


def test_nasty_values(con):
    out = run(con, {
        "quotes": ['say "hi"', "it's", "'; DROP TABLE t; --", '"', "''"],
        "lines": ["a\nb", "c\r\nd", "e\tf", "\n", "g"],
        "emoji": ["\U0001f600", "café", "日本語", "\U0001f468‍\U0001f469‍\U0001f467", "ok"],
        "long": ["x" * 100_000, "y" * 50_000 + " 12", "12", "z", "1"],
        "numbers and words": ["12", "12 boxes", "$", "%", "1e3"],
        "all blank": [None, "", " ", "\t", " "],
        "mixed": ["12", "2026-03-15", "yes", "$5", "3/4/2026"],
    })  # fmt: skip
    assert out["types"] == {name: {"to": "text"} for name in out["types"]}
    assert con.execute("SELECT count(*) FROM t").fetchone() == (5,)  # the table is still there
    assert out["notes"] == [] and out["tidy"] == []  # the joiners inside an emoji are not stray spaces


def test_one_row_no_rows_no_columns(con):
    assert one(con, ["12"]) == ({"to": "int"}, [])
    assert one(con, ["2026-03-15"]) == ({"to": "date", "formats": ["%Y-%m-%d"]}, [])
    assert one(con, [None]) == ({"to": "text"}, [])
    assert run(con, {"a": [], "b": []}) == {"types": {"a": {"to": "text"}, "b": {"to": "text"}}, "tidy": [], "notes": []}
    load(con, {"a": ["1"]})
    assert infer_types(con.cursor(), "t", []) == {"types": {}, "tidy": [], "notes": []}


def test_the_source_can_be_a_table_or_a_select_and_columns_can_be_dicts(con):
    days = [f"2026-03-{day}" for day in range(15, 22)]
    load(con, {"c1": ["units", "1", "2", "x", "3", "y", "4", "5"], "c2": ["when", *days]}, table="raw 1")
    select = f'SELECT c1 AS "units", c2 AS "when", __rid FROM {qi("raw 1")} WHERE __rid > 1'
    out = infer_types(con.cursor(), select + ";", [{"name": "units", "type": "VARCHAR"}, {"name": "when"}])
    assert out["types"] == {"units": {"to": "text"}, "when": {"to": "date", "formats": ["%Y-%m-%d"]}}
    assert note(out, "mostly")["show"] == {"col": "__rid", "op": "in", "value": ["4", "6"]}
    assert infer_types(con.cursor(), qi("raw 1"), ["c2"])["types"] == {"c2": {"to": "text"}}  # the header row is still in
    assert note(infer_types(con.cursor(), qi("raw 1"), ["c2"]), "mostly")["rows"] == 1
    with_ord = f"SELECT c1, __rid, -__rid AS __ord FROM {qi('raw 1')} WHERE __rid > 1"  # rows are listed in display order
    assert note(infer_types(con.cursor(), with_ord, ["c1", "__rid", "__ord"]), "mostly")["show"]["value"] == ["6", "4"]
    load(con, {"n": ["1", "x", "2", "3"]}, rid=False)
    out = infer_types(con.cursor(), "t", ["n"])
    assert note(out, "mostly")["show"] is None and note(out, "mostly")["rows"] == 1
    con.execute("CREATE SCHEMA x")
    con.execute("CREATE TABLE x.raw_f1_0 AS SELECT '12.5' AS c1, 1 AS __rid")
    assert infer_types(con.cursor(), "x.raw_f1_0", ["c1", 7]) == {
        "types": {"c1": {"to": "decimal"}}, "tidy": [],
        "notes": [{"col": "7", "kind": "not_checked", "level": "amber",
                   "text": 'The column "7" is not in this table; type not read.'}],
    }  # fmt: skip


def test_typed_and_unknown_columns(con):
    con.execute("CREATE TABLE t AS SELECT 1 AS i, 1.5::DOUBLE AS d, DATE '2026-03-15' AS day, TRUE AS ok, 'x' AS s, [1] AS l,"
                " TIMESTAMP '2026-03-15 10:00:00' AS ts, '3/4/2026' AS maybe")  # fmt: skip
    out = infer_types(con.cursor(), "t", ["i", "d", "day", "ok", "s", "l", "ts", "gone", "maybe", "i"])
    assert out["types"] == {"i": {"to": "int"}, "d": {"to": "decimal"}, "day": {"to": "date"}, "ok": {"to": "bool"},
                            "s": {"to": "text"}, "ts": {"to": "datetime"},
                            "maybe": {"to": "text"}}  # fmt: skip
    assert kinds(out["notes"]) == ["not_checked", "day_or_month"]
    assert out["notes"][0]["text"] == 'The column "gone" is not in this table; type not read.'
    assert "every date reads both ways" in out["notes"][1]["text"]  # one row cannot go against day or ts


def test_one_column_that_fails_does_not_stop_the_others(con, monkeypatch):
    real = infer._Column.decide

    def decide(self):
        if self.name == "bad":
            raise duckdb.Error("boom")
        return real(self)

    monkeypatch.setattr(infer._Column, "decide", decide)
    out = run(con, {"a": ["1", "2"], "bad": ["3", "4"], "z": ["2026-03-15", "2026-03-16"]})
    assert out["types"] == {"a": {"to": "int"}, "bad": {"to": "text"}, "z": {"to": "date", "formats": ["%Y-%m-%d"]}}
    assert out["notes"] == [{
        "col": "bad", "kind": "not_checked", "level": "amber",
        "text": "bad: type not read, stays text.",
    }]  # fmt: skip

    def interrupted(self):
        raise duckdb.InterruptException("stop")

    monkeypatch.setattr(infer._Column, "decide", interrupted)
    with pytest.raises(duckdb.InterruptException):  # a cancelled query stops everything
        infer_types(con.cursor(), "t", ["a"])


# ---------------------------------------------------------------- every count against an independent count


def test_totals_match_an_independent_count_on_a_messy_table(con):
    n = 5000
    con.execute(f"""CREATE TABLE t AS SELECT i + 1 AS __rid,
        CASE WHEN i % 97 = 0 THEN 'TBD' WHEN i % 89 = 0 THEN 'N/A' WHEN i % 83 = 0 THEN NULL
             ELSE '$' || format('{{:,.2f}}', i * 1.37) END AS cost,
        CASE WHEN i % 53 = 0 THEN 'unknown' WHEN i % 3 = 0 THEN strftime(DATE '2026-01-01' + (i % 300)::INTEGER, '%-m/%-d/%Y')
             ELSE strftime(DATE '2026-01-01' + (i % 300)::INTEGER, '%Y-%m-%d') END AS day,
        CASE WHEN i % 61 = 0 THEN '12 boxes' WHEN i % 59 = 0 THEN '-' WHEN i % 7 = 0 THEN ' ' ELSE (i % 500)::VARCHAR END AS units,
        CASE WHEN i % 4 = 0 THEN 'Reno NV ' WHEN i % 4 = 1 THEN 'Reno  NV' ELSE 'Reno NV' END AS dc
        FROM range({n}) r(i)""")  # fmt: skip
    out = infer_types(con.cursor(), "t", ["cost", "day", "units", "dc"])
    check_shape(con, out, dict.fromkeys(["cost", "day", "units", "dc"], []))
    assert [spec["to"] for spec in out["types"].values()] == ["decimal", "date", "int", "text"]
    index = range(n)
    want = {
        "cost": [i for i in index if i % 97 == 0 or (i % 89 == 0)],
        "day": [i for i in index if i % 53 == 0],
        "units": [i for i in index if i % 61 == 0 or i % 59 == 0],
    }  # fmt: skip
    for name, lost in want.items():
        stray = note(out, "stray_cells", name)
        assert stray["rows"] == len(lost) and stray["show"]["value"] == [str(i + 1) for i in lost], name
    assert note(out, "stray_cells", "cost")["blank_words"] == len([i for i in index if i % 89 == 0 and i % 97 != 0])
    assert note(out, "stray_cells", "units")["blank_words"] == len([i for i in index if i % 59 == 0 and i % 61 != 0])
    assert note(out, "spaces", "dc")["rows"] == len([i for i in index if i % 4 in (0, 1)]) and out["tidy"] == ["dc"]
    total = con.execute(f"SELECT sum({tp.parse_sql('cost', out['types']['cost'])}) FROM t").fetchone()[0]
    by_hand = sum(Decimal(f"{i * 1.37:.2f}") for i in index if i % 97 and i % 89 and i % 83)
    assert round(Decimal(repr(total)), 2) == by_hand


def test_random_messy_columns_keep_every_count_exact(con):
    """Columns built at random from every kind of cell; check_shape recounts each note by hand."""
    import random

    r = random.Random(20261116)
    makers = {
        "int": lambda: str(r.randint(-50, 5000)),
        "decimal": lambda: f"{r.uniform(-10, 900):.{r.randint(1, 3)}f}",
        "money": lambda: r.choice(["${:,.2f}", "({:,.2f})", "{:,.2f} USD", "-${:,.0f}"]).format(r.uniform(0, 99999)),
        "percent": lambda: f"{r.uniform(0, 100):.1f}%",
        "iso": lambda: f"2026-{r.randint(1, 12):02d}-{r.randint(1, 28):02d}",
        "us": lambda: f"{r.randint(1, 12)}/{r.randint(1, 28)}/2026",
        "stamp": lambda: f"2026-{r.randint(1, 12):02d}-{r.randint(1, 28):02d} {r.randint(0, 23):02d}:{r.randint(0, 59):02d}:00",
        "flag": lambda: r.choice(["Y", "N", "yes", "no"]),
        "label": lambda: r.choice(["Reno NV", "Dallas TX", "Columbus OH", "Memphis TN ", " Reno NV", "Reno  NV"]),
        "code": lambda: f"SH{r.randint(100000, 999999)}",
    }
    junk = ["TBD", "n/a", "N/A", "-", "12 boxes", "?", "see note", "", " ", None, "#REF!", "x" * 90, "1e3", "\u200b"]
    families = {"int": "int", "decimal": "decimal", "money": "decimal", "percent": "decimal", "iso": "date", "us": "date",
                "stamp": "datetime", "flag": "bool", "label": "text", "code": "text"}  # fmt: skip
    columns, made = {}, {}
    for i in range(60):
        kind = r.choice(list(makers))
        rate = r.choice([0, 0, 0.01, 0.03, 0.1, 0.3, 0.5])
        cells = [r.choice(junk) if r.random() < rate else makers[kind]() for _ in range(r.choice([1, 7, 40, 300]))]
        columns[f"{kind} {i}"], made[f"{kind} {i}"] = cells, (kind, rate)
    out = run(con, columns)  # run() recounts every note
    for name, (kind, rate) in made.items():
        spec = out["types"][name]
        if rate == 0 and len(columns[name]) >= 7:
            assert spec["to"] == families[kind], (name, spec)
        assert spec["to"] in (families[kind], "text"), (name, spec)  # never a type the cells were not written as
        real = [cell for cell in columns[name] if cell is not None and cell.strip(tp.WHITE)]
        got = con.execute(f"SELECT count({tp.parse_sql(qi(name), spec)}) FROM t").fetchone()[0]
        if spec["to"] != "text":
            words = {word.lower() for word in spec.get("blanks", [])}
            said = [cell for cell in real if cell.strip(tp.WHITE).lower() not in words]
            assert got * 100 >= 95 * len(said) and got > 0, (name, spec, got, len(said))


def test_100k_rows_take_well_under_a_few_seconds(con):
    con.execute("""CREATE TABLE t AS SELECT i + 1 AS __rid, 'SH' || (500000 + i)::VARCHAR AS shipment_id,
        CASE WHEN i % 3 = 0 THEN strftime(DATE '2026-01-01' + (i % 120)::INTEGER, '%-m/%-d/%Y')
             ELSE strftime(DATE '2026-01-01' + (i % 120)::INTEGER, '%Y-%m-%d') END AS ship_date,
        '$' || format('{:,.2f}', (i % 100000) / 7.0) AS freight_cost, (i % 500)::VARCHAR AS units,
        CASE WHEN i % 1000 = 0 THEN 'N/A' ELSE ((i % 9000) / 13.0)::DECIMAL(10,2)::VARCHAR END AS weight,
        ['Reno NV', 'Dallas TX ', 'Columbus OH', 'Memphis TN'][1 + i % 4] AS origin_dc,
        strftime(TIMESTAMP '2026-01-01 00:00:00' + to_seconds(i * 37), '%Y-%m-%d %H:%M:%S') AS scanned_at,
        'Customer ' || (i % 50000)::VARCHAR || ' of ' || md5(i::VARCHAR)[1:6] AS customer, md5(i::VARCHAR) AS token,
        (i % 2 = 0)::VARCHAR AS late FROM range(100000) r(i)""")
    names = ["shipment_id", "ship_date", "freight_cost", "units", "weight", "origin_dc", "scanned_at", "customer", "token", "late"]
    started = time.perf_counter()
    out = infer_types(con.cursor(), "t", names)
    seconds = time.perf_counter() - started
    assert [spec["to"] for spec in out["types"].values()] == [
        "text", "date", "decimal", "int", "decimal", "text", "datetime", "text", "text", "bool",
    ]  # fmt: skip
    assert note(out, "stray_cells", "weight")["rows"] == 100 and note(out, "spaces", "origin_dc")["rows"] == 25000
    assert seconds < 5, f"infer_types took {seconds:.1f} s on 100,000 rows"
