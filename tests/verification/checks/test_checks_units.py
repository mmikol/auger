"""Mixed units and scales (SPEC 6, kind mixed_units): a unit column with several units, units
written inside cells, one rate on two scales, one label value running many times below the rest."""

from __future__ import annotations

import pytest

from tests.verification.checks.test_checks_kit import (
    apply_fix,
    cur,  # noqa: F401 - fixture
    find,
    ids,
    make,
    run,
    scalar,
    shown,
    well_formed,
)

LOADS = {"load_id": "VARCHAR", "site": "VARCHAR", "amount": "DOUBLE", "amount_uom": "VARCHAR"}


def _loads(major: str, minor: str, factor: float = 1.0, n_major: int = 30, n_minor: int = 10) -> list[tuple]:
    """Loads at four sites, all of about the same size; the ones at Columbus are written in the
    minor unit, one of which is `factor` major units."""
    rows = [(f"L{i:03d}", ("Reno", "Dallas", "Memphis")[i % 3], 10.0 + i, major) for i in range(n_major)]
    return rows + [(f"M{i:03d}", "Columbus", (20.0 + i) / factor, minor) for i in range(n_minor)]


# ---------------------------------------------------------------- a unit column


@pytest.mark.parametrize(
    ("minor", "major", "factor"),
    [
        ("lb", "kg", 0.45359237),
        ("kg", "lb", 2.20462262185),
        ("oz", "g", 28.349523125),
        ("g", "oz", 0.0352739619496),
        ("g", "kg", 0.001),
        ("kg", "g", 1000),
        ("mi", "km", 1.609344),
        ("km", "mi", 0.621371192237),
        ("in", "cm", 2.54),
        ("cm", "in", 0.393700787402),
        ("ft", "m", 0.3048),
        ("m", "ft", 3.28083989501),
        ("oz", "lb", 0.0625),
        ("cm", "m", 0.01),
    ],
)
def test_known_units_are_converted_to_the_majority_unit(cur, minor, major, factor):
    rows = _loads(major, minor, factor)
    make(cur, "loads", LOADS, rows)
    result = run(cur, "loads")
    check = find(result, "mixed_units:amount_uom")
    assert check["level"] == "red" and check["rows"] == 10 and check["columns"] == ["amount", "amount_uom"]
    assert check["title"] == f"amount: {major} and {minor} mixed"
    assert check["says"] == f"{major} 30 rows and {minor} 10 rows"
    assert check["explained_by"] == {"col": "site", "values": ["Columbus"], "text": "all site = Columbus"}
    converted = sum(row[2] for row in rows[30:]) * factor
    total = sum(row[2] for row in rows[:30]) + converted
    assert check["impact"]["measure"] == "amount"
    assert check["impact"]["share"] == pytest.approx(converted / total, abs=1e-6)
    assert check["show"] == {"col": "amount_uom", "op": "in", "value": [minor]}
    fix = check["fixes"][0]
    assert fix["label"] == f"Convert {minor} to {major}" and fix["open_form"] is False and fix["by_row"] is False
    assert fix["assumption"] == f"Converted amount from {minor} to {major} (x {factor:.4g}) for site = Columbus"
    assert fix["step"]["op"] == "update" and fix["step"]["params"]["where"] == check["show"]
    assert fix["step"]["params"]["set"][1] == {"col": "amount_uom", "expr": f"'{major}'"}
    well_formed(cur, "loads", result)
    apply_fix(cur, "loads", check)
    assert scalar(cur, "SELECT sum(amount) FROM loads") == pytest.approx(total, rel=1e-9)
    assert cur.execute("SELECT DISTINCT amount_uom FROM loads").fetchall() == [(major,)]
    assert not ids(run(cur, "loads"), "mixed_units")


def test_spellings_of_one_unit_are_one_unit(cur):
    rows = _loads("kg", "LBS", 0.45359237, 30, 6)
    rows += [(f"N{i}", "Columbus", 5.0 + i, "Pounds") for i in range(4)] + [(f"K{i}", "Reno", 9.0, "KG") for i in range(5)]
    make(cur, "loads", LOADS, rows)
    check = find(run(cur, "loads"), "mixed_units:amount_uom")
    assert check["says"] == "kg 35 rows and lb 10 rows"
    assert check["rows"] == 10 and check["show"] == {"col": "amount_uom", "op": "in", "value": ["LBS", "Pounds"]}
    assert check["explained_by"]["values"] == ["Columbus"]
    apply_fix(cur, "loads", check)
    assert dict(cur.execute("SELECT amount_uom, count(*) FROM loads GROUP BY 1").fetchall()) == {"kg": 40, "KG": 5}
    assert not ids(run(cur, "loads"), "mixed_units")


def test_three_units_are_converted_in_one_step(cur):
    rows = _loads("kg", "lb", 0.45359237, 30, 8) + [(f"G{i}", "Lab", 20000.0 + i, "g") for i in range(6)]
    make(cur, "loads", LOADS, rows)
    check = find(run(cur, "loads"), "mixed_units:amount_uom")
    assert check["title"] == "amount: kg, lb and g mixed" and check["rows"] == 14
    assert check["says"] == "kg 30 rows, lb 8 rows and g 6 rows"
    expected = sum(r[2] for r in rows[:30]) + sum(r[2] for r in rows[30:38]) * 0.45359237 + sum(r[2] for r in rows[38:]) / 1000
    assert check["fixes"][0]["label"] == "Convert lb and g to kg"
    apply_fix(cur, "loads", check)
    assert scalar(cur, "SELECT sum(amount) FROM loads") == pytest.approx(expected, rel=1e-9)
    assert not ids(run(cur, "loads"), "mixed_units")


def test_packs_of_n_units_are_multiplied_out_either_way(cur):
    rows = _loads("units", "cartons (10 units)", 10)
    make(cur, "loads", LOADS, rows)
    check = find(run(cur, "loads"), "mixed_units:amount_uom")
    assert check["fixes"][0]["step"]["params"]["set"] == [
        {"col": "amount", "expr": '"amount" * 10'},
        {"col": "amount_uom", "expr": "'units'"},
    ]
    assert check["fixes"][0]["assumption"] == "Converted amount from cartons (10 units) to units (x 10) for site = Columbus"
    rows = _loads("cases (12 units)", "units", 1 / 12)  # most rows count cases: the loose units are turned into cases
    make(cur, "loads", LOADS, rows)
    check = find(run(cur, "loads"), "mixed_units:amount_uom")
    assert check["fixes"][0]["label"] == "Convert units to cases (12 units)"
    apply_fix(cur, "loads", check)
    expected = sum(row[2] for row in rows[:30]) + sum(row[2] for row in rows[30:]) / 12
    assert scalar(cur, "SELECT sum(amount) FROM loads") == pytest.approx(expected, rel=1e-9)
    assert not ids(run(cur, "loads"), "mixed_units")


def test_units_with_no_known_conversion_open_the_update_form(cur):
    rows = [(*row[:3], "kg", "USD" if row[1] != "Columbus" else "EUR") for row in _loads("kg", "kg")]
    make(cur, "loads", {**LOADS, "currency": "VARCHAR"}, rows)
    result = run(cur, "loads")
    assert ids(result, "mixed_units") == ["mixed_units:currency"]
    check = find(result, "mixed_units:currency")
    assert check["level"] == "red" and check["rows"] == 10
    assert check["impact"] == {"measure": None, "share": 0.25, "text": "25% of rows"}
    fix = check["fixes"][0]
    assert check["says"] == "USD 30 rows and EUR 10 rows"
    assert fix["label"] == "Convert EUR to USD..." and fix["open_form"] is True
    assert fix["assumption"] == "Converted amount from EUR to USD"
    assert fix["step"]["params"] == {
        "set": [{"col": "amount", "expr": '"amount" * 1'}, {"col": "currency", "expr": "'USD'"}],
        "where": {"col": "currency", "op": "in", "value": ["EUR"]},
    }


def test_without_a_shared_name_the_unit_column_goes_with_the_nearest_number(cur):
    rows = [(f"L{i:02d}", 3 + i % 4, ("Reno", "Dallas")[i % 2], "lb" if i % 5 == 0 else "kg", 10.0 + i) for i in range(40)]
    kinds = {"load": "VARCHAR", "pieces": "BIGINT", "site": "VARCHAR", "measured in": "VARCHAR", "gross": "DOUBLE"}
    make(cur, "loads", kinds, rows)
    assert find(run(cur, "loads"), "mixed_units:measured in")["columns"] == ["gross", "measured in"]
    kinds = {"load": "VARCHAR", "gross": "DOUBLE", "measured in": "VARCHAR", "pieces": "BIGINT"}
    make(cur, "loads", kinds, [(r[0], r[4], r[3], r[1]) for r in rows])
    assert find(run(cur, "loads"), "mixed_units:measured in")["columns"] == ["gross", "measured in"], "equally near: the one before"


def test_placeholders_in_a_unit_column_are_not_units(cur):
    rows = [(*row[:3], ("kg", "N/A", "?", "-")[i % 4 if i < 8 else 0]) for i, row in enumerate(_loads("kg", "kg"))]
    make(cur, "loads", LOADS, rows)
    result = run(cur, "loads")
    assert not ids(result, "mixed_units") and find(result, "blank_words:amount_uom")["rows"] == 6


def test_one_unit_or_a_plain_label_column_is_not_mixed_units(cur):
    make(cur, "loads", LOADS, _loads("kg", "kg"))
    assert not ids(run(cur, "loads"), "mixed_units")
    rows = [(f"L{i}", ("open", "closed")[i % 2], 10.0 + i, ("12A", "7B", "3C")[i % 3]) for i in range(40)]
    make(cur, "flats", {"id": "VARCHAR", "status": "VARCHAR", "rent": "DOUBLE", "unit": "VARCHAR"}, rows)
    assert not ids(run(cur, "flats"), "mixed_units"), "status has two values and unit holds flat numbers: neither is a unit"
    rows = [(f"L{i}", ("in", "out")[i % 2], 10.0 + i, "x") for i in range(40)]
    make(cur, "moves", {"id": "VARCHAR", "direction": "VARCHAR", "qty": "DOUBLE", "note": "VARCHAR"}, rows)
    assert not ids(run(cur, "moves"), "mixed_units"), '"in" next to "out" is a direction, not inches'


# ---------------------------------------------------------------- units inside cells


def test_units_written_inside_cells(cur):
    rows = [(f"P{i:02d}", f"{10 + i} kg") for i in range(30)] + [(f"Q{i:02d}", f"{20 + i}.5 lb") for i in range(8)]
    make(cur, "parcels", {"parcel": "VARCHAR", "weight": "VARCHAR"}, rows)
    result = run(cur, "parcels")
    check = find(result, "mixed_units:weight")
    assert check["level"] == "red" and check["rows"] == 8 and check["columns"] == ["weight"]
    assert check["title"] == "weight: kg and lb inside cells"
    assert check["says"] == "kg in 30 cells and lb in 8 cells"
    assert shown(cur, "parcels", check) == 8
    well_formed(cur, "parcels", result)
    fix = check["fixes"][0]
    assert fix["step"]["op"] == "formula" and fix["step"]["params"]["name"] == "weight" and not fix["open_form"]
    assert fix["assumption"] == "Read weight as numbers in kg (converted lb x 0.4536)"
    apply_fix(cur, "parcels", check)
    expected = sum(10 + i for i in range(30)) + sum(20.5 + i for i in range(8)) * 0.45359237
    assert scalar(cur, "SELECT sum(weight) FROM parcels") == pytest.approx(expected, rel=1e-9)
    assert not ids(run(cur, "parcels"), "mixed_units")


def test_text_that_is_not_number_plus_unit_is_left_alone(cur):
    rows = [(f"P{i:02d}", ("12 Main St", "5 Oak Ave", "77 Sunset Blvd", "1 Infinite Loop")[i % 4]) for i in range(40)]
    make(cur, "places", {"id": "VARCHAR", "address": "VARCHAR"}, rows)
    assert not ids(run(cur, "places"), "mixed_units")
    rows = [(f"P{i:02d}", f"{10 + i} kg") for i in range(40)]
    make(cur, "parcels", {"parcel": "VARCHAR", "weight": "VARCHAR"}, rows)
    assert not ids(run(cur, "parcels"), "mixed_units"), "one unit throughout is not mixed"


# ---------------------------------------------------------------- one rate on two scales


def test_a_rate_written_as_fractions_and_as_whole_percentages(cur):
    rows = [(f"D{i:02d}", round(0.80 + (i % 20) / 100, 3)) for i in range(40)] + [(f"E{i:02d}", 80.0 + i) for i in range(12)]
    make(cur, "sites", {"day": "VARCHAR", "fill_rate": "DOUBLE"}, rows)
    result = run(cur, "sites")
    check = find(result, "mixed_units:fill_rate")
    assert check["level"] == "red" and check["rows"] == 12
    assert check["says"] == "40 rows from 0 to 1, 12 rows from 1 to 100"
    assert check["show"] == {"col": "fill_rate", "op": ">", "value": 1} and shown(cur, "sites", check) == 12
    assert check["fixes"][0]["label"] == "Divide 12 values by 100"
    well_formed(cur, "sites", result)
    apply_fix(cur, "sites", check)
    assert scalar(cur, "SELECT max(fill_rate) FROM sites") == pytest.approx(0.99)
    assert not ids(run(cur, "sites"), "mixed_units")


def test_when_most_rows_are_whole_percentages_the_fractions_are_scaled_up(cur):
    rows = [(f"D{i:02d}", 80.0 + i % 20) for i in range(40)] + [(f"E{i:02d}", 0.8 + i / 100) for i in range(6)]
    make(cur, "sites", {"day": "VARCHAR", "fill_rate": "DOUBLE"}, rows)
    check = find(run(cur, "sites"), "mixed_units:fill_rate")
    assert check["rows"] == 6 and check["fixes"][0]["label"] == "Multiply 6 values by 100"
    apply_fix(cur, "sites", check)
    assert scalar(cur, "SELECT min(fill_rate) FROM sites") == pytest.approx(80.0)
    assert not ids(run(cur, "sites"), "mixed_units")


def test_prices_from_cents_to_dollars_are_not_two_scales(cur):
    prices = [0.5, 0.75, 0.8, 0.9, 0.95, 0.99, 1.2, 1.5, 2.5, 4.0, 8.0, 15.0, 22.0, 35.0, 48.0, 60.0, 75.0, 90.0]
    make(cur, "items", {"sku": "VARCHAR", "price": "DOUBLE"}, [(f"S{i:03d}", prices[i % len(prices)]) for i in range(90)])
    assert not ids(run(cur, "items"), "mixed_units")


# ---------------------------------------------------------------- one label value on another scale

CAPACITY = {"site": "VARCHAR", "day": "DATE", "capacity": "DOUBLE"}


def test_one_site_running_ten_times_below_the_others(cur):
    rows = [
        (site, f"2026-03-{day:02d}", (5000 + 40 * day + 300 * s) / (10 if site == "Reno" else 1))
        for day in range(1, 29)
        for s, site in enumerate(("Reno", "Dallas", "Memphis", "Columbus"))
    ]
    make(cur, "plan", CAPACITY, rows)
    result = run(cur, "plan")
    check = find(result, "mixed_units:capacity+site")
    assert check["level"] == "red" and check["rows"] == 28 and check["columns"] == ["capacity", "site"]
    assert check["title"] == "capacity: about 10x lower at site = Reno"
    assert check["says"].startswith("Typically ") and check["says"].endswith(" elsewhere: probably another unit")
    assert check["explained_by"] == {"col": "site", "values": ["Reno"], "text": "all site = Reno"}
    assert check["show"] == {"col": "site", "op": "=", "value": "Reno"} and shown(cur, "plan", check) == 28
    fix = check["fixes"][0]
    assert fix["open_form"] is True, "a guessed factor is confirmed by the user before it is applied"
    assert fix["step"] == {
        "op": "update",
        "params": {"set": [{"col": "capacity", "expr": '"capacity" * 10'}], "where": check["show"]},
    }
    reno_now = sum(row[2] for row in rows if row[0] == "Reno") * 10
    assert check["impact"]["share"] == pytest.approx(reno_now / (reno_now + sum(r[2] for r in rows if r[0] != "Reno")), abs=1e-6)
    well_formed(cur, "plan", result)
    apply_fix(cur, "plan", check)
    assert not ids(run(cur, "plan"), "mixed_units")


def test_one_site_running_a_thousand_times_above_the_others(cur):
    rows = [
        (site, f"2026-03-{day:02d}", (50 + day + 3 * s) * (1000 if site == "Dallas" else 1))
        for day in range(1, 29)
        for s, site in enumerate(("Reno", "Dallas", "Memphis", "Columbus"))
    ]
    make(cur, "plan", CAPACITY, rows)
    check = find(run(cur, "plan"), "mixed_units:capacity+site")
    assert check["title"] == "capacity: about 1,000x higher at site = Dallas"
    assert check["fixes"][0]["step"]["params"]["set"] == [{"col": "capacity", "expr": '"capacity" / 1000'}]
    apply_fix(cur, "plan", check)
    assert not ids(run(cur, "plan"), "mixed_units")


def test_a_real_tenfold_spread_that_overlaps_is_not_mixed_units(cur):
    # furniture is typically ten times heavier than the rest, but its light pieces weigh what
    # other families' heavy pieces weigh: the ranges overlap, so it is a real difference
    def weight(family: int, i: int) -> float:
        typical = 50.0 if family == 0 else 5.0
        return typical * (0.05, 0.3, 1.0, 1.0, 1.0, 3.0, 12.0)[i % 7]

    rows = [(("Furniture", "Toys", "Books", "Garden")[f], f"2026-03-{1 + i % 28:02d}", weight(f, i)) for f in range(4) for i in range(70)]
    make(cur, "items", {"family": "VARCHAR", "day": "DATE", "weight": "DOUBLE"}, rows)
    assert not ids(run(cur, "items"), "mixed_units")


def test_two_label_values_or_a_gradual_spread_cannot_say_which_is_odd(cur):
    rows = [(("Reno", "Dallas")[i % 2], "2026-03-01", (5000.0 + i) / (10 if i % 2 == 0 else 1)) for i in range(60)]
    make(cur, "plan", CAPACITY, rows)
    assert not ids(run(cur, "plan"), "mixed_units"), "with two sites there is no telling which one is off"
    rows = [(f"Site {s}", "2026-03-01", (10.0 + i) * 3**s) for s in range(5) for i in range(20)]
    make(cur, "plan", CAPACITY, rows)
    assert not ids(run(cur, "plan"), "mixed_units"), "sizes that step up gradually are sizes, not units"
