"""G13 (.build/generality-blind.md, agent infer): money in more than one currency is no one number column.

A column whose cells name two currencies or more stays TEXT, with one short note naming them (`mixed_currencies`,
amber, its rows to show, a fix that reads it as numbers with the signs dropped), so Standardize units with rates can
convert it. A column that names ONE currency is a number, and its type spec carries `"currency"`: the sign as the
column writes it most, which the page's charts and table show (app/static/js/views/data/locale-forms.js
columnCurrency, js/grid.js displayText).

Decided here: ONE cell in another currency in a long column makes it text as well. Summing it with the others would
add two currencies, and blanking it would lose a value; the note names the one cell and shows its row.

Every column is made up for this file (signs before and after, ISO codes in either case, decimal commas, Swiss and
Indian grouping, negatives in brackets); expected values are worked out by hand.
"""

from __future__ import annotations

import pytest

from app import typeparse as tp
from app.infer import infer_types
from app.sqlutil import qi
from tests.verification.ingest.test_infer import check_shape, connect, load, note
from tests.verification.ingest_api.test_ingest_kit import csv_text, drop, new_case


@pytest.fixture()
def con():
    con = connect()
    yield con
    con.close()


def infer(con, columns: dict[str, list]) -> dict:
    load(con, columns)
    out = infer_types(con.cursor(), "t", list(columns))
    check_shape(con, out, columns)
    return out


def values(con, name: str, spec: dict) -> list:
    return [row[0] for row in con.execute(f"SELECT {tp.parse_sql(qi(name), spec)} FROM t ORDER BY __rid").fetchall()]


@pytest.mark.parametrize("cells, currencies, shown", [
    # signs after the number, decimal commas
    (["12,50 €", "7,90 €", "3,20 £", "15,00 CHF"] * 5, [("EUR", "€", 10), ("CHF", "CHF", 5), ("GBP", "£", 5)],
     "€ (10 cells), CHF (5 cells), £ (5 cells)"),
    # ISO codes in front, one of them in small letters
    (["USD 12.50", "EUR 9.99", "JPY 1200", "usd 3.10"] * 4, [("USD", "USD", 8), ("EUR", "EUR", 4), ("JPY", "JPY", 4)],
     "USD (8 cells), EUR (4 cells), JPY (4 cells)"),
    # negatives in brackets
    (["($12.50)", "$7.25", "(€3.00)", "€4.10", "$1.00"] * 3, [("USD", "$", 9), ("EUR", "€", 6)], "$ (9 cells), € (6 cells)"),
    # letter signs of two currencies that both write a decimal comma
    (["1 234,56 zł", "99,00 zł", "45,90 Kč"] * 6, [("PLN", "zł", 12), ("CZK", "Kč", 6)], "zł (12 cells), Kč (6 cells)"),
])  # fmt: skip
def test_two_currencies_or_more_stay_text_and_are_named(con, cells, currencies, shown):
    out = infer(con, {"Betrag": cells})
    assert out["types"]["Betrag"] == {"to": "text"}
    mixed = note(out, "mixed_currencies", "Betrag")
    assert [(item["currency"], item["sign"], item["rows"]) for item in mixed["currencies"]] == currencies
    assert mixed["text"] == f"Betrag stays text: {len(currencies)} currencies, {shown}."
    assert mixed["level"] == "amber" and mixed["rows"] == sum(rows for _, _, rows in currencies[1:])
    assert len(mixed["show"]["value"]) == mixed["rows"]  # the rows not in the commonest currency
    fix = mixed["fixes"][0]["step"]["params"]["columns"]["Betrag"]
    assert fix["to"] in ("int", "decimal") and fix["clean"] is True and "currency" not in fix


def test_one_stray_sign_in_a_long_column_makes_it_text_and_shows_that_row(con):
    cells = [f"${i}.{i % 100:02d}" for i in range(1, 200)]
    cells.insert(137, "€5.00")
    out = infer(con, {"amount": cells})
    assert out["types"]["amount"] == {"to": "text"}
    mixed = note(out, "mixed_currencies", "amount")
    assert mixed["text"] == "amount stays text: 2 currencies, $ (199 cells), € (1 cell)."
    assert mixed["rows"] == 1 and mixed["show"]["value"] == ["138"]  # row ids count from 1


@pytest.mark.parametrize("cells, spec, read", [
    (["₹1,23,456.50", "(₹2,500.00)", "₹99.00"], {"to": "decimal", "clean": True, "currency": "₹"}, [123456.5, -2500.0, 99.0]),
    (["1 234,56 kr", "99,00 kr", "-5,50 kr"], {"to": "decimal", "clean": True, "decimal_comma": True, "currency": "kr"},
     [1234.56, 99.0, -5.5]),
    (["CHF 1'234.50", "CHF 99.00", "chf 7.10"], {"to": "decimal", "clean": True, "currency": "CHF"}, [1234.5, 99.0, 7.1]),
    (["£4.00", "5.00", "6.50"], {"to": "decimal", "clean": True, "currency": "£"}, [4.0, 5.0, 6.5]),  # cells without a sign
    (["€ 12", "EUR 7", "€3"], {"to": "int", "clean": True, "currency": "€"}, [12, 7, 3]),  # one currency, two spellings
    (["4,50", "12,00", "0,99"], {"to": "decimal", "decimal_comma": True}, [4.5, 12.0, 0.99]),  # no currency
])  # fmt: skip
def test_one_currency_is_a_number_whose_type_names_it(con, cells, spec, read):
    out = infer(con, {"Preis": cells})
    assert out["types"]["Preis"] == spec and out["notes"] == []
    assert values(con, "Preis", spec) == read


def test_through_the_import_one_currency_is_written_and_mixed_ones_go_to_standardize_units(client):
    rows = [["Posten", "Kosten", "Spesen"]] + [
        [f"Posten {i}", f"{i * 3},{i % 100:02d} €", ["$12.00", "€9.50", "£4.25"][i % 3]] for i in range(1, 31)
    ]
    cid = new_case(client)
    answer = drop(client, cid, ("spesen.csv", csv_text(rows)))
    (nid,) = answer["added"]
    cast = next(step for step in answer["recipe"]["nodes"][nid]["steps"] if step["op"] == "set_types")
    assert cast["params"]["columns"]["Kosten"]["currency"] == "€"  # the field the page reads (locale-forms.js columnCurrency)
    assert "Spesen" not in cast["params"]["columns"]  # stays text
    assert any("Spesen stays text: 3 currencies" in line for line in answer["notes"])
    found = client.post(f"/api/cases/{cid}/nodes/{nid}/units", json={"col": "Spesen"}).json()
    assert sorted(item["token"] for item in found["spellings"]) == ["$", "£", "€"]
    rates = {"€": 1.0, "$": 0.92, "£": 1.17}
    added = client.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": "units", "params": {"col": "Spesen", "to": "€", "map": rates}})
    assert added.status_code == 200, added.text[:300]
    page = client.get(f"/api/cases/{cid}/nodes/{nid}/rows?limit=100").json()
    at = [column["name"] for column in page["columns"]].index("Spesen")
    want = [{0: 12.0 * 0.92, 1: 9.5, 2: 4.25 * 1.17}[i % 3] for i in range(1, 31)]
    assert [round(row[at + 1], 6) for row in page["rows"]] == [round(value, 6) for value in want]
