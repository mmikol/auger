"""QA: the app says little. Labels, numbers and buttons; a refusal is one short line naming its cause (owner, 2026-11-18:
"make sure to desloppify too. There is still alot of unecessary text/summaries").

Counted are words, that is runs holding a letter; numbers are not words, a value put into a text ({…}) is one.

    PAGE_WORDS (8)     a string the page shows (text, label, title, placeholder, aria-label, toast): longer is a sentence
    ERROR_WORDS (16)   a refusal, message and hint together (the page's own and the server's)
    LINE_WORDS (16)    the line a node or a card shows under its name: the step's settings, never prose
    NOTE_WORDS (12)    an import note, without what it quotes from the file

A string over its limit fails unless ALLOWED names it (with digits as #) and says why. Prose tics fail anywhere: "you
can", "this will", "note that", exclamation marks, a teaser that trails off. A node line holds no verb: it lists
settings ("carrier In ("A", "B")", "by region: Sum units"), not what the step does in a sentence.

The server side is read through the API on made-up tables of three domains and languages (no practice data).
"""

from __future__ import annotations

import re

import pytest

from tests.qa import texts
from tests.qa.texts import GAP, REPO

PAGE_WORDS = 8
ERROR_WORDS = 16
LINE_WORDS = 16
NOTE_WORDS = 12

ALLOWED: dict[str, str] = {  # text with digits as # -> why it may be longer than its limit
    "Arrows: move · Enter: rows · F#: rename · Delete · Alt+arrow: move table · #: fit": "the key list a screen reader reads on the tables graph",
}
TICS = re.compile(
    r"\byou (?:can|may|might|need|should|will)\b|\bthis will\b|\bnote that\b|\bplease\b|\bkeep in mind\b|\bdon't worry\b"
    r"|(?<![!=<>])!(?!=)|\.\.\.$",
    re.I,
)
# what the step does, said as a sentence: a node line lists settings instead
VERBS = re.compile(r"\b(?:is|are|was|were|be|been|will|would|can|cannot|could|should|may|might|must|does|did|has|have|had)\b", re.I)


def words(text: str) -> int:
    """Runs of characters holding a letter; a value put in (GAP) counts as one."""
    return len([run for run in text.replace(GAP, " X ").split() if re.search(r"[^\W\d_]", run)])


def allowed(text: str) -> bool:
    return re.sub(r"\d+", "#", text) in ALLOWED


# ---------------------------------------------------------------- the page's own strings

_CSS = re.compile(r"var\(--|\d(?:px|%|em|rem)\b|color-mix\(")
_SELECTOR_PART = re.compile(r"\s*(?:[a-z][\w-]*|[.#\[*:])[\w\-.#\[\]=\"'():>*~+^$|@ ]*")
_TAGS = frozenset("a button input textarea select option summary details label form dialog li ul div span table tr td th svg path".split())
_ERROR_CONTEXT = {"message", "hint", "Error", "ApiError", "throw", "say", "toast"}


def _code_text(text: str) -> bool:
    """CSS, selectors, SQL and Python the page writes for itself or into a code cell: not words for a person."""
    if _CSS.search(text) or texts.looks_like_sql(text) or "def node(" in text:
        return True
    parts = [part.strip() for part in text.split(",")]
    return all(_SELECTOR_PART.fullmatch(part) and (re.search(r"[.#\[:]", part) or part.split()[-1] in _TAGS) for part in parts) and not re.search(r"[A-Z]", text)


def page_strings() -> list[tuple[str, int, str, bool]]:
    """(file, line, text, refusal) for every string the page shows; refusal when it is a message, hint, toast or
    thrown error (by the code right before it)."""
    out = []
    for path in texts.app_js():
        tokens = texts.js_tokens(path.read_text(encoding="utf-8"))
        context: dict[int, bool] = {}
        for at, (kind, line, _value) in enumerate(tokens):
            if kind in ("string", "template"):
                before = {token[2] for token in tokens[max(0, at - 4) : at] if token[0] == "code"}
                context[line] = context.get(line, False) or bool(before & _ERROR_CONTEXT)
        for line, text in texts.js_texts(path):
            if not _code_text(text):
                out.append((str(path.relative_to(REPO)), line, text, context.get(line, False)))
    return out


def test_the_counting_and_the_readers_work():
    assert words("13 rows = 2 title + 1 header") == 3 and words(f"{GAP} of {GAP} rows") == 4 and words("≥ 10 AND < 20") == 1
    assert _code_text(".fe .dp-form-fields input, .fe .pb-body button") and _code_text("textarea, input, select, button")
    assert _code_text("0 0 0 2px var(--focus)") and _code_text("SELECT * FROM input ORDER BY __ord")
    assert not _code_text("Delete node") and not _code_text("Rows not loaded.") and not _code_text("raport, regiony")
    found = page_strings()
    assert len(found) > 1000
    shown = {text for _, _, text, _ in found}
    assert {"Keep", "Remove", "Save as step", "Not saved."} <= shown
    assert any(refusal for _, _, text, refusal in found if text == "Not saved.")


def test_no_string_on_the_page_is_a_sentence():
    long = [
        f"{name}:{line} [{words(text)} words] {text!r}"
        for name, line, text, refusal in page_strings()
        if words(text) > (ERROR_WORDS if refusal else PAGE_WORDS) and not allowed(text)
    ]
    assert not long, f"{len(long)} strings over {PAGE_WORDS} words ({ERROR_WORDS} for a refusal):\n" + "\n".join(long)


def test_no_prose_tics_on_the_page():
    found = [f"{name}:{line} {text!r}" for name, line, text, _ in page_strings() if TICS.search(text)]
    assert not found, "\n".join(found)


def test_the_pages_html_says_little():
    long = []
    for page in (path for path in texts.STATIC.rglob("*.html") if texts.VENDOR not in path.parents):
        for text in texts._markup_texts(page.read_text(encoding="utf-8").split("<script", 1)[0]):
            if words(text) > PAGE_WORDS and not allowed(text):
                long.append(f"{page.relative_to(REPO)} {text!r}")
    assert not long, "\n".join(long)


# ---------------------------------------------------------------- what the server sends to the screen

# Three made-up tables: a Spanish cooperative's harvest (a title line, a footnote, a totals row, decimal commas,
# day-first dates), a Japanese tea list in UTF-8, and Finnish sensor readings with a unit column.
COSECHA = (
    "Cosecha 2026\n"
    "\n"
    "finca;fecha;kilos;precio;variedad;ecologica\n"
    "Las Lomas;03/02/2026;120;1,50;Arbequina;sí\n"
    "El Olivar;04/02/2026;80;1,20;Picual;no\n"
    "Las Lomas;13/02/2026;;1,55;Arbequina;sí\n"
    "Monteviejo;14/02/2026;45;2,10;Hojiblanca;\n"
    "Total;;245;;;\n"
    "Fuente: cooperativa\n"
)
TEA = "銘柄,産地,価格,在庫\n玉露,宇治,3200,12\n煎茶,静岡,1200,40\n番茶,静岡,600,\n抹茶,宇治,4500,3\n"
MITTAUS = "anturi,aika,arvo,yksikkö\nA,2026-01-01T00:00:00+02:00,21.5,C\nB,2026-01-01T01:00:00+02:00,70.1,F\nA,2026-01-01T02:00:00+02:00,,C\n"


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    """(client, base path, {table name: id}) with one step of many kinds and some tables, all on made-up data."""
    from fastapi.testclient import TestClient

    from app import cases
    from app.config import settings
    from app.main import app

    kept = settings.DATA_DIR
    settings.DATA_DIR = tmp_path_factory.mktemp("words") / "data"
    client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
    cid = client.post("/api/cases", json={"name": "Palabras"}).json()["case"]["id"]
    base = f"/api/cases/{cid}"
    files = [("cosecha.csv", COSECHA.encode()), ("tea.csv", TEA.encode()), ("mittaus.csv", MITTAUS.encode())]
    answer = client.post(f"{base}/files", files=[("files", item) for item in files])
    assert answer.status_code == 200 and not answer.json()["failed"], answer.text[:300]
    state = client.get(f"{base}/state?wait=1").json()
    ids = {node["name"]: nid for nid, node in state["recipe"]["nodes"].items()}
    yield client, base, ids, answer.json()
    cases.close_all()
    settings.DATA_DIR = kept


IN_LIST = {"col": "finca", "op": "in", "value": ["Las Lomas", "El Olivar", "Monteviejo", "A", "B", "C", "D"]}
STEPS = [  # (table, op, params) of many kinds; their sentences are what the nodes show
    ("cosecha", "filter", {"where": IN_LIST}),
    ("cosecha", "filter", {"where": {"all": [{"col": "kilos", "op": ">", "value": 50}, {"not": {"col": "variedad", "op": "=", "value": "Picual"}}]}, "mode": "remove"}),
    ("cosecha", "filter", {"where": {"all": [{"col": "precio", "op": ">=", "value": 1}, {"col": "precio", "op": "<", "value": 2}]}}),
    ("cosecha", "filter", {"where": {"any": [{"col": "variedad", "op": "is_blank"}, {"col": "fecha", "op": "between", "value": ["2026-02-01", "2026-02-10"]}]}}),
    ("cosecha", "dedupe", {"keys": None, "keep": "first"}),
    ("cosecha", "sort", {"by": [{"col": "fecha", "dir": "desc"}]}),
    ("cosecha", "fill", {"cols": ["kilos"], "how": "value", "value": 0}),
    ("cosecha", "formula", {"name": "importe", "expr": "kilos * precio"}),
    ("cosecha", "map_values", {"col": "variedad", "map": {"Arbequina": "ARB"}}),
    ("cosecha", "replace", {"cols": ["finca"], "find": "Las", "with": "Los", "mode": "exact"}),
    ("cosecha", "text", {"cols": ["finca"], "fn": "upper"}),
    ("cosecha", "if_else", {"name": "grande", "where1": {"col": "kilos", "op": ">", "value": 100}, "then1": "sí", "otherwise": "no"}),
    ("cosecha", "running", {"col": "kilos", "fn": "sum", "by": ["finca"]}),
    ("cosecha", "rank", {"col": "kilos", "dir": "desc"}),
    ("cosecha", "bands", {"col": "kilos", "how": "count", "n": 3}),
    ("cosecha", "top_rows", {"col": "kilos", "n": 2}),
    ("cosecha", "update", {"set": [{"col": "precio", "expr": "precio * 2"}], "where": {"col": "finca", "op": "contains", "value": "lomas"}}),
    ("tea", "rename", {"map": {"価格": "price"}}),
    ("tea", "drop_columns", {"cols": ["在庫"]}),
    ("tea", "split", {"col": "産地", "by": "岡", "into": ["a", "b"]}),
    ("mittaus", "units", {"col": "arvo", "units_from": "column", "unit_col": "yksikkö", "to": "C", "name": "arvo_c"}),
    ("mittaus", "date_part", {"col": "aika", "part": "week_start"}),
    ("mittaus", "view", {"type": "histogram"}),
]


def _line(sentence: str) -> str:
    """The line under a node's name, as js/views/data/node-words.js nodeSummary makes it: the sentence after its name."""
    return re.sub(r"^[^:]{1,40}:\s*", "", sentence).rstrip(".")


@pytest.fixture(scope="module")
def built(made):
    client, base, ids, _ = made
    for table, op, params in STEPS:
        answer = client.post(f"{base}/nodes/{ids[table]}/steps", json={"op": op, "params": params})
        assert answer.status_code == 200, f"{op}: {answer.text[:300]}"
    cosecha, tea = ids["cosecha"], ids["tea"]
    for kind, inputs, params in (
        ("join", [cosecha, tea], {"how": "left", "on": [{"left": "finca", "right": "銘柄"}]}),
        ("group", [cosecha], {"by": ["finca"], "aggs": [{"agg": "count"}, {"agg": "sum", "col": "kilos"}]}),
        ("append", [tea, tea], {}),
        ("pivot", [cosecha], {"rows": ["finca"], "columns": {"col": "variedad"}, "value": {"agg": "count"}}),
    ):
        answer = client.post(f"{base}/nodes", json={"kind": kind, "inputs": inputs, "params": params})
        assert answer.status_code == 200, f"{kind}: {answer.text[:300]}"
    return client.get(f"{base}/state?wait=1").json()


def test_node_lines_are_settings_not_sentences(made, built):
    client, base, _, _ = made
    lines = []
    for nid, node in built["nodes"].items():
        lines += [("sentence", nid, node["sentence"])] if node.get("sentence") else []
        lines += [("step", nid, said) for said in (node.get("sentences") or {}).values()]
        effects = client.get(f"{base}/nodes/{nid}/steps/effects").json().get("effects") or {}
        lines += [("effect", nid, effect["sentence"]) for effect in effects.values() if effect.get("sentence")]
    assert len(lines) >= len(STEPS) + 4
    bad = []
    for where, nid, sentence in lines:
        line = _line(sentence)
        if words(line) > LINE_WORDS and not allowed(line):
            bad.append(f"{where} {nid} [{words(line)} words] {sentence!r}")
        if VERBS.search(re.sub(r"\bIs (?:not )?null\b", "", line)) or TICS.search(line) or re.search(r"\.\s+[A-Z]", line):
            bad.append(f"{where} {nid} prose: {sentence!r}")
    assert not bad, "\n".join(bad)


def test_filters_read_by_their_formal_operators(built, made):
    _, _, ids, _ = made
    said = [line for line in built["nodes"][ids["cosecha"]]["sentences"].values() if line.startswith("Filter")]
    assert said == [
        'Filter: finca In ("Las Lomas", "El Olivar", "Monteviejo", "A", "B" +2)',
        'Filter: Remove kilos > 50 AND NOT (variedad = "Picual")',
        "Filter: precio ≥ 1 AND < 2",
        "Filter: variedad Is null OR fecha Between 2026-02-01 AND 2026-02-10",
    ]


def test_import_notes_are_one_short_line_each(made):
    client, base, ids, dropped = made
    notes = list(dropped["notes"])
    assert any("footnote" in note for note in notes) and any("totals row" in note for note in notes)
    state = client.get(f"{base}/state?wait=1").json()
    files = state.get("files") or dropped.get("files")
    assert files, sorted(state)
    receipts = [sheet["receipt"]["sentence"] for file in (files.values() if isinstance(files, dict) else files) for sheet in file["sheets"]]
    assert len(receipts) == 3
    bad = []
    for note in notes:
        bare = re.sub(r'"[^"]*"', '"…"', note)  # what it quotes from the file is the file's, not the app's
        if words(bare) > NOTE_WORDS or TICS.search(note) or note.count(". ") > 0:
            bad.append(f"note [{words(bare)} words] {note!r}")
    for receipt in receipts:
        if words(receipt) > NOTE_WORDS + 4 or TICS.search(receipt):
            bad.append(f"receipt [{words(receipt)} words] {receipt!r}")
    assert not bad, "\n".join(bad)


REFUSALS = [  # (method, path with {t} for the harvest table, body)
    ("post", "/nodes/{t}/steps/preview", {"op": "formula", "params": {"name": "x", "expr": "nada + 1"}}),
    ("post", "/nodes/{t}/steps/preview", {"op": "formula", "params": {"name": "x", "expr": "kilos +"}}),
    ("post", "/nodes/{t}/steps/preview", {"op": "filter", "params": {"where": {"col": "nada", "op": "=", "value": 1}}}),
    ("post", "/nodes/{t}/steps/preview", {"op": "filter", "params": {"where": {"col": "kilos", "op": "contains", "value_col": "finca"}}}),
    ("post", "/nodes/{t}/steps/preview", {"op": "set_types", "params": {"columns": {"finca": {"to": "int"}}}}),
    ("post", "/nodes/{t}/steps/preview", {"op": "replace", "params": {"cols": ["finca"], "find": "(", "with": "", "mode": "regex"}}),
    ("post", "/nodes/{t}/steps/preview", {"op": "fill", "params": {"col": "finca", "mode": "median"}}),
    ("post", "/nodes", {"kind": "join", "inputs": ["{t}", "n99"], "params": {"how": "left", "on": []}}),
    ("post", "/nodes", {"kind": "group", "inputs": ["{t}"], "params": {"by": ["nada"], "aggs": [{"agg": "sum", "col": "finca"}]}}),
    ("post", "/nodes", {"kind": "sql", "inputs": [], "params": {"sql": "select * from ninguna"}}),
    ("post", "/sql", {"sql": "select finca + 1 from cosecha"}),
    ("post", "/sql", {"sql": ""}),
    ("post", "/nodes/{t}/edits", {"edits": [{"rid": "4", "col": "kilos", "value": "muchos"}]}),
    ("get", "/nodes/{t}/rows?filter=%7Broto", None),
    ("get", "/nodes/n99/profile", None),
    ("post", "/paste", {"text": ""}),
    ("post", "/functions", {"name": "1 mal", "args": [], "body": "1"}),
]


def test_refusals_name_their_cause_in_one_short_line(made):
    client, base, ids, _ = made
    harvest = ids["cosecha"]
    bad, refused = [], 0
    for method, path, body in REFUSALS:
        path = path.replace("{t}", harvest)
        sent = None if body is None else {**body, **({"inputs": [harvest if item == "{t}" else item for item in body["inputs"]]} if "inputs" in body else {})}
        answer = client.get(base + path) if method == "get" else client.post(base + path, json=sent)
        found = answer.json()
        if path.endswith("/preview"):
            error = None if found.get("ok") else {"message": found.get("error") or "", "hint": None}
        else:
            error = found.get("error") if answer.status_code >= 400 else None
        if not error:
            continue
        refused += 1
        told = f"{error.get('message') or ''} {error.get('hint') or ''}".strip()
        if words(told) > ERROR_WORDS or TICS.search(told):
            bad.append(f"{method.upper()} {path} [{words(told)} words] {told!r}")
    assert refused >= len(REFUSALS) - 3, f"only {refused} of {len(REFUSALS)} were refused"
    assert not bad, "\n".join(bad)
