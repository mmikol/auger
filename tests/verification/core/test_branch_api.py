"""Branch over HTTP (agent page, SPEC 47): a table of the kind `branch` that reads another table as it leaves one of
its nodes. A made-up Dutch order list (bestellingen); every expected row is worked out here from the file.

- made at a step, at the start and from the whole table: the rows as they leave that node; a formal default name
  (<table>_branch, then _branch_2); one undo step each; its sentence says where it reads
- rebuilt when a step up to its place changes, never for a later step
- deleting the step it hangs on: alone, the branch reads the step before; with POST .../steps/delete-with-tables the
  step, the branch and the tables built from it go as ONE undo step
- its pandas and SQL cells read the source at that step; script.py and script.sql give its rows"""

from __future__ import annotations

import os
import subprocess
import sys

import duckdb
import pytest

ORDERS = "nr,klant,aantal,stad\n1,Anouk,4,Utrecht\n2,Bram,12,Leiden\n3,Cas,1,Utrecht\n4,Daan,7,Delft\n5,Eva,15,Leiden\n6,Fenna,2,Delft\n"
# by hand: aantal >= 3 keeps Anouk 4, Bram 12, Daan 7, Eva 15 (file order); sorted by aantal falling: Eva, Bram, Daan,
# Anouk; stad != Delft then leaves Eva, Bram, Anouk
AFTER_FILTER = ["Anouk", "Bram", "Daan", "Eva"]
AFTER_SORT = ["Eva", "Bram", "Daan", "Anouk"]
AT_END = ["Eva", "Bram", "Anouk"]
AS_READ = ["Anouk", "Bram", "Cas", "Daan", "Eva", "Fenna"]


def post(client, path, body=None, status=200):
    resp = client.post(path, json=body)
    assert resp.status_code == status, resp.text[:500]
    return resp.json()


def state(client, cid):
    return client.get(f"/api/cases/{cid}/state?wait=1").json()


def names(client, cid, nid):
    """The klant column of a table, in its order."""
    page = client.get(f"/api/cases/{cid}/nodes/{nid}/rows?offset=0&limit=100").json()
    at = [column["name"] for column in page["columns"]].index("klant")
    return [row[at + 1] for row in page["rows"]]   # [rid, value, ...]


@pytest.fixture
def orders(client):
    cid = post(client, "/api/cases", {"name": "Bestellingen"})["case"]["id"]
    added = client.post(f"/api/cases/{cid}/files", files=[("files", ("bestellingen.csv", ORDERS.encode(), "text/csv"))])
    assert added.status_code == 200, added.text[:300]
    nid = next(iter(state(client, cid)["recipe"]["nodes"]))
    base = f"/api/cases/{cid}/nodes/{nid}"
    kept = post(client, f"{base}/steps", {"op": "filter", "params": {"where": {"col": "aantal", "op": ">=", "value": 3}, "mode": "keep"}})["step_id"]
    sort = post(client, f"{base}/steps", {"op": "sort", "params": {"by": [{"col": "aantal", "dir": "desc"}]}})["step_id"]
    city = post(client, f"{base}/steps", {"op": "filter", "params": {"where": {"col": "stad", "op": "!=", "value": "Delft"}, "mode": "keep"}})["step_id"]
    return {"cid": cid, "nid": nid, "base": base, "filter": kept, "sort": sort, "city": city}


def branch(client, cid, nid, at):
    inputs = [{"table": nid, "at": at}] if at else [nid]
    return post(client, f"/api/cases/{cid}/nodes", {"kind": "branch", "inputs": inputs, "params": {}})


def place(client, cid, nid, sid):
    return [step["id"] for step in state(client, cid)["recipe"]["nodes"][nid]["steps"]].index(sid) + 1


def test_a_branch_reads_the_rows_as_they_leave_its_node_with_a_formal_name_one_undo_step_each(client, orders):
    cid, nid = orders["cid"], orders["nid"]
    assert names(client, cid, nid) == AT_END
    first = branch(client, cid, nid, orders["filter"])
    assert first["history"]["undo_label"] == "Added table bestellingen_branch"
    second = branch(client, cid, nid, orders["sort"])
    start = branch(client, cid, nid, "start")
    whole = branch(client, cid, nid, None)
    recipe = state(client, cid)["recipe"]
    made = {key: recipe["nodes"][answer["id"]] for key, answer in (("filter", first), ("sort", second), ("start", start), ("whole", whole))}
    assert [made[key]["name"] for key in ("filter", "sort", "start", "whole")] == [
        "bestellingen_branch", "bestellingen_branch_2", "bestellingen_branch_3", "bestellingen_branch_4"]
    assert made["filter"]["kind"] == "branch" and made["filter"]["inputs"] == [nid] and made["filter"]["at"] == [orders["filter"]]
    assert "at" not in made["whole"]
    assert names(client, cid, first["id"]) == AFTER_FILTER
    assert names(client, cid, second["id"]) == AFTER_SORT
    assert names(client, cid, start["id"]) == AS_READ
    assert names(client, cid, whole["id"]) == AT_END
    sentences = state(client, cid)["nodes"]
    n = place(client, cid, nid, orders["filter"])
    assert sentences[first["id"]]["sentence"] == f"Branch of bestellingen at step {n}"
    assert sentences[start["id"]]["sentence"] == "Branch of bestellingen at start"
    assert sentences[whole["id"]]["sentence"] == "Branch of bestellingen"
    # one undo step each: the last one made goes first
    post(client, f"/api/cases/{cid}/undo")
    assert whole["id"] not in state(client, cid)["recipe"]["nodes"]
    post(client, f"/api/cases/{cid}/undo")
    assert start["id"] not in state(client, cid)["recipe"]["nodes"] and second["id"] in state(client, cid)["recipe"]["nodes"]
    post(client, f"/api/cases/{cid}/redo")
    assert names(client, cid, start["id"]) == AS_READ


def test_a_branch_is_rebuilt_when_a_step_up_to_its_place_changes_and_not_for_a_later_one(client, orders):
    cid, nid, base = orders["cid"], orders["nid"], orders["base"]
    made = branch(client, cid, nid, orders["sort"])["id"]
    hash_of = lambda: state(client, cid)["nodes"][made]["hash"]  # noqa: E731
    before = hash_of()
    # a step after the branch's place: the branch is not built again
    patched = client.patch(f"{base}/steps/{orders['city']}", json={"params": {"where": {"col": "stad", "op": "!=", "value": "Leiden"}, "mode": "keep"}})
    assert patched.status_code == 200, patched.text[:300]
    assert names(client, cid, nid) == ["Daan", "Anouk"]
    assert hash_of() == before and names(client, cid, made) == AFTER_SORT
    # a step above it: aantal >= 10 keeps Bram 12, Eva 15; sorted: Eva, Bram
    patched = client.patch(f"{base}/steps/{orders['filter']}", json={"params": {"where": {"col": "aantal", "op": ">=", "value": 10}, "mode": "keep"}})
    assert patched.status_code == 200, patched.text[:300]
    assert hash_of() != before and names(client, cid, made) == ["Eva", "Bram"]
    # a step taken out above it (the filter): every row, sorted by aantal falling
    assert client.delete(f"{base}/steps/{orders['filter']}").status_code == 200
    assert names(client, cid, made) == ["Eva", "Bram", "Daan", "Anouk", "Fenna", "Cas"]


def test_deleting_the_step_a_branch_hangs_on_moves_it_up_or_takes_it_and_its_tables_in_one_undo_step(client, orders):
    cid, nid, base = orders["cid"], orders["nid"], orders["base"]
    at_sort = branch(client, cid, nid, orders["sort"])["id"]
    at_filter = branch(client, cid, nid, orders["filter"])["id"]
    by_city = post(client, f"/api/cases/{cid}/nodes", {"kind": "group", "inputs": [at_filter],
                                                      "params": {"by": ["stad"], "aggs": [{"agg": "sum", "col": "aantal"}]}})["id"]
    # alone: the branch at the sort now reads the step before it (the filter), in that step's order
    assert client.delete(f"{base}/steps/{orders['sort']}").status_code == 200
    assert state(client, cid)["recipe"]["nodes"][at_sort]["at"] == [orders["filter"]]
    assert names(client, cid, at_sort) == AFTER_FILTER
    post(client, f"/api/cases/{cid}/undo")
    assert state(client, cid)["recipe"]["nodes"][at_sort]["at"] == [orders["sort"]]
    # with its tables: the filter step, the branch read there and the Group by built from it; the branch at the sort stays
    n = place(client, cid, nid, orders["filter"])
    answer = post(client, f"{base}/steps/delete-with-tables", {"steps": [orders["filter"]]})
    assert answer["removed"] == [at_filter, by_city]
    assert answer["history"]["undo_label"] == f"bestellingen: Removed step {n} and 2 tables"
    recipe = state(client, cid)["recipe"]
    assert orders["filter"] not in [step["id"] for step in recipe["nodes"][nid]["steps"]]
    assert at_filter not in recipe["nodes"] and by_city not in recipe["nodes"] and at_sort in recipe["nodes"]
    assert names(client, cid, at_sort) == ["Eva", "Bram", "Daan", "Anouk", "Fenna", "Cas"]
    post(client, f"/api/cases/{cid}/undo")   # ONE undo step brings the three back
    recipe = state(client, cid)["recipe"]
    assert orders["filter"] in [step["id"] for step in recipe["nodes"][nid]["steps"]]
    assert at_filter in recipe["nodes"] and by_city in recipe["nodes"]
    assert names(client, cid, at_filter) == AFTER_FILTER
    # refused: no steps named, a step that is not there
    post(client, f"{base}/steps/delete-with-tables", {"steps": []}, status=400)
    post(client, f"{base}/steps/delete-with-tables", {"steps": ["s999"]}, status=404)


def test_the_code_of_a_branch_reads_the_source_at_its_step_and_both_scripts_give_its_rows(client, orders, tmp_path):
    cid, nid = orders["cid"], orders["nid"]
    made = branch(client, cid, nid, orders["sort"])["id"]
    n = place(client, cid, nid, orders["sort"])
    pandas = client.get(f"/api/cases/{cid}/nodes/{made}/code?lang=pandas").json()["base"]["code"]
    assert pandas.startswith("def node(df):\n") and f"# Branch of bestellingen at step {n}" in pandas
    sql = client.get(f"/api/cases/{cid}/nodes/{made}/code?lang=sql").json()["base"]["code"]
    assert f'FROM "bestellingen: step {n}"' in sql and "reads whole tables" not in sql
    # a branch at the last step reads the table itself
    last = branch(client, cid, nid, orders["city"])["id"]
    assert 'FROM "bestellingen"\n' in client.get(f"/api/cases/{cid}/nodes/{last}/code?lang=sql").json()["base"]["code"]

    (tmp_path / "bestellingen.csv").write_bytes(ORDERS.encode())
    script = client.get(f"/api/cases/{cid}/nodes/{made}/script.py").text
    (tmp_path / "script.py").write_text(script, encoding="utf-8")
    done = subprocess.run([sys.executable, "-I", "script.py", "out.csv"], cwd=tmp_path, capture_output=True, text=True, timeout=300,
                          env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)})  # fmt: skip
    assert done.returncode == 0, done.stderr[-2500:]
    lines = (tmp_path / "out.csv").read_text(encoding="utf-8").splitlines()
    assert [line.split(",")[1] for line in lines[1:]] == AFTER_SORT

    text = client.get(f"/api/cases/{cid}/nodes/{made}/script.sql").text
    assert f'"bestellingen: step {n}" AS (' in text and f'FROM "bestellingen: step {n}"' in text
    con = duckdb.connect(config={"threads": 2, "memory_limit": "1GB", "autoinstall_known_extensions": False, "autoload_known_extensions": False})
    here = os.getcwd()
    os.chdir(tmp_path)
    try:
        statements = con.extract_statements(text)
        for statement in statements[:-1]:
            con.execute(statement.query)
        result = con.execute(statements[-1].query)
        columns = [item[0] for item in result.description]
        rows = result.fetchall()
    finally:
        os.chdir(here)
    assert sorted(row[columns.index("klant")] for row in rows) == sorted(AFTER_SORT)
