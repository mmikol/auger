"""Browser tests: the real app in headless Chromium, driven the way a person would.

Each test gets its own server on a free port with a throwaway data folder (`app`), and a page whose
console errors, page errors and 4xx / 5xx answers are collected (`page`, `watch`). A test fails at the end
when anything was collected that it did not name beforehand with `watch.allow(...)`.

Chromium cannot start inside a sandboxed shell. When it cannot start, every test here is skipped with the
reason; nothing else in the suite is affected.
"""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SAMPLE = ROOT / "tests" / "fixtures" / "late_deliveries"
SAMPLE_FILES = ("shipments.csv", "lanes.csv", "carriers.xlsx", "dc_daily.csv")

# The browsers may live outside Playwright's default folder (this machine keeps them in ~/.claude-env).
_ENV_BROWSERS = Path.home() / ".claude-env" / "cache" / "ms-playwright"
if "PLAYWRIGHT_BROWSERS_PATH" not in os.environ and _ENV_BROWSERS.is_dir():
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(_ENV_BROWSERS)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class App:
    """One Auger server on its own data folder. stop() and start() again keep the folder."""

    def __init__(self, data_dir: Path):
        self.data = str(data_dir)
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen | None = None

    def start(self) -> "App":
        env = dict(os.environ, AUGER_DATA=self.data, AUGER_THREADS="2", AUGER_MEMORY="1GB")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port),
             "--no-access-log", "--log-level", "warning"], cwd=ROOT, env=env)
        for _ in range(150):
            try:
                urllib.request.urlopen(self.base + "/api/health", timeout=1)
                return self
            except Exception:
                if self.proc.poll() is not None:
                    raise RuntimeError("the app exited while starting")
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("the app did not answer within 15 s")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=5)
        self.proc = None

    def restart(self) -> None:
        self.stop()
        self.start()

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(
            self.base + path, method=method, data=json.dumps(body or {}).encode() if method != "GET" else None,
            headers={"X-Auger": "1", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read() or b"{}")

    def get(self, case_id: str, path: str) -> dict:
        return self.call("GET", f"/api/cases/{case_id}{path}")

    def new_case(self, name: str = "Test case") -> str:
        return self.call("POST", "/api/cases", {"name": name})["case"]["id"]

    def sample_case(self) -> str:
        """The practice EDA (tests/fixtures/practice.py), its four files uploaded through the API, every table built."""
        from tests.fixtures.practice import make_practice_live

        return make_practice_live(self.base)


class Watch:
    """What went wrong in the browser. Aborted reads (replaced by newer ones) are not errors."""

    def __init__(self):
        self.problems: list[str] = []
        self._allowed: list[re.Pattern] = []

    def allow(self, pattern: str) -> None:
        """A refusal this test causes on purpose: lines matching the pattern are not problems."""
        self._allowed.append(re.compile(pattern))

    def _add(self, line: str) -> None:
        if not any(p.search(line) for p in self._allowed):
            self.problems.append(line)

    def attach(self, page) -> None:
        page.on("pageerror", lambda e: self._add(f"pageerror: {e} " + " < ".join((getattr(e, "stack", "") or "").splitlines()[1:4])))
        page.on("console", self._console)
        page.on("requestfailed", self._failed)
        page.on("response", self._response)

    def _console(self, msg) -> None:
        # "Failed to load resource" repeats a 4xx / 5xx answer, which _response already records with its URL.
        if msg.type == "error" and not msg.text.startswith("Failed to load resource"):
            self._add(f"console.error: {msg.text}")

    def _failed(self, request) -> None:
        if "ERR_ABORTED" not in (request.failure or ""):
            self._add(f"requestfailed: {request.method} {request.url} {request.failure}")

    def _response(self, response) -> None:
        # 499 is the app's quiet "a newer read replaced this one" (app/main.py), the twin of an aborted read.
        if response.status >= 400 and response.status != 499:
            self._add(f"http {response.status}: {response.request.method} {response.url}")


_shared: dict = {"users": 0}  # one Chromium for the whole run: another folder that imports `browser` gets the same one


@pytest.fixture(scope="session")
def browser():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        pytest.skip("browser tests need the playwright package (requirements-dev.txt)")
    if not _shared["users"]:
        pw = sync_playwright().start()
        try:
            _shared.update(pw=pw, chromium=pw.chromium.launch(headless=True))
        except Exception as err:
            pw.stop()
            reason = (str(err).strip().splitlines() or ["no reason given"])[0]
            pytest.skip("Chromium could not start, so the browser tests did not run (inside a sandboxed shell it "
                        f"never can; run them with the sandbox off): {reason[:200]}")
    _shared["users"] += 1
    yield _shared["chromium"]
    _shared["users"] -= 1
    if not _shared["users"]:
        _shared.pop("chromium").close()
        _shared.pop("pw").stop()


@pytest.fixture
def app(browser, tmp_path):
    server = App(tmp_path / "data").start()
    yield server
    server.stop()


@pytest.fixture
def watch():
    return Watch()


# Flow opens Vertical in a fresh browser (layout.js LAYOUT_DEFAULTS). The browser tests written for Flow's graph left to right
# start with Flow Horizontal, as a person who once chose it: the choice is set before the page's own scripts run, only when
# none is kept, so a test that switches keeps its choice across a reload. new_page(fresh=True) is a browser that chose nothing.
FLOW_HORIZONTAL = ("try { if (localStorage.getItem('auger.data.layout.flow') === null) "
                   "localStorage.setItem('auger.data.layout.flow', 'horizontal'); } catch (e) {}")


@pytest.fixture
def new_page(browser, watch, request):
    """new_page(dark=False) -> a page in its own browser context (its own storage), watched for problems."""
    if "app" in request.fixturenames:
        # the test's server is made first, so that it stops after the pages close: a read still on its way when a
        # test ends then reaches a server, not a closed port
        request.getfixturevalue("app")
    contexts = []

    def make(dark: bool = False, context=None, fresh: bool = False):
        ctx = context or browser.new_context(viewport={"width": 1440, "height": 900}, accept_downloads=True,
                                             color_scheme="dark" if dark else "light")
        if context is None:
            contexts.append(ctx)
        ctx.set_default_timeout(15000)
        if not fresh:  # Flow opens Vertical (layout.js, agent drag); the tests written for its graph start Horizontal
            ctx.add_init_script(FLOW_HORIZONTAL)
        page = ctx.new_page()
        watch.attach(page)
        return page

    yield make
    for ctx in contexts:
        ctx.close()
    assert not watch.problems, "the browser reported problems:\n  " + "\n  ".join(watch.problems[:30])


@pytest.fixture
def page(new_page):
    return new_page()
