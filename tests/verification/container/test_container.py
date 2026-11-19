"""The app as it ships: built and started with `./auger up`, driven over HTTP from outside.

    test_the_journey_over_http  journey.py against the app started from this folder, no Docker: the calls
                                of the journey (files to an answer, Python edited and reset, script.py run
                                and compared with the export) are right before any image is built
    test_up_journey_down_up     the launcher builds and starts the container; the practice EDA goes from
                                four files to a CSV file that holds the answer (journey.py); the container
                                is an ordinary user, healthy, reachable from this computer only, and holds
                                nothing but the app (no data of any kind); `down`, the image thrown away,
                                `up` again: the case and its paths are still there
    test_journey_with_no_network  the same journey inside a container that has no network at all

The last two need Docker. They are skipped, with the reason, when Docker cannot be reached (it is not
running, or this is a sandboxed shell). The launcher's test uses the launcher's own names (the container
`auger`, the image `auger:local`, port 8321), so it is skipped as well when something already
listens on port 8321 or a container of that name exists, or one of the name before the rename (which `up`
would replace): an Auger in use is never touched. The
no-network test builds its own image (`auger:test`, or AUGER_TEST_IMAGE) and its own container.
Data goes to a throwaway folder under test-results/.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app.setting_names import get as setting

REPO = Path(__file__).resolve().parents[3]
SAMPLE = REPO / "tests" / "fixtures" / "late_deliveries"  # a test fixture: the image ships no data
BASE = "http://127.0.0.1:8321"
OLD_CONTAINER = "crossdock"  # the container's name before the rename, which `./auger up` replaces
IMAGE = setting("TEST_IMAGE") or "auger:test"  # AUGER_TEST_IMAGE (or its old name); never the tag the launcher builds and runs

_spec = importlib.util.spec_from_file_location("container_journey", Path(__file__).with_name("journey.py"))
journey = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(journey)


def sh(*command: str, env: dict | None = None, check: bool = True, timeout: int = 600) -> subprocess.CompletedProcess:
    done = subprocess.run(command, cwd=REPO, env={**os.environ, **(env or {})}, capture_output=True, text=True, timeout=timeout)
    assert not check or done.returncode == 0, f"{' '.join(command)}\n{done.stdout[-1500:]}\n{done.stderr[-1500:]}"
    return done


def answers(url: str = BASE) -> bool:
    try:
        with urllib.request.urlopen(url + "/api/health", timeout=2) as answer:
            return answer.status == 200
    except (OSError, urllib.error.URLError):
        return False


def get(path: str) -> dict:
    with urllib.request.urlopen(urllib.request.Request(BASE + path, headers={"X-Auger": "1"}), timeout=60) as answer:
        return json.loads(answer.read())


@pytest.fixture(scope="module")
def docker() -> None:
    if shutil.which("docker") is None:
        pytest.skip("Docker is not installed: the container tests need it.")
    try:
        reached = subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        reached = False
    if not reached:
        pytest.skip("Docker cannot be reached (start it with `colima start`; a sandboxed shell cannot reach it): the container tests need it.")


@pytest.fixture
def folder(docker) -> Path:
    """A throwaway data folder inside the repo: Docker on a Mac can only share folders under the home folder."""
    made = REPO / "test-results" / f"container-{os.getpid()}-{time.monotonic_ns()}"
    made.mkdir(parents=True)
    yield made
    shutil.rmtree(made, ignore_errors=True)  # test-results/ itself stays: Docker's view of a folder removed and made again lags


def test_the_journey_over_http(tmp_path):
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        port = found.getsockname()[1]
    env = {**os.environ, "AUGER_DATA": str(tmp_path / "data"), "AUGER_THREADS": "2", "AUGER_MEMORY": "1GB"}
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--no-access-log",
                               "--log-level", "warning"], cwd=REPO, env=env)  # fmt: skip
    try:
        for _ in range(150):
            if answers(f"http://127.0.0.1:{port}"):
                break
            assert server.poll() is None, "the app exited while starting"
            time.sleep(0.1)
        seen = journey.run(f"http://127.0.0.1:{port}", SAMPLE, tmp_path / "table.csv")
    finally:
        server.terminate()
        server.wait(timeout=10)
    assert (seen["rows"], seen["delivered"], seen["late_overall"], seen["segment_rows"], seen["late_after"]) == (24034, 23493, 8.8, 1334, 0.4723)
    assert seen["nodes"] == 8 and seen["script_cells"] == 1334 * 20 and seen["selfcheck"].startswith("Ready")
    journey.check_table(journey.read_csv((tmp_path / "table.csv").read_bytes()), json.loads((SAMPLE / "truth.json").read_text()))
    assert (tmp_path / "data" / "cases" / seen["case"] / "recipe.json").is_file()


def test_up_journey_down_up(folder, capsys):
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", 8321)) == 0:
            pytest.skip("Something already listens on port 8321 (an Auger in use?). Run `./auger down` first to run this test.")
    for name in ("auger", OLD_CONTAINER):  # `up` replaces a container of the old name: never one in use
        if sh("docker", "ps", "-aq", "--filter", f"name=^{name}$").stdout.strip():
            pytest.skip(f"A container named {name} exists (an Auger in use?). Run `./auger down` first to run this test.")
    env = {"AUGER_DATA": str(folder / "data"), "AUGER_NO_OPEN": "1", "AUGER_ENV_FILE": str(folder / "auger.env")}  # no settings file
    try:
        began = time.perf_counter()
        sh("./auger", "up", env=env)
        up_seconds = time.perf_counter() - began
        assert answers()

        seen = journey.run(BASE, SAMPLE, folder / "table.csv")
        assert seen["rows"] == 24034 and seen["segment_rows"] == 1334 and seen["selfcheck"].startswith("Ready")

        # an ordinary user, this computer only, healthy, and nothing in the image but the app (no data of any kind)
        assert sh("docker", "exec", "auger", "id", "-u").stdout.strip() not in ("", "0")
        assert sh("docker", "image", "inspect", "auger:local", "--format", "{{.Config.User}}").stdout.strip() == "app"
        ports = json.loads(sh("docker", "inspect", "auger", "--format", "{{json .NetworkSettings.Ports}}").stdout)
        assert ports == {"8321/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8321"}]}, ports
        shipped = sh("docker", "exec", "auger", "sh", "-c", "cd /srv && find . -not -path '*/__pycache__*' -not -path './app/*' | sort").stdout.split()
        assert sorted(shipped) == [".", "./app", "./requirements.txt"], shipped
        odd = sh("docker", "exec", "auger", "sh", "-c",
                 r"find /srv \( -name '.build' -o -name '.pytest_cache' -o -name '.DS_Store' -o -name '.claude' -o -name '*.duckdb' -o -name 'tests' -o -name '*.md' \)").stdout.split()  # fmt: skip
        assert odd == [], odd
        for _ in range(60):
            health = sh("docker", "inspect", "auger", "--format", "{{.State.Health.Status}}").stdout.strip()
            if health != "starting":
                break
            time.sleep(0.5)
        assert health == "healthy", health

        # the case is in the folder on this computer, and comes back after down, a rebuilt image and up
        case_id = seen["case"]
        assert (folder / "data" / "cases" / case_id / "recipe.json").is_file()
        before = get(f"/api/cases/{case_id}/state")
        sh("./auger", "down", env=env)
        assert not answers() and sh("docker", "ps", "-aq", "--filter", "name=^auger$").stdout.strip() == ""
        sh("docker", "image", "rm", "auger:local")
        sh("./auger", "up", env=env)
        after = get(f"/api/cases/{case_id}/state")
        assert after["rev"] == before["rev"] and after["recipe"] == before["recipe"]
        assert {nid: table["rows"] for nid, table in after["nodes"].items()} == {nid: table["rows"] for nid, table in before["nodes"].items()}
        request = urllib.request.Request(f"{BASE}/api/cases/{case_id}/nodes/{seen['table']}/export?format=csv", headers={"X-Auger": "1"})
        with urllib.request.urlopen(request, timeout=60) as answer:
            again = journey.read_csv(answer.read())
        assert again == journey.read_csv((folder / "table.csv").read_bytes())
        with capsys.disabled():
            print(f"\n  ./auger up: {up_seconds:.1f} s; journey over the published port: {seen['total_seconds']} s {seen['seconds']}")
    finally:
        sh("./auger", "down", env=env, check=False)


def test_journey_with_no_network(folder):
    name = f"auger-no-network-{os.getpid()}"
    sh("docker", "build", "-t", IMAGE, ".")
    (folder / "data").mkdir()
    try:
        sh("docker", "run", "-d", "--name", name, "--network", "none", "--user", f"{os.getuid()}:{os.getgid()}",
           "-v", f"{folder / 'data'}:/data", IMAGE)  # fmt: skip
        assert sh("docker", "inspect", name, "--format", "{{.HostConfig.NetworkMode}}").stdout.strip() == "none"
        asked = "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8321/api/health', timeout=2)"
        for _ in range(60):
            if sh("docker", "exec", name, "python", "-c", asked, check=False).returncode == 0:
                break
            time.sleep(0.5)
        else:
            pytest.fail("The container without a network did not answer within 30 seconds:\n" + sh("docker", "logs", "--tail", "30", name, check=False).stderr)
        # nothing outside can be reached from in there, so anything the app needed from outside would fail
        outside = "import socket; socket.create_connection(('1.1.1.1', 443), timeout=3)"
        assert sh("docker", "exec", name, "python", "-c", outside, check=False).returncode != 0
        sh("docker", "cp", str(Path(__file__).with_name("journey.py")), f"{name}:/tmp/journey.py")
        sh("docker", "cp", str(SAMPLE), f"{name}:/tmp/late_deliveries")  # the image ships no data: the fixture goes in
        ran = sh("docker", "exec", name, "python", "/tmp/journey.py", "--url", "http://127.0.0.1:8321",
                 "--files", "/tmp/late_deliveries", "--out", "/tmp/table.csv")  # fmt: skip
        seen = json.loads(ran.stdout.strip().splitlines()[-1])
        assert (seen["rows"], seen["delivered"], seen["late_overall"], seen["segment_rows"], seen["late_after"]) == (24034, 23493, 8.8, 1334, 0.4723)
        assert seen["script_cells"] == 1334 * 20 and seen["selfcheck"].startswith("Ready")
        sh("docker", "cp", f"{name}:/tmp/table.csv", str(folder / "table.csv"))
        journey.check_table(journey.read_csv((folder / "table.csv").read_bytes()), json.loads((SAMPLE / "truth.json").read_text()))
        assert (folder / "data" / "cases" / seen["case"] / "recipe.json").is_file()
    finally:
        sh("docker", "rm", "-f", name, check=False)
