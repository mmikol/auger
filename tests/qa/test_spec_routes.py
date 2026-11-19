"""QA: docs/SPEC.md against the running app. Every route SPEC names in its API sections (4, 13, 14)
exists; every route the app answers is named in SPEC.md or, one line each, in docs/API_ADDITIONS.md."""

from __future__ import annotations

import re

from tests.qa import routes
from tests.qa.routes import ADDITIONS, SPEC, app_routes, mentioned, normal, spec_sections


def test_the_reader_understands_how_spec_writes_routes():
    text = (
        "| GET `/api/health` | | ok |\n| POST `C/undo`, `C/redo` | | state |\n| GET/PUT `C/docs/{name}` | name |\n"
        "| DELETE `C/nodes/{nid}?cascade=0\\|1` | |\n- `POST C/charts/{id}/refresh` redraws; `GET C/search?q=&limit=8`.\n| PATCH `C` | `{\"name\"}` |\n"
        "A sentence that says GET the file and POST it back names no route.\n"
    )
    assert mentioned(text) == {
        "GET /api/health", "POST /api/cases/{}/undo", "POST /api/cases/{}/redo", "GET /api/cases/{}/docs/{}", "PUT /api/cases/{}/docs/{}",
        "DELETE /api/cases/{}/nodes/{}", "POST /api/cases/{}/charts/{}/refresh", "GET /api/cases/{}/search", "PATCH /api/cases/{}",
    }  # fmt: skip
    assert normal("GET", "/api/cases/{case_id}/nodes/{nid}/checks/{check_id}/dismiss") == "GET /api/cases/{}/nodes/{}/checks/{}/dismiss"


def test_every_route_of_the_spec_exists_in_the_app():
    named = mentioned(spec_sections(4, 13, 14))
    assert len(named) >= 55, f"only {len(named)} routes were read from SPEC.md sections 4, 13 and 14"
    assert {"GET /api/selfcheck", "POST /api/cases/{}/pin", "GET /api/cases/{}/deck/view", "POST /api/cases/{}/nodes/{}/layout"} <= named
    assert sorted(named - app_routes()) == []
    everywhere = mentioned(SPEC.read_text(encoding="utf-8"))  # the sections on Explore and the deck name routes too
    assert sorted(everywhere - app_routes()) == []


def test_every_route_of_the_app_is_written_down():
    in_spec = mentioned(SPEC.read_text(encoding="utf-8"))
    new_routes = ADDITIONS.read_text(encoding="utf-8").split("\nAnswers that changed shape", 1)[0]  # the list of routes; the rest is about answers
    lines = [line for line in new_routes.splitlines() if line.startswith("- ")]
    starts = [re.match(r"- (GET|POST|PUT|PATCH|DELETE) `(C[^`]*|/api[^`]*)` - ", line) for line in lines]
    assert lines and all(starts), "each line of the list starts with one route: - METHOD `path` - what it does"
    added = {normal(start[1], start[2]) for start in starts}
    app = app_routes()
    assert len(app) >= 68 and len(added) == len(lines)
    assert sorted(app - in_spec - added) == [], "routes the app answers that no document names"
    assert sorted(added - app) == [], "API_ADDITIONS.md names routes the app does not have"
    assert sorted(added & in_spec) == [], "SPEC.md names these now: take them out of API_ADDITIONS.md"
    for line in lines:
        assert " - " in line and len(line.split(" - ", 1)[1]) > 30, f"say what it does: {line}"


def test_the_routes_answer_over_http(client):
    # the list is read from the app's own table of routes; a few are called to show the table is the truth
    cid = client.post("/api/cases", json={"name": "Routes"}).json()["case"]["id"]
    assert client.get("/api/health").json()["ok"] is True
    assert client.get(f"/api/cases/{cid}/docs/notes").status_code == 200
    assert client.get(f"/api/cases/{cid}/checks/summary").status_code == 200
    assert client.get(f"/api/cases/{cid}/nowhere").status_code == 404
    assert routes.normal("GET", f"/api/cases/{{case_id}}/checks/summary") in app_routes()
