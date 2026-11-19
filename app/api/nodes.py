"""Routes for the tables (nodes) of a case."""

from __future__ import annotations

from fastapi import APIRouter, Body, Response

from app import cases, engine, nodes
from app.api import state_response
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}/nodes")


@router.post("")
def add_node(case_id: str, body: dict = Body(...)) -> Response:
    case = cases.get(case_id)
    nid = nodes.add_node(case, body.get("kind"), body.get("inputs"), body.get("params"), body.get("name"))
    return state_response(case, id=nid)


@router.patch("/{nid}")
def update_node(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    case = cases.get(case_id)
    nodes.update_node(case, nid, body)
    return state_response(case)


@router.delete("/{nid}")
def delete_node(case_id: str, nid: str, cascade: int = 0) -> Response:
    case = cases.get(case_id)
    return state_response(case, removed=nodes.delete_node(case, nid, bool(cascade)))


@router.get("/{nid}/columns")
def columns_at(case_id: str, nid: str, at: str | None = None) -> Response:
    """The columns of a table at a position: after the step `at`, before the first step for
    at=start, as it is now without `at`. {"columns", "rows", "stopped_at"}: at a step that fails,
    or one after it, the columns are those just before the failing step, whose id is "stopped_at"."""
    return json_response(engine.at_step(cases.get(case_id), nid, at or None))


@router.post("/{nid}/duplicate")
def duplicate_node(case_id: str, nid: str) -> Response:
    case = cases.get(case_id)
    return state_response(case, id=nodes.duplicate_node(case, nid))
