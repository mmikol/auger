"""One dataset through the app, the way a user drives it: the HTTP API only (FastAPI TestClient), in a
data folder of its own, in a process of its own (so that its time and peak memory are its own).

    python -m tests.validation.generality.pipeline <dataset> <out.json>
    python -m tests.validation.generality.pipeline --report [dataset ...]    every dataset, a markdown table

The answer (out.json) is {"dataset", "stages": {stage: {"ok": true | false | null, "detail", "seconds"}},
"metrics": {...}}; ok null = the stage does not apply to this dataset (no number column, ...).

Stages, in order:
    import      the files are read, nothing failed, one table per table expected
    rows        each table has the rows it should
    names       column names as written (or made up, unique and not empty where the header gives none)
    types       each column's family is one the dataset allows
    values      every cell of a column whose type is right reads as intended
then, on the main table, a pipeline that names no column: columns are picked by the family the app
reports (`pick`), and every number is worked out again in plain Python from the rows read back:
    filter formula rank date_part dedupe            steps, each compared at its own step
    histogram stats chart pivot_read                board reads at a step (SPEC 16.3)
    group pivot join union                          tables made from a step / a copy
    export                                          CSV download of the end of the path
    code_steps                                      every step's generated code, tried out (code/run) and compared
    script                                          script.py run on its own with the case's files, compared
Operations and boards are named by their op / kind ids and params only, never by on-screen labels.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from collections import Counter
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator

STAGES = (
    "import", "rows", "names", "types", "values",
    "filter", "formula", "rank", "date_part", "dedupe",
    "histogram", "stats", "chart", "pivot_read",
    "group", "pivot", "join", "union", "export", "code_steps", "script",
)  # fmt: skip
NUMBERS = ("int", "decimal")
DATES = ("date", "datetime")
PAGE = 1000
SCRIPT_TIMEOUT_S = 600
# script.py once set no memory limit of its own (DuckDB then took 80% of the machine: a wide Cast type held 28 GB,
# finding H47 / B03). It now holds itself to AUGER_PY_MB / AUGER_THREADS (pyframes.guard, which overrides
# this cap); the battery keeps the capped DuckDB connection as a second fence, as `python script.py out.parquet`
CAPPED = (
    "import sys, runpy, duckdb; duckdb.execute(\"SET memory_limit='2GB'\"); duckdb.execute('SET threads=2'); "
    "sys.argv = ['script.py', *sys.argv[1:]]; runpy.run_path('script.py', run_name='__main__')"
)


class NotApplicable(Exception):
    """The stage has nothing to work on in this dataset."""


# ---------------------------------------------------------------- comparing values


def as_json(value: Any) -> Any:
    """A Python value as the app writes it in JSON (SPEC 1.5)."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S") + (f".{value.microsecond:06d}".rstrip("0") if value.microsecond else "")
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    return value


def same(got: Any, want: Any) -> bool:
    """`got` (a JSON cell of the app) reads as `want` (a Python value)."""
    want = as_json(want)
    if blank(got) or blank(want):  # a blank is NULL or text of nothing but spaces (SPEC 1.5)
        return blank(got) and blank(want)
    if isinstance(want, bool) and isinstance(got, int) and not isinstance(got, bool):
        return got == int(want)  # a yes/no column the app kept as 1 / 0
    if isinstance(want, bool) or isinstance(got, bool):
        return got is want
    if isinstance(want, (dict, list)):
        try:
            return json.loads(got) == want if isinstance(got, str) else got == want
        except ValueError:
            return False
    if isinstance(want, (int, float)):
        try:
            number = float(got)
        except (TypeError, ValueError):
            return False
        return math.isclose(number, float(want), rel_tol=1e-9, abs_tol=1e-9)
    if isinstance(got, str) and isinstance(want, str) and len(want) == 19 and len(got) > 19 and got.startswith(want):
        return got[19:].strip(".0") == ""  # 2026-03-01 10:00:00 and 2026-03-01 10:00:00.000
    return got == want


def blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def short(value: Any, width: int = 60) -> str:
    text = repr(value)
    return text if len(text) <= width else text[: width - 3] + "..."


def q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# ---------------------------------------------------------------- the app


class Api:
    def __init__(self, client: Any, cid: str) -> None:
        self.client, self.cid = client, cid
        self.c = f"/api/cases/{cid}"

    def _check(self, response: Any, what: str) -> Any:
        if response.status_code != 200:
            raise AssertionError(f"{what}: {response.status_code} {response.text[:300]}")
        return response.json()

    def get(self, path: str, **params: Any) -> Any:
        return self._check(self.client.get(self.c + path, params=params), f"GET {path}")

    def post(self, path: str, body: Any) -> Any:
        return self._check(self.client.post(self.c + path, json=body), f"POST {path}")

    def drop(self, files: list[tuple[str, bytes]]) -> dict:
        response = self.client.post(f"{self.c}/files", files=[("files", (name, content)) for name, content in files])
        return self._check(response, "POST files")

    def step(self, nid: str, op: str, params: dict) -> tuple[str, dict]:
        body = self.post(f"/nodes/{nid}/steps", {"op": op, "params": params})
        status = body["nodes"][nid]
        if status["status"] == "error" or status.get("error"):
            raise AssertionError(f"{op}: the table fails after the step: {status.get('error')}")
        return body["step_id"], body

    def node(self, kind: str, inputs: list, params: dict) -> tuple[str, dict]:
        body = self.post("/nodes", {"kind": kind, "inputs": inputs, "params": params})
        nid = body["id"]
        status = self.state(True)["nodes"][nid]
        if status["status"] != "ok":
            raise AssertionError(f"{kind}: status {status['status']}: {status.get('error')}")
        return nid, status

    def state(self, wait: bool = True) -> dict:
        return self.get("/state", wait=1 if wait else 0)

    def rows(self, nid: str, at: str | None = None) -> tuple[list[dict], list[dict]]:
        """(columns, rows as dicts with "__rid") of the table as it leaves step `at` (all of it)."""
        found: list[dict] = []
        offset, columns = 0, []
        while True:
            params = {"offset": offset, "limit": PAGE, **({"at": at} if at else {})}
            page = self.get(f"/nodes/{nid}/rows", **params)
            columns = page["columns"]
            names = [column["name"] for column in columns]
            found += [{"__rid": row[0], **dict(zip(names, row[1:]))} for row in page["rows"]]
            offset += PAGE
            if offset >= page["total"]:
                return columns, found


# ---------------------------------------------------------------- picking columns by type


def pick(columns: list[dict], rows: list[dict]) -> dict[str, str | None]:
    """Columns for the pipeline, chosen by the family the app gave them and by what they hold."""

    def distinct(name: str) -> int:
        return len({json.dumps(row[name], sort_keys=True) for row in rows if not blank(row[name])})

    fam = {column["name"]: column["family"] for column in columns}
    names = list(fam)
    num = next((n for n in names if fam[n] in NUMBERS and distinct(n) >= 2), None) or next((n for n in names if fam[n] in NUMBERS), None)
    most = max(2, min(50, len(rows) // 2))
    tries = [("text", 2, most), ("bool", 1, 2), ("int", 2, most), ("date", 2, most), ("text", 2, 10**9), ("int", 2, 10**9)]
    cat = next((n for f, low, high in tries for n in names if fam[n] == f and low <= distinct(n) <= high), None)
    tries = [("bool", 2, 2), ("text", 2, 12), ("int", 2, 12), ("date", 2, 12)]
    cat2 = next((n for f, low, high in tries for n in names if n != cat and fam[n] == f and low <= distinct(n) <= high), None)
    date = next((n for n in names if fam[n] in DATES and distinct(n) >= 1), None)
    other = next((n for n in names if n not in (cat, num) and distinct(n) >= 1), None) or num
    return {"num": num, "cat": cat, "cat2": cat2, "date": date, "other": other, "first": names[0] if names else None}


# ---------------------------------------------------------------- the run


class Run:
    def __init__(self, name: str) -> None:
        self.name = name
        self.stages: dict[str, dict] = {}

    @contextmanager
    def stage(self, key: str) -> Iterator[None]:
        started = time.perf_counter()
        entry = {"ok": True, "detail": "", "seconds": 0.0}
        try:
            yield
        except NotApplicable as exc:
            entry.update(ok=None, detail=str(exc))
        except AssertionError as exc:
            entry.update(ok=False, detail=str(exc)[:1500])
        except Exception as exc:  # noqa: BLE001 - every failure is a finding, the run goes on
            entry.update(ok=False, detail=f"{type(exc).__name__}: {exc}"[:1200] + "\n" + traceback.format_exc(limit=3)[-600:])
        entry["seconds"] = round(time.perf_counter() - started, 3)
        self.stages[key] = entry

    def skip_rest(self, reason: str) -> None:
        for key in STAGES:
            self.stages.setdefault(key, {"ok": False, "detail": reason, "seconds": 0.0})


def run(name: str, folder: Path) -> dict:
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app
    from tests.validation.generality.datasets import build

    started = time.perf_counter()
    settings.DATA_DIR = folder / "data"
    ds = build(name)
    client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
    cid = client.post("/api/cases", json={"name": f"Generality {name}"}).json()["case"]["id"]
    api = Api(client, cid)
    out = Run(name)
    metrics: dict[str, Any] = {"rows": sum(t.rows for t in ds.tables), "cols": max((len(t.cols) for t in ds.tables), default=0)}
    tables: list[tuple[str, Any]] = []  # (node id, expected table)

    with out.stage("import"):
        t0 = time.perf_counter()
        body = api.drop(ds.files)
        api.state(True)
        metrics["import_s"] = round(time.perf_counter() - t0, 3)
        assert not body["failed"], f"failed: {body['failed']}"
        added = list(body["added"])
        tables[:] = list(zip(added, ds.tables))  # the stages below go on with the tables there are
        assert len(added) == len(ds.tables), f"{len(added)} tables added ({[body['recipe']['nodes'][n]['name'] for n in added]}), {len(ds.tables)} expected; notes: {body['notes'][:3]}"
    if not tables:
        out.skip_rest("nothing was imported")
        return _answer(out, metrics, started)

    state = api.state(True)
    with out.stage("rows"):
        wrong = [f"{state['recipe']['nodes'][nid]['name']}: {state['nodes'][nid]['rows']} rows, {t.rows} expected" for nid, t in tables if state["nodes"][nid]["rows"] != t.rows]
        assert not wrong, "; ".join(wrong)
    with out.stage("names"):
        problems = []
        for nid, t in tables:
            got = [column["name"] for column in state["nodes"][nid]["columns"]]
            if len(got) != len(t.cols):
                problems.append(f"{len(got)} columns {got[:12]}, {len(t.cols)} expected")
                continue
            if len({n.lower() for n in got}) != len(got) or any(not n.strip() for n in got):
                problems.append(f"names empty or taken twice: {got}")
            problems += [f"{g!r} for {c.name!r}" for g, c in zip(got, t.cols) if c.name is not None and g.strip() != c.name.strip()]
        assert not problems, "; ".join(problems[:12])
    with out.stage("types"):
        problems = []
        for nid, t in tables:
            got = state["nodes"][nid]["columns"]
            for column, col in zip(got, t.cols):
                if column["family"] not in col.fams:
                    problems.append(f"{column['name']}: {column['family']} (wanted {'/'.join(sorted(col.fams))})")
        assert not problems, "; ".join(problems[:20]) + (f" ... {len(problems)} in all" if len(problems) > 20 else "")
    with out.stage("values"):
        problems = []
        for nid, t in tables:
            columns, rows = api.rows(nid)
            if len(columns) != len(t.cols) or len(rows) != t.rows:
                raise NotApplicable("the table has other columns or rows than expected (see names / rows)")
            for column, col in zip(columns, t.cols):
                if column["family"] not in col.fams:
                    continue
                bad = [(i, row[column["name"]], want) for i, (row, want) in enumerate(zip(rows, col.values)) if not same(row[column["name"]], want)]
                if bad:
                    i, g, w = bad[0]
                    problems.append(f"{column['name']}: {len(bad)} of {len(rows)} cells differ, e.g. row {i + 1}: {short(g)} for {short(as_json(w))}")
        assert not problems, "; ".join(problems[:12])

    main_nid, main = tables[ds.main]
    _pipeline(api, out, main_nid, folder, metrics)
    return _answer(out, metrics, started)


def _answer(out: Run, metrics: dict, started: float) -> dict:
    metrics["seconds"] = round(time.perf_counter() - started, 3)
    scale = 1 if sys.platform == "darwin" else 1024  # ru_maxrss: bytes on macOS, kilobytes on Linux
    metrics["peak_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * scale / 2**20, 1)
    metrics["children_peak_mb"] = round(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss * scale / 2**20, 1)
    return {"dataset": out.name, "stages": {key: out.stages.get(key, {"ok": None, "detail": "not reached", "seconds": 0}) for key in STAGES}, "metrics": metrics}


# ---------------------------------------------------------------- the generic pipeline


def _pipeline(api: Api, out: Run, nid: str, folder: Path, metrics: dict) -> None:
    columns, base = api.rows(nid)
    p = pick(columns, base)
    metrics["picked"] = p
    fam = {column["name"]: column["family"] for column in columns}
    num, cat, cat2, date, other, first = (p[k] for k in ("num", "cat", "cat2", "date", "other", "first"))
    at: dict[str, str] = {}
    model: dict[str, list[dict]] = {"base": base}
    current = base

    def check_at(sid: str, want: list[dict], cols: list[str], label: str) -> list[dict]:
        _, got = api.rows(nid, sid)
        assert len(got) == len(want), f"{label}: {len(got)} rows, {len(want)} worked out"
        assert [r["__rid"] for r in got] == [r["__rid"] for r in want], f"{label}: other rows or another order"
        for name in cols:
            bad = [(g[name], w[name]) for g, w in zip(got, want) if not same(g.get(name), w[name])]
            assert not bad, f"{label}: {name}: {len(bad)} cells differ, e.g. {short(bad[0][0])} for {short(bad[0][1])}"
        return got

    with out.stage("filter"):
        if num:
            values = sorted(row[num] for row in current if row[num] is not None)
            if not values:
                raise NotApplicable("the number column is empty")
            cut = values[len(values) // 2]
            where = {"col": num, "op": ">=", "value": cut}
            want = [row for row in current if row[num] is not None and row[num] >= cut]
        elif cat:
            value = Counter(json.dumps(row[cat]) for row in current if not blank(row[cat])).most_common(1)
            if not value:
                raise NotApplicable("no value to keep")
            value = json.loads(value[0][0])
            where = {"col": cat, "op": "=", "value": value}
            want = [row for row in current if row[cat] == value]
        elif first:
            where = {"col": first, "op": "not_blank"}
            want = [row for row in current if not blank(row[first])]
        else:
            raise NotApplicable("no column")
        at["filter"], _ = api.step(nid, "filter", {"where": where, "mode": "keep"})
        check_at(at["filter"], want, [], "filter")
        current = model["filter"] = want

    with out.stage("formula"):
        if "filter" not in at:
            raise NotApplicable("no filter step")
        if num:
            expr = f"{q(num)} * 2 + 1"
            want = [{**row, "gx_formula": None if row[num] is None else row[num] * 2 + 1} for row in current]
        elif first:
            expr = f"CAST({q(first)} IS NULL AS INTEGER)"
            want = [{**row, "gx_formula": int(row[first] is None)} for row in current]
        else:
            raise NotApplicable("no column")
        at["formula"], _ = api.step(nid, "formula", {"name": "gx_formula", "expr": expr})
        check_at(at["formula"], want, ["gx_formula"], "formula")
        current = model["formula"] = want

    with out.stage("rank"):
        if not num or "formula" not in at:
            raise NotApplicable("no number column")
        filled = [row[num] for row in current if row[num] is not None]
        want = [{**row, "gx_rank": None if row[num] is None else 1 + sum(v > row[num] for v in filled)} for row in current]
        at["rank"], _ = api.step(nid, "rank", {"col": num, "dir": "desc", "ties": "share", "name": "gx_rank"})
        check_at(at["rank"], want, ["gx_rank"], "rank")
        current = model["rank"] = want

    with out.stage("date_part"):
        if not date or not at:
            raise NotApplicable("no date column")
        want = [{**row, "gx_year": None if row[date] is None else int(str(row[date])[:4])} for row in current]
        at["date_part"], _ = api.step(nid, "date_part", {"cols": [date], "part": "year", "name": "gx_year"})
        check_at(at["date_part"], want, ["gx_year"], "date_part")
        current = model["date_part"] = want

    mid_key = next((k for k in ("date_part", "rank", "formula", "filter") if k in at), None)
    mid = at.get(mid_key) if mid_key else None
    at_mid = model[mid_key] if mid_key else base

    with out.stage("dedupe"):
        key = cat or first
        if not key or not at:
            raise NotApplicable("no column")
        seen, want = set(), []
        for row in current:
            k = json.dumps(None if blank(row[key]) else row[key])
            if k not in seen:
                seen.add(k)
                want.append(row)
        at["dedupe"], _ = api.step(nid, "dedupe", {"keys": [key], "keep": "first"})
        check_at(at["dedupe"], want, [], "dedupe")
        current = model["dedupe"] = want

    # boards: a view step of each type at the end of the path, read at the middle step
    for kind, spec in (("histogram", {"col": num or cat}), ("stats", {"columns": None}), ("pivot", {}), ("chart", {})):
        try:
            api.step(nid, "view", {"type": kind, "title": "", "spec": spec})
        except AssertionError:
            pass  # a board that cannot be added shows in its read below

    with out.stage("histogram"):
        col = num or cat
        if not col or mid is None:
            raise NotApplicable("no column to draw")
        got = api.post(f"/nodes/{nid}/histogram", {"col": col, "at": mid})
        values = [row[col] for row in at_mid]
        filled = [v for v in values if not blank(v)]
        assert got["n"] == len(filled) and got["blank"] == len(values) - len(filled), f"n {got['n']} blank {got['blank']}, worked out {len(filled)} / {len(values) - len(filled)}"
        bars = got["bars"]
        assert sum(bar["n"] for bar in bars) == len(filled), f"the bars hold {sum(bar['n'] for bar in bars)} rows of {len(filled)}"
        if got["kind"] == "bands":
            for i, bar in enumerate(bars):
                last = i == len(bars) - 1
                n = sum(bar["lo"] <= v < bar["hi"] or (last and v == bar["hi"]) for v in filled)
                assert n == bar["n"], f"bar {bar['label']}: {bar['n']} rows, worked out {n}"

    with out.stage("stats"):
        if mid is None:
            raise NotApplicable("no step")
        got = api.post(f"/nodes/{nid}/stats", {"columns": None, "at": mid})
        heads = [column["name"] for column in got["columns"]]
        problems = []
        for row in got["rows"]:
            entry = dict(zip(heads, row[1:]))
            name = entry["column"]
            values = [r[name] for r in at_mid]
            filled = [v for v in values if not blank(v)]
            if entry["filled"] != len(filled) or entry["blank"] != len(values) - len(filled):
                problems.append(f"{name}: filled {entry['filled']} blank {entry['blank']}, worked out {len(filled)} / {len(values) - len(filled)}")
            different = len({json.dumps(v, sort_keys=True) for v in filled})
            if entry["different values"] != different:
                problems.append(f"{name}: {entry['different values']} different values, worked out {different}")
            if fam.get(name) in NUMBERS and filled:
                mean = sum(filled) / len(filled)
                if entry["average"] is None or not math.isclose(entry["average"], mean, rel_tol=1e-9, abs_tol=1e-9):
                    problems.append(f"{name}: average {entry['average']}, worked out {mean}")
                if not (same(entry["lowest"], min(filled)) and same(entry["highest"], max(filled))):
                    problems.append(f"{name}: lowest/highest {entry['lowest']}/{entry['highest']}, worked out {min(filled)}/{max(filled)}")
        assert len(got["rows"]) == len(at_mid[0]) - 1 if at_mid else True, f"{len(got['rows'])} rows of stats"
        assert not problems, "; ".join(problems[:10])

    with out.stage("chart"):
        if not cat or mid is None:
            raise NotApplicable("no column to group by")
        measure = {"kind": "agg", "agg": "sum", "col": num, "name": "gx"} if num else {"kind": "agg", "agg": "count", "name": "gx"}
        spec = {"plain": True, "type": "bar", "node": nid, "x": {"col": cat}, "measures": [measure]}
        got = api.post("/charts/data", {"spec": spec, "at": mid})
        want: dict[str, float] = {}
        for row in at_mid:
            label = _label(row[cat])
            want[label] = want.get(label, 0) + ((row[num] or 0) if num else 1)
        pairs = list(zip(got["cats"], got["series"][0]["values"]))
        shown = {_label(c["key"]): v for c, v in pairs if not c.get("other")}
        rest = [v for c, v in pairs if c.get("other")]
        assert got["cut"]["x"] or len(shown) == len(want), f"{len(shown)} bars, {len(want)} groups"
        bad = [(k, v, want.get(k)) for k, v in shown.items() if want.get(k) is None or not math.isclose(v or 0, want[k], rel_tol=1e-9, abs_tol=1e-6)]
        if rest:  # "Other": worked out again on exactly the rows of the groups not shown
            left = sum(w for k, w in want.items() if k not in shown)
            bad += [("Other", rest[0], left)] if not math.isclose(rest[0] or 0, left, rel_tol=1e-9, abs_tol=1e-6) else []
        assert not bad, f"{len(bad)} bars differ, e.g. {bad[:3]}"

    with out.stage("pivot_read"):
        if not cat or mid is None:
            raise NotApplicable("no column to group by")
        across = cat2
        spec = {"rows": [{"col": cat}], "across": {"col": across} if across else None, "values": [{"agg": "count"}]}
        got = api.post(f"/nodes/{nid}/pivot", {"spec": spec, "at": mid, "limit": 1000})
        want_counts = Counter((_label(r[cat]), _label(r[across]) if across else None) for r in at_mid)
        fields = got["fields"]
        cells: dict[tuple, int] = {}
        keys = got["across"]["keys"] if got.get("across") else [None]
        for row in got["rows"]:
            label = _label(row[1])
            values = [v for f, v in zip(fields, row[1:]) if f["role"] == "value"]
            for key, v in zip(keys, values):
                cells[(label, _label(key) if across else None)] = v
        bad = [(k, cells.get(k), n) for k, n in want_counts.items() if cells.get(k) != n]
        bad += [(k, v, 0) for k, v in cells.items() if k not in want_counts and v not in (0, None)]
        assert not bad, f"{len(bad)} cells differ, e.g. {bad[:3]}"

    def read(table: str) -> tuple[list[dict], list[dict]]:
        return api.rows(table)

    with out.stage("group"):
        if not cat or mid is None:
            raise NotApplicable("no column to group by")
        aggs = [{"name": "gx_count", "agg": "count"}, {"name": "gx_distinct", "agg": "count_distinct", "col": other}]
        if num:
            aggs += [{"name": "gx_sum", "agg": "sum", "col": num}, {"name": "gx_mean", "agg": "avg", "col": num}]
        gid, _ = api.node("group", [{"table": nid, "at": mid}], {"by": [{"col": cat}], "aggs": aggs})
        _, got = read(gid)
        groups: dict[str, list[dict]] = {}
        for row in at_mid:
            groups.setdefault(_label(row[cat]), []).append(row)
        assert len(got) == len(groups), f"{len(got)} groups, worked out {len(groups)}"
        problems = []
        for row in got:
            members = groups.get(_label(row[cat]))
            if members is None:
                problems.append(f"group {row[cat]!r} is not in the data")
                continue
            values = [m[num] for m in members if m[num] is not None] if num else []
            want = {"gx_count": len(members), "gx_distinct": len({json.dumps(m[other], sort_keys=True) for m in members if not blank(m[other])})}
            if num:
                want |= {"gx_sum": sum(values) if values else None, "gx_mean": sum(values) / len(values) if values else None}
            for key, w in want.items():
                g = row[key]
                if key == "gx_sum" and w is None and g == 0:
                    continue
                if not (g == w if w is None or g is None else math.isclose(g, w, rel_tol=1e-9, abs_tol=1e-6)):
                    problems.append(f"{row[cat]!r} {key}: {g}, worked out {w}")
        assert not problems, "; ".join(problems[:8])

    with out.stage("pivot"):
        if not cat or not cat2 or mid is None:
            raise NotApplicable("no second column with few values")
        pid, status = api.node("pivot", [{"table": nid, "at": mid}], {"rows": [{"col": cat}], "columns": {"col": cat2}, "value": {"agg": "count"}})
        _, got = read(pid)
        names = [c["name"] for c in status["columns"]][1:]
        want_counts = Counter((_label(r[cat]), _label(r[cat2])) for r in at_mid)
        problems = []
        across = {_label(r[cat2]) for r in at_mid}
        missing = [a for a in across if a not in names]
        if missing:
            problems.append(f"columns {names} lack {missing}")
        for row in got:
            for name in names:
                n = want_counts.get((_label(row[cat]), name), 0)
                if (row[name] or 0) != n:
                    problems.append(f"{row[cat]!r} x {name}: {row[name]}, worked out {n}")
        assert len(got) == len({_label(r[cat]) for r in at_mid}), f"{len(got)} rows"
        assert not problems, "; ".join(problems[:8])

    with out.stage("join"):
        if not cat or mid is None:
            raise NotApplicable("no key column")
        keys = list(dict.fromkeys(_text(r[cat]) for r in at_mid if not blank(r[cat])))
        if not keys:
            raise NotApplicable("no key")
        body = io.StringIO()
        writer = csv.writer(body, lineterminator="\n")
        writer.writerow([cat, "gx_lookup"])
        writer.writerows([key, f"L{i}"] for i, key in enumerate(keys, start=1))
        dropped = api.drop([("gx_lookup.csv", body.getvalue().encode("utf-8"))])
        lid = dropped["added"][0]
        right = dropped["nodes"][lid]["columns"][0]["name"]
        jid, _ = api.node("join", [{"table": nid, "at": mid}, lid], {"how": "left", "on": [{"left": cat, "right": right}], "match": "exact"})
        _, got = read(jid)
        assert len(got) == len(at_mid), f"{len(got)} rows, {len(at_mid)} on the left"
        index = {key: f"L{i}" for i, key in enumerate(keys, start=1)}
        bad = [(r[cat], r.get("gx_lookup")) for r, left in zip(got, at_mid) if r.get("gx_lookup") != (None if blank(left[cat]) else index[_text(left[cat])])]
        assert not bad, f"{len(bad)} rows got another match, e.g. {bad[:3]}"

    with out.stage("union"):
        body = api.post(f"/nodes/{nid}/duplicate", {})
        copy = body["id"]
        uid, status = api.node("append", [nid, copy], {"by": "name"})
        _, end = read(nid)
        _, got = read(uid)
        assert len(got) == 2 * len(end), f"{len(got)} rows, 2 x {len(end)} expected"
        names = [c for c in (end[0] if end else {}) if c != "__rid"]
        bad = [i for i, (g, w) in enumerate(zip(got, end + end)) if not all(same(g.get(n), w[n]) for n in names)]
        assert not bad, f"{len(bad)} rows differ from the two tables, e.g. row {bad[0] + 1}"

    with out.stage("export"):
        response = api.client.get(f"{api.c}/nodes/{nid}/export", params={"format": "csv"})
        assert response.status_code == 200, f"{response.status_code} {response.text[:200]}"
        lines = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
        end_cols, end = read(nid)
        names = [c["name"] for c in end_cols]
        assert lines and lines[0] == names, f"header {lines[:1]} for {names}"
        assert len(lines) - 1 == len(end), f"{len(lines) - 1} rows in the file, {len(end)} in the table"
        bad = [(n, cell, row[n]) for line, row in zip(lines[1:], end) for n, cell in zip(names, line) if not _text_same(cell, row[n])]
        assert not bad, f"{len(bad)} cells differ, e.g. {bad[:3]}"

    with out.stage("code_steps"):
        listing = api.get(f"/nodes/{nid}/code")
        problems, tried = [], 0
        for entry in listing["steps"]:
            if entry["how"] not in ("sql", "pandas") or not entry["enabled"]:
                continue
            tried += 1
            ran = api.post(f"/nodes/{nid}/code/run", {"code": entry["code"], "step_id": entry["id"], "limit": 500})
            if not ran["ok"]:
                problems.append(f"{entry['op']}: {ran['error']}")
                continue
            page = api.get(f"/nodes/{nid}/rows", at=entry["id"], limit=500)
            if ran["total"] != page["total"]:
                problems.append(f"{entry['op']}: {ran['total']} rows from the code, {page['total']} from the app")
            if [(c["name"], c["family"]) for c in ran["columns"]] != [(c["name"], c["family"]) for c in page["columns"]]:
                problems.append(f"{entry['op']}: columns {[(c['name'], c['family']) for c in ran['columns']][:6]} for {[(c['name'], c['family']) for c in page['columns']][:6]}")
                continue
            diff = [i for i, (a, b) in enumerate(zip(ran["rows"], page["rows"])) if len(a) != len(b) or not all(same(x, y) for x, y in zip(a, b))]
            if diff:
                problems.append(f"{entry['op']}: {len(diff)} rows differ, e.g. code {short(ran['rows'][diff[0]], 120)} app {short(page['rows'][diff[0]], 120)}")
        if not tried:
            raise NotApplicable("no step with code")
        assert not problems, "; ".join(problems[:6])

    with out.stage("script"):
        _script(api, nid, folder)


def _label(value: Any) -> str:
    """How a value names a group, a bar or a pivot column."""
    if blank(value):
        return "(blank)"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value)


def _text(value: Any) -> str:
    """A value as text in a CSV file."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _text_same(cell: str, value: Any) -> bool:
    if blank(value):
        return cell.strip() == ""
    if isinstance(value, bool):
        return cell.lower() in (("true", "yes", "1") if value else ("false", "no", "0"))
    if isinstance(value, (int, float)):
        try:
            return math.isclose(float(cell), float(value), rel_tol=1e-9, abs_tol=1e-9)
        except ValueError:
            return False
    return same(cell, value)


def _script(api: Api, nid: str, folder: Path) -> None:
    import pyarrow.parquet as pq

    response = api.client.get(f"{api.c}/nodes/{nid}/script.py")
    assert response.status_code == 200, f"script.py: {response.status_code} {response.text[:200]}"
    work = folder / "script"
    work.mkdir(exist_ok=True)
    (work / "script.py").write_text(response.text, encoding="utf-8")
    from app.config import settings

    stored = settings.DATA_DIR / "cases" / api.cid / "files"
    for fid, info in api.state(False)["files"].items():
        matches = list(stored.glob(f"{fid}_*")) or list(stored.glob(f"{fid}*"))
        assert matches, f"the file {info['name']} is not in the case folder"
        shutil.copyfile(matches[0], work / info["name"])
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(work), "OMP_NUM_THREADS": "2"}
    done = subprocess.run([sys.executable, "-I", "-c", CAPPED, "out.parquet"], cwd=work, capture_output=True, text=True, timeout=SCRIPT_TIMEOUT_S, env=env)
    assert done.returncode == 0, f"the script failed: {(done.stderr or done.stdout)[-700:]}"
    table = pq.read_table(work / "out.parquet")
    end_cols, end = api.rows(nid)
    names = [c["name"] for c in end_cols]
    assert table.column_names == names, f"columns {table.column_names[:8]} for {names[:8]}"
    got = table.to_pylist()
    assert len(got) == len(end), f"{len(got)} rows from the script, {len(end)} in the app"
    bad = [(n, g[n], w[n]) for g, w in zip(got, end) for n in names if not same(w[n], g[n])]
    assert not bad, f"{len(bad)} cells differ, e.g. {[(n, short(g), short(w)) for n, g, w in bad[:3]]}"


# ---------------------------------------------------------------- the long table (2,000,000 rows)


def run_long(folder: Path) -> dict:
    """The long dataset: the stages that make sense at this size, every expected number worked out
    from `datasets.long_row` without keeping the rows."""
    from fastapi.testclient import TestClient

    from app.config import settings
    from app.main import app
    from tests.validation.generality.datasets import LONG_ROWS, build, long_row

    started = time.perf_counter()
    settings.DATA_DIR = folder / "data"
    out = Run("long")
    metrics: dict[str, Any] = {"rows": LONG_ROWS, "cols": 8}
    t0 = time.perf_counter()
    ds = build("long")
    metrics["generate_s"] = round(time.perf_counter() - t0, 1)
    metrics["file_mb"] = round(len(ds.files[0][1]) / 2**20, 1)
    client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
    cid = client.post("/api/cases", json={"name": "Generality long"}).json()["case"]["id"]
    api = Api(client, cid)
    sums: dict[str, float] = {}
    counts: Counter = Counter()
    kept = 0
    for i in range(LONG_ROWS):
        row = long_row(i)
        value = float(row[3])
        sums[row[1]] = sums.get(row[1], 0.0) + value
        counts[row[1]] += 1
        kept += value >= 500
    nid = ""
    with out.stage("import"):
        t0 = time.perf_counter()
        body = api.drop(ds.files)
        del ds
        api.state(True)
        metrics["import_s"] = round(time.perf_counter() - t0, 1)
        assert not body["failed"], body["failed"]
        nid = body["added"][0]
    if not nid:
        out.skip_rest("nothing was imported")
        return _answer(out, metrics, started)
    state = api.state(True)
    with out.stage("rows"):
        assert state["nodes"][nid]["rows"] == LONG_ROWS, state["nodes"][nid]["rows"]
    with out.stage("types"):
        got = [c["family"] for c in state["nodes"][nid]["columns"]]
        want = [["int", "text"], ["text"], ["text"], ["decimal"], ["int"], ["date"], ["bool"], ["datetime"]]
        assert all(g in w for g, w in zip(got, want)), got
    names = [c["name"] for c in state["nodes"][nid]["columns"]]
    typed = state["recipe"]["nodes"][nid]["steps"][0]["id"]  # the automatic types step: the table typed, before the filter
    with out.stage("filter"):
        t0 = time.perf_counter()
        sid, body = api.step(nid, "filter", {"where": {"col": names[3], "op": ">=", "value": 500}, "mode": "keep"})
        rows = api.state(True)["nodes"][nid]["rows"]
        metrics["filter_s"] = round(time.perf_counter() - t0, 2)
        assert rows == kept, f"{rows} rows kept, worked out {kept}"
    with out.stage("group"):
        t0 = time.perf_counter()
        gid, _ = api.node("group", [{"table": nid, "at": typed}], {"by": [{"col": names[1]}], "aggs": [{"name": "gx_sum", "agg": "sum", "col": names[3]}, {"name": "gx_count", "agg": "count"}]})
        _, got = api.rows(gid)
        metrics["group_s"] = round(time.perf_counter() - t0, 2)
        bad = [r for r in got if r["gx_count"] != counts[r[names[1]]] or not math.isclose(r["gx_sum"], sums[r[names[1]]], rel_tol=1e-9)]
        assert len(got) == 20 and not bad, f"{len(got)} groups, {len(bad)} differ: {bad[:2]}"
    with out.stage("histogram"):
        t0 = time.perf_counter()
        got = api.post(f"/nodes/{nid}/histogram", {"col": names[3], "at": typed})
        metrics["histogram_s"] = round(time.perf_counter() - t0, 2)
        assert got["n"] == LONG_ROWS and sum(b["n"] for b in got["bars"]) == LONG_ROWS, (got["n"], sum(b["n"] for b in got["bars"]))
    with out.stage("stats"):
        t0 = time.perf_counter()
        got = api.post(f"/nodes/{nid}/stats", {"columns": None, "at": typed})
        metrics["stats_s"] = round(time.perf_counter() - t0, 2)
        heads = [c["name"] for c in got["columns"]]
        entry = dict(zip(heads, got["rows"][3][1:]))
        mean = sum(sums.values()) / LONG_ROWS
        assert entry["filled"] == LONG_ROWS and math.isclose(entry["average"], mean, rel_tol=1e-9), (entry["filled"], entry["average"], mean)
    with out.stage("export"):
        t0 = time.perf_counter()
        response = client.get(f"{api.c}/nodes/{nid}/export", params={"format": "csv"})
        metrics["export_s"] = round(time.perf_counter() - t0, 2)
        assert response.status_code == 200, response.text[:300]
        lines = response.content.count(b"\n")
        assert lines - 1 == kept, f"{lines - 1} rows in the file, {kept} expected"
    with out.stage("code_steps"):
        t0 = time.perf_counter()
        listing = api.get(f"/nodes/{nid}/code")
        entry = next(e for e in listing["steps"] if e["op"] == "filter")
        ran = api.post(f"/nodes/{nid}/code/run", {"code": entry["code"], "step_id": entry["id"], "limit": 50})
        metrics["code_run_s"] = round(time.perf_counter() - t0, 2)
        assert ran["ok"] and ran["total"] == kept, (ran.get("error"), ran.get("total"), kept)
    with out.stage("script"):
        t0 = time.perf_counter()
        _script_long(api, nid, folder, kept)
        metrics["script_s"] = round(time.perf_counter() - t0, 1)
    return _answer(out, metrics, started)


def _script_long(api: Api, nid: str, folder: Path, kept: int) -> None:
    import pyarrow.parquet as pq

    from app.config import settings

    response = api.client.get(f"{api.c}/nodes/{nid}/script.py")
    assert response.status_code == 200, response.text[:200]
    work = folder / "script"
    work.mkdir(exist_ok=True)
    (work / "script.py").write_text(response.text, encoding="utf-8")
    stored = settings.DATA_DIR / "cases" / api.cid / "files"
    for fid, info in api.state(False)["files"].items():
        shutil.copyfile(next(stored.glob(f"{fid}_*")), work / info["name"])
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(work), "OMP_NUM_THREADS": "2"}
    done = subprocess.run([sys.executable, "-I", "-c", CAPPED, "out.parquet"], cwd=work, capture_output=True, text=True, timeout=SCRIPT_TIMEOUT_S, env=env)
    assert done.returncode == 0, f"the script failed: {(done.stderr or done.stdout)[-700:]}"
    assert pq.read_metadata(work / "out.parquet").num_rows == kept


# ---------------------------------------------------------------- entry points


def run_in_process(name: str, timeout: float = 900) -> dict:
    """Run one dataset in a new Python process and read its answer (what the tests call)."""
    root = Path(__file__).resolve().parents[3]
    with tempfile.TemporaryDirectory(prefix=f"gx_{name}_") as folder:
        answer = Path(folder) / "out.json"
        env = {**os.environ, "AUGER_THREADS": os.environ.get("AUGER_THREADS", "2"), "AUGER_MEMORY": os.environ.get("AUGER_MEMORY", "1GB")}
        done = subprocess.run(
            [sys.executable, "-m", "tests.validation.generality.pipeline", name, str(answer)],
            cwd=root, capture_output=True, text=True, timeout=timeout, env=env,
        )  # fmt: skip
        if done.returncode != 0 or not answer.exists():
            reason = f"the run did not finish ({done.returncode}): {(done.stderr or done.stdout)[-800:]}"
            return {"dataset": name, "stages": {k: {"ok": False, "detail": reason, "seconds": 0} for k in STAGES}, "metrics": {}}
        return json.loads(answer.read_text(encoding="utf-8"))


def _mark(entry: dict) -> str:
    return {True: "ok", False: "FAIL", None: "n/a"}[entry["ok"]]


def report(names: list[str]) -> str:
    lines = ["| dataset | " + " | ".join(STAGES) + " | s | peak MB | worker MB |", "|" + "---|" * (len(STAGES) + 4)]
    fails = []
    for name in names:
        answer = run_in_process(name)
        stages, m = answer["stages"], answer["metrics"]
        lines.append(f"| {name} | " + " | ".join(_mark(stages[k]) for k in STAGES) + f" | {m.get('seconds', '')} | {m.get('peak_mb', '')} | {m.get('children_peak_mb', '')} |")
        fails += [f"- {name} / {k}: {v['detail'][:400]}" for k, v in stages.items() if v["ok"] is False]
        print(lines[-1], file=sys.stderr, flush=True)
    return "\n".join(lines + ["", *fails])


def main(argv: list[str]) -> int:
    if argv and argv[0] == "--report":
        from tests.validation.generality.datasets import NAMES

        print(report(argv[1:] or list(NAMES)))
        return 0
    name, target = argv[0], Path(argv[1])
    os.environ.setdefault("AUGER_THREADS", "2")
    os.environ.setdefault("AUGER_MEMORY", "1GB")
    with tempfile.TemporaryDirectory(prefix="gx_run_") as folder:
        answer = run_long(Path(folder)) if name == "long" else run(name, Path(folder))
        from app import cases

        cases.close_all()
    target.write_text(json.dumps(answer, indent=1, default=str), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
