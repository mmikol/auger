"""Size it (SPEC 8, design 2.9): the arithmetic of `POST C/explore/size` on a table whose numbers
are known by construction, each benchmark, the weekly / yearly rules and the money."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from app import explore_size
from app.errors import UserError
from tests.helpers import add_table

LATE = {"kind": "share", "name": "Late rate", "where": {"col": "late", "op": "=", "value": True}}
A = {"col": "carrier", "op": "=", "value": "A"}
ROWS = {"A": (1000, 30), "B": (2000, 10), "C": (1000, 5)}  # carrier: (rows, late out of every 100)


def table(case, days: int = 56, name: str = "shipments"):
    """4,000 rows: carrier A is late on 30% of its 1,000 rows, B on 10% of 2,000, C on 5% of 1,000,
    spread evenly over `days` days."""
    rows = []
    for carrier, (count, late) in ROWS.items():
        for i in range(count):
            day = date(2026, 1, 5) + timedelta(days=(i * 13) % days)
            rows.append([carrier, "yes" if (i * 37) % 100 < late else "no", day.isoformat(), "2.5"])
    return add_table(case, name, ["carrier", "late", "day", "cost"], rows, types={"late": "bool", "day": "date", "cost": "decimal"})


def size(case, nid, **changes):
    body = {"node": nid, "measure": LATE, "scope": None, "path": [A], "benchmark": "rest", "unit_cost": None, "since_jump": False}
    return explore_size.size(case, {**body, **changes})


def close(got, want) -> bool:
    return got == pytest.approx(want, rel=1e-9, abs=1e-9)


def test_against_everything_else(case):
    out = size(case, table(case), unit_cost=40, unit_name="late order")
    rest = (2000 * 0.10 + 1000 * 0.05) / 3000
    gain = (0.30 - rest) * 1000
    assert close(out["level"], 0.30) and close(out["target"], rest) and out["base"] == 1000 and out["rows"] == 1000
    assert close(out["gain"], gain) and close(out["gain_half"], gain / 2) and close(out["raw_gain"], gain)
    assert out["days"] == 56 and close(out["per_week"], gain / 8) and close(out["per_year"], gain * 365 / 56)
    assert out["money"] == {
        "low": pytest.approx(gain / 2 * 40), "high": pytest.approx(gain * 40),
        "per_week": pytest.approx(gain / 8 * 40), "per_week_low": pytest.approx(gain / 16 * 40),
        "per_year": pytest.approx(gain * 365 / 56 * 40), "per_year_low": pytest.approx(gain * 365 / 112 * 40),
    }  # fmt: skip
    assert out["caveats"] == ["Assumes the rest of the year looks like these 56 days."]
    assert out["sentence"] == (
        "If A matched everything else (30.0% → 8.3%): about 217 fewer late orders in 56 days, 1,412 a year ($28,244–$56,488)."
    )
    assert out["math"] == (
        "(30.0% here − 8.3% everything else) × 1,000 of volume = 216.7 late orders in 56 days; × 7 ÷ 56 = 27.08 a week; "
        "× 365 ÷ 56 = 1,412 a year; × $40 each = $56,488 a year; half-way: 108.3."
    )
    assert [(item["text"], item["source"]) for item in out["assumptions"]] == [
        ("Benchmark: everything else", "worked out from the data"),
        ("Volume stays the same", "worked out from the data"),
        ("Cost of one late order", "typed in Size it"),
        ("The rest of the year looks like these 56 days", "day, 2026-01-05 to 2026-03-01"),
    ]
    assert out["benchmark"] == {"kind": "rest", "label": "everything else", "value": out["target"]}
    assert (out["scope"], out["path"], out["since"], out["direction"], out["overstated"]) == (None, [A], None, "fewer", False)


def test_against_the_best_quarter_of_peers(case):
    """Peers of A are B (2,000 rows at 10%) and C (1,000 at 5%): the best quarter of their volume
    is reached inside C, so the benchmark is C's 5%."""
    out = size(case, table(case), benchmark="best_quarter")
    assert close(out["target"], 0.05) and close(out["gain"], (0.30 - 0.05) * 1000)
    assert out["benchmark"]["label"] == "the best quarter of the other carrier values" and out["money"] is None
    assert out["sentence"].startswith("If A matched the best quarter of the other carrier values (30.0% → 5.0%): about 250 fewer rows where late = yes")


def test_against_a_typed_target(case):
    nid = table(case)
    out = size(case, nid, benchmark={"target": 0.2}, unit_cost=12.5)
    assert close(out["gain"], 100) and close(out["money"]["high"], 1250) and close(out["money"]["per_week"], 1250 / 8)
    assert out["benchmark"] == {"kind": "target", "label": "a target of 20.0%", "value": 0.2}
    assert out["assumptions"][0] == {"text": "Benchmark: a target of 20.0%", "value": 0.2, "unit": "Late rate", "source": "typed in Size it"}
    whole = size(case, nid, path=[], benchmark={"target": 0.1})  # no path: all rows against the target
    assert close(whole["gain"], (550 / 4000 - 0.1) * 4000) and whole["sentence"].startswith("If all rows matched a target of 10.0%")
    done = size(case, nid, benchmark={"target": 0.5}, unit_cost=12.5)
    assert (done["gain"], done["gain_half"], done["per_week"], done["money"]["high"]) == (0, 0, 0, 0)
    assert done["sentence"] == (
        "A is already at or better than a target of 50.0% (30.0% vs 50.0%): nothing to gain. Takes lower as better, "
        "from the measure's name."
    )
    chosen = size(case, nid, measure={**LATE, "better": "lower"}, benchmark={"target": 0.5})
    assert chosen["sentence"] == "A is already at or better than a target of 50.0% (30.0% vs 50.0%): nothing to gain."
    assert "Already at or better than the benchmark: nothing to gain here." in done["caveats"]


def test_a_measure_that_is_better_when_higher_gains_upward(case):
    nid = table(case)
    on_time = {"kind": "share", "name": "On-time share", "where": {"col": "late", "op": "=", "value": False}}
    out = size(case, nid, measure=on_time)
    assert out["direction"] == "more" and close(out["level"], 0.70) and close(out["gain"], (0.30 - 250 / 3000) * 1000)
    assert " more rows where late = no in 56 days" in out["sentence"]


def test_under_four_weeks_there_is_no_yearly_figure(case):
    out = size(case, table(case, days=20), unit_cost=2)
    assert out["days"] == 20 and out["per_year"] is None and out["money"]["per_year"] is None
    assert close(out["per_week"], out["gain"] * 7 / 20) and close(out["money"]["per_week"], out["gain"] * 7 / 20 * 2)
    assert out["caveats"] == ["Only 20 days of data: shown per week, not per year."]
    assert ", 76 a week ($75.83–$151.67)" in out["sentence"]


def test_a_total_in_money_is_sized_per_row_and_is_money_already(case):
    """Cost is 2.50 on every row except A's, raised to 4.00: the gain is 1.50 a row over A's 1,000 rows."""
    rows = [[carrier, "4.0" if carrier == "A" else "2.5", (date(2026, 1, 5) + timedelta(days=i % 56)).isoformat()]
            for carrier, (count, _) in ROWS.items() for i in range(count)]  # fmt: skip
    nid = add_table(case, "costs", ["carrier", "cost", "day"], rows, types={"cost": "decimal", "day": "date"})
    measure = {"kind": "agg", "agg": "sum", "col": "cost", "format": "currency"}
    out = size(case, nid, measure=measure)
    assert close(out["level"], 4.0) and close(out["target"], 2.5) and close(out["gain"], 1500)
    assert close(out["money"]["high"], 1500) and close(out["money"]["per_year"], 1500 * 365 / 56)
    assert out["sentence"].startswith("If A matched everything else ($4 per row → $2.50 per row): about $1,500 less total cost in 56 days, ")
    assert out["math"].startswith("($4 per row here − $2.50 per row everything else) × 1,000 rows = $1,500 total cost in 56 days; ")


def test_sizing_matches_brute_force_on_generated_data(book):
    """Gold orders against everything else and against the best quarter of the other tiers, on the
    generated table of the other Explore tests: level, benchmark, volume, days and gain row by row."""
    from tests.verification.explore import reference as ref
    from tests.verification.explore.test_explore_numbers import MEASURES, SCOPE

    case, nid, rows = book
    path = [{"col": "tier", "op": "=", "value": "gold"}]
    scope_rows = [row for row in rows if row["status"] != "Cancelled"]
    days = (max(row["day"] for row in scope_rows) - min(row["day"] for row in scope_rows)).days + 1
    for name in ("ratio of counts", "average", "ratio of totals", "total"):
        measure, family, parts = MEASURES[name]
        by_tier = {tier: ref.per_row(ref.kept([row for row in scope_rows if row["tier"] == tier], parts)) for tier in ("gold", "silver", "bronze")}
        gold, others = by_tier["gold"], by_tier["silver"] + by_tier["bronze"]
        level, base = ref.rate(gold), sum(b for _, b in gold)
        out = size(case, nid, measure=measure, scope=SCOPE, path=path, time={"col": "day", "grain": "week"})
        assert close(out["level"], level) and close(out["target"], ref.rate(others)) and close(out["base"], base), name
        assert out["days"] == days == 70 and out["rows"] == len(gold), name
        assert close(out["raw_gain"], max(0.0, (level - ref.rate(others)) * base)), name  # all four are better when lower
        sized_on = out["target"] + out["guard"]["like_for_like"] if out["guard"] and out["guard"]["label"] not in ("holds", "cannot") else level
        assert close(out["level_used"], sized_on) and close(out["gain"], max(0.0, (sized_on - out["target"]) * base)), name
        assert close(out["per_week"], out["gain"] * 7 / days) and close(out["per_year"], out["gain"] * 365 / days), name

        # the best quarter: silver and bronze lined up best first, until a quarter of their volume is counted
        peers = sorted((ref.rate(by_tier[tier]), sum(b for _, b in by_tier[tier])) for tier in ("silver", "bronze"))
        reached, best = 0.0, None
        for value, weight in peers:
            reached += weight
            if reached >= 0.25 * sum(weight for _, weight in peers):
                best = value
                break
        out = size(case, nid, measure=measure, scope=SCOPE, path=path, benchmark="best_quarter", time={"col": "day", "grain": "week"})
        assert close(out["target"], best) and close(out["gain"], max(0.0, (level - best) * base)), name


def test_the_route(client, case):
    nid = table(case)
    body = {"node": nid, "measure": LATE, "path": [A], "benchmark": "rest", "unit_cost": 12.5, "unit_name": "late shipment", "since_jump": False}
    answer = client.post(f"/api/cases/{case.id}/explore/size", json=body, headers={"X-Lane": "explore"})
    assert answer.status_code == 200
    out = answer.json()
    assert {"gain", "gain_half", "per_week", "per_year", "money", "days", "sentence", "math", "caveats", "assumptions"} <= set(out)
    assert {"low", "high", "per_year"} <= set(out["money"]) and close(out["gain"], (0.30 - 250 / 3000) * 1000)
    assert all(set(item) == {"text", "value", "unit", "source"} for item in out["assumptions"])
    refused = client.post(f"/api/cases/{case.id}/explore/size", json={**body, "benchmark": "the moon"})
    assert refused.status_code == 400
    assert refused.json()["error"]["message"] == "Size it against everything else, the best quarter of peers, or a target you type."


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"path": []}, "There is nothing else to size against yet."),
        ({"path": [], "benchmark": "best_quarter"},
         "The best quarter needs peers: a drill-down that ends on a value of a column, like one carrier or one lane."),
        ({"benchmark": {"target": "low"}}, "The target must be a number."),
        ({"unit_cost": -1}, "The cost of one unit cannot be below 0."),
        ({"unit_cost": "a lot"}, "The cost of one unit must be a number."),
        ({"path": [{"col": "carrier", "op": "=", "value": "Z"}]}, "There are no rows here to size."),
        ({"measure": {"kind": "agg", "agg": "median", "col": "cost"}}, None),
        ({"path": [{"col": "carier", "op": "=", "value": "A"}]}, 'The column "carier" no longer exists in shipments.'),
    ],
)  # fmt: skip
def test_what_cannot_be_sized_says_why(case, changes, message):
    with pytest.raises(UserError) as caught:
        size(case, table(case), **changes)
    assert message is None or caught.value.message == message


def test_dates_picked_are_named_with_the_benchmark(case):
    """What the level is measured against is said with its dates, in the sentence and in the sum."""
    nid = table(case)
    since = {"col": "day", "op": ">=", "value": "2026-02-02"}
    for changes in ({"path": [A, since]}, {"scope": since}):
        out = size(case, nid, **changes)
        assert out["sentence"].startswith("If A matched everything else since Feb 2, 2026 (")
        assert " here − " in out["math"] and "everything else since Feb 2, 2026) × " in out["math"]
        assert out["benchmark"]["label"] == "everything else since Feb 2, 2026"
    week = {"col": "day", "grain": "week", "op": "=", "value": "2026-02-02"}
    assert "matched everything else over the same dates (week of Feb 2, 2026) (" in size(case, nid, path=[A, week])["sentence"]
    typed = size(case, nid, benchmark={"target": 0.2})
    assert typed["math"].startswith("(30.0% here − 20.0% target) × 1,000 of volume")


def test_open_problems_found_in_data_are_told_until_they_are_fixed(case):
    """Copies of rows and other spellings of the value on the path change a sizing: once the Data
    view has found them, the sentence says "Not final" and each one is a caveat; fixed, it is gone."""
    from app import rows as rows_api
    from tests.helpers import add_step

    nid = table(case)
    before = size(case, nid)
    assert "Not final" not in before["sentence"]  # nothing has looked at the table yet
    found = {check["kind"] for check in rows_api.table_checks(case, nid)["checks"]}
    assert "exact_copies" in found  # 4,000 rows of 4 columns repeat
    out = size(case, nid)
    assert out["sentence"] == f"{before['sentence']} Not final: 1 open data problem."
    assert [text for text in out["caveats"] if text.startswith("Open in Data - ")] == [
        f"Open in Data - {next(c['title'] for c in rows_api.known_checks(case, nid) if c['kind'] == 'exact_copies')}: "
        "counted more than once."
    ]
    assert out["gain"] == before["gain"]  # the figure itself is the same: only what is said about it changes
    rows_api.set_dismissed(case, nid, "exact_copies", True)
    assert "Not final" not in size(case, nid)["sentence"]
    rows_api.set_dismissed(case, nid, "exact_copies", False)
    add_step(case, nid, "dedupe", keys=None, keep="first")
    rows_api.table_checks(case, nid)
    assert "Not final" not in size(case, nid)["sentence"]


def test_money_per_unit_is_sized_in_money(case):
    """A cost per unit times the units is money: the gain is told in dollars with its range, and
    as "less", without a cost of one unit being typed."""
    rows = [[carrier, str(10 + i % 5), f"{(10 + i % 5) * price:.2f}", (date(2026, 1, 5) + timedelta(days=i % 56)).isoformat()]
            for carrier, price in (("A", 6.0), ("B", 4.0), ("C", 4.0)) for i in range(600)]  # fmt: skip
    nid = add_table(case, "buys", ["carrier", "units", "amount", "day"], rows, types={"units": "int", "amount": "decimal", "day": "date"})
    per_unit = {"kind": "ratio", "name": "Cost per unit", "format": "currency", "num": {"agg": "sum", "col": "amount"}, "den": {"agg": "sum", "col": "units"}}
    out = size(case, nid, measure=per_unit)
    units = sum(10 + i % 5 for i in range(600))
    assert close(out["gain"], 2.0 * units) and close(out["money"]["high"], 2.0 * units) and close(out["money"]["low"], units)
    assert out["direction"] == "less"
    assert out["sentence"].startswith(f"If A matched everything else ($6 → $4): about ${2 * units:,} less total amount in 56 days, $")
    assert out["math"].startswith(f"($6 here − $4 everything else) × {units:,} of volume = ${2 * units:,} total amount in 56 days; ")


def test_money_is_worded_once_and_every_text_quotes_it(case):
    """The sentence, the sum and the short sum for a slide tell one amount in one rounding: `worth`."""
    year = size(case, table(case), unit_cost=40, unit_name="late order")
    gain = (0.30 - (2000 * 0.10 + 1000 * 0.05) / 3000) * 1000
    low, high = f"${round(gain * 365 / 112 * 40):,}", f"${round(gain * 365 / 56 * 40):,}"
    assert year["worth"] == {"per": "a year", "low": low, "high": high, "range": f"{low}–{high}"}
    assert f"({year['worth']['range']})" in year["sentence"] and f"= {high} a year;" in year["math"]
    assert year["math_short"] == f"(30.0% − 8.3%) × 1,000 = 216.7 late orders in 56 days = 1,412 a year × $40 = {high} a year"
    week = size(case, table(case, days=20, name="short"), unit_cost=2)
    assert week["worth"] == {"per": "a week", "low": "$75.83", "high": "$151.67", "range": "$75.83–$151.67"}
    assert "($75.83–$151.67)" in week["sentence"] and week["math_short"].endswith("× $2 = $151.67 a week")
    units = size(case, table(case, name="units"))
    assert units["worth"] is None and "$" not in units["math_short"] and units["math_short"].endswith("= 1,412 a year")


def test_a_guessed_direction_is_said_when_it_finds_nothing_to_gain(case):
    """The trap of the practice case: a "% of rows where ..." measure with no word like "late" in its
    name is taken as better when higher, and the worst carrier looks fine. The sentence says what it took."""
    nid = table(case)
    unnamed = {"kind": "share", "name": "% of rows that were flagged", "where": {"col": "late", "op": "=", "value": True}}
    out = size(case, nid, measure=unnamed)
    assert out["gain"] == 0 and out["sentence"].endswith(
        "nothing to gain. Takes higher as better, from the measure's name."
    )
    assert "takes" not in size(case, nid, measure={**unnamed, "better": "higher"})["sentence"]
    turned = size(case, nid, measure={**unnamed, "better": "lower"})
    assert turned["gain"] > 0 and turned["sentence"].startswith("If A matched everything else")
