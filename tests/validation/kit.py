"""Drive the app the way a user does: through the HTTP API only, never through a module.

    desk = build(tmp_path_factory, "practice")       a new case in a data folder of its own
    with desk.at_work(): ...                         point the app at that folder (module fixtures)
    desk.open(monkeypatch)                           the same for one test
    desk.drop(paths) -> {table name: node id}        POST C/files, the files as they lie on disk
    desk.checks(nid) -> {check id: check}            GET C/nodes/{nid}/checks
    desk.take(nid, check id, label=None)             add the step of the offered fix (the first one,
                                                     or the one with that label), as the Fix button does
    desk.get(path, **params) / desk.post(path, body) -> the JSON of a 200 answer
    desk.explore(node, measure, **changes) / desk.size(node, measure, path, **changes)
    desk.rows(nid) -> the rows a csv export of the table holds, as dicts of text

`said(value)` collects every sentence a user would read out of an answer, and `plain(text)` fails
on the words the owner has ruled out.
"""

from __future__ import annotations

import csv
import io
import json
import re
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from fastapi.testclient import TestClient

from app import cases
from app.config import settings

BANNED = (  # "Is null" and "Regex" are formal filter operators since SPEC 41 (tests/qa/texts.py allows formal terms)
    "tuple", "cardinality", "predicate", "p-value", "significant", "standard deviation", "standard error",
    "outlier", "schema", "query", "dataframe", "node", "simpson", "blend",
)  # fmt: skip
_BANNED = re.compile("|".join(rf"\b{re.escape(word)}s?\b" for word in BANNED), re.IGNORECASE)
_TOLD = ("sentence", "text", "title", "says", "headline", "math", "why", "hint", "strip", "label", "message")


def plain(text: str) -> str:
    """The text, after checking that none of the ruled-out words is in it."""
    found = _BANNED.search(text)
    assert found is None, f'"{found.group(0)}" in: {text}'
    return text


def said(value: Any) -> list[str]:
    """Every string stored under a key a user reads (sentence, text, title, caveats, ...), in order."""
    found: list[str] = []

    def walk(item: Any, told: bool) -> None:
        if isinstance(item, str):
            if told and item:
                found.append(item)
        elif isinstance(item, dict):
            for key, inner in item.items():
                walk(inner, key in _TOLD or key in ("caveats", "bullets") or (told and key != "evidence" and not isinstance(inner, str)))
        elif isinstance(item, list):
            for inner in item:
                walk(inner, told)

    walk(value, False)
    return found


class Desk:
    """One case and the client that talks to it."""

    def __init__(self, folder: Path, name: str) -> None:
        from app.main import app

        self.folder = folder
        self.client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
        with self.at_work(close=False):
            made = self.client.post("/api/cases", json={"name": name})
            assert made.status_code == 200, made.text[:300]
            self.root = f"/api/cases/{made.json()['case']['id']}"

    @contextmanager
    def at_work(self, close: bool = True) -> Iterator["Desk"]:
        before = settings.DATA_DIR
        settings.DATA_DIR = self.folder
        try:
            yield self
        finally:
            if close:
                cases.close_all()
            settings.DATA_DIR = before

    def open(self, monkeypatch) -> "Desk":
        monkeypatch.setattr(settings, "DATA_DIR", self.folder)
        return self

    def get(self, path: str, **params: Any) -> Any:
        sent = {key: json.dumps(value) if isinstance(value, (dict, list)) else value for key, value in params.items()}
        answer = self.client.get(f"{self.root}/{path}", params=sent)
        assert answer.status_code == 200, answer.text[:400]
        return answer.json()

    def post(self, path: str, body: Any = None, status: int = 200) -> Any:
        answer = self.client.post(f"{self.root}/{path}", json=body if body is not None else {})
        assert answer.status_code == status, answer.text[:400]
        return answer.json()

    def drop(self, paths: list[Path]) -> dict[str, str]:
        files = [("files", (path.name, path.read_bytes())) for path in paths]
        answer = self.client.post(f"{self.root}/files", files=files)
        assert answer.status_code == 200, answer.text[:400]
        return {node["name"]: nid for nid, node in answer.json()["recipe"]["nodes"].items()}

    def checks(self, nid: str) -> dict[str, dict]:
        return {check["id"]: check for check in self.get(f"nodes/{nid}/checks")["checks"]}

    def take(self, nid: str, check_id: str, label: str | None = None) -> dict:
        fixes = self.checks(nid)[check_id]["fixes"]
        fix = next(fix for fix in fixes if label is None or fix["label"].startswith(label))
        self.post(f"nodes/{nid}/steps", fix["step"])
        return fix

    def table(self, nid: str) -> dict:
        return self.get("state")["nodes"][nid]

    def explore(self, node: str, measure: dict, **changes: Any) -> dict:
        body = {"node": node, "measure": measure, "scope": None, "path": [], "dims": None, "compare": None, "extra_measures": []}
        return self.post("explore", {**body, **changes})

    def size(self, node: str, measure: dict, path: list, **changes: Any) -> dict:
        body = {"node": node, "measure": measure, "scope": None, "path": path, "benchmark": "rest"}
        return self.post("explore/size", {**body, **changes})

    def csv(self, nid: str, **params: Any) -> bytes:
        sent = {key: json.dumps(value) if isinstance(value, (dict, list)) else value for key, value in params.items()}
        answer = self.client.get(f"{self.root}/nodes/{nid}/export", params={"format": "csv", **sent})
        assert answer.status_code == 200, answer.text[:400]
        return answer.content

    def rows(self, nid: str) -> list[dict[str, str]]:
        return list(csv.DictReader(io.StringIO(self.csv(nid).decode("utf-8-sig"))))


def build(tmp_path_factory, name: str) -> Desk:
    return Desk(tmp_path_factory.mktemp(name) / "data", name)


def generator(name: str):
    """A generator module of tests/fixtures/ (generate, generate_costs, generate_noise), loaded from its file."""
    import importlib.util

    path = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"fixtures_{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
