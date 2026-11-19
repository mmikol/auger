"""Route for Branch (agent page, SPEC 47): deleting steps together with the tables read at them, ONE undo step. A branch
itself is made with POST C/nodes {"kind": "branch", "inputs": [{"table", "at"}]}; deleting steps alone (DELETE
.../steps/{sid}, POST .../steps/delete) hangs the tables read at them on the nearest step above."""

from __future__ import annotations

from fastapi import APIRouter, Body, Response

from app import branches, cases
from app.api import state_response

router = APIRouter(prefix="/api/cases/{case_id}")


@router.post("/nodes/{nid}/steps/delete-with-tables")
def delete_steps_with_tables(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """{"steps": [step ids]}: the steps, the tables read at them and the tables built from those -> the state plus
    "removed" (the table ids)."""
    case = cases.get(case_id)
    return state_response(case, removed=branches.delete_steps_with_tables(case, nid, body.get("steps")))
