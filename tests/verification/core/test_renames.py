"""Renames follow through (SPEC 13): when a rename step is added, changed, removed or switched, or
the columns of a file table get other names, every reference moves to the new name in the same
commit - in the later steps of the table and in the tables built from it. SQL typed by the user
is left alone and, when it breaks, says what the column is called now."""

import random
import time

import pytest

from app import cases, engine, ingest, nodes, steps
from app.errors import UserError
from tests.helpers import add_step, add_table, column, status, table

SHIPMENTS = [
    ["S1", "Kestrel", "5", "2026-03-09", "fragile"],
    ["S2", "kestrel", "7", "2026-03-10", None],
    ["S3", "Summit", "1", "2026-03-16", "late"],
    ["S4", None, "2", "2026-03-17", None],
    ["S5", "Ghost", "3", None, None],
]
CARRIERS = [["KESTREL", "LTL", "k"], ["SUMMIT", "Parcel", "s"]]
NEW = "Carrier Name"
BROKEN = 'There is no column called "carrier" any more: it was renamed to "Carrier Name". Use that instead.'


class Chain:
    """shipments (a file) -> joined (with carriers) -> summary (grouped), with steps on every table."""

    def __init__(self, case):
        self.case = case
        self.shipments = add_table(case, "shipments", ["id", "carrier", "units", "ship_date", "note"], SHIPMENTS, types={"units": "int", "ship_date": "date"})
        self.upper = add_step(case, self.shipments, "text", cols=["carrier"], fn="upper")
        self.named = add_step(case, self.shipments, "filter", where={"col": "carrier", "op": "not_blank"})
        self.sort = add_step(case, self.shipments, "sort", by=[{"col": "carrier"}, {"col": "id"}])
        self.once = add_step(case, self.shipments, "dedupe", keys=["id", "Carrier"])  # another spelling of the same column
        self.carriers = add_table(case, "carriers", ["name", "mode", "note"], CARRIERS)
        on = [{"left": "carrier", "right": "name"}]
        self.joined = nodes.add_node(case, "join", [self.shipments, self.carriers], {"on": on, "take": ["mode", "note"]}, name="joined")
        self.fill = add_step(case, self.joined, "fill", col="mode", mode="value", value="Unknown")
        self.real = add_step(case, self.joined, "filter", where={"all": [{"col": "carrier", "op": "!=", "value": "GHOST"}, {"col": "units", "op": ">", "value": 0}]})
        group = {
            "by": [{"col": "carrier"}, {"col": "ship_date", "grain": "week"}],
            "aggs": [{"name": "Total units", "agg": "sum", "col": "units"}, {"name": "Named", "agg": "count", "where": {"col": "carrier", "op": "not_blank"}}],
        }
        self.summary = nodes.add_node(case, "group", [self.joined], group, name="summary")
        self.order = add_step(case, self.summary, "sort", by=[{"col": "carrier", "dir": "desc"}])
        self.hauler = add_step(case, self.summary, "rename", map={"carrier": "Hauler"})
        self.last = add_step(case, self.summary, "filter", where={"col": "Hauler", "op": "not_blank"})
        self.all = (self.shipments, self.carriers, self.joined, self.summary)

    def rename(self, at: int = 3, to: str = NEW) -> str:
        """Rename shipments.carrier after the filter (and before the sort), as the user would."""
        return steps.add_step(self.case, self.shipments, "rename", {"map": {"carrier": to}}, at=at)

    def params(self, nid: str, sid: str | None = None) -> dict:
        node = self.case.recipe["nodes"][nid]
        return node["params"] if sid is None else steps.get_step(node, sid)["params"]

    def data(self) -> dict:
        return {nid: table(self.case, nid) for nid in self.all}

    def names(self, nid: str) -> list[str]:
        return [c["name"] for c in status(self.case, nid)["columns"]]

    def healthy(self) -> bool:
        return all(found["status"] == "ok" for found in engine.statuses(self.case).values())


@pytest.fixture
def chain(case) -> Chain:
    return Chain(case)


# ---------------------------------------------------------------- a rename at the source of a chain


def test_a_rename_at_the_source_moves_every_reference_down_the_chain(chain):
    data = chain.data()
    chain.rename()
    # the table itself: steps before the rename keep the old name, steps after it get the new one
    assert chain.params(chain.shipments, chain.upper) == {"cols": ["carrier"], "fn": "upper"}
    assert chain.params(chain.shipments, chain.named) == {"where": {"col": "carrier", "op": "not_blank"}}
    assert chain.params(chain.shipments, chain.sort) == {"by": [{"col": NEW}, {"col": "id"}]}
    assert chain.params(chain.shipments, chain.once) == {"keys": ["id", NEW]}
    # the join: its own settings and its steps
    assert chain.params(chain.joined) == {"how": "left", "on": [{"left": NEW, "right": "name"}], "match": "exact", "take": ["mode", "note"], "one": "all", "prefix": None}
    assert chain.params(chain.joined, chain.fill) == {"col": "mode", "mode": "value", "value": "Unknown"}
    assert chain.params(chain.joined, chain.real) == {"where": {"all": [{"col": NEW, "op": "!=", "value": "GHOST"}, {"col": "units", "op": ">", "value": 0}]}}
    # the summary built from the join: dimensions, the condition of a count, its steps up to its own rename
    assert chain.params(chain.summary) == {
        "by": [{"col": NEW}, {"col": "ship_date", "grain": "week"}],
        "aggs": [{"name": "Total units", "agg": "sum", "col": "units"}, {"name": "Named", "agg": "count", "where": {"col": NEW, "op": "not_blank"}}],
        "each": None, "each_of": "numbers", "each_cols": None, "subtotals": False, "gaps": False,
    }
    assert chain.params(chain.summary, chain.order) == {"by": [{"col": NEW, "dir": "desc"}]}
    assert chain.params(chain.summary, chain.hauler) == {"map": {NEW: "Hauler"}}
    assert chain.params(chain.summary, chain.last) == {"where": {"col": "Hauler", "op": "not_blank"}}  # named after that rename: untouched
    # everything still builds, and only names changed
    assert chain.healthy() and chain.data() == data
    assert chain.names(chain.shipments) == ["id", NEW, "units", "ship_date", "note"]
    assert chain.names(chain.joined) == ["id", NEW, "units", "ship_date", "note", "mode", "note (carriers)"]
    assert chain.names(chain.summary) == ["Hauler", "ship_date_week", "Total units", "Named"]


def test_it_is_one_change_and_undo_restores_every_reference(chain):
    before, data = chain.case.recipe["nodes"], chain.data()
    log = len(chain.case.log())
    chain.rename()
    assert len(chain.case.log()) == log + 1 and chain.case.history_info()["undo_label"] == "shipments: Rename carrier to Carrier Name"
    after = chain.case.recipe["nodes"]
    assert chain.case.undo() == "shipments: Rename carrier to Carrier Name"
    assert chain.case.recipe["nodes"] == before and chain.healthy() and chain.data() == data
    assert chain.case.redo() == "shipments: Rename carrier to Carrier Name"
    assert chain.case.recipe["nodes"] == after and chain.healthy() and chain.data() == data


def test_through_the_api_the_answer_already_carries_the_moved_references(client):
    cid = client.post("/api/cases", json={"name": "Renames"}).json()["case"]["id"]
    chain = Chain(cases.get(cid))
    before = client.get(f"/api/cases/{cid}/state?wait=1").json()
    body = {"op": "rename", "params": {"map": {"carrier": NEW}}, "at": 3}
    after = client.post(f"/api/cases/{cid}/nodes/{chain.shipments}/steps", json=body).json()
    assert after["recipe"]["nodes"][chain.joined]["params"]["on"] == [{"left": NEW, "right": "name"}]
    assert after["recipe"]["nodes"][chain.summary]["params"]["by"][0] == {"col": NEW}
    assert after["history"]["undo_label"] == "shipments: Rename carrier to Carrier Name"
    settled = client.get(f"/api/cases/{cid}/state?wait=1").json()
    assert {found["status"] for found in settled["nodes"].values()} == {"ok"}
    undone = client.post(f"/api/cases/{cid}/undo").json()
    assert undone["recipe"]["nodes"] == before["recipe"]["nodes"] and undone["label"] == "shipments: Rename carrier to Carrier Name"


def test_removing_switching_and_changing_the_rename_move_the_references_each_time(chain):
    data, start = chain.data(), chain.case.recipe["nodes"]
    sid = chain.rename()
    renamed = chain.case.recipe["nodes"]

    steps.update_step(chain.case, chain.shipments, sid, enabled=False)  # switched off: back to the old name
    assert chain.params(chain.shipments, chain.sort) == {"by": [{"col": "carrier"}, {"col": "id"}]}
    assert chain.params(chain.joined)["on"] == [{"left": "carrier", "right": "name"}]
    assert chain.params(chain.summary, chain.hauler) == {"map": {"carrier": "Hauler"}}
    assert chain.healthy() and chain.data() == data

    steps.update_step(chain.case, chain.shipments, sid, enabled=True)  # and on again
    assert chain.case.recipe["nodes"] == renamed and chain.healthy()

    steps.update_step(chain.case, chain.shipments, sid, params={"map": {"carrier": "Hauled by"}})  # another name
    assert chain.params(chain.shipments, chain.once) == {"keys": ["id", "Hauled by"]}
    assert chain.params(chain.joined, chain.real)["where"]["all"][0]["col"] == "Hauled by"
    assert chain.params(chain.summary)["aggs"][1]["where"]["col"] == "Hauled by"
    assert chain.healthy() and chain.data() == data

    steps.update_step(chain.case, chain.shipments, sid, params={"map": {"units": "Qty"}})  # another column altogether
    assert chain.params(chain.shipments, chain.sort) == {"by": [{"col": "carrier"}, {"col": "id"}]}
    assert chain.params(chain.joined, chain.real)["where"]["all"] == [{"col": "carrier", "op": "!=", "value": "GHOST"}, {"col": "Qty", "op": ">", "value": 0}]
    assert chain.params(chain.summary)["aggs"][0] == {"name": "Total units", "agg": "sum", "col": "Qty"}
    assert chain.params(chain.summary)["by"][0] == {"col": "carrier"}
    assert chain.healthy() and chain.data() == data

    steps.delete_step(chain.case, chain.shipments, sid)  # removed: where it started ...
    assert chain.params(chain.shipments, chain.once) == {"keys": ["id", "carrier"]}  # ... but for "Carrier", now spelled as the column is
    steps.update_step(chain.case, chain.shipments, chain.once, params={"keys": ["id", "Carrier"]})
    assert chain.case.recipe["nodes"] == start and chain.healthy() and chain.data() == data


def test_a_rename_of_several_columns_at_once(chain):
    data = chain.data()
    steps.add_step(chain.case, chain.shipments, "rename", {"map": {"carrier": NEW, "units": "Qty", "id": "Shipment"}}, at=3)
    assert chain.params(chain.shipments, chain.sort) == {"by": [{"col": NEW}, {"col": "Shipment"}]}
    assert chain.params(chain.shipments, chain.once) == {"keys": ["Shipment", NEW]}
    assert chain.params(chain.summary)["aggs"][0]["col"] == "Qty"
    assert chain.healthy() and chain.data() == data


def test_swapping_two_names_in_one_step(case):
    nid = add_table(case, "t", ["a", "b"], [["1", "x"], ["2", "y"]])
    order = add_step(case, nid, "sort", by=[{"col": "a", "dir": "desc"}])
    keep = add_step(case, nid, "keep_columns", cols=["b", "a"])
    steps.add_step(case, nid, "rename", {"map": {"a": "b", "b": "a"}}, at=0)
    node = case.recipe["nodes"][nid]
    assert steps.get_step(node, order)["params"] == {"by": [{"col": "b", "dir": "desc"}]}
    assert steps.get_step(node, keep)["params"] == {"cols": ["a", "b"]}
    assert table(case, nid) == [("2", "y"), ("1", "x")] and [c["name"] for c in status(case, nid)["columns"]] == ["b", "a"]


# ---------------------------------------------------------------- how far a name travels


def test_a_later_rename_of_the_same_column_ends_the_journey(chain):
    """shipments renames carrier again further down: what is built from it never saw the first name."""
    final = add_step(chain.case, chain.shipments, "rename", map={"carrier": "hauler"})
    joined_before = chain.params(chain.joined)
    assert joined_before["on"] == [{"left": "hauler", "right": "name"}]  # followed when that rename was added
    downstream = {nid: chain.case.recipe["nodes"][nid] for nid in (chain.joined, chain.summary)}
    chain.rename()
    assert chain.params(chain.shipments, final) == {"map": {NEW: "hauler"}}
    assert chain.params(chain.shipments, chain.sort)["by"][0] == {"col": NEW}
    assert {nid: chain.case.recipe["nodes"][nid] for nid in (chain.joined, chain.summary)} == downstream
    assert chain.healthy()


def test_a_column_removed_further_down_stops_being_followed(case):
    nid = add_table(case, "t", ["a", "b"], [["1", "x"]])
    add_step(case, nid, "formula", name="copy", expr="a")
    drop = add_step(case, nid, "drop_columns", cols=["a"])
    again = add_step(case, nid, "formula", name="a", expr="copy || '!'")  # a new column that happens to be called a
    after = add_step(case, nid, "sort", by=[{"col": "a"}])
    child = nodes.add_node(case, "group", [nid], {"by": [{"col": "a"}], "aggs": [{"name": "n", "agg": "count"}]})
    steps.add_step(case, nid, "rename", {"map": {"a": "first"}}, at=1)
    node = case.recipe["nodes"][nid]
    assert steps.get_step(node, drop)["params"] == {"cols": ["first"]}
    assert steps.get_step(node, again)["params"]["name"] == "a" and steps.get_step(node, after)["params"] == {"by": [{"col": "a"}]}
    assert case.recipe["nodes"][child]["params"]["by"] == [{"col": "a"}]
    assert all(found["status"] == "ok" for found in engine.statuses(case).values())
    assert table(case, child) == [("1!", 1)]


def test_a_step_that_writes_over_the_renamed_column_keeps_writing_over_it(case):
    nid = add_table(case, "t", ["name", "n"], [["kestrel", "1"]])
    over = add_step(case, nid, "formula", name="name", expr="'x'")  # replaces the column where it stands
    merged = add_step(case, nid, "merge_columns", cols=["name", "n"], sep="-", name="n")
    steps.add_step(case, nid, "rename", {"map": {"name": "Carrier", "n": "Count"}}, at=0)
    node = case.recipe["nodes"][nid]
    assert steps.get_step(node, over)["params"] == {"name": "Carrier", "expr": "'x'"}
    assert steps.get_step(node, merged)["params"] == {"cols": ["Carrier", "Count"], "sep": "-", "name": "Count"}
    assert [c["name"] for c in status(case, nid)["columns"]] == ["Carrier", "Count"] and table(case, nid) == [("x", "x-1")]


def test_steps_that_are_switched_off_follow_too(chain):
    steps.update_step(chain.case, chain.shipments, chain.sort, enabled=False)
    steps.update_step(chain.case, chain.joined, chain.real, enabled=False)
    chain.rename()
    assert chain.params(chain.shipments, chain.sort)["by"][0] == {"col": NEW}
    assert chain.params(chain.joined, chain.real)["where"]["all"][0]["col"] == NEW
    steps.update_step(chain.case, chain.shipments, chain.sort, enabled=True)  # they work when switched back on
    steps.update_step(chain.case, chain.joined, chain.real, enabled=True)
    assert chain.healthy()


def test_hand_edits_follow_the_column(case):
    nid = add_table(case, "t", ["id", "carrier"], [["1", "Kestrl"], ["2", "Summit"]])
    edited = steps.apply_edits(case, nid, [{"rid": "2", "col": "carrier", "value": "Kestrel"}])["step_id"]
    steps.add_step(case, nid, "rename", {"map": {"carrier": NEW}}, at=0)
    assert steps.get_step(case.recipe["nodes"][nid], edited)["params"] == {"edits": [{"rid": "2", "col": NEW, "value": "Kestrel"}]}
    assert column(case, nid, NEW) == ["Kestrel", "Summit"] and engine.effects(case, nid)[edited]["not_applied"] == 0


def test_types_follow_the_column(case):
    nid = add_table(case, "t", ["id", "qty"], [["1", "5"]], types={"qty": "int"})
    types = case.recipe["nodes"][nid]["steps"][0]["id"]
    steps.add_step(case, nid, "rename", {"map": {"qty": "Units"}}, at=0)
    assert steps.get_step(case.recipe["nodes"][nid], types)["params"] == {"columns": {"Units": "int"}}
    assert table(case, nid) == [("1", 5)]


@pytest.mark.parametrize("old, new", [('we"ird', "it's"), ("select", "from"), ("Ünï côdé ✓", 'say "hi"'), ("two words", "three  words now"), ("%_", "back\\slash")])
def test_awkward_names_follow_like_any_other(case, old, new):
    left = add_table(case, "left side", ["id", old], [["1", "k"], ["2", "z"]])
    order = add_step(case, left, "sort", by=[{"col": old, "dir": "desc"}])
    right = add_table(case, "right side", ["key", "value"], [["k", "found"]])
    joined = nodes.add_node(case, "join", [left, right], {"on": [{"left": old, "right": "key"}]})
    kept = add_step(case, joined, "filter", where={"col": old, "op": "=", "value": "k"})
    steps.add_step(case, left, "rename", {"map": {old: new}}, at=0)
    stored = " ".join(new.split())  # names are stored with their white space tidied
    assert steps.get_step(case.recipe["nodes"][left], order)["params"] == {"by": [{"col": stored, "dir": "desc"}]}
    assert case.recipe["nodes"][joined]["params"]["on"] == [{"left": stored, "right": "key"}]
    assert steps.get_step(case.recipe["nodes"][joined], kept)["params"] == {"where": {"col": stored, "op": "=", "value": "k"}}
    assert table(case, joined) == [("1", "k", "found")]


# ---------------------------------------------------------------- kinds of table


def test_a_name_freed_on_the_left_moves_the_suffix_of_the_right_column(chain):
    """joined has note (from shipments) and "note (carriers)". Renaming the left one frees the name."""
    both = add_step(chain.case, chain.joined, "keep_columns", cols=["id", "note", "note (carriers)"])
    steps.add_step(chain.case, chain.shipments, "rename", {"map": {"note": "remark"}})
    assert chain.params(chain.joined, both) == {"cols": ["id", "remark", "note"]}
    assert chain.names(chain.joined) == ["id", "remark", "note"] and status(chain.case, chain.joined)["status"] == "ok"
    assert table(chain.case, chain.joined)[0] == ("S1", "fragile", "k")


def test_a_rename_on_the_right_side_of_a_join(chain):
    data = chain.data()
    steps.add_step(chain.case, chain.carriers, "rename", {"map": {"name": "Carrier", "mode": "Service", "note": "Remark"}})
    assert chain.params(chain.joined) == {"how": "left", "on": [{"left": "carrier", "right": "Carrier"}], "match": "exact", "take": ["Service", "Remark"], "one": "all", "prefix": None}
    assert chain.params(chain.joined, chain.fill) == {"col": "Service", "mode": "value", "value": "Unknown"}
    assert chain.names(chain.joined) == ["id", "carrier", "units", "ship_date", "note", "Service", "Remark"]
    assert chain.healthy() and chain.data()[chain.summary] == data[chain.summary]


def test_a_table_joined_with_itself(case):
    nid = add_table(case, "people", ["id", "boss", "name"], [["1", None, "Ada"], ["2", "1", "Bo"]])
    joined = nodes.add_node(case, "join", [nid, nid], {"on": [{"left": "boss", "right": "id"}], "take": ["name"]})
    last = add_step(case, joined, "sort", by=[{"col": "name (people)"}, {"col": "name"}])
    steps.add_step(case, nid, "rename", {"map": {"name": "who", "id": "no"}})
    assert case.recipe["nodes"][joined]["params"] == {"how": "left", "on": [{"left": "boss", "right": "no"}], "match": "exact", "take": ["who"], "one": "all", "prefix": None}
    assert steps.get_step(case.recipe["nodes"][joined], last)["params"] == {"by": [{"col": "who (people)"}, {"col": "who"}]}
    assert table(case, joined) == [("2", "1", "Bo", "Ada"), ("1", None, "Ada", None)]


def test_a_cross_table_keeps_its_value_columns_and_moves_the_rest(case):
    nid = add_table(case, "t", ["region", "carrier", "units"], [["East", "Kestrel", "5"], ["East", "Summit", "7"], ["West", "Kestrel", "1"]], types={"units": "int"})
    pivot = nodes.add_node(case, "pivot", [nid], {"rows": [{"col": "region"}], "columns": {"col": "carrier"}, "value": {"agg": "sum", "col": "units"}})
    order = add_step(case, pivot, "sort", by=[{"col": "Kestrel", "dir": "desc"}, {"col": "region"}])
    steps.add_step(case, nid, "rename", {"map": {"region": "Area", "carrier": "Hauler", "units": "Qty"}})
    assert case.recipe["nodes"][pivot]["params"] == {
        "rows": [{"col": "Area"}], "columns": {"col": "Hauler"}, "value": {"agg": "sum", "col": "Qty"},
        "more": [], "only": None, "show": "value", "total_row": False, "total_col": False,
    }  # fmt: skip
    assert steps.get_step(case.recipe["nodes"][pivot], order)["params"] == {"by": [{"col": "Kestrel", "dir": "desc"}, {"col": "Area"}]}
    assert [c["name"] for c in status(case, pivot)["columns"]] == ["Area", "Kestrel", "Summit"] and table(case, pivot) == [("East", 5, 7), ("West", 1, 0)]


def test_columns_turned_into_rows_follow(case):
    nid = add_table(case, "t", ["sku", "jan", "feb"], [["A", "1", "2"]], types={"jan": "int", "feb": "int"})
    long = nodes.add_node(case, "unpivot", [nid], {"columns": ["jan", "feb"], "names_to": "month", "values_to": "units"})
    kept = add_step(case, long, "filter", where={"col": "sku", "op": "=", "value": "A"})
    steps.add_step(case, nid, "rename", {"map": {"sku": "Item", "jan": "January"}})
    assert case.recipe["nodes"][long]["params"] == {"columns": ["January", "feb"], "names_to": "month", "values_to": "units"}
    assert steps.get_step(case.recipe["nodes"][long], kept)["params"] == {"where": {"col": "Item", "op": "=", "value": "A"}}
    assert table(case, long) == [("A", "January", 1), ("A", "feb", 2)]


def test_stacked_tables_are_left_alone_when_a_rename_changes_how_they_line_up(case):
    jan = add_table(case, "jan", ["sku", "units"], [["A", "1"]])
    feb = add_table(case, "feb", ["sku", "units"], [["B", "2"]])
    stacked = nodes.add_node(case, "append", [jan, feb], {"by": "name"})
    order = add_step(case, stacked, "sort", by=[{"col": "units"}])
    steps.add_step(case, jan, "rename", {"map": {"units": "qty"}})  # the two tables no longer share the column
    assert steps.get_step(case.recipe["nodes"][stacked], order)["params"] == {"by": [{"col": "units"}]}
    assert [c["name"] for c in status(case, stacked)["columns"]] == ["sku", "qty", "units", "source_table"]
    assert status(case, stacked)["status"] == "ok"


def test_stacked_by_position_the_name_of_the_first_table_travels_on(case):
    jan = add_table(case, "jan", ["sku", "units"], [["A", "1"]])
    feb = add_table(case, "feb", ["item", "qty"], [["B", "2"]])
    stacked = nodes.add_node(case, "append", [jan, feb], {"by": "position"})
    order = add_step(case, stacked, "sort", by=[{"col": "units"}])
    steps.add_step(case, jan, "rename", {"map": {"units": "Qty"}})
    assert steps.get_step(case.recipe["nodes"][stacked], order)["params"] == {"by": [{"col": "Qty"}]}
    steps.add_step(case, feb, "rename", {"map": {"qty": "pieces"}})  # not the table that names the columns
    assert steps.get_step(case.recipe["nodes"][stacked], order)["params"] == {"by": [{"col": "Qty"}]}
    assert table(case, stacked, "sku", "Qty") == [("A", "1"), ("B", "2")]


def test_a_grouped_date_keeps_its_grain_in_the_new_name(chain):
    week = add_step(chain.case, chain.summary, "sort", by=[{"col": "ship_date_week"}])
    steps.add_step(chain.case, chain.shipments, "rename", {"map": {"ship_date": "Shipped"}})
    assert chain.params(chain.summary)["by"][1] == {"col": "Shipped", "grain": "week"}
    assert chain.params(chain.summary, week) == {"by": [{"col": "Shipped_week"}]}
    assert chain.names(chain.summary) == ["Hauler", "Shipped_week", "Total units", "Named"] and chain.healthy()


def test_a_name_reaches_a_table_along_two_paths(case):
    base = add_table(case, "base", ["k", "v"], [["a", "1"], ["b", "2"]], types={"v": "int"})
    totals = nodes.add_node(case, "group", [base], {"by": [{"col": "k"}], "aggs": [{"name": "total", "agg": "sum", "col": "v"}]}, name="totals")
    counts = nodes.add_node(case, "group", [base], {"by": [{"col": "k"}], "aggs": [{"name": "rows", "agg": "count"}]}, name="counts")
    both = nodes.add_node(case, "join", [totals, counts], {"on": [{"left": "k", "right": "k"}]}, name="both")
    order = add_step(case, both, "sort", by=[{"col": "k"}])
    steps.add_step(case, base, "rename", {"map": {"k": "Key"}})
    assert case.recipe["nodes"][totals]["params"]["by"] == case.recipe["nodes"][counts]["params"]["by"] == [{"col": "Key"}]
    assert case.recipe["nodes"][both]["params"]["on"] == [{"left": "Key", "right": "Key"}]
    assert steps.get_step(case.recipe["nodes"][both], order)["params"] == {"by": [{"col": "Key"}]}
    assert table(case, both) == [("a", 1, 1), ("b", 2, 1)]


def test_a_rename_in_a_table_built_from_others_travels_on(chain):
    child = nodes.add_node(chain.case, "group", [chain.summary], {"by": [{"col": "Hauler"}], "aggs": [{"name": "weeks", "agg": "count"}]}, name="weeks")
    steps.update_step(chain.case, chain.summary, chain.hauler, params={"map": {"carrier": "Moved by"}})
    assert chain.params(chain.summary, chain.last) == {"where": {"col": "Moved by", "op": "not_blank"}}
    assert chain.params(child)["by"] == [{"col": "Moved by"}] and chain.healthy()


def test_a_rename_that_only_changes_capitals(chain):
    data = chain.data()
    steps.add_step(chain.case, chain.shipments, "rename", {"map": {"CARRIER": "Carrier"}}, at=3)  # named in another spelling, too
    assert chain.params(chain.shipments, chain.sort) == {"by": [{"col": "Carrier"}, {"col": "id"}]}
    assert chain.params(chain.joined)["on"] == [{"left": "Carrier", "right": "name"}]
    assert chain.names(chain.joined)[1] == "Carrier" and chain.healthy() and chain.data() == data


def test_a_step_auger_does_not_know_is_left_alone_and_does_not_stop_the_rest(case):
    nid = add_table(case, "t", ["a", "b"], [["1", "x"]])

    def from_a_newer_version(recipe: dict) -> None:
        recipe["nodes"][nid]["steps"] += [
            {"id": "s90", "op": "teleport", "params": {"col": "a"}, "auto": False, "enabled": True},
            {"id": "s91", "op": "sort", "params": {"by": [{"col": "a"}]}, "auto": False, "enabled": True},
        ]

    case.commit("an odd recipe", from_a_newer_version)
    steps.add_step(case, nid, "rename", {"map": {"a": "first"}}, at=0)
    found = {step["id"]: step["params"] for step in case.recipe["nodes"][nid]["steps"]}
    assert found["s90"] == {"col": "a"} and found["s91"] == {"by": [{"col": "first"}]}
    assert status(case, nid)["error"]["step_id"] == "s90"


# ---------------------------------------------------------------- the columns of a file table


def test_other_names_for_the_columns_of_a_file_table_follow_through(chain):
    data = chain.data()
    params = chain.params(chain.shipments)
    nodes.update_node(chain.case, chain.shipments, {"params": {**params, "columns": ["Shipment", NEW, "units", "ship_date", "note"]}})
    assert chain.params(chain.shipments, chain.upper) == {"cols": [NEW], "fn": "upper"}  # every step: the name changed at the source
    assert chain.params(chain.shipments, chain.named) == {"where": {"col": NEW, "op": "not_blank"}}
    assert chain.params(chain.shipments, chain.once) == {"keys": ["Shipment", NEW]}
    assert chain.params(chain.joined)["on"] == [{"left": NEW, "right": "name"}]
    assert chain.params(chain.summary)["by"][0] == {"col": NEW}
    assert chain.healthy() and chain.data() == data
    assert chain.case.undo() == "Changed table shipments"
    assert chain.params(chain.shipments, chain.upper) == {"cols": ["carrier"], "fn": "upper"} and chain.healthy()


def test_a_column_left_out_and_others_renamed_in_one_change(chain):
    params = chain.params(chain.shipments)
    nodes.update_node(chain.case, chain.shipments, {"params": {**params, "columns": ["id", NEW, "units", "ship_date", None]}})
    assert chain.params(chain.shipments, chain.sort) == {"by": [{"col": NEW}, {"col": "id"}]}
    assert chain.params(chain.joined)["on"] == [{"left": NEW, "right": "name"}]
    assert chain.names(chain.joined) == ["id", NEW, "units", "ship_date", "mode", "note"] and chain.healthy()


def test_a_layout_change_that_keeps_the_names_touches_nothing_else(chain):
    before = {nid: chain.case.recipe["nodes"][nid] for nid in (chain.joined, chain.summary)}
    nodes.update_node(chain.case, chain.shipments, {"params": {**chain.params(chain.shipments), "last_row": 4}})
    assert {nid: chain.case.recipe["nodes"][nid] for nid in (chain.joined, chain.summary)} == before


def test_another_file_or_sheet_holds_other_columns_not_renamed_ones(chain):
    """Reading a table from elsewhere is not a rename: nothing may be pointed at whatever column
    happens to stand in the same place."""
    other = ingest.load_rows(chain.case, "returns.csv", [["rma", "reason", "qty", "day", "memo"], ["R1", "damaged", "2", "2026-03-09", "x"]])
    before = {nid: chain.case.recipe["nodes"][nid] for nid in (chain.joined, chain.summary)}
    params = {**chain.params(chain.shipments), "file_id": other, "columns": None}
    nodes.update_node(chain.case, chain.shipments, {"params": params})
    assert chain.params(chain.shipments)["columns"] == ["rma", "reason", "qty", "day", "memo"]
    assert chain.params(chain.shipments, chain.sort) == {"by": [{"col": "carrier"}, {"col": "id"}]}  # left as written
    assert {nid: chain.case.recipe["nodes"][nid] for nid in (chain.joined, chain.summary)} == before
    assert status(chain.case, chain.shipments)["status"] == "error"  # and says which step no longer fits


# ---------------------------------------------------------------- SQL typed by the user


def test_a_formula_is_left_alone_and_says_what_the_column_is_called_now(chain):
    shout = add_step(chain.case, chain.shipments, "formula", name="shout", expr="upper(carrier) || '!'")
    tail = add_step(chain.case, chain.shipments, "sort", by=[{"col": "carrier", "dir": "desc"}])
    chain.rename()
    assert chain.params(chain.shipments, shout) == {"name": "shout", "expr": "upper(carrier) || '!'"}  # not rewritten
    found = status(chain.case, chain.shipments)
    assert found["status"] == "error" and found["error"] == {"message": BROKEN, "step_id": shout}
    assert found["skipped_steps"] == [tail]
    # everything after it was moved all the same, so fixing the formula is all it takes
    assert chain.params(chain.shipments, tail) == {"by": [{"col": NEW, "dir": "desc"}]}
    assert chain.params(chain.joined)["on"] == [{"left": NEW, "right": "name"}]
    steps.update_step(chain.case, chain.shipments, shout, params={"name": "shout", "expr": f'upper("{NEW}") || \'!\''})
    assert chain.healthy() and column(chain.case, chain.shipments, "shout")[0] == "SUMMIT!"


def test_the_error_is_the_same_wherever_sql_is_typed(chain):
    case = chain.case
    update = add_step(case, chain.joined, "update", set=[{"col": "mode", "expr": "carrier || ' ' || mode"}])
    query = nodes.add_node(case, "sql", [], {"sql": "select carrier, count(*) as n from joined group by 1"}, name="by carrier")
    counted = nodes.add_node(case, "group", [chain.shipments], {"by": [], "aggs": [{"name": "k", "agg": "count", "where": {"sql": "Carrier like 'K%'"}}]}, name="counted")
    picky = add_table(case, "picky", ["carrier"], [["a"]])
    where = add_step(case, picky, "filter", where={"any": [{"sql": "length(carrier) = 1"}, {"col": "carrier", "op": "is_blank"}]})
    chain.rename()
    steps.add_step(case, picky, "rename", {"map": {"carrier": NEW}}, at=0)
    assert status(case, chain.joined)["error"] == {"message": BROKEN, "step_id": update}
    assert status(case, query)["error"] == {"message": BROKEN, "step_id": None}
    assert status(case, counted)["error"] == {"message": BROKEN.replace('"carrier"', '"Carrier"'), "step_id": None}
    assert status(case, picky)["error"] == {"message": BROKEN, "step_id": where}
    assert steps.get_step(case.recipe["nodes"][picky], where)["params"] == {"where": {"any": [{"sql": "length(carrier) = 1"}, {"col": NEW, "op": "is_blank"}]}}
    assert case.recipe["nodes"][query]["params"] == {"sql": "select carrier, count(*) as n from joined group by 1"}


def test_removing_the_rename_breaks_sql_written_for_the_new_name_and_says_so(chain):
    sid = chain.rename()
    shout = add_step(chain.case, chain.shipments, "formula", name="shout", expr=f'upper("{NEW}")')
    assert chain.healthy()
    steps.delete_step(chain.case, chain.shipments, sid)
    found = status(chain.case, chain.shipments)["error"]
    assert found == {"message": 'There is no column called "Carrier Name" any more: it was renamed to "carrier". Use that instead.', "step_id": shout}
    chain.case.undo()
    assert chain.healthy()


def test_the_note_keeps_up_when_the_column_is_renamed_again(chain):
    shout = add_step(chain.case, chain.shipments, "formula", name="shout", expr="upper(carrier)")
    sid = chain.rename()
    steps.update_step(chain.case, chain.shipments, sid, params={"map": {"carrier": "Hauled by"}})
    message = status(chain.case, chain.shipments)["error"]["message"]
    assert message == 'There is no column called "carrier" any more: it was renamed to "Hauled by". Use that instead.'
    steps.delete_step(chain.case, chain.shipments, sid)  # back to the name the formula uses: no error, no note left
    assert chain.healthy() and "renamed" not in steps.get_step(chain.case.recipe["nodes"][chain.shipments], shout)


def test_sql_that_does_not_mention_the_column_gets_no_note_and_keeps_working(chain):
    double = add_step(chain.case, chain.shipments, "formula", name="double", expr="units * 2")
    chain.rename()
    assert "renamed" not in steps.get_step(chain.case.recipe["nodes"][chain.shipments], double) and chain.healthy()


def test_a_note_never_changes_what_is_built(chain):
    add_step(chain.case, chain.shipments, "formula", name="shout", expr="upper(carrier)")
    before = engine.hashes(chain.case)[chain.shipments]

    def add_note(recipe: dict) -> None:
        recipe["nodes"][chain.shipments]["steps"][-1]["renamed"] = {"x": "y"}
        recipe["nodes"][chain.shipments]["renamed"] = {"x": "y"}

    chain.case.commit("a note", add_note)
    assert engine.hashes(chain.case)[chain.shipments] == before


def test_the_advice_is_only_given_while_the_new_name_is_there(chain):
    shout = add_step(chain.case, chain.shipments, "formula", name="shout", expr="upper(carrier)")
    chain.rename()
    steps.add_step(chain.case, chain.shipments, "drop_columns", {"cols": [NEW]}, at=6)  # the renamed column is removed just before the formula
    found = status(chain.case, chain.shipments)["error"]
    assert found["step_id"] == shout and "renamed" not in found["message"] and 'no column called "carrier"' in found["message"]


def test_a_query_that_still_reads_passes_the_new_names_on(chain):
    case = chain.case
    query = nodes.add_node(case, "sql", [], {"sql": "select * from shipments where units > 1"}, name="big ones")
    after = add_step(case, query, "sort", by=[{"col": "carrier"}])
    child = nodes.add_node(case, "group", [query], {"by": [{"col": "carrier"}], "aggs": [{"name": "n", "agg": "count"}]})
    chain.rename()
    assert steps.get_step(case.recipe["nodes"][query], after)["params"] == {"by": [{"col": NEW}]}
    assert case.recipe["nodes"][child]["params"]["by"] == [{"col": NEW}]
    assert status(case, query)["status"] == "ok" and status(case, child)["status"] == "ok"


# ---------------------------------------------------------------- what does not trigger it, and what cannot be followed


def test_other_steps_do_not_move_names(chain):
    before = chain.case.recipe["nodes"]
    add_step(chain.case, chain.shipments, "formula", name="Carrier Name", expr="carrier")  # a new column, not a rename
    for nid in (chain.joined, chain.summary):
        assert chain.case.recipe["nodes"][nid] == before[nid]


def test_broken_and_blocked_tables_do_not_stop_the_rename(chain):
    case = chain.case
    add_step(case, chain.joined, "formula", name="bad", expr="units * 2")
    steps.update_step(case, chain.shipments, case.recipe["nodes"][chain.shipments]["steps"][0]["id"], enabled=False)  # units is text now
    assert status(case, chain.joined)["status"] == "error"
    orphan = nodes.add_node(case, "group", [chain.carriers], {"by": [{"col": "mode"}], "aggs": [{"name": "n", "agg": "count"}]})
    case.query("DROP TABLE x.raw_f2_0")  # the data of carriers is gone
    add_step(case, chain.carriers, "sort", by=[{"col": "name"}])
    assert status(case, orphan)["status"] == "blocked"
    sid = chain.rename()  # nothing raises
    assert chain.params(chain.shipments, chain.sort)["by"][0] == {"col": NEW}
    steps.add_step(case, chain.carriers, "rename", {"map": {"mode": "Service"}})  # the table itself cannot be read: saved as asked
    assert steps.get_step(case.recipe["nodes"][chain.shipments], sid)["params"] == {"map": {"carrier": NEW}}


def test_a_long_chain_of_steps_follows_quickly(case):
    nid = add_table(case, "t", ["a", "b"], [[str(n), "x"] for n in range(50)], types={"a": "int"})
    for n in range(30):
        add_step(case, nid, "filter", where={"col": "a", "op": ">=", "value": n % 3})
    child = nodes.add_node(case, "group", [nid], {"by": [{"col": "a"}], "aggs": [{"name": "n", "agg": "count"}]})
    started = time.monotonic()
    steps.add_step(case, nid, "rename", {"map": {"a": "amount"}}, at=1)
    assert time.monotonic() - started < 3.0
    wheres = [step["params"]["where"]["col"] for step in case.recipe["nodes"][nid]["steps"] if step["op"] == "filter"]
    assert wheres == ["amount"] * 30 and case.recipe["nodes"][child]["params"]["by"] == [{"col": "amount"}]
    assert status(case, child)["status"] == "ok"


# ---------------------------------------------------------------- any recipe, any rename: nothing breaks, no data moves


def _some_step(rng, case, nid) -> tuple[str, dict]:
    """A random step without SQL typed by hand, written for the columns the table has now."""
    have = engine.columns(case, nid)

    def name(family: str | None = None) -> str:
        return rng.choice([c["name"] for c in have if family in (None, c["family"])] or [have[0]["name"]])

    return rng.choice([
        ("filter", {"where": {"any": [{"col": name(), "op": "not_blank"}, {"not": {"col": name(), "op": "is_blank"}}]}}),
        ("sort", {"by": [{"col": name(), "dir": rng.choice(["asc", "desc"])}, {"col": name()}]}),
        ("dedupe", {"keys": [name(), name()], "keep": "last"}),
        ("keep_columns", {"cols": [c["name"] for c in have if rng.random() < 0.85] or [have[0]["name"]]}),
        ("reorder_columns", {"order": [name()]}),
        ("fill", {"col": name(), "mode": rng.choice(["down", "up"])}),
        ("map_values", {"col": name("text"), "map": {"": None}}),
        ("text", {"cols": [name("text")], "fn": "upper"}),
        ("merge_columns", {"cols": [name(), name()], "sep": "-", "name": rng.choice([name(), f"m{rng.randrange(99)}"])}),
        ("set_types", {"columns": {name(): "text"}}),
        ("drop_columns", {"cols": [name()]}),
        ("split", {"col": name("text"), "by": "e", "into": [f"p{rng.randrange(99)}", f"q{rng.randrange(99)}"]}),
    ])  # fmt: skip


def _some_table(rng, case, made: list[str]) -> str:
    """A random table built from the ones made so far (no stacking: that lines columns up by name)."""
    source, other = rng.choice(made), rng.choice(made)
    have, theirs = [c["name"] for c in engine.columns(case, source)], [c["name"] for c in engine.columns(case, other)]
    counted = {"name": "d", "agg": "count_distinct", "col": rng.choice(have), "where": {"col": rng.choice(have), "op": "not_blank"}}
    kind, inputs, params = rng.choice([
        ("join", [source, other], {"on": [{"left": rng.choice(have), "right": rng.choice(theirs)}], "how": rng.choice(nodes.JOIN_HOW), "take": rng.choice([None, [rng.choice(theirs)]])}),
        ("group", [source], {"by": [{"col": rng.choice(have)}], "aggs": [{"name": "n", "agg": "count"}, counted]}),
        ("pivot", [source], {"rows": [{"col": rng.choice(have)}], "columns": {"col": rng.choice(have)}, "value": {"agg": "count"}}),
        ("sql", [], {"sql": f'select * from "{case.recipe["nodes"][source]["name"]}"'}),
    ])  # fmt: skip
    return nodes.add_node(case, kind, inputs, params)


def _attempt(change) -> None:
    """Run a change; one that is refused (it does not fit the table) simply does not happen."""
    try:
        change()
    except UserError:
        pass


@pytest.mark.parametrize("seed", range(24))
def test_whatever_the_recipe_a_rename_breaks_nothing_and_moves_no_data(case, seed):
    rng = random.Random(seed)
    rows = [[str(n), ["Kestrel", "Summit", "Ghost", None][n % 4], str(n % 7), f"2026-03-{1 + n % 27:02d}", ["x", "y", None][n % 3]] for n in range(30)]
    made = [
        add_table(case, "a", ["id", "carrier", "units", "day", "flag"], rows, types={"units": "int", "day": "date"}),
        add_table(case, "b", ["key", "mode", "flag"], [["Kestrel", "LTL", "k"], ["Summit", "Air", "s"]]),
    ]
    for _ in range(rng.randrange(2, 6)):
        nid = rng.choice(made)
        for _ in range(rng.randrange(3)):
            _attempt(lambda: steps.add_step(case, nid, *_some_step(rng, case, nid)))
        _attempt(lambda: made.append(_some_table(rng, case, made)))

    def picture() -> dict:
        found = engine.statuses(case)
        return {nid: sorted(map(repr, table(case, nid))) for nid in made if found[nid]["status"] == "ok"}

    before = picture()
    for _ in range(rng.randrange(1, 5)):  # rename steps: added somewhere, then perhaps switched, changed or removed
        nid = rng.choice(made)
        node = case.recipe["nodes"][nid]
        if not node["steps"]:
            continue
        position = rng.randrange(1, len(node["steps"]) + 1)
        old = rng.choice(engine.columns_at(case, nid, node["steps"][position - 1]["id"]))["name"]
        new = rng.choice([f"{old} 2", f'New "{old}"', old.upper(), f"it's {old}", "select"])
        added: list[str] = []
        _attempt(lambda: added.append(steps.add_step(case, nid, "rename", {"map": {old: new}}, at=position)))
        if added:
            _attempt(rng.choice([
                lambda: None,
                lambda: steps.update_step(case, nid, added[0], enabled=False),
                lambda: steps.delete_step(case, nid, added[0]),
                lambda: steps.update_step(case, nid, added[0], params={"map": {old: f"{new} b"}}),
            ]))  # fmt: skip
    for nid in made[:2]:  # and other names for the columns of the file tables
        params = case.recipe["nodes"][nid]["params"]
        columns = list(params["columns"])
        at = rng.randrange(len(columns))
        columns[at] = rng.choice([f"{columns[at]} (file)", f"{columns[at].title()}!", f'q"{columns[at]}'])
        _attempt(lambda: nodes.update_node(case, nid, {"params": {**params, "columns": columns}}))
    assert picture() == before
