"""The blind battery's tools: the HTTP API as a person's page uses it, and the stages.

Everything goes through the API (a fastapi TestClient on a temp data folder): import by POST C/files,
tables by POST C/nodes, steps by POST C/nodes/{id}/steps, rows by GET C/nodes/{id}/rows, files by
GET .../export and .../script.py. Columns are picked by the family the app reports (never by a
name), operations are named by their op / kind id, and every expected number is worked out again
in plain Python from rows read back through the API (or from the dataset's own truth for import).

    Api(client)                      thin wrappers that fail loudly with the answer's text
    Built                            one dataset imported into its own EDA (cached for the session)
    build(api, dataset)              import every file; match tables to the truth
    STAGES                           {stage name: fn(api, built)}; a stage that does not apply skips
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import os
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from tests.validation.generality_blind.datasets import Dataset, Table

NUM = ("int", "decimal")
ROOT = Path(__file__).resolve().parents[3]
PAGE = 1000  # rows per page asked for (AUGER_PAGE_MAX is 1,000 by default)


# ------------------------------------------------------------------ the API


class Api:
    def __init__(self, client: Any) -> None:
        self.c = client

    def _ok(self, r: Any, what: str) -> dict:
        assert r.status_code == 200, f"{what}: HTTP {r.status_code}: {r.text[:600]}"
        return r.json()

    def new_eda(self, name: str) -> str:
        return self._ok(self.c.post("/api/cases", json={"name": name}), "new EDA")["case"]["id"]

    def upload(self, cid: str, name: str, data: bytes) -> dict:
        return self._ok(self.c.post(f"/api/cases/{cid}/files", files=[("files", (name, data))]), f"upload {name}")

    def state(self, cid: str) -> dict:
        return self._ok(self.c.get(f"/api/cases/{cid}/state?wait=1"), "state")

    def status(self, cid: str, nid: str) -> dict:
        return self.state(cid)["nodes"][nid]

    def ok_status(self, cid: str, nid: str) -> dict:
        st = self.status(cid, nid)
        assert st["status"] == "ok", f"table {nid} is {st['status']}: {st.get('error')}"
        return st

    def columns(self, cid: str, nid: str) -> list[dict]:
        return self.ok_status(cid, nid)["columns"]

    def rows(self, cid: str, nid: str, upto: int | None = None) -> tuple[list[dict], list[str], list[list]]:
        """(columns, rids, rows) of a table, every row unless `upto`."""
        cols, rids, out, offset = None, [], [], 0
        while True:
            page = self._ok(self.c.get(f"/api/cases/{cid}/nodes/{nid}/rows?offset={offset}&limit={PAGE}"), "rows")
            cols = page["columns"]
            for row in page["rows"]:
                rids.append(row[0])
                out.append(row[1:])
            offset += len(page["rows"])
            if not page["rows"] or offset >= page["total"] or (upto is not None and offset >= upto):
                return cols, rids, out

    def add_node(self, cid: str, kind: str, inputs: list, params: dict) -> str:
        answer = self._ok(self.c.post(f"/api/cases/{cid}/nodes", json={"kind": kind, "inputs": inputs, "params": params}), f"new {kind} table")
        nid = answer["id"]
        self.ok_status(cid, nid)
        return nid

    def add_step(self, cid: str, nid: str, op: str, params: dict) -> str:
        answer = self._ok(self.c.post(f"/api/cases/{cid}/nodes/{nid}/steps", json={"op": op, "params": params}), f"step {op}")
        sid = answer["step_id"]
        st = self.ok_status(cid, nid)
        assert not st.get("skipped_steps"), st
        return sid

    def branch(self, cid: str, nid: str) -> str:
        return self.add_node(cid, "branch", [nid], {})

    def duplicate(self, cid: str, nid: str) -> str:
        return self._ok(self.c.post(f"/api/cases/{cid}/nodes/{nid}/duplicate"), "duplicate")["id"]

    def effects(self, cid: str, nid: str) -> dict:
        return self._ok(self.c.get(f"/api/cases/{cid}/nodes/{nid}/steps/effects"), "effects")["effects"]

    def units(self, cid: str, nid: str, body: dict) -> dict:
        return self._ok(self.c.post(f"/api/cases/{cid}/nodes/{nid}/units", json=body), "units read")

    def json_keys(self, cid: str, nid: str, col: str) -> dict:
        return self._ok(self.c.post(f"/api/cases/{cid}/nodes/{nid}/json_keys", json={"col": col}), "json keys")

    def export_csv(self, cid: str, nid: str) -> bytes:
        r = self.c.get(f"/api/cases/{cid}/nodes/{nid}/export?format=csv")
        assert r.status_code == 200, f"export: HTTP {r.status_code}: {r.text[:400]}"
        return r.content

    def step_code(self, cid: str, nid: str, sid: str, lang: str) -> dict:
        return self._ok(self.c.get(f"/api/cases/{cid}/nodes/{nid}/steps/{sid}/code?lang={lang}"), f"{lang} code")

    def run_code(self, cid: str, nid: str, code: str, sid: str, lang: str, limit: int = 500) -> dict:
        body = {"code": code, "step_id": sid, "limit": limit, "lang": lang}
        return self._ok(self.c.post(f"/api/cases/{cid}/nodes/{nid}/code/run", json=body), f"{lang} run")

    def script(self, cid: str, nid: str) -> str:
        r = self.c.get(f"/api/cases/{cid}/nodes/{nid}/script.py")
        assert r.status_code == 200, f"script.py: HTTP {r.status_code}: {r.text[:400]}"
        return r.text


# ------------------------------------------------------------------ one dataset in its EDA


@dataclass
class Built:
    ds: Dataset
    cid: str
    answers: list[dict]  # the answer of each upload
    failed: list[dict]
    notes: list[str]
    nodes: list[str | None]  # node id per truth table (None: not found)
    extra_nodes: list[str]  # nodes the import made that match no truth table
    cache: dict = field(default_factory=dict)

    @property
    def src(self) -> str:
        nid = self.nodes[0] if self.nodes else (self.extra_nodes[0] if self.extra_nodes else None)
        if nid is None:
            pytest.fail("the import made no table")
        return nid

    def read(self, api: Api, nid: str | None = None) -> tuple[list[dict], list[str], list[list]]:
        nid = nid or self.src
        key = ("rows", nid)
        if key not in self.cache:
            self.cache[key] = api.rows(self.cid, nid)
        return self.cache[key]


def build(api: Api, ds: Dataset) -> Built:
    cid = api.new_eda(f"blind {ds.id}")
    answers, failed, notes, made = [], [], [], []
    for name, data in ds.files:
        answer = api.upload(cid, name, data)
        answers.append(answer)
        failed.extend(answer.get("failed") or [])
        notes.extend(str(n) for n in answer.get("notes") or [])
        recipe = answer["recipe"]["nodes"]
        made.extend((name, nid, recipe[nid]["name"]) for nid in answer.get("added") or [])
    nodes: list[str | None] = []
    used: set[str] = set()
    for table in ds.tables:
        pick = None
        for fname, nid, nname in made:
            if nid in used or fname != table.file:
                continue
            if table.sheet is None or table.sheet.lower() in nname.lower():
                pick = nid
                break
        if pick:
            used.add(pick)
        nodes.append(pick)
    return Built(ds, cid, answers, failed, notes, nodes, [nid for _, nid, _ in made if nid not in used])


# ------------------------------------------------------------------ comparing


def blankish(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def close(a: float, b: float, rel: float = 1e-9) -> bool:
    return abs(a - b) <= rel * max(1.0, abs(a), abs(b))


def is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def as_dt(text: str) -> dt.datetime:
    return dt.datetime.fromisoformat(text.replace("T", " ").rstrip("Z"))


def family_ok(truth: str, app: str) -> bool:
    if truth in ("number", "int", "percent"):
        return app in NUM
    if truth == "decimal":
        return app == "decimal"
    if truth == "json":
        return app in ("text", "other")
    if truth == "exact":
        return app in ("text", "int")
    if truth == "date":
        return app in ("date", "datetime")
    return app == truth


def value_ok(truth: str, t: Any, a: Any) -> bool:
    if t is None or t == "":
        return blankish(a)
    if a is None:
        return False
    if truth in ("number", "int", "decimal"):
        return is_num(a) and close(float(a), float(t))
    if truth == "date":
        return isinstance(a, str) and a[:10] == t.isoformat() and (len(a) == 10 or as_dt(a).time() == dt.time())
    if truth == "datetime":
        return isinstance(a, str) and as_dt(a) == t
    if truth == "bool":
        return a is t
    if truth == "exact":
        return str(a) == t
    return a == t


def mismatches(truth: str, want: list, got: list, show: int = 4) -> list[str]:
    bad = [f"row {i + 1}: want {w!r} got {g!r}" for i, (w, g) in enumerate(zip(want, got)) if not value_ok(truth, w, g)]
    return bad[:show] + ([f"... {len(bad)} rows in all"] if len(bad) > show else [])


def same_rows(want: list[list], got: list[list]) -> list[str]:
    """Cell by cell, numbers within a tolerance; a few differences as text."""
    bad = []
    if len(want) != len(got):
        bad.append(f"{len(got)} rows, expected {len(want)}")
    for i, (w, g) in enumerate(zip(want, got)):
        for j, (x, y) in enumerate(zip(w, g)):
            if is_num(x) and is_num(y):
                if not close(float(x), float(y), 1e-7):
                    bad.append(f"row {i + 1} col {j + 1}: want {x!r} got {y!r}")
            elif not (x == y or (blankish(x) and blankish(y))):
                bad.append(f"row {i + 1} col {j + 1}: want {x!r} got {y!r}")
        if len(bad) > 5:
            break
    return bad


# ------------------------------------------------------------------ picking columns by family


def values_of(rows: list[list], i: int) -> list:
    return [r[i] for r in rows if not blankish(r[i])]


def number_col(cols: list[dict], rows: list[list], *, skip: tuple = ()) -> int | None:
    """The first number column with two values or more, all plain numbers well inside 2^52."""
    for i, c in enumerate(cols):
        if c["family"] in NUM and c["name"] not in skip:
            vals = values_of(rows, i)
            if len(set(vals)) >= 2 and all(is_num(v) and abs(v) < 2**52 for v in vals):
                return i
    return None


def key_col(cols: list[dict], rows: list[list], *, skip: tuple = (), families: tuple = ("text",), most: int = 50) -> int | None:
    """The first column of those families with 2 to `most` different values and no blanks."""
    for i, c in enumerate(cols):
        if c["family"] in families and c["name"] not in skip:
            vals = [r[i] for r in rows]
            if any(blankish(v) for v in vals) or any(isinstance(v, (list, dict)) for v in vals):
                continue
            if 2 <= len(set(vals)) <= most:
                return i
    return None


def any_key(cols: list[dict], rows: list[list], skip: tuple = ()) -> int | None:
    for fams in (("text",), ("date",), ("bool",), ("int",)):
        i = key_col(cols, rows, skip=skip, families=fams)
        if i is not None:
            return i
    return None


def qi(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# ------------------------------------------------------------------ the stages


def st_import(api: Api, b: Built) -> None:
    assert not b.failed, f"refused: {b.failed}"
    missing = [t.file + (f" / {t.sheet}" if t.sheet else "") for t, nid in zip(b.ds.tables, b.nodes) if nid is None]
    assert not missing, f"no table for {missing}; made {b.extra_nodes} ({b.notes})"
    hidden = b.ds.extra.get("hidden_sheet")
    if hidden:
        names = [a["recipe"]["nodes"][n]["name"] for a in b.answers for n in a.get("added") or []]
        assert not any(hidden.lower() in n.lower() for n in names), f"the hidden sheet became a table: {names}"
    problems = []
    for t, nid in zip(b.ds.tables, b.nodes):
        st = api.ok_status(b.cid, nid)
        names = [c["name"] for c in st["columns"]]
        if names != [c.name for c in t.cols]:
            problems.append(f"{t.file}: columns {names}, expected {[c.name for c in t.cols]}")
        if st["rows"] != t.rows:
            problems.append(f"{t.file}: {st['rows']} rows, expected {t.rows}")
    assert not problems, "; ".join(problems)


def _named(api: Api, b: Built) -> list[tuple[Table, str, dict, dict]]:
    """(truth table, node, {name: app column}, {name: index})."""
    out = []
    for t, nid in zip(b.ds.tables, b.nodes):
        if nid is None:
            pytest.fail(f"no table for {t.file}")
        cols = api.columns(b.cid, nid)
        out.append((t, nid, {c["name"]: c for c in cols}, {c["name"]: i for i, c in enumerate(cols)}))
    return out


def _notes_for(b: Built, nid: str, col: str) -> list[str]:
    """Every note of the import or the type step that names the column."""
    st_text = []
    for a in b.answers:
        node = a["recipe"]["nodes"].get(nid)
        if node:
            st_text.append(json.dumps(node.get("steps"), ensure_ascii=False))
        st_text.append(json.dumps(a.get("nodes", {}).get(nid, {}), ensure_ascii=False))
    return [n for n in b.notes + st_text if col in n and any(w in n.lower() for w in ("day", "month", "currenc", "note", "ambig", "order", "first"))]


def st_types(api: Api, b: Built) -> None:
    problems = []
    for t, nid, by_name, _ in _named(api, b):
        for c in t.cols:
            app = by_name.get(c.name)
            if app is None:
                problems.append(f"{c.name}: no such column")
                continue
            fam = app["family"]
            if c.family == "ambiguous":
                if fam in ("date", "datetime") and not _notes_for(b, nid, c.name):
                    problems.append(f"{c.name}: read as {fam} with no word on day / month order")
            elif c.family == "mixed_money":
                if fam in NUM and not _notes_for(b, nid, c.name):
                    problems.append(f"{c.name}: several currencies made one {fam} column with no note")
            elif not family_ok(c.family, fam):
                problems.append(f"{c.name}: {fam}, expected {c.family}")
    assert not problems, "; ".join(problems)


def st_values(api: Api, b: Built) -> None:
    problems = []
    for t, nid, by_name, index in _named(api, b):
        cols, _, rows = b.read(api, nid)
        for c in t.cols:
            app = by_name.get(c.name)
            if app is None or c.family in ("json", "ambiguous", "mixed_money") or not family_ok(c.family, app["family"]):
                continue  # the types stage says so
            got = [r[index[c.name]] for r in rows]
            if c.family == "percent":
                if not (all(value_ok("number", w, g) for w, g in zip(c.values, got)) or all(value_ok("number", w / 100, g) for w, g in zip(c.values, got))):
                    problems.append(f"{c.name}: {got[:4]} for {c.values[:4]}")
                continue
            bad = mismatches(c.family, c.values, got)
            if bad:
                problems.append(f"{c.name}: " + "; ".join(bad))
    assert not problems, " | ".join(problems)


def _filter(api: Api, b: Built) -> tuple[str, str, dict, list[list], list[str]]:
    """A branch of the first table with one Filter step; (branch, step, condition, expected rows, expected rids)."""
    if "filter" in b.cache:
        return b.cache["filter"]
    cols, rids, rows = b.read(api)
    i = number_col(cols, rows)
    if i is not None:
        vals = sorted(values_of(rows, i))
        v = vals[len(vals) // 2]
        cond = {"col": cols[i]["name"], "op": ">", "value": v}
        keep = [not blankish(r[i]) and r[i] > v for r in rows]
    else:
        i = key_col(cols, rows, most=10**9) if key_col(cols, rows, most=10**9) is not None else any_key(cols, rows)
        if i is None:
            for j, c in enumerate(cols):
                if c["family"] in ("date", "datetime") and len(set(values_of(rows, j))) >= 2:
                    i = j
                    break
        if i is None:
            pytest.skip("n/a: no column to filter on")
        fam = cols[i]["family"]
        if fam in ("date", "datetime"):
            vals = sorted(values_of(rows, i))
            v = vals[len(vals) // 2]
            cond = {"col": cols[i]["name"], "op": ">", "value": v}
            keep = [not blankish(r[i]) and r[i] > v for r in rows]
        else:
            v = Counter(values_of(rows, i)).most_common(1)[0][0]
            cond = {"col": cols[i]["name"], "op": "=", "value": v}
            keep = [r[i] == v for r in rows]
    nid = api.branch(b.cid, b.src)
    sid = api.add_step(b.cid, nid, "filter", {"where": cond, "mode": "keep"})
    b.cache["filter"] = (nid, sid, cond, [r for r, k in zip(rows, keep) if k], [x for x, k in zip(rids, keep) if k])
    return b.cache["filter"]


def st_filter(api: Api, b: Built) -> None:
    nid, _, cond, want, want_rids = _filter(api, b)
    _, rids, got = api.rows(b.cid, nid)
    bad = same_rows(want, got)
    assert not bad, f"{cond}: " + "; ".join(bad)
    assert rids == want_rids, f"{cond}: row identities differ"


def _computed(api: Api, b: Built) -> tuple[str, str, int, list]:
    if "computed" in b.cache:
        return b.cache["computed"]
    cols, _, rows = b.read(api)
    i = number_col(cols, rows)
    if i is not None:
        expr = f"{qi(cols[i]['name'])} * 2"
        want = [None if blankish(r[i]) else r[i] * 2 for r in rows]
    else:
        i = next((j for j, c in enumerate(cols) if c["family"] == "text"), None)
        if i is None:
            pytest.skip("n/a: no number or text column")
        expr = f"length({qi(cols[i]['name'])})"
        want = [None if r[i] is None else len(r[i]) for r in rows]
    nid = api.branch(b.cid, b.src)
    sid = api.add_step(b.cid, nid, "formula", {"to": "one", "name": "blind_calc", "expr": expr})
    b.cache["computed"] = (nid, sid, expr, want)
    return b.cache["computed"]


def st_computed(api: Api, b: Built) -> None:
    nid, _, expr, want = _computed(api, b)
    cols, _, rows = api.rows(b.cid, nid)
    names = [c["name"] for c in cols]
    assert "blind_calc" in names, names
    got = [r[names.index("blind_calc")] for r in rows]
    bad = [f"row {k + 1}: want {w!r} got {g!r}" for k, (w, g) in enumerate(zip(want, got))
           if not ((w is None and g is None) or (w is not None and is_num(g) and close(float(w), float(g))))]
    assert len(got) == len(want) and not bad, f"{expr}: " + "; ".join(bad[:5])


def _group(api: Api, b: Built) -> tuple[str, str, str | None, dict]:
    """A Group by table of the first table: (node, key name, number name or None, expected {key: (n, sum)})."""
    if "group" in b.cache:
        return b.cache["group"]
    cols, _, rows = b.read(api)
    k = any_key(cols, rows)
    if k is None:
        pytest.skip("n/a: no column to group by")
    n = number_col(cols, rows, skip=(cols[k]["name"],))
    aggs = [{"name": "blind_n", "agg": "count"}]
    if n is not None:
        aggs.append({"name": "blind_sum", "agg": "sum", "col": cols[n]["name"]})
    want: dict = defaultdict(lambda: [0, None])
    for r in rows:
        cell = want[r[k]]
        cell[0] += 1
        if n is not None and not blankish(r[n]):
            cell[1] = r[n] if cell[1] is None else cell[1] + r[n]
    nid = api.add_node(b.cid, "group", [b.src], {"by": [{"col": cols[k]["name"]}], "aggs": aggs})
    b.cache["group"] = (nid, cols[k]["name"], None if n is None else cols[n]["name"], dict(want))
    return b.cache["group"]


def st_group(api: Api, b: Built) -> None:
    nid, key, num, want = _group(api, b)
    cols, _, rows = api.rows(b.cid, nid)
    names = [c["name"] for c in cols]
    assert key in names and "blind_n" in names, names
    got = {r[names.index(key)]: (r[names.index("blind_n")], r[names.index("blind_sum")] if num else None) for r in rows}
    assert len(rows) == len(want), f"{len(rows)} groups, expected {len(want)}"
    bad = []
    for kv, (cnt, total) in want.items():
        if kv not in got:
            bad.append(f"no group {kv!r}")
            continue
        gn, gs = got[kv]
        # a sum over nothing but blanks may be blank (SQL) or 0 (pandas, spreadsheets): both are fine
        if gn != cnt or (num and not ((total is None and gs in (None, 0)) or (total is not None and is_num(gs) and close(float(total), float(gs))))):
            bad.append(f"{kv!r}: want ({cnt}, {total}) got ({gn}, {gs})")
    assert not bad, f"by {key}: " + "; ".join(bad[:5])


def st_pivot(api: Api, b: Built) -> None:
    cols, _, rows = b.read(api)
    k = any_key(cols, rows)
    if k is None:
        pytest.skip("n/a: no column for the rows")
    k2 = key_col(cols, rows, skip=(cols[k]["name"],), most=12)
    if k2 is None:
        pytest.skip("n/a: no second text column of 2 to 12 values")
    n = number_col(cols, rows, skip=(cols[k]["name"], cols[k2]["name"]))
    value = {"agg": "sum", "col": cols[n]["name"]} if n is not None else {"agg": "count"}
    want: dict = defaultdict(lambda: None)
    for r in rows:
        add = 1 if n is None else (None if blankish(r[n]) else r[n])
        if add is not None:
            cur = want[(r[k], r[k2])]
            want[(r[k], r[k2])] = add if cur is None else cur + add
    nid = api.add_node(b.cid, "pivot", [b.src], {"rows": [{"col": cols[k]["name"]}], "columns": {"col": cols[k2]["name"]}, "value": value})
    pc, _, prow = api.rows(b.cid, nid)
    names = [c["name"] for c in pc]
    across = sorted({r[k2] for r in rows}, key=str)
    missing = [str(v) for v in across if str(v) not in names]
    assert not missing, f"pivot columns {names} lack {missing}"
    ki = names.index(cols[k]["name"])
    bad = []
    seen = set()
    for r in prow:
        seen.add(r[ki])
        for v in across:
            w = want.get((r[ki], v))
            g = r[names.index(str(v))]
            if w is None:
                if not (g is None or g == 0):
                    bad.append(f"{r[ki]!r} x {v!r}: want blank got {g!r}")
            elif not (is_num(g) and close(float(w), float(g))):
                bad.append(f"{r[ki]!r} x {v!r}: want {w!r} got {g!r}")
    assert seen == {r[k] for r in rows}, f"pivot rows {sorted(map(str, seen))}"
    assert not bad, "; ".join(bad[:5])


def st_join(api: Api, b: Built) -> None:
    gid, key, _, want = _group(api, b)
    cols, _, rows = b.read(api)
    ki = [c["name"] for c in cols].index(key)
    nid = api.add_node(b.cid, "join", [b.src, gid], {"how": "left", "on": [{"left": key, "right": key}]})
    jc, _, jr = api.rows(b.cid, nid)
    names = [c["name"] for c in jc]
    assert "blind_n" in names, names
    assert len(jr) == len(rows), f"{len(jr)} rows, expected {len(rows)} (a left join on a unique key keeps the rows)"
    ni = names.index("blind_n")
    bad = [f"row {i + 1} ({r[ki]!r}): want {want[r[ki]][0]} got {j[ni]}" for i, (r, j) in enumerate(zip(rows, jr)) if j[ni] != want[r[ki]][0]]
    same = [j[names.index(key)] for j in jr] == [r[ki] for r in rows]
    assert same and not bad, ("rows came out in another order; " if not same else "") + "; ".join(bad[:5])


def st_union(api: Api, b: Built) -> None:
    cols, _, rows = b.read(api)
    copy = api.duplicate(b.cid, b.src)
    api.ok_status(b.cid, copy)
    nid = api.add_node(b.cid, "append", [b.src, copy], {"by": "name"})
    uc, _, ur = api.rows(b.cid, nid)
    names = [c["name"] for c in uc]
    assert len(ur) == 2 * len(rows), f"{len(ur)} rows, expected {2 * len(rows)}"
    for i, c in enumerate(cols):
        assert c["name"] in names, f"lost column {c['name']}"
        j = names.index(c["name"])
        assert uc[j]["family"] == c["family"], f"{c['name']}: {uc[j]['family']} after the union, {c['family']} before"
        if c["family"] in NUM and all(is_num(v) for v in values_of(rows, i)):
            assert close(sum(values_of(ur, j)), 2 * sum(values_of(rows, i)), 1e-7), c["name"]
        elif c["family"] == "text":
            assert Counter(r[j] for r in ur) == Counter({k: 2 * v for k, v in Counter(r[i] for r in rows).items()}), c["name"]
    label = [n for n in names if n not in {c["name"] for c in cols}]
    assert len(label) == 1, f"expected one column naming the input, got {label}"


def _csv_rows(data: bytes, ncols: int) -> list[list[str]]:
    text = data.decode("utf-8-sig")
    for sep in (",", ";", "\t"):
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=sep))
        if rows and len(rows[0]) == ncols:
            return rows
    raise AssertionError(f"no separator gives {ncols} columns: {text[:200]!r}")


def cell_matches(app: Any, fam: str, s: str) -> bool:
    """A cell written to a CSV (by the app or by pandas) against the value the rows route gives."""
    if blankish(app):
        return s == "" or (isinstance(app, str) and s == app)
    if fam == "bool":
        return s.lower() == str(app).lower()
    if is_num(app):
        try:
            return close(float(s), float(app), 1e-9)
        except ValueError:
            return False
    if fam == "int" and isinstance(app, str):
        return s == app
    if fam == "datetime":
        try:
            return as_dt(s) == as_dt(app)
        except ValueError:
            return False
    if fam in ("text", "date", "int", "decimal"):
        return s == app
    return True  # other (lists, structs): written in a form of its own


def st_export(api: Api, b: Built) -> None:
    cols, _, rows = b.read(api)
    got = _csv_rows(api.export_csv(b.cid, b.src), len(cols))
    assert got[0] == [c["name"] for c in cols], f"header {got[0]}"
    assert len(got) - 1 == len(rows), f"{len(got) - 1} rows in the file, {len(rows)} in the table"
    bad = [f"row {i + 1} {cols[j]['name']}: {s!r} for {a!r}" for i, (r, line) in enumerate(zip(rows, got[1:]))
           for j, (a, s) in enumerate(zip(r, line)) if not cell_matches(a, cols[j]["family"], s)]
    assert not bad, "; ".join(bad[:5])


def _code(api: Api, b: Built, lang: str) -> None:
    nid, sid, cond, want, want_rids = _filter(api, b)
    code = api.step_code(b.cid, nid, sid, lang)
    assert code.get("code"), f"no {lang} code: {code}"
    run = api.run_code(b.cid, nid, code["code"], sid, lang)
    assert run.get("ok"), f"{lang} run of the step failed: {run.get('error')}"
    assert run["total"] == len(want), f"{lang}: {run['total']} rows, expected {len(want)}"
    got = [r[1:] for r in run["rows"]]
    bad = same_rows(want[: len(got)], got)
    assert not bad, f"{lang} {cond}: " + "; ".join(bad)
    assert [r[0] for r in run["rows"]] == want_rids[: len(got)], f"{lang}: row identities differ"


def st_code_pandas(api: Api, b: Built) -> None:
    _code(api, b, "pandas")


def st_code_sql(api: Api, b: Built) -> None:
    _code(api, b, "sql")


def run_script(text: str, files: list[tuple[str, bytes]], mb: int = 1024, timeout: int = 240) -> tuple[subprocess.CompletedProcess, Path]:
    folder = Path(tempfile.mkdtemp(prefix="blind_script_"))
    for name, data in files:
        (folder / name).write_bytes(data)
    (folder / "script.py").write_text(text, encoding="utf-8")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(folder), "AUGER_PY_MB": str(mb), "AUGER_THREADS": "2",
           "TMPDIR": os.environ.get("TMPDIR", str(folder))}
    done = subprocess.run([sys.executable, "-I", "script.py", "out.csv"], cwd=folder, env=env, capture_output=True, text=True, timeout=timeout)
    return done, folder


def st_script(api: Api, b: Built) -> None:
    if not b.ds.script:
        pytest.skip("n/a: script.py is run on a share of the datasets")
    nid = _computed(api, b)[0]
    cols, _, rows = api.rows(b.cid, nid)
    done, folder = run_script(api.script(b.cid, nid), b.ds.files)
    assert done.returncode == 0, f"script.py stopped ({done.returncode}): {(done.stderr or done.stdout)[-600:]}"
    got = _csv_rows((folder / "out.csv").read_bytes(), len(cols))
    assert got[0] == [c["name"] for c in cols], f"header {got[0]}"
    assert len(got) - 1 == len(rows), f"{len(got) - 1} rows from the script, {len(rows)} in the app"
    bad = [f"row {i + 1} {cols[j]['name']}: {s!r} for {a!r}" for i, (r, line) in enumerate(zip(rows, got[1:]))
           for j, (a, s) in enumerate(zip(r, line)) if not cell_matches(a, cols[j]["family"], s)]
    assert not bad, "; ".join(bad[:5])


# ------------------------------------------------------------------ stages of some datasets only


def st_join2(api: Api, b: Built) -> None:
    """Two files of the dataset joined on the pair of text columns whose values say they are a key."""
    if not b.ds.extra.get("join2"):
        pytest.skip("n/a: one table")
    a_cols, _, a_rows = b.read(api, b.nodes[0])
    c_cols, _, c_rows = b.read(api, b.nodes[1])
    pair = None
    for i, ac in enumerate(a_cols):
        for j, cc in enumerate(c_cols):
            if ac["family"] == cc["family"] == "text":
                right = [r[j] for r in c_rows]
                if len(set(right)) == len(right) and {r[i] for r in a_rows} <= set(right):
                    pair = (i, j)
                    break
        if pair:
            break
    assert pair, "no pair of text columns holds a key"
    i, j = pair
    look = {r[j]: r for r in c_rows}
    nid = api.add_node(b.cid, "join", [b.nodes[0], b.nodes[1]], {"how": "left", "on": [{"left": a_cols[i]["name"], "right": c_cols[j]["name"]}]})
    jc, _, jr = api.rows(b.cid, nid)
    names = [c["name"] for c in jc]
    assert len(jr) == len(a_rows), f"{len(jr)} rows, expected {len(a_rows)}"
    bad = []
    for x, (r, out) in enumerate(zip(a_rows, jr)):
        for jj, cc in enumerate(c_cols):
            if jj == j:
                continue
            name = cc["name"] if cc["name"] in names else next((n for n in names if n.startswith(cc["name"])), None)
            if name is None:
                bad.append(f"no column {cc['name']} in {names}")
                break
            if out[names.index(name)] != look[r[i]][jj]:
                bad.append(f"row {x + 1}: {name} {out[names.index(name)]!r}, expected {look[r[i]][jj]!r}")
    assert not bad, "; ".join(bad[:5])


def st_units(api: Api, b: Built) -> None:
    """Standardize units: the column the app says looks like number + unit, to kg; the unit-column form to m; split."""
    if "mass_kg" not in b.ds.extra:
        pytest.skip("n/a: no mixed units")
    cols, _, rows = b.read(api)
    looks = [c["name"] for c in cols if c["family"] == "text" and api.units(b.cid, b.src, {"col": c["name"]}).get("looks")]
    assert len(looks) == 1, f"columns that look like number + unit: {looks}"
    col = looks[0]
    nid = api.branch(b.cid, b.src)
    sid = api.add_step(b.cid, nid, "units", {"col": col, "to": "kg"})
    uc, _, ur = api.rows(b.cid, nid)
    names = [c["name"] for c in uc]
    got = [r[names.index(col)] for r in ur]
    want = b.ds.extra["mass_kg"]
    bad = mismatches("decimal", want, got)
    effect = api.effects(b.cid, nid).get(sid) or {}
    lost = effect.get("lost")
    problems = []
    if bad:
        problems.append("to kg: " + "; ".join(bad))
    if lost != {col: b.ds.extra["mass_lost"]}:
        problems.append(f"lost {lost}, expected {{{col!r}: {b.ds.extra['mass_lost']}}}")
    if str(b.ds.extra["mass_lost"]) not in str(effect.get("sentence")):  # blanks are said, never silent
        problems.append(f"the step's sentence does not count the blank rows: {effect.get('sentence')!r}")
    # the unit in a column of its own: the number column and the text column whose every value the app knows as a length
    n = number_col(cols, rows)
    unit_col = None
    for c in cols:
        if c["family"] == "text" and c["name"] != col:
            read = api.units(b.cid, b.src, {"col": cols[n]["name"], "units_from": "column", "unit_col": c["name"]})
            sp = read.get("spellings") or []
            if sp and all(s.get("family") == "length" for s in sp):
                unit_col = c["name"]
    if unit_col is None:
        problems.append("no text column reads as length units")
    else:
        nid2 = api.branch(b.cid, b.src)
        api.add_step(b.cid, nid2, "units", {"col": cols[n]["name"], "units_from": "column", "unit_col": unit_col, "to": "m"})
        lc, _, lr = api.rows(b.cid, nid2)
        lnames = [c["name"] for c in lc]
        bad = mismatches("decimal", b.ds.extra["length_m"], [r[lnames.index(cols[n]["name"])] for r in lr])
        if bad:
            problems.append("to m: " + "; ".join(bad))
    assert not problems, " | ".join(problems)


def st_units_split(api: Api, b: Built) -> None:
    if "mass_kg" not in b.ds.extra:
        pytest.skip("n/a: no mixed units")
    t = b.ds.tables[0]
    cols, _, rows = b.read(api)
    col = next(c["name"] for c in cols if c["family"] == "text" and api.units(b.cid, b.src, {"col": c["name"]}).get("looks"))
    written = t.col(col).values
    nid = api.branch(b.cid, b.src)
    api.add_step(b.cid, nid, "units", {"col": col, "mode": "split"})
    uc, _, ur = api.rows(b.cid, nid)
    names = [c["name"] for c in uc]
    assert f"{col}_unit" in names, names
    bad = []
    for i, (text, r) in enumerate(zip(written, ur)):
        if not text:
            continue
        num = text.rstrip("abcdefghijklmnopqrstuvwxyzäöüßABCDEFGHIJKLMNOPQRSTUVWXYZ ")
        unit = text[len(num):].strip()
        want = float(num.replace(",", "."))
        g, gu = r[names.index(col)], r[names.index(f"{col}_unit")]
        if not (is_num(g) and close(float(g), want)) or gu != unit:
            bad.append(f"{text!r}: got ({g!r}, {gu!r})")
    assert not bad, "; ".join(bad[:5])


def st_currency(api: Api, b: Built) -> None:
    """Standardize units with rates typed by the user: every spelling the app finds gets its rate to EUR."""
    if "eur" not in b.ds.extra:
        pytest.skip("n/a: no mixed currencies")
    from tests.validation.generality_blind.datasets import RATES_EUR

    cols, _, rows = b.read(api)
    t = b.ds.tables[0]
    col = next(c.name for c in t.cols if c.family == "mixed_money")
    assert col in [c["name"] for c in cols]
    read = api.units(b.cid, b.src, {"col": col})
    tokens = [s["token"] for s in read.get("spellings") or []]
    fam = next(c["family"] for c in cols if c["name"] == col)
    assert tokens, f"the column holds no currency spellings any more: the import made it {fam}"
    assert fam == "text", f"{col} is {fam}"
    unknown = [tok for tok in tokens if tok not in RATES_EUR and tok.upper() not in RATES_EUR]
    assert not unknown, f"spellings the app found that are no currency written: {unknown} (all: {tokens})"
    mapping = {tok: RATES_EUR.get(tok, RATES_EUR.get(tok.upper())) for tok in tokens}
    target = next(tok for tok in tokens if mapping[tok] == 1.0)
    nid = api.branch(b.cid, b.src)
    sid = api.add_step(b.cid, nid, "units", {"col": col, "to": target, "map": mapping})
    uc, _, ur = api.rows(b.cid, nid)
    names = [c["name"] for c in uc]
    bad = mismatches("decimal", b.ds.extra["eur"], [r[names.index(col)] for r in ur])
    lost = (api.effects(b.cid, nid).get(sid) or {}).get("lost")
    assert not bad and not (lost or {}).get(col), "; ".join(bad) + f" lost={lost}"


def st_json(api: Api, b: Built) -> None:
    """Extract JSON: the deep path read out of the column whose cells are JSON objects."""
    if "json_truth" not in b.ds.extra:
        pytest.skip("n/a: no JSON")
    cols, _, rows = b.read(api)
    pick = None
    for i, c in enumerate(cols):
        v = next((x for x in (r[i] for r in rows) if not blankish(x)), None)
        if isinstance(v, dict):
            pick = i
        elif isinstance(v, str):
            try:
                pick = i if isinstance(json.loads(v), dict) else None
            except ValueError:
                pass
        if pick is not None:
            break
    assert pick is not None, f"no column of JSON objects among {[c['family'] for c in cols]}"
    col = cols[pick]["name"]
    keys = api.json_keys(b.cid, b.src, col)
    path = b.ds.extra["json_path"].split(".", 1)[1]
    assert path in [k["path"] for k in keys.get("keys") or []], f"{path} not in {[k['path'] for k in keys.get('keys') or []][:20]}"
    nid = api.branch(b.cid, b.src)
    api.add_step(b.cid, nid, "json_fields", {"col": col, "fields": {path: "blind_lat"}})
    jc, _, jr = api.rows(b.cid, nid)
    names = [c["name"] for c in jc]
    got = [r[names.index("blind_lat")] for r in jr]
    bad = [f"row {i + 1}: {g!r} for {w}" for i, (w, g) in enumerate(zip(b.ds.extra["json_truth"], got)) if g is None or not close(float(g), w)]
    assert not bad, "; ".join(bad[:5])


def st_unpivot(api: Api, b: Built) -> None:
    if not b.ds.extra.get("unpivot"):
        pytest.skip("n/a: not a report across")
    cols, _, rows = b.read(api)
    nums = [i for i, c in enumerate(cols) if c["family"] in NUM]
    assert len(nums) >= 2, f"number columns: {[c['name'] for c in cols if c['family'] in NUM]}"
    nid = api.add_node(b.cid, "unpivot", [b.src], {"columns": [cols[i]["name"] for i in nums], "names_to": "blind_name", "values_to": "blind_value"})
    uc, _, ur = api.rows(b.cid, nid)
    names = [c["name"] for c in uc]
    assert len(ur) == len(rows) * len(nums), f"{len(ur)} rows, expected {len(rows) * len(nums)}"
    total = sum(r[i] for r in rows for i in nums if is_num(r[i]))
    assert close(sum(values_of(ur, names.index("blind_value"))), total, 1e-9)
    assert {r[names.index("blind_name")] for r in ur} == {cols[i]["name"] for i in nums}


def st_lines(api: Api, b: Built) -> None:
    """A text file of prose: no line lost, whatever the reader made of commas and semicolons."""
    if "lines" not in b.ds.extra:
        pytest.skip("n/a: not prose")
    assert not b.failed, b.failed
    nids = [n for a in b.answers for n in a.get("added") or []]
    assert len(nids) == 1, f"tables made: {nids}"
    cols, _, rows = api.rows(b.cid, nids[0])
    strip = str.maketrans("", "", ",; \t\"")

    def norm(x: str) -> str:
        return x.translate(strip)

    have = Counter(norm("".join("" if v is None else str(v) for v in r)) for r in rows)
    have[norm("".join(c["name"] for c in cols))] += 1
    want = Counter(norm(line) for line in b.ds.extra["lines"])
    lost = want - have
    assert not lost, f"{sum(lost.values())} of {len(b.ds.extra['lines'])} lines not found, e.g. {list(lost)[:3]}"
    assert all(c["family"] == "text" for c in cols), [c["family"] for c in cols]


STAGES = {
    "import": st_import,
    "types": st_types,
    "values": st_values,
    "filter": st_filter,
    "computed": st_computed,
    "group": st_group,
    "pivot": st_pivot,
    "join": st_join,
    "union": st_union,
    "export": st_export,
    "code_pandas": st_code_pandas,
    "code_sql": st_code_sql,
    "script": st_script,
}

SPECIAL = {
    "join2": st_join2,
    "units": st_units,
    "units_split": st_units_split,
    "currency": st_currency,
    "json": st_json,
    "unpivot": st_unpivot,
    "lines": st_lines,
}
