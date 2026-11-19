"""QA: the tests never read or write the project's own data folder (tests/data_guard.py, tests/conftest.py; agent
settings, 2026-11-18).

This session runs with AUGER_DATA on a temporary folder, set before the app was imported. A run that changes ./data (or
the folder the caller's AUGER_DATA / CROSSDOCK_DATA named) fails at its end with one line per change: shown here by
running pytest on a small project of our own whose "data" folder a test writes into.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

from app import config
from tests import data_guard

REPO = Path(__file__).resolve().parents[2]


def test_this_session_reads_no_data_folder_of_the_project():
    folder = Path(os.environ["AUGER_DATA"])
    assert folder.resolve() != (REPO / "data").resolve()
    assert folder.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    assert config.load().DATA_DIR == folder.resolve()  # what the app reads when it starts
    from tests import conftest

    assert (REPO / "data").resolve() in conftest._GUARD.folders


def test_the_folders_kept_are_the_projects_and_the_ones_the_caller_named(tmp_path):
    repo = tmp_path / "proj"
    named = {"AUGER_DATA": str(tmp_path / "mine"), "CROSSDOCK_DATA": "./data"}
    assert data_guard.protected(repo, named) == [(repo / "data").resolve(), (tmp_path / "mine").resolve()]
    assert data_guard.protected(repo, {"AUGER_DATA": " "}) == [(repo / "data").resolve()]


def test_isolate_points_both_names_at_a_new_folder_only_when_they_are_in_use():
    environ = {"CROSSDOCK_DATA": "/somewhere"}
    folder = data_guard.isolate(environ)
    try:
        assert folder.is_dir() and list(folder.iterdir()) == []
        assert environ == {"AUGER_DATA": str(folder), "CROSSDOCK_DATA": str(folder)}
        alone = {}
        other = data_guard.isolate(alone)
        assert alone == {"AUGER_DATA": str(other)} and other != folder
        other.rmdir()
    finally:
        folder.rmdir()


def test_a_change_of_any_entry_is_found(tmp_path):
    kept = tmp_path / "data"
    (kept / "cases" / "c_1").mkdir(parents=True)
    (kept / "cases" / "c_1" / "case.json").write_text("{}", encoding="utf-8")
    before = data_guard.snapshot([kept, tmp_path / "absent"])
    assert data_guard.changes(before, data_guard.snapshot([kept, tmp_path / "absent"])) == []
    (kept / "cases" / "c_1" / "case.json").write_text('{"name": "Δοκιμή"}', encoding="utf-8")
    (kept / "cases" / "c_2").mkdir()
    (tmp_path / "absent").mkdir()
    found = data_guard.changes(before, data_guard.snapshot([kept, tmp_path / "absent"]))
    assert f"added: {kept / 'cases' / 'c_2'}" in found
    assert f"changed: {kept / 'cases' / 'c_1' / 'case.json'}" in found
    assert f"changed: {tmp_path / 'absent'}" in found  # it did not exist before
    assert f"changed: {kept / 'cases'}" in found  # the folder that got a new entry


CONFTEST = """
import sys
sys.path.insert(0, {repo!r})
from pathlib import Path
from tests import data_guard

_GUARD = data_guard.Guard(data_guard.protected(Path(__file__).resolve().parent))
_GUARD.temporary = data_guard.isolate()


def pytest_sessionfinish(session, exitstatus):
    _GUARD.finish(session)
"""


def _run(project: Path) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if key not in ("AUGER_DATA", "CROSSDOCK_DATA")}
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-c", os.devnull, "--rootdir", str(project), str(project)],
        cwd=project, env=env, capture_output=True, text=True, timeout=120,
    )  # fmt: skip


def test_a_run_that_writes_into_the_data_folder_fails_and_names_what_changed(tmp_path):
    project = tmp_path / "proj"
    (project / "data").mkdir(parents=True)
    (project / "conftest.py").write_text(CONFTEST.format(repo=str(REPO)), encoding="utf-8")
    (project / "test_quiet.py").write_text(textwrap.dedent("""
        import os
        from pathlib import Path

        def test_reads_its_own_folder():
            assert Path(os.environ["AUGER_DATA"]).is_dir()
            assert Path(os.environ["AUGER_DATA"]) != Path(__file__).parent / "data"
    """), encoding="utf-8")
    quiet = _run(project)
    assert quiet.returncode == 0, quiet.stdout + quiet.stderr
    assert "changed the data folder" not in quiet.stdout

    (project / "test_writes.py").write_text(textwrap.dedent("""
        from pathlib import Path

        def test_writes_where_it_should_not():
            (Path(__file__).parent / "data" / "stray.txt").write_text("x")
    """), encoding="utf-8")
    loud = _run(project)
    assert loud.returncode == 1, loud.stdout + loud.stderr
    assert "2 passed" in loud.stdout  # every test passed; the guard alone fails the run
    assert f"The tests changed the data folder ({(project / 'data').resolve()}):" in loud.stdout
    assert f"  added: {(project / 'data').resolve() / 'stray.txt'}" in loud.stdout
