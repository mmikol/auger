"""QA: nothing a user can read holds a word of another product.

Auger must not look like, or be taken for, any Palantir product. The words below never reach the
screen: board, path, Contour, Foundry, Pipeline Builder, Code Workbook, Blueprint, Palantir
(tests/qa/texts.py `IDENTITY`). Internal identifiers (file names, routes, keys, class names) may
keep old words; documents may name the products. Read here: every text of the Python source that
can be shown, every text and visible attribute of the JavaScript source, the pages, every string
of the catalog (synonyms included: a search box shows them), the launchers, and what the running
app says about a table with one operation of every kind on it.
"""

from __future__ import annotations

import re
from typing import Any, Iterator

import pytest

from tests.qa import texts
from tests.qa.texts import IDENTITY, REPO, STATIC, identity_words

OLD_NAME = re.compile(r"\bCrossdock\b")  # the name the app had until 2026-11-18 (SPEC 43)


def _found(pieces: list[tuple[int, str]], name: str) -> list[str]:
    return [f"{name}:{line} {identity_words(text)} in {text[:140]!r}" for line, text in pieces if identity_words(text)]


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)


def test_the_finder_knows_every_word_and_its_forms():
    assert set(IDENTITY) == {"palantir", "foundry", "contour", "pipeline builder", "code workbook", "blueprint", "board", "path"}
    assert identity_words("A Board, two boards, the Path, paths; PALANTIR Foundry; Contour; pipeline  builder") == [
        "board", "boards", "contour", "foundry", "palantir", "path", "paths",
    ]  # fmt: skip  ("pipeline  builder" with two spaces is not the product's name)
    assert identity_words("Pipeline Builder, Code Workbook and Blueprint") == ["blueprint", "code workbook", "pipeline builder"]
    assert identity_words("clipboard keyboard dashboard xpath pathway onboard") == []


def test_no_identity_word_in_the_text_of_the_python_source():
    offences = [line for path in texts.app_python() for line in _found(texts.python_texts(path), str(path.relative_to(REPO)))]
    assert not offences, "\n".join(offences)


def test_python_says_auger_not_the_old_name():
    offences = []
    for path in texts.app_python():
        for line, text in texts.python_texts(path):
            if OLD_NAME.search(text):
                offences.append(f"{path.relative_to(REPO)}:{line} {text[:140]!r}")
    assert not offences, "\n".join(offences)


def test_no_identity_word_in_the_text_of_the_javascript_source():
    offences = [line for path in texts.app_js() for line in _found(texts.js_texts(path), str(path.relative_to(REPO)))]
    assert not offences, "\n".join(offences)


def test_no_identity_word_in_the_pages():
    pages = [path for path in STATIC.rglob("*.html") if texts.VENDOR not in path.parents]
    assert STATIC / "index.html" in pages
    offences = []
    for page in pages:
        shown = texts._markup_texts(page.read_text(encoding="utf-8").split("<script", 1)[0])
        offences += _found([(0, text) for text in shown], str(page.relative_to(REPO)))
    assert not offences, "\n".join(offences)


def test_no_identity_word_anywhere_in_the_catalog():
    from app import catalog

    said = list(_strings(catalog.catalog()))
    assert len(said) > 1500  # labels, tooltips, synonyms, options: the reader is not blind
    offences = [f"{identity_words(text)} in {text!r}" for text in said if identity_words(text)]
    assert not offences, "\n".join(offences)


@pytest.mark.parametrize("name", ["auger", "crossdock"])
def test_the_launchers_say_auger_and_no_identity_word(name):
    text = (REPO / name).read_text(encoding="utf-8")
    assert not identity_words(re.sub(r"\$\{?PATH\b", "", text)), identity_words(text)
    said = [line for line in text.splitlines() if "echo " in line or (line.startswith("#") and not line.startswith("#!"))]
    assert said and not [line for line in said if OLD_NAME.search(line)], [line for line in said if OLD_NAME.search(line)]
    assert not [line for line in said if re.search(r"(?<![/\w])cases?\b", line)]  # the unit of work is an EDA; ${DATA}/cases is a folder


STEPS = [  # one of many kinds: the sentences the screen shows for them
    ("filter", {"where": {"col": "units", "op": ">", "value": 0}}),
    ("dedupe", {"keys": ["shipment_id"], "keep": "last"}),
    ("sort", {"by": [{"col": "ship_date", "dir": "desc"}]}),
    ("running", {"col": "units", "fn": "sum", "by": ["carrier"]}),
    ("rank", {"col": "units"}),
    ("python", {"code": "def node(df):\n    return df.head(100)\n"}),
    *[("view", {"type": kind}) for kind in ("chart", "histogram", "pivot", "stats", "table", "checks", "text")],
]


def test_what_the_running_app_says_holds_no_identity_word(tmp_path):
    from fastapi.testclient import TestClient

    from app import cases
    from app.config import settings
    from app.main import app

    kept = settings.DATA_DIR
    settings.DATA_DIR = tmp_path / "data"
    try:
        client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
        from tests.fixtures.practice import make_practice

        base = f"/api/cases/{make_practice(client)}"
        state = client.get(f"{base}/state?wait=1").json()
        ids = {node["name"]: nid for nid, node in state["recipe"]["nodes"].items()}
        for op, params in STEPS:
            answer = client.post(f"{base}/nodes/{ids['shipments']}/steps", json={"op": op, "params": params})
            assert answer.status_code == 200, f"{op}: {answer.text[:200]}"
        client.post(f"{base}/nodes", json={"kind": "join", "inputs": [ids["shipments"], ids["carriers"]], "params": {"how": "left", "on": [{"left": "carrier", "right": "carrier"}]}})
        client.post(f"{base}/nodes", json={"kind": "group", "inputs": [ids["shipments"]], "params": {"by": ["carrier"], "aggs": [{"agg": "sum", "col": "units"}]}})
        refused = client.post(f"{base}/nodes/{ids['shipments']}/steps", json={"op": "view", "params": {"type": "nope"}}).json()
        state = client.get(f"{base}/state?wait=1").json()
        said = [
            *_strings(state["nodes"]), *_strings(state["history"]), *_strings(client.get(f"{base}/log").json()),
            *_strings(refused), *_strings(client.get("/api/selfcheck").json()), *_strings(client.get("/api/cases").json()),
        ]  # fmt: skip
    finally:
        cases.close_all()
        settings.DATA_DIR = kept
    assert len(said) > 60
    offences = sorted({f"{identity_words(text)} in {text[:160]!r}" for text in said if texts.is_prose(text) and identity_words(text)})
    assert not offences, "\n".join(offences)
    assert not [text for text in said if OLD_NAME.search(text)]
