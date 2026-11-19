"""CRUD everywhere (agent crud, SPEC 38), over HTTP: EDAs several at once and the trash; tables, nodes,
named values, saved formulas, saved steps and checks several at once and duplicated. Every change
inside an EDA is ONE undo step. Made-up tables (a Finnish library, Portuguese harvests); every
expected value is worked out here from the rows."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app import cases
from app.case import read_json, write_json
from app.config import limits
from tests.helpers import add_table, table

BOOKS = [  # nimi, sivut, laji
    ("Seitsemän veljestä", "432", "romaani"),
    ("Kalevala", "389", "runo"),
    ("Tuntematon sotilas", "507", "romaani"),
    ("Sinuhe", "778", "romaani"),
    ("Kevät", "96", "runo"),
]
LOANS = [  # nimi, lainaaja
    ("Kalevala", "Aino"),
    ("Sinuhe", "Eero"),
    ("Kalevala", "Liisa"),
]
HARVEST = [  # quinta, kg, mês
    ("Vale Fundo", "1200", "setembro"),
    ("Monte Alto", "860", "outubro"),
    ("Vale Fundo", "430", "outubro"),
]


def books(case, name="kirjat"):
    return add_table(case, name, ["nimi", "sivut", "laji"], [list(row) for row in BOOKS], types={"sivut": "int"})


def post(client, path, body=None, status=200):
    resp = client.post(path, json=body)
    assert resp.status_code == status, resp.text
    return resp.json()


def eda(client, name):
    return post(client, "/api/cases", {"name": name})["case"]["id"]


def listed(client):
    return [(item["id"], item["name"]) for item in client.get("/api/cases").json()["cases"]]


# ---------------------------------------------------------------- EDAs: several at once, the trash


def test_duplicate_several_edas_copies_every_table_and_step(client, data_dir):
    first, second = eda(client, "Kirjasto"), eda(client, "Sato")
    one, two = cases.get(first), cases.get(second)
    nid = books(one)
    post(client, f"/api/cases/{first}/nodes/{nid}/steps", {"op": "filter", "params": {"where": {"col": "laji", "op": "=", "value": "romaani"}}})
    harvest = add_table(two, "colheita", ["quinta", "kg", "mês"], [list(row) for row in HARVEST], types={"kg": "int"})
    made = post(client, "/api/cases/duplicate", {"ids": [first, second]})["cases"]
    assert [item["name"] for item in made] == ["Kirjasto copy", "Sato copy"]
    assert len({item["id"] for item in made} | {first, second}) == 4
    copy_one, copy_two = cases.get(made[0]["id"]), cases.get(made[1]["id"])
    novels = [(name, int(pages), kind) for name, pages, kind in BOOKS if kind == "romaani"]
    assert table(copy_one, nid) == table(one, nid) == novels
    assert table(copy_two, harvest) == [(q, int(kg), m) for q, kg, m in HARVEST]
    assert copy_one.recipe == one.recipe and copy_one.files == one.files
    # a second copy of the same EDA gets the next free name
    again = post(client, "/api/cases/duplicate", {"ids": [first]})["cases"]
    assert again[0]["name"] == "Kirjasto copy 2"


def test_deleted_edas_go_to_the_trash_and_come_back_with_their_ids(client, data_dir):
    ids = [eda(client, name) for name in ("Kirjasto", "Sato", "Kolmas")]
    nid = books(cases.get(ids[0]))
    before = table(cases.get(ids[0]), nid)
    client.get(f"/api/cases/{ids[0]}/state?wait=1")  # the list's sizes are written when the state is read
    answer = post(client, "/api/cases/delete", {"ids": ids[:2]})["deleted"]
    assert [(item["id"], item["name"]) for item in answer] == [(ids[0], "Kirjasto"), (ids[1], "Sato")]
    assert listed(client) == [(ids[2], "Kolmas")]
    for case_id in ids[:2]:
        assert (data_dir / "trash" / case_id / "case.json").is_file() and not (data_dir / "cases" / case_id).exists()
        assert client.get(f"/api/cases/{case_id}/state").status_code == 404
    trash = client.get("/api/trash").json()
    assert trash["days"] == limits.TRASH_DAYS == 30
    assert sorted(item["id"] for item in trash["cases"]) == sorted(ids[:2])
    row = next(item for item in trash["cases"] if item["id"] == ids[0])
    assert (row["name"], row["tables"], row["rows"]) == ("Kirjasto", 1, len(BOOKS))
    deleted = datetime.strptime(row["deleted"], "%Y-%m-%dT%H:%M:%SZ")
    assert datetime.strptime(row["until"], "%Y-%m-%dT%H:%M:%SZ") - deleted == timedelta(days=30)

    back = post(client, "/api/trash/restore", {"ids": [ids[0]]})["cases"]
    assert [item["id"] for item in back] == [ids[0]]
    assert sorted(listed(client)) == sorted([(ids[0], "Kirjasto"), (ids[2], "Kolmas")])
    assert table(cases.get(ids[0]), nid) == before
    assert not (cases.get(ids[0]).dir / cases.TRASH_MARK).exists()
    assert [item["id"] for item in client.get("/api/trash").json()["cases"]] == [ids[1]]

    assert post(client, "/api/trash/delete", {"ids": [ids[1]]}) == {"deleted": 1}
    assert client.get("/api/trash").json()["cases"] == [] and not (data_dir / "trash" / ids[1]).exists()


def test_the_delete_of_one_eda_also_goes_to_the_trash(client, data_dir):
    case_id = eda(client, "Yksi")
    assert client.delete(f"/api/cases/{case_id}").json() == {"ok": True}
    assert [item["id"] for item in client.get("/api/trash").json()["cases"]] == [case_id]


def test_several_at_once_is_all_or_nothing(client, data_dir):
    kept = eda(client, "Kirjasto")
    for path in ("/api/cases/delete", "/api/cases/duplicate"):
        resp = client.post(path, json={"ids": [kept, "c_nothere1"]})
        assert resp.status_code == 404, resp.text
    assert listed(client) == [(kept, "Kirjasto")]
    assert client.post("/api/trash/restore", json={"ids": [kept]}).status_code == 404  # it is not in the trash
    assert client.post("/api/trash/delete", json={"ids": [kept]}).status_code == 404
    assert (data_dir / "cases" / kept).is_dir()
    for bad in ({}, {"ids": []}, {"ids": "c_x"}, {"ids": [3]}):
        assert client.post("/api/cases/delete", json=bad).status_code == 400


def test_the_trash_empties_itself_after_the_days_of_the_setting(client, data_dir, monkeypatch):
    old, young = eda(client, "Vanha"), eda(client, "Nuori")
    post(client, "/api/cases/delete", {"ids": [old, young]})
    stamp = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
    for case_id, days in ((old, 31), (young, 29)):
        mark = data_dir / "trash" / case_id / cases.TRASH_MARK
        write_json(mark, {**read_json(mark), "deleted": stamp(days)})
    assert [item["id"] for item in client.get("/api/trash").json()["cases"]] == [young]
    assert not (data_dir / "trash" / old).exists()
    monkeypatch.setattr(limits, "TRASH_DAYS", 28)
    assert client.get("/api/trash").json() == {"cases": [], "days": 28}


def test_a_new_eda_never_takes_the_id_of_one_in_the_trash(client, data_dir, monkeypatch):
    gone = eda(client, "Poissa")
    post(client, "/api/cases/delete", {"ids": [gone]})
    letters = iter(gone[2:] + "abcdefgh")
    monkeypatch.setattr(cases.secrets, "choice", lambda alphabet: next(letters))
    made = eda(client, "Uusi")
    assert made == "c_abcdefgh" != gone
    assert post(client, "/api/trash/restore", {"ids": [gone]})["cases"][0]["id"] == gone


# ---------------------------------------------------------------- tables


def test_tables_are_deleted_together_as_one_undo_step(client, data_dir):
    cid = eda(client, "Kirjasto")
    case = cases.get(cid)
    kirjat = books(case)
    lainat = add_table(case, "lainat", ["nimi", "lainaaja"], [list(row) for row in LOANS])
    joined = post(client, f"/api/cases/{cid}/nodes", {"kind": "join", "inputs": [lainat, kirjat], "params": {"on": [{"left": "nimi", "right": "nimi"}]}})["id"]
    refused = client.post(f"/api/cases/{cid}/nodes/delete", json={"ids": [kirjat, lainat]})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "has_dependents"
    assert refused.json()["error"]["dependents"] == [joined]
    answer = post(client, f"/api/cases/{cid}/nodes/delete", {"ids": [kirjat, lainat], "cascade": True})
    assert answer["removed"] == [kirjat, lainat, joined] and answer["recipe"]["nodes"] == {}
    assert answer["history"]["undo_label"] == "Deleted 2 tables and 1 table built from them"
    back = post(client, f"/api/cases/{cid}/undo")
    assert sorted(back["recipe"]["nodes"]) == sorted([kirjat, lainat, joined])
    # picked together with what is built from them: nothing to ask
    answer = post(client, f"/api/cases/{cid}/nodes/delete", {"ids": [joined, lainat]})
    assert answer["removed"] == [lainat, joined] and answer["history"]["undo_label"] == "Deleted 2 tables"


def test_tables_duplicated_together_read_each_others_copies(client, data_dir):
    cid = eda(client, "Kirjasto")
    case = cases.get(cid)
    kirjat = books(case)
    lainat = add_table(case, "lainat", ["nimi", "lainaaja"], [list(row) for row in LOANS])
    filtered = post(client, f"/api/cases/{cid}/nodes/{kirjat}/steps", {"op": "filter", "params": {"where": {"col": "laji", "op": "=", "value": "runo"}}})["step_id"]
    joined = post(client, f"/api/cases/{cid}/nodes", {"kind": "join", "inputs": [lainat, {"table": kirjat, "at": filtered}],
                                                     "params": {"on": [{"left": "nimi", "right": "nimi"}], "how": "inner"}})["id"]
    answer = post(client, f"/api/cases/{cid}/nodes/duplicate", {"ids": [kirjat, joined]})
    copy_books, copy_join = answer["ids"]
    nodes = answer["recipe"]["nodes"]
    assert (nodes[copy_books]["name"], nodes[copy_join]["name"]) == ("kirjat_copy", f"{nodes[joined]['name']}_copy")
    assert nodes[copy_join]["inputs"] == [lainat, copy_books]  # the loans were not picked: the copy reads them
    copied_filter = nodes[copy_books]["steps"][-1]["id"]
    assert copied_filter != filtered and nodes[copy_join]["at"] == [None, copied_filter]
    assert answer["history"]["undo_label"] == "Duplicated 2 tables"
    poems_loaned = sorted((name, who) for name, who in LOANS if any(b[0] == name and b[2] == "runo" for b in BOOKS))
    assert sorted(table(case, copy_join, "nimi", "lainaaja")) == sorted(table(case, joined, "nimi", "lainaaja")) == poems_loaned
    assert sorted(post(client, f"/api/cases/{cid}/undo")["recipe"]["nodes"]) == sorted([kirjat, lainat, joined])
    one = post(client, f"/api/cases/{cid}/nodes/duplicate", {"ids": [lainat]})
    assert one["history"]["undo_label"] == "Duplicated table lainat as lainat_copy"


# ---------------------------------------------------------------- steps (nodes of the graph)


def steps_of(answer, nid):
    return answer["recipe"]["nodes"][nid]["steps"]


def test_several_steps_are_deleted_as_one_undo_step_and_tables_made_there_move_up(client, data_dir):
    cid = eda(client, "Kirjasto")
    case = cases.get(cid)
    nid = books(case)
    path = f"/api/cases/{cid}/nodes/{nid}/steps"
    first = post(client, path, {"op": "filter", "params": {"where": {"col": "sivut", "op": ">", "value": 100}}})["step_id"]
    second = post(client, path, {"op": "sort", "params": {"by": [{"col": "sivut", "dir": "desc"}]}})["step_id"]
    view = post(client, path, {"op": "view", "params": {"type": "text", "title": "", "spec": {"text": "muistiinpano"}, "height": None}})["step_id"]
    third = post(client, path, {"op": "filter", "params": {"where": {"col": "laji", "op": "=", "value": "romaani"}}})["step_id"]
    made = post(client, f"/api/cases/{cid}/nodes", {"kind": "group", "inputs": [{"table": nid, "at": view}], "params": {"by": ["laji"], "aggs": [{"agg": "count"}]}})["id"]
    types = case.recipe["nodes"][nid]["steps"][0]["id"]  # the types read from the file
    answer = post(client, f"{path}/delete", {"steps": [second, view]})
    assert [step["id"] for step in steps_of(answer, nid)] == [types, first, third]
    assert answer["recipe"]["nodes"][made]["at"] == [first]
    assert answer["history"]["undo_label"] == "kirjat: Removed 2 steps"
    over_100 = [(n, int(p), k) for n, p, k in BOOKS if int(p) > 100 and k == "romaani"]
    assert table(case, nid) == over_100  # the file's order: the sort is gone
    back = post(client, f"/api/cases/{cid}/undo")
    assert [step["id"] for step in steps_of(back, nid)] == [types, first, second, view, third] and back["recipe"]["nodes"][made]["at"] == [view]


def test_steps_are_duplicated_after_the_last_of_them_keeping_on_and_off(client, data_dir):
    cid = eda(client, "Kirjasto")
    case = cases.get(cid)
    nid = books(case)
    path = f"/api/cases/{cid}/nodes/{nid}/steps"
    keep = post(client, path, {"op": "filter", "params": {"where": {"col": "sivut", "op": ">=", "value": 400}}})["step_id"]
    off = post(client, path, {"op": "formula", "params": {"name": "tuplat", "expr": "sivut * 2"}})["step_id"]
    client.patch(f"{path}/{off}", json={"enabled": False})
    chart = post(client, path, {"op": "view", "params": {"type": "histogram", "title": "Sivut", "spec": {"col": "sivut"}, "height": 300}})["step_id"]
    last = post(client, path, {"op": "sort", "params": {"by": [{"col": "nimi", "dir": "asc"}]}})["step_id"]
    answer = post(client, f"{path}/duplicate", {"steps": [chart, keep]})
    order = [step["id"] for step in steps_of(answer, nid)]
    new_keep, new_chart = answer["step_ids"]
    assert order == [order[0], keep, off, chart, new_keep, new_chart, last] and answer["copied"] == 2
    copies = {step["id"]: step for step in steps_of(answer, nid)}
    assert copies[new_chart]["params"] == copies[chart]["params"] and copies[new_keep]["params"] == copies[keep]["params"]
    assert answer["history"]["undo_label"] == "kirjat: Duplicated 2 steps"
    big = sorted((n, int(p), k) for n, p, k in BOOKS if int(p) >= 400)
    assert table(case, nid) == big  # a filter twice keeps the same rows
    one = post(client, f"{path}/duplicate", {"steps": [off]})
    copied = next(step for step in steps_of(one, nid) if step["id"] == one["step_ids"][0])
    assert copied["enabled"] is False and copied["params"] == {"name": "tuplat", "expr": "sivut * 2"}
    assert one["history"]["undo_label"].startswith("kirjat: Duplicated the step - ")


def test_a_copy_that_does_not_work_where_it_lands_is_left_out_and_named(client, data_dir):
    cid = eda(client, "Kirjasto")
    case = cases.get(cid)
    nid = books(case)
    path = f"/api/cases/{cid}/nodes/{nid}/steps"
    rename = post(client, path, {"op": "rename", "params": {"map": {"laji": "genre"}}})["step_id"]
    rev = client.get(f"/api/cases/{cid}/state").json()["rev"]
    answer = post(client, f"{path}/duplicate", {"steps": [rename]})
    assert answer["copied"] == 0 and answer["step_ids"] == [] and answer["report"][0]["error"]
    assert answer["rev"] == rev  # nothing was saved
    assert client.post(f"{path}/duplicate", json={"steps": ["s999"]}).status_code == 404
    assert client.post(f"{path}/delete", json={"steps": []}).status_code == 400


# ---------------------------------------------------------------- values, saved formulas, saved steps, checks


def test_values_are_duplicated_and_deleted_together(client, data_dir):
    cid = eda(client, "Sato")
    case = cases.get(cid)
    nid = add_table(case, "colheita", ["quinta", "kg", "mês"], [list(row) for row in HARVEST], types={"kg": "int"})
    for name, value in (("minimo", 500), ("maximo", 1000)):
        client.put(f"/api/cases/{cid}/values/{name}", json={"kind": "number", "value": value})
    answer = post(client, f"/api/cases/{cid}/values/minimo/duplicate")
    assert answer["name"] == "minimo_copy" and answer["recipe"]["values"]["minimo_copy"] == {"kind": "number", "value": 500}
    assert post(client, f"/api/cases/{cid}/values/minimo/duplicate")["name"] == "minimo_copy_2"
    post(client, f"/api/cases/{cid}/nodes/{nid}/steps", {"op": "filter", "params": {"where": {"col": "kg", "op": ">", "value": "{minimo}"}}})
    refused = client.post(f"/api/cases/{cid}/values/delete", json={"names": ["maximo", "minimo"]})
    assert refused.status_code == 400 and "colheita" in refused.json()["error"]["message"]
    answer = post(client, f"/api/cases/{cid}/values/delete", {"names": ["maximo", "minimo_copy", "minimo_copy_2"]})
    assert answer["recipe"]["values"] == {"minimo": {"kind": "number", "value": 500}}
    assert answer["history"]["undo_label"] == "Removed 3 values"
    assert len(post(client, f"/api/cases/{cid}/undo")["recipe"]["values"]) == 4
    assert table(case, nid) == [(q, int(kg), m) for q, kg, m in HARVEST if int(kg) > 500]


def test_saved_formulas_are_duplicated_renamed_with_their_calls_and_deleted_together(client, data_dir):
    cid = eda(client, "Sato")
    case = cases.get(cid)
    nid = add_table(case, "colheita", ["quinta", "kg", "mês"], [list(row) for row in HARVEST], types={"kg": "int"})
    client.put(f"/api/cases/{cid}/functions/toneladas", json={"args": ["k"], "expr": "k / 1000", "note": "t"})
    client.put(f"/api/cases/{cid}/functions/dobro", json={"args": ["k"], "expr": "toneladas(k) * 2", "note": ""})
    post(client, f"/api/cases/{cid}/nodes/{nid}/steps", {"op": "formula", "params": {"name": "t", "expr": "TONELADAS(kg) + 0"}})
    post(client, f"/api/cases/{cid}/nodes/{nid}/steps", {"op": "filter", "params": {"where": {"sql": "toneladas (kg) > 0.5 AND quinta <> 'toneladas(x)'"}}})
    expected = [(q, int(kg), m, int(kg) / 1000) for q, kg, m in HARVEST if int(kg) / 1000 > 0.5]
    assert table(case, nid) == expected
    answer = client.patch(f"/api/cases/{cid}/functions/toneladas", json={"name": "em_toneladas"}).json()
    assert answer["name"] == "em_toneladas" and list(answer["recipe"]["functions"]) == ["em_toneladas", "dobro"]
    assert answer["recipe"]["functions"]["dobro"]["expr"] == "em_toneladas(k) * 2"
    steps = answer["recipe"]["nodes"][nid]["steps"]
    assert steps[-2]["params"]["expr"] == "em_toneladas(kg) + 0"
    assert steps[-1]["params"]["where"]["sql"] == "em_toneladas (kg) > 0.5 AND quinta <> 'toneladas(x)'"  # the quoted text stays
    assert answer["history"]["undo_label"] == "Renamed the formula toneladas to em_toneladas"
    assert table(case, nid) == expected
    assert client.patch(f"/api/cases/{cid}/functions/dobro", json={"name": "em_toneladas"}).status_code == 400
    copied = post(client, f"/api/cases/{cid}/functions/dobro/duplicate")
    assert copied["name"] == "dobro_copy" and copied["recipe"]["functions"]["dobro_copy"]["expr"] == "em_toneladas(k) * 2"
    refused = client.post(f"/api/cases/{cid}/functions/delete", json={"names": ["em_toneladas", "dobro"]})
    assert refused.status_code == 400 and "colheita" in refused.json()["error"]["message"]
    gone = post(client, f"/api/cases/{cid}/functions/delete", {"names": ["dobro", "dobro_copy"]})
    assert list(gone["recipe"]["functions"]) == ["em_toneladas"] and gone["history"]["undo_label"] == "Removed 2 formulas"


def test_saved_steps_are_duplicated_renamed_and_deleted_together(client, data_dir):
    cid = eda(client, "Kirjasto")
    case = cases.get(cid)
    nid = books(case)
    sid = post(client, f"/api/cases/{cid}/nodes/{nid}/steps", {"op": "filter", "params": {"where": {"col": "laji", "op": "=", "value": "runo"}}})["step_id"]
    post(client, f"/api/cases/{cid}/saved-steps", {"name": "vain runot", "node": nid, "steps": [sid]})
    copied = post(client, f"/api/cases/{cid}/saved-steps/vain runot/duplicate")
    assert copied["name"] == "vain runot copy"
    assert copied["recipe"]["saved_steps"]["vain runot copy"] == copied["recipe"]["saved_steps"]["vain runot"]
    renamed = client.patch(f"/api/cases/{cid}/saved-steps/vain runot copy", json={"name": "runot"}).json()
    assert list(renamed["recipe"]["saved_steps"]) == ["vain runot", "runot"]
    assert client.patch(f"/api/cases/{cid}/saved-steps/runot", json={"name": "vain runot"}).status_code == 400
    gone = post(client, f"/api/cases/{cid}/saved-steps/delete", {"names": ["runot", "vain runot"]})
    assert "saved_steps" not in gone["recipe"] and gone["history"]["undo_label"] == "Removed 2 saved steps"


def test_checks_are_duplicated_and_deleted_together(client, data_dir):
    cid = eda(client, "Kirjasto")
    case = cases.get(cid)
    nid = books(case)
    base = f"/api/cases/{cid}/nodes/{nid}/user-checks"
    first = post(client, base, {"kind": "no_blanks", "cols": ["nimi"]})["check_id"]
    second = post(client, base, {"kind": "between", "col": "sivut", "min": 100, "max": 600})["check_id"]
    copied = post(client, f"{base}/{second}/duplicate")
    checks = copied["recipe"]["nodes"][nid]["checks"]
    assert [check["id"] for check in checks] == [first, second, copied["check_id"]]
    assert {k: v for k, v in checks[2].items() if k != "id"} == {k: v for k, v in checks[1].items() if k != "id"}
    results = client.get(base).json()["checks"]
    out_of_range = sum(1 for _, pages, _ in BOOKS if not 100 <= int(pages) <= 600)
    assert [item["failing"] for item in results] == [0, out_of_range, out_of_range]
    gone = post(client, f"{base}/delete", {"ids": [second, copied["check_id"]]})
    assert [check["id"] for check in gone["recipe"]["nodes"][nid]["checks"]] == [first]
    assert gone["history"]["undo_label"] == "kirjat: Removed 2 checks"


def test_every_bulk_route_refuses_a_request_that_names_nothing(client, data_dir):
    cid = eda(client, "Tyhjä")
    nid = books(cases.get(cid))
    for path, key in ((f"/api/cases/{cid}/nodes/delete", "ids"), (f"/api/cases/{cid}/nodes/duplicate", "ids"),
                      (f"/api/cases/{cid}/nodes/{nid}/steps/delete", "steps"), (f"/api/cases/{cid}/nodes/{nid}/steps/duplicate", "steps"),
                      (f"/api/cases/{cid}/values/delete", "names"), (f"/api/cases/{cid}/functions/delete", "names"),
                      (f"/api/cases/{cid}/saved-steps/delete", "names"), (f"/api/cases/{cid}/nodes/{nid}/user-checks/delete", "ids")):  # fmt: skip
        resp = client.post(path, json={key: []})
        assert resp.status_code == 400, (path, resp.text)
        assert json.loads(resp.text)["error"]["message"].startswith("Pick the ")


def test_values_formulas_saved_steps_and_checks_are_duplicated_several_at_once(client, data_dir):
    cid = eda(client, "Sato")
    case = cases.get(cid)
    nid = add_table(case, "colheita", ["quinta", "kg", "mês"], [list(row) for row in HARVEST], types={"kg": "int"})
    for name, value in (("minimo", 500), ("maximo", 1000), ("minimo_copy", 1)):
        client.put(f"/api/cases/{cid}/values/{name}", json={"kind": "number", "value": value})
    answer = post(client, f"/api/cases/{cid}/values/duplicate", {"names": ["minimo", "maximo"]})
    assert answer["names"] == ["minimo_copy_2", "maximo_copy"]  # minimo_copy was taken
    assert answer["recipe"]["values"]["minimo_copy_2"] == {"kind": "number", "value": 500}
    assert answer["history"]["undo_label"] == "Duplicated 2 values"
    assert len(post(client, f"/api/cases/{cid}/undo")["recipe"]["values"]) == 3

    client.put(f"/api/cases/{cid}/functions/toneladas", json={"args": ["k"], "expr": "k / 1000"})
    client.put(f"/api/cases/{cid}/functions/arrobas", json={"args": ["k"], "expr": "k / 15"})
    answer = post(client, f"/api/cases/{cid}/functions/duplicate", {"names": ["arrobas", "toneladas"]})
    assert answer["names"] == ["arrobas_copy", "toneladas_copy"] and answer["history"]["undo_label"] == "Duplicated 2 formulas"
    post(client, f"/api/cases/{cid}/nodes/{nid}/steps", {"op": "formula", "params": {"name": "t", "expr": "toneladas_copy(kg) + arrobas_copy(0)"}})
    assert [row[-1] for row in table(case, nid)] == [int(kg) / 1000 for _, kg, _ in HARVEST]  # the copies run

    sid = case.recipe["nodes"][nid]["steps"][-1]["id"]
    post(client, f"/api/cases/{cid}/saved-steps", {"name": "toneladas", "node": nid, "steps": [sid]})
    answer = post(client, f"/api/cases/{cid}/saved-steps/duplicate", {"names": ["toneladas"]})
    assert answer["names"] == ["toneladas copy"] and answer["history"]["undo_label"] == "Duplicated the saved steps toneladas as toneladas copy"

    base = f"/api/cases/{cid}/nodes/{nid}/user-checks"
    first = post(client, base, {"kind": "no_blanks", "cols": ["quinta"]})["check_id"]
    second = post(client, base, {"kind": "between", "col": "kg", "min": 500})["check_id"]
    answer = post(client, f"{base}/duplicate", {"ids": [second, first]})
    checks = answer["recipe"]["nodes"][nid]["checks"]
    assert [check["id"] for check in checks][:2] == [first, second] and [check["id"] for check in checks][2:] == answer["ids"]
    assert [check["kind"] for check in checks] == ["no_blanks", "between", "between", "no_blanks"]
    assert answer["history"]["undo_label"] == "colheita: Duplicated 2 checks"
    too_low = sum(1 for _, kg, _ in HARVEST if int(kg) < 500)
    assert [item["failing"] for item in client.get(base).json()["checks"]] == [0, too_low, too_low, 0]
