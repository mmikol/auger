"""Copying steps to another table or place, and steps saved under a name and applied with a
column mapping (app/copies.py). Expected rows are worked out here in plain Python."""

from __future__ import annotations

import pytest

from app import cases, copies, engine, steps
from app.errors import NotFound, UserError
from tests.helpers import add_step, add_table, column, names, status

ROWS = [(1, "EU", 3, 10.0), (2, "US", 5, 20.0), (3, "EU", 1, 7.5), (4, "APAC", 8, 1.25), (5, "US", 2, 100.0)]
OTHER = [(11, "EU", 4, 2.5), (12, "US", 1, 9.0), (13, "LATAM", 6, 3.0), (14, "EU", 2, 50.0)]
CHART = {"type": "chart", "title": "Totals", "spec": {"type": "bar", "x": {"col": "area"}, "y": {"col": "total"}}, "height": None}


def texts(rows) -> list[list[str]]:
    return [[str(item) for item in row] for row in rows]


def kept_sorted(rows) -> list[int]:
    """What filter (units >= 2), total = units * price and sort by total, largest first, leave: the ids."""
    return [row[0] for row in sorted((row for row in rows if row[2] >= 2), key=lambda row: -row[2] * row[3])]


class Path:
    def __init__(self, case):
        self.nid = add_table(case, "orders", ["id", "region", "units", "price"], texts(ROWS), types={"id": "int", "units": "int", "price": "decimal"})
        self.keep = add_step(case, self.nid, "filter", where={"col": "units", "op": ">=", "value": 2})
        self.total = add_step(case, self.nid, "formula", name="total", expr="units * price")
        self.rename = add_step(case, self.nid, "rename", map={"region": "area"})
        self.sort = add_step(case, self.nid, "sort", by=[{"col": "total", "dir": "desc"}])
        self.chart = steps.add_step(case, self.nid, "view", CHART)
        self.all = [self.keep, self.total, self.rename, self.sort, self.chart]


@pytest.fixture
def path(case) -> Path:
    return Path(case)


def other(case, header, name="more", rows=OTHER) -> str:
    kinds = {header[0]: "int", header[2]: "int", **({header[3]: "decimal"} if len(header) > 3 else {})}
    return add_table(case, name, header, texts([row[: len(header)] for row in rows]), types=kinds)


def test_the_source_path_does_what_python_says(case, path):
    assert column(case, path.nid, "id") == kept_sorted(ROWS) == [5, 2, 1, 4]


def test_steps_copied_to_a_table_they_fit_are_one_undo_step(case, path):
    target = other(case, ["id", "region", "units", "price"])
    rev, undo = case.rev, case.history_info()["undo_label"]
    found = copies.copy_steps(case, target, path.nid, path.all, at=1)
    assert found["copied"] == 5 and [line["ok"] for line in found["report"]] == [True] * 5
    assert [line["from"] for line in found["report"]] == path.all and [line["op"] for line in found["report"]] == ["filter", "formula", "rename", "sort", "view"]
    assert found["report"][0]["sentence"] == "Filter: units ≥ 2" and found["report"][0]["error"] is None
    listed = case.recipe["nodes"][target]["steps"]
    assert [step["id"] for step in listed[1:]] == found["step_ids"] and len(set(found["step_ids"]) | set(path.all)) == 10
    source = {step["id"]: step for step in case.recipe["nodes"][path.nid]["steps"]}
    assert [(step["op"], step["params"]) for step in listed[1:]] == [(source[sid]["op"], source[sid]["params"]) for sid in path.all]
    assert all(step["auto"] is False and step["enabled"] is True for step in listed[1:])
    assert column(case, target, "id") == kept_sorted(OTHER) and names(case, target) == ["id", "area", "units", "price", "total"]
    assert case.history_info()["undo_label"] == "more: Copied 5 steps from orders" and case.rev == rev + 1
    case.undo()
    assert len(case.recipe["nodes"][target]["steps"]) == 1 and case.history_info()["undo_label"] == undo


def test_steps_that_do_not_fit_are_left_out_and_reported_one_by_one(case, path):
    target = other(case, ["id", "region", "units"])  # no price
    found = copies.copy_steps(case, target, path.nid, path.all)
    assert [line["ok"] for line in found["report"]] == [True, False, True, False, True] and found["copied"] == 3
    formula, sort = found["report"][1], found["report"][3]
    assert formula["step_id"] is None and "price" in formula["error"] and "total" in sort["error"]
    assert [step["op"] for step in case.recipe["nodes"][target]["steps"]] == ["set_types", "filter", "rename", "view"]
    assert column(case, target, "id") == [row[0] for row in OTHER if row[2] >= 2] and names(case, target) == ["id", "area", "units"]
    assert status(case, target)["status"] == "ok" and case.history_info()["undo_label"] == "more: Copied 3 steps from orders"


def test_nothing_is_saved_when_nothing_fits_or_on_a_dry_run(case, path):
    target = other(case, ["ref", "place", "qty", "cost"])
    before, rev, log = case.recipe, case.rev, len(case.log())
    found = copies.copy_steps(case, target, path.nid, [path.keep, path.total, path.sort])
    assert found["copied"] == 0 and found["step_ids"] == [] and [line["ok"] for line in found["report"]] == [False] * 3
    assert all(line["error"] for line in found["report"]) and "units" in found["report"][0]["error"]
    assert case.recipe is before and case.rev == rev and len(case.log()) == log
    fits = other(case, ["id", "region", "units", "price"], name="fits")
    before, rev = case.recipe, case.rev
    dry = copies.copy_steps(case, fits, path.nid, path.all, dry=True)
    assert dry["copied"] == 5 and dry["step_ids"] == [] and all(line["ok"] and line["step_id"] for line in dry["report"])
    assert case.recipe is before and case.rev == rev
    real = copies.copy_steps(case, fits, path.nid, path.all)
    assert [line["step_id"] for line in real["report"]] == [line["step_id"] for line in dry["report"]]  # the ids a dry run names are the ones it gets


def test_a_copy_within_the_table_and_the_order_asked_for(case, path):
    found = copies.copy_steps(case, path.nid, path.nid, [path.total, path.keep, path.total], at=0, dry=True)  # a step named twice is taken once
    assert [(line["from"], line["ok"]) for line in found["report"]] == [(path.total, False), (path.keep, True)]
    assert "cannot be used with text" in found["report"][0]["error"]  # before the types step the numbers are still text
    again = copies.copy_steps(case, path.nid, path.nid, [path.sort, path.keep])
    assert [line["op"] for line in again["report"]] == ["sort", "filter"] and again["copied"] == 2
    assert [step["op"] for step in case.recipe["nodes"][path.nid]["steps"]][-2:] == ["sort", "filter"]
    assert column(case, path.nid, "id") == kept_sorted(ROWS)


def test_a_copied_rename_is_followed_by_the_steps_after_it(case, path):
    target = other(case, ["id", "region", "units", "price"])
    later = add_step(case, target, "filter", where={"col": "region", "op": "=", "value": "EU"})
    copies.copy_steps(case, target, path.nid, [path.rename], at=1)
    assert steps.get_step(case.recipe["nodes"][target], later)["params"]["where"]["col"] == "area"
    assert column(case, target, "id") == [row[0] for row in OTHER if row[1] == "EU"] and names(case, target)[1] == "area"


def test_what_cannot_be_copied_is_refused(case, path):
    target = other(case, ["id", "region", "units", "price"])
    for source, ids, at in ((path.nid, [], None), (path.nid, "s1", None), (path.nid, [path.keep], 9), (path.nid, [path.keep], -1), (path.nid, [1], None)):
        with pytest.raises(UserError):
            copies.copy_steps(case, target, source, ids, at)
    for source, ids in (("n99", [path.keep]), (path.nid, ["s999"]), (target, [path.keep])):
        with pytest.raises(NotFound):
            copies.copy_steps(case, target, source, ids)
    with pytest.raises(NotFound):
        copies.copy_steps(case, "n99", path.nid, [path.keep])
    assert len(case.recipe["nodes"][target]["steps"]) == 1


# ---------------------------------------------------------------- saved steps


def test_saved_steps_are_applied_to_other_columns(case, path):
    assert copies.save_steps(case, " Totals  first ", path.nid, [path.keep, path.total, path.sort]) == "Totals first"
    entry = case.recipe["saved_steps"]["Totals first"]
    assert entry["columns"] == ["units", "price"] and entry["table"] == "orders" and [step["op"] for step in entry["steps"]] == ["filter", "formula", "sort"]
    assert copies.saved(case.recipe) == [{
        "name": "Totals first", "table": "orders", "columns": ["units", "price"],
        "steps": [{"op": "filter", "sentence": "Filter: units ≥ 2"}, {"op": "formula", "sentence": "Computed column: total = units * price"},
                  {"op": "sort", "sentence": "Sort by total desc"}],
    }]  # fmt: skip
    target = other(case, ["ref", "place", "qty", "cost"])
    plain = copies.apply_saved(case, target, "Totals first")
    assert plain["copied"] == 0 and [line["from"] for line in plain["report"]] == [0, 1, 2]
    dry = copies.apply_saved(case, target, "Totals first", {"units": "qty", "price": "cost"}, dry=True)
    assert dry["copied"] == 3 and len(case.recipe["nodes"][target]["steps"]) == 1
    found = copies.apply_saved(case, target, "Totals first", {"units": "qty", "price": "cost"})
    assert found["copied"] == 3 and case.history_info()["undo_label"] == "more: Applied 3 steps saved as Totals first"
    listed = case.recipe["nodes"][target]["steps"][1:]
    assert listed[0]["params"] == {"where": {"col": "qty", "op": ">=", "value": 2}} and listed[1]["params"]["expr"] == '"qty" * "cost"'
    assert column(case, target, "ref") == kept_sorted(OTHER) == [14, 13, 11]
    assert [round(float(item), 6) for item in column(case, target, "total")] == sorted((row[2] * row[3] for row in OTHER if row[2] >= 2), reverse=True)
    assert entry == case.recipe["saved_steps"]["Totals first"]  # the saved steps keep the names they were written for


def test_saved_steps_are_a_copy_and_one_undo_step_each(case, path):
    copies.save_steps(case, "keep", path.nid, [path.keep])
    steps.update_step(case, path.nid, path.keep, params={"where": {"col": "units", "op": ">=", "value": 5}})
    assert case.recipe["saved_steps"]["keep"]["steps"][0]["params"]["where"]["value"] == 2
    copies.save_steps(case, "keep", path.nid, [path.keep, path.chart])  # the same name: replaced
    assert [step["op"] for step in case.recipe["saved_steps"]["keep"]["steps"]] == ["filter", "view"] and case.log()[-1]["label"] == "Changed the steps keep"
    assert case.undo() == "Changed the steps keep" and len(case.recipe["saved_steps"]["keep"]["steps"]) == 1
    copies.delete_saved(case, "keep")
    assert "saved_steps" not in case.recipe
    with pytest.raises(NotFound):
        copies.delete_saved(case, "keep")
    with pytest.raises(NotFound):
        copies.apply_saved(case, path.nid, "keep")
    for name, ids in (("", [path.keep]), ("x" * 61, [path.keep]), ("ok", []), (None, [path.keep])):
        with pytest.raises(UserError):
            copies.save_steps(case, name, path.nid, ids)
    with pytest.raises(UserError):
        copies.apply_saved(case, path.nid, "keep", {"units": 3})


def test_column_names_move_in_typed_sql_only_where_they_are_names():
    known = {"units": "qty", "unit price": "cost each", "end": "finish"}
    text = """units * "Unit Price" + length('units') + t.units + units(1) + {units} + CASE WHEN UNITS > 1 THEN 1 END + "end\""""
    assert copies._sql_renamed(text, known) == (
        """"qty" * "cost each" + length('units') + t.units + units(1) + {units} + CASE WHEN "qty" > 1 THEN 1 END + "finish\""""
    )
    assert copies.renamed("update", {"set": [{"col": "units", "expr": "units + 1"}], "where": {"sql": "units > 0"}}, {"units": "qty"}) == {
        "set": [{"col": "qty", "expr": '"qty" + 1'}], "where": {"sql": '"qty" > 0'},
    }  # fmt: skip
    assert copies.renamed("view", CHART, {"area": "zone"})["spec"]["x"] == {"col": "zone"}
    same = {"where": {"col": "units", "op": ">", "value": 1}}
    assert copies.renamed("filter", same, {}) is same


def test_the_copy_and_saved_step_routes(client):
    cid = client.post("/api/cases", json={"name": "Copies"}).json()["case"]["id"]
    case = cases.get(cid)
    path = Path(case)
    target = other(case, ["ref", "place", "qty", "cost"])
    base = f"/api/cases/{cid}"
    dry = client.post(f"{base}/nodes/{target}/steps/copy", json={"from": path.nid, "steps": [path.keep, path.chart], "dry": True}).json()
    assert dry["copied"] == 1 and [line["ok"] for line in dry["report"]] == [False, True] and len(dry["recipe"]["nodes"][target]["steps"]) == 1
    made = client.post(f"{base}/nodes/{target}/steps/copy", json={"from": path.nid, "steps": [path.keep, path.chart], "at": 0}).json()
    assert made["copied"] == 1 and made["recipe"]["nodes"][target]["steps"][0]["id"] == made["step_ids"][0] and made["history"]["undo_label"] == "more: Copied 1 step from orders"
    saved = client.post(f"{base}/saved-steps", json={"name": "Totals", "node": path.nid, "steps": [path.keep, path.total]}).json()
    assert saved["name"] == "Totals" and saved["recipe"]["saved_steps"]["Totals"]["columns"] == ["units", "price"]
    assert client.get(f"{base}/saved-steps").json()["saved"][0]["steps"][1] == {"op": "formula", "sentence": "Computed column: total = units * price"}
    applied = client.post(f"{base}/nodes/{target}/steps/apply", json={"name": "Totals", "map": {"units": "qty", "price": "cost"}}).json()
    assert applied["copied"] == 2 and applied["nodes"][target]["status"] == "ok" and applied["nodes"][target]["rows"] == sum(row[2] >= 2 for row in OTHER)
    assert client.post(f"{base}/nodes/{target}/steps/apply", json={"name": "Nope"}).status_code == 404
    assert client.post(f"{base}/nodes/{target}/steps/copy", json={"from": path.nid, "steps": [path.keep]}, headers={"X-Rev": "0"}).status_code == 409
    assert client.post(f"{base}/nodes/{target}/steps/copy", json={"from": path.nid, "steps": []}).status_code == 400
    assert client.delete(f"{base}/saved-steps/Totals").json()["recipe"].get("saved_steps") is None
    assert client.post(f"{base}/undo").json()["recipe"]["saved_steps"]["Totals"]["table"] == "orders"
    assert engine.hashes(case)[path.nid] == made["nodes"][path.nid]["hash"]  # the source never moved
