"""A selection in a board becomes one filter step right below it: a set of values (blanks
included), a range of numbers or dates, a cell of a pivot or a heat map (two columns), kept or
removed - and its sentence stays short."""

from __future__ import annotations

from datetime import date

import pytest

from app import engine, rows, steps
from tests.helpers import status
from tests.verification.boards.test_boards_kit import DATA, at_keep, path, rows_at  # noqa: F401 - fixtures

KEPT = at_keep(DATA)


def select(case, p, where: dict, mode: str = "keep") -> tuple[str, list[str]]:
    """Put a board below the step "keep", and the filter of a selection in it right below the
    board: (the sentence of the filter, the ids of the rows that leave it)."""
    listed = [step["id"] for step in case.recipe["nodes"][p.nid]["steps"]]
    board = steps.add_step(case, p.nid, "view", {"type": "chart"}, at=listed.index(p.keep) + 1)
    sid = steps.add_step(case, p.nid, "filter", {"where": where, "mode": mode}, at=listed.index(p.keep) + 2)
    assert [row["id"] for row in rows_at(case, p.nid, board)] == [row["id"] for row in KEPT]  # the board still shows what flowed in
    assert status(case, p.nid)["status"] == "ok"
    return status(case, p.nid)["sentences"][sid], [row["id"] for row in rows_at(case, p.nid, sid)]


def ids(test) -> list[str]:
    return [row["id"] for row in KEPT if test(row)]


@pytest.mark.parametrize(
    "where, test, said",
    [
        ({"col": "carrier", "op": "in", "value": ["Kestrel"]}, lambda r: r["carrier"] == "Kestrel", 'carrier = "Kestrel"'),
        ({"col": "carrier", "op": "in", "value": ["Kestrel", "Harbor"]}, lambda r: r["carrier"] in ("Kestrel", "Harbor"), 'carrier In ("Kestrel", "Harbor")'),
        ({"col": "carrier", "op": "in", "value": ["Summit", None]}, lambda r: r["carrier"] in ("Summit", None), 'carrier In ("Summit", Null)'),
        ({"col": "carrier", "op": "is_blank"}, lambda r: r["carrier"] is None, "carrier Is null"),
        ({"col": "units", "op": "in", "value": [2, 5]}, lambda r: r["units"] in (2, 5), "units In (2, 5)"),
        (
            {"all": [{"col": "weight", "op": ">=", "value": 10}, {"col": "weight", "op": "<", "value": 20}]},
            lambda r: r["weight"] is not None and 10 <= r["weight"] < 20,
            "weight ≥ 10 AND < 20",
        ),
        (
            {"any": [
                {"all": [{"col": "weight", "op": ">=", "value": 10}, {"col": "weight", "op": "<", "value": 20}]},
                {"all": [{"col": "weight", "op": ">=", "value": 30.5}, {"col": "weight", "op": "<", "value": 40}]},
                {"col": "weight", "op": "is_blank"},
            ]},
            lambda r: r["weight"] is None or 10 <= r["weight"] < 20 or 30.5 <= r["weight"] < 40,
            "(weight ≥ 10 AND < 20) OR (weight ≥ 30.5 AND < 40) OR weight Is null",
        ),
        (
            {"all": [{"col": "day", "op": ">=", "value": "2026-02-01"}, {"col": "day", "op": "<", "value": "2026-03-01"}]},
            lambda r: r["day"] is not None and date(2026, 2, 1) <= r["day"] < date(2026, 3, 1),
            "day ≥ 2026-02-01 AND < 2026-03-01",
        ),
        (
            {"col": "day", "op": "between", "value": ["2026-02-01", "2026-02-28"]},
            lambda r: r["day"] is not None and date(2026, 2, 1) <= r["day"] <= date(2026, 2, 28),
            "day Between 2026-02-01 AND 2026-02-28",
        ),
        (
            {"col": "day", "grain": "month", "op": "in", "value": ["2026-02-01", "2026-04-01"]},
            lambda r: r["day"] is not None and r["day"].month in (2, 4),
            "month of day In (2026-02-01, 2026-04-01)",
        ),
        (
            {"all": [{"col": "carrier", "op": "=", "value": "Kestrel"}, {"col": "units", "op": "=", "value": 3}]},
            lambda r: r["carrier"] == "Kestrel" and r["units"] == 3,
            'carrier = "Kestrel" AND units = 3',
        ),
        (
            {"any": [
                {"all": [{"col": "carrier", "op": "=", "value": None}, {"col": "units", "op": "=", "value": 3}]},
                {"all": [{"col": "carrier", "op": "=", "value": "Summit"}, {"col": "units", "op": "=", "value": 4}]},
            ]},
            lambda r: (r["carrier"], r["units"]) in ((None, 3), ("Summit", 4)),
            '(carrier Is null AND units = 3) OR (carrier = "Summit" AND units = 4)',
        ),
    ],
)  # fmt: skip
def test_a_selection_is_one_filter_step_kept_or_removed(case, path, where, test, said):
    sentence, kept = select(case, path, where)
    assert sentence == f"Filter: {said}" and kept == ids(test) and 0 < len(kept) < len(KEPT)
    case.undo()
    case.undo()
    sentence, left = select(case, path, where, "remove")
    assert sentence == f"Filter: Remove {said}" and left == ids(lambda row: not test(row))
    assert engine.effects(case, path.nid)[case.recipe["nodes"][path.nid]["steps"][3]["id"]]["rows_after"] == len(left)


def test_a_band_is_only_said_short_when_it_is_one(case):
    say = lambda where: steps.describe({"op": "filter", "params": {"where": where}})  # noqa: E731
    low, high = {"col": "weight", "op": ">=", "value": 10}, {"col": "weight", "op": "<", "value": 20}
    assert say({"all": [low, high]}) == "Filter: weight ≥ 10 AND < 20"
    assert say({"all": [low, {**high, "op": "<="}]}) == "Filter: weight ≥ 10 AND weight ≤ 20"
    assert say({"all": [low, {**high, "col": "units"}]}) == "Filter: weight ≥ 10 AND units < 20"
    assert say({"all": [low, high, {"col": "units", "op": "=", "value": 2}]}) == "Filter: weight ≥ 10 AND weight < 20 AND units = 2"
    assert say({"all": [{"all": [low, high]}, {"col": "units", "op": "=", "value": 2}]}) == "Filter: (weight ≥ 10 AND < 20) AND units = 2"
    assert say({"not": {"all": [low, high]}}) == "Filter: NOT (weight ≥ 10 AND weight < 20)"
    month = {"col": "day", "grain": "month"}
    assert say({"all": [{**month, "op": ">=", "value": "2026-01-01"}, {**month, "op": "<", "value": "2026-03-01"}]}) == "Filter: month of day ≥ 2026-01-01 AND < 2026-03-01"


def test_every_cell_of_a_pivot_selects_exactly_the_rows_it_counts(case, path):
    spec = {"rows": ["carrier", {"col": "day", "grain": "month"}], "across": "units", "values": [{"agg": "count"}]}
    data = rows.pivot_at(case, path.nid, spec, path.keep)
    dims = [field for field in data["fields"] if field["role"] == "row"]
    cells = [(position, field) for position, field in enumerate(data["fields"], start=1) if field["role"] == "value"]
    checked = 0
    for row in data["rows"]:
        along = [{**field["dim"], "op": "=", "value": value} for field, value in zip(dims, row[1:])]
        for position, field in cells:
            where = {"all": [*along, {**data["across"]["dim"], "op": "=", "value": field["across"]}]}
            assert rows.page(case, path.nid, limit=0, filter=where, at=path.keep)["matched"] == row[position]
            checked += row[position]
    assert checked == len(KEPT)  # every row is in exactly one cell


def test_a_cell_of_a_heat_map_is_two_columns(client, case, path):
    spec = {"plain": True, "type": "heatmap", "node": path.nid, "x": {"col": "carrier"}, "series": {"col": "units"}}
    answer = client.post(f"/api/cases/{case.id}/charts/data", json={"spec": spec, "at": path.keep})
    assert answer.status_code == 200, answer.text
    data = answer.json()
    assert {cat["key"] for cat in data["cats"]} == {"Harbor", "Kestrel", "Summit", None} and len(data["series"]) == len({row["units"] for row in KEPT})
    for series in data["series"]:
        for cat, value in zip(data["cats"], series["values"]):
            where = {"all": [{"col": "carrier", "op": "=", "value": cat["key"]}, {"col": "units", "op": "=", "value": series["key"]}]}
            want = sum(row["carrier"] == cat["key"] and row["units"] == series["key"] for row in KEPT)
            assert rows.page(case, path.nid, limit=0, filter=where, at=path.keep)["matched"] == want == (value or 0)
