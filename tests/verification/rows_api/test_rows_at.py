"""at=<step id> (SPEC 13): the data as it was after that step, for every reading endpoint, and the
marks on cells typed by hand (SPEC 14: "edited").

The chain is built one step at a time and the table is written down after each; afterwards every
at= must give back exactly what was written down then.
"""

from __future__ import annotations

import pytest

from app import engine, rows, steps
from app.sqlutil import cells
from tests.helpers import add_step, add_table, names, rids, status, table
from tests.verification.rows_api.test_rows_kit import ask, get, refused

HEADER = ["id", "city", "units", "price", "when"]
CELLS = [
    [f"A{number:02d}", ["Reno", " reno ", "Memphis", "Dallas", ""][number % 5], str(number % 7 - 2), f"{number * 1.25:.2f}", f"2026-03-{number % 28 + 1:02d}"]
    for number in range(40)
]


def snapshot(case, nid) -> dict:
    lines = [[rid, *line] for rid, line in zip(rids(case, nid), cells(table(case, nid)))]
    return {"names": names(case, nid), "rows": lines}


@pytest.fixture
def chain(case):
    """(node id, [(step id, the table as it was right after that step was added)])."""
    nid = add_table(case, "orders", HEADER, CELLS, {"units": "int", "price": "decimal", "when": "date"})
    first = case.recipe["nodes"][nid]["steps"][0]["id"]
    seen = [(first, snapshot(case, nid))]

    def after(sid: str) -> None:
        seen.append((sid, snapshot(case, nid)))

    after(add_step(case, nid, "text", cols=["city"], fn="clean"))
    after(steps.apply_edits(case, nid, [{"rid": "3", "col": "city", "value": "Typed"}, {"rid": "9", "col": "units", "value": "99"}])["step_id"])
    after(add_step(case, nid, "filter", where={"col": "units", "op": ">", "value": 0}, mode="keep"))
    after(add_step(case, nid, "formula", name="total", expr="units * price"))
    after(add_step(case, nid, "rename", map={"city": "place", "units": "qty"}))
    after(steps.apply_edits(case, nid, [{"rid": "9", "col": "place", "value": None}, {"rid": "5", "col": "total", "value": "1.5"}])["step_id"])
    after(add_step(case, nid, "sort", by=[{"col": "total", "dir": "desc"}]))
    after(add_step(case, nid, "dedupe", keys=["place"], keep="first"))
    after(add_step(case, nid, "drop_columns", cols=["when"]))
    after(steps.remove_rows(case, nid, [seen[-1][1]["rows"][0][0]]))
    return nid, seen


def test_the_chain_really_changes_the_table_at_every_step(chain):
    _, seen = chain
    tables = [shot for _, shot in seen]
    assert all(before != after for before, after in zip(tables, tables[1:]))
    assert len(tables[0]["rows"]) == 40 and len(tables[-1]["rows"]) < len(tables[3]["rows"]) < 40


def test_at_gives_the_table_as_it_was_after_each_step(case, client, chain):
    nid, seen = chain
    for sid, shot in seen:
        found = get(client, case.id, f"nodes/{nid}/rows", at=sid, limit=1000)
        assert [column["name"] for column in found["columns"]] == shot["names"], sid
        assert found["rows"] == shot["rows"], sid
        assert found["total"] == found["matched"] == len(shot["rows"])
    latest = get(client, case.id, f"nodes/{nid}/rows", limit=1000)
    assert latest["rows"] == seen[-1][1]["rows"] and latest == get(client, case.id, f"nodes/{nid}/rows", at=seen[-1][0], limit=1000)
    assert get(client, case.id, f"nodes/{nid}/rows", at="", limit=1000) == latest


def test_sort_filter_and_search_work_on_the_table_of_a_step(case, chain):
    nid, seen = chain
    sid, shot = seen[1]  # after the clean-up of city: every row still there, city tidied
    at = {name: position for position, name in enumerate(["__rid", *shot["names"]])}
    reno = [line for line in shot["rows"] if line[at["city"]] and "reno" in line[at["city"]].lower()]
    found = rows.page(case, nid, sort=[{"col": "price", "dir": "desc"}], filter={"col": "units", "op": "<=", "value": 0}, q="reno", at=sid)
    wanted = sorted((line for line in reno if line[at["units"]] <= 0), key=lambda line: -line[at["price"]])
    assert found["rows"] == wanted and wanted and found["total"] == 40
    assert rows.page(case, nid, q="reno", at=sid)["matched"] == len(reno) == 16  # " reno " was tidied to "reno" by then
    assert rows.page(case, nid, q="reno")["matched"] < 16


def test_the_other_reads_take_at_too(case, client, chain):
    nid, seen = chain
    sid, shot = seen[0]
    units = [line[3] for line in shot["rows"]]
    footer = get(client, case.id, f"nodes/{nid}/aggregates", col="units", at=sid)
    assert (footer["rows"], footer["sum"], footer["min"], footer["max"]) == (40, sum(units), min(units), max(units))
    listed = get(client, case.id, f"nodes/{nid}/values", col="city", at=sid)
    assert {item["value"]: item["n"] for item in listed["values"]} == {"Reno": 8, " reno ": 8, "Memphis": 8, "Dallas": 8}
    assert listed["blank"] == 8
    assert get(client, case.id, f"nodes/{nid}/similar", col="city", value=" reno ", at=sid) == {"rows": 8}
    assert get(client, case.id, f"nodes/{nid}/similar", col="place", value=" reno ") == {"rows": 0}
    gone = refused(ask(client, case.id, f"nodes/{nid}/similar", col="city", value="reno"))  # renamed since that step
    assert 'The column "city" no longer exists in orders.' in gone
    profiled = get(client, case.id, f"nodes/{nid}/profile", at=sid)
    assert profiled["rows"] == profiled["total"] == 40 and [column["name"] for column in profiled["columns"]] == HEADER
    assert [column["name"] for column in get(client, case.id, f"nodes/{nid}/profile")["columns"]] == seen[-1][1]["names"]


def test_a_step_that_is_not_there_is_a_404(case, client, chain):
    nid, _ = chain
    other = add_table(case, "other", ["a"], [["1"]])
    foreign = add_step(case, other, "rename", map={"a": "b"})
    for at in ("s999", "nonsense", foreign):
        assert "step no longer exists" in refused(ask(client, case.id, f"nodes/{nid}/rows", at=at), 404)
        assert "step no longer exists" in refused(ask(client, case.id, f"nodes/{nid}/profile", at=at), 404)
    assert "table no longer exists" in refused(ask(client, case.id, "nodes/n999/rows"), 404)
    assert "table no longer exists" in refused(ask(client, case.id, "nodes/n999/values", col="a"), 404)
    assert refused(ask(client, "c_nothere1", f"nodes/{nid}/rows"), 404)


def test_a_step_that_is_switched_off_shows_the_table_before_it(case, chain):
    nid, seen = chain
    (filter_step, _), (before, shot) = seen[3], seen[2]
    steps.update_step(case, nid, filter_step, enabled=False)
    found = rows.page(case, nid, at=filter_step, limit=1000)
    assert found["rows"] == shot["rows"] == rows.page(case, nid, at=before, limit=1000)["rows"]
    assert rows.page(case, nid)["total"] > len(seen[-1][1]["rows"])  # the latest table follows the switch too


def test_cells_typed_by_hand_are_marked_under_the_name_the_column_has_now(case, chain):
    nid, seen = chain
    step_ids = [sid for sid, _ in seen]
    edited = {sid: rows.page(case, nid, at=sid, limit=1000)["edited"] for sid in step_ids}
    assert edited[step_ids[0]] == edited[step_ids[1]] == {}  # before anything was typed
    assert edited[step_ids[2]] == {"3": ["city"], "9": ["units"]}
    assert edited[step_ids[3]] == {"9": ["units"]}  # row 3 has no units left after the filter... and is gone with it
    assert edited[step_ids[4]] == {"9": ["units"]}
    assert edited[step_ids[5]] == {"9": ["qty"]}  # renamed since: the mark follows the column
    assert edited[step_ids[6]] == {"9": ["place", "qty"], "5": ["total"]}
    assert rows.page(case, nid, at=step_ids[6], sort=[{"col": "id", "dir": "desc"}], limit=1000)["edited"] == edited[step_ids[6]]
    kept = {line[0] for line in seen[-1][1]["rows"]}
    assert rows.page(case, nid)["edited"] == {rid: names for rid, names in edited[step_ids[6]].items() if rid in kept}
    assert rows.page(case, nid, filter={"col": "__rid", "op": "=", "value": "nobody"})["edited"] == {}


def test_a_mark_goes_when_its_column_goes_or_is_calculated_anew(case):
    nid = add_table(case, "t", ["a", "b", "c"], [["1", "x", "p"], ["2", "y", "q"]], {"a": "int"})
    steps.apply_edits(case, nid, [{"rid": "2", "col": "a", "value": "5"}, {"rid": "2", "col": "b", "value": "z"}, {"rid": "3", "col": "c", "value": "r"}])
    assert rows.page(case, nid)["edited"] == {"2": ["a", "b"], "3": ["c"]}
    add_step(case, nid, "formula", name="B", expr="upper(c)")  # written over: no longer what was typed
    assert rows.page(case, nid)["edited"] == {"2": ["a"], "3": ["c"]}
    add_step(case, nid, "rename", map={"a": "  first   number "})
    assert rows.page(case, nid)["edited"] == {"2": ["first number"], "3": ["c"]}
    add_step(case, nid, "keep_columns", cols=["first number", "b"])
    assert rows.page(case, nid)["edited"] == {"2": ["first number"]}
    add_step(case, nid, "drop_columns", cols=["FIRST NUMBER"])
    assert rows.page(case, nid)["edited"] == {}


def test_an_edit_step_that_did_not_run_marks_nothing(case):
    nid = add_table(case, "t", ["a", "b"], [["1", "x"], ["2", "y"]], {"a": "int"})
    edit = steps.apply_edits(case, nid, [{"rid": "2", "col": "b", "value": "typed"}])["step_id"]
    assert rows.page(case, nid)["edited"] == {"2": ["b"]}
    steps.update_step(case, nid, edit, enabled=False)
    assert rows.page(case, nid)["edited"] == {} and rows.page(case, nid)["rows"][0][2] == "x"
    steps.update_step(case, nid, edit, enabled=True)
    steps.add_step(case, nid, "drop_columns", {"cols": ["b"]}, at=1)  # the edit, now later in the chain, has lost its column
    assert status(case, nid)["status"] == "error" and status(case, nid)["error"]["step_id"] == edit
    found = rows.page(case, nid)
    assert [column["name"] for column in found["columns"]] == ["a"] and found["total"] == 2 and found["edited"] == {}
    assert rows.page(case, nid, at=edit)["rows"] == found["rows"]  # the table stops before the step that fails


def test_an_edit_whose_row_is_gone_is_simply_not_on_any_page(case):
    nid = add_table(case, "t", ["a"], [["1"], ["2"], ["3"]], {"a": "int"})
    steps.add_step(case, nid, "edit_cells", {"edits": [{"rid": "2", "col": "a", "value": 7}, {"rid": "77", "col": "a", "value": 1}]})
    assert rows.page(case, nid)["edited"] == {"2": ["a"]}
    assert engine.effects(case, nid)[case.recipe["nodes"][nid]["steps"][-1]["id"]]["not_applied"] == 1
