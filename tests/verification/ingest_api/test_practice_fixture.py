"""tests/fixtures/practice.py: the practice EDA made through the HTTP API (the replacement of the removed
POST /api/cases/sample and cases.create_sample()). Expected numbers come from the fixture files
themselves (rows counted here with the csv module) and from truth.json, not from the app."""

from __future__ import annotations

import csv
import io
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from app import cases
from tests.fixtures import practice
from tests.verification.ingest_api.test_ingest_kit import drop, new_case

ROOT = Path(__file__).resolve().parents[3]


def _csv_rows(name: str) -> int:
    """Data rows of a fixture CSV: less the header and a last row that sums the others (its first cell
    "TOTAL", the rest blank or sums), which the reader drops by its arithmetic."""
    with open(practice.FOLDER / name, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))[1:]
    return len(rows) - (1 if rows and rows[-1][0] == "TOTAL" and rows[-1][1] == "" else 0)


def _tables(state: dict) -> dict[str, dict]:
    return {node["name"]: state["nodes"][nid] for nid, node in state["recipe"]["nodes"].items()}


def test_the_fixture_files_are_there_and_none_is_the_answer_key():
    assert [path.name for path in sorted(practice.FOLDER.iterdir()) if path.is_file()] == sorted(
        [*practice.FILES, "PROMPT.txt", "truth.json"])
    assert practice.TRUTH["files"]["shipments.csv"]["rows_in_file"] == _csv_rows("shipments.csv")
    assert "\n" not in practice.prompt_line() and practice.prompt_line().startswith("CASE: Late deliveries")


def test_make_practice_holds_the_four_tables_dropped_in_one_go(client):
    cid = practice.make_practice(client)
    state = client.get(f"/api/cases/{cid}/state?wait=1").json()
    tables = _tables(state)
    assert list(tables) == ["shipments", "lanes", "carriers", "dc_daily"]
    counted = {"shipments": _csv_rows("shipments.csv"), "lanes": _csv_rows("lanes.csv"), "dc_daily": _csv_rows("dc_daily.csv")}
    assert {name: tables[name]["rows"] for name in counted} == counted
    assert tables["carriers"]["rows"] == 4  # carriers.xlsx: four carriers under one header row
    assert all(status["status"] == "ok" for status in tables.values())
    assert [state["files"][fid]["name"] for fid in state["files"]] == list(practice.FILES)
    assert state["history"]["undo_label"] == "Added shipments.csv, lanes.csv, carriers.xlsx, dc_daily.csv"
    assert client.get(f"/api/cases/{cid}/docs/notes").json() == {"ask": practice.prompt_line()}
    listed = client.get("/api/cases").json()["cases"]
    assert [(case["id"], case["name"], case["tables"]) for case in listed] == [(cid, practice.NAME, 4)]


def test_it_is_the_same_as_dropping_the_four_files_by_hand(client):
    made = client.get(f"/api/cases/{practice.make_practice(client, ask=False)}/state?wait=1").json()
    dropped = drop(client, new_case(client), *[practice.FOLDER / name for name in practice.FILES])
    assert made["recipe"] == dropped["recipe"] and made["files"] == dropped["files"]
    assert {nid: s["hash"] for nid, s in made["nodes"].items()} == {nid: s["hash"] for nid, s in dropped["nodes"].items()}


def test_the_answer_key_and_prompt_file_are_not_copied(client):
    cid = practice.make_practice(client)
    folder = cases.get(cid).dir
    kept = sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file())
    assert [name for name in kept if name.startswith("files/")] == [
        "files/f1_shipments.csv", "files/f2_lanes.csv", "files/f3_carriers.xlsx", "files/f4_dc_daily.csv",
    ]  # fmt: skip
    assert not any("truth" in name or "PROMPT" in name for name in kept)


def test_make_practice_case_opens_it_in_process(data_dir):
    case = practice.make_practice_case(ask=False)
    assert case.name == practice.NAME
    assert sorted(path.name for path in (case.dir / "files").iterdir()) == [
        "f1_shipments.csv", "f2_lanes.csv", "f3_carriers.xlsx", "f4_dc_daily.csv"]
    assert data_dir in case.dir.parents


def test_a_refused_file_fails_the_helper_loudly(client, monkeypatch):
    import pytest

    from app import readers
    from app.errors import UserError

    real = readers.load_file

    def breaks_on_lanes(cur, path, name, *args, **kwargs):
        if name == "lanes.csv":
            raise UserError('"lanes.csv" could not be read.')
        return real(cur, path, name, *args, **kwargs)

    monkeypatch.setattr(readers, "load_file", breaks_on_lanes)
    with pytest.raises(AssertionError, match="refused"):
        practice.make_practice(client)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_make_practice_live_against_a_server_of_its_own(tmp_path):
    port = _free_port()
    env = dict(os.environ, AUGER_DATA=str(tmp_path / "data"), AUGER_THREADS="2", AUGER_MEMORY="1GB")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port),
                             "--no-access-log", "--log-level", "warning"], cwd=ROOT, env=env)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(150):
            try:
                urllib.request.urlopen(base + "/api/health", timeout=1)
                break
            except Exception:
                assert proc.poll() is None, "the app exited while starting"
                time.sleep(0.1)
        cid = practice.make_practice_live(base)
        request = urllib.request.Request(f"{base}/api/cases/{cid}/state?wait=1", headers=practice.HEADERS)
        state = json.loads(urllib.request.urlopen(request, timeout=60).read())
        tables = _tables(state)
        assert list(tables) == ["shipments", "lanes", "carriers", "dc_daily"]
        assert tables["shipments"]["rows"] == _csv_rows("shipments.csv")
        assert [state["files"][fid]["name"] for fid in state["files"]] == list(practice.FILES)
        notes = urllib.request.Request(f"{base}/api/cases/{cid}/docs/notes", headers=practice.HEADERS)
        assert json.loads(urllib.request.urlopen(notes, timeout=30).read()) == {"ask": practice.prompt_line()}
        exported = urllib.request.Request(
            f"{base}/api/cases/{cid}/nodes/{next(iter(state['recipe']['nodes']))}/export?format=csv", headers=practice.HEADERS)
        rows = list(csv.DictReader(io.StringIO(urllib.request.urlopen(exported, timeout=60).read().decode("utf-8-sig"))))
        assert len(rows) == _csv_rows("shipments.csv")
    finally:
        proc.terminate()
        proc.wait(timeout=10)
