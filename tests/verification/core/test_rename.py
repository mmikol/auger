"""The rename to Auger (SPEC 43, agent rename, 2026-11-18): settings AUGER_<NAME>, with the names from before the rename
(CROSSDOCK_<NAME>) still read; one line at start lists the old names in use; the request header X-Auger, with X-Crossdock
still accepted; raw tables of saved EDAs marked by the old reader still read.

Every expected value here is written out by hand from the rule "the new name first, then the old one".
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from app import setting_names

ROOT = Path(__file__).resolve().parents[3]


def _clean_env(**extra: str) -> dict:
    """This process's environment without any setting of either name, plus `extra`."""
    kept = {key: value for key, value in os.environ.items() if not key.startswith(("AUGER_", "CROSSDOCK_"))}
    return {**kept, **extra}


# ---------------------------------------------------------------- reading a setting by either name


def test_the_new_name_is_read():
    assert setting_names.get("ZOOM", {"AUGER_ZOOM": "7"}) == "7"


def test_the_old_name_is_read_when_the_new_one_is_not_set():
    assert setting_names.get("ZOOM", {"CROSSDOCK_ZOOM": "3"}) == "3"


def test_the_new_name_wins_when_both_are_set():
    assert setting_names.get("ZOOM", {"AUGER_ZOOM": "7", "CROSSDOCK_ZOOM": "3"}) == "7"


@pytest.mark.parametrize("blank", ["", "  ", "\t"])
def test_a_new_name_set_to_nothing_leaves_the_old_one_in_force(blank):
    assert setting_names.get("ZOOM", {"AUGER_ZOOM": blank, "CROSSDOCK_ZOOM": "3"}) == "3"
    assert setting_names.get("ZOOM", {"AUGER_ZOOM": blank}) is None
    assert setting_names.get("ZOOM", {}) is None


def test_a_refusal_names_the_variable_the_value_came_from():
    assert setting_names.said("ZOOM", {"CROSSDOCK_ZOOM": "x"}) == "CROSSDOCK_ZOOM (now AUGER_ZOOM)"
    assert setting_names.said("ZOOM", {"AUGER_ZOOM": "x", "CROSSDOCK_ZOOM": "y"}) == "AUGER_ZOOM"
    assert setting_names.said("ZOOM", {}) == "AUGER_ZOOM"
    assert setting_names.name("ZOOM") == "AUGER_ZOOM"


def test_the_line_lists_every_old_name_in_order_with_its_new_form():
    environ = {"CROSSDOCK_THREADS": "2", "AUGER_THREADS": "3", "CROSSDOCK_DATA": "/x", "HOME": "/h", "AUGER_PORT": "9"}
    assert setting_names.old_names_line(environ) == (
        "Old setting names in use, still read: CROSSDOCK_DATA -> AUGER_DATA, "
        "CROSSDOCK_THREADS -> AUGER_THREADS (not used: AUGER_THREADS is set). Rename them to the new names."
    )
    assert setting_names.old_names_line({"AUGER_DATA": "/x", "HOME": "/h"}) is None
    assert setting_names.old_names_line({}) is None


def test_the_settings_object_reads_either_name(monkeypatch, tmp_path):
    from app import config

    for name in ("DATA", "THREADS", "MEMORY", "PY_SECONDS"):
        monkeypatch.delenv(f"AUGER_{name}", raising=False)
        monkeypatch.delenv(f"CROSSDOCK_{name}", raising=False)
    monkeypatch.setenv("CROSSDOCK_DATA", str(tmp_path / "old"))
    monkeypatch.setenv("CROSSDOCK_THREADS", "3")
    monkeypatch.setenv("AUGER_MEMORY", "700MB")
    monkeypatch.setenv("CROSSDOCK_MEMORY", "900MB")
    monkeypatch.setenv("CROSSDOCK_PY_SECONDS", "17")
    loaded = config.load()
    assert (loaded.DATA_DIR, loaded.THREADS, loaded.MEMORY, loaded.PY_SECONDS) == ((tmp_path / "old").resolve(), 3, "700MB", 17)
    monkeypatch.setenv("AUGER_DATA", str(tmp_path / "new"))
    assert config.load().DATA_DIR == (tmp_path / "new").resolve()


def test_a_memory_setting_under_the_old_name_is_refused_by_that_name(monkeypatch):
    from app import config

    monkeypatch.delenv("AUGER_MEMORY", raising=False)
    monkeypatch.setenv("CROSSDOCK_MEMORY", "lots")
    with pytest.raises(config.BadSetting) as refused:
        config.load()
    assert str(refused.value).startswith('The memory setting CROSSDOCK_MEMORY (now AUGER_MEMORY) is "lots",')


def _limits(env: dict) -> subprocess.CompletedProcess:
    code = "from app.config import limits; print(limits.HIST_BINS, limits.JOIN_PAIR_SECONDS)"
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60, env=env)


def test_a_limit_is_read_by_its_new_name_its_old_name_and_the_new_wins(tmp_path):
    data = str(tmp_path / "nowhere")
    assert _limits(_clean_env(AUGER_DATA=data, AUGER_HIST_BINS="33")).stdout.split() == ["33", "2.0"]
    assert _limits(_clean_env(AUGER_DATA=data, CROSSDOCK_JOIN_PAIR_SECONDS="4.5")).stdout.split() == ["20", "4.5"]
    both = _clean_env(AUGER_DATA=data, AUGER_HIST_BINS="33", CROSSDOCK_HIST_BINS="44")
    assert _limits(both).stdout.split() == ["33", "2.0"]


def test_a_limit_under_the_old_name_that_cannot_be_used_names_both_names(tmp_path):
    done = _limits(_clean_env(AUGER_DATA=str(tmp_path / "nowhere"), CROSSDOCK_HIST_BINS="1"))
    assert done.returncode != 0
    assert 'The setting CROSSDOCK_HIST_BINS (now AUGER_HIST_BINS) is "1"; it must be a whole number from 2 to 10,000 (bins).' in done.stderr


def test_the_units_file_under_the_old_name_is_read_and_named(monkeypatch, tmp_path):
    from app import units
    from app.errors import UserError

    monkeypatch.delenv("AUGER_UNITS", raising=False)
    monkeypatch.setenv("CROSSDOCK_UNITS", str(tmp_path / "missing.json"))
    with pytest.raises(UserError) as refused:
        units.table()
    assert refused.value.message == f"CROSSDOCK_UNITS (now AUGER_UNITS) ({tmp_path / 'missing.json'}) is not there."
    monkeypatch.setenv("AUGER_UNITS", str(tmp_path / "also-missing.json"))
    with pytest.raises(UserError) as refused:
        units.table()
    assert refused.value.message == f"AUGER_UNITS ({tmp_path / 'also-missing.json'}) is not there."


# ---------------------------------------------------------------- the line at start


def _start(env: dict) -> str:
    """Start the app on a free port with `env`, wait until it answers, stop it; what it wrote to stderr."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        for _ in range(300):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as answer:
                    if answer.status == 200:
                        break
            except OSError:
                assert server.poll() is None, server.stderr.read()
                time.sleep(0.1)
        else:
            pytest.fail("the app did not answer within 30 seconds")
    finally:
        server.terminate()
        _, stderr = server.communicate(timeout=20)
    return stderr


def test_the_app_says_the_old_names_once_at_start(tmp_path):
    env = _clean_env(CROSSDOCK_DATA=str(tmp_path / "data"), CROSSDOCK_THREADS="2", AUGER_THREADS="1", AUGER_MEMORY="1GB")
    said = [line for line in _start(env).splitlines() if "setting names" in line]
    assert said == [
        "Old setting names in use, still read: CROSSDOCK_DATA -> AUGER_DATA, "
        "CROSSDOCK_THREADS -> AUGER_THREADS (not used: AUGER_THREADS is set). Rename them to the new names."
    ]


def test_the_app_says_nothing_of_old_names_when_none_is_set(tmp_path):
    env = _clean_env(AUGER_DATA=str(tmp_path / "data"), AUGER_THREADS="1", AUGER_MEMORY="1GB")
    assert "setting names" not in _start(env)


# ---------------------------------------------------------------- the header a change carries


@pytest.mark.parametrize("header", ["X-Auger", "x-auger", "X-Crossdock", "x-crossdock"])
def test_a_change_with_either_header_is_taken(data_dir, header):
    from app.main import app

    plain = TestClient(app, base_url="http://localhost")
    made = plain.post("/api/cases", json={"name": f"Kasse {header}"}, headers={header: "1"})
    assert made.status_code == 200 and made.json()["case"]["name"] == f"Kasse {header}"


@pytest.mark.parametrize("headers", [{}, {"X-Auger": "true"}, {"X-Crossdock": "yes"}, {"X-Augur": "1"}])
def test_a_change_without_the_header_set_to_1_is_refused(data_dir, headers):
    from app.main import app

    plain = TestClient(app, base_url="http://localhost")
    answer = plain.post("/api/cases", json={"name": "x"}, headers=headers)
    assert answer.status_code == 403 and answer.json()["error"]["message"] == "That request did not come from the Auger page."
    assert plain.get("/api/cases").json()["cases"] == []


# ---------------------------------------------------------------- a saved EDA's raw table marked by the old reader


@pytest.mark.parametrize("mark, expected", [
    ("auger.readers", ([2, 5, 6], [[1, 2, 1, 3]])),
    ("crossdock.readers", ([2, 5, 6], [[1, 2, 1, 3]])),
    ("someone.else", ([1, 2, 3], [])),
])  # fmt: skip
def test_a_raw_tables_note_is_read_under_the_new_and_the_old_mark(mark, expected):
    from app import readers

    con = duckdb.connect(":memory:")
    try:
        con.execute('CREATE SCHEMA "raw"; CREATE TABLE "raw"."f1" (c1 VARCHAR, c2 VARCHAR, c3 VARCHAR)')
        note = json.dumps({"by": mark, "cols": [2, 5, 6], "merges": [[1, 2, 1, 3]]})
        con.execute(f"""COMMENT ON TABLE "raw"."f1" IS '{note}'""")
        assert readers._notes(con, '"raw"."f1"', 3) == expected
    finally:
        con.close()


def test_a_raw_table_written_now_carries_the_new_mark():
    from app import readers

    con = duckdb.connect(":memory:")
    try:
        con.execute("CREATE TABLE t (c1 VARCHAR, c2 VARCHAR)")
        readers._keep_notes(con, "t", [3, 4], [])
        comment = con.execute("SELECT comment FROM duckdb_tables() WHERE table_name = 't'").fetchone()[0]
        assert json.loads(comment)["by"] == "auger.readers"
    finally:
        con.close()
