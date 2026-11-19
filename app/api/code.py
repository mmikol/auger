"""Routes for the code of a table (SPEC 21): every step as Python, edited, tried out, downloaded."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Body, Response

from app import cases, codegen, codegen_sql, codetables, nodes, pyrun
from app.api import state_response
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}/nodes/{nid}")

# `lang` (.build/code-contract.md 1): "pandas" (left out) or "sql"; anything else is a 400 (codegen_sql.lang_of).
# A cell the user wrote keeps its own language whatever `lang` says.


def _lang(body: dict | None, lang: str | None = None) -> str:
    return codegen_sql.lang_of(lang if lang is not None else (body or {}).get("lang") if isinstance(body, dict) else None)


@router.get("/code")
def node_code(case_id: str, nid: str, lang: str | None = None) -> Response:
    """{"id", "name", "lang", "base": entry, "steps": [entry...], "script"}: the start of the table and
    each of its steps as code in that language (`codegen.node_code` says what an entry holds)."""
    return json_response(codegen.node_code(cases.get(case_id), nid, codegen_sql.lang_of(lang)))


@router.get("/steps/{sid}/code")
def step_code(case_id: str, nid: str, sid: str, lang: str | None = None) -> Response:
    return json_response(codegen.step_code(cases.get(case_id), nid, sid, codegen_sql.lang_of(lang)))


@router.put("/steps/{sid}/code")
def edit_code(case_id: str, nid: str, sid: str, body: dict = Body(...)) -> Response:
    """{"code", "lang"}: in pandas the step becomes a python step that holds the code, in SQL an SQL
    step (op "sql") that holds the query (one undo step). The answer is the state, with "code": the
    step's new entry."""
    case = cases.get(case_id)
    lang = _lang(body)
    if lang == "sql":
        codegen_sql.edit_step(case, nid, sid, body.get("code"))
    else:
        codegen.edit_step(case, nid, sid, body.get("code"))
    return state_response(case, step_id=sid, code=codegen.step_code(case, nid, sid, lang))


@router.post("/steps/{sid}/code/reset")
def reset_code(case_id: str, nid: str, sid: str, lang: str | None = None, body: dict | None = Body(None)) -> Response:
    case = cases.get(case_id)
    codegen.reset_step(case, nid, sid)
    return state_response(case, step_id=sid, code=codegen.step_code(case, nid, sid, _lang(body, lang)))


@router.put("/code")
def edit_table_code(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """{"code", "lang"}: in pandas the table becomes (or stays) a python table with that code, in SQL
    an SQL table (kind "sql"); a table made by a form remembers it (`"from": {"kind", "params", ...}`).
    One undo step. The answer is the state, with "code": the table's start as an entry (`codegen.node_code`)."""
    case = cases.get(case_id)
    lang = _lang(body)
    if lang == "sql":
        codegen_sql.edit_table(case, nid, body.get("code"))
    else:
        codetables.edit_table(case, nid, body.get("code"))
    return state_response(case, code=codegen.node_code(case, nid, lang)["base"])


@router.post("/code/reset")
def reset_table_code(case_id: str, nid: str, lang: str | None = None, body: dict | None = Body(None)) -> Response:
    case = cases.get(case_id)
    codetables.reset_table(case, nid)
    return state_response(case, code=codegen.node_code(case, nid, _lang(body, lang))["base"])


@router.post("/code/run")
def run_code(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """Tries code out and saves nothing: on the table as it leaves the step "at" ("start": before
    the first step; left out: as it is now) or, with "step_id", as it stands just before that step.
    "lang": "sql" runs a step's query inside the engine (no worker)."""
    limit = body.get("limit")
    limit = min(max(limit, 1), pyrun.ROWS_MAX) if type(limit) is int else pyrun.ROWS  # AUGER_CODE_RUN_ROWS(_MAX)
    run = codegen_sql.dry_run if _lang(body) == "sql" else pyrun.dry_run
    return json_response(run(cases.get(case_id), nid, body.get("code"), body.get("at") or None, body.get("step_id"), limit))


@router.get("/script.py")
def script(case_id: str, nid: str, at: str | None = None) -> Response:
    """?at=<step id of a Metric view>: the file ends on the metrics of that view (agent metric, SPEC 45.4)."""
    case = cases.get(case_id)
    name = nodes.get_node(case.recipe, nid)["name"]
    if at:
        from app import metrics_code

        metrics_code.check_at(case, nid, at)
    headers = {"Content-Disposition": f"attachment; filename=\"script.py\"; filename*=UTF-8''{quote(name)}.py"}
    return Response(codegen.script(case, nid, at or None), media_type="text/x-python; charset=utf-8", headers=headers)


@router.get("/script.sql")
def script_sql(case_id: str, nid: str, format: str | None = None, at: str | None = None) -> Response:
    """The table as one DuckDB script: a WITH chain from the files of the EDA (app/codegen_sql_script.py).
    When it reads a table DuckDB cannot read offline (a workbook, a Numbers file, Python ...), a .zip of the
    script and the Parquet copies it reads (app/sqlbundle.py, agent sqlclean); ?format=sql: the script alone.
    ?at=<step id of a Metric view>: the last statement is the SELECT of its metrics (agent metric, SPEC 45.4)."""
    from starlette.background import BackgroundTask
    from starlette.responses import FileResponse

    from app import sqlbundle

    case = cases.get(case_id)
    name = nodes.get_node(case.recipe, nid)["name"]
    if at:
        from app import metrics_code

        metrics_code.check_at(case, nid, at)
    made = None if format == "sql" else sqlbundle.zipped(case, nid, at or None)
    if made is not None:
        remove = BackgroundTask(made.path.unlink, missing_ok=True)
        return FileResponse(made.path, media_type=made.media_type, filename=made.filename, background=remove)
    headers = {"Content-Disposition": f"attachment; filename=\"script.sql\"; filename*=UTF-8''{quote(name)}.sql"}
    return Response(codegen_sql.script(case, nid, at or None), media_type="application/sql; charset=utf-8", headers=headers)
