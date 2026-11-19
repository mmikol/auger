"""Where a limit cuts what is shown, the answer carries a short note that names the numbers and the setting
(clean-up wave, agent limits, 2026-11-18). Made-up tables: a seed bank's catalogue, a tide gauge."""

from __future__ import annotations

import json

from app import charts, engine, ops_reshape, rows
from tests.helpers import add_table

SEEDS = [[json.dumps({"species": f"s{n}", "origin": {"site": f"plot {n % 4}"}, "tags": ["dry", "cold"][: n % 3]})] for n in range(30)]


def test_the_keys_of_a_json_column_say_when_they_come_from_its_first_cells(case, client, monkeypatch):
    nid = add_table(case, "seeds", ["record"], SEEDS)
    keys = lambda: client.post(f"/api/cases/{case.id}/nodes/{nid}/json_keys", json={"col": "record"}).json()  # noqa: E731
    whole = keys()
    assert whole["rows"] == 30 and whole["note"] is None
    monkeypatch.setattr(ops_reshape, "KEYS_ROWS", 10)
    cut = keys()
    assert cut["rows"] == 10 and cut["note"] == "First 10 of 30 cells (AUGER_JSON_SAMPLE_CELLS)"
    monkeypatch.setattr(ops_reshape, "KEYS_ROWS", 1000)
    monkeypatch.setattr(ops_reshape, "KEYS_MAX", 2)
    assert keys()["note"] == "First 2 keys (AUGER_JSON_KEYS)" and len(keys()["keys"]) == 2


def test_a_scatter_drawn_from_some_of_its_points_says_how_many(case, monkeypatch):
    readings = [[str(hour), str(round(1.5 + (hour % 12) * 0.25, 2))] for hour in range(48)]
    nid = add_table(case, "tide", ["hour", "level_m"], readings, types={"hour": "int", "level_m": "decimal"})
    spec = {"plain": True, "node": nid, "type": "scatter", "x": {"col": "hour"}, "y": {"col": "level_m"}}
    assert charts.chart_data(case, spec)["note"] is None
    monkeypatch.setattr(charts, "MAX_POINTS", 20)
    data = charts.chart_data(case, spec)
    assert len(data["points"]) == 20 and data["note"] == "20 of 48 points (AUGER_CHART_POINTS)"


def test_find_value_counts_the_columns_it_leaves_out(case, monkeypatch):
    monkeypatch.setattr(rows, "LABEL_MAX", 5)
    add_table(case, "tide", ["station", "reading"], [["North", f"r{n}"] for n in range(9)])
    engine.statuses(case)  # the search reads built tables only
    found = rows.search(case, "nor")
    assert [hit["value"] for hit in found["hits"]] == ["North"]
    assert found["not_searched"] == 1 and found["note"] == "Not searched: 1 column over 5 values (AUGER_SEARCH_VALUES_MAX)"
