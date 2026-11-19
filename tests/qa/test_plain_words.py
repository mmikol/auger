"""QA: every word a user reads is a label, a number or a formal data term - never filler, never another product's word.

Three sources are read: (1) the text in the Python source that can reach the screen (error
messages, labels, sentence builders), (2) the text in the JavaScript source that is shown (strings,
template strings, the text and the visible attributes of html templates), both through the careful
extraction of tests/qa/texts.py, and (3) what the running app actually says on the practice case:
the catalog, step sentences, notes, checks, profile, Explore, charts, the deck, the self-check and a
round of provoked errors. None may hold a banned word or the database's own error text.

The rule (tests/qa/texts.py): formal operation terms are the app's vocabulary and are allowed (null, regex, outlier, std dev,
query ...). Banned are analysis jargon the app has no use for (p-value, significant ...), the words of another product
(board, path, Contour, Foundry, Pipeline Builder, Code Workbook, Blueprint, Palantir; see also tests/qa/test_identity.py),
filler prose (just, simply, please ...) and "case" for the user's unit of work, which is an EDA ("Case when", "Upper case"
and "case sensitive" are formal terms and stay).
"""

from __future__ import annotations

import json
from typing import Any, Iterator

import duckdb
import pytest

from tests.qa import texts
from tests.qa.texts import APP, GAP, RAW_DATABASE, REPO, STATIC, banned


def _offences(found: list[tuple[int, str]], name: str) -> list[str]:
    out = []
    for line, text in found:
        words = set(banned(text))
        if words:
            out.append(f"{name}:{line} {sorted(words)} in {text[:140]!r}")
        if RAW_DATABASE.search(text):
            out.append(f"{name}:{line} database error text in {text[:140]!r}")
    return out


# ---------------------------------------------------------------- the extraction itself


def test_the_banned_list_catches_every_form():
    assert banned("p-values, standard errors; Blending; Simpson's; a tuple, its cardinality, a predicate, significant") == [
        "blending", "cardinality", "p-values", "predicate", "significant", "simpson", "standard errors", "tuple",
    ]  # fmt: skip
    # the words of another product, in every form
    assert banned("Add a board to the path; Boards; paths; Contour; Foundry; Pipeline Builder; Code Workbook; Blueprint; Palantir") == [
        "blueprint", "board", "boards", "code workbook", "contour", "foundry", "palantir", "path", "paths", "pipeline builder",
    ]  # fmt: skip
    # filler prose
    assert banned("Simply pick a column. Just do it, please; basically, note that it is easily done in order to ...") == [
        "basically", "easily", "in order to", "just", "note that", "please", "simply",
    ]  # fmt: skip
    # "case" for the unit of work is banned; the formal terms that hold the word are not
    assert banned("New case; this case; your cases; Untitled EDA") == ["case", "cases"]
    assert banned("Case when; Upper case; lower case; Title case; Sentence case; snake case; Trim / case; Case sensitive; case-insensitive") == []
    # formal operation terms are allowed
    assert banned("Fill nulls; Regex; Flag outliers; Std dev; standard deviation; Count distinct; Percentile; query; schema; a node; DataFrame") == []
    # words that only contain a banned one are fine
    assert banned("Clipboard, keyboard, dashboard, xpath, adjust, insignificant, unblended, showcase, lowercase: none of these.") == []
    assert banned("Kestrel Logistics out of Reno NV is late on 47% of delivered shipments.") == []


def test_the_python_reader_finds_messages_and_skips_code(tmp_path):
    source = tmp_path / "sample.py"
    source.write_text(
        '"""A docstring about a query on a node: not shown."""\n'
        "import logging, re\n"
        "log = logging.getLogger('auger.node')\n"
        "PATTERN = re.compile(r'null value')\n"
        "LABELS = {'null': 'Blank cells', 'node kind': 'A table'}\n"
        "def f(name, n):\n"
        '    """Another docstring with null."""\n'
        "    log.warning('the query on node %s failed', name)\n"
        "    if name == 'null value':\n"
        "        raise ValueError(f'The table \"{name}\" has {n:,} rows on this board.')\n"
        "    sql = f'SELECT * FROM {name} WHERE x IS NULL ORDER BY 1'\n"
        "    part = 'CASE WHEN x IS NULL THEN 0 ELSE 1 END'\n"
        "    keys = 'true false null'.split()\n"
        "    return 'Just set the cells to NULL where they are empty.'\n",
        encoding="utf-8",
    )
    found = [text for _, text in texts.python_texts(source)]
    assert found == ["A table", "Blank cells", f'The table "{GAP}" has {GAP} rows on this board.', "Just set the cells to NULL where they are empty."]
    assert [banned(text) for text in found] == [[], [], ["board"], ["just"]]


def test_the_javascript_reader_finds_what_is_shown_and_skips_code(tmp_path):
    source = tmp_path / "sample.js"
    source.write_text(
        "// a comment about a query on a node\n"
        "import { html } from '../../lib.js';\n"
        "const re = /null node/g, half = total / 2 / count;\n"
        "const key = 'node', cls = 'cv-node is-null', sel = '[data-node=\"n1\"] .query';\n"
        "const label = `Pinned to the ${where} slide`;\n"
        "const bad = 'This node is null';\n"
        "const one = 'Outliers';\n"
        "export const View = ({ n }) => html`\n"
        "  <div class=\"ex-node query\" data-kind=\"null\" aria-label=\"The query box\" title=${`Row ${n} of the tuple`}>\n"
        "    <${Button} label=\"Blend\" onClick=${() => go('node')}>Run<//>\n"
        "    <p>It's ${n > 1 ? html`<b>${n} nodes</b>` : 'one row'} so far</p>\n"
        "  </div>`;\n",
        encoding="utf-8",
    )
    found = [text for _, text in texts.js_texts(source)]
    assert found == [
        f"Pinned to the {GAP} slide", "This node is null", "Outliers", f"Row {GAP} of the tuple", f"{GAP} nodes", "one row",
        "The query box", "Blend", "Run", f"It's {GAP} so far",
    ]  # fmt: skip
    assert sorted({word for text in found for word in banned(text)}) == ["blend", "tuple"]


def test_the_readers_see_the_app():
    python = {text for path in texts.app_python() for _, text in texts.python_texts(path)}
    shown = {text for path in texts.app_js() for _, text in texts.js_texts(path)}
    assert len(texts.app_python()) > 50 and len(texts.app_js()) > 55 and len(python) > 1200 and len(shown) > 400
    for known in (  # one from each kind of place, so a reader that goes blind fails here
        "That table no longer exists.",
        "The numbers for the slide cannot be read.",
        f'"{GAP}" is not a date: no {GAP}.',
        "Stop it now",
        "Is it noise?",
        "Hidden sheet, not loaded.",
    ):
        assert known in python, known
    for known in ("Keep", "Title", "Total row"):  # few, and unlikely to be renamed: the page's words are the page's business
        assert known in shown, known


# ---------------------------------------------------------------- the source


def test_no_banned_word_in_the_text_of_the_python_source():
    offences = [found for path in texts.app_python() for found in _offences(texts.python_texts(path), str(path.relative_to(REPO)))]
    assert not offences, "\n".join(offences)


def test_no_banned_word_in_the_text_of_the_javascript_source():
    offences = [found for path in texts.app_js() for found in _offences(texts.js_texts(path), str(path.relative_to(REPO)))]
    assert not offences, "\n".join(offences)


def test_no_banned_word_in_the_pages():
    pages = [path for path in STATIC.rglob("*.html") if texts.VENDOR not in path.parents]
    assert STATIC / "index.html" in pages
    offences = []
    for page in pages:
        shown = texts._markup_texts(page.read_text(encoding="utf-8").split("<script", 1)[0])
        offences += _offences([(0, text) for text in shown], str(page.relative_to(REPO)))
    assert not offences, "\n".join(offences)


def test_the_sql_feature_says_sql_for_what_the_user_writes():
    said = {text for name in ("app/api/sql.py", "app/catalog.py", "app/nodes.py", "app/sqlutil.py") for _, text in texts.python_texts(REPO / name)}
    for known in ("The SQL must be one SELECT statement.", "SQL here can only read the tables of this EDA; {…} is not available.", "SQL over {…}", "The SQL is empty."):
        assert known in said, known
    assert not [text for text in said if banned(text)]


# ---------------------------------------------------------------- the running app


def _strings(value: Any, key: str = "") -> Iterator[tuple[str, str]]:
    """(key, text) for every text inside a JSON value; what the user typed as SQL is not the app speaking."""
    if isinstance(value, str):
        yield key, value
    elif isinstance(value, dict):
        for name, inner in value.items():
            if name not in ("sql", "expr"):
                yield from _strings(inner, name)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner, key)


def _said(answer: Any, where: str) -> list[str]:
    out = []
    for key, text in _strings(answer):
        if not texts.is_prose(text) and key not in ("label", "title", "name", "hint", "message", "text", "sentence", "verdict", "why", "headline"):
            continue
        words = set(banned(text))
        if words or RAW_DATABASE.search(text):
            out.append(f"{where} [{key}] {sorted(words) or 'database error text'} in {text[:160]!r}")
    return out


DELIVERED = {"col": "status", "op": "=", "value": "Delivered"}
LATE_RATE = {
    "kind": "ratio", "name": "Late rate",
    "num": {"agg": "count", "where": {"all": [DELIVERED, {"sql": "delivered_date > promised_date"}]}},
    "den": {"agg": "count", "where": DELIVERED},
}  # fmt: skip
KESTREL = {"col": "carrier", "op": "=", "value": "Kestrel Logistics"}
RENO = {"col": "origin_dc", "op": "=", "value": "Reno NV"}


@pytest.fixture(scope="module")
def practice(tmp_path_factory):
    """(client, base path, shipments id) of the practice case with one step of many kinds on it."""
    from fastapi.testclient import TestClient

    from app import cases
    from app.config import settings
    from app.main import app

    kept = settings.DATA_DIR
    settings.DATA_DIR = tmp_path_factory.mktemp("plain") / "data"
    from tests.fixtures.practice import make_practice

    client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
    cid = make_practice(client)
    base = f"/api/cases/{cid}"
    state = client.get(f"{base}/state?wait=1").json()
    ids = {node["name"]: nid for nid, node in state["recipe"]["nodes"].items()}
    yield client, base, ids
    cases.close_all()
    settings.DATA_DIR = kept


@pytest.fixture(autouse=True)
def data_dir():  # the module keeps one case for all its tests: no fresh folder per test here
    yield


STEPS = [
    ("dedupe", {"keys": None, "keep": "first"}),
    ("dedupe", {"keys": ["shipment_id"], "keep": "last"}),
    ("map_values", {"col": "carrier", "map": {"Summit parcel": "Summit Parcel", "KESTREL LOGISTICS": "Kestrel Logistics", "Kestrel Logisitcs": "Kestrel Logistics"}}),
    ("map_values", {"col": "status", "map": {"DELIVERED": "Delivered", "delivered": "Delivered"}}),
    ("filter", {"where": {"all": [{"col": "units", "op": ">", "value": 0}, {"not": {"col": "status", "op": "=", "value": "Cancelled"}}]}}),
    ("formula", {"name": "days_late", "expr": "delivered_date - promised_date"}),
    ("rename", {"renames": {"dest_region": "region"}}),
    ("fill", {"cols": ["freight_cost"], "how": "value", "value": 0}),
    ("update", {"set": [{"col": "weight_uom", "expr": "NULL"}], "where": {"col": "weight_uom", "op": "=", "value": "lb"}}),
    ("replace", {"cols": ["service_level"], "find": "Ground", "with": "Road", "mode": "exact"}),
    ("sort", {"by": [{"col": "ship_date", "dir": "desc"}]}),
    ("text", {"cols": ["product_family"], "fn": "upper"}),
    ("split", {"col": "order_id", "by": "-", "into": ["order_prefix", "order_number"]}),
    ("drop_columns", {"cols": ["order_prefix"]}),
]
VIEWS = [  # display boards: their names in the path
    *[("view", {"type": kind}) for kind in ("chart", "histogram", "pivot", "stats", "table")],
    ("view", {"type": "pivot", "title": "Late by carrier"}),
]


def test_what_the_app_says_on_the_practice_case_is_plain(practice):
    client, base, ids = practice
    shipments = ids["shipments"]
    offences: list[str] = []
    offences += [line for line in _said(client.get("/api/catalog").json(), "catalog") if "[name]" not in line]  # a field's name is a key ("cases")
    added = 0
    for op, params in [*STEPS, *VIEWS]:
        answer = client.post(f"{base}/nodes/{shipments}/steps", json={"op": op, "params": params})
        offences += _said(answer.json().get("error"), f"step {op}")
        added += answer.status_code == 200
    assert added >= 9 + len(VIEWS), f"only {added} of the {len(STEPS) + len(VIEWS)} steps were accepted: the sentences are not being read"
    joined = client.post(f"{base}/nodes", json={"kind": "join", "inputs": [shipments, ids["carriers"]], "params": {"how": "left", "on": [{"left": "carrier", "right": "carrier"}]}})
    offences += _said(joined.json().get("error"), "join")
    client.post(f"{base}/nodes", json={"kind": "group", "inputs": [shipments], "params": {"by": ["carrier"], "aggs": [{"agg": "count"}, {"agg": "avg", "col": "units"}]}})
    client.post(f"{base}/nodes", json={"kind": "append", "inputs": [ids["lanes"], ids["dc_daily"]], "params": {}})
    state = client.get(f"{base}/state?wait=1").json()
    said = {"nodes": state["nodes"], "history": state["history"], "names": [node["name"] for node in state["recipe"]["nodes"].values()]}
    offences += _said(said, "state")
    assert sum(len(node.get("sentences") or {}) for node in state["nodes"].values()) >= 18
    assert {"Chart", "Histogram", "Pivot table", "Stats", "Table", "Late by carrier"} <= set(state["nodes"][shipments]["sentences"].values())
    explore = {"node": shipments, "measure": LATE_RATE, "scope": None, "path": [], "time": {"col": "ship_date", "grain": "week"}}
    reads = {
        "log": ("get", "/log", None),
        "checks summary": ("get", "/checks/summary", None),
        "join suggestions": ("get", "/join/suggestions", None),
        "deck view": ("get", "/deck/view", None),
        "deck appendix": ("get", "/deck/auto", None),
        "deck check": ("get", "/deck/check", None),
        "charts status": ("get", "/charts/status", None),
        "explore": ("post", "/explore", explore),
        "explore path": ("post", "/explore", {**explore, "path": [KESTREL, RENO]}),
        "explore split": ("post", "/explore", {**explore, "compare": {"kind": "split", "col": "ship_date", "at": "2026-03-09"}}),
        "explore rest": ("post", "/explore", {**explore, "path": [KESTREL], "compare": {"kind": "rest"}}),
        "size it": ("post", "/explore/size", {**explore, "path": [KESTREL, RENO], "benchmark": "rest", "unit_cost": 12.5, "unit_name": "late shipment"}),
        "join preview": ("post", "/join/preview", {"left": shipments, "right": ids["lanes"], "on": [{"left": "origin_dc", "right": "origin_dc"}], "how": "left"}),
        "join suggest": ("post", "/join/suggest", {"left": shipments, "right": ids["carriers"]}),
        # what the display boards read
        "pivot board": ("post", f"/nodes/{shipments}/pivot", {"spec": {"rows": [{"col": "carrier"}, {"col": "ship_date", "grain": "week"}], "across": {"col": "origin_dc"},
                                                                 "values": [{"agg": "count"}, {"agg": "avg", "col": "units"}], "show": "row", "total_row": True, "total_col": True}}),
        "pivot board, no across": ("post", f"/nodes/{shipments}/pivot", {"spec": {"rows": [{"col": "carrier"}], "values": [{"agg": "median", "col": "weight"}], "total_row": True}}),
        "stats board": ("post", f"/nodes/{shipments}/stats", {"columns": None}),
        "histogram of a text": ("post", f"/nodes/{shipments}/histogram", {"col": "carrier", "top": 3}),
        "histogram of a number": ("post", f"/nodes/{shipments}/histogram", {"col": "weight"}),
        "histogram of a date": ("post", f"/nodes/{shipments}/histogram", {"col": "ship_date", "grain": "month"}),
        "plain chart": ("post", "/charts/data", {"spec": {"plain": True, "node": shipments, "type": "bar", "x": {"col": "carrier"},
                                                 "measures": [{"kind": "agg", "agg": "avg", "col": "units", "name": "Average units"}]}}),
    }
    for nid in ids.values():
        for part in ("checks", "profile", "steps/effects", "columns", "rows?limit=5"):
            reads[f"{part} of {nid}"] = ("get", f"/nodes/{nid}/{part}", None)
    answered = 0
    for where, (method, path, body) in reads.items():
        answer = client.get(f"{base}{path}") if method == "get" else client.post(f"{base}{path}", json=body)
        answered += answer.status_code == 200
        offences += _said(answer.json(), where)
    assert answered >= len(reads) - 3, f"only {answered} of {len(reads)} reads answered"
    for chart_type, more in (("bar", {"x": {"col": "carrier"}}), ("line", {"x": {"col": "ship_date", "grain": "week"}}), ("stacked", {"x": {"col": "origin_dc"}, "series": {"col": "carrier"}})):
        spec = {"type": chart_type, "node": shipments, "measure": LATE_RATE, **more}
        offences += _said(client.post(f"{base}/charts/data", json={"spec": spec}).json(), f"chart {chart_type}")
        offences += _said(client.post(f"{base}/pin", json={"chart": spec, "slide": "sl2"}).json(), f"pin {chart_type}")
    for where in ("/deck/view", "/deck/auto", "/deck/check", "/charts/status"):
        offences += _said(client.get(f"{base}{where}").json(), f"after pins {where}")
    offences += _said(client.get("/api/selfcheck").json(), "selfcheck")
    assert not offences, "\n".join(sorted(set(offences)))


ERRORS = [  # (method, path with {n} for the shipments table, body)
    ("post", "/nodes/{n}/steps", {"op": "formula", "params": {"name": "x", "expr": "no_such_column + 1"}}),
    ("post", "/nodes/{n}/steps", {"op": "formula", "params": {"name": "x", "expr": "units +"}}),
    ("post", "/nodes/{n}/steps", {"op": "formula", "params": {"name": "x", "expr": "carrier + 1"}}),
    ("post", "/nodes/{n}/steps", {"op": "formula", "params": {"name": "x", "expr": "CAST(carrier AS INTEGER)"}}),
    ("post", "/nodes/{n}/steps", {"op": "formula", "params": {"name": "x", "expr": "strptime(carrier, '%Y')"}}),
    ("post", "/nodes/{n}/steps", {"op": "formula", "params": {"name": "x", "expr": "no_such_function(units)"}}),
    ("post", "/nodes/{n}/steps", {"op": "formula", "params": {"name": "x", "expr": "sum(units) + units"}}),
    ("post", "/nodes/{n}/steps", {"op": "formula", "params": {"name": "units", "expr": "1"}}),
    ("post", "/nodes/{n}/steps", {"op": "filter", "params": {"where": {"sql": "units >"}}}),
    ("post", "/nodes/{n}/steps", {"op": "filter", "params": {"where": {"sql": "ship_date > 'soon'"}}}),
    ("post", "/nodes/{n}/steps", {"op": "filter", "params": {"where": {"col": "nope", "op": "=", "value": 1}}}),
    ("post", "/nodes/{n}/steps", {"op": "filter", "params": {"where": {"col": "units", "op": "~~", "value": 1}}}),
    ("post", "/nodes/{n}/steps", {"op": "filter", "params": {"where": {"col": "ship_date", "op": ">", "value": "not a date"}}}),
    ("post", "/nodes/{n}/steps", {"op": "replace", "params": {"cols": ["carrier"], "find": "(", "with": "", "mode": "regex"}}),
    ("post", "/nodes/{n}/steps", {"op": "set_types", "params": {"columns": {"carrier": {"to": "int"}}}}),
    ("post", "/nodes/{n}/steps", {"op": "teleport", "params": {}}),
    ("post", "/nodes/{n}/steps", {"op": "update", "params": {"set": [{"col": "units", "expr": "'many'"}]}}),
    ("post", "/nodes/{n}/edits", {"edits": [{"rid": "1", "col": "units", "value": "plenty"}]}),
    ("post", "/nodes/{n}/edits", {"edits": [{"rid": "1", "col": "ship_date", "value": "31/31/2026"}]}),
    ("post", "/nodes", {"kind": "join", "inputs": ["{n}", "n99"], "params": {"how": "left", "on": []}}),
    ("post", "/nodes", {"kind": "join", "inputs": ["{n}", "{n}"], "params": {"how": "sideways", "on": [{"left": "units", "right": "carrier"}]}}),
    ("post", "/nodes", {"kind": "group", "inputs": ["{n}"], "params": {"by": ["nope"], "aggs": [{"agg": "sum", "col": "carrier"}]}}),
    ("post", "/nodes", {"kind": "pivot", "inputs": ["{n}"], "params": {"rows": ["carrier"], "cols": "nope", "agg": "sum", "value": "units"}}),
    ("post", "/nodes", {"kind": "sql", "inputs": [], "params": {"sql": "select * from nowhere"}}),
    ("post", "/nodes", {"kind": "sql", "inputs": [], "params": {"sql": "select units + from shipments"}}),
    ("post", "/nodes", {"kind": "sql", "inputs": [], "params": {"sql": "select carrier + 1 from shipments"}}),
    ("post", "/nodes", {"kind": "sql", "inputs": [], "params": {"sql": "select nope from shipments"}}),
    ("post", "/sql", {"sql": "select * from shipments s join lanes l on s.x = l.y"}),
    ("post", "/sql", {"sql": "select cast(carrier as date) from shipments"}),
    ("post", "/sql", {"sql": "select 1 from shipments group by nope having"}),
    ("post", "/sql", {"sql": "select sum(carrier) from shipments"}),
    ("post", "/sql", {"sql": "select units, count(*) from shipments"}),
    ("post", "/sql", {"sql": "select * from shipments, shipments"}),
    ("post", "/sql", {"sql": "select 1 / 0, 2147483647 * 2147483647 * 2147483647 * 2147483647 * 2147483647"}),
    ("post", "/sql", {"sql": "select list_extract([1], 'a')"}),
    ("post", "/explore", {"node": "{n}", "measure": {"kind": "agg", "agg": "median", "col": "units"}, "scope": None, "path": []}),
    ("post", "/explore", {"node": "{n}", "measure": {"kind": "agg", "agg": "sum", "col": "carrier"}, "scope": None, "path": []}),
    ("post", "/explore", {"node": "{n}", "measure": {"kind": "share", "where": {"sql": "units >"}}, "scope": None, "path": []}),
    ("post", "/explore", {"node": "{n}", "measure": {"kind": "agg", "agg": "count"}, "scope": None, "path": [], "time": {"col": "carrier", "grain": "week"}}),
    ("post", "/explore", {"node": "n99", "measure": {"kind": "agg", "agg": "count"}}),
    ("post", "/explore/size", {"node": "{n}", "measure": {"kind": "agg", "agg": "count"}, "path": [], "benchmark": {"target": "low"}}),
    ("post", "/charts/data", {"spec": {"type": "pie", "node": "{n}"}}),
    ("post", "/charts/data", {"spec": {"type": "line", "node": "{n}", "x": {"col": "carrier", "grain": "week"}}}),
    ("post", "/charts/data", {"spec": {"type": "bar", "node": "{n}", "x": {"col": "units", "bins": ["a"]}}}),
    ("post", "/charts/data", {"spec": {"type": "scatter", "node": "{n}", "x": {"col": "carrier"}, "y": {"col": "status"}}}),
    ("post", "/pin", {"chart": {"type": "bar", "node": "{n}", "x": {"col": "carrier"}}, "slide": "sl77"}),
    ("post", "/join/preview", {"left": "{n}", "right": "{n}", "on": [{"left": "units", "right": "ship_date"}], "how": "left"}),
    ("post", "/deck/boxes", {"slide": "nothing"}),
    ("post", "/deck/export.pptx", {"images": {"ch1": "not a picture"}}),
    ("post", "/paste", {"text": ""}),
    ("get", "/nodes/{n}/rows?filter=%7Bbroken", None),
    ("get", "/nodes/{n}/rows?sort=%5B%7B%22col%22%3A%22nope%22%7D%5D", None),
    ("get", "/nodes/{n}/values?col=nope", None),
    ("get", "/nodes/{n}/rows?at=s999", None),
    ("get", "/nodes/n99/profile", None),
    ("get", "/nodes/{n}/export?format=docx", None),
    ("get", "/docs/secrets", None),
    ("get", "/files/f99/raw", None),
]


@pytest.fixture(scope="module")
def second(practice):
    """(client, base path) of a second, untouched practice case: the provocations must not meet a table that another test broke."""
    from tests.fixtures.practice import make_practice

    client, _, _ = practice
    cid = make_practice(client)
    return client, f"/api/cases/{cid}"


def test_provoked_errors_are_plain_and_never_the_database_speaking(second):
    client, base = second
    offences, refused, crashed = [], 0, []
    for method, path, body in ERRORS:
        path = path.replace("{n}", "n1")
        if path.endswith("/steps"):
            path += "/preview"  # the same check and the same words, and nothing is saved
        sent = json.loads(json.dumps(body).replace("{n}", "n1")) if body is not None else None
        answer = client.get(f"{base}{path}") if method == "get" else client.post(f"{base}{path}", json=sent)
        where = f"{method.upper()} {path} {json.dumps(sent)[:90] if sent else ''}"
        if answer.status_code >= 500:
            crashed.append(f"{where} -> {answer.status_code} {answer.text[:160]}")
            continue
        if path.endswith("/steps/preview"):
            found = answer.json()
            error = None if found.get("ok") else {"message": found.get("error"), "hint": None}
        else:
            error = answer.json()["error"] if answer.status_code >= 400 else None
        if error is None:
            continue
        refused += 1
        assert isinstance(error.get("message"), str) and error["message"].strip(), where
        offences += _said(error, where)
        for text in (error["message"], error.get("hint") or ""):
            if text and not text.rstrip().endswith((".", "?", "!", ":")):
                offences.append(f"{where}: not a sentence: {text[:120]!r}")
    assert not crashed, "\n".join(crashed)
    assert refused >= len(ERRORS) - 5, f"only {refused} of {len(ERRORS)} provocations were refused: they do not test what they should"
    assert not offences, "\n".join(sorted(set(offences)))


MISTAKES = [  # what a user gets wrong in the SQL console or a formula: (query over shipments / lanes, words the answer must hold)
    ("select * from shipments s join lanes l on s.nope = l.origin_dc", 'there is no column called "nope" in "s"'),
    ("select nope from shipments", 'there is no column called "nope"'),
    ("select cast(carrier as date) from shipments", "cannot be read as a date"),
    ("select cast(carrier as timestamp) from shipments", "cannot be read as a date and time"),
    ("select cast(carrier as integer) from shipments", "cannot be read as a whole number"),
    ("select strptime(carrier, '%Y') from shipments", 'does not fit the date pattern "%Y"'),
    ("select date '2026-13-45'", 'the value "2026-13-45" cannot be read as a date'),
    ("select * from shipments, shipments", 'the table "shipments" is used twice'),
    ("select origin_dc from shipments s, lanes l", 'more than one table has a column called "origin_dc"'),
    ("select 2147483647 * 2147483647 * 2147483647 * 2147483647 * 2147483647", "a number became too large to work with"),
    ("select cast(units * 100000 as tinyint) from shipments", "a number became too large to work with"),
    ("select units, count(*) from shipments", "it mixes a total (such as sum or count) with values from single rows"),
    ("select sum(carrier) from shipments", '"sum" cannot be used with text'),
    ("select carrier + 1 from shipments", '"+" cannot be used with text and a whole number'),
    ("select * from shipments where count(*) > 1", "a condition is tried on one row at a time"),
    ("select units + from shipments", 'there is a typing mistake near "from"'),
    ("select * from shipments where carrier = 'Kestrel", "a quote is opened but never closed"),
    ("select no_such_function(units) from shipments", 'there is no function called "no_such_function"'),
    ("select * from nowhere", 'there is no table called "nowhere"'),
    ("select units from shipments group by", "it stops too early, something is missing at the end"),
]


def _without_quotes(text: str) -> str:
    """The text in small letters without what stands in quotes: those are the user's own words."""
    out, quote = [], ""
    for ch in text.lower():
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        else:
            out.append(ch)
    return "".join(out)


def _shared(a: str, b: str) -> str:
    """The longest run of characters two texts have in common."""
    best, row = "", [0] * (len(b) + 1)
    for i in range(1, len(a) + 1):
        new = [0] * (len(b) + 1)
        for j in range(1, len(b) + 1):
            if a[i - 1] == b[j - 1]:
                new[j] = row[j - 1] + 1
                if new[j] > len(best):
                    best = a[i - new[j] : i]
        row = new
    return best


@pytest.mark.parametrize("query, says", MISTAKES)
def test_a_mistake_in_sql_is_answered_in_the_apps_own_words(second, query, says):
    from app import cases, engine

    client, base = second
    case = cases.get(base.rsplit("/", 1)[1])
    answer = client.post(f"{base}/sql", json={"sql": query})
    assert answer.status_code == 400, answer.text[:200]
    error = answer.json()["error"]
    told = f"{error['message']} {error.get('hint') or ''}"
    assert says in error["message"], told
    assert error["message"].startswith("The SQL does not work: ") and not RAW_DATABASE.search(told) and not banned(told)
    # what the database itself says about the same query must not be what the user is shown
    tables = ", ".join(f"{name} AS (SELECT * FROM {engine.ensure(case, nid)})" for name, nid in (("shipments", "n1"), ("lanes", "n2")))
    with pytest.raises(duckdb.Error) as raw:
        case.query(f"WITH {tables} {query}")
    said = str(raw.value).split("\n\nLINE")[0]
    common = _shared(_without_quotes(told), _without_quotes(said)).strip()
    assert len(common) < 24, f"the answer repeats the database: {common!r}\n  app: {told}\n  database: {said}"


BIG = {"col": "units", "op": ">", "value": 100}
BY_DAY = [{"col": "ship_date", "dir": "asc"}]
OPERATIONS = [  # the calculating and reshaping steps (SPEC 15), each with every setting that changes its sentence
    ("running", {"col": "units", "fn": "pct", "by": ["carrier"], "order": BY_DAY}),
    ("number_rows", {"by": ["carrier"], "order": BY_DAY}),
    ("moving", {"col": "units", "fn": "sum", "n": 7, "by": ["carrier"], "order": BY_DAY}),
    ("shift", {"col": "status", "fn": "next", "n": 2, "by": ["carrier"]}),
    ("change", {"col": "units", "fn": "percent", "n": 3}),
    ("rank", {"col": "units", "dir": "asc", "ties": "dense", "by": ["carrier"]}),
    ("share", {"col": "units", "fn": "diff", "by": ["carrier"]}),
    ("scale", {"col": "units", "how": "spread", "by": ["carrier"]}),
    ("flag_unusual", {"col": "units", "how": "fence"}),
    ("flag_unusual", {"col": "units", "k": 2}),
    ("bands", {"col": "units", "how": "count", "n": 4}),
    ("bands", {"col": "units", "how": "edges", "edges": [10, 100]}),
    ("date_part", {"col": "ship_date", "part": "week_start"}),
    ("date_diff", {"col": "ship_date", "to": "promised_date", "unit": "weeks"}),
    ("if_else", {"name": "size", "where1": BIG, "then1": "big", "otherwise": "small"}),
    ("if_else", {"name": "load", "cases": [{"where": BIG, "then": {"col": "units"}}, {"where": {"col": "units", "op": "is_blank"}, "then": {"expr": "0"}}], "otherwise": 1}),
    ("moving", {"col": "units", "fn": "median", "span": "time", "n": 7, "unit": "days", "centre": True, "partial": True, "order": BY_DAY}),
    ("shift", {"col": "status", "fn": "first", "by": ["carrier"], "order": BY_DAY}),
    ("rank", {"col": "units", "ties": "groups", "n": 4}),
    ("running", {"col": "units", "fn": "distinct", "by": ["carrier"]}),
    ("share", {"col": "units", "fn": "median", "by": ["carrier"]}),
    ("date_part", {"col": "ship_date", "part": "hour_start", "name": "ship_time"}),
    ("date_diff", {"col": "ship_date", "against": "today", "unit": "years"}),
    ("date_add", {"col": "ship_date", "n": -2, "unit": "weeks"}),
    ("date_add", {"col": "ship_date", "amount": "column", "other": "units", "unit": "hours", "name": "ship_later"}),
    ("date_text", {"col": "ship_date", "format": "custom", "pattern": "%d/%m/%Y"}),
    ("time_zone", {"col": "ship_time", "from": "UTC", "to": "America/Chicago"}),
    ("math", {"col": "units", "fn": "divide", "with": "column", "other": "units"}),
    ("math", {"col": "units", "fn": "convert", "units": "kg_lb"}),
    ("random", {"how": "bell", "mean": 100, "spread": 15}),
    ("round", {"col": "units", "fn": "floor", "multiple": 5, "name": "units_5"}),
    ("clip", {"col": "units", "low": 0, "high": 500, "name": "units_capped"}),
    ("extract", {"col": "order_id", "part": "after", "find": "-"}),
    ("text_flag", {"col": "carrier", "how": "starts", "find": "kes"}),
    ("text_length", {"col": "carrier"}),
    ("pad", {"col": "units", "width": 6, "name": "units_padded"}),
    ("across", {"cols": ["ship_date", "promised_date"], "fn": "first"}),
    ("fill", {"col": "units", "mode": "median", "by": ["carrier"]}),
    ("top_rows", {"col": "units", "n": 50, "which": "bottom", "by": ["carrier"]}),
    ("keep_frequent", {"col": "carrier", "n": 3}),
    ("json_fields", {"col": "order_id", "fields": {"detail.size": "", "items[1]": "first item"}, "prefix": "order_"}),
    ("sample", {"how": "percent", "n": 50, "by": ["carrier"]}),
    ("encode", {"cols": ["carrier"], "fn": "base64", "name": "carrier_coded"}),
    ("similar", {"col": "carrier", "against": "text", "text": "kestrel", "how": "score"}),
    ("number_text", {"cols": ["units"], "places": 1, "before": "$"}),
    ("make_id", {"cols": ["order_id", "carrier"]}),
    ("units", {"col": "weight", "units_from": "column", "unit_col": "weight_uom", "to": "lb", "name": "weight_lb", "unit_name": "uom_lb"}),
    ("units", {"col": "order_id", "mode": "split"}),
    ("python", {"code": "def node(df):\n    # Kept the first hundred rows\n    return df.head(100)\n"}),
    ("tidy_names", {"style": "upper", "cols": ["promised_date"]}),  # last: it renames a column
]
TABLES = [
    ("pivot", {"rows": ["carrier"], "columns": {"col": "status"}, "value": {"agg": "count"}, "show": "row", "total_row": True, "total_col": True}),
    ("describe", {}),
    ("relate", {}),
    ("count_values", {"columns": ["carrier", "status"]}),
    ("transpose", {}),
    ("explode", {"col": "order_id", "by": "-"}),
]


def test_every_operation_speaks_plainly_on_the_practice_case(second):
    from app import nodes, steps

    client, base = second
    by_hand_or_plain = {"set_types", "keep_columns", "reorder_columns", "edit_cells", "delete_rows", "merge_columns", "add_rows", "sql"}  # sql: "SQL: <its comment>"
    assert {op for op, _ in OPERATIONS} | {op for op, _ in STEPS} | by_hand_or_plain == set(steps.OPS)
    combine = {"lookup", "sequence", "blank", "branch"}  # their sentences: tests/verification/parity/test_combine_tables.py
    assert {kind for kind, _ in TABLES} == set(nodes.KINDS) - {"source", "join", "append", "group", "unpivot", "sql"} - combine - {"python"}  # its sentence: tests/verification/code
    copy = client.post(f"{base}/nodes/n1/duplicate").json()["id"]
    offences = []
    for op, params in OPERATIONS:
        answer = client.post(f"{base}/nodes/{copy}/steps", json={"op": op, "params": params})
        assert answer.status_code == 200, f"{op}: {answer.text[:200]}"
    small = client.post(f"{base}/nodes", json={"kind": "group", "inputs": [copy], "params": {"by": ["carrier"], "aggs": [{"agg": "count"}]}}).json()["id"]
    for kind, params in TABLES:
        answer = client.post(f"{base}/nodes", json={"kind": kind, "inputs": [small if kind == "transpose" else copy], "params": params})
        assert answer.status_code == 200, f"{kind}: {answer.text[:200]}"
    state = client.get(f"{base}/state?wait=1").json()
    assert len(state["nodes"][copy]["sentences"]) >= len(OPERATIONS)
    assert all(node["status"] == "ok" for node in state["nodes"].values())
    said = {"nodes": state["nodes"], "names": [node["name"] for node in state["recipe"]["nodes"].values()]}
    offences += _said(said, "state")
    for nid in state["nodes"]:
        offences += _said(client.get(f"{base}/nodes/{nid}/rows?limit=3").json(), f"rows of {nid}")
    offences += _said(client.get(f"{base}/log").json(), "log")
    assert not offences, "\n".join(sorted(set(offences)))


def test_no_file_of_the_app_was_missed():
    ours = [path for path in APP.rglob("*") if path.is_file() and "__pycache__" not in path.parts and texts.VENDOR not in path.parents]
    assert {path.suffix for path in ours} == {".py", ".js", ".css", ".html"}  # css holds no words; the pages are read above
    assert {path for path in ours if path.suffix in (".py", ".js")} == {*texts.app_python(), *texts.app_js()}
