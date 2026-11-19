"""Routes for the steps of a table: add, change, remove, reorder, preview, hand edits and effects."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Response

from app import cases, engine, nodes, steps
from app.api import request_lane, state_response
from app.errors import UserError
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}/nodes/{nid}")


@router.post("/steps")
def add_step(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    case = cases.get(case_id)
    unknown = sorted(str(key) for key in body if key not in ("op", "params", "at"))
    if unknown:  # "position" for "at" would add the step at the end without a word (defects-audit 8)
        raise UserError(f'A new step takes "op", "params" and "at"; "{unknown[0]}" is not one of them.')
    sid = steps.add_step(case, nid, body.get("op"), body.get("params") or {}, body.get("at"))
    return state_response(case, step_id=sid)


@router.post("/steps/reorder")
def reorder_steps(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    case = cases.get(case_id)
    steps.reorder_steps(case, nid, body.get("order"))
    return state_response(case)


@router.post("/steps/preview")
def preview_step(case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    """Nothing is saved. The answer is `engine.preview`'s: the rows before and after, the columns, the
    first rows, "changed" (how many rows would read differently) and "examples" (up to 5 cells,
    before -> after). Sent with X-Lane (the form uses "preview"), a newer preview stops this one.
    With "step_id" it previews a change to that step where it stands, measured against the table
    just before it ("op" may be left out: it is the step's own)."""
    case, step_id = cases.get(case_id), body.get("step_id")
    op = body.get("op")
    if step_id is not None and op is None:
        op = steps.get_step(nodes.get_node(case.recipe, nid), step_id)["op"]
    return json_response(engine.preview(case, nid, op, body.get("params") or {}, lane, step_id))


@router.get("/steps/effects")
def step_effects(case_id: str, nid: str, lane: str | None = Depends(request_lane)) -> Response:
    return json_response({"effects": engine.effects(cases.get(case_id), nid, lane)})


@router.patch("/steps/{sid}")
def update_step(case_id: str, nid: str, sid: str, body: dict = Body(...)) -> Response:
    case = cases.get(case_id)
    steps.update_step(case, nid, sid, body.get("params"), body.get("enabled"))
    return state_response(case)


@router.delete("/steps/{sid}")
def delete_step(case_id: str, nid: str, sid: str) -> Response:
    case = cases.get(case_id)
    steps.delete_step(case, nid, sid)
    return state_response(case)


@router.post("/edits")
def edit_cells(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    case = cases.get(case_id)
    return state_response(case, **steps.apply_edits(case, nid, body.get("edits")))


@router.post("/delete-rows")
def delete_rows(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    case = cases.get(case_id)
    return state_response(case, step_id=steps.remove_rows(case, nid, body.get("rids")))
