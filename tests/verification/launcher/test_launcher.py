"""The launcher after the rename (SPEC 43, agent rename, 2026-11-18): `./auger`, with `./crossdock` running it; settings
named CROSSDOCK_* still read and said once; a container left from the old name (`crossdock`) replaced by `up`, removed by
`down`, named by `status`.

Docker and curl are fakes on PATH here (shell scripts that write their arguments to a log and answer as told), and
PATH holds nothing else but /usr/bin and /bin: these tests never reach the real Docker, a real container or port 8321.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from app import setting_names

ROOT = Path(__file__).resolve().parents[3]
PORT = "18557"  # what the fake curl is asked about; nothing listens there, and the fake never connects

FAKE_DOCKER = r"""#!/bin/bash
echo "$* | AUGER_DATA=${AUGER_DATA-unset} AUGER_UID=${AUGER_UID-unset} CROSSDOCK_DATA=${CROSSDOCK_DATA-unset}" >> "$FAKE_LOG"
if [ "$1" = "container" ] && [ "$2" = "inspect" ]; then
  name="${@: -1}"
  if [ "$name" = "crossdock" ] && [ -n "${FAKE_OLD:-}" ]; then
    case "$*" in
      *State.Running*) echo "$FAKE_OLD" ;;
      *Mounts*) echo "${FAKE_OLD_DATA:-}" ;;
    esac
    exit 0
  fi
  echo "Error: No such container: $name" >&2
  exit 1
fi
if [ "$1 $2" = "compose build" ] && [ -n "${FAKE_BUILD_FAILS:-}" ]; then exit 1; fi
if [ "$1 $2" = "image inspect" ] && [ -n "${FAKE_NO_IMAGE:-}" ]; then exit 1; fi
exit 0
"""
FAKE_CURL = r"""#!/bin/bash
echo "curl $*" >> "$FAKE_LOG"
if [ -n "${FAKE_DOWN:-}" ]; then exit 7; fi
echo '{"ok":true,"version":"test"}'
"""


@pytest.fixture
def fake(tmp_path: Path) -> dict:
    """The environment of one run: the fakes first on PATH, the log, a data folder under tmp_path."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, text in (("docker", FAKE_DOCKER), ("curl", FAKE_CURL)):
        path = bin_dir / name
        path.write_text(text, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "FAKE_LOG": str(tmp_path / "calls.log"),
        "AUGER_PORT": PORT, "AUGER_DATA": str(tmp_path / "data"), "AUGER_NO_OPEN": "1",
        "AUGER_ENV_FILE": str(tmp_path / "auger.env"),  # none: the project's own settings file stays out of these runs
    }  # fmt: skip
    assert shutil.which("docker", path=env["PATH"]) == str(bin_dir / "docker")
    assert shutil.which("curl", path=env["PATH"]) == str(bin_dir / "curl")
    return env


def run(env: dict, *args: str, launcher: str = "auger", **more: str) -> subprocess.CompletedProcess:
    together = {**env, **more}
    return subprocess.run([str(ROOT / launcher), *args], env=together, capture_output=True, text=True, timeout=60)


def calls(env: dict) -> list[str]:
    log = Path(env["FAKE_LOG"])
    return [line.split(" | ")[0] for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


def docker_calls(env: dict) -> list[str]:
    return [call for call in calls(env) if not call.startswith("curl ")]


INSPECT_RUNNING = "container inspect --format {{.State.Running}} crossdock"
INSPECT_MOUNT = 'container inspect --format {{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}} crossdock'
REMOVED = ["stop crossdock", "rm crossdock", "network rm crossdock_default"]
READY = ["info", "info"]  # need_docker asks twice: before it would start Colima, and to be sure


def test_up_without_an_old_container_builds_and_starts_auger(fake):
    done = run(fake, "up")
    assert done.returncode == 0, done.stderr
    assert docker_calls(fake) == [*READY, "compose build", INSPECT_RUNNING, "compose up -d --no-build"]
    assert done.stdout.splitlines() == [f"Auger is running: http://localhost:{PORT}   EDAs in {fake['AUGER_DATA']}"]
    assert done.stderr == ""
    assert Path(fake["AUGER_DATA"]).is_dir()


def test_up_stops_and_removes_the_old_container_after_the_build_and_before_the_start(fake):
    done = run(fake, "up", FAKE_OLD="true", FAKE_OLD_DATA="/Users/someone/old place/data")
    assert done.returncode == 0, done.stderr
    assert docker_calls(fake) == [*READY, "compose build", INSPECT_RUNNING, INSPECT_MOUNT, *REMOVED, "compose up -d --no-build"]
    assert done.stdout.splitlines() == [
        "Stopped and removed the container crossdock (the app's name before Auger); its EDAs stay in /Users/someone/old place/data.",
        f"Auger is running: http://localhost:{PORT}   EDAs in {fake['AUGER_DATA']}",
    ]


def test_up_that_cannot_build_leaves_the_old_container_running(fake):
    done = run(fake, "up", FAKE_OLD="true", FAKE_BUILD_FAILS="1", FAKE_NO_IMAGE="1")
    assert done.returncode == 1
    assert docker_calls(fake) == [*READY, "compose build", "image inspect auger:local"]
    assert "The first './auger up' needs an internet connection." in done.stderr


def test_down_stops_the_new_container_and_an_old_one(fake):
    done = run(fake, "down", FAKE_OLD="false", FAKE_OLD_DATA="/srv/kept")
    assert done.returncode == 0, done.stderr
    assert docker_calls(fake) == [*READY, "compose down", INSPECT_RUNNING, INSPECT_MOUNT, *REMOVED]
    assert done.stdout.splitlines() == [
        "Stopped and removed the container crossdock (the app's name before Auger); its EDAs stay in /srv/kept."
    ]


def test_down_without_an_old_container_stops_only_the_new_one(fake):
    done = run(fake, "down")
    assert done.returncode == 0 and done.stdout == ""
    assert docker_calls(fake) == [*READY, "compose down", INSPECT_RUNNING]


@pytest.mark.parametrize("old, said", [
    ("true", ["The container crossdock (the app's name before Auger) is running; './auger up' replaces it."]),
    ("false", ["The container crossdock (the app's name before Auger) is stopped; './auger up' or './auger down' removes it."]),
    ("", []),
])  # fmt: skip
def test_status_names_the_old_container(fake, old, said):
    done = run(fake, "status", FAKE_OLD=old)
    assert done.returncode == 0
    assert done.stdout.splitlines() == ['{"ok":true,"version":"test"}', "", f"Running: http://localhost:{PORT}", *said]
    assert docker_calls(fake) == [INSPECT_RUNNING]  # status changes nothing


def test_status_when_nothing_answers(fake):
    done = run(fake, "status", FAKE_DOWN="1")
    assert done.stdout.splitlines() == ["Not running."]


def test_old_setting_names_are_used_and_said_in_one_line(fake, tmp_path):
    env = {key: value for key, value in fake.items() if key not in ("AUGER_PORT", "AUGER_DATA", "AUGER_NO_OPEN")}
    old = {"CROSSDOCK_PORT": "18558", "CROSSDOCK_DATA": str(tmp_path / "old data"), "CROSSDOCK_NO_OPEN": "1"}
    done = run({**env, **old}, "up")
    assert done.returncode == 0, done.stderr
    assert done.stderr.splitlines() == [
        "Old setting names in use, still read: CROSSDOCK_DATA -> AUGER_DATA, CROSSDOCK_NO_OPEN -> AUGER_NO_OPEN, "
        "CROSSDOCK_PORT -> AUGER_PORT. Rename them to the new names."
    ]
    assert done.stderr.strip() == setting_names.old_names_line(old)  # the app says the same
    assert done.stdout.splitlines() == [f"Auger is running: http://localhost:18558   EDAs in {tmp_path / 'old data'}"]
    log = Path(fake["FAKE_LOG"]).read_text(encoding="utf-8")
    assert f"compose up -d --no-build | AUGER_DATA={tmp_path / 'old data'} AUGER_UID={os.getuid()} CROSSDOCK_DATA=unset" in log


def test_the_new_setting_name_wins_over_the_old_one(fake, tmp_path):
    done = run(fake, "status", CROSSDOCK_PORT="18559", CROSSDOCK_DATA=str(tmp_path / "elsewhere"))
    assert done.stderr.splitlines() == [
        "Old setting names in use, still read: CROSSDOCK_DATA -> AUGER_DATA (not used: AUGER_DATA is set), "
        "CROSSDOCK_PORT -> AUGER_PORT (not used: AUGER_PORT is set). Rename them to the new names."
    ]
    assert f"curl -fsS http://localhost:{PORT}/api/health" in calls(fake)


def test_no_line_without_old_names(fake):
    assert run(fake, "status").stderr == ""


def test_the_old_launcher_runs_the_new_one_with_the_same_arguments(fake):
    new = run(fake, "status", FAKE_OLD="true")
    first = calls(fake)
    Path(fake["FAKE_LOG"]).unlink()
    old = run(fake, "status", launcher="crossdock", FAKE_OLD="true")
    assert (old.returncode, old.stdout, old.stderr) == (new.returncode, new.stdout, new.stderr)
    assert calls(fake) == first
    assert len((ROOT / "crossdock").read_text(encoding="utf-8").splitlines()) <= 5  # a shim, nothing of its own


def test_help_lists_the_commands_under_the_new_name(fake):
    done = run(fake, "help")
    assert done.returncode == 2 and calls(fake) == []
    lines = done.stdout.splitlines()
    assert lines[0] == "Auger launcher."
    assert [line.split()[0] for line in lines[1:10]] == ["./auger"] * 9
    assert [line.split()[1] for line in lines[1:10]] == ["up", "down", "logs", "status", "check", "settings", "backup", "local", "test"]
    assert lines[-1] == "EDAs are kept in ./data (set AUGER_DATA to another folder to move them)."
