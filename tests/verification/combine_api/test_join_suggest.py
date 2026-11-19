"""POST C/join/suggest and GET C/join/suggestions: the keys of the practice case are found, the
canvas gets its dashed edges with a share counted independently, what was found is remembered per
pair of table hashes, and one call never starts on more pairs than its time allows."""

from __future__ import annotations

import time
from collections import Counter

import duckdb
import pytest

import app.api.joins as api
from app import engine, joins
from tests.helpers import SLOW_SQL, add_step, add_table, column
from tests.verification.combine_api.test_combine_kit import (
    CARRIER_KEY,
    LANE_KEY,
    base,
    ids,
    ok,
    plain,
    practice,  # noqa: F401 - fixture
    refused,
)

EDGE_KEYS = {"from", "to", "on", "score", "label", "found", "why"}


def edges_of(client, case) -> dict:
    return ok(client.get(f"{base(case)}/join/suggestions"))


def between(found: dict, a: str, b: str) -> list[dict]:
    return [edge for edge in found["edges"] if {edge["from"], edge["to"]} == {a, b}]


def share_found(case, edge: dict) -> tuple[int, int]:
    """(rows of the edge's first table whose key is written exactly the same in its second table, rows)."""
    def keys(nid: str, side: str) -> list[tuple]:
        parts = [column(case, nid, pair[side]) for pair in edge["on"]]
        return [tuple(None if value is None or not str(value).strip() else str(value) for value in key) for key in zip(*parts)]

    there = {key for key in keys(edge["to"], "right") if None not in key}
    mine = keys(edge["from"], "left")
    return sum(key in there for key in mine), len(mine)


@pytest.fixture
def counted(monkeypatch) -> list[tuple[str, str]]:
    """Every call of joins.suggest made during the test, as (left table, right table)."""
    calls, real = [], joins.suggest

    def spy(cur, left_table, left_cols, right_table, right_cols, *args, **kwargs):
        calls.append((left_table, right_table))
        return real(cur, left_table, left_cols, right_table, right_cols, *args, **kwargs)

    monkeypatch.setattr(joins, "suggest", spy)
    return calls


# ---------------------------------------------------------------- POST C/join/suggest


def test_suggest_finds_the_keys_of_the_practice_case(client, practice):
    tables, url = ids(practice), f"{base(practice)}/join/suggest"
    carriers = ok(client.post(url, json={"left": tables["shipments"], "right": tables["carriers"]}))["pairs"]
    assert {key: carriers[0][key] for key in ("left", "right", "unique")} == {"left": "carrier", "right": "Carrier Name", "unique": "right"}
    assert 0.6 < carriers[0]["score"] <= 1 and plain(carriers[0]["why"]).startswith("All 4 Carrier Name values are in carrier.")
    lanes = ok(client.post(url, json={"left": tables["shipments"], "right": tables["lanes"]}))["pairs"]
    assert lanes[0]["pairs"] == [["origin_dc", "origin_dc"], ["dest_region", "dest_region"]] and lanes[0]["unique"] == "right"
    turned = ok(client.post(url, json={"left": tables["carriers"], "right": tables["shipments"]}, headers={"X-Lane": "join"}))["pairs"]
    assert (turned[0]["left"], turned[0]["right"], turned[0]["unique"]) == ("Carrier Name", "carrier", "left")
    assert ok(client.post(url, json={"left": tables["carriers"], "right": tables["lanes"]})) == {"pairs": []}


def test_suggest_says_what_is_wrong_with_the_tables_it_is_given(client, practice):
    tables, url = ids(practice), f"{base(practice)}/join/suggest"
    assert refused(client.post(url, json={"left": tables["shipments"], "right": "n99"}), 404) == "That table no longer exists."
    assert refused(client.post(url, json={"left": tables["shipments"]}), 404) == "That table no longer exists."
    broken = ok(client.post(f"{base(practice)}/nodes", json={"kind": "sql", "params": {"sql": "select * from lanes"}}))["id"]
    practice.commit("break it", lambda recipe: recipe["nodes"][broken]["params"].update(sql="select nope from lanes"))
    said = refused(client.post(url, json={"left": tables["shipments"], "right": broken}))
    assert said == "sql_1 has a problem, so its columns cannot be compared. Fix sql_1 first."


# ---------------------------------------------------------------- GET C/join/suggestions


def test_the_canvas_connects_shipments_with_carriers_and_with_lanes(client, practice):
    tables = ids(practice)
    found = edges_of(client, practice)
    assert found["pending"] == 0 and 2 <= len(found["edges"]) <= 6
    assert [edge["score"] for edge in found["edges"]] == sorted((edge["score"] for edge in found["edges"]), reverse=True)
    for edge in found["edges"]:
        assert set(edge) == EDGE_KEYS and edge["score"] > 0.6 and plain(edge["why"]) and plain(edge["label"])
        matched, rows = share_found(practice, edge)  # counted here, in plain Python, over the two tables
        assert edge["found"] == round(matched / rows, 4)
        assert edge["label"].endswith(f" · {round(100 * matched / rows)}% found")

    (carriers,) = between(found, tables["shipments"], tables["carriers"])
    assert (carriers["from"], carriers["to"], carriers["on"]) == (tables["shipments"], tables["carriers"], CARRIER_KEY)
    labels = Counter(column(practice, tables["shipments"], "carrier"))
    master = set(column(practice, tables["carriers"], "Carrier Name"))
    assert carriers["found"] == round(sum(n for label, n in labels.items() if label in master) / 24070, 4) == 0.9669
    assert carriers["label"] == "carrier = Carrier Name · 97% found"

    (lanes,) = between(found, tables["shipments"], tables["lanes"])
    assert (lanes["from"], lanes["to"], lanes["on"]) == (tables["shipments"], tables["lanes"], LANE_KEY)
    assert lanes["label"] == "origin_dc and dest_region · 70% found" and lanes["found"] == round((24070 - 7287) / 24070, 4)
    assert between(found, tables["carriers"], tables["lanes"]) == []  # nothing in common


def test_what_was_found_is_remembered_until_a_table_changes(client, practice, counted):
    tables = ids(practice)
    first = edges_of(client, practice)
    assert len(counted) == 6  # four tables: six pairs, each compared once
    assert edges_of(client, practice) == first and len(counted) == 6
    add_step(practice, tables["carriers"], "filter", where={"col": "Carrier Code", "op": "not_blank"}, mode="keep")
    carriers = engine.ensure(practice, tables["carriers"])
    assert edges_of(client, practice) == first
    assert len(counted) == 9 and all(carriers in call for call in counted[6:])  # only the pairs with the changed table
    practice.undo()
    engine.statuses(practice)
    assert edges_of(client, practice) == first and len(counted) == 9  # the old table again: nothing to work out


def test_one_call_stops_starting_on_pairs_when_its_time_is_up_and_the_next_goes_on(client, practice, counted, monkeypatch):
    real = joins.preview

    def slow(*args, **kwargs):
        time.sleep(0.12)
        return real(*args, **kwargs)

    monkeypatch.setattr(joins, "preview", slow)  # every pair that yields an edge now costs 0.12 s more
    monkeypatch.setattr(api, "SUGGEST_BUDGET_S", 0.15)
    answers, started = [], time.monotonic()
    while not answers or answers[-1]["pending"]:
        answers.append(edges_of(client, practice))
        assert len(answers) <= 6
    assert len(answers) >= 2 and time.monotonic() - started < 10
    pending = [answer["pending"] for answer in answers]
    assert pending == sorted(pending, reverse=True) and pending[0] > 0 and pending[-1] == 0
    assert len(counted) == 6 and len(set(counted)) == 6  # no pair was looked at twice on the way
    assert all(len(earlier["edges"]) <= len(later["edges"]) for earlier, later in zip(answers, answers[1:]))
    monkeypatch.setattr(api, "SUGGEST_BUDGET_S", 0.5)
    assert edges_of(client, practice) == answers[-1]


def test_no_time_at_all_starts_nothing(practice, counted):
    assert api.suggestions(practice, budget_s=0) == {"edges": [], "pending": 6}
    assert counted == []
    assert len(api.suggestions(practice)["edges"]) >= 2


def test_tables_that_are_joined_already_get_no_edge(client, practice):
    tables = ids(practice)
    body = {"kind": "join", "inputs": [tables["shipments"], tables["carriers"]], "params": {"on": CARRIER_KEY}}
    joined = ok(client.post(f"{base(practice)}/nodes", json=body))["id"]
    found = edges_of(client, practice)
    assert between(found, tables["shipments"], tables["carriers"]) == []  # a table is built from both
    assert between(found, joined, tables["shipments"]) == [] and between(found, joined, tables["carriers"]) == []
    (onward,) = between(found, joined, tables["lanes"])  # the joined table can go on to the lanes
    assert (onward["from"], onward["to"], onward["on"]) == (joined, tables["lanes"], LANE_KEY)
    assert len(between(found, tables["shipments"], tables["lanes"])) == 1


def test_an_edge_starts_from_the_table_that_is_looked_up_from(client, case):
    regions = add_table(case, "regions", ["code", "region"], [[f"R{n}", f"Region {n}"] for n in range(8)])
    stores = add_table(case, "stores", ["store", "region_code"], [[f"S{n}", f"R{n % 6}"] for n in range(40)])
    engine.statuses(case)
    (edge,) = edges_of(client, case)["edges"]
    assert (edge["from"], edge["to"], edge["on"]) == (stores, regions, [{"left": "region_code", "right": "code"}])
    assert edge["label"] == "region_code = code · 100% found" and edge["found"] == 1.0


def test_when_both_tables_have_one_row_per_key_the_bigger_one_comes_first(client, case):
    few = add_table(case, "few", ["sku", "price"], [[f"A{n}", str(n)] for n in range(30)])
    many = add_table(case, "many", ["sku", "weight"], [[f"A{n}", str(n)] for n in range(10, 90)])
    engine.statuses(case)
    (edge,) = edges_of(client, case)["edges"]
    assert (edge["from"], edge["to"], edge["on"]) == (many, few, [{"left": "sku", "right": "sku"}])
    assert edge["label"] == "sku · 25% found" and edge["found"] == 0.25  # A10 to A29, 20 of the 80 rows


def test_a_copy_of_a_table_and_tables_not_built_yet_are_left_out(client, case):
    stores = add_table(case, "stores", ["store", "region_code"], [[f"S{n}", f"R{n % 6}"] for n in range(40)])
    regions = add_table(case, "regions", ["code", "region"], [[f"R{n}", f"Region {n}"] for n in range(8)])
    assert edges_of(client, case) == {"edges": [], "pending": 0}  # nothing is built: nothing to compare, nothing to wait for
    copy = ok(client.post(f"{base(case)}/nodes/{stores}/duplicate"))["id"]
    ok(client.get(f"{base(case)}/state", params={"wait": 1}))
    found = edges_of(client, case)
    assert between(found, stores, copy) == []  # the same data twice
    assert len(between(found, stores, regions)) == 1 and len(between(found, copy, regions)) == 1


def test_a_pair_the_database_refuses_or_that_takes_too_long_is_not_suggested(client, practice, monkeypatch):
    tables, real = ids(practice), joins.suggest
    lanes, carriers = engine.ensure(practice, tables["lanes"]), engine.ensure(practice, tables["carriers"])

    def moody(cur, left_table, left_cols, right_table, right_cols, *args, **kwargs):
        if lanes in (left_table, right_table) and "x.m_" in left_table + right_table:
            if carriers in (left_table, right_table):
                raise duckdb.ConversionException("Conversion Error: could not read that")
            cur.execute(SLOW_SQL).fetchall()
        return real(cur, left_table, left_cols, right_table, right_cols, *args, **kwargs)

    monkeypatch.setattr(joins, "suggest", moody)
    monkeypatch.setattr(api, "PAIR_LIMIT_S", 0.2)
    monkeypatch.setattr(api, "SUGGEST_BUDGET_S", 30)
    started = time.monotonic()
    found = edges_of(client, practice)
    assert time.monotonic() - started < 5 and found["pending"] == 0
    assert not any(tables["lanes"] in (edge["from"], edge["to"]) for edge in found["edges"])
    assert len(between(found, tables["shipments"], tables["carriers"])) == 1


def test_a_big_table_is_narrowed_on_its_first_rows_and_still_counted_whole(client, practice, monkeypatch):
    whole = edges_of(client, practice)  # the practice tables are small enough to be compared in full
    practice.memo.pop("join_suggestions")
    calls, real = [], joins.suggest

    def spy(cur, left_table, left_cols, right_table, right_cols, *args, **kwargs):
        calls.append((left_table, [column["name"] for column in left_cols], right_table, [column["name"] for column in right_cols]))
        return real(cur, left_table, left_cols, right_table, right_cols, *args, **kwargs)

    monkeypatch.setattr(joins, "suggest", spy)
    monkeypatch.setattr(api, "FIRST_CELLS", 15_000)  # shipments (24,070 rows x 15 columns) now counts as big: 1,000 rows first
    assert edges_of(client, practice) == whole  # the same edges, the same scores, the same shares

    tables = ids(practice)
    shipments, carriers = engine.ensure(practice, tables["shipments"]), engine.ensure(practice, tables["carriers"])
    with_carriers = [call for call in calls if carriers in call[2] and shipments in call[0]]
    assert with_carriers == [
        (f"(SELECT * FROM {shipments} LIMIT 1000)", [column["name"] for column in engine.columns(practice, tables["shipments"])],
         carriers, [column["name"] for column in engine.columns(practice, tables["carriers"])]),
        (shipments, ["carrier"], carriers, ["Carrier Name"]),  # then the whole tables, on the columns that could be keys
    ]  # fmt: skip
    assert sum(1 for call in calls if "LIMIT" not in call[0] and "LIMIT" not in call[2]) >= 6
