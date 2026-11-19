"""The blind battery's heavy sets: a file of 3,000 columns, a file of 3,000,000 thin rows, and the
downloaded script.py held to AUGER_PY_MB.

- wide_3000: with today's settings the file is refused, and the refusal must name the limit and its
  number. Then the stages of kit.STAGES run in a process of its own started with
  AUGER_FILE_COLUMNS=3500 (heavy_child.py), as a person who raised the setting would see them.
- thin_3m: import, the sums of the whole file read back through the CSV export, Group by, Filter, a
  code run of the Filter step, script.py of the Group by table, and the same script under a memory
  cap far too small (it must stop itself with exit code 3 and a line naming AUGER_PY_MB).

The thin set has 3,000,000 rows by default (about 30 s in all); GENERALITY_SLOW=1 makes it 10,000,000.
"""

from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
from collections import Counter, defaultdict

import pytest

from tests.validation.generality_blind import datasets as D, kit
from tests.validation.generality_blind.known import KNOWN

SLOW = os.environ.get("GENERALITY_SLOW") == "1"
THIN_ROWS = 10_000_000 if SLOW else 3_000_000


def _marked(name: str, stages: list[str]) -> list:
    out = []
    for stage in stages:
        mark = KNOWN.get((name, stage))
        out.append(pytest.param(stage, marks=[pytest.mark.xfail(strict=True, reason=mark)] if mark else [], id=stage))
    return out


# ------------------------------------------------------------------ 3,000 columns


def test_wide_default_refusal_names_the_limit(api: kit.Api) -> None:
    data, header, *_ = D.wide(3000, 60)
    cid = api.new_eda("blind wide default")
    answer = api.upload(cid, "wide.csv", data)
    if answer.get("added"):
        nid = answer["added"][0]
        cols = api.columns(cid, nid)
        if len(cols) < len(header):  # cut: the receipt must say so, with the number and the setting
            said = " ".join(map(str, answer.get("notes") or []))
            assert "AUGER_FILE_COLUMNS" in said and "2,000" in said, said
    else:
        said = " ".join(f["message"] for f in answer.get("failed") or [])
        assert "AUGER_FILE_COLUMNS" in said and "2,000" in said, said
        assert "3,000 fields" in said and "AUGER_LINE_CHARS" not in said, said  # G12: the limit hit, with the size found


@pytest.fixture(scope="module")
def wide_results(tmp_path_factory: pytest.TempPathFactory) -> dict:
    folder = tmp_path_factory.mktemp("wide") / "data"
    env = {k: v for k, v in os.environ.items() if not k.startswith("AUGER_")}
    env.update(AUGER_DATA=str(folder), AUGER_FILE_COLUMNS="3500", AUGER_THREADS="2", AUGER_MEMORY="1GB")
    done = subprocess.run([sys.executable, "-m", "tests.validation.generality_blind.heavy_child", str(folder)], cwd=kit.ROOT, env=env,
                          capture_output=True, text=True, timeout=900)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.strip().splitlines()[-1])


WIDE_STAGES = ["import", "types", "values", "filter", "computed", "group", "pivot", "join", "union", "export", "code_pandas", "code_sql"]


@pytest.mark.parametrize("stage", _marked("wide_3000", WIDE_STAGES))
def test_wide(wide_results: dict, stage: str) -> None:
    said = wide_results.get(stage, "fail: not run (the import failed)" if stage != "import" else "fail: not run")
    if said.startswith("skip"):
        pytest.skip(said)
    assert said == "ok", said


# ------------------------------------------------------------------ 3,000,000 thin rows


@pytest.fixture(scope="module")
def thin(api: kit.Api) -> dict:
    data, total, k7 = D.thin(THIN_ROWS)
    cid = api.new_eda("blind thin")
    answer = api.upload(cid, "thin.csv", data)
    return {"cid": cid, "answer": answer, "files": [("thin.csv", data)], "total": total, "k7": k7, "cache": {}}


def _src(thin: dict) -> str:
    added = thin["answer"].get("added") or []
    assert added, f"no table: {thin['answer'].get('failed')}"
    return added[0]


def _read_back(api: kit.Api, thin: dict) -> dict:
    """Per value of the whole-number column: rows and the sum of the decimal column, from the CSV export."""
    if "sums" not in thin["cache"]:
        cols = api.columns(thin["cid"], _src(thin))
        ki = next(i for i, c in enumerate(cols) if c["family"] == "int")
        vi = next(i for i, c in enumerate(cols) if c["family"] == "decimal")
        text = api.export_csv(thin["cid"], _src(thin)).decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text, newline=""))
        header = next(reader)
        n, by = 0, defaultdict(lambda: [0, 0.0])
        for row in reader:
            cell = by[int(row[ki])]
            cell[0] += 1
            cell[1] += float(row[vi])
            n += 1
        thin["cache"]["sums"] = {"header": header, "rows": n, "by": dict(by), "k": cols[ki]["name"], "v": cols[vi]["name"]}
    return thin["cache"]["sums"]


THIN_STAGES = ["import", "export_sums", "group", "filter", "code_pandas", "script", "script_cap"]


@pytest.mark.parametrize("stage", _marked("thin_3m", THIN_STAGES))
def test_thin(api: kit.Api, thin: dict, stage: str) -> None:
    cid = thin["cid"]
    if stage == "import":
        assert not thin["answer"].get("failed"), thin["answer"]["failed"]
        st = api.ok_status(cid, _src(thin))
        assert st["rows"] == THIN_ROWS, st["rows"]
        assert [c["family"] for c in st["columns"]] == ["int", "decimal"], st["columns"]
        return
    sums = _read_back(api, thin)
    if stage == "export_sums":
        assert sums["rows"] == THIN_ROWS
        assert kit.close(sum(v[1] for v in sums["by"].values()), thin["total"] / 100, 1e-9)
        assert sums["by"][7][0] == thin["k7"]
        return
    if stage == "group" or stage.startswith("script"):
        if "group" not in thin["cache"]:
            thin["cache"]["group"] = api.add_node(cid, "group", [_src(thin)], {"by": [{"col": sums["k"]}], "aggs": [
                {"name": "blind_n", "agg": "count"}, {"name": "blind_sum", "agg": "sum", "col": sums["v"]}]})
        gid = thin["cache"]["group"]
        cols, _, rows = api.rows(cid, gid)
        names = [c["name"] for c in cols]
        got = {r[names.index(sums["k"])]: (r[names.index("blind_n")], r[names.index("blind_sum")]) for r in rows}
        if stage == "group":
            assert len(got) == len(sums["by"])
            bad = [k for k, (n, s) in sums["by"].items() if got.get(k, (None, None))[0] != n or not kit.close(got[k][1], s, 1e-9)]
            assert not bad, f"groups that differ: {bad[:5]}"
            return
        mb = 1024 if stage == "script" else 64
        done, folder = kit.run_script(api.script(cid, gid), thin["files"], mb=mb, timeout=600)
        if stage == "script_cap":
            said = (done.stdout or "") + (done.stderr or "")
            assert done.returncode == 3 and "AUGER_PY_MB" in said, f"exit {done.returncode}: {said[-400:]}"
            return
        assert done.returncode == 0, (done.stderr or done.stdout)[-600:]
        out = list(csv.reader(io.StringIO((folder / "out.csv").read_text(encoding="utf-8-sig"), newline="")))
        assert out[0] == names, out[0]
        bad = [i for i, (r, o) in enumerate(zip(rows, out[1:])) if any(not kit.cell_matches(a, cols[j]["family"], s) for j, (a, s) in enumerate(zip(r, o)))]
        assert len(out) - 1 == len(rows) and not bad, f"{len(out) - 1} rows; rows that differ: {bad[:5]}"
        return
    # filter and its code
    if "filter" not in thin["cache"]:
        nid = api.branch(cid, _src(thin))
        sid = api.add_step(cid, nid, "filter", {"where": {"col": sums["k"], "op": "=", "value": 7}, "mode": "keep"})
        thin["cache"]["filter"] = (nid, sid)
    nid, sid = thin["cache"]["filter"]
    cols, rids, rows = api.rows(cid, nid)
    vi = [c["name"] for c in cols].index(sums["v"])
    if stage == "filter":
        assert len(rows) == sums["by"][7][0]
        assert kit.close(sum(r[vi] for r in rows), sums["by"][7][1], 1e-9)
        return
    code = api.step_code(cid, nid, sid, "pandas")["code"]
    run = api.run_code(cid, nid, code, sid, "pandas")
    assert run.get("ok"), run.get("error")
    assert run["total"] == len(rows)
    assert not kit.same_rows(rows[: len(run["rows"])], [r[1:] for r in run["rows"]])
