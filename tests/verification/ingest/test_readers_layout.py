"""app.readers: what is read off a raw table (SPEC 6, design "Header, title, footer", "Column names").

Header row by the scoring formula, two-row headers, unit rows, title lines and footnotes, the
totals row with both signals, the receipt sentence, column names.
"""

from __future__ import annotations

import pytest

from app import readers
from tests.verification.ingest import make_fixtures as fx


@pytest.fixture()
def cur():
    con = fx.connect()
    yield con.cursor()
    con.close()


def load(cur, path):
    (sheet,) = readers.load_file(cur, path, path.name, lambda index: f"raw_{index}")
    return sheet


def load_lines(cur, tmp_path, lines: list[str], name: str = "t.csv"):
    path = tmp_path / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return load(cur, path)


# ---------------------------------------------------------------- titles, header, totals, footnotes


def test_titles_header_totals_and_footnotes_of_a_report(cur, tmp_path):
    sheet = load(cur, fx.titled(tmp_path))
    assert sheet["guess"] == {"header_row": 4, "first_row": 5, "last_row": 17, "columns": ["site", "week", "units", "cost"]}
    assert sheet["titles"] == ["Weekly shipments report", "Region: West", "Printed 2026-03-02"]
    assert sheet["footnotes"] == ["* units are cartons of 10", "Source: WMS export"]
    assert sheet["totals_rid"] == 17
    receipt = sheet["receipt"]
    assert {key: receipt[key] for key in ("rows_in_file", "title_rows", "header_rows", "data_rows", "totals_rows",
                                          "footnote_rows", "blank_rows_dropped", "blank_cols_dropped", "other_rows")} == {
        "rows_in_file": 20, "title_rows": 3, "header_rows": 1, "data_rows": 12, "totals_rows": 1,
        "footnote_rows": 2, "blank_rows_dropped": 1, "blank_cols_dropped": 0, "other_rows": 0,
    }  # fmt: skip
    assert receipt["sentence"] == (
        "20 rows = 3 title + 1 header + 12 data + 1 totals + 2 footnote + 1 blank. "
        "Totals row 17 = sum of units and cost."
    )
    assert sheet["warnings"] == []


def test_the_totals_row_needs_both_signals(cur, tmp_path):
    head = ["site,units,cost", "Reno,10,1.50", "Dallas,20,2.50", "Memphis,30,3.00"]
    # the label says total and both numbers are the sums
    assert load_lines(cur, tmp_path, head + ["TOTAL,60,7.00"])["totals_rid"] == 5
    assert load_lines(cur, tmp_path, head + ["Grand total,60,7"])["totals_rid"] == 5
    # the keys are blank and the numbers are the sums
    assert load_lines(cur, tmp_path, head + [",60,7.00"])["totals_rid"] == 5
    # a label alone is not enough: the numbers are not the sums
    assert load_lines(cur, tmp_path, head + ["Total Logistics,45,2.00"])["totals_rid"] is None
    # without a label word, the sums decide: exact in every number column, two at least (any language's label)
    assert load_lines(cur, tmp_path, head + ["Gesamtergebnis,60,7.00"])["totals_rid"] == 5
    assert load_lines(cur, tmp_path, head + ["Boise,60,7.01"])["totals_rid"] is None  # not exact
    assert load_lines(cur, tmp_path, head + ["Boise,60,9.00"])["totals_rid"] is None  # one column of two
    assert load_lines(cur, tmp_path, ["site,units,cost", "Reno,10,1.50", "Dallas,20,2.50", "Boise,30,4.00"])["totals_rid"] is None  # two rows above
    # half of the number columns is enough (the other one may hold an average)
    assert load_lines(cur, tmp_path, head + ["Total,60,2.33"])["totals_rid"] == 5
    # within 0.5%
    assert load_lines(cur, tmp_path, head + ["Total,60.2,7.02"])["totals_rid"] == 5
    assert load_lines(cur, tmp_path, head + ["Total,61,7.10"])["totals_rid"] is None


def test_a_totals_row_written_as_money(cur, tmp_path):
    lines = ["site,cost", 'Reno,"$1,200.50"', 'Dallas,"$2,300.25"', "Memphis,(500.75)", 'Total,"$3,000.00"']
    sheet = load_lines(cur, tmp_path, lines)
    assert sheet["totals_rid"] == 5 and sheet["receipt"]["data_rows"] == 3
    assert "Totals row 5 = sum of cost." in sheet["receipt"]["sentence"]


def test_a_totals_row_that_disagrees_in_one_column_says_so(cur, tmp_path):
    lines = ["site,units,capacity", "Reno,10,100", "Dallas,20,200", "Memphis,30,30", "TOTAL,60,600"]
    sheet = load_lines(cur, tmp_path, lines)
    assert sheet["totals_rid"] == 5
    assert sheet["receipt"]["sentence"].endswith(
        "Totals row 5 = sum of units. capacity: sum 330, totals row 600."
    )


def test_footnotes_are_sparse_text_under_the_data_and_data_is_never_taken_for_one(cur, tmp_path):
    rows = [f"SH{n:03d},Reno,{n},{n * 1.5}" for n in range(1, 101)]
    sheet = load_lines(cur, tmp_path, ["id,site,units,cost", *rows, "Printed by Ann", "", "* draft"])
    assert sheet["guess"]["last_row"] == 101 and sheet["footnotes"] == ["Printed by Ann", "* draft"]
    assert sheet["receipt"]["data_rows"] == 100 and sheet["receipt"]["footnote_rows"] == 2
    # a last data row with blanks in it is still data
    sheet = load_lines(cur, tmp_path, ["id,site,units,cost", *rows, "SH101,,7,"])
    assert sheet["guess"]["last_row"] is None and sheet["footnotes"] == [] and sheet["receipt"]["data_rows"] == 101
    # one column: nothing is sparse
    sheet = load_lines(cur, tmp_path, ["sku", "A1", "A2", "see note"])
    assert sheet["footnotes"] == [] and sheet["receipt"]["data_rows"] == 3


# ---------------------------------------------------------------- header or not


def test_no_header_at_all(cur, tmp_path):
    sheet = load(cur, fx.no_header(tmp_path))
    assert sheet["guess"] == {
        "header_row": None, "first_row": 1, "last_row": None, "columns": ["Column A", "Column B", "Column C", "Column D"],
    }  # fmt: skip
    assert sheet["receipt"]["sentence"] == "8 rows = 8 data. No header row."
    assert sheet["titles"] == []


def test_no_header_under_a_title_line(cur, tmp_path):
    sheet = load_lines(cur, tmp_path, ["Raw scan log", "A1,2026-01-02,5", "A2,2026-01-03,6", "A3,2026-01-04,7"])
    assert sheet["guess"]["header_row"] is None and sheet["guess"]["first_row"] == 2
    assert sheet["titles"] == ["Raw scan log"] and sheet["receipt"]["data_rows"] == 3


def test_a_table_of_numbers_only_has_no_header(cur, tmp_path):
    sheet = load_lines(cur, tmp_path, ["1,2,3", "4,5,6", "7,8,9"])
    assert sheet["guess"]["header_row"] is None and sheet["receipt"]["data_rows"] == 3


def test_years_across_a_row_are_names(cur, tmp_path):
    sheet = load_lines(cur, tmp_path, ["Region,2021,2022,2023", "West,10,12,15", "East,8,9,11", "North,2030,2031,2032"])
    assert sheet["guess"]["header_row"] == 1
    assert sheet["guess"]["columns"] == ["Region", "2021", "2022", "2023"]
    assert sheet["receipt"]["data_rows"] == 3
    # a header made of numbers may be a row of data after all: the receipt says so
    assert sheet["receipt"]["header_in_doubt"] is True
    assert sheet["warnings"] == ["Header row 1 holds numbers or dates: 2021, 2022, 2023."]
    plain = load_lines(cur, tmp_path, ["Region,Sales", "West,10", "East,8"])
    assert plain["receipt"]["header_in_doubt"] is False and plain["warnings"] == []


def test_dates_across_columns_of_numbers_are_names(cur, tmp_path):
    lines = ["sku,2026-01-05,2026-01-12,2026-01-19", "A1,10,12,15", "A2,8,9,11", "A3,7,7,7"]
    sheet = load_lines(cur, tmp_path, lines)
    assert sheet["guess"]["header_row"] == 1
    assert sheet["guess"]["columns"] == ["sku", "2026-01-05", "2026-01-12", "2026-01-19"]
    # but a row of dates over columns of dates is data
    sheet = load_lines(cur, tmp_path, ["A1,2026-01-05,2026-01-12", "A2,2026-01-06,2026-01-13", "A3,2026-01-07,2026-01-14"])
    assert sheet["guess"]["header_row"] is None and sheet["receipt"]["data_rows"] == 3


def test_the_header_is_found_under_title_lines_that_hold_dates_and_numbers(cur, tmp_path):
    lines = ["Run date,2026-03-01", "Rows,3", "", "order_id,site,units", "A1,Reno,5", "A2,Dallas,6", "A3,Reno,7"]
    sheet = load_lines(cur, tmp_path, lines)
    assert sheet["guess"]["header_row"] == 4 and sheet["guess"]["first_row"] == 5
    assert sheet["titles"] == ["Run date 2026-03-01", "Rows 3"]


def test_a_text_only_table_takes_its_first_full_row_as_header(cur, tmp_path):
    sheet = load_lines(cur, tmp_path, ["code,meaning", "R,Reno", "D,Dallas", "M,Memphis"])
    assert sheet["guess"]["header_row"] == 1 and sheet["guess"]["columns"] == ["code", "meaning"]


def test_a_stray_word_in_a_number_column_does_not_make_a_data_row_the_header(cur, tmp_path):
    sheet = load_lines(cur, tmp_path, ["A1,5,1.5", "A2,TBD,2.5", "A3,N/A,3.5", "A4,8,4.5"])
    assert sheet["guess"]["header_row"] is None and sheet["receipt"]["data_rows"] == 4


def test_lines_of_notes_are_not_a_header(cur, tmp_path):
    lines = ["Kestrel was added as the overflow carrier for Reno.", "Targets are measured on delivered shipments only.", "Local couriers are paid per stop."]
    sheet = load_lines(cur, tmp_path, lines, "notes.txt")
    assert sheet["guess"] == {"header_row": None, "first_row": 1, "last_row": None, "columns": ["Column A"]}


# ---------------------------------------------------------------- two header rows, units, names


def test_a_two_row_header_gives_upper_lower_names(cur, tmp_path):
    sheet = load(cur, fx.two_row_header(tmp_path))
    assert sheet["guess"] == {
        "header_row": 2, "first_row": 3, "last_row": None,
        "columns": ["Region", "Sales - Q1", "Sales - Q2", "Sales - Q3", "Costs - Q1", "Costs - Q2"],
    }  # fmt: skip
    assert sheet["receipt"]["header_rows"] == 2 and sheet["receipt"]["data_rows"] == 3
    assert sheet["titles"] == []


def test_a_second_row_of_names_under_a_full_header(cur, tmp_path):
    lines = ["Shipment,Shipment,Dates,Dates", "ID,Family,Shipped,Delivered", "S1,Laptop,2026-01-02,2026-01-05", "S2,Phone,2026-01-03,2026-01-06"]
    sheet = load_lines(cur, tmp_path, lines)
    assert sheet["guess"]["columns"] == ["Shipment - ID", "Shipment - Family", "Dates - Shipped", "Dates - Delivered"]
    assert sheet["guess"]["first_row"] == 3 and sheet["receipt"]["header_rows"] == 2


def test_a_title_of_two_cells_is_not_an_upper_header(cur, tmp_path):
    lines = ["Report:,Late deliveries", "order_id,site,carrier,units,cost,status", "A1,Reno,UPS,5,1.5,ok", "A2,Reno,UPS,6,2.5,ok"]
    sheet = load_lines(cur, tmp_path, lines)
    assert sheet["guess"]["columns"] == ["order_id", "site", "carrier", "units", "cost", "status"]
    assert sheet["titles"] == ["Report: Late deliveries"] and sheet["receipt"]["header_rows"] == 1


def test_a_row_of_units_is_appended_in_brackets(cur, tmp_path):
    sheet = load(cur, fx.unit_row(tmp_path))
    assert sheet["guess"] == {
        "header_row": 1, "first_row": 3, "last_row": None,
        "columns": ["item", "weight (kg)", "price (USD)", "lead time (days)"],
    }  # fmt: skip
    assert sheet["receipt"]["header_rows"] == 2 and sheet["receipt"]["data_rows"] == 3


def test_column_names_are_the_original_text_made_usable(cur, tmp_path):
    header = 'Site,SITE,site ,,__rid,"Ship\nDate",select,"we""ird \'name; drop",  Été  ,,Total (USD)'
    sheet = load_lines(cur, tmp_path, [header, "a,b,c,d,e,f,g,h,i,j,1", "k,l,m,n,o,p,q,r,s,t,2"])
    assert sheet["guess"]["columns"] == [
        "Site", "SITE_2", "site_3", "Column D", "rid", "Ship Date", "select", "we\"ird 'name; drop", "Été", "Column J", "Total (USD)",
    ]  # fmt: skip


def test_a_missing_name_gets_the_letter_the_column_has_in_the_file(cur, tmp_path):
    # column B is blank and dropped; the unnamed column is the file's column D
    sheet = load_lines(cur, tmp_path, ["id,,name,", "1,,Ann,x", "2,,Bob,y"])
    assert sheet["guess"]["columns"] == ["id", "name", "Column D"]
    assert sheet["receipt"]["blank_cols_dropped"] == 1
    assert readers.detect_layout(cur, sheet["table"]) == sheet["guess"]


# ---------------------------------------------------------------- blocks in a text file


def test_two_blank_lines_inside_one_table_do_not_split_it(cur, tmp_path):
    lines = ["id,site,units", "1,Reno,5", "2,Reno,6", "", "", "3,Dallas,7", "4,Dallas,8"]
    sheet = load_lines(cur, tmp_path, lines)
    assert sheet["guess"]["last_row"] is None and sheet["receipt"]["data_rows"] == 4
    assert sheet["warnings"] == [] and sheet["receipt"]["blank_rows_dropped"] == 2


def test_a_second_table_under_blank_lines_is_a_table_of_its_own(cur, tmp_path):
    lines = ["id,site,units", "1,Reno,5", "2,Reno,6", "3,Dallas,7", "4,Dallas,8", "", "", "",
             "code,meaning,owner", "R,Reno,Ann", "D,Dallas,Bob", "M,Memphis,Cy"]  # fmt: skip
    sheet = load_lines(cur, tmp_path, lines)
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": 5, "columns": ["id", "site", "units"]}
    assert sheet["warnings"] == [
        "2 blocks of rows: this table is rows 1 to 5; table of its own: rows 9 to 12."
    ]
    receipt = sheet["receipt"]
    assert (receipt["data_rows"], receipt["other_rows"], receipt["blank_rows_dropped"]) == (4, 4, 3)
    assert receipt["sentence"].startswith("12 rows = 1 header + 4 data + 3 blank + 4 in other blocks.")
    (block,) = sheet["blocks"]
    assert block["guess"] == {"header_row": 9, "first_row": 10, "last_row": 12, "columns": ["code", "meaning", "owner"]}
    assert block["name"] is None and block["rows"] == 3
    assert fx.parts_add_up(receipt)


def test_notes_far_above_and_below_the_table_are_titles_and_footnotes(cur, tmp_path):
    lines = ["Carrier review", "prepared by Ops", "", "", "id,site,units", "1,Reno,5", "2,Reno,6", "3,Dallas,7", "", "", "", "* draft"]
    sheet = load_lines(cur, tmp_path, lines)
    assert sheet["titles"] == ["Carrier review", "prepared by Ops"] and sheet["footnotes"] == ["* draft"]
    assert sheet["guess"] == {"header_row": 5, "first_row": 6, "last_row": 8, "columns": ["id", "site", "units"]}
    assert sheet["warnings"] == [] and fx.parts_add_up(sheet["receipt"])


# ---------------------------------------------------------------- the two small functions


def test_raw_rows_and_detect_layout(cur, tmp_path):
    sheet = load(cur, fx.titled(tmp_path))
    rows = readers.raw_rows(cur, sheet["table"])
    assert len(rows) == 19 and rows[0] == [1, "Weekly shipments report", None, None, None]
    assert rows[3] == [4, "site", "week", "units", "cost"] and rows[-1][0] == 20
    assert readers.raw_rows(cur, sheet["table"], limit=2) == rows[:2]
    assert readers.detect_layout(cur, sheet["table"]) == sheet["guess"]


def test_detect_layout_on_a_table_made_elsewhere(cur):
    cur.execute("CREATE SCHEMA x")
    cur.execute(
        "CREATE TABLE x.raw_f1_0 AS SELECT * FROM (VALUES ('Order ID', 'Units', 1), ('A1', '5', 2), ('A2', '6', 3), "
        "(NULL, '   ', 4), ('A3', '7', 5)) t(c1, c2, \"__rid\")"
    )
    assert readers.detect_layout(cur, "x.raw_f1_0") == {
        "header_row": 1, "first_row": 2, "last_row": None, "columns": ["Order ID", "Units"],
    }  # fmt: skip
    cur.execute("CREATE TABLE x.raw_f2_0 (c1 VARCHAR, \"__rid\" BIGINT)")
    assert readers.detect_layout(cur, "x.raw_f2_0") == {"header_row": None, "first_row": 1, "last_row": None, "columns": ["Column A"]}
    assert readers.raw_rows(cur, "x.raw_f2_0") == []


# ---------------------------------------------------------------- one failing step


def test_a_layout_that_cannot_be_worked_out_still_gives_a_usable_table(cur, tmp_path, monkeypatch):
    def broken(grid, usual):
        raise RuntimeError("boom")

    monkeypatch.setattr(readers, "_find_header", broken)
    sheet = load(cur, fx.titled(tmp_path))
    assert sheet["table"] == "raw_0" and sheet["rows"] == 19
    assert sheet["guess"] == {
        "header_row": None, "first_row": 1, "last_row": None, "columns": ["Column A", "Column B", "Column C", "Column D"],
    }  # fmt: skip
    assert sheet["warnings"] == [
        "The layout of this table could not be worked out, so every row is taken as data. Set the header row yourself."
    ]
    assert sheet["receipt"]["data_rows"] == 19 and fx.parts_add_up(sheet["receipt"])
    assert readers.detect_layout(cur, "raw_0") == sheet["guess"]


def test_a_totals_check_that_fails_does_not_cost_the_reading(cur, tmp_path, monkeypatch):
    def broken(column, spec):
        raise RuntimeError("boom")

    monkeypatch.setattr(readers.typeparse, "parse_sql", broken)
    sheet = load(cur, fx.titled(tmp_path))
    assert sheet["totals_rid"] is None and sheet["guess"]["header_row"] == 4
    assert sheet["receipt"]["data_rows"] == 13 and sheet["receipt"]["totals_rows"] == 0
    assert sheet["footnotes"] == ["* units are cartons of 10", "Source: WMS export"]


def test_a_later_row_of_text_does_not_take_the_header_from_the_first_row_of_names(cur, tmp_path):
    # row 3 is text over a number (the long id in row 4): by the score alone it would beat row 1
    lines = ["id,name,note", "00123,Ann,first", "=x,Bob,second", "123456789012345678,Cy,third"]
    sheet = load_lines(cur, tmp_path, lines)
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": ["id", "name", "note"]}
    assert sheet["receipt"]["data_rows"] == 3


def test_the_guess_always_fits_a_source_table(cur, tmp_path):
    # a source table refuses a last row before its first row (SPEC 3.4): the guess never gives one
    sheet = load_lines(cur, tmp_path, ["id,site,units,cost", "note one,,,", "note two,,,"])  # nothing but sparse lines under the header
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": ["id", "site", "units", "cost"]}
    assert (sheet["receipt"]["data_rows"], sheet["receipt"]["footnote_rows"], sheet["footnotes"]) == (2, 0, [])
    sheet = load_lines(cur, tmp_path, ["id,site,units", "", "", "", "printed by Ann,,"])  # a header, no data, a note far below
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": 2, "columns": ["id", "site", "units"]}
    assert (sheet["receipt"]["data_rows"], sheet["receipt"]["footnote_rows"], sheet["footnotes"]) == (0, 1, ["printed by Ann"])
    assert cur.execute(f'SELECT count(*) FROM {sheet["table"]} WHERE "__rid" BETWEEN 2 AND 2').fetchone()[0] == 0


def test_a_header_with_a_repeated_name_in_a_table_of_text_stays_the_header(cur, tmp_path):
    # by the score alone the first data row (all different) would beat the header (a name twice)
    sheet = load_lines(cur, tmp_path, ["name,name,city", "Ann,Lee,Reno", "Bob,Ray,Dallas"])
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": ["name", "name_2", "city"]}
    assert sheet["receipt"]["header_rows"] == 1 and sheet["receipt"]["data_rows"] == 2


def test_a_rule_of_dashes_is_a_blank_row(cur, tmp_path):
    lines = ["| id | site | units |", "|----|:-----|------:|", "| 1 | Reno | 5 |", "| 2 | Dallas | 6 |", "=====", "| 3 | Boise | 7 |"]
    sheet = load_lines(cur, tmp_path, lines, "table.txt")
    assert sheet["guess"] == {"header_row": 1, "first_row": 2, "last_row": None, "columns": ["id", "site", "units"]}
    assert [row[0] for row in fx.table_rows(cur, sheet["table"])] == [1, 3, 4, 6]
    assert sheet["receipt"]["sentence"] == (
        "6 rows = 1 header + 3 data + 2 blank. 2 blank columns dropped."
    )
    # but a row that only looks empty at first sight is kept
    sheet = load_lines(cur, tmp_path, ["id,change", "1,-5", "2,-", "3,+2"])
    assert [row[1:] for row in fx.table_rows(cur, sheet["table"])] == [["id", "change"], ["1", "-5"], ["2", "-"], ["3", "+2"]]


# ---------------------------------------------------------------- whatever is pasted, the books balance


JUNK = ["a", "Total", "total 5", "12", "3.5", "2026-01-05", "1/2/2026", "N/A", "-", "", "", "", "kg", "USD", "x y z", '"', '""',
        "'", ",", ";", "|", "\t", "\n", "\n\n", '="7"', '5"', "long " * 20, "Zürich", "🚚", "2021", "2022", "(12)", "$1,234.50",
        "45%", " ", " ", "A1", "sub-total", "Sum"]  # fmt: skip


@pytest.mark.parametrize("batch", range(6))
def test_random_pastes_never_break_the_reading(cur, batch):
    import random

    for seed in range(batch * 60, batch * 60 + 60):
        rng = random.Random(seed)
        width, separator = rng.choice([1, 2, 4, 7]), rng.choice(["\t", ",", ";", "|", "\t"])
        lines = []
        for _ in range(rng.choice([1, 2, 3, 8, 30, 120])):
            cells = rng.choice([width, width, width, width, 1, rng.randrange(1, width + 3)])
            lines.append("" if rng.random() < 0.12 else separator.join(rng.choice(JUNK) for _ in range(cells)))
        sheet = readers.load_text(cur, rng.choice(["\n", "\r\n"]).join(lines), "pasted")
        receipt, guess = sheet["receipt"], sheet["guess"]
        assert fx.parts_add_up(receipt), seed
        if sheet["table"] is None:
            continue
        assert readers._layout(cur, "pasted")["guess"] == guess, seed  # the unguarded reading does not fail either
        assert sheet["rows"] == cur.execute("SELECT count(*) FROM pasted").fetchone()[0], seed
        assert len(guess["columns"]) == sheet["cols"], seed
        assert guess["header_row"] is None or guess["header_row"] < guess["first_row"], seed
        assert guess["last_row"] is None or guess["last_row"] >= guess["first_row"], seed  # what a source table accepts
        names = [name for name in guess["columns"] if name is not None]
        assert names and len({name.casefold() for name in names}) == len(names) and all(name.strip() for name in names), seed
        until = "" if guess["last_row"] is None else f' AND "__rid" <= {guess["last_row"]}'
        inside = cur.execute(f'SELECT count(*) FROM pasted WHERE "__rid" >= {guess["first_row"]}{until}').fetchone()[0]
        assert inside == receipt["data_rows"] + receipt["totals_rows"], seed  # counted independently
        assert sheet["totals_rid"] is None or guess["first_row"] <= sheet["totals_rid"], seed
