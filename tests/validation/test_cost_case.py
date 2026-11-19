"""A second planted case of another shape (tests/fixtures/generate_costs.py): the cost per unit bought
looks flat company-wide because the mix moved to cheaper part families, while a new contract made
Volta Components about 30% dearer at Monterrey from 2026-03-02. Traps of other kinds than the
practice case: a TOTAL row, amounts in two currencies, dates in two formats, a supplier listed
twice in the master (join fan-out).

The files are generated into a temp folder; the app is driven through the HTTP API; every number
is compared with the generator's truth.json and with a plain-Python reading of the csv files.
"""

from __future__ import annotations

import csv
from datetime import date, datetime

import pytest

from tests.validation.kit import Desk, build, generator, plain, said

COST = {"kind": "ratio", "name": "Cost per unit", "format": "currency", "better": "lower",
        "num": {"agg": "sum", "col": "amount"}, "den": {"agg": "sum", "col": "units"}}  # fmt: skip
VOLTA = {"col": "supplier", "op": "=", "value": "Volta Components"}
MONTERREY = {"col": "plant", "op": "=", "value": "Monterrey"}
KEY = [{"left": "supplier", "right": "supplier"}]


def read_plain(folder) -> list[dict]:
    """purchases.csv with nothing but the csv module: the TOTAL row dropped, both date formats
    read, EUR turned into USD at the rate of the prompt."""
    out = []
    with open(folder / "purchases.csv", newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            if row["po_id"] == "TOTAL":
                continue
            day = datetime.strptime(row["order_date"], "%d.%m.%Y" if "." in row["order_date"] else "%Y-%m-%d").date()
            amount = float(row["amount"]) * (1.10 if row["currency"] == "EUR" else 1.0)
            out.append({**row, "order_date": day, "units": int(row["units"]), "amount": amount})
    return out


def per_unit(rows: list[dict]) -> float:
    return sum(row["amount"] for row in rows) / sum(row["units"] for row in rows)


def planted(row: dict) -> bool:
    return row["supplier"] == "Volta Components" and row["plant"] == "Monterrey"


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    folder = tmp_path_factory.mktemp("cost files")
    truth = generator("generate_costs").write(folder)
    return folder, truth, read_plain(folder)


@pytest.fixture(scope="module")
def arrived(tmp_path_factory, files) -> Desk:
    desk = build(tmp_path_factory, "costs as they arrive")
    with desk.at_work():
        desk.tables = desk.drop([files[0] / "purchases.csv", files[0] / "suppliers.csv"])
    return desk


@pytest.fixture(scope="module")
def fixed(tmp_path_factory, files) -> Desk:
    """The offered fixes taken (EUR to USD at the rate typed into the form, one row per supplier),
    then the supplier master joined on."""
    desk = build(tmp_path_factory, "costs")
    with desk.at_work():
        desk.tables = desk.drop([files[0] / "purchases.csv", files[0] / "suppliers.csv"])
        buys, master = desk.tables["purchases"], desk.tables["suppliers"]
        fix = desk.checks(buys)["mixed_units:currency"]["fixes"][0]
        assert fix["open_form"] and fix["step"]["params"]["set"][0] == {"col": "amount", "expr": '"amount" * 1'}
        fix["step"]["params"]["set"][0]["expr"] = '"amount" * 1.10'  # the rate of the prompt, typed into the form
        desk.post(f"nodes/{buys}/steps", fix["step"])
        desk.take(master, "repeated_key:supplier", "Keep the last")
        desk.tables["joined"] = desk.post("nodes", {"kind": "join", "inputs": [buys, master], "params": {"on": KEY}})["id"]
    return desk


def test_the_traps_are_named_before_they_bite(arrived, files, monkeypatch):
    desk, (folder, truth, rows) = arrived.open(monkeypatch), files
    buys, master = desk.tables["purchases"], desk.tables["suppliers"]
    # the TOTAL row is not a purchase, and the reader says what it did with it
    assert desk.table(buys)["rows"] == truth["purchases"] == len(rows)
    seen = desk.get(f"nodes/{buys}/checks")
    assert seen["receipt"]["totals_rows"] == 1 and "totals" in seen["receipt"]["sentence"]
    found = {check["id"]: check for check in seen["checks"]}
    # two currencies in one column
    money = found["mixed_units:currency"]
    assert money["level"] == "red" and money["rows"] == sum(row["currency"] == "EUR" for row in rows)
    assert "EUR" in money["says"] and money["explained_by"]["col"] == "plant" and money["explained_by"]["values"] == ["Gdansk"]
    # both date formats were read: the saved table has the plain-Python dates
    saved = {row["po_id"]: row["order_date"] for row in desk.rows(buys)}
    assert saved == {row["po_id"]: row["order_date"].isoformat() for row in rows}
    assert any(row["plant"] == "Gdansk" and row["order_date"].day > 12 for row in rows)  # days that cannot be months were among them
    # the supplier listed twice: the join says rows would double before it is built
    assert "repeated_key:supplier" in desk.checks(master)
    volta = sum(row["supplier"] == "Volta Components" for row in rows)
    would = desk.post("join/preview", {"left": buys, "right": master, "on": KEY})
    assert would["result_rows"] == len(rows) + volta and would["relationship"] == "many-to-many"
    warned = " ".join(warning["message"] for warning in would["warnings"])
    assert f"{volta:,} more rows than purchases" in warned and "Totals double-count." in warned
    for text in [*said(seen), warned]:
        plain(text)
    # sized before the currency fix, the figure says it is not final
    sized = desk.size(buys, COST, [VOLTA, MONTERREY, {"col": "order_date", "op": ">=", "value": truth["period"]["contract_date"]}])
    assert sized["sentence"].endswith("Not final: 1 open data problem.")
    assert sized["caveats"][-1] == "Open in Data - amount: USD and EUR mixed: amounts do not add up."


def test_the_fixed_table_is_the_true_one(fixed, files, monkeypatch):
    desk, (folder, truth, rows) = fixed.open(monkeypatch), files
    assert desk.table(desk.tables["joined"])["rows"] == desk.table(desk.tables["purchases"])["rows"] == len(rows)
    saved = {row["po_id"]: row for row in desk.rows(desk.tables["joined"])}
    assert all(float(saved[row["po_id"]]["amount"]) == pytest.approx(row["amount"], abs=0.005) for row in rows)
    assert {row["currency"] for row in saved.values()} == {"USD"}
    out = desk.explore(desk.tables["joined"], COST)
    assert out["here"]["value"] == pytest.approx(per_unit(rows), rel=1e-9) and round(out["here"]["value"], 2) == round(truth["cost_per_unit"]["overall"], 2)
    assert out["here"]["b"] == sum(row["units"] for row in rows)


def test_flat_in_total_but_the_comparison_finds_the_rise_and_the_mix_that_hides_it(fixed, files, monkeypatch):
    desk, (folder, truth, rows) = fixed.open(monkeypatch), files
    contract = date.fromisoformat(truth["period"]["contract_date"])
    before, after = [row for row in rows if row["order_date"] < contract], [row for row in rows if row["order_date"] >= contract]
    split = {"kind": "split", "col": "order_date", "at": contract.isoformat()}
    out = desk.explore(desk.tables["joined"], COST, compare=split)
    told = out["compare"]
    assert told["a"]["value"] == pytest.approx(per_unit(before), rel=1e-9) and told["b"]["value"] == pytest.approx(per_unit(after), rel=1e-9)
    assert (round(told["a"]["value"], 2), round(told["b"]["value"], 2)) == (round(truth["cost_per_unit"]["before"], 2), round(truth["cost_per_unit"]["after"], 2))
    assert told["noise"]["label"] == "noise" and abs(told["delta"]) < 0.02 * told["a"]["value"]  # the total says: nothing happened
    # by part family: every family is dearer (like-for-like up), cheaper families took share (mix down)
    families = sorted({row["part_family"] for row in rows})
    units = [sum(row["units"] for row in part) for part in (before, after)]
    like = 0.0
    for name in families:
        a, b = ([row for row in part if row["part_family"] == name] for part in (before, after))
        share = (sum(row["units"] for row in a) / units[0] + sum(row["units"] for row in b) / units[1]) / 2
        like += share * (per_unit(b) - per_unit(a))
        assert round(per_unit(a), 2) == round(truth["cost_per_unit_by_family"][name]["before"], 2)
        assert round(per_unit(b), 2) == round(truth["cost_per_unit_by_family"][name]["after"], 2)
    card = next(card for card in out["dims"] if card["dim"] == {"col": "part_family"})
    assert card["bridge"]["like_for_like"] == pytest.approx(like, rel=1e-6) and card["bridge"]["mix"] == pytest.approx(told["delta"] - like, rel=1e-6)
    assert card["bridge"]["like_for_like"] > 2 * told["delta"] > 0 > card["bridge"]["mix"]
    # the drivers named are the planted pair, one column at a time; drilled into the plant, the supplier is the driver
    drivers = {standout["filter"]["value"]: standout for standout in out["standouts"] if standout["kind"] == "segment"}
    assert set(drivers) == {"Monterrey", "Volta Components"}
    assert all(standout["noise"]["label"] in ("solid", "likely") for standout in drivers.values())
    inside = desk.explore(desk.tables["joined"], COST, compare=split, path=[MONTERREY])
    first = next(standout for standout in inside["standouts"] if standout["kind"] == "segment")
    here_before, here_after = ([row for row in part if planted(row)] for part in (before, after))
    assert first["filter"] == VOLTA and first["noise"]["label"] == "solid"
    assert first["sentence"].startswith(f"Volta Components: ${per_unit(here_before):.2f} → ${per_unit(here_after):.2f} ")
    assert round(per_unit(here_after), 2) == round(truth["planted_segment"]["cost_per_unit_after"], 2)
    # since the contract date, the combination is the hot spot
    since = desk.explore(desk.tables["joined"], COST, scope={"col": "order_date", "op": ">=", "value": contract.isoformat()})
    spot = since["pairs"][0]
    assert sorted(spot["cells"][0]["filter"], key=lambda step: step["col"]) == [MONTERREY, VOLTA] and spot["noise"]["label"] == "solid"
    assert spot["cells"][0]["value"] == pytest.approx(per_unit(here_after), rel=1e-9)
    for answer in (out, inside, since):
        for text in said(answer):
            plain(text)


def test_size_it_lands_on_what_the_contract_costs(fixed, files, monkeypatch):
    desk, (folder, truth, rows) = fixed.open(monkeypatch), files
    desk.checks(desk.tables["joined"])
    want = truth["planted_segment"]
    contract = date.fromisoformat(want["from"])
    after = [row for row in rows if row["order_date"] >= contract]
    here, rest = [row for row in after if planted(row)], [row for row in after if not planted(row)]
    units = sum(row["units"] for row in here)
    mine = (per_unit(here) - per_unit(rest)) * units
    out = desk.size(desk.tables["joined"], COST, [VOLTA, MONTERREY, {"col": "order_date", "op": ">=", "value": want["from"]}])
    assert out["base"] == units == want["units_after"] and out["days"] == 7 * want["weeks_after"]
    assert out["gain"] == pytest.approx(mine, rel=1e-9) and out["guard"]["label"] == "holds"
    # the planted truth is what the contract adds to the same purchases: the sizing is within 2% of it
    assert out["gain"] == pytest.approx(want["excess_cost_after_usd"], rel=0.02)
    assert out["per_week"] == pytest.approx(want["excess_cost_per_week_usd"], rel=0.02)
    assert out["money"]["high"] == pytest.approx(out["gain"]) and out["direction"] == "less"
    assert out["sentence"].startswith(
        f"If Volta Components → Monterrey matched everything else since Mar 2, 2026 (${per_unit(here):.2f} → ${per_unit(rest):.2f}): "
        f"about ${mine:,.0f} less total amount in 56 days, $"
    )
    assert out["math"].startswith(f"(${per_unit(here):.2f} here − ${per_unit(rest):.2f} everything else since Mar 2, 2026) × {units:,} of volume = ${mine:,.0f} total amount in 56 days")
    assert "Not final" not in out["sentence"]
    # without the date on the path the step is found from the trend: within a week of the contract, and the figure within 10%
    found = desk.size(desk.tables["joined"], COST, [VOLTA, MONTERREY])
    assert found["since"] in ("2026-02-23", "2026-03-02") and found["benchmark"]["label"].startswith("everything else since ")
    assert found["per_week"] == pytest.approx(want["excess_cost_per_week_usd"], rel=0.10)
    for text in said(out) + said(found):
        plain(text)
