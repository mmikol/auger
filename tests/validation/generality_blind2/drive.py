"""The second blind battery's driver: each dataset through the HTTP API, the way the page calls it (agent blind2).

    bench = Bench(folder)            one TestClient on a data folder of its own; one EDA per dataset
    loaded = bench.load(dataset)     the files posted once; the table under test, its columns and its rows read back
    STAGES[stage](dataset, loaded)   one stage; it asserts

Columns are picked by the family the app reports (never by their names), operations are named by op / kind ids only,
and every number a stage expects is worked out again here in plain Python from the rows the app gave back, except in
"types", "values" and "units", which hold the app to what the dataset says a person reads in the file.
"""

from __future__ import annotations

import csv
import io
import math
import os
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from tests.validation.generality_blind2.datasets import Col, Dataset

NUMBERS = ("int", "decimal")
DATES = ("date", "datetime")
BIDI = dict.fromkeys(map(ord, "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff"))
SCRIPT_MB = 1024  # AUGER_PY_MB a downloaded script.py is run with here
PEAKS: dict[str, float] = {}  # dataset -> MB the script.py run held at most (for the report)


def qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


SPACES = dict.fromkeys(map(ord, "\u00a0\u202f\u2007"), " ")  # the import's own visible step "Trim / case: clean" makes them plain
# Romanian ş ţ (cedilla, Windows-1250) and ș ț (comma below, ISO-8859-16) are the same bytes: either is the letter written
ROMANIAN = str.maketrans("şţŞŢ", "șțȘȚ")


def plain_text(value: Any) -> str:
    """Text as a person compares it: one normal form, no invisible direction marks, plain spaces, one kind of line
    end, trimmed."""
    text = unicodedata.normalize("NFC", str(value)).translate(BIDI).translate(SPACES).translate(ROMANIAN)
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def moment(value: Any) -> datetime | None:
    """A date or date-time the app wrote ("2026-03-15", "2026-03-15 14:05:33.12", "...T...") as a datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)
    text = str(value).strip().replace("T", " ")
    if "+" in text[10:] or text.endswith("Z"):
        raise AssertionError(f"a date-time with a zone: {value!r}")
    head, _, frac = text.partition(".")
    found = datetime.fromisoformat(head) if len(head) > 10 else datetime.fromisoformat(head + " 00:00:00")
    return found + timedelta(microseconds=int((frac + "000000")[:6])) if frac else found


def close(a: Any, b: Any, rel: float = 1e-9) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b or a == b and type(a) is type(b)
    try:
        x, y = float(a), float(b)
    except (TypeError, ValueError):
        return a == b
    return math.isclose(x, y, rel_tol=rel, abs_tol=rel)


def same_cell(ours: Any, theirs: Any, family: str) -> bool:
    """Two readings of one cell of a column of `family` agree."""
    if ours is None or theirs is None or ours == "" or theirs == "":
        return (ours in (None, "")) and (theirs in (None, ""))
    if family in NUMBERS:
        return close(ours, theirs)
    if family in DATES:
        return moment(ours) == moment(theirs)
    if family == "bool":
        return str(ours).lower() == str(theirs).lower()
    return ours == theirs


# ---------------------------------------------------------------- the app, over HTTP


class Lab:
    """One EDA and the calls the page makes on it."""

    def __init__(self, client: TestClient, name: str) -> None:
        self.client = client
        made = client.post("/api/cases", json={"name": name})
        assert made.status_code == 200, made.text[:300]
        self.root = f"/api/cases/{made.json()['case']['id']}"

    def get(self, path: str, **params: Any) -> Any:
        answer = self.client.get(f"{self.root}/{path}", params=params)
        assert answer.status_code == 200, f"GET {path}: {answer.status_code} {answer.text[:600]}"
        return answer.json()

    def post(self, path: str, body: Any = None) -> Any:
        answer = self.client.post(f"{self.root}/{path}", json=body if body is not None else {})
        assert answer.status_code == 200, f"POST {path} {str(body)[:300]}: {answer.status_code} {answer.text[:600]}"
        return answer.json()

    def state(self) -> dict:
        return self.get("state", wait=1)

    def built(self, nid: str) -> dict:
        found = self.state()["nodes"][nid]
        assert found.get("status") == "ok" and not found.get("error"), f"table {nid}: {found.get('status')} {found.get('error')}"
        return found

    def node(self, kind: str, inputs: list, params: dict) -> str:
        nid = self.post("nodes", {"kind": kind, "inputs": inputs, "params": params})["id"]
        self.built(nid)
        return nid

    def step(self, nid: str, op: str, params: dict) -> str:
        sid = self.post(f"nodes/{nid}/steps", {"op": op, "params": params})["step_id"]
        self.built(nid)
        return sid

    def steps(self, nid: str) -> list[dict]:
        return self.state()["recipe"]["nodes"][nid]["steps"]

    def rows(self, nid: str, at: str | None = None) -> tuple[list[dict], list[list]]:
        """Every row of a table (the row id left out), a page of 1,000 at a time."""
        found: list[list] = []
        columns: list[dict] = []
        while True:
            params: dict = {"offset": len(found), "limit": 1000}
            if at:
                params["at"] = at
            page = self.get(f"nodes/{nid}/rows", **params)
            columns = page["columns"]
            found.extend(row[1:] for row in page["rows"])
            if not page["rows"] or len(found) >= page["total"]:
                return columns, found

    def csv(self, nid: str) -> list[list[str]]:
        answer = self.client.get(f"{self.root}/nodes/{nid}/export", params={"format": "csv"})
        assert answer.status_code == 200, answer.text[:400]
        return list(csv.reader(io.StringIO(answer.content.decode("utf-8-sig"), newline="")))


@dataclass
class Loaded:
    lab: Lab
    answer: dict = field(default_factory=dict)
    status: int = 0
    nid: str | None = None
    columns: list[dict] = field(default_factory=list)
    rows: list[list] = field(default_factory=list)
    error: str | None = None  # why the table could not be read back
    seconds: float = 0.0  # how long the import took

    def index(self, name: str) -> int:
        return [c["name"] for c in self.columns].index(name)

    def values(self, name: str) -> list:
        i = self.index(name)
        return [row[i] for row in self.rows]

    def of(self, *families: str) -> list[dict]:
        return [c for c in self.columns if c["family"] in families]

    def number(self) -> dict | None:
        """The first number column with two filled values or more."""
        return next((c for c in self.of(*NUMBERS) if sum(v is not None for v in self.values(c["name"])) >= 2), None)

    def labels(self, other_than: str | None = None, most: int = 20) -> list[dict]:
        """Text (then yes / no) columns of 2 to `most` different values, fewest first; in a table where no column
        has two, those of one value (a table of one row)."""
        found = []
        for c in self.of("text") + self.of("bool"):
            n = len({v for v in self.values(c["name"]) if v is not None})
            if c["name"] != other_than and 1 <= n <= most:
                found.append((n < 2, c["family"] != "text", n, c))
        if any(not single for single, *_ in found):
            found = [item for item in found if not item[0]]
        return [item[-1] for item in sorted(found, key=lambda item: item[:3])]

    def when(self) -> dict | None:
        return next((c for c in self.of(*DATES) if any(v is not None for v in self.values(c["name"]))), None)


class Bench:
    """The app on a data folder of its own; one EDA per dataset, made once."""

    def __init__(self, folder: Path) -> None:
        from app import cases
        from app.config import settings
        from app.main import app

        self.settings, self.cases, self.folder = settings, cases, folder
        self.before = settings.DATA_DIR
        settings.DATA_DIR = folder
        self.client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
        self.loaded: dict[str, Loaded] = {}

    def close(self) -> None:
        self.cases.close_all()
        self.settings.DATA_DIR = self.before

    def load(self, ds: Dataset) -> Loaded:
        if ds.name in self.loaded:
            return self.loaded[ds.name]
        self.cases.close_all()  # one dataset at a time is open: the EDAs of the others are closed (they reopen when used)
        lab = Lab(self.client, ds.name)
        got = Loaded(lab)
        self.loaded[ds.name] = got
        began = time.perf_counter()
        answer = self.client.post(f"{lab.root}/files", files=[("files", (name, content, "application/octet-stream")) for name, content in ds.files])
        got.seconds = time.perf_counter() - began
        got.status = answer.status_code
        try:
            got.answer = answer.json()
        except ValueError:
            got.error = f"the import answered {answer.status_code}: {answer.text[:400]}"
            return got
        if answer.status_code != 200 or ds.refused:
            return got
        names = {nid: node["name"] for nid, node in got.answer["recipe"]["nodes"].items()}
        added = got.answer.get("added") or []
        if ds.table:
            picked = [nid for nid in added if names[nid] == ds.table or names[nid].endswith(ds.table)]
            got.nid = picked[0] if picked else None
        else:
            got.nid = added[0] if added else None
        if got.nid is None:
            got.error = f"no table {ds.table or ''} added: added {[names[n] for n in added][:8]}, failed {got.answer.get('failed')}, notes {str(got.answer.get('notes'))[:400]}"
            return got
        try:
            lab.built(got.nid)
            got.columns, got.rows = lab.rows(got.nid)
        except AssertionError as error:
            got.error = str(error)
        return got


# ---------------------------------------------------------------- the stages


def _ready(loaded: Loaded) -> None:
    assert loaded.error is None, loaded.error


def _named(loaded: Loaded, col: Col) -> dict:
    """The app's column for a dataset column: the same name, or the one name holding every word of it."""
    if isinstance(col.name, str):
        for c in loaded.columns:
            if plain_text(c["name"]) == plain_text(col.name):
                return c
        raise AssertionError(f"no column {col.name!r}: the app has {[c['name'] for c in loaded.columns]}")
    hits = [c for c in loaded.columns if all(part.casefold() in c["name"].casefold() for part in col.name)]
    assert len(hits) == 1, f"one column named with {col.name}: the app has {[c['name'] for c in loaded.columns]}"
    return hits[0]


def stage_import(ds: Dataset, loaded: Loaded) -> None:
    assert loaded.status in (200, 400), f"the import answered {loaded.status}: {str(loaded.answer)[:400]}"
    if ds.refused:
        failed = {item["name"]: item["message"] for item in loaded.answer.get("failed") or []} if loaded.status == 200 else {}
        said = str(loaded.answer)
        for name in ds.refused:
            assert name in failed or name in said, f"{name} not refused by name: {said[:500]}"
            assert name not in failed or name in failed[name], f"the message for {name} does not name it: {failed[name]}"
        assert not loaded.answer.get("added"), f"tables added from empty files: {loaded.answer.get('added')}"
        return
    assert loaded.status == 200, f"the import answered {loaded.status}: {str(loaded.answer)[:400]}"
    _ready(loaded)
    if ds.tables is not None:
        assert len(loaded.answer["added"]) == ds.tables, f"{len(loaded.answer['added'])} tables added, not {ds.tables}; notes {str(loaded.answer.get('notes'))[:600]}"
    names = [_named(loaded, col)["name"] for col in ds.cols]
    assert len(set(names)) == len(names), names
    extra = [c["name"] for c in loaded.columns if c["name"] not in names]
    for name in extra:  # a column nobody wrote (a trailing delimiter) may stand only if it holds nothing
        assert all(v in (None, "") for v in loaded.values(name)), f"a column {name!r} the file does not have, holding {loaded.values(name)[:5]}"
    assert len(loaded.rows) == ds.rows, f"{len(loaded.rows)} rows, not {ds.rows}"
    if ds.seconds is not None:
        assert loaded.seconds <= ds.seconds, f"the import took {loaded.seconds:.0f} s, more than {ds.seconds:.0f} s"


def stage_types(ds: Dataset, loaded: Loaded) -> None:
    _ready(loaded)
    wrong = []
    for col in ds.cols:
        found = _named(loaded, col)
        if found["family"] not in col.family:
            wrong.append(f"{found['name']}: {found['family']}, not {'/'.join(col.family)}")
    assert not wrong, "; ".join(wrong)


def _matches(values: list, col: Col, family: str) -> str | None:
    """None when `values` (one column read back, of `family`) are the dataset's, else what differs first."""
    if family == "text":
        want = col.written if col.written is not None else col.values
        for n, (got, exp) in enumerate(zip(values, want)):
            if (got is None) != (exp is None) or (got is not None and plain_text(got) != plain_text(exp)):
                return f"row {n + 1}: {got!r}, written {exp!r}"
        return None
    if family == "other":
        want = col.written if col.written is not None else col.values
        filled = sum(v is not None for v in values)
        return None if filled == sum(v is not None for v in want) else f"{filled} filled cells"
    if family in NUMBERS:
        for scale in ((1.0, 0.01) if col.percent else (1.0,)):
            bad = next(((n, got, exp) for n, (got, exp) in enumerate(zip(values, col.values)) if not close(got, None if exp is None else exp * scale)), None)
            if bad is None:
                return None
        n, got, exp = bad
        return f"row {n + 1}: {got!r}, not {exp!r} (written {col.written[n] if col.written else exp!r})"
    if family in DATES:
        for n, (got, exp) in enumerate(zip(values, col.values)):
            seen = moment(got)
            if family == "date" or isinstance(exp, datetime) is False:
                ok = seen is not None and exp is not None and seen.date() == (exp.date() if isinstance(exp, datetime) else exp) and (family == "date" or seen.time() == datetime.min.time())
                ok = ok or (seen is None and exp is None)
            else:
                ok = seen == exp
            if not ok:
                return f"row {n + 1}: {got!r}, not {exp!r} (written {col.written[n] if col.written else exp!r})"
        return None
    if family == "bool":
        for n, (got, exp) in enumerate(zip(values, col.values)):
            if got is not exp and not (got is None and exp is None):
                return f"row {n + 1}: {got!r}, not {exp!r} (written {col.written[n] if col.written else exp!r})"
        return None
    return f"family {family}"


def stage_values(ds: Dataset, loaded: Loaded) -> None:
    """Every cell of every column: the dataset's value under the family read, or the cell as written when it stays text."""
    _ready(loaded)
    assert len(loaded.rows) == ds.rows, f"{len(loaded.rows)} rows, not {ds.rows}"
    wrong = []
    for col in ds.cols:
        found = _named(loaded, col)
        family = found["family"]
        if family not in col.family and family != "text":
            wrong.append(f"{found['name']}: read as {family}, first values {loaded.values(found['name'])[:3]}, written {(col.written or col.values)[:3]}")
            continue
        differs = _matches(loaded.values(found["name"]), col, family)
        if differs:
            wrong.append(f"{found['name']} ({family}): {differs}")
    assert not wrong, " | ".join(wrong)


def _filter_plan(loaded: Loaded) -> list[tuple[dict, int, list]]:
    """Filters made from the rows read back: (where, rows kept, the kept rows) - a number above its middle value,
    the most common value of a label column, a day on or after the middle day."""
    plans = []
    number = loaded.number()
    if number:
        filled = sorted(v for v in loaded.values(number["name"]) if v is not None)
        middle = filled[len(filled) // 2]
        i = loaded.index(number["name"])
        kept = [row for row in loaded.rows if row[i] is not None and row[i] > middle]
        plans.append(({"col": number["name"], "op": ">", "value": middle}, len(kept), kept))
    labels = loaded.labels()
    texts = [c for c in labels if c["family"] == "text"] or loaded.of("text")
    if texts and any(v is not None for v in loaded.values(texts[0]["name"])):
        i = loaded.index(texts[0]["name"])
        common = Counter(row[i] for row in loaded.rows if row[i] is not None).most_common(1)[0][0]
        kept = [row for row in loaded.rows if row[i] == common]
        plans.append(({"col": texts[0]["name"], "op": "=", "value": common}, len(kept), kept))
    when = loaded.when()
    if when:
        i = loaded.index(when["name"])
        filled = sorted(moment(v) for v in loaded.values(when["name"]) if v is not None)
        middle = filled[len(filled) // 2]
        text = middle.date().isoformat() if when["family"] == "date" else middle.isoformat(sep=" ")
        kept = [row for row in loaded.rows if row[i] is not None and moment(row[i]) >= middle]
        plans.append(({"col": when["name"], "op": ">=", "value": text}, len(kept), kept))
    return plans


def _same_rows(got: list[list], want: list[list], columns: list[dict]) -> str | None:
    if len(got) != len(want):
        return f"{len(got)} rows, not {len(want)}"
    for n, (a, b) in enumerate(zip(got, want)):
        for c, x, y in zip(columns, a, b):
            if not same_cell(x, y, c["family"]):
                return f"row {n + 1}, {c['name']}: {x!r} against {y!r}"
    return None


def stage_filter(ds: Dataset, loaded: Loaded) -> None:
    _ready(loaded)
    plans = _filter_plan(loaded)
    assert plans, "no column to filter on"
    lab, wrong = loaded.lab, []
    for where, count, kept in plans:
        branch = lab.node("branch", [loaded.nid], {})
        lab.step(branch, "filter", {"where": where, "mode": "keep"})
        columns, got = lab.rows(branch)
        differs = _same_rows(got, kept, columns)
        if differs:
            wrong.append(f"{where}: {differs}")
    assert not wrong, " | ".join(wrong)


def stage_computed(ds: Dataset, loaded: Loaded) -> None:
    _ready(loaded)
    lab, plans = loaded.lab, []
    number = loaded.number()
    if number:
        plans.append(("b2_number", f"{qi(number['name'])} * 2 + 1", number, lambda v: None if v is None else v * 2 + 1))
    when = loaded.when()
    if when and when["family"] == "date":
        plans.append(("b2_day", f"{qi(when['name'])} + 1", when, lambda v: None if v is None else moment(v) + timedelta(days=1)))
    elif when:
        plans.append(("b2_hour", f"{qi(when['name'])} + INTERVAL 1 HOUR", when, lambda v: None if v is None else moment(v) + timedelta(hours=1)))
    texts = loaded.of("text")
    if texts:
        plans.append(("b2_text", f"{qi(texts[0]['name'])} || '|'", texts[0], lambda v: None if v is None else v + "|"))
    assert plans, "no column to compute from"
    branch = lab.node("branch", [loaded.nid], {})
    for name, expr, _, _ in plans:
        lab.step(branch, "formula", {"to": "one", "name": name, "expr": expr})
    columns, got = lab.rows(branch)
    names = [c["name"] for c in columns]
    wrong = []
    for name, expr, source, work in plans:
        i, j = names.index(name), names.index(source["name"])
        family = columns[i]["family"]
        for n, row in enumerate(got):
            want = work(row[j])
            if not same_cell(row[i], want, family):
                wrong.append(f"{expr} row {n + 1}: {row[i]!r}, not {want!r}")
                break
    assert not wrong, " | ".join(wrong)


def _group_plan(loaded: Loaded) -> tuple[list[dict], list[dict], list[str]]:
    labels = loaded.labels(most=10_000)
    by = [{"col": labels[0]["name"]}] if labels else []
    aggs, kinds = [{"agg": "count"}], ["count"]
    number = loaded.number()
    if number:
        aggs.append({"agg": "sum", "col": number["name"]})
        kinds.append("sum")
    when = loaded.when()
    if when:
        aggs.append({"agg": "min", "col": when["name"]})
        kinds.append("min")
    return by, aggs, kinds


def _grouped(loaded: Loaded, by: list[dict], aggs: list[dict]) -> dict:
    """{key: [count, sum, min ...]} worked out in Python from the rows read back."""
    key_at = [loaded.index(b["col"]) for b in by]
    groups: dict[tuple, list[list]] = {}
    for row in loaded.rows:
        groups.setdefault(tuple(row[i] for i in key_at), []).append(row)
    found = {}
    for key, rows in groups.items():
        cells = []
        for agg in aggs:
            if agg["agg"] == "count":
                cells.append(len(rows))
                continue
            i = loaded.index(agg["col"])
            filled = [row[i] for row in rows if row[i] is not None]
            if agg["agg"] == "sum":
                cells.append(math.fsum(filled) if filled else None)
            else:
                cells.append(min(filled, key=moment) if filled else None)
        found[key] = cells
    return found


def stage_group(ds: Dataset, loaded: Loaded) -> None:
    _ready(loaded)
    by, aggs, _ = _group_plan(loaded)
    lab = loaded.lab
    table = lab.node("group", [loaded.nid], {"by": by, "aggs": aggs})
    columns, got = lab.rows(table)
    want = _grouped(loaded, by, aggs)
    assert len(got) == len(want), f"{len(got)} groups, not {len(want)}"
    families = [c["family"] for c in columns[len(by):]]
    for row in got:
        key = tuple(row[: len(by)])
        assert key in want, f"group {key!r} is not in the rows: {list(want)[:5]}"
        for family, x, y, agg in zip(families, row[len(by):], want[key], aggs):
            assert same_cell(x, y, family if agg["agg"] != "sum" else "decimal"), f"group {key!r} {agg}: {x!r}, not {y!r}"


def stage_pivot(ds: Dataset, loaded: Loaded) -> None:
    _ready(loaded)
    labels = [c for c in loaded.labels() if None not in loaded.values(c["name"])]
    assert labels, "no label column to pivot on"
    across = labels[0]
    rest = [c for c in loaded.labels(other_than=across["name"], most=10_000)]
    rows_by = [{"col": rest[0]["name"]}] if rest else []
    number = loaded.number()
    value = {"agg": "sum", "col": number["name"]} if number else {"agg": "count"}
    lab = loaded.lab
    table = lab.node("pivot", [loaded.nid], {"rows": rows_by, "columns": {"col": across["name"]}, "value": value})
    columns, got = lab.rows(table)
    a = loaded.index(across["name"])
    r = loaded.index(rows_by[0]["col"]) if rows_by else None
    v = loaded.index(number["name"]) if number else None
    cells: dict[tuple, list] = {}
    for row in loaded.rows:
        cells.setdefault((row[r] if r is not None else None, row[a]), []).append(row)
    heads = sorted({row[a] for row in loaded.rows}, key=str)
    names = [c["name"] for c in columns]
    # a column name holds no line break: a value over two lines names its column with a space (a naming choice, not a fault)
    title = lambda value: ("true" if value else "false") if isinstance(value, bool) else " ".join(str(value).split())  # noqa: E731
    missing = [title(h) for h in heads if title(h) not in names]
    assert not missing, f"no pivot column for {missing}: {names}"
    keys = {row[r] if r is not None else None for row in loaded.rows}
    assert len(got) == len(keys), f"{len(got)} pivot rows, not {len(keys)}"
    for row in got:
        key = row[0] if rows_by else None
        for head in heads:
            inside = cells.get((key, head), [])
            if number:
                filled = [x[v] for x in inside if x[v] is not None]
                want = math.fsum(filled) if filled else None
            else:
                want = len(inside) or None
            got_cell = row[names.index(title(head))]
            assert close(got_cell, want) or (want is None and got_cell in (None, 0)), f"pivot {key!r} x {head!r}: {got_cell!r}, not {want!r}"


def stage_join(ds: Dataset, loaded: Loaded) -> None:
    """A Group by of the table (rows per label) joined back onto it by that label (Left join)."""
    _ready(loaded)
    labels = loaded.labels(most=10_000)
    assert labels, "no label column to join on"
    key = labels[0]["name"]
    lab = loaded.lab
    counts = lab.node("group", [loaded.nid], {"by": [{"col": key}], "aggs": [{"agg": "count"}]})
    joined = lab.node("join", [loaded.nid, counts], {"on": [{"left": key, "right": key}], "how": "left"})
    columns, got = lab.rows(joined)
    assert len(got) == len(loaded.rows), f"{len(got)} rows, not {len(loaded.rows)}"
    i = loaded.index(key)
    per = Counter(row[i] for row in loaded.rows)
    width = len(loaded.columns)
    assert [c["name"] for c in columns[:width]] == [c["name"] for c in loaded.columns], [c["name"] for c in columns]
    want = sorted((repr(row) + "|" + repr(per[row[i]] if row[i] is not None else None)) for row in loaded.rows)
    seen = sorted((repr(row[:width]) + "|" + repr(row[-1])) for row in got)
    differs = next((f"{a} against {b}" for a, b in zip(seen, want) if a != b), None)
    assert differs is None, differs


def stage_union(ds: Dataset, loaded: Loaded) -> None:
    _ready(loaded)
    lab = loaded.lab
    table = lab.node("append", [loaded.nid, loaded.nid], {"by": "name"})
    columns, got = lab.rows(table)
    names = [c["name"] for c in columns]
    for c in loaded.columns:
        assert c["name"] in names, f"{c['name']} not in the Union: {names}"
        assert columns[names.index(c["name"])]["family"] == c["family"], f"{c['name']}: {columns[names.index(c['name'])]['family']} in the Union"
    assert len(got) == 2 * len(loaded.rows), f"{len(got)} rows, not {2 * len(loaded.rows)}"
    at = [names.index(c["name"]) for c in loaded.columns]
    seen = Counter(repr([row[i] for i in at]) for row in got)
    want: Counter = Counter()
    for row in loaded.rows:
        want[repr(list(row))] += 2
    assert seen == want, f"rows differ: {list((seen - want).items())[:2]} / {list((want - seen).items())[:2]}"


def stage_export(ds: Dataset, loaded: Loaded) -> None:
    _ready(loaded)
    lines = loaded.lab.csv(loaded.nid)
    assert lines and lines[0] == [c["name"] for c in loaded.columns], f"header {lines[:1]}"
    body = lines[1:]
    assert len(body) == len(loaded.rows), f"{len(body)} lines, not {len(loaded.rows)}"
    for n, (line, row) in enumerate(zip(body, loaded.rows)):
        for c, text, value in zip(loaded.columns, line, row):
            if value is None:
                assert text == "", f"line {n + 2}, {c['name']}: {text!r} for a blank"
            elif c["family"] == "text":
                assert text == value, f"line {n + 2}, {c['name']}: {text!r}, not {value!r}"
            else:
                assert same_cell(text, value, c["family"]), f"line {n + 2}, {c['name']}: {text!r}, not {value!r}"


def _code_run(loaded: Loaded, lang: str) -> None:
    """The code of the import's own steps (Cast type, rows removed) and of a Filter, tried out in `lang`: the same
    rows as the app's."""
    lab, wrong = loaded.lab, []
    trials = [(loaded.nid, step["id"]) for step in lab.steps(loaded.nid)]
    plans = _filter_plan(loaded)
    if plans:
        branch = lab.node("branch", [loaded.nid], {})
        trials.append((branch, lab.step(branch, "filter", {"where": plans[0][0], "mode": "keep"})))
    assert trials, "no step to run"
    for nid, sid in trials:
        code = lab.get(f"nodes/{nid}/steps/{sid}/code", lang=lang)
        tried = lab.post(f"nodes/{nid}/code/run", {"code": code["code"], "step_id": sid, "lang": lang, "limit": 500})
        if not tried.get("ok"):
            wrong.append(f"{code.get('sentence')}: {str(tried.get('error'))[:500]}")
            continue
        columns, want = lab.rows(nid, at=sid)
        if [c["name"] for c in tried["columns"]] != [c["name"] for c in columns]:
            wrong.append(f"{code.get('sentence')}: columns {[c['name'] for c in tried['columns']]}")
            continue
        changed = [f"{a['name']} {b['family']}->{a['family']}" for a, b in zip(tried["columns"], columns) if a["family"] != b["family"]]
        if changed:
            wrong.append(f"{code.get('sentence')}: families {changed}")
        if tried["total"] != len(want):
            wrong.append(f"{code.get('sentence')}: {tried['total']} rows, not {len(want)}")
            continue
        differs = _same_rows([row[1:] for row in tried["rows"]], want[: len(tried["rows"])], columns)
        if differs:
            wrong.append(f"{code.get('sentence')}: {differs}")
    assert not wrong, " | ".join(wrong)


def stage_code_pandas(ds: Dataset, loaded: Loaded) -> None:
    _ready(loaded)
    _code_run(loaded, "pandas")


def stage_code_sql(ds: Dataset, loaded: Loaded) -> None:
    _ready(loaded)
    _code_run(loaded, "sql")


WRAP = (
    "import atexit, resource, runpy, sys\n"
    "atexit.register(lambda: open('peak.txt', 'w').write(str(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)))\n"
    "sys.argv = ['script.py', 'out.csv']\n"
    "runpy.run_path('script.py', run_name='__main__')\n"
)


def stage_script(ds: Dataset, loaded: Loaded) -> None:
    """script.py of a branch (the import's steps, a Filter, a Computed column) run on its own under AUGER_PY_MB=1024:
    out.csv holds the cells of the app's CSV export."""
    _ready(loaded)
    lab = loaded.lab
    branch = lab.node("branch", [loaded.nid], {})
    plans = _filter_plan(loaded)
    if plans:
        lab.step(branch, "filter", {"where": plans[0][0], "mode": "keep"})
    number = loaded.number()
    if number:
        lab.step(branch, "formula", {"to": "one", "name": "b2_number", "expr": f"{qi(number['name'])} * 2 + 1"})
    exported = lab.csv(branch)
    columns, _ = lab.rows(branch)
    answer = lab.client.get(f"{lab.root}/nodes/{branch}/script.py")
    assert answer.status_code == 200, answer.text[:400]
    with tempfile.TemporaryDirectory() as place:
        files = Path(place) / "files"
        files.mkdir()
        for name, content in ds.files:
            (files / name).write_bytes(content)
        (Path(place) / "script.py").write_text(answer.text, encoding="utf-8")
        env = {"PATH": "/usr/bin:/bin", "HOME": place, "AUGER_FILES": str(files), "AUGER_PY_MB": str(SCRIPT_MB), "AUGER_THREADS": "2"}
        ran = subprocess.run([sys.executable, "-I", "-c", WRAP], cwd=place, capture_output=True, text=True, timeout=300, env=env)
        assert ran.returncode == 0, f"exit {ran.returncode}: {ran.stderr[-1500:]}"
        peak = Path(place) / "peak.txt"
        if peak.exists():
            PEAKS[ds.name] = int(peak.read_text()) / (1e6 if sys.platform == "darwin" else 1e3)
        out = list(csv.reader(io.StringIO((Path(place) / "out.csv").read_bytes().decode("utf-8-sig"), newline="")))
    assert out and out[0] == exported[0], f"header {out[:1]} against {exported[:1]}"
    assert len(out) == len(exported), f"{len(out) - 1} rows, not {len(exported) - 1}"
    for n, (a, b) in enumerate(zip(out[1:], exported[1:])):
        for c, x, y in zip(columns, a, b):
            if c["family"] == "text":
                assert x == y, f"line {n + 2}, {c['name']}: {x!r} against {y!r}"
            else:
                assert same_cell(x, y, c["family"]), f"line {n + 2}, {c['name']}: {x!r} against {y!r}"


def stage_units(ds: Dataset, loaded: Loaded, k: int) -> None:
    """Standardize units of one column to one unit: each row as worked out in datasets.py (blank where it has no unit)."""
    _ready(loaded)
    spec = ds.units[k]
    lab = loaded.lab
    branch = lab.node("branch", [loaded.nid], {})
    params = {"col": spec["col"], "mode": "convert", "to": spec["to"], "name": "b2_units"}
    if spec.get("map"):
        params["map"] = spec["map"]
    lab.step(branch, "units", params)
    columns, got = lab.rows(branch)
    i = [c["name"] for c in columns].index("b2_units")
    wrong = [f"row {n + 1} ({loaded.values(spec['col'])[n]!r}): {row[i]!r}, not {want!r}"
             for n, (row, want) in enumerate(zip(got, spec["want"])) if not close(row[i], want, 1e-6)]  # fmt: skip
    assert not wrong, f"{len(wrong)} of {len(got)} rows: " + " | ".join(wrong[:4])


STAGES = {
    "import": stage_import, "types": stage_types, "values": stage_values, "filter": stage_filter, "computed": stage_computed,
    "group": stage_group, "pivot": stage_pivot, "join": stage_join, "union": stage_union, "export": stage_export,
    "code_pandas": stage_code_pandas, "code_sql": stage_code_sql, "script": stage_script,
}  # fmt: skip
ORDER = tuple(STAGES)


def run(stage: str, ds: Dataset, loaded: Loaded) -> None:
    if stage.startswith("units_"):
        stage_units(ds, loaded, int(stage.split("_")[1]) - 1)
    else:
        STAGES[stage](ds, loaded)


def environment() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key.startswith("AUGER_")}
