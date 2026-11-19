"""Which sign is the decimal sign: the table decides for the columns that cannot say it themselves,
and a table that mostly writes a decimal point is not turned by one column that writes a comma."""

from __future__ import annotations

import csv
import io

from app import ingest
from tests.helpers import column


def _added(case, columns: dict[str, list[str]], delimiter: str = ",") -> tuple[str, list[str]]:
    rows = 40
    text = io.StringIO()
    writer = csv.writer(text, delimiter=delimiter)
    writer.writerow(columns)
    for n in range(rows):
        writer.writerow([values[n % len(values)] for values in columns.values()])
    answer = ingest.add_files(case, [("t.csv", io.BytesIO(text.getvalue().encode()))])
    return answer["added"][0], answer["notes"]


def test_thousands_stay_thousands_where_the_table_writes_a_decimal_point(case):
    nid, notes = _added(case, {
        "units": ["1,234", "2,500", "10,000", "950"],
        "price": ["12.50", "1,234.56", "0.99"],  # says it: the comma separates thousands
        "ratio": ["0.125", "0.250", "0.375"],  # says it too
        "odd": ["1,5", "2,5"],  # one column that writes a decimal comma
    })
    assert column(case, nid, "units")[:4] == [1234, 2500, 10000, 950]
    assert column(case, nid, "price")[:3] == [12.5, 1234.56, 0.99]
    assert not any("units" in note and "decimal sign" in note for note in notes)


def test_a_table_that_writes_decimal_commas_still_turns_its_undecided_columns(case):
    nid, notes = _added(case, {"menge": ["1.234", "2.500", "10.000", "950"], "preis": ["12,50", "1.234,56", "0,99"]}, ";")
    assert column(case, nid, "menge")[:4] == [1234, 2500, 10000, 950]
    assert any("menge" in note and "thousands separator" in note for note in notes)


def test_one_comma_column_against_none_turns_the_undecided_ones_and_says_so(case):
    nid, notes = _added(case, {"amount": ["1,234", "2,500", "10,000"], "rate": ["1,5", "2,25", "0,75"]})
    assert column(case, nid, "amount")[:3] == [1.234, 2.5, 10.0]
    assert any("amount" in note and "decimal sign" in note for note in notes)
