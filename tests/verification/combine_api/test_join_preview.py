"""POST C/join/preview on the practice case and on small tables: the planted join traps of
truth.json come back through the API with numbers counted independently (Python's csv module, or
plain Python over the table's own rows), the offered fixes work when they are applied through
the API, and the sample is, row for row and name for name, the start of the join itself."""

from __future__ import annotations

from collections import Counter

import pytest

from app import joins
from tests.helpers import SLOW_SQL, Background, add_step, add_table, column, status, wait_for_lane
from tests.verification.combine_api.test_combine_kit import (
    CARRIER_KEY,
    LANE_KEY,
    LANES,
    SHIPMENTS,
    TRUTH,
    base,
    clean,
    ids,
    ok,
    page,
    plain,
    practice,  # noqa: F401 - fixture
    refused,
)

MASTER = set(TRUTH["carrier_share_of_delivered"]["before"]) - {"Local Courier Co"}

def four(by_how: dict) -> dict:
    """The row counts of the four ways of joining these tests are about (the others: tests/verification/parity)."""
    return {how: by_how[how] for how in ("left", "inner", "full", "left_only")}



def preview(client, case, left, right, on, **more) -> dict:
    tables = ids(case)
    body = {"left": tables.get(left, left), "right": tables.get(right, right), "on": on, **more}
    return ok(client.post(f"{base(case)}/join/preview", json=body, headers={"X-Lane": "join"}))


def add_join(client, case, left, right, on, **more) -> str:
    tables = ids(case)
    body = {"kind": "join", "inputs": [tables.get(left, left), tables.get(right, right)], "params": {"on": on, **more}}
    return ok(client.post(f"{base(case)}/nodes", json=body))["id"]


# ---------------------------------------------------------------- shipments x lanes


def test_shipments_x_lanes_shows_the_reno_near_miss_and_the_lane_listed_twice(client, practice):
    keys = Counter((clean(row["origin_dc"]), clean(row["dest_region"])) for row in SHIPMENTS)
    lanes = Counter((row["origin_dc"], row["dest_region"]) for row in LANES)
    matched = sum(n for key, n in keys.items() if key in lanes)
    reno = sum(n for key, n in keys.items() if key[0] == "Reno NV")
    twice = keys[("Memphis TN", "US East")]
    assert (len(SHIPMENTS), reno, twice, lanes[("Memphis TN", "US East")]) == (24070, 7287, 2192, 2)

    found = preview(client, practice, "shipments", "lanes", LANE_KEY, how="left", match="exact")
    left, right = found["left"], found["right"]
    assert (left["name"], left["rows"], right["name"], right["rows"]) == ("shipments", 24070, "lanes", 21)
    assert (left["matched_rows"], left["unmatched_rows"], left["key_blank"]) == (matched, reno, 0)
    assert found["relationship"] == "many-to-many" and (found["how"], found["match"]) == ("left", "exact")

    # trap: "Reno NV" in shipments, "Reno, NV" in lanes
    regions = sorted({key[1] for key in keys}, key=lambda region: -keys[("Reno NV", region)])
    assert [(u["key"], u["rows"], u["closest"]) for u in left["unmatched"]] == [
        (["Reno NV", region], keys[("Reno NV", region)], ["Reno, NV", region]) for region in regions
    ]
    assert left["unmatched"][0]["offer"] == 'Treat "Reno NV" and "Reno, NV" as the same'
    assert found["match_gain"] == found["ignore_case_gain"] == reno

    # trap: the Memphis TN -> US East lane is listed twice, so those shipments come out twice
    assert found["result_rows"] == 24070 + twice == 26262
    assert four(found["result_rows_by_how"]) == {"left": 26262, "inner": matched + twice, "full": 26262 + 5, "left_only": reno}
    assert [(r["key"], r["rows"]) for r in right["repeats"]] == [(["Memphis TN", "US East"], 2)]
    assert found["warnings"][0]["level"] == "warn" and plain(found["warnings"][0]["message"]).startswith(
        "lanes has 2 rows for Memphis TN + US East: 2,192 more rows than shipments."
    )

    # the totals guard: the units of those shipments are counted twice
    units = sum(int(row["units"]) for row in SHIPMENTS)
    doubled = sum(int(row["units"]) for row in SHIPMENTS if (row["origin_dc"], row["dest_region"]) == ("Memphis TN", "US East"))
    totals = {(total["side"], total["column"]): (total["before"], total["after"]) for total in found["totals"]}
    assert totals[("left", "units")] == (units, units + doubled) == (202708, 220999)
    assert found["fix"]["label"] == "Add up lanes per origin_dc + dest_region"
    for warning in found["warnings"]:
        plain(warning["message"])


def test_the_offered_fixes_work_when_they_are_applied_through_the_api(client, practice):
    tables, root = ids(practice), base(practice)
    found = preview(client, practice, "shipments", "lanes", LANE_KEY)

    # the near miss: rewrite "Reno, NV" in lanes, as the offer for that side says
    offer = next(fix for fix in found["left"]["unmatched"][0]["fixes"] if fix["side"] == "right")
    assert offer["steps"] == [{"op": "map_values", "params": {"col": "origin_dc", "map": {"Reno, NV": "Reno NV"}}}]
    ok(client.post(f"{root}/nodes/{tables['lanes']}/steps", json=offer["steps"][0]))
    after = preview(client, practice, "shipments", "lanes", LANE_KEY)
    assert (after["left"]["unmatched_rows"], after["left"]["unmatched"], after["match_gain"]) == (0, [], 0)
    assert after["result_rows"] == 26262  # the lane listed twice still multiplies

    # the lane listed twice: the table the fix describes, then the join against it
    added = ok(client.post(f"{root}/nodes", json={"kind": "group", "inputs": [tables["lanes"]], "params": after["fix"]["group"]}))
    once = preview(client, practice, "shipments", added["id"], LANE_KEY)
    assert once["relationship"] == "many-to-one" and once["result_rows"] == 24070 and once["fix"] is None
    assert [total for total in once["totals"] if total["side"] == "left"] == []
    assert [warning for warning in once["warnings"] if warning["level"] == "warn"] == []
    nid = add_join(client, practice, "shipments", added["id"], LANE_KEY)
    assert status(practice, nid)["rows"] == 24070 and "grew" not in status(practice, nid)
    assert sum(column(practice, nid, "units")) == sum(int(row["units"]) for row in SHIPMENTS)


@pytest.mark.parametrize("how", ["left", "inner", "full", "left_only"])
@pytest.mark.parametrize("match", ["exact", "loose"])
def test_the_sample_is_the_start_of_the_join_itself(client, practice, how, match):
    found = preview(client, practice, "shipments", "lanes", LANE_KEY, how=how, match=match)
    nid = add_join(client, practice, "shipments", "lanes", LANE_KEY, how=how, match=match)
    columns, rows = page(practice, nid, 20)
    assert found["sample_columns"] == columns and found["sample"] == rows
    assert [c["name"] for c in found["result_columns"]] == [c["name"] for c in columns]
    assert found["result_rows"] == status(practice, nid)["rows"] and len(rows) == min(20, found["result_rows"])
    assert (found["result_rows"] == 0) == (how == "left_only" and match == "loose")  # ignoring the comma, every row has a lane
    if how == "full":  # the keys of the right table come along under names of their own
        assert [c["name"] for c in columns][15:17] == ["origin_dc (lanes)", "dest_region (lanes)"]
    if how in ("left", "full"):
        assert status(practice, nid)["grew"] is True  # 26,262 rows from 24,070


# ---------------------------------------------------------------- shipments x carriers


def test_shipments_x_carriers_lists_the_names_that_find_no_carrier(client, practice):
    tables = ids(practice)
    labels = Counter(column(practice, tables["shipments"], "carrier"))
    assert labels == Counter(clean(row["carrier"]) for row in SHIPMENTS)  # the import removed the stray spaces
    assert set(column(practice, tables["carriers"], "Carrier Name")) == MASTER
    strays = {label: n for label, n in labels.items() if label not in MASTER}
    assert strays == {"Summit parcel": 288, "Local Courier Co": 217, "KESTREL LOGISTICS": 214, "Kestrel Logisitcs": 77}

    found = preview(client, practice, "shipments", "carriers", CARRIER_KEY)
    left = found["left"]
    assert found["relationship"] == "many-to-one" and found["result_rows"] == 24070 and found["fix"] is None
    assert (left["unmatched_rows"], left["unmatched_keys"]) == (sum(strays.values()), 4)
    assert [(u["key"][0], u["rows"], u["closest"], u.get("closeness")) for u in left["unmatched"]] == [
        ("Summit parcel", 288, ["Summit Parcel"], "loose"),
        ("Local Courier Co", 217, None, None),  # not in the carrier master, and nothing in it comes close
        ("KESTREL LOGISTICS", 214, ["Kestrel Logistics"], "loose"),
        ("Kestrel Logisitcs", 77, ["Kestrel Logistics"], "spelling"),
    ]
    assert found["match_gain"] == 288 + 214  # the capitals; not the typo, not the courier
    assert found["right"]["unmatched"] == [] and found["right"]["key_unique"] is True
    assert [total for total in found["totals"] if total["side"] == "left"] == []
    assert plain(found["warnings"][0]["message"]).startswith("796 shipments rows unmatched in carriers (3.3%)")

    # the right key is not repeated; every other carriers column is added under its own name
    assert [c["name"] for c in found["sample_columns"]][15:] == [
        "Carrier Code", "Contract Type", "On-Time Target", "Penalty per Late Shipment"]  # fmt: skip
    penalties = dict(zip(column(practice, tables["carriers"], "Carrier Name"), column(practice, tables["carriers"], "Penalty per Late Shipment")))
    for row in found["sample"]:
        assert row[-1] == penalties.get(row[8])  # row[0] is the rid, so the carrier is at 8

    loose = preview(client, practice, "shipments", "carriers", CARRIER_KEY, match="loose")
    assert [(u["key"][0], u["rows"]) for u in loose["left"]["unmatched"]] == [("Local Courier Co", 217), ("Kestrel Logisitcs", 77)]
    assert loose["match_gain"] == 0
    only = preview(client, practice, "shipments", "carriers", CARRIER_KEY, how="left_only", match="loose")
    assert only["result_rows"] == 217 + 77 and {row[8] for row in only["sample"]} <= {"Local Courier Co", "Kestrel Logisitcs"}


def test_take_limits_the_columns_brought_in_and_the_sample_follows(client, practice):
    take = ["Penalty per Late Shipment", "Carrier Name"]
    found = preview(client, practice, "shipments", "carriers", CARRIER_KEY, take=take)
    nid = add_join(client, practice, "shipments", "carriers", CARRIER_KEY, take=take)
    columns, rows = page(practice, nid, 20)
    assert [c["name"] for c in columns][15:] == ["Penalty per Late Shipment"]  # a key column is never repeated
    assert found["sample_columns"] == columns and found["sample"] == rows
    assert {total["column"] for total in found["totals"] if total["side"] == "right"} == {"Penalty per Late Shipment"}


# ---------------------------------------------------------------- small tables: names, blanks, every row


ORDERS = [["o1", "ACME", "5"], ["o2", "acme", "7"], ["o3", "Zed", "1"], ["o4", None, "2"], ["o5", "Nobody", "3"]]
CLIENTS = [["ACME", "North", "10"], ["Zed", "South", "20"], ["Zed", "West", "30"], ["Idle", "East", "40"], [None, "Lost", "50"]]


@pytest.fixture
def pair(case):
    """Two small tables whose columns clash: both have "name" and "units"."""
    orders = add_table(case, "orders", ["id", "name", "units"], ORDERS, types={"units": "int"})
    clients = add_table(case, "clients", ["name", "region", "units"], CLIENTS, types={"units": "int"})
    return case, orders, clients


@pytest.mark.parametrize("how", ["left", "inner", "full", "left_only"])
@pytest.mark.parametrize("match", ["exact", "loose"])
def test_a_small_join_is_shown_whole_with_the_names_the_join_gives(client, pair, how, match):
    case, orders, clients = pair
    on = [{"left": "name", "right": "name"}]
    found = preview(client, case, orders, clients, on, how=how, match=match)
    nid = add_join(client, case, orders, clients, on, how=how, match=match)
    columns, rows = page(case, nid)
    assert found["sample_columns"] == columns and found["sample"] == rows
    assert len(rows) == found["result_rows"] == status(case, nid)["rows"]
    names = [c["name"] for c in columns]
    assert names == [c["name"] for c in found["result_columns"]]
    expected = {"left_only": ["id", "name", "units"], "full": ["id", "name", "units", "name (clients)", "region", "units (clients)"]}
    assert names == expected.get(how, ["id", "name", "units", "region", "units (clients)"])
    rows_of = {"o1": 1, "o2": 1 if match == "loose" else 0, "o3": 2, "o4": 0, "o5": 0}  # partners of each order
    if how == "left":
        assert [row[1] for row in rows] == [oid for oid, n in rows_of.items() for _ in range(max(n, 1))]
    elif how == "inner":
        assert [row[1] for row in rows] == [oid for oid, n in rows_of.items() for _ in range(n)]
    elif how == "left_only":
        assert [row[1] for row in rows] == [oid for oid, n in rows_of.items() if n == 0]
    else:  # then the clients rows that no order uses: Idle and the one without a name
        assert [row[1] for row in rows[-2:]] == [None, None] and [row[5] for row in rows[-2:]] == ["East", "Lost"]
        assert [row[0] for row in rows[-2:]] == ["-5", "-6"]


NASTY_LEFT = 'left "tab" it\'s; select'
NASTY_RIGHT = "Große Tabelle, 表 -- x"
NASTY_KEY = 'ke"y, with \'quotes\''


@pytest.fixture
def nasty(case):
    """Names with spaces, both kinds of quotes, a comment mark, unicode and SQL keywords."""
    left = add_table(case, NASTY_LEFT, [NASTY_KEY, "select", "from"], [["a'b", "1", "x"], ['c"d', "2", "y"], ["é;--", "3", None]], types={"select": "int"})
    right = add_table(case, NASTY_RIGHT, ["where", "select", "größe"], [["a'b", "10", "S"], ["é;--", "30", "L"], ["zz", "40", "M"]], types={"select": "int"})
    return case, left, right


@pytest.mark.parametrize("how", ["left", "full"])
def test_names_with_quotes_keywords_and_unicode_go_through(client, nasty, how):
    case, left, right = nasty
    on = [{"left": NASTY_KEY, "right": "where"}]
    found = preview(client, case, left, right, on, how=how)
    nid = add_join(client, case, left, right, on, how=how)
    columns, rows = page(case, nid)
    assert found["sample_columns"] == columns and found["sample"] == rows
    assert [c["name"] for c in columns][3:] == (["where"] if how == "full" else []) + [f"select ({NASTY_RIGHT})", "größe"]
    assert found["left"]["unmatched"][0]["key"] == ['c"d'] and found["left"]["matched_rows"] == 2
    assert rows[0][1:4] == ["a'b", 1, "x"] and rows[0][-2:] == [10, "S"]


def test_a_table_can_be_joined_with_itself(client, pair):
    case, orders, _ = pair
    on = [{"left": "id", "right": "id"}]
    found = preview(client, case, orders, orders, on)
    nid = add_join(client, case, orders, orders, on)
    columns, rows = page(case, nid)
    assert found["sample_columns"] == columns and found["sample"] == rows and found["relationship"] == "one-to-one"
    assert [c["name"] for c in columns] == ["id", "name", "units", "name (orders)", "units (orders)"]


def test_tables_without_rows_and_with_one_row(client, case):
    none = add_table(case, "none", ["k", "v"], [])
    one = add_table(case, "one", ["k", "w"], [["a", "1"]])
    on = [{"left": "k", "right": "k"}]
    for left, right, how, count in ((none, one, "left", 0), (one, none, "left", 1), (none, one, "full", 1), (one, one, "inner", 1)):
        found = preview(client, case, left, right, on, how=how)
        nid = add_join(client, case, left, right, on, how=how)
        columns, rows = page(case, nid)
        assert found["sample_columns"] == columns and found["sample"] == rows
        assert len(rows) == found["result_rows"] == count


# ---------------------------------------------------------------- nothing is saved; what is refused


def test_a_preview_saves_nothing(client, practice):
    stored = "SELECT count(*) FROM duckdb_tables() WHERE schema_name = 'x'"
    before, tables = ok(client.get(f"{base(practice)}/state")), practice.query(stored)[1]
    preview(client, practice, "shipments", "lanes", LANE_KEY, how="full", match="loose")
    after = ok(client.get(f"{base(practice)}/state"))
    assert (after["rev"], after["recipe"], after["history"]) == (before["rev"], before["recipe"], before["history"])
    assert practice.query(stored)[1] == tables


def test_what_cannot_be_previewed_is_said_in_plain_words(client, practice):
    tables, url = ids(practice), f"{base(practice)}/join/preview"
    pair = {"left": tables["shipments"], "right": tables["carriers"]}

    def said(**body) -> str:
        return refused(client.post(url, json={**pair, "on": CARRIER_KEY, **body}))

    assert said(on=[{"left": "carier", "right": "Carrier Name"}]).startswith('The column "carier" no longer exists in shipments.')
    assert said(on=[{"left": "carrier", "right": "Name"}]).startswith('The column "Name" no longer exists in carriers.')
    assert said(take=["Fleet"]).startswith('The column "Fleet" no longer exists in carriers.')
    assert said(on=[]) == "Pick at least one pair of columns to match the two tables on."
    assert said(on=[{"left": "carrier"}]) == "Pick at least one pair of columns to match the two tables on."
    assert said(how="sideways") == '"sideways" is not a way to join. Use one of: left, inner, full, left_only, right, left_match, cross.'
    assert said(match="fuzzy") == '"fuzzy" is not a way to match keys. Use "exact" or "loose".'
    assert said(take="Carrier Code") == "The columns to bring in must be a list of names."
    assert said(right="n99") == "Pick tables that exist in this EDA."
    assert said(left=None) == "Pick tables that exist in this EDA."
    assert client.post("/api/cases/c_nothere1/join/preview", json=pair).status_code == 404
    assert client.post(url, json=[1, 2]).status_code == 400


def test_the_same_words_as_the_join_itself(client, practice):
    """What the preview refuses, POST C/nodes refuses with the same sentence."""
    tables = ids(practice)
    for params in (
        {"on": [{"left": "carier", "right": "Carrier Name"}]},
        {"on": CARRIER_KEY, "take": ["Fleet"]},
        {"on": CARRIER_KEY, "how": "outer"},
        {"on": "carrier"},
    ):
        pair = {"left": tables["shipments"], "right": tables["carriers"]}
        said = refused(client.post(f"{base(practice)}/join/preview", json={**pair, **params}))
        node = {"kind": "join", "inputs": [tables["shipments"], tables["carriers"]], "params": params}
        assert said == refused(client.post(f"{base(practice)}/nodes", json=node))


def test_a_table_with_a_problem_is_named(client, pair):
    case, orders, clients = pair
    broken = ok(client.post(f"{base(case)}/nodes", json={"kind": "sql", "params": {"sql": "select * from orders"}}))["id"]
    case.commit("break it", lambda recipe: recipe["nodes"][broken]["params"].update(sql="select nope from orders"))
    said = refused(client.post(f"{base(case)}/join/preview", json={"left": broken, "right": clients, "on": [{"left": "name", "right": "name"}]}))
    assert said == "sql_1 has a problem, so the join cannot be worked out. Fix sql_1 first."


# ---------------------------------------------------------------- lanes and the time limit


def test_a_newer_preview_on_the_lane_stops_the_older_one(client, practice, monkeypatch):
    tables, real, calls = ids(practice), joins.preview, []

    def slow_first(cur, *args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            cur.execute(SLOW_SQL).fetchall()  # the older preview: still counting when the newer one arrives
        return real(cur, *args, **kwargs)

    monkeypatch.setattr(joins, "preview", slow_first)
    body = {"left": tables["shipments"], "right": tables["carriers"], "on": CARRIER_KEY}
    url, lane = f"{base(practice)}/join/preview", {"X-Lane": "join"}
    older = Background(lambda: client.post(url, json=body, headers=lane))
    wait_for_lane(practice, "join")
    newer = client.post(url, json=body, headers=lane)
    assert newer.status_code == 200 and newer.json()["result_rows"] == 24070
    assert older.done().result.status_code == 499 and older.result.json()["error"]["code"] == "cancelled"
    assert older.seconds < 5


def test_a_preview_that_takes_too_long_is_stopped(client, practice, monkeypatch):
    import app.api.joins as api

    def never_ends(cur, *args, **kwargs):
        cur.execute("SELECT 1").fetchall()
        cur.execute(SLOW_SQL).fetchall()

    monkeypatch.setattr(joins, "preview", never_ends)
    monkeypatch.setattr(api, "READ_LIMIT_S", 0.3)
    tables = ids(practice)
    body = {"left": tables["shipments"], "right": tables["carriers"], "on": CARRIER_KEY}
    older = Background(lambda: client.post(f"{base(practice)}/join/preview", json=body))
    assert refused(older.done().result) == "That took longer than 0.3 seconds (AUGER_READ_SECONDS). Narrow it down with a filter first."
    assert older.seconds < 5


# ---------------------------------------------------------------- the sample around its own size


@pytest.mark.parametrize("how", ["left", "inner", "full", "left_only"])
@pytest.mark.parametrize("size", [0, 1, 19, 20, 21, 45])
def test_the_sample_is_right_whatever_the_size_and_order_of_the_left_table(client, case, how, size):
    """The left table is shown in an order of its own (a sort step) and has rows removed; its
    keys find none, one or many rows on the right; the right table has rows of its own."""
    keys = ["k0", "k1", "k2", "k3", None, "k5", "k6"]
    left = add_table(case, "left", ["n", "key", "amount"], [[str(n), keys[n % 7], str(n * 10)] for n in range(size + 3)], types={"n": "int", "amount": "int"})
    add_step(case, left, "filter", where={"col": "n", "op": "in", "value": [1, 4, 8]}, mode="remove")
    add_step(case, left, "sort", by=[{"col": "amount", "dir": "desc"}])
    right_rows = [["k1", "one"], ["k2", "two a"], ["k2", "two b"], ["k9", "nobody's"], [None, "blank"]] + [["k3", f"three {n}"] for n in range(25)]
    right = add_table(case, "right", ["key", "label"], right_rows)
    on = [{"left": "key", "right": "key"}]
    found = preview(client, case, left, right, on, how=how)
    nid = add_join(client, case, left, right, on, how=how)
    columns, rows = page(case, nid, 20)
    assert found["sample_columns"] == columns and found["sample"] == rows
    total = status(case, nid)["rows"]
    assert found["result_rows"] == total and len(rows) == min(20, total)
    if how in ("left", "full") and rows and size > 8:
        assert rows[0][1] == size + 2  # the left table's own order: the biggest amount first
