"""X-Rev (SPEC 13): a change made against an older revision of a case is answered 409 "stale" and
changes nothing - on every route under /api/cases/{case_id}, also ones added later, with no help
from them. GET ignores the header; saving a document never makes anyone stale."""

import re
import sys
import threading
import time
import types

import pytest
from fastapi import APIRouter, Body
from fastapi.testclient import TestClient

import app.main as main
from app import cases, nodes, steps
from app.api import state_response
from app.case import Seen, seen_rev
from app.errors import UserError
from tests.helpers import add_table

SHIPMENTS = [["S1", "Kestrel", "5"], ["S2", "Summit", "7"]]
SORT = {"op": "sort", "params": {"by": [{"col": "units"}]}}


@pytest.fixture
def cid(client) -> str:
    return client.post("/api/cases", json={"name": "Two windows"}).json()["case"]["id"]


@pytest.fixture
def base(cid) -> str:
    return f"/api/cases/{cid}"


@pytest.fixture
def nid(cid) -> str:
    return add_table(cases.get(cid), "shipments", ["id", "carrier", "units"], SHIPMENTS, types={"units": "int"})


def rev(client, base) -> int:
    return client.get(f"{base}/state").json()["rev"]


def snapshot(cid) -> tuple:
    """Everything a refused change must leave alone."""
    case = cases.get(cid)
    return case.rev, case.recipe, case.files, case.name, case.log(), case.history_info()


def stale(response, current: int) -> None:
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "stale" and error["rev"] == current and error["message"] and error["hint"]


# ---------------------------------------------------------------- the rule


def test_a_change_made_against_the_current_revision_lands(client, base, nid):
    seen = rev(client, base)
    answer = client.post(f"{base}/nodes/{nid}/steps", json=SORT, headers={"X-Rev": str(seen)})
    assert answer.status_code == 200 and answer.json()["rev"] > seen
    again = client.post(f"{base}/nodes/{nid}/steps", json=SORT, headers={"X-Rev": str(answer.json()["rev"])})
    assert again.status_code == 200  # the answer carries the revision to send next


def test_a_change_made_against_an_older_revision_is_refused_and_changes_nothing(client, base, cid, nid):
    seen = rev(client, base)
    client.post(f"{base}/nodes/{nid}/steps", json=SORT)  # another window moved the case on
    before = snapshot(cid)
    answer = client.post(f"{base}/nodes/{nid}/steps", json={"op": "sort", "params": {"by": [{"col": "id"}]}}, headers={"X-Rev": str(seen)})
    stale(answer, before[0])
    assert snapshot(cid) == before
    assert list(answer.json()) == ["error"]  # no state in a refusal: the window loads it afresh


def test_a_change_without_the_header_is_not_checked(client, base, nid):
    client.post(f"{base}/nodes/{nid}/steps", json=SORT)
    assert client.post(f"{base}/nodes/{nid}/steps", json=SORT).status_code == 200


def test_reading_ignores_the_header(client, base, nid):
    client.post(f"{base}/nodes/{nid}/steps", json=SORT)
    for value in ("0", "999", "nonsense", ""):
        for path in ("/state", "/log", "/docs/notes", f"/nodes/{nid}/steps/effects", "/export.zip"):
            assert client.get(f"{base}{path}", headers={"X-Rev": value}).status_code == 200


@pytest.mark.parametrize("value", ["abc", "-1", "1.0", "", " ", "1e0", "0x1", "٣".encode(), "1 2", "+1", "1_0"])
def test_a_header_that_is_not_the_current_revision_is_stale_however_it_is_written(client, base, cid, nid, value):
    before = snapshot(cid)
    stale(client.post(f"{base}/nodes/{nid}/steps", json=SORT, headers={"X-Rev": value}), before[0])
    assert snapshot(cid) == before


def test_the_current_revision_may_be_padded_with_spaces(client, base, nid):
    assert client.post(f"{base}/nodes/{nid}/steps", json=SORT, headers={"X-Rev": f" {rev(client, base)} "}).status_code == 200


def test_a_case_that_does_not_exist_is_not_found_rather_than_stale(client):
    answer = client.post("/api/cases/c_notthere/undo", headers={"X-Rev": "3"})
    assert answer.status_code == 404 and answer.json()["error"]["code"] == "not_found"


def test_routes_outside_a_case_ignore_the_header(client, cid):
    made = client.post("/api/cases", json={"name": "Another"}, headers={"X-Rev": "999"})
    assert made.status_code == 200 and made.json()["case"]["name"] == "Another"


# ---------------------------------------------------------------- every route, also the ones added later


def all_routes(routes) -> list:
    """Every route with a path and methods, also the ones inside included routers."""
    found = []
    for route in routes:
        inner = getattr(route, "original_router", None)  # how this FastAPI keeps an included router
        if inner is not None:
            found += all_routes(inner.routes)
        elif getattr(route, "methods", None):
            found.append(route)
    return found


def changing_routes(app) -> list[tuple[str, str]]:
    """(method, path template) of every route under a case that is not a GET."""
    found = []
    for route in all_routes(app.routes):
        if route.path == "/api/cases/{case_id}" or route.path.startswith("/api/cases/{case_id}/"):
            found += [(method, route.path) for method in sorted(route.methods - {"GET", "HEAD"})]
    return found


def test_every_changing_route_under_a_case_refuses_an_old_revision(client, base, cid, nid):
    """Whatever routers exist when this runs, also those of other modules: none needs to be named here."""
    routes = changing_routes(main.app)
    assert len(routes) >= 14 and ("PATCH", "/api/cases/{case_id}") in routes and ("DELETE", "/api/cases/{case_id}") in routes
    client.post(f"{base}/nodes/{nid}/steps", json=SORT)
    before = snapshot(cid)
    checked = 0
    for method, template in routes:
        path = template.replace("{case_id}", cid).replace("{nid}", nid).replace("/docs/{name}", "/docs/notes")
        path = re.sub(r"\{[^}]*\}", "anything", path)  # a stale change is refused before its address is even read
        answer = client.request(method, path, json={}, headers={"X-Rev": "0"})
        if template.endswith("/docs/{name}"):
            assert answer.status_code == 200  # saving a document is exempt
            continue
        stale(answer, before[0])
        checked += 1
    assert checked == len(routes) - 1 and snapshot(cid) == before
    assert cases.get(cid).dir.is_dir()  # the DELETE was refused too


def test_a_route_added_later_is_covered_without_doing_anything(monkeypatch, data_dir):
    """As another builder would write it: no mention of revisions anywhere."""
    calls = []
    router = APIRouter(prefix="/api/cases/{case_id}")

    @router.post("/files")
    def add_files(case_id: str, body: dict = Body(...)):
        calls.append(body)
        case = cases.get(case_id)
        nid = add_table(case, body["name"], ["a"], [["1"]], types={"a": "int"})  # several saved changes in one request
        return state_response(case, added=[nid])

    monkeypatch.setitem(sys.modules, "app.api.files", types.SimpleNamespace(router=router))
    client = TestClient(main.create_app(), base_url="http://localhost", headers={"X-Auger": "1"})
    cid = client.post("/api/cases", json={"name": "Later"}).json()["case"]["id"]
    first = client.post(f"/api/cases/{cid}/files", json={"name": "one"}, headers={"X-Rev": "0"})
    assert first.status_code == 200 and first.json()["rev"] >= 3  # its own changes did not make it stale half way
    before = snapshot(cid)
    stale(client.post(f"/api/cases/{cid}/files", json={"name": "two"}, headers={"X-Rev": "0"}), before[0])
    assert calls == [{"name": "one"}] and snapshot(cid) == before  # the handler never ran
    second = client.post(f"/api/cases/{cid}/files", json={"name": "two"}, headers={"X-Rev": str(first.json()["rev"])})
    assert second.status_code == 200 and len(second.json()["recipe"]["nodes"]) == 2


# ---------------------------------------------------------------- documents


@pytest.mark.parametrize("name", ["notes", "ui", "charts", "deck"])
def test_saving_a_document_never_makes_a_window_stale(client, base, cid, nid, name):
    seen = rev(client, base)
    for n in range(3):  # notes typed while the window holds revision `seen`
        assert client.put(f"{base}/docs/{name}", json={"text": f"draft {n}"}).status_code == 200
    assert rev(client, base) == seen
    assert client.post(f"{base}/nodes/{nid}/steps", json=SORT, headers={"X-Rev": str(seen)}).status_code == 200


@pytest.mark.parametrize("name", ["notes", "ui", "charts", "deck"])
def test_a_document_is_saved_whatever_revision_the_window_has_seen(client, base, cid, nid, name):
    seen = rev(client, base)
    client.post(f"{base}/nodes/{nid}/steps", json=SORT)
    answer = client.put(f"{base}/docs/{name}", json={"text": "typed meanwhile"}, headers={"X-Rev": str(seen)})
    assert answer.status_code == 200 and client.get(f"{base}/docs/{name}").json() == {"text": "typed meanwhile"}
    assert client.put(f"{base}/docs/{name}", json={"text": "again"}, headers={"X-Rev": "nonsense"}).status_code == 200


# ---------------------------------------------------------------- the other changing calls of the core


def test_renaming_and_deleting_a_case_are_checked(client, base, cid, nid):
    seen = rev(client, base)
    renamed = client.patch(base, json={"name": "Renamed"}, headers={"X-Rev": str(seen)})
    assert renamed.status_code == 200 and rev(client, base) == seen + 1
    stale(client.patch(base, json={"name": "Again"}, headers={"X-Rev": str(seen)}), seen + 1)
    stale(client.delete(base, headers={"X-Rev": str(seen)}), seen + 1)
    assert cases.get(cid).name == "Renamed"
    assert client.delete(base, headers={"X-Rev": str(seen + 1)}).status_code == 200
    assert client.get(f"{base}/state").status_code == 404


def test_undo_and_redo_are_checked(client, base, cid, nid):
    client.post(f"{base}/nodes/{nid}/steps", json=SORT)
    seen = rev(client, base)
    undone = client.post(f"{base}/undo", headers={"X-Rev": str(seen)})
    assert undone.status_code == 200 and undone.json()["rev"] == seen + 1
    stale(client.post(f"{base}/redo", headers={"X-Rev": str(seen)}), seen + 1)
    assert cases.get(cid).history_info()["can_redo"] is True
    assert client.post(f"{base}/redo", headers={"X-Rev": str(seen + 1)}).status_code == 200


def test_a_refused_change_made_against_the_current_revision_leaves_it_current(client, base, cid, nid):
    seen = rev(client, base)
    bad = client.post(f"{base}/nodes/{nid}/steps", json={"op": "sort", "params": {"by": [{"col": "nope"}]}}, headers={"X-Rev": str(seen)})
    assert bad.status_code == 400 and rev(client, base) == seen
    assert client.post(f"{base}/nodes/{nid}/steps", json=SORT, headers={"X-Rev": str(seen)}).status_code == 200


# ---------------------------------------------------------------- two changes at once


def test_of_two_changes_made_at_once_against_the_same_revision_one_lands(client, base, cid, nid):
    """Both pass the check in front of the handlers; the case itself lets only the first one save."""
    case = cases.get(cid)
    seen = rev(client, base)
    answers = []

    def change(column: str) -> None:
        own = TestClient(main.app, base_url="http://localhost", headers={"X-Auger": "1"})
        body = {"op": "sort", "params": {"by": [{"col": column}]}}
        answers.append(own.post(f"{base}/nodes/{nid}/steps", json=body, headers={"X-Rev": str(seen)}))

    with case.lock:  # hold both inside their handlers, past the first check
        threads = [threading.Thread(target=change, args=(column,)) for column in ("id", "units")]
        for thread in threads:
            thread.start()
        time.sleep(0.5)
        assert answers == [] and case.rev == seen
    for thread in threads:
        thread.join(30)
    codes = sorted(answer.status_code for answer in answers)
    assert codes == [200, 409]
    refused = next(answer for answer in answers if answer.status_code == 409)
    stale(refused, seen + 1)
    assert case.rev == seen + 1 and len(case.recipe["nodes"][nid]["steps"]) == 2  # the types step and one sort


# ---------------------------------------------------------------- the case itself, and the registry


def test_the_case_refuses_a_stale_change_before_anything_is_written(case):
    nid = add_table(case, "t", ["a"], [["1"]])
    token = seen_rev.set(Seen(case.id, case.rev - 1))
    try:
        before = (case.rev, case.recipe, case.files, case.log())
        for change in (
            lambda: steps.add_step(case, nid, "sort", {"by": [{"col": "a"}]}),
            lambda: nodes.update_node(case, nid, {"pos": {"x": 1, "y": 2}}),
            lambda: case.undo(),
            lambda: case.rename("Other"),
            lambda: case.update_files(lambda registry: registry["files"].clear()),
        ):
            with pytest.raises(UserError) as caught:
                change()
            assert (caught.value.code, caught.value.status, caught.value.extra) == ("stale", 409, {"rev": case.rev})
        assert (case.rev, case.recipe, case.files, case.log()) == before
        case.put_doc("notes", {"text": "still saved"})  # documents are exempt
        assert case.get_doc("notes") == {"text": "still saved"}
    finally:
        seen_rev.reset(token)


def test_a_request_keeps_up_with_its_own_changes_and_other_cases_are_not_its_business(case):
    other = cases.create("Another")
    token = seen_rev.set(Seen(case.id, case.rev))
    try:
        nid = add_table(case, "t", ["a"], [["1"]], types={"a": "int"})  # three saved changes
        steps.add_step(case, nid, "sort", {"by": [{"col": "a"}]})
        assert seen_rev.get().rev == case.rev
        add_table(other, "t", ["a"], [["1"]])  # a case the request said nothing about
        assert other.rev > 0
    finally:
        seen_rev.reset(token)


def test_rev_of_answers_without_opening_anything(case):
    add_table(case, "t", ["a"], [["1"]])
    assert cases.rev_of(case.id) == case.rev > 0
    cases.close_all()
    assert cases.rev_of(case.id) == case.rev and cases._cases == {}  # read from case.json; nothing was opened
    assert cases.rev_of("c_notthere") is None and cases.rev_of("../etc") is None and cases.rev_of("") is None
