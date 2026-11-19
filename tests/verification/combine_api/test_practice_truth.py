"""The practice EDA, cleaned with recipe steps, gives the planted answer of truth.json three ways:
through the SQL console, through a join with the carrier master, and recomputed in plain Python
from the exported CSV file and workbook."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import date

import pytest
from python_calamine import CalamineWorkbook

from tests.helpers import add_step
from tests.verification.combine_api.test_combine_kit import (
    CARRIER_KEY,
    TRUTH,
    base,
    ids,
    ok,
    practice,  # noqa: F401 - fixture
)

CHANGE = TRUTH["period"]["change_date"]
LATE = "avg(case when delivered_date > promised_date then 1.0 else 0.0 end)"
DELIVERED = "status = 'Delivered'"
WHEN = {"before": f"ship_date < DATE '{CHANGE}'", "after": f"ship_date >= DATE '{CHANGE}'"}


@pytest.fixture
def cleaned(practice):
    """The practice EDA with the traps of its shipments table cleaned away: exact copies, stale
    "In Transit" copies, and the spellings of carriers and statuses."""
    shipments = ids(practice)["shipments"]
    add_step(practice, shipments, "dedupe", keys=None, keep="first")
    add_step(practice, shipments, "dedupe", keys=["shipment_id"], keep="last")
    spellings = {"Summit parcel": "Summit Parcel", "KESTREL LOGISTICS": "Kestrel Logistics", "Kestrel Logisitcs": "Kestrel Logistics"}
    add_step(practice, shipments, "map_values", col="carrier", map=spellings)
    add_step(practice, shipments, "map_values", col="status", map={"DELIVERED": "Delivered", "delivered": "Delivered"})
    return practice


def ask(client, case, sql: str) -> list[list]:
    return [row[1:] for row in ok(client.post(f"{base(case)}/sql", json={"sql": sql, "limit": 1000}))["rows"]]


def test_the_console_finds_the_planted_answer(client, cleaned):
    count, rate = ask(client, cleaned, f"select count(*), {LATE} from shipments where {DELIVERED}")[0]
    assert count == TRUTH["delivered_shipments"] == 23493 and round(rate, 4) == TRUTH["late_rate"]["overall"]
    for when, condition in WHEN.items():
        rate = ask(client, cleaned, f"select {LATE} from shipments where {DELIVERED} and {condition}")[0][0]
        assert round(rate, 4) == TRUTH["late_rate"][when]
        for key, column in (("late_rate_by_carrier", "carrier"), ("late_rate_by_dc", "origin_dc"), ("late_rate_by_service", "service_level")):
            found = ask(client, cleaned, f"select {column}, count(*), {LATE} from shipments where {DELIVERED} and {condition} group by 1")
            assert {row[0]: {"n": row[1], "late_rate": round(row[2], 4)} for row in found} == TRUTH[key][when]
    planted = TRUTH["planted_segment"]
    segment = f"carrier = '{planted['carrier']}' and origin_dc = '{planted['origin_dc']}'"
    count, rate = ask(client, cleaned, f"select count(*), {LATE} from shipments where {DELIVERED} and {WHEN['after']} and {segment}")[0]
    assert (count, round(rate, 4)) == (planted["delivered_after"], planted["late_rate_after"])
    rate = ask(client, cleaned, f"select {LATE} from shipments where {DELIVERED} and {WHEN['before']} and {segment}")[0][0]
    assert round(rate, 4) == planted["late_rate_before"]


def test_the_join_with_the_carrier_master_prices_the_excess_late_shipments(client, cleaned):
    tables, planted = ids(cleaned), TRUTH["planted_segment"]
    pair = {"left": tables["shipments"], "right": tables["carriers"], "on": CARRIER_KEY}
    found = ok(client.post(f"{base(cleaned)}/join/preview", json=pair))
    assert found["result_rows"] == TRUTH["files"]["shipments.csv"]["true_shipments"] == 24016
    assert [entry["key"] for entry in found["left"]["unmatched"]] == [["Local Courier Co"]]  # the one carrier not in the master
    node = {"kind": "join", "inputs": [pair["left"], pair["right"]], "params": {"on": CARRIER_KEY, "how": "left"}, "name": "priced"}
    ok(client.post(f"{base(cleaned)}/nodes", json=node))
    excess, penalty = ask(client, cleaned, f"""
        with d as (select *, delivered_date > promised_date as late,
                          carrier = '{planted['carrier']}' and origin_dc = '{planted['origin_dc']}' as planted
                   from priced where {DELIVERED} and {WHEN['after']})
        select sum(case when planted and late then 1 else 0 end) - avg(case when not planted then late::int end) * sum(planted::int),
               max(case when planted then "Penalty per Late Shipment" end) from d""")[0]
    assert round(excess, 1) == planted["excess_late_shipments_after"] and penalty == planted["penalty_per_late_shipment"]
    assert round(excess * penalty / planted["weeks_after"], 2) == planted["excess_penalty_per_week_usd"] == 2282.73


@pytest.mark.parametrize("fmt", ["csv", "xlsx"])
def test_the_exported_file_holds_the_planted_answer(client, cleaned, fmt, tmp_path):
    response = client.get(f"{base(cleaned)}/nodes/{ids(cleaned)['shipments']}/export", params={"format": fmt})
    assert response.status_code == 200
    if fmt == "csv":
        header, *lines = csv.reader(io.StringIO(response.content[3:].decode("utf-8"), newline=""))
        dates = [position for position, name in enumerate(header) if name.endswith("_date")]
        lines = [[date.fromisoformat(cell) if position in dates and cell else cell for position, cell in enumerate(line)] for line in lines]
    else:
        (tmp_path / "shipments.xlsx").write_bytes(response.content)
        header, *lines = CalamineWorkbook.from_path(str(tmp_path / "shipments.xlsx")).get_sheet_by_index(0).to_python()
    assert len(lines) == TRUTH["files"]["shipments.csv"]["true_shipments"]
    counted = defaultdict(lambda: [0, 0])  # (delivered, late) overall, per period, per period and carrier
    for row in (dict(zip(header, line)) for line in lines):
        if row["status"] == "Delivered":
            when = "after" if row["ship_date"] >= date.fromisoformat(CHANGE) else "before"
            for key in ("overall", when, (when, row["carrier"])):
                counted[key][0] += 1
                counted[key][1] += row["delivered_date"] > row["promised_date"]
    assert counted["overall"][0] == TRUTH["delivered_shipments"]
    for key in ("overall", "before", "after"):
        assert round(counted[key][1] / counted[key][0], 4) == TRUTH["late_rate"][key]
    for when in ("before", "after"):
        by_carrier = {key[1]: {"n": n, "late_rate": round(late / n, 4)} for key, (n, late) in counted.items() if isinstance(key, tuple) and key[0] == when}
        assert by_carrier == TRUTH["late_rate_by_carrier"][when]
