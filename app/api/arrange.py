"""Routes for where the nodes of a table stand and for the names of its steps (agent drag; SPEC 39)."""

from __future__ import annotations

from fastapi import APIRouter, Body, Response

from app import arrange, cases
from app.api import state_response
from app.errors import UserError

router = APIRouter(prefix="/api/cases/{case_id}/nodes/{nid}")


@router.put("/positions")
def set_positions(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """{"view": "flow" | "map", "positions": {node id: {"x", "y"}}, "moved"?: [node ids]}: the places of that view, whole
    (an empty object: the automatic layout). One undo step; nothing is built."""
    case = cases.get(case_id)
    unknown = sorted(str(key) for key in body if key not in ("view", "positions", "moved"))
    if unknown:
        raise UserError(f'Places take "view", "positions" and "moved"; "{unknown[0]}" is not one of them.')
    arrange.set_positions(case, nid, body.get("view"), body.get("positions"), body.get("moved"))
    return state_response(case)


@router.put("/steps/{sid}/name")
def rename_step(case_id: str, nid: str, sid: str, body: dict = Body(...)) -> Response:
    """{"name": text | null}: the step's own name; "" or null goes back to the formal name. One undo step."""
    case = cases.get(case_id)
    arrange.rename_step(case, nid, sid, body.get("name"))
    return state_response(case)
