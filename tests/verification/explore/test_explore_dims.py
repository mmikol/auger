"""What Explore breaks a measure down by (SPEC 8, design 2.2): the automatic dimensions and what
is skipped, clean ranges, long lists, drill filters that lead exactly to their segment, the
timeline with its grain, and periods that are unfinished."""

from __future__ import annotations

import random
from datetime import date, timedelta
from typing import Iterator

import pytest

from app import explore
from app.case import Case
from app.errors import UserError
from app.explore_dims import pick_grain
from tests.helpers import add_table

HEADER = ["sku", "carrier", "carrier_code", "city", "note", "late", "late_text", "weight", "units", "zone",
          "ship_date", "promo", "country"]  # fmt: skip
TYPES = {"late": "bool", "weight": "decimal", "units": "int", "zone": "int", "ship_date": "date"}
CARRIERS = {"Acme": "AC", "Bolt": "BO", "Crux": "CX", "Dart": "DT", "Echo": "EC"}
LATE = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}}
START = date(2026, 1, 5)  # a Monday


def rows(n: int = 2400) -> list[list[str | None]]:
    rng = random.Random(11)
    out = []
    for i in range(n):
        carrier = rng.choice(list(CARRIERS))
        late = rng.random() < (0.30 if carrier == "Bolt" else 0.10)
        out.append(
            [
                f"SKU-{i:05d}",
                carrier,
                CARRIERS[carrier],
                f"city {min(rng.randrange(80), rng.randrange(80)):02d}",  # 80 cities, the first ones the biggest
                f"free text {i}",
                "yes" if late else "no",
                "late" if late else "on time",
                f"{rng.uniform(0.2, 48):.2f}",
                str(rng.randint(1, 5)),
                str(rng.randint(1, 3)),
                (START + timedelta(days=rng.randrange(56))).isoformat(),
                rng.choice(["spring", "clearance"]) if rng.random() < 0.3 else None,
                "US",
            ]
        )
    return out


@pytest.fixture(scope="module")
def catalog(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Case, str]]:
    case = Case.create(tmp_path_factory.mktemp("dims") / "cases" / "c_dimsdims", "Dims")
    yield case, add_table(case, "parcels", HEADER, rows(), types=TYPES)
    case.close()


def ask(table, **changes) -> dict:
    case, nid = table
    request = {"node": nid, "measure": LATE, "scope": None, "path": [], "time": None, "dims": None, "compare": None,
               "extra_measures": []}  # fmt: skip
    return explore.explore(case, {**request, **changes})


def test_the_automatic_dimensions_and_what_is_skipped(catalog):
    out = ask(catalog)
    cards = {card["label"]: card for card in out["dims"]}
    assert set(cards) == {"carrier", "city", "weight range", "units", "zone", "promo", "weekday of ship_date", "day of ship_date"}
    # sku and note identify rows, country has one value: not dimensions, and nothing to say about them
    assert {(item["col"], item["why"]) for item in out["skipped"]} == {
        ("late", "measure"),
        ("carrier_code", "twin"),
        ("late_text", "restates"),
    }
    texts = {item["col"]: item["text"] for item in out["skipped"]}
    assert texts["late"] == "late is part of how Late rate is worked out."
    assert texts["carrier_code"] == "carrier_code says the same as carrier."
    assert texts["late_text"] == "late_text is left out: it already says which rows count toward Late rate."

    assert [card["label"] for card in out["dims"]][0] == "carrier"  # Bolt runs three times the others
    assert [card["star"] for card in out["dims"]] == [True] + [False] * 7
    assert out["dims"][-1]["label"] == "day of ship_date" and out["dims"][-1]["kind"] == "period"
    kinds = {label: (card["kind"], card["ordered"]) for label, card in cards.items()}
    assert kinds == {
        "carrier": ("category", False),
        "city": ("category", False),
        "promo": ("category", False),
        "weight range": ("bands", True),
        "units": ("category", True),
        "zone": ("category", True),
        "weekday of ship_date": ("part", True),
        "day of ship_date": ("period", True),
    }
    assert [segment["key"] for segment in cards["units"]["segments"]] == [1, 2, 3, 4, 5]
    assert [segment["label"] for segment in cards["weekday of ship_date"]["segments"]] == [
        "1 Mon", "2 Tue", "3 Wed", "4 Thu", "5 Fri", "6 Sat", "7 Sun",
    ]  # fmt: skip
    assert [segment["label"] for segment in cards["promo"]["segments"]][0] == "(blank)"  # by volume: 70% have none


def test_a_number_column_is_cut_into_clean_ranges(catalog):
    card = next(card for card in ask(catalog)["dims"] if card["label"] == "weight range")
    edges = card["dim"]["bins"]
    assert card["dim"] == {"col": "weight", "bins": edges} and edges == [10, 20, 30, 40]
    assert [segment["label"] for segment in card["segments"]] == ["< 10", "10 to 20", "20 to 30", "30 to 40", ">= 40"]
    assert card["segments"][1]["filter"] == {"col": "weight", "bins": edges, "op": "=", "value": "10 to 20"}
    assert sum(segment["n"] for segment in card["segments"]) == 2400


def test_a_long_list_shows_its_largest_segments_and_folds_the_rest(catalog):
    out = ask(catalog)
    card = next(card for card in out["dims"] if card["label"] == "city")
    cities = len({row[3] for row in rows()})
    assert card["values"] == cities > 70 and len(card["segments"]) == 12
    sizes = [segment["n"] for segment in card["segments"]]
    assert sizes == sorted(sizes, reverse=True)
    other = card["other"]
    assert other["label"] == "All others" and other["values"] == cities - 12 and other["key"] is None
    assert other["filter"] == {"col": "city", "op": "not_in", "value": [segment["key"] for segment in card["segments"]]}
    assert sum(sizes) + other["n"] == out["here"]["n"]
    assert sum(segment["a"] for segment in card["segments"]) + other["a"] == pytest.approx(out["here"]["a"])
    inside = ask(catalog, path=[other["filter"]])
    assert inside["here"]["n"] == other["n"] and inside["here"]["value"] == pytest.approx(other["value"])


def test_every_drill_filter_leads_exactly_to_its_segment(catalog):
    out = ask(catalog)
    checked = 0
    for card in out["dims"]:
        for segment in card["segments"][:6]:
            inside = ask(catalog, path=[segment["filter"]], dims=[], time=False)
            assert (inside["here"]["n"], inside["here"]["a"]) == (segment["n"], segment["a"]), segment["filter"]
            assert inside["here"]["rest"]["value"] == pytest.approx(segment["rest_value"])
            checked += 1
    assert checked >= 35


def test_explicit_dimensions_are_taken_as_asked_but_never_explode(catalog):
    out = ask(catalog, dims=["carrier", {"col": "ship_date"}, {"col": "weight"}, {"col": "weight", "bins": [5, 25]},
                             {"col": "ship_date", "grain": "month"}, {"col": "carrier_code"}])  # fmt: skip
    dims = [card["dim"] for card in sorted(out["dims"], key=lambda card: str(card["dim"]))]
    assert {"col": "carrier"} in dims and {"col": "carrier_code"} in dims  # asked for: twins are both shown
    assert {"col": "ship_date", "grain": "day"} in dims  # a date without a grain gets the trend's
    assert {"col": "weight", "bins": [10, 20, 30, 40]} in dims  # a number with many values gets clean ranges
    assert {"col": "weight", "bins": [5, 25]} in dims and {"col": "ship_date", "grain": "month"} in dims
    assert out["skipped"] == []
    with pytest.raises(UserError, match='"sku" has 2,400 different values, too many to break down.'):
        ask(catalog, dims=[{"col": "sku"}])
    assert ask(catalog, dims=[])["dims"] == []


def test_the_timeline_is_picked_and_can_be_switched_off(catalog):
    out = ask(catalog)
    assert (out["trend"]["col"], out["trend"]["grain"], len(out["trend"]["points"])) == ("ship_date", "day", 56)
    assert out["suggest"]["time_cols"] == ["ship_date"]
    by_week = ask(catalog, time={"col": "ship_date", "grain": "week"})
    assert [point["t"] for point in by_week["trend"]["points"]] == [(START + timedelta(days=7 * i)).isoformat() for i in range(8)]
    assert sum(point["n"] for point in by_week["trend"]["points"]) == 2400
    assert "week of ship_date" in [card["label"] for card in by_week["dims"]]
    none = ask(catalog, time=False)
    assert none["trend"] is None
    assert not [card for card in none["dims"] if card["kind"] in ("part", "period")]
    assert ask(catalog, time={"col": None})["trend"] is None


@pytest.mark.parametrize(
    "days, rows, grain",
    [
        (56, 24_000, "day"),  # the finest grain with at most 60 points
        (56, 500, "week"),  # ... unless its periods would be thin
        (10, 5_000, "day"),
        (5, 100, "day"),  # too short for 8 points of anything
        (365, 100_000, "week"),
        (365, 600, "month"),
        (800, 1_000_000, "month"),
        (3_000, 1_000_000, "quarter"),
        (20_000, 1_000_000, "year"),
        (365, 30, "month"),  # thin whatever the grain: the coarsest that still gives 8 points
    ],
)
def test_the_automatic_grain(days, rows, grain):
    assert pick_grain(days, rows, explore.DIM_RULES) == grain


def long_table(case: Case) -> str:
    """Two years of orders, 3 a day, with a status that is blank on some rows."""
    first = date(2024, 1, 1)
    body = [[(first + timedelta(days=i // 3)).isoformat(), "yes" if i % 9 == 0 else "no", str(i % 4)] for i in range(3 * 730)]
    return add_table(case, "history", ["day", "late", "tier"], body, types={"day": "date", "late": "bool", "tier": "int"})


def test_the_grain_follows_the_dates_the_request_narrows_to(case, monkeypatch):
    table = (case, long_table(case))
    assert ask(table)["trend"]["grain"] == "month"  # 730 days, 3 rows a day: weeks would be thin
    march = {"col": "day", "op": "between", "value": ["2025-03-01", "2025-03-31"]}
    assert ask(table, path=[march])["trend"]["grain"] == "day"
    since = {"col": "day", "op": ">=", "value": "2025-06-01"}
    assert ask(table, scope=since)["trend"]["grain"] == "week"
    assert len(ask(table, scope=since)["trend"]["points"]) == 32  # from the Monday before June 1
    one_month = {"col": "day", "grain": "month", "op": "=", "value": "2024-02-01"}
    narrowed = ask(table, scope=one_month)
    assert narrowed["trend"]["grain"] == "day" and len(narrowed["trend"]["points"]) == 29
    assert ask(table, time={"col": "day", "grain": "quarter"})["trend"]["grain"] == "quarter"
    assert len(ask(table, time={"col": "day", "grain": "day"})["trend"]["points"]) == 730

    monkeypatch.setattr(explore, "DIM_RULES", explore.DIM_RULES._replace(max_points=500))
    with pytest.raises(UserError) as error:
        ask(table, time={"col": "day", "grain": "day"}, scope={"col": "tier", "op": "<", "value": 9})
    assert error.value.message == '"day" covers 730 days: too many points for a trend by day.'
    assert error.value.hint == "Use month instead, or narrow the dates first."


def test_segments_are_checked_over_time_on_a_coarser_grain_when_the_trend_is_fine(case):
    table = (case, long_table(case))
    out = ask(table, time={"col": "day", "grain": "day"}, measure={"kind": "agg", "agg": "avg", "col": "tier"},
              dims=[{"col": "late"}])  # fmt: skip
    assert len(out["trend"]["points"]) == 730
    periods = {segment["noise"]["evidence"]["periods"] for segment in out["dims"][0]["segments"]}
    assert periods <= {None, 24}  # months, not 730 days


def unfinished_table(case: Case) -> str:
    """Eight weeks of 70 rows; the data starts on a Wednesday and the last week's outcomes are mostly unknown."""
    body = []
    for week in range(8):
        monday = date(2026, 3, 2) + timedelta(days=7 * week)
        for i in range(70):
            day = monday + timedelta(days=i % 7)
            if week == 0 and day.weekday() < 2:
                continue
            known = week < 7 or i % 10 < 4
            body.append([day.isoformat(), ("yes" if i % 5 == 0 else "no") if known else None, "A" if i % 2 else "B"])
    body.append([None, "yes", "A"])
    return add_table(case, "weeks", ["day", "late", "team"], body, types={"day": "date", "late": "bool"})


def test_unfinished_periods_are_flagged_and_kept_out_of_the_verdict(case):
    out = ask((case, unfinished_table(case)), time={"col": "day", "grain": "week"})
    points = out["trend"]["points"]
    assert [point["t"] for point in points if point["partial"]] == ["2026-03-02", "2026-04-20"]
    assert out["trend"]["verdict"]["periods"] == 6
    assert out["trend"]["undated"] == 1  # a row without a date is on no point, but it counts in the total
    assert out["here"]["n"] == sum(point["n"] for point in points) + 1
    caution = out["standouts"][0]
    assert caution["kind"] == "caution"
    assert caution["sentence"] == "2 unfinished weeks (Mar 2, 2026, Apr 20, 2026) left out of the trend's verdict."
    assert out["here"]["left_out"]["rows"] == 42 and out["here"]["left_out"]["why"] == "late is blank"
