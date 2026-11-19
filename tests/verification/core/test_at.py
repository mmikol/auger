"""engine.ensure_at / columns_at: a table as it was after one of its steps (SPEC 13) - the same chain
cut off there, cached by hash like any table - and the "grew" mark on a join's status."""

import pytest

from app import cases, engine, nodes, steps
from app.errors import NotFound, UserError
from app.sqlutil import ORD, RID
from tests.helpers import add_step, add_table, status

ROWS = [["S1", "Kestrel", "5"], ["S2", "kestrel", "7"], ["S3", "Summit", "1"], ["S4", "Summit", "x"], ["S5", None, "3"]]


@pytest.fixture
def chain(case) -> tuple[str, list[str]]:
    """shipments with four steps: types, upper-case carriers, keep units > 1, a calculated column."""
    nid = add_table(case, "shipments", ["id", "carrier", "units"], ROWS, types={"units": "int"})
    types = case.recipe["nodes"][nid]["steps"][0]["id"]
    upper = add_step(case, nid, "text", cols=["carrier"], fn="upper")
    keep = add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 1})
    double = add_step(case, nid, "formula", name="double it", expr="units * 2")
    return nid, [types, upper, keep, double]


@pytest.fixture
def builds(monkeypatch) -> list[str]:
    built: list[str] = []
    real = engine._materialize

    def counting(case, cur, state, node, node_hash, inputs):
        built.append(node["name"])
        return real(case, cur, state, node, node_hash, inputs)

    monkeypatch.setattr(engine, "_materialize", counting)
    return built


def rows_at(case, nid, sid) -> list[tuple]:
    table = engine.ensure_at(case, nid, sid)
    return case.query(f"SELECT * EXCLUDE ({RID}, {ORD}) FROM {table} ORDER BY {ORD}")[1]


def names_at(case, nid, sid) -> list[str]:
    return [column["name"] for column in engine.columns_at(case, nid, sid)]


def test_the_table_after_each_step_is_the_chain_cut_off_there(case, chain):
    nid, (types, upper, keep, double) = chain
    assert rows_at(case, nid, types) == [("S1", "Kestrel", 5), ("S2", "kestrel", 7), ("S3", "Summit", 1), ("S4", "Summit", None), ("S5", None, 3)]
    assert rows_at(case, nid, upper)[1] == ("S2", "KESTREL", 7) and len(rows_at(case, nid, upper)) == 5
    assert rows_at(case, nid, keep) == [("S1", "KESTREL", 5), ("S2", "KESTREL", 7), ("S5", None, 3)]
    assert rows_at(case, nid, double) == [("S1", "KESTREL", 5, 10), ("S2", "KESTREL", 7, 14), ("S5", None, 3, 6)]


def test_the_columns_are_the_ones_the_table_had_then(case, chain):
    nid, (types, upper, keep, double) = chain
    assert engine.columns_at(case, nid, types) == [
        {"name": "id", "type": "VARCHAR", "family": "text"},
        {"name": "carrier", "type": "VARCHAR", "family": "text"},
        {"name": "units", "type": "BIGINT", "family": "int"},
    ]
    assert names_at(case, nid, keep) == ["id", "carrier", "units"]
    assert names_at(case, nid, double) == ["id", "carrier", "units", "double it"]
    assert engine.columns_at(case, nid, double) == engine.columns(case, nid)


def test_it_has_the_hidden_columns_and_the_display_order_like_any_table(case, chain):
    nid, (types, upper, keep, double) = chain
    table = engine.ensure_at(case, nid, keep)
    names, rows = case.query(f"SELECT * FROM {table}")  # stored in display order
    assert names == ["id", "carrier", "units", RID, ORD]
    assert [row[3] for row in rows] == ["2", "3", "6"]  # the row numbers in the file: identities survive


def test_after_the_last_step_it_is_the_tables_own_table(case, chain, builds):
    nid, (types, upper, keep, double) = chain
    own = engine.ensure(case, nid)
    del builds[:]
    assert engine.ensure_at(case, nid, double) == own and engine.ensure_at(case, nid, None) == own
    assert engine.columns_at(case, nid, None) == engine.columns(case, nid)
    assert builds == []


def test_a_cut_is_built_once_and_found_by_its_hash(case, chain, builds):
    nid, (types, upper, keep, double) = chain
    engine.ensure(case, nid)
    del builds[:]
    first = engine.ensure_at(case, nid, upper)
    assert builds == ["shipments"] and first != engine.ensure(case, nid) and first.startswith("x.m_")
    assert engine.ensure_at(case, nid, upper) == first and engine.columns_at(case, nid, upper) and builds == ["shipments"]
    # removing the later steps makes that same table the table of the node: nothing is built again
    steps.delete_step(case, nid, double)
    steps.delete_step(case, nid, keep)
    assert engine.ensure(case, nid) == first and builds == ["shipments"]


def test_a_cut_survives_a_restart_like_any_table(case, chain, builds):
    nid, (types, upper, keep, double) = chain
    first = engine.ensure_at(case, nid, upper)
    cases.close_all()
    again = cases.get(case.id)
    del builds[:]
    assert engine.ensure_at(again, nid, upper) == first and builds == []


def test_looking_back_does_not_move_the_view_of_the_table(case, chain):
    nid, (types, upper, keep, double) = chain
    engine.statuses(case)
    assert len(case.query("SELECT * FROM shipments")[1]) == 3
    engine.ensure_at(case, nid, types)
    assert len(case.query("SELECT * FROM shipments")[1]) == 3
    assert case.query('SELECT "double it" FROM shipments')[1] == [(10,), (14,), (6,)]


def test_a_step_that_is_switched_off_changes_nothing(case, chain, builds):
    nid, (types, upper, keep, double) = chain
    steps.update_step(case, nid, keep, enabled=False)
    assert rows_at(case, nid, keep) == rows_at(case, nid, upper)  # the same table, not a copy
    assert engine.ensure_at(case, nid, keep) == engine.ensure_at(case, nid, upper)
    assert len(rows_at(case, nid, double)) == 5 and engine.ensure_at(case, nid, double) == engine.ensure(case, nid)
    steps.update_step(case, nid, double, enabled=False)
    assert engine.ensure_at(case, nid, upper) == engine.ensure(case, nid)  # nothing that runs comes after it


def test_a_failing_step_gives_the_table_up_to_the_last_step_that_works(case, chain):
    nid, (types, upper, keep, double) = chain
    steps.delete_step(case, nid, types)  # units is text again: "units > 1" still reads, "units * 2" does not
    assert status(case, nid)["status"] == "error" and status(case, nid)["error"]["step_id"] == double
    assert engine.ensure_at(case, nid, double) == engine.ensure(case, nid)  # the table stops before the failing step
    assert rows_at(case, nid, double) == rows_at(case, nid, keep) and len(rows_at(case, nid, keep)) == 4
    assert names_at(case, nid, double) == names_at(case, nid, keep) == ["id", "carrier", "units"]


def test_what_cannot_be_looked_at(case, chain):
    nid, (types, upper, keep, double) = chain
    other = add_table(case, "other", ["a"], [["1"]], types={"a": "int"})
    foreign = case.recipe["nodes"][other]["steps"][0]["id"]
    for sid in ("s99", foreign, 7, ""):
        with pytest.raises(NotFound) as caught:
            engine.ensure_at(case, nid, sid)
        assert caught.value.message == "That step no longer exists."
        with pytest.raises(NotFound):
            engine.columns_at(case, nid, sid)
    with pytest.raises(NotFound):
        engine.ensure_at(case, "n99", types)
    case.query("DROP TABLE x.raw_f1_0")  # the data of the file is gone: nothing can be built
    steps.update_step(case, nid, upper, params={"cols": ["carrier"], "fn": "lower"})
    with pytest.raises(UserError) as caught:
        engine.ensure_at(case, nid, upper)
    assert "is not loaded" in caught.value.message
    with pytest.raises(UserError):
        engine.columns_at(case, nid, upper)


def test_a_cut_of_a_derived_table_reads_the_current_inputs(case, chain):
    nid, _ = chain
    carriers = add_table(case, "carriers", ["Carrier Name", "mode"], [["KESTREL", "LTL"]])
    joined = nodes.add_node(case, "join", [nid, carriers], {"on": [{"left": "carrier", "right": "Carrier Name"}]})
    first = add_step(case, joined, "filter", where={"col": "mode", "op": "not_blank"})
    second = add_step(case, joined, "sort", by=[{"col": "units", "dir": "desc"}])
    assert [row[0] for row in rows_at(case, joined, first)] == ["S1", "S2"]
    assert [row[0] for row in rows_at(case, joined, second)] == ["S2", "S1"]
    add_step(case, nid, "filter", where={"col": "id", "op": "!=", "value": "S1"})  # upstream change
    assert [row[0] for row in rows_at(case, joined, first)] == ["S2"]


def test_old_cuts_are_dropped_like_any_unused_table(case, chain, monkeypatch):
    nid, (types, upper, keep, double) = chain
    monkeypatch.setattr(engine, "TABLE_LIMIT", 1)
    for sid in (types, upper, keep):
        engine.ensure_at(case, nid, sid)
    engine.statuses(case)
    left = {row[0] for row in case.query("SELECT table_name FROM duckdb_tables() WHERE schema_name = 'x' AND starts_with(table_name, 'm_')")[1]}
    assert left == {engine.ensure(case, nid)[2:]}
    assert len(rows_at(case, nid, upper)) == 5  # and are simply built again when asked for


# ---------------------------------------------------------------- "grew"


@pytest.fixture
def pair(case) -> tuple[str, str]:
    left = add_table(case, "shipments", ["id", "carrier"], [["S1", "Kestrel"], ["S2", "Summit"], ["S3", "Ghost"]])
    right = add_table(case, "carriers", ["Carrier Name", "mode"], [["Kestrel", "LTL"], ["Kestrel", "Air"], ["Summit", "Parcel"]])
    return left, right


def join(case, pair, **params) -> str:
    return nodes.add_node(case, "join", list(pair), {"on": [{"left": "carrier", "right": "Carrier Name"}], **params})


def test_a_join_with_more_rows_than_its_left_input_grew(case, pair):
    nid = join(case, pair)
    assert status(case, nid)["rows"] == 4 and status(case, nid)["grew"] is True
    assert engine.statuses(case)[nid]["grew"] is True
    cases.close_all()  # found in the cache after a restart: still marked
    assert engine.node_status(cases.get(case.id), nid)["grew"] is True


def test_a_join_that_keeps_or_loses_rows_did_not_grow(case, pair):
    left, right = pair
    add_step(case, right, "dedupe", keys=["Carrier Name"])
    same = join(case, pair)
    assert status(case, same)["rows"] == 3 and "grew" not in status(case, same)
    inner = join(case, pair, how="inner")
    assert status(case, inner)["rows"] == 2 and "grew" not in engine.statuses(case)[inner]
    for nid in (left, right):
        assert "grew" not in engine.statuses(case)[nid]  # only joins carry it


def test_grew_compares_with_the_left_input_only(case, pair):
    left, right = pair
    on = [{"left": "Carrier Name", "right": "carrier"}]
    full = nodes.add_node(case, "join", [right, left], {"on": on, "how": "full"})  # 3 carriers rows, plus the unmatched shipment
    assert status(case, full)["rows"] == 4 and status(case, full)["grew"] is True
    filtered = join(case, pair)
    add_step(case, filtered, "filter", where={"col": "mode", "op": "=", "value": "LTL"})
    assert status(case, filtered)["rows"] == 1 and "grew" not in status(case, filtered)  # its steps count too


def test_a_join_that_is_not_built_carries_no_mark(case, pair):
    nid = join(case, pair)
    add_step(case, pair[0], "sort", by=[{"col": "id"}])
    waiting = engine.statuses(case, budget_s=0)[nid]
    assert waiting["status"] == "pending" and "grew" not in waiting
    assert engine.statuses(case)[nid]["grew"] is True


def test_the_state_of_the_api_carries_grew(client):
    cid = client.post("/api/cases", json={"name": "c"}).json()["case"]["id"]
    case = cases.get(cid)
    left = add_table(case, "shipments", ["id", "carrier"], [["S1", "Kestrel"]])
    right = add_table(case, "carriers", ["Carrier Name", "mode"], [["Kestrel", "LTL"], ["Kestrel", "Air"]])
    body = client.post(f"/api/cases/{cid}/nodes", json={"kind": "join", "inputs": [left, right], "params": {"on": [{"left": "carrier", "right": "Carrier Name"}]}}).json()
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    assert state["nodes"][body["id"]]["grew"] is True and "grew" not in state["nodes"][left]
