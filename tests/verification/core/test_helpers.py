"""tests/helpers.py: what later test suites build on must itself be right."""

import time
from datetime import date

from app import cases
from app.config import settings
from app.errors import Cancelled
from tests.helpers import SLOW_SQL, Background, add_step, add_table, column, make_case, names, rids, status, table, wait_for_lane


def test_every_test_gets_its_own_data_folder(data_dir, case, tmp_path):
    assert settings.DATA_DIR == data_dir == tmp_path / "data"
    assert case.dir.parent == data_dir / "cases" and cases.get(case.id) is case


def test_make_case_opens_a_case_under_the_given_folder(tmp_path):
    made = make_case(tmp_path / "elsewhere", name="Mine")
    assert made.name == "Mine" and made.dir.parent == tmp_path / "elsewhere" / "data" / "cases"
    assert cases.get(made.id) is made and made.recipe["nodes"] == {}


def test_add_table_goes_through_the_same_code_as_the_api(case):
    nid = add_table(case, "orders", ["id", "qty", "day"], [["a", "1", "3/9/2026"], ["b", None, None], ["c", 3, "bad"]],
                    types={"qty": "int", "day": {"to": "date", "formats": ["%m/%d/%Y"]}})  # fmt: skip
    node = case.recipe["nodes"][nid]
    assert node["name"] == "orders" and node["kind"] == "source" and node["params"]["file_id"] == "f1"
    assert [(step["op"], step["auto"]) for step in node["steps"]] == [("set_types", True)]
    assert case.files["f1"]["name"] == "orders.csv" and case.files["f1"]["sheets"][0]["rows"] == 4
    assert [entry["label"] for entry in case.log()] == ["Added table orders", "orders: Cast type: qty to integer, day to date"]
    assert table(case, nid) == [("a", 1, date(2026, 3, 9)), ("b", None, None), ("c", 3, None)]
    assert table(case, nid, "qty", "id") == [(1, "a"), (None, "b"), (3, "c")]
    assert column(case, nid, "id") == ["a", "b", "c"] and rids(case, nid) == ["2", "3", "4"]
    found = status(case, nid)
    assert found["status"] == "ok" and found["rows"] == 3 and [c["family"] for c in found["columns"]] == ["text", "int", "date"]
    plain = add_table(case, "plain", ["a"], [])
    assert case.recipe["nodes"][plain]["steps"] == [] and table(case, plain) == []


def test_add_step_takes_the_settings_as_keywords(case):
    nid = add_table(case, "t", ["n"], [["3"], ["1"], ["2"]], types={"n": "int"})
    sid = add_step(case, nid, "sort", by=[{"col": "n", "dir": "desc"}])
    assert case.recipe["nodes"][nid]["steps"][-1] == {"id": sid, "op": "sort", "params": {"by": [{"col": "n", "dir": "desc"}]}, "auto": False, "enabled": True}
    assert column(case, nid, "n") == [3, 2, 1]


def test_the_client_passes_the_local_only_checks_and_sees_the_same_cases(client, case):
    assert client.get("/api/health").json()["ok"] is True
    listed = client.get("/api/cases").json()["cases"]
    assert [entry["id"] for entry in listed] == [case.id]
    made = client.post("/api/cases", json={"name": "From the API"}).json()["case"]
    assert cases.get(made["id"]).name == "From the API"


def test_names_lists_the_visible_columns_in_order(case):
    nid = add_table(case, "t", ["b", "a", 'we"ird'], [["1", "2", "3"]])
    assert names(case, nid) == ["b", "a", 'we"ird']


def test_background_keeps_the_result_or_the_error_and_the_time(case):
    fine = Background(lambda: case.query("SELECT 41 + 1")[1]).done()
    assert fine.result == [(42,)] and fine.error is None and 0 <= fine.seconds < 5
    failed = Background(lambda: 1 / 0).done()
    assert failed.result is None and isinstance(failed.error, ZeroDivisionError)


def test_the_slow_query_is_slow_until_it_is_stopped(case):
    older = Background(lambda: case.query(SLOW_SQL, lane="grid"))
    wait_for_lane(case, "grid")
    assert older.is_alive()
    time.sleep(1.0)
    assert older.is_alive()  # still at it: it would run for more than ten seconds
    case.query("SELECT 1", lane="grid")
    assert isinstance(older.done().error, Cancelled) and older.seconds < 6
