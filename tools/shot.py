#!/usr/bin/env python3
"""Open Auger in headless Chromium, run a few actions, save screenshots, report browser errors.

Starts its own server on a free port with a throwaway data folder, so it never touches real
cases and leaves nothing running. Chromium cannot start inside the Claude Code sandbox, so
run this with the sandbox disabled:

    PLAYWRIGHT_BROWSERS_PATH=~/.claude-env/cache/ms-playwright \
      .venv/bin/python tools/shot.py --sample --route '#/c/{case}/data' --out /tmp/x/data.png

Options
    --static PATH         no backend: just serve app/static and open PATH (e.g. index.html).
                          (The old demo pages of app/static/dev/ were retired to .build/retired/dev/.)
    --sample              create the practice EDA first (the test fixture tests/fixtures/late_deliveries,
                          uploaded through the API); {case} in --route is replaced by its id
    --route HASH          where to go (default '#/')
    --out PATH            final screenshot (default ./test-results/shot.png)
    --size WxH            viewport (default 1440x900)
    --scale N             pixels per CSS pixel (default 1; use 2 only to judge fine detail)
    --dark                dark theme
    --do ACTION           repeatable, run in order before the final screenshot:
                            click:<css>            dblclick:<css>         hover:<css>
                            fill:<css>=<text>      press:<key>            type:<text>
                            wait:<ms>              waitfor:<css>          shot:<path>
                            eval:<js expression>   (result is printed)
                            route:<hash>           upload:<css>=<file>[,<file>...]
    --script FILE         a Python file defining run(page, base_url, case_id) for longer flows
    --full                full-page screenshot
    --allow-errors        exit 0 even if the page logged errors

Exit code 1 when the page raised a JavaScript error or logged console errors (after printing them).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def call(base: str, method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(base + path, method=method,
                                 data=json.dumps(body or {}).encode() if method != "GET" else None,
                                 headers={"X-Auger": "1", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


class Server:
    """A private Auger server for one run (or a plain static file server with static=True)."""

    def __init__(self, data_dir: str | None = None, static: bool = False):
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self._tmp = None if data_dir else tempfile.TemporaryDirectory(prefix="auger-shot-")
        self.data = data_dir or self._tmp.name
        env = dict(os.environ, AUGER_DATA=self.data, AUGER_THREADS="2")
        if static:
            cmd = [sys.executable, "-m", "http.server", str(self.port), "--bind", "127.0.0.1",
                   "--directory", str(ROOT / "app" / "static")]
        else:
            cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port),
                   "--no-access-log", "--log-level", "warning"]
        self.proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=subprocess.DEVNULL if static else None,
                                     stderr=subprocess.DEVNULL if static else None)
        probe = self.base + ("/css/tokens.css" if static else "/api/health")
        for _ in range(100):
            try:
                urllib.request.urlopen(probe, timeout=1)
                return
            except Exception:
                if self.proc.poll() is not None:
                    raise SystemExit("server exited during start-up")
                time.sleep(0.1)
        self.stop()
        raise SystemExit("server did not answer within 10 s")

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._tmp:
            self._tmp.cleanup()


def do(page, action: str, base: str):
    kind, _, arg = action.partition(":")
    if kind == "click":
        page.click(arg)
    elif kind == "dblclick":
        page.dblclick(arg)
    elif kind == "hover":
        page.hover(arg)
    elif kind == "fill":
        sel, _, text = arg.partition("=")
        page.fill(sel, text)
    elif kind == "press":
        page.keyboard.press(arg)
    elif kind == "type":
        page.keyboard.type(arg)
    elif kind == "wait":
        page.wait_for_timeout(int(arg))
    elif kind == "waitfor":
        page.wait_for_selector(arg, timeout=15000)
    elif kind == "shot":
        Path(arg).parent.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=arg)
        print("saved", arg)
    elif kind == "eval":
        print("eval:", json.dumps(page.evaluate(arg), default=str)[:2000])
    elif kind == "route":
        page.evaluate("h => { location.hash = h }", arg)
        page.wait_for_timeout(300)
    elif kind == "upload":
        sel, _, files = arg.partition("=")
        page.set_input_files(sel, files.split(","))
    else:
        raise SystemExit(f"unknown action: {action}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--static", metavar="PATH")
    ap.add_argument("--sample", action="store_true")
    ap.add_argument("--route", default="#/")
    ap.add_argument("--out", default=str(ROOT / "test-results" / "shot.png"))
    ap.add_argument("--size", default="1440x900")
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--dark", action="store_true")
    ap.add_argument("--do", action="append", default=[])
    ap.add_argument("--script")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--allow-errors", action="store_true")
    ap.add_argument("--data", help="use this data folder instead of a throwaway one")
    a = ap.parse_args()

    from playwright.sync_api import sync_playwright

    w, h = (int(x) for x in a.size.lower().split("x"))
    srv = Server(a.data, static=bool(a.static))
    errors: list[str] = []
    try:
        case_id = ""
        if a.sample:
            sys.path.insert(0, str(ROOT))
            from tests.fixtures.practice import make_practice_live

            case_id = make_practice_live(srv.base)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": w, "height": h}, device_scale_factor=a.scale,
                                      color_scheme="dark" if a.dark else "light")
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
            page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
            page.on("requestfailed", lambda r: errors.append(f"requestfailed: {r.method} {r.url} {r.failure}"))
            page.on("response", lambda r: errors.append(f"http {r.status}: {r.request.method} {r.url}")
                    if r.status >= 500 else None)
            page.goto(srv.base + "/" + (a.static.lstrip("/") if a.static else a.route.replace("{case}", case_id)))
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(250)
            for action in a.do:
                do(page, action.replace("{case}", case_id), srv.base)
            if a.script:
                spec = importlib.util.spec_from_file_location("shot_script", a.script)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                mod.run(page, srv.base, case_id)
            page.wait_for_timeout(150)
            Path(a.out).parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=a.out, full_page=a.full)
            print("saved", a.out)
            browser.close()
    finally:
        srv.stop()
    for e in errors:
        print("BROWSER ERROR", e)
    return 1 if (errors and not a.allow_errors) else 0


if __name__ == "__main__":
    sys.exit(main())
