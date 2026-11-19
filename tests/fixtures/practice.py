"""The practice EDA "Late deliveries" as a test fixture: ONE dataset among many, never part of the app.

The app no longer ships it (no POST /api/cases/sample, no cases.create_sample(), no button). A test
that wants it makes it the way a person would: a new EDA, then one drop of the four files through
POST /api/cases/{id}/files, then (optional) the prompt as the ask in the notes. New tests should
prefer made-up tables of their own (other domains, languages and shapes); use this one only where
its planted facts (truth.json) are what the test checks.

    FOLDER, FILES, NAME, PROMPT, TRUTH   the files, the order they are dropped in, the EDA name
                                         the old route gave, the prompt file, the answer key (dict)
    prompt_line() -> str                 the prompt on one line (what the old route wrote as the ask)
    files(names=FILES) -> [(name, bytes)]

  With a TestClient (or any client with .post / .put / .get answering httpx-style responses):
    drop_practice(client, case_id, names=FILES) -> dict      the JSON answer of POST C/files
    make_practice(client, name=NAME, *, ask=True, wait=True) -> case id
  In-process, inside the current settings.DATA_DIR (the old cases.create_sample()):
    make_practice_case(name=NAME, *, ask=True) -> Case
  Against a live server (browser and container tests; `base` like "http://127.0.0.1:18555"):
    drop_practice_live(base, case_id, names=FILES) -> dict
    make_practice_live(base, name=NAME, *, ask=True, wait=True) -> case id

Every helper fails loudly (AssertionError / RuntimeError) when a file is refused, so a test never
runs on half the practice EDA.
"""

from __future__ import annotations

import json
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Sequence

FOLDER = Path(__file__).resolve().parent / "late_deliveries"
FILES = ("shipments.csv", "lanes.csv", "carriers.xlsx", "dc_daily.csv")
NAME = "Late deliveries (sample)"
PROMPT = FOLDER / "PROMPT.txt"
TRUTH: dict = json.loads((FOLDER / "truth.json").read_text(encoding="utf-8"))
HEADERS = {"X-Auger": "1"}  # the local-only check of the app (app/main.py)


def prompt_line() -> str:
    """The prompt on one line, as the notes' "ask"."""
    return " ".join(PROMPT.read_text(encoding="utf-8").split())


def files(names: Sequence[str] = FILES) -> list[tuple[str, bytes]]:
    """(name, content) of each practice file, in the order given."""
    return [(name, (FOLDER / name).read_bytes()) for name in names]


def _checked(answer: dict, names: Sequence[str]) -> dict:
    failed = answer.get("failed") or []
    if failed:
        raise AssertionError(f"the practice files were refused: {failed}")
    return answer


# ---------------------------------------------------------------- a TestClient (in-process app)


def drop_practice(client: Any, case_id: str, names: Sequence[str] = FILES) -> dict:
    """One drop of the practice files into an existing EDA; the JSON answer of POST C/files."""
    response = client.post(f"/api/cases/{case_id}/files", files=[("files", item) for item in files(names)])
    assert response.status_code == 200, response.text[:400]
    return _checked(response.json(), names)


def make_practice(client: Any, name: str = NAME, *, ask: bool = True, wait: bool = True) -> str:
    """A new EDA holding the four practice tables, made through the HTTP API; its id."""
    response = client.post("/api/cases", json={"name": name})
    assert response.status_code == 200, response.text[:300]
    case_id = response.json()["case"]["id"]
    drop_practice(client, case_id)
    if ask:
        put = client.put(f"/api/cases/{case_id}/docs/notes", json={"ask": prompt_line()})
        assert put.status_code == 200, put.text[:300]
    if wait:
        got = client.get(f"/api/cases/{case_id}/state?wait=1")
        assert got.status_code == 200, got.text[:300]
    return case_id


def make_practice_case(name: str = NAME, *, ask: bool = True):
    """The practice EDA in the current settings.DATA_DIR, opened in-process (replaces the removed
    cases.create_sample()); made through the HTTP API with a TestClient of the app."""
    from fastapi.testclient import TestClient

    from app import cases
    from app.main import app

    client = TestClient(app, base_url="http://localhost", headers=HEADERS)
    return cases.get(make_practice(client, name, ask=ask, wait=False))


# ---------------------------------------------------------------- a live server


def _call(base: str, method: str, path: str, body: bytes | None = None, content_type: str | None = None,
          timeout: float = 120) -> dict:
    headers = dict(HEADERS)
    if content_type:
        headers["Content-Type"] = content_type
    request = urllib.request.Request(base.rstrip("/") + path, data=body, method=method, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as answer:
        return json.loads(answer.read() or b"{}")


def _multipart(items: list[tuple[str, bytes]]) -> tuple[bytes, str]:
    boundary = "----practice" + uuid.uuid4().hex
    out = bytearray()
    for name, content in items:
        out += (f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
                "Content-Type: application/octet-stream\r\n\r\n").encode()
        out += content + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def drop_practice_live(base: str, case_id: str, names: Sequence[str] = FILES, timeout: float = 120) -> dict:
    """One drop of the practice files into an EDA of the server at `base`; the JSON answer."""
    body, content_type = _multipart(files(names))
    return _checked(_call(base, "POST", f"/api/cases/{case_id}/files", body, content_type, timeout), names)


def make_practice_live(base: str, name: str = NAME, *, ask: bool = True, wait: bool = True,
                       timeout: float = 120) -> str:
    """A new EDA holding the four practice tables on the server at `base`; its id."""
    case_id = _call(base, "POST", "/api/cases", json.dumps({"name": name}).encode(), "application/json", timeout)["case"]["id"]
    drop_practice_live(base, case_id, timeout=timeout)
    if ask:
        _call(base, "PUT", f"/api/cases/{case_id}/docs/notes", json.dumps({"ask": prompt_line()}).encode(),
              "application/json", timeout)
    if wait:
        _call(base, "GET", f"/api/cases/{case_id}/state?wait=1", timeout=timeout)
    return case_id
