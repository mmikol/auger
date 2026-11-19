"""Free positions and node names over HTTP (agent drag, SPEC 39). Made-up tables (a Polish bakery, a Korean
tea shop); every expected value is worked out here from the rows.

- PUT C/nodes/{nid}/positions: the places of one view (flow | map), whole; one undo step; nothing is built (the
  table's hash stays); an empty object is Auto arrange; every refusal names what is wrong (and the setting).
- PUT C/nodes/{nid}/steps/{sid}/name: the person's name for a step; one undo step; nothing is built; "" goes back.
- script.py and script.sql use the names: a comment, the function / the query named after it, a safe identifier."""

from __future__ import annotations

import ast
import subprocess
import sys

import duckdb
import pytest

from app import cases, engine
from app.arrange import identifier
from app.config import limits
from app.sqlutil import ORD, qi

BAKERY = "wypiek;cena;sztuk\nchleb;6,50;40\nbułka;0,90;300\nrogal;3,20;85\nchałka;7,00;12\nsernik;24,00;6\n"
TEA = "차;가격;잔\n녹차;4500;12\n홍차;5000;7\n보리차;3000;30\n"


def put(client, path, body, status=200):
    resp = client.put(path, json=body)
    assert resp.status_code == status, resp.text
    return resp.json()


def post(client, path, body=None, status=200):
    resp = client.post(path, json=body)
    assert resp.status_code == status, resp.text
    return resp.json()


def upload(client, name, text):
    cid = post(client, "/api/cases", {"name": name})["case"]["id"]
    added = client.post(f"/api/cases/{cid}/files", files=[("files", (f"{name}.csv", text.encode(), "text/csv"))])
    assert added.status_code == 200, added.text[:300]
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    nid = next(iter(state["recipe"]["nodes"]))
    return cid, nid


def state(client, cid):
    return client.get(f"/api/cases/{cid}/state?wait=1").json()


def steps_of(client, cid, nid):
    return state(client, cid)["recipe"]["nodes"][nid]["steps"]


@pytest.fixture
def bakery(client):
    cid, nid = upload(client, "piekarnia", BAKERY)
    base = f"/api/cases/{cid}/nodes/{nid}"
    first = post(client, f"{base}/steps", {"op": "filter", "params": {"where": {"col": "sztuk", "op": ">=", "value": 40}}})["step_id"]
    second = post(client, f"{base}/steps", {"op": "sort", "params": {"by": [{"col": "cena", "dir": "desc"}]}})["step_id"]
    return cid, nid, base, first, second


# ---------------------------------------------------------------- places


def test_places_are_saved_per_view_as_one_undo_step_and_build_nothing(client, bakery):
    cid, nid, base, first, second = bakery
    before = state(client, cid)
    hash_before = before["nodes"][nid]["hash"]
    undo_before = before["history"]["undo"] if "undo" in before["history"] else None
    places = {"start": {"x": 0, "y": 0}, first: {"x": 304, "y": 96}, second: {"x": 600, "y": -48.4}, "end": {"x": 904, "y": 0}}
    after = put(client, f"{base}/positions", {"view": "flow", "positions": places, "moved": [first, second]})
    node = after["recipe"]["nodes"][nid]
    assert node["positions"] == {"flow": {"start": {"x": 0, "y": 0}, first: {"x": 304, "y": 96}, second: {"x": 600, "y": -48}, "end": {"x": 904, "y": 0}}}
    assert after["nodes"][nid]["hash"] == hash_before  # nothing is built again
    assert after["history"]["undo_label"] == "piekarnia: Moved 2 nodes (Flow)"
    # Map keeps its own places
    after = put(client, f"{base}/positions", {"view": "map", "positions": {first: {"x": 8, "y": 640}}})
    assert after["recipe"]["nodes"][nid]["positions"]["map"] == {first: {"x": 8, "y": 640}}
    assert after["recipe"]["nodes"][nid]["positions"]["flow"][first] == {"x": 304, "y": 96}
    assert after["history"]["undo_label"] == "piekarnia: Moved 1 node (Map)"
    # one undo step each
    undone = post(client, f"/api/cases/{cid}/undo")
    assert "map" not in undone["recipe"]["nodes"][nid]["positions"]
    undone = post(client, f"/api/cases/{cid}/undo")
    assert "positions" not in undone["recipe"]["nodes"][nid]
    assert undone["nodes"][nid]["hash"] == hash_before
    redone = post(client, f"/api/cases/{cid}/redo")
    assert redone["recipe"]["nodes"][nid]["positions"]["flow"][second] == {"x": 600, "y": -48}
    assert undo_before is None or undo_before != redone["history"].get("undo")


def test_auto_arrange_is_an_empty_view_and_one_undo_step(client, bakery):
    cid, nid, base, first, _ = bakery
    put(client, f"{base}/positions", {"view": "flow", "positions": {first: {"x": 16, "y": 160}}})
    put(client, f"{base}/positions", {"view": "map", "positions": {first: {"x": 24, "y": 24}}})
    after = put(client, f"{base}/positions", {"view": "flow", "positions": {}})
    assert after["recipe"]["nodes"][nid]["positions"] == {"map": {first: {"x": 24, "y": 24}}}
    assert after["history"]["undo_label"] == "piekarnia: Auto arrange (Flow)"
    after = put(client, f"{base}/positions", {"view": "map", "positions": None})
    assert "positions" not in after["recipe"]["nodes"][nid]
    back = post(client, f"/api/cases/{cid}/undo")
    assert back["recipe"]["nodes"][nid]["positions"] == {"map": {first: {"x": 24, "y": 24}}}


def test_the_same_places_again_add_no_undo_step(client, bakery):
    cid, nid, base, first, _ = bakery
    put(client, f"{base}/positions", {"view": "flow", "positions": {first: {"x": 16, "y": 16}}})
    label = state(client, cid)["history"]["undo_label"]
    count = len(client.get(f"/api/cases/{cid}/history").json().get("log", [])) if client.get(f"/api/cases/{cid}/history").status_code == 200 else None
    put(client, f"{base}/positions", {"view": "flow", "positions": {first: {"x": 16, "y": 16}}})
    assert state(client, cid)["history"]["undo_label"] == label
    if count is not None:
        assert len(client.get(f"/api/cases/{cid}/history").json().get("log", [])) == count


def test_places_of_other_tables_and_kinds_of_nodes(client):
    cid, tea = upload(client, "찻집", TEA)
    cid2 = cid
    made = post(client, f"/api/cases/{cid2}/nodes", {"kind": "group", "inputs": [tea], "params": {"by": [{"col": "차"}], "aggs": [{"agg": "sum", "col": "잔"}]}})
    group = made["id"]
    base = f"/api/cases/{cid2}/nodes/{tea}"
    # the tables it reads and the tables made from it are nodes of its graph too
    after = put(client, f"{base}/positions", {"view": "flow", "positions": {f"out:{group}:0": {"x": 480, "y": 160}, "end": {"x": 240, "y": 0}}})
    assert after["recipe"]["nodes"][tea]["positions"]["flow"][f"out:{group}:0"] == {"x": 480, "y": 160}
    after = put(client, f"/api/cases/{cid2}/nodes/{group}/positions", {"view": "map", "positions": {"in:0": {"x": -264, "y": 0}}})
    assert after["recipe"]["nodes"][group]["positions"] == {"map": {"in:0": {"x": -264, "y": 0}}}


@pytest.mark.parametrize(("body", "said"), [
    ({"view": "deck", "positions": {}}, '"view" is one of flow, map.'),
    ({"view": "flow", "positions": {"s999": {"x": 1, "y": 1}}}, '"s999" is not a node of this table.'),
    ({"view": "flow", "positions": {"out:n999:0": {"x": 1, "y": 1}}}, '"out:n999:0" is not a node of this table.'),
    ({"view": "flow", "positions": {"start": {"x": "1", "y": 1}}}, "The place of start needs a number for x."),
    ({"view": "flow", "positions": {"start": {"x": 1}}}, "The place of start needs a number for y."),
    ({"view": "flow", "positions": {"start": [1, 2]}}, 'The place of start is {"x", "y"}.'),
    ({"view": "flow", "positions": [1, 2]}, '"positions" is an object: {node id: {"x", "y"}}.'),
    ({"view": "flow", "positions": {}, "where": 1}, 'Places take "view", "positions" and "moved"; "where" is not one of them.'),
])  # fmt: skip
def test_places_that_are_refused_say_why(client, bakery, body, said):
    cid, nid, base, *_ = bakery
    resp = client.put(f"{base}/positions", json=body)
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"]["message"] == said
    assert "positions" not in state(client, cid)["recipe"]["nodes"][nid]


def test_a_place_beyond_the_setting_names_the_number_and_the_setting(client, bakery):
    cid, nid, base, first, _ = bakery
    far = limits.CANVAS_PX
    put(client, f"{base}/positions", {"view": "flow", "positions": {first: {"x": far, "y": -far}}})
    resp = client.put(f"{base}/positions", json={"view": "flow", "positions": {first: {"x": far + 1, "y": 0}}})
    assert resp.status_code == 400
    assert resp.json()["error"]["message"] == f"A node can be placed at most {far:,} px (AUGER_CANVAS_PX) from the start of the canvas."


# ---------------------------------------------------------------- names


def test_a_name_is_one_undo_step_builds_nothing_and_goes_back(client, bakery):
    cid, nid, base, first, second = bakery
    hash_before = state(client, cid)["nodes"][nid]["hash"]
    after = put(client, f"{base}/steps/{first}/name", {"name": "  Duże\tpartie  "})
    step = next(s for s in after["recipe"]["nodes"][nid]["steps"] if s["id"] == first)
    assert step["name"] == "Duże partie"
    assert after["nodes"][nid]["hash"] == hash_before
    assert after["history"]["undo_label"] == 'piekarnia: Renamed step 2 to "Duże partie"'  # step 1 is the types the import set
    after = put(client, f"{base}/steps/{first}/name", {"name": ""})
    assert "name" not in next(s for s in after["recipe"]["nodes"][nid]["steps"] if s["id"] == first)
    assert after["history"]["undo_label"] == 'piekarnia: Took the name "Duże partie" off step 2'
    back = post(client, f"/api/cases/{cid}/undo")
    assert next(s for s in back["recipe"]["nodes"][nid]["steps"] if s["id"] == first)["name"] == "Duże partie"
    back = post(client, f"/api/cases/{cid}/undo")
    assert "name" not in next(s for s in back["recipe"]["nodes"][nid]["steps"] if s["id"] == first)


def test_names_refused_and_kept(client, bakery):
    cid, nid, base, first, second = bakery
    room = limits.NAME_TABLE_CHARS
    put(client, f"{base}/steps/{second}/name", {"name": "ę" * room})
    resp = client.put(f"{base}/steps/{second}/name", json={"name": "ę" * (room + 1)})
    assert resp.status_code == 400
    assert resp.json()["error"]["message"] == f"That name is too long. Keep it under {room} characters (AUGER_NAME_TABLE_CHARS)."
    assert client.put(f"{base}/steps/{second}/name", json={"name": 7}).json()["error"]["message"] == "A node's name is text."
    assert client.put(f"{base}/steps/s999/name", json={"name": "x"}).status_code == 404
    # a name with a line break or a control character is one line
    after = put(client, f"{base}/steps/{second}/name", {"name": "drogie\n\u0000najpierw"})
    assert next(s for s in after["recipe"]["nodes"][nid]["steps"] if s["id"] == second)["name"] == "drogie najpierw"
    # a view carries a name too, and a duplicated step keeps it
    view = post(client, f"{base}/steps", {"op": "view", "params": {"type": "histogram", "spec": {"x": "cena"}}})["step_id"]
    after = put(client, f"{base}/steps/{view}/name", {"name": "Ceny"})
    copied = post(client, f"{base}/steps/duplicate", {"steps": [view]})["step_ids"][0]
    assert next(s for s in steps_of(client, cid, nid) if s["id"] == copied)["name"] == "Ceny"


# ---------------------------------------------------------------- the scripts


@pytest.mark.parametrize(("name", "expected"), [
    ("Duże partie", "duże_partie"),
    ("class", "class_step"),
    ("sum", "sum_step"),
    ("2024 Umsatz", "step_2024_umsatz"),
    ("큰 주문", "큰_주문"),
    ("  ---  ", "step"),
    ("read_cells", "read_cells_step"),
    ("ﬁlter", "filter_step"),
])  # fmt: skip
def test_an_identifier_from_any_name(name, expected):
    avoid = {"read_cells"}
    got = identifier(name, set(), avoid)
    assert got == expected and got.isidentifier()
    taken = {expected}
    assert identifier(name, taken, avoid) == f"{expected}_2"


def test_script_py_and_script_sql_use_the_names(client, bakery, tmp_path):
    cid, nid, base, first, second = bakery
    put(client, f"{base}/steps/{first}/name", {"name": "Duże partie"})
    put(client, f"{base}/steps/{second}/name", {"name": "sum"})
    third = post(client, f"{base}/steps", {"op": "filter", "params": {"where": {"col": "cena", "op": "<", "value": 10}}})["step_id"]
    put(client, f"{base}/steps/{third}/name", {"name": "Duże partie"})
    text = client.get(f"{base}/script.py").text
    tree = ast.parse(text)
    names = [item.name for item in tree.body if isinstance(item, ast.FunctionDef)]
    assert {"duże_partie", "sum_step", "duże_partie_2"} <= set(names)
    assert "# ---- piekarnia, step 2: Duże partie (Filter)\ndef duże_partie(df):" in text
    assert "piekarnia = duże_partie(piekarnia)" in text and "piekarnia = sum_step(piekarnia)" in text and "piekarnia = duże_partie_2(piekarnia)" in text
    (tmp_path / "piekarnia.csv").write_bytes(BAKERY.encode())
    (tmp_path / "script.py").write_text(text, encoding="utf-8")
    done = subprocess.run([sys.executable, "-I", "script.py", "out.csv"], cwd=tmp_path, capture_output=True, text=True, timeout=300,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})  # fmt: skip
    assert done.returncode == 0, done.stderr[-2500:]
    # sztuk >= 40, then cena < 10, by cena falling: chleb 6,50 (40), rogal 3,20 (85), bułka 0,90 (300)
    lines = (tmp_path / "out.csv").read_text(encoding="utf-8").splitlines()
    assert [line.split(",")[0] for line in lines[1:]] == ["chleb", "rogal", "bułka"]

    sql = client.get(f"{base}/script.sql").text
    assert '"piekarnia: duże_partie" AS (\n    -- Duże partie\n' in sql, sql[:3000]
    assert '"piekarnia: sum_step" AS (\n    -- sum\n' in sql
    assert sql.count("    -- Duże partie\n") == 2  # the last step's query is the table itself: its name is in the comment
    (tmp_path / "script.sql").write_text(sql, encoding="utf-8")
    con = duckdb.connect(config={"threads": 2, "memory_limit": "1GB", "autoinstall_known_extensions": False, "autoload_known_extensions": False})
    import os

    here = os.getcwd()
    os.chdir(tmp_path)
    try:
        statements = con.extract_statements(sql)
        for statement in statements[:-1]:
            con.execute(statement.query)
        rows = con.execute(statements[-1].query).fetchall()
    finally:
        os.chdir(here)
    case = cases.get(cid)
    expected = case.query(f"SELECT {qi('wypiek')} FROM {engine.ensure(case, nid)} ORDER BY {ORD}")[1]
    # the names change no row (the order of script.sql's rows is test_code_sql's and the generality battery's to pin)
    assert sorted(row[0] for row in rows) == sorted(row[0] for row in expected) == ["bułka", "chleb", "rogal"]
