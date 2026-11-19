"""The pandas of every kind of step, on the datasets of the generality battery (SPEC 33).

Each dataset is dropped through the API as a user would. For every table it makes, steps are
picked by the families of its columns (never by a name: the first text column, the first number
column, the first date ...), each step's pandas is put in its place (it runs in the worker as a
python step) and the table must be the engine's table: names, types, identities, order, cells.
The step is then taken out again, so each step reads the table as imported.

Each dataset runs a third of the forms, a different third for each, so every form runs across the battery: about
4 minutes (AUGER_THREADS=2); PANDAS_CODE_SHARE=1 runs every form on every dataset (about 11 minutes); `-k <dataset>`
runs one."""

from __future__ import annotations

import os
from typing import Any

import pytest

from app import codegen, engine, steps
from app.errors import UserError
from tests.validation.generality.datasets import NAMES, build
from tests.verification.code.test_code_kit import same, snapshot


def _first(columns: list[dict], *families: str) -> dict | None:
    return next((column for column in columns if column["family"] in families), None)


def forms(columns: list[dict]) -> list[tuple[str, dict]]:
    """Steps that fit a table with these columns, picked by the families of the columns."""
    text, number = _first(columns, "text"), _first(columns, "int", "decimal")
    numbers = [column for column in columns if column["family"] in ("int", "decimal")]
    day, moment, flag = _first(columns, "date", "datetime"), _first(columns, "datetime"), _first(columns, "bool")
    first = columns[0]["name"]
    found: list[tuple[str, dict]] = [
        ("sort", {"by": [{"col": first, "dir": "desc"}]}),
        ("dedupe", {"keys": [first], "keep": "last"}),
        ("filter", {"where": {"col": first, "op": "is_blank"}, "mode": "remove"}),
        ("number_rows", {}),
        ("set_types", {"columns": {first: "text"}}),
        ("make_id", {"how": "columns", "cols": [column["name"] for column in columns[:3]]}),
        ("sample", {"how": "percent", "n": 50, "seed": 3}),
    ]
    if text:
        t = text["name"]
        found += [
            ("text", {"fn": "clean", "cols": [t]}),
            ("text", {"fn": "title", "cols": [t]}),
            ("extract", {"col": t, "part": "before", "find": " "}),
            ("text_flag", {"col": t, "how": "contains", "find": "a"}),
            ("text_length", {"cols": [t]}),
            ("pad", {"cols": [t], "width": 12, "with": "·"}),
            ("similar", {"col": t, "against": "text", "text": "abc", "how": "edits"}),
            ("encode", {"cols": [t], "fn": "url", "name": "coded"}),
            ("replace", {"find": "e", "with": "E", "mode": "contains", "cols": [t]}),
            ("split", {"col": t, "mode": "text", "by": " ", "into": ["w1", "w2"]}),
            ("fill", {"cols": [t], "mode": "common"}),
            ("set_types", {"columns": {t: {"to": "decimal", "clean": True}}}),
            ("set_types", {"columns": {t: "date"}}),
            ("keep_frequent", {"col": t, "n": 3}),
            ("rank", {"col": t, "ties": "dense"}),
        ]
    if number:
        n = number["name"]
        found += [
            ("round", {"cols": [n], "fn": "round", "places": 1}),
            ("clip", {"cols": [n], "low": 0}),
            ("math", {"col": n, "fn": "times", "n": 2.5}),
            ("bands", {"col": n, "how": "width", "n": 4}),
            ("bands", {"col": n, "how": "count", "n": 3}),
            ("running", {"col": n, "fn": "sum"}),
            ("moving", {"col": n, "fn": "avg", "n": 3}),
            ("rank", {"col": n, "ties": "share"}),
            ("share", {"col": n, "fn": "percent"}),
            ("scale", {"col": n, "how": "range"}),
            ("flag_unusual", {"col": n, "how": "spread", "k": 2}),
            ("number_text", {"cols": [n], "places": 2}),
            ("change", {"col": n, "fn": "amount"}),
            ("top_rows", {"order": [{"col": n, "dir": "desc"}], "n": 3}),
            ("filter", {"where": {"col": n, "op": ">", "value": 0}}),
            ("fill", {"cols": [n], "mode": "avg"}),
            ("set_types", {"columns": {n: "text"}}),
        ]
        if text:
            found.append(("running", {"col": n, "fn": "max", "by": [text["name"]]}))
            found.append(("if_else", {"name": "case_when", "cases": [{"where": {"col": n, "op": ">", "value": 0}, "then": {"col": text["name"]}}], "otherwise": "-"}))
    if len(numbers) > 1:
        found.append(("across", {"cols": [column["name"] for column in numbers[:3]], "fn": "sum"}))
        found.append(("math", {"col": numbers[0]["name"], "fn": "divide", "with": "column", "other": numbers[1]["name"]}))
    if day:
        d = day["name"]
        found += [
            ("date_part", {"cols": [d], "part": "week_start"}),
            ("date_part", {"cols": [d], "part": "weekday"}),
            ("date_diff", {"col": d, "against": "date", "date": "2026-01-01", "unit": "months"}),
            ("date_add", {"col": d, "n": 1, "unit": "months"}),
            ("date_text", {"col": d, "format": "long"}),
            ("sort", {"by": [{"col": d, "dir": "asc"}]}),
        ]
    if moment:
        found.append(("time_zone", {"col": moment["name"], "from": "Europe/Paris", "to": "UTC"}))
    if flag:
        found.append(("filter", {"where": {"col": flag["name"], "op": "=", "value": True}}))
        found.append(("set_types", {"columns": {flag["name"]: "int"}}))
    return found


def _check(case: Any, nid: str, op: str, form: dict) -> str | None:
    """None when the pandas gives the engine's table; else what went wrong."""
    try:
        sid = steps.add_step(case, nid, op, form)
    except UserError:
        return None  # the engine itself refuses this step on this table: nothing to compare
    try:
        if engine.node_status(case, nid)["status"] != "ok":
            return None
        before = snapshot(case, nid)
        entry = codegen.step_code(case, nid, sid, "pandas")
        if entry["how"] != "pandas":
            return f"{op} {form}: no pandas: {entry['error']}"
        try:
            codegen.edit_step(case, nid, sid, entry["code"] + "# run as written\n")
        except UserError as exc:
            return f"{op} {form}: {exc.sentence()}\n{entry['code']}"
        try:
            same(before, snapshot(case, nid), f"{op} {form}\n{entry['code']}")
        except AssertionError as exc:
            return str(exc)[:1500]
        return None
    finally:
        steps.delete_step(case, nid, sid)


SHARE = int(os.environ.get("PANDAS_CODE_SHARE", "3"))  # each dataset runs every SHARE-th form, from its own start: all forms run across the battery; 1 = every form on every dataset (about 11 minutes)


@pytest.mark.parametrize("name", NAMES)
def test_the_pandas_of_each_step_gives_the_engines_table_on_a_dataset(tmp_path, name):
    from fastapi.testclient import TestClient

    from app import cases
    from app.config import settings
    from app.main import app

    settings.DATA_DIR = tmp_path / "data"
    client = TestClient(app, base_url="http://localhost", headers={"X-Auger": "1"})
    cid = client.post("/api/cases", json={"name": f"pandas {name}"}).json()["case"]["id"]
    ds = build(name)
    body = client.post(f"/api/cases/{cid}/files", files=[("files", (file, content)) for file, content in ds.files]).json()
    client.get(f"/api/cases/{cid}/state", params={"wait": 1})
    case = cases.get(cid)
    wrong, tried = [], 0
    for nid in body.get("added") or []:
        columns = engine.columns(case, nid)
        if not columns:
            continue
        for op, form in forms(columns)[NAMES.index(name) % SHARE :: SHARE]:
            tried += 1
            problem = _check(case, nid, op, form)
            if problem:
                wrong.append(problem)
    assert not wrong, f"{len(wrong)} of {tried} steps differ on {name}:\n\n" + "\n\n".join(wrong[:6])
