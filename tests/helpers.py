"""Helpers for the test suite.

Fixtures (available in every test under tests/ without importing, through tests/conftest.py):

    data_dir   the temporary DATA_DIR of this test. Every test gets its own automatically, and the
               cases it opened are closed afterwards, so no test ever touches ./data.
    case       an empty, open Case in that DATA_DIR.
    client     a fastapi TestClient for the whole app. It is addressed to http://localhost and
               sends the X-Auger header, so it passes the local-only checks; open the same
               cases in-process with `cases.get(case_id)`.

Functions (`from tests.helpers import add_table, table, ...`):

    make_case(tmp_path, name="Test case") -> Case
        A new case stored under tmp_path / "data" (DATA_DIR is pointed there for the test).
    add_table(case, name, header, rows, types=None) -> node id
        A source table. Registers the rows as a file through ingest.load_rows, adds the source
        node through nodes.add_node (the code path the API uses) and, with `types`, a set_types
        step, e.g. types={"units": "int", "ship_date": {"to": "date", "formats": ["%m/%d/%Y"]}}.
        Cells are text or None; other values are turned into text.
    add_step(case, nid, op, **params) -> step id
        steps.add_step with the params as keywords: add_step(case, n, "filter", where={...}).
    table(case, nid, *columns) -> list[tuple]
        The node's rows in display order: all visible columns, or just the named ones.
    column(case, nid, name) -> list
        One column of the node in display order.
    rids(case, nid) -> list[str]
        The hidden row identities (__rid) in display order.
    status(case, nid) -> dict
        The node's status object (engine.node_status): status, rows, columns, error, ...
    names(case, nid) -> list[str]
        The names of the node's visible columns, in order.

For tests of lanes (a newer request on a lane stops the older one; `Case.query(sql, params, lane)`,
`with case.db(lane) as cur`, the X-Lane header read by `app.api.request_lane`):

    SLOW_SQL
        A query that runs for more than ten seconds unless it is stopped, and stops within
        milliseconds when it is: a cancel that does not work shows as a slow, failing test.
    Background(fn) -> the call, already started in a thread
        .done(timeout=30) waits for it and returns it; then .result is what fn returned, .error
        what it raised (errors.Cancelled for a call that was replaced) and .seconds how long it ran.
    wait_for_lane(case, lane)
        Returns once a call on the lane holds the lock and has started its statement. Start the
        older call with Background, wait with this, then make the newer call:

            older = Background(lambda: client.get(path, headers={"X-Lane": "grid"}))
            wait_for_lane(cases.get(cid), "grid")
            assert client.get(path, headers={"X-Lane": "grid"}).status_code == 200
            assert older.done().result.status_code == 499

Nothing is needed for X-Rev in tests: a client that sends no X-Rev header is never refused as
stale. To test a stale window, send headers={"X-Rev": "<an older rev>"} and expect 409 with
error code "stale".
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

import pytest
from fastapi.testclient import TestClient

from app import cases, engine, ingest, nodes, steps
from app.case import Case
from app.config import settings
from app.sqlutil import ORD, RID, qi


@pytest.fixture(autouse=True)
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    folder = tmp_path / "data"
    monkeypatch.setattr(settings, "DATA_DIR", folder)
    yield folder
    cases.close_all()


@pytest.fixture
def case(data_dir: Path) -> Case:
    return cases.create("Test case")


@pytest.fixture
def client(data_dir: Path) -> TestClient:
    from app.main import app

    return TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})


def make_case(tmp_path: Path, name: str = "Test case") -> Case:
    settings.DATA_DIR = Path(tmp_path) / "data"
    return cases.create(name)


def add_table(
    case: Case, name: str, header: Sequence[str], rows: Sequence[Sequence[Any]], types: dict | None = None
) -> str:
    file_id = ingest.load_rows(case, f"{name}.csv", [list(header), *(list(row) for row in rows)])
    params = {"file_id": file_id, "sheet": 0, "header_row": 1, "first_row": 2, "last_row": None}
    nid = nodes.add_node(case, "source", [], {**params, "columns": list(header)}, name=name)
    if types:
        steps.add_step(case, nid, "set_types", {"columns": types}, auto=True)
    return nid


def add_step(case: Case, nid: str, op: str, **params: Any) -> str:
    return steps.add_step(case, nid, op, params)


def table(case: Case, nid: str, *columns: str) -> list[tuple]:
    picked = ", ".join(qi(name) for name in columns) if columns else f"* EXCLUDE ({RID}, {ORD})"
    return case.query(f"SELECT {picked} FROM {engine.ensure(case, nid)} ORDER BY {ORD}")[1]


def column(case: Case, nid: str, name: str) -> list:
    return [row[0] for row in table(case, nid, name)]


def rids(case: Case, nid: str) -> list[str]:
    return [row[0] for row in case.query(f"SELECT {RID} FROM {engine.ensure(case, nid)} ORDER BY {ORD}")[1]]


def status(case: Case, nid: str) -> dict:
    return engine.node_status(case, nid)


def names(case: Case, nid: str) -> list[str]:
    return [found["name"] for found in engine.columns(case, nid)]


SLOW_SQL = "SELECT count(*) FROM range(60000) a, range(60000) b WHERE (a.range * 31 + b.range) % 1000003 = 7"


class Background(threading.Thread):
    """fn() running in a thread; keeps what it returned or raised and how long it took."""

    def __init__(self, fn: Callable[[], Any]) -> None:
        super().__init__(daemon=True)
        self.fn, self.result, self.error, self.seconds = fn, None, None, None
        self.start()

    def run(self) -> None:
        started = time.monotonic()
        try:
            self.result = self.fn()
        except BaseException as exc:  # noqa: BLE001 - the test looks at whatever came out
            self.error = exc
        self.seconds = time.monotonic() - started

    def done(self, timeout: float = 30.0) -> "Background":
        self.join(timeout)
        assert not self.is_alive(), "the call never ended"
        return self


def wait_for_lane(case: Case, lane: str, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        call = case._lanes.get(lane)
        if call is not None and call.cursors:
            time.sleep(0.2)  # let the statement start
            return
        time.sleep(0.01)
    raise AssertionError(f"no call started on the lane {lane}")
