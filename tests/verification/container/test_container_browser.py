"""The browser journey of tests/verification/ui, run against the container instead of a local server.

`test_the_journey` is that folder's test, unchanged: headless Chromium clicks from an empty case through the
boards of the path to the exported CSV file. Here its `app` is a container started from an image of this
folder (`auger:test`, or AUGER_TEST_IMAGE; never the launcher's `auger:local`) on a free port of
this computer, so the pages, scripts and fonts are the ones inside the image.

Skipped, with the reason, when Docker cannot be reached or Chromium cannot start (a sandboxed shell).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest

from app.setting_names import get as setting
from tests.verification.ui.conftest import App, browser, new_page, page, watch  # noqa: F401  (fixtures of the browser tests)
from tests.verification.ui.test_journey import test_the_journey  # noqa: F401  (collected here with the `app` below)

REPO = Path(__file__).resolve().parents[3]
IMAGE = setting("TEST_IMAGE") or "auger:test"  # AUGER_TEST_IMAGE (or its old name)


class ContainerApp(App):
    """The App of the browser tests, as a container: same port, same calls, the data in a folder of this computer."""

    name = f"auger-browser-{os.getpid()}"

    def start(self) -> "ContainerApp":
        Path(self.data).mkdir(parents=True, exist_ok=True)
        command = ["docker", "run", "-d", "--name", self.name, "--user", f"{os.getuid()}:{os.getgid()}", "-p", f"127.0.0.1:{self.port}:8321",
                   "-e", "AUGER_THREADS=2", "-e", "AUGER_MEMORY=1GB", "-v", f"{self.data}:/data", IMAGE]  # fmt: skip
        started = subprocess.run(command, cwd=REPO, capture_output=True, text=True, timeout=120)
        if started.returncode != 0:
            self.stop()
            raise RuntimeError(f"the container did not start: {started.stderr[-400:]}")
        for _ in range(150):
            try:
                urllib.request.urlopen(self.base + "/api/health", timeout=1)
                return self
            except Exception:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("the container did not answer within 15 s")

    def stop(self) -> None:
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True, timeout=60)


@pytest.fixture
def app(browser):  # noqa: F811
    try:
        reached = shutil.which("docker") is not None and subprocess.run(["docker", "info"], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        reached = False
    if not reached:
        pytest.skip("Docker cannot be reached (start it with `colima start`; a sandboxed shell cannot reach it): the container tests need it.")
    subprocess.run(["docker", "build", "-t", IMAGE, "."], cwd=REPO, check=True, capture_output=True, timeout=600)
    folder = REPO / "test-results" / f"container-browser-{os.getpid()}-{time.monotonic_ns()}"
    server = ContainerApp(folder / "data").start()
    yield server
    server.stop()
    shutil.rmtree(folder, ignore_errors=True)
