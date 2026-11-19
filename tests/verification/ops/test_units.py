"""Standardize units (SPEC 15.8): the step "units", the read behind its form, the table of units, its code.

Every expected number is worked out here from the definitions, with exact fractions: 1 lb = 0.45359237 kg,
1 oz = 1/16 lb, 1 st = 14 lb, 1 in = 0.0254 m, 1 US gal = 231 cubic inches, 1 UK gal = 4.54609 l,
°F = °C * 9/5 + 32, K = °C + 273.15, °R = K * 9/5. The tables are made up: German, French, Spanish and
English headers and values, lab readings, file sizes, money with rates typed by the user. Nothing here comes
from the practice EDA.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
import time
from fractions import Fraction as F
from pathlib import Path

import duckdb
import pytest

from app import cases, codegen, engine, ingest, steps, units
from app.config import limits
from app.errors import UserError
from app.sqlutil import ORD, RID, cells, qi
from tests.helpers import add_step, add_table, column, names, status
from tests.verification.code.test_code_kit import same, snapshot

LB = F("0.45359237")
OZ, ST = LB / 16, 14 * LB
IN = F("0.0254")
FT, YD = 12 * IN, 36 * IN
MI = 1760 * YD
US_GAL, UK_GAL = 231 * IN**3, F("0.00454609")
PSI = LB * F("9.80665") / IN**2  # a pound of force on a square inch, in pascals


def near(found: list, expected: list) -> None:
    """Cell by cell: a blank where None is expected, else the exact value to 13 significant digits."""
    assert len(found) == len(expected), (found, expected)
    for got, want in zip(found, expected):
        if want is None:
            assert got is None, (found, expected)
        else:
            assert got is not None and got == pytest.approx(float(want), rel=1e-13, abs=1e-12), (found, expected)


def make(case, name: str, header: list, rows: list, types: dict | None = None) -> str:
    return add_table(case, name, header, [[cell] if not isinstance(cell, list) else cell for cell in rows], types=types)


def effect(case, nid: str, sid: str) -> dict:
    return engine.effects(case, nid)[sid]


def refused(case, nid: str, **params) -> str:
    with pytest.raises(UserError) as caught:
        add_step(case, nid, "units", **params)
    return caught.value.sentence()


# ---------------------------------------------------------------- mass, in the cell

MASS = [
    "12 kg", "26.4 lb", "500 g", "16 oz", "1.2 t", "12kg", "3,5 kg", "2 st", "1 short ton", "1 long ton", "5 Kilogramm",
    "2 libras", "kg 7", "  8 KG ", "250 Gramm", "1,5 kilogrammes", "5 ton", "7 parsecs", "2 km", "abc", "n/a", None, "",
]  # fmt: skip
MASS_KG = [
    12, F("26.4") * LB, F("0.5"), 16 * OZ, 1200, 12, F("3.5"), 2 * ST, 2000 * LB, 2240 * LB, 5,
    2 * LB, 7, 8, F("0.25"), F("1.5"), None, None, None, None, None, None, None,
]  # fmt: skip


def test_mixed_mass_becomes_kilograms_in_place(case):
    nid = make(case, "Pakete", ["Gewicht"], MASS)
    sid = add_step(case, nid, "units", col="Gewicht", to="kg")
    near(column(case, nid, "Gewicht"), MASS_KG)
    assert names(case, nid) == ["Gewicht"] and status(case, nid)["columns"][0]["family"] == "decimal"
    # blank: the ambiguous "ton", the unknown "parsecs", "km" (a length) and "abc"; "n/a", a missing and an empty cell held nothing
    assert effect(case, nid, sid)["lost"] == {"Gewicht": 4}
    assert effect(case, nid, sid)["sentence"] == "Standardize units: Gewicht to kg (4 rows blank)"
    assert steps.describe(case.recipe["nodes"][nid]["steps"][-1]) == "Standardize units: Gewicht to kg"


def test_to_pounds_as_a_new_column_with_its_unit(case):
    nid = make(case, "Pakete", ["Gewicht"], MASS[:4] + ["9 parsecs"])
    sid = add_step(case, nid, "units", col="Gewicht", to="pound", name="lb", unit_name="Einheit")
    assert names(case, nid) == ["Gewicht", "lb", "Einheit"]
    assert column(case, nid, "Gewicht") == MASS[:4] + ["9 parsecs"]  # the cells read stay as they were
    near(column(case, nid, "lb"), [12 / LB, F("26.4"), F("0.5") / LB, 1, None])
    assert column(case, nid, "Einheit") == ["lb", "lb", "lb", "lb", None]
    assert effect(case, nid, sid)["sentence"] == "Standardize units: Gewicht to lb as lb (1 row blank)"


def test_spellings_in_several_languages_and_with_odd_marks(case):
    cells_ = ["3 kilogramos", "2 chilogrammi", "4 quilogramas", "1 kilogram", "6 kilogramy", "100 gramos", "2 Pfund", "3 onzas", "1 lbs.", "2 LBS"]
    nid = make(case, "pesos", ["peso"], cells_)
    add_step(case, nid, "units", col="peso", to="kg")
    # "Pfund" (500 g in German use, a pound in others) is not guessed
    near(column(case, nid, "peso"), [3, 2, 4, 1, 6, F("0.1"), None, 3 * OZ, LB, 2 * LB])


# ---------------------------------------------------------------- temperature: offsets

TEMPS = ["100 °C", "212 °F", "32F", "0 ºC", "300 K", "-40 °C", "491.67 °R", "37 C", "20 degC", "5 k", "−3 °C", "15 Celsius"]
C_OF = [100, 100, 0, 0, F("26.85"), -40, 0, 37, 20, None, -3, 15]  # in °C, by hand


@pytest.mark.parametrize("to, change", [
    ("degC", lambda c: c),
    ("°F", lambda c: c * F(9, 5) + 32),
    ("K", lambda c: c + F("273.15")),
    ("degR", lambda c: (c + F("273.15")) * F(9, 5)),
])  # fmt: skip
def test_temperatures_convert_with_their_offsets(case, to, change):
    nid = make(case, "Labor", ["Temperatur"], TEMPS)
    add_step(case, nid, "units", col="Temperatur", to=to)
    near(column(case, nid, "Temperatur"), [None if c is None else change(F(c)) for c in C_OF])


def test_round_trips_come_back_exactly(case):
    """212 °F is 100 °C and 491.67 °R is 0 °C, not 100.00000000000003 and 2.8e-14: 15 significant digits of the larger term."""
    nid = make(case, "Labor", ["t"], ["212 °F", "491.67 °R", "98.6 F", "1 lb"])
    add_step(case, nid, "units", col="t", to="degC")
    assert column(case, nid, "t") == [100.0, 0.0, 37.0, None]


# ---------------------------------------------------------------- decimal marks and thousands

def test_a_decimal_comma_column(case):
    nid = make(case, "Lager", ["Menge"], ["1.234,5 kg", "2,5 kg", "1.000 g", "0,75 t", "12 kg"])
    add_step(case, nid, "units", col="Menge", to="kg")
    # "1.000" reads both ways; the column's other cells read only with a decimal comma, so it is a thousand grams
    near(column(case, nid, "Menge"), [F("1234.5"), F("2.5"), 1, 750, 12])


def test_a_decimal_point_column_and_the_choice_by_hand(case):
    nid = make(case, "stock", ["qty"], ["1,234 lb", "2.5 lb", "1,000 g", "3,5 kg"])
    sid = add_step(case, nid, "units", col="qty", to="kg")
    near(column(case, nid, "qty"), [1234 * LB, F("2.5") * LB, 1, F("3.5")])  # "3,5" reads with a comma only
    steps.update_step(case, nid, sid, {"col": "qty", "to": "kg", "decimal": "comma"})
    near(column(case, nid, "qty"), [F("1.234") * LB, None, F("0.001"), F("3.5")])
    assert effect(case, nid, sid)["lost"] == {"qty": 1}
    steps.update_step(case, nid, sid, {"col": "qty", "to": "kg", "decimal": "point"})
    near(column(case, nid, "qty"), [1234 * LB, F("2.5") * LB, 1, None])


def test_thousands_marks_of_several_countries(case):
    narrow = "\N{NARROW NO-BREAK SPACE}"
    nid = make(case, "mix", ["m"], ["1'234.5 kg", f"1{narrow}234,5 kg", "1 234 567 g", "-2 kg", "+3 kg", ".5 kg"])
    add_step(case, nid, "units", col="m", to="kg", decimal="auto")
    near(column(case, nid, "m"), [F("1234.5"), F("1234.5"), F("1234.567"), -2, 3, F("0.5")])


# ---------------------------------------------------------------- the unit in a column of its own

def test_units_from_a_column(case):
    rows = [["12", "kg"], ["26.4", "lb"], ["500", "g"], [None, "kg"], ["7", "furlongs"], ["3", None], ["16", " OZ "]]
    nid = make(case, "Messwerte", ["Wert", "Einheit"], rows, types={"Wert": "decimal"})
    sid = add_step(case, nid, "units", col="Wert", units_from="column", unit_col="Einheit", to="kg", unit_name="Einheit")
    near(column(case, nid, "Wert"), [12, F("26.4") * LB, F("0.5"), None, None, None, 16 * OZ])
    assert column(case, nid, "Einheit") == ["kg", "kg", "kg", None, None, None, "kg"]  # the unit column now says what the numbers are in
    assert effect(case, nid, sid)["lost"] == {"Wert": 2}  # furlongs, and a number without a unit; the blank value lost nothing
    assert effect(case, nid, sid)["sentence"] == "Standardize units: Wert (unit in Einheit) to kg (2 rows blank)"


def test_a_text_number_with_a_unit_column_and_a_rename_that_follows(case):
    nid = make(case, "medidas", ["valor", "unidad"], [["26,4", "lb"], ["1.500", "g"], ["2", "kilo"]])
    add_step(case, nid, "units", col="valor", units_from="column", unit_col="unidad", to="kg")
    near(column(case, nid, "valor"), [F("26.4") * LB, F("1.5"), 2])
    steps.add_step(case, nid, "rename", {"map": {"unidad": "unit"}}, at=0)  # a rename before the step is followed into it
    assert status(case, nid)["status"] == "ok"
    assert case.recipe["nodes"][nid]["steps"][1]["params"]["unit_col"] == "unit"
    near(column(case, nid, "valor"), [F("26.4") * LB, F("1.5"), 2])


# ---------------------------------------------------------------- splitting, the map, rates

def test_split_value_and_unit(case):
    nid = make(case, "inventaire", ["poids"], ["12 kg", "26.4 lb", "3,5 kg", "abc", None, "5 ton", "100 °C", "USD 12", "12"])
    sid = add_step(case, nid, "units", col="poids", mode="split")
    assert names(case, nid) == ["poids", "poids_unit"]
    near(column(case, nid, "poids"), [12, F("26.4"), F("3.5"), None, None, 5, 100, 12, 12])
    assert column(case, nid, "poids_unit") == ["kg", "lb", "kg", None, None, "ton", "°C", "USD", None]
    assert effect(case, nid, sid)["lost"] == {"poids": 1}
    assert effect(case, nid, sid)["sentence"] == "Standardize units: split poids into poids and poids_unit (1 row blank)"
    steps.update_step(case, nid, sid, {"col": "poids", "mode": "split", "name": "valeur", "unit_name": "unité"})
    assert names(case, nid) == ["poids", "valeur", "unité"]


def test_the_unit_map_decides_what_the_table_does_not(case):
    nid = make(case, "freight", ["load"], ["5 ton", "5 TONS", "12", "2 Pfund", "3 kg"])
    add_step(case, nid, "units", col="load", to="kg", map={"TON": "short_ton", "tons": "long ton", "": "kg", "pfund": "lb"})
    near(column(case, nid, "load"), [5 * 2000 * LB, 5 * 2240 * LB, 12, 2 * LB, 3])


def test_rates_are_typed_by_the_user_never_built_in(case):
    nid = make(case, "sales", ["amount"], ["10 USD", "20 EUR", "€5", "7 GBP", "3 kg", "4 usd"])
    assert '"USD" is not a known unit.' in refused(case, nid, col="amount", to="USD")
    rates = {"USD": 1, "EUR": "1,08", "€": 1.08}
    sid = add_step(case, nid, "units", col="amount", to="USD", map=rates)
    near(column(case, nid, "amount"), [10, F("21.6"), F("5.4"), None, None, 4])
    assert effect(case, nid, sid)["lost"] == {"amount": 2}
    steps.update_step(case, nid, sid, {"col": "amount", "to": "EUR", "map": rates})
    near(column(case, nid, "amount"), [10 / F("1.08"), 20, 5, None, None, 4 / F("1.08")])


# ---------------------------------------------------------------- the families

@pytest.mark.parametrize("values, to, expected", [
    (["1 US gal", "1 UK gal", "1 gal", "2 imp gal", "500 ml", "1 m³", "1 cu ft"], "l",
     [US_GAL * 1000, UK_GAL * 1000, None, 2 * UK_GAL * 1000, F("0.5"), 1000, FT**3 * 1000]),
    (["5'", '12"', "3 mi", "2 NM", "2 nm", "1 yd", "10 Zoll", "100 cm"], "m",
     [5 * FT, 12 * IN, 3 * MI, 3704, F("2e-9"), YD, 10 * IN, 1]),
    (["1 sq ft", "2 ha", "1 acre", "1 m²", "3 sq. m"], "m2", [FT**2, 20000, 4840 * YD**2, 1, 3]),
    (["1 MB", "1 MiB", "8 Mb", "1 mb", "1 GB", "2048 B", "1 Mo"], "kB", [1000, F("1048.576"), 1000, None, 10**6, F("2.048"), 1000]),
    (["100 km/h", "60 mph", "10 kn", "3 m/s"], "m_s", [F(100000, 3600), 60 * MI / 3600, F(18520, 3600), 3]),
    (["90 min", "2 Stunden", "1 wk", "30 s", "1 día"], "h", [F("1.5"), 2, 168, F(30, 3600), 24]),
    (["1 kWh", "1 kcal", "1000 J", "1 BTU", "1 Cal"], "kJ", [3600, F("4.184"), 1, F("1.05505585262"), F("4.184")]),
    (["1 bar", "14.7 psi", "1 atm", "1013.25 hPa", "760 Torr", "1 mb"], "kPa",
     [100, F("14.7") * PSI / 1000, F("101.325"), F("101.325"), F("101.325"), F("0.1")]),
])  # fmt: skip
def test_every_family_converts_within_itself(case, values, to, expected):
    nid = make(case, "m", ["v"], values)
    add_step(case, nid, "units", col="v", to=to)
    near(column(case, nid, "v"), expected)


def test_another_family_is_blank_and_counted(case):
    nid = make(case, "m", ["v"], ["1 kg", "1 m", "1 l", "1 h"])
    sid = add_step(case, nid, "units", col="v", to="g")
    near(column(case, nid, "v"), [1000, None, None, None])
    assert effect(case, nid, sid)["lost"] == {"v": 3}


# ---------------------------------------------------------------- shapes of tables

def test_a_table_without_rows(case):
    nid = make(case, "empty", ["w", "u"], [])
    sid = add_step(case, nid, "units", col="w", to="kg")
    assert status(case, nid)["status"] == "ok" and status(case, nid)["rows"] == 0
    assert effect(case, nid, sid).get("lost", {}) == {} and effect(case, nid, sid)["sentence"] == "Standardize units: w to kg"
    split = add_step(case, nid, "units", col="u", mode="split")
    assert status(case, nid)["status"] == "ok" and names(case, nid) == ["w", "u", "u_unit"] and split


def test_only_blanks(case):
    nid = make(case, "nulls", ["w"], [None, "", "   ", "n/a"])
    sid = add_step(case, nid, "units", col="w", to="kg")
    assert column(case, nid, "w") == [None, None, None, None] and effect(case, nid, sid).get("lost", {}) == {}


def test_the_preview_counts_the_blanks(case):
    nid = make(case, "Pakete", ["Gewicht"], MASS)
    answer = engine.preview(case, nid, "units", {"col": "Gewicht", "to": "kg"})
    assert answer["ok"] and answer["lost"] == {"Gewicht": 4} and answer["rows_after"] == len(MASS)
    assert answer["changed"] == 21  # 16 numbers with a unit of mass, the 4 left blank, and "n/a" made blank


# ---------------------------------------------------------------- refusals

def test_what_is_refused_and_how_it_is_said(case, monkeypatch):
    nid = make(case, "t", ["w", "u", "d", "n"], [["1 kg", "kg", "2026-01-01", "3"]], types={"d": "date", "n": "int"})
    assert '"ton" can be t (mass), short ton (mass), long ton (mass).' in refused(case, nid, col="w", to="ton")
    assert '"gal" can be US gal (volume), UK gal (volume).' in refused(case, nid, col="w", to="gal")
    assert '"zz" is not a known unit.' in refused(case, nid, col="w", to="zz")
    assert "Pick the target unit." in refused(case, nid, col="w")
    assert '"d" is not text or numbers' in refused(case, nid, col="d", to="kg")
    assert '"n" is not a text column' in refused(case, nid, col="w", units_from="column", unit_col="n", to="kg")
    assert 'The unit map: "zz" is not a known unit.' in refused(case, nid, col="w", to="kg", map={"x": "zz"})
    assert "A rate in the unit map must be a number above 0." in refused(case, nid, col="w", to="kg", map={"x": 0})
    assert '"sideways" is not a choice for mode' in refused(case, nid, col="w", mode="sideways")
    assert "cannot start with" in refused(case, nid, col="w", to="kg", name="__x")
    assert "would both be called" in refused(case, nid, col="w", to="kg", name="a", unit_name="A")
    monkeypatch.setattr(limits, "UNIT_MAP_MAX", 2)
    said = refused(case, nid, col="w", to="kg", map={"a": "kg", "b": "kg", "c": "kg"})
    assert "lists 3 spellings; a step takes at most 2 spellings (AUGER_UNIT_MAP_MAX)" in said


# ---------------------------------------------------------------- the read behind the form and the column menu

def found(client, cid: str, nid: str, **body) -> dict:
    answer = client.post(f"/api/cases/{cid}/nodes/{nid}/units", json=body)
    assert answer.status_code == 200, answer.text
    return answer.json()


def test_the_read_lists_families_spellings_and_what_is_ambiguous(client, case):
    nid = make(case, "Pakete", ["Gewicht"], MASS + ["3 m"])
    seen = found(client, case.id, nid, col="Gewicht")
    assert seen["rows"] == len(MASS) + 1 and seen["filled"] == len(MASS) + 1 - 3 and seen["numbers"] == 20
    assert [family["family"] for family in seen["families"]] == ["mass", "length"]
    mass = seen["families"][0]
    assert mass["label"] == "Mass" and mass["rows"] == 17  # 16 cells in known units of mass and the ambiguous "ton"
    assert mass["units"][0] == {"value": "kg", "label": "kg", "name": "kilogram", "rows": 7}  # 12 kg, 12kg, 3,5 kg, 5 Kilogramm, kg 7, 8 KG, 1,5 kilogrammes
    assert {"value": "short_ton", "label": "short ton", "name": "short ton", "rows": 1} in mass["units"]
    assert {unit["value"] for unit in mass["units"]} == {unit.id for unit in units.table().options("mass")}
    ton = next(entry for entry in seen["spellings"] if entry["token"] == "ton")
    assert [option["value"] for option in ton["candidates"]] == ["t", "short_ton", "long_ton"] and "unit" not in ton
    assert next(entry for entry in seen["spellings"] if entry["token"] == "parsecs")["families"] == []
    assert seen["decimal"] == {"comma_only": 2, "point_only": 2, "reads": "point"} and seen["looks"] is True
    mapped = found(client, case.id, nid, col="Gewicht", map={"ton": "long_ton"})
    assert next(entry for entry in mapped["spellings"] if entry["token"] == "ton")["unit"] == "long_ton"
    monkeypatch_rows = found(client, case.id, nid, col="Gewicht")["distinct"]
    assert monkeypatch_rows == len(seen["spellings"])


def test_the_read_says_when_the_list_is_cut(client, case, monkeypatch):
    nid = make(case, "Pakete", ["Gewicht"], MASS)
    monkeypatch.setattr(limits, "UNIT_SPELLINGS", 2)
    seen = found(client, case.id, nid, col="Gewicht")
    assert seen["listed"] == 2 and seen["distinct"] == 17 and seen["spellings"][0]["token"] == "kg"
    assert seen["note"] == "First 2 of 17 spellings (AUGER_UNIT_SPELLINGS)"
    monkeypatch.setattr(limits, "UNIT_SPELLINGS", 200)
    assert found(client, case.id, nid, col="Gewicht")["note"] is None


@pytest.mark.parametrize("header, values, looks", [
    ("comment", ["12 kg", "3 lb", "500 g", "n/a", "heavy"], True),  # a name that says nothing, values that do
    ("weight", ["heavy", "light", "heavy", None], False),  # a name that says weight, values that do not
    ("amount", ["1.5K", "2M", "3B", "12K"], False),  # thousands and millions, not kelvins and bytes
    ("city", ["Berlin", "Paris", "Lima"], False),
    ("Dauer", ["2 Stunden", "30 min", "1 h"], True),
    ("mixed", ["12 kg", "x", "y", "z", "w"], False),  # one in five: below AUGER_UNIT_MENU_PERCENT
])  # fmt: skip
def test_the_column_menu_offers_the_step_by_values_only(client, case, header, values, looks):
    nid = make(case, "t", [header], values)
    assert found(client, case.id, nid, col=header)["looks"] is looks


def test_a_number_column_with_a_unit_column_is_read_too(client, case):
    nid = make(case, "Messwerte", ["Wert", "Einheit"], [["12", "kg"], ["3", "lb"], ["4", "°C"]], types={"Wert": "decimal"})
    seen = found(client, case.id, nid, col="Wert", units_from="column", unit_col="Einheit")
    assert [family["family"] for family in seen["families"]] == ["mass", "temperature"] and seen["looks"] is False  # not a text column
    alone = found(client, case.id, nid, col="Wert")
    assert alone["families"] == [] and alone["spellings"] == [{"token": "", "rows": 3, "numbers": 3, "families": []}]


def test_the_read_at_a_step(client, case):
    nid = make(case, "t", ["w"], ["1 kg", "2 lb"])
    first = add_step(case, nid, "units", col="w", to="g")
    assert found(client, case.id, nid, col="w", at="start")["families"][0]["units"][0]["rows"] == 1
    assert found(client, case.id, nid, col="w", at=first)["families"] == []  # after the step the cells are numbers


# ---------------------------------------------------------------- the table of units

def test_the_table_of_units():
    table = units.table()
    assert list(table.families) == ["mass", "length", "area", "volume", "temperature", "duration", "data", "speed", "energy", "pressure"]
    ids = [unit.id for unit in table.units.values()]
    assert len(ids) == len(set(ids))
    assert len({table.units[i].factor for i in ("t", "short_ton", "long_ton")}) == 3 and table.units["short_ton"].factor == 2000 * LB
    assert table.units["us_gal"].factor == US_GAL and table.units["uk_gal"].factor == UK_GAL
    assert table.match_in("mass", "ton").candidates and table.match_in("volume", "gallon").candidates
    for money in ("usd", "USD", "eur", "$", "€", "£", "¥", "chf"):  # no exchange rates, ever
        assert table.find(money) == [], money
    for spelling in ("kilo", "kilogram", "kilogramme", "Kilogramm", "kilogramo", "chilogrammo", "quilograma", "kilogramy", "kilogramma"):
        assert table.match_in("mass", units.tidy_token(spelling)).unit.id == "kg", spelling
    for spelling in ("lb", "lbs", "pound", "pounds", "LBS"):
        assert table.match_in("mass", spelling).unit.id == "lb"
    assert table.match_in("data", "B").unit.id == "B" and table.match_in("data", "b").unit.id == "bit"
    assert table.match_in("length", "m").unit.id == "m" and table.match_in("length", "M") is None
    for unit in table.units.values():  # what the picker shows and the sentence says can be typed back
        assert {table.resolve(text).id for text in (unit.id, unit.label, unit.name)} == {unit.id}, unit


def test_tidying_is_the_same_in_python_and_in_sql():
    texts = ["  kg ", "sq. ft.", "m²", "km / h", "° C", "ºC", "µg", "lbs.", "fl. oz", "5'", "m^2", "kg\t\n", "US  gal"]
    con = duckdb.connect()
    for text in texts:
        assert con.execute(f"SELECT {units.token_sql('?')}", [text]).fetchone()[0] == units.tidy_token(text), text


def test_a_file_of_more_units(case, tmp_path, monkeypatch):
    path = tmp_path / "units.json"
    path.write_text(json.dumps({
        "families": {"angle": {"label": "Angle"}},
        "units": [
            {"id": "quintal", "family": "mass", "factor": 100, "label": "q", "aliases": ["q", "quintal[s]"]},
            {"id": "deg", "family": "angle", "factor": 1, "aliases": ["deg", "degree[s]"]},
            {"id": "rad", "family": "angle", "factor": 180 / math.pi, "aliases": ["rad", "radian[s]"]},
        ],
        "aliases": {"Zentner": "quintal"},
    }), encoding="utf-8")  # fmt: skip
    monkeypatch.setenv("AUGER_UNITS", str(path))
    nid = make(case, "t", ["w", "a"], [["3 q", "180 deg"], ["2 Zentner", "1 rad"], ["5 kg", "x"]])
    add_step(case, nid, "units", col="w", to="kg")
    add_step(case, nid, "units", col="a", to="rad")
    near(column(case, nid, "w"), [300, 200, 5])
    assert column(case, nid, "a")[0] == pytest.approx(math.pi, rel=1e-13) and column(case, nid, "a")[1] == 1.0
    path.write_text('{"units": [{"id": "kg", "family": "mass", "factor": 1}]}', encoding="utf-8")  # an id that is there already
    other = make(case, "u", ["w"], ["1 kg"])
    said = refused(case, other, col="w", to="kg")
    assert said.startswith(f"AUGER_UNITS ({path}) cannot be used: the unit id \"kg\" is used twice.")
    monkeypatch.setenv("AUGER_UNITS", str(tmp_path / "nowhere.json"))
    assert "is not there" in refused(case, other, col="w", to="kg")


# ---------------------------------------------------------------- code

def swap(case, nid: str, sid: str) -> None:
    """The generated code of the step in its place gives the same table (names, types, identities, order,
    cells); the form comes back."""
    before = snapshot(case, nid)
    entry = codegen.step_code(case, nid, sid)
    assert entry["how"] == "pandas" and entry["error"] is None and entry["runs"], entry  # SPEC 33: plain pandas
    codegen.edit_step(case, nid, sid, entry["code"] + "# tried by the test\n")
    assert status(case, nid)["status"] == "ok", status(case, nid)["error"]
    same(before, snapshot(case, nid), entry["code"])
    codegen.reset_step(case, nid, sid)
    same(before, snapshot(case, nid), "after the form came back")


@pytest.mark.parametrize("params", [
    {"col": "w", "to": "kg"},
    {"col": "w", "to": "degF", "name": "f", "unit_name": "fu", "decimal": "comma"},
    {"col": "w", "mode": "split"},
    {"col": "w", "units_from": "column", "unit_col": "u", "to": "lb", "unit_name": "u"},
    {"col": "w", "to": "EUR", "map": {"usd": "0.9", "eur": 1, "ton": "t", "": "kg"}},
])  # fmt: skip
def test_the_code_of_the_step_gives_the_same_rows(case, params):
    rows = [["12 kg", "kg"], ["26,4 lb", "lb"], ["100 °C", "g"], ["5 ton", None], ["7", "oz"], ["9 USD", "kg"], [None, "kg"], ["x", "x"]]
    nid = make(case, "t", ["w", "u"], rows)
    swap(case, nid, add_step(case, nid, "units", **params))


def test_the_downloaded_script_gives_the_apps_rows(client, tmp_path):
    text = "Gewicht;Einheit\n12 kg;kg\n26,4 lb;lb\n3,5 kg;kg\n1.000 g;g\n5 ton;t\nabc;x\n;kg\n"
    cid = client.post("/api/cases", json={"name": "Units"}).json()["case"]["id"]
    assert client.post(f"/api/cases/{cid}/files", files={"files": ("pakete.csv", text.encode(), "text/csv")}).status_code == 200
    base = f"/api/cases/{cid}"
    nid = next(iter(client.get(f"{base}/state?wait=1").json()["recipe"]["nodes"]))
    for params in ({"col": "Gewicht", "to": "lb", "name": "lb", "unit_name": "unit"}, {"col": "Gewicht", "mode": "split"}):
        assert client.post(f"{base}/nodes/{nid}/steps", json={"op": "units", "params": params}).status_code == 200
    folder = tmp_path / "files"
    folder.mkdir()
    (folder / "pakete.csv").write_text(text, encoding="utf-8")
    script = tmp_path / "script.py"
    script.write_text(client.get(f"{base}/nodes/{nid}/script.py").text, encoding="utf-8")
    out = tmp_path / "out.parquet"
    done = subprocess.run(
        [sys.executable, "-I", str(script), str(out)], capture_output=True, text=True, timeout=180, cwd=tmp_path,
        env={"AUGER_FILES": str(folder), "PATH": "/usr/bin:/bin", "HOME": str(tmp_path)},
    )  # fmt: skip
    assert done.returncode == 0, done.stderr[-2000:]
    case = cases.get(cid)
    columns = engine.columns(case, nid)
    listed = ", ".join(qi(c["name"]) for c in columns)
    expected = cells(case.query(f"SELECT {listed} FROM {engine.ensure(case, nid)} ORDER BY {ORD}")[1])
    assert cells(duckdb.connect().execute(f"SELECT * FROM read_parquet('{out}')").fetchall()) == expected
    assert [c["name"] for c in columns] == ["Gewicht", "Gewicht_unit", "lb", "unit", "Einheit"]
    lb = [row[2] for row in expected]
    near(lb, [12 / LB, F("26.4"), F("3.5") / LB, 1 / LB, None, None, None])


# ---------------------------------------------------------------- two million rows

def test_two_million_rows(case, tmp_path):
    """2,000,000 cells "<n> <unit>" over eight spellings, one of them unknown; checked against a plain DuckDB sum."""
    path = tmp_path / "big.csv"
    spellings = ["kg", "lb", "g", "oz", "t", "Kilogramm", "lbs", "zz"]
    factors = {"kg": 1, "lb": LB, "g": F(1, 1000), "oz": OZ, "t": 1000, "Kilogramm": 1, "lbs": LB}
    listed = ", ".join(f"'{s}'" for s in spellings)
    con = duckdb.connect(config={"threads": 2, "memory_limit": "1GB"})
    con.execute(
        f"COPY (SELECT (i % 997) || '.' || (i % 10) || ' ' || ([{listed}])[1 + i % 8] AS weight FROM range(2000000) t(i)) "
        f"TO '{path}' (HEADER, DELIMITER ',')"
    )
    with path.open("rb") as handle:
        ingest.add_files(case, [("big.csv", handle)])
    nid = next(iter(case.recipe["nodes"]))
    started = time.monotonic()
    sid = add_step(case, nid, "units", col="weight", to="kg")
    built = engine.ensure(case, nid)
    seconds = time.monotonic() - started
    total, blank = case.query(f"SELECT sum(weight), count(*) FILTER (WHERE weight IS NULL) FROM {built}")[1][0]
    values = ", ".join(f"('{s}', {float(f)!r})" for s, f in factors.items())
    expected = con.execute(
        f"SELECT sum(CAST(split_part(weight, ' ', 1) AS DOUBLE) * f) FROM read_csv('{path}') r JOIN (VALUES {values}) v(s, f) "
        f"ON split_part(r.weight, ' ', 2) = v.s"
    ).fetchone()[0]
    assert blank == 250000 and total == pytest.approx(expected, rel=1e-9)
    started = time.monotonic()
    assert effect(case, nid, sid)["lost"] == {"weight": 250000}
    counted = time.monotonic() - started
    print(f"\n2,000,000 rows: step built in {seconds:.2f} s, blanks counted in {counted:.2f} s")
    assert seconds < 30 and counted < 30
