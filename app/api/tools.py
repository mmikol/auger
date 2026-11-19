"""Routes for what is beyond single steps (SPEC 19): the checks a user sets on a table, the named
values of a case, saved formulas and the list of functions, copying steps and saved steps.

Every change is one undo step and answers the state, like a step; X-Rev is checked by app.main.
The reads take their lane from X-Lane."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Response

from app import cases, copies, functions, user_checks, values
from app.api import request_lane, state_response
from app.sqlutil import json_response

router = APIRouter(prefix="/api")
C = "/cases/{case_id}"


# ---------------------------------------------------------------- functions for the formula box


@router.get("/functions")
def get_functions() -> Response:
    """{"groups", "functions": [{"name", "words", "insert", "example", "result", "group"}]} (app/functions.py)."""
    return json_response({"groups": list(functions.GROUPS), "functions": functions.listing()})


@router.get(C + "/functions")
def get_case_functions(case_id: str) -> Response:
    """The same list, followed by the saved formulas of the case (group "Saved", with "args", "expr", "note")."""
    return json_response({"groups": list(functions.GROUPS), "functions": functions.listing(cases.get(case_id).recipe)})


@router.put(C + "/functions/{name}")
def put_function(case_id: str, name: str, body: dict = Body(...)) -> Response:
    """{"args": [names], "expr", "note"}: save a formula under a name, or change it."""
    case = cases.get(case_id)
    return state_response(case, name=functions.set_function(case, name, body.get("args"), body.get("expr"), body.get("note")))


@router.delete(C + "/functions/{name}")
def delete_function(case_id: str, name: str) -> Response:
    case = cases.get(case_id)
    functions.delete_function(case, name)
    return state_response(case)


# ---------------------------------------------------------------- named values


@router.get(C + "/values")
def get_values(case_id: str) -> Response:
    """{"values": [{"name", "kind", "value", "used": [{"node", "table", "step"}]}]}."""
    return json_response({"values": values.listing(cases.get(case_id).recipe)})


@router.put(C + "/values/{name}")
def put_value(case_id: str, name: str, body: dict = Body(...)) -> Response:
    """{"kind", "value", "name"?}: add a value or change it; "name" renames it."""
    case = cases.get(case_id)
    return state_response(case, name=values.set_value(case, name, body.get("kind"), body.get("value"), body.get("name")))


@router.delete(C + "/values/{name}")
def delete_value(case_id: str, name: str) -> Response:
    case = cases.get(case_id)
    values.delete_value(case, name)
    return state_response(case)


# ---------------------------------------------------------------- checks set by the user


@router.get(C + "/nodes/{nid}/user-checks")
def get_user_checks(case_id: str, nid: str, at: str | None = None, lane: str | None = Depends(request_lane)) -> Response:
    """Every check of the table, read now: user_checks.results. `at`: as the table leaves that step."""
    return json_response(user_checks.results(cases.get(case_id), nid, lane, at))


@router.post(C + "/nodes/{nid}/user-checks")
def add_user_check(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """{"kind", ...its settings}: add a check."""
    case = cases.get(case_id)
    return state_response(case, check_id=user_checks.add_check(case, nid, body))


@router.patch(C + "/nodes/{nid}/user-checks/{check_id}")
def update_user_check(case_id: str, nid: str, check_id: str, body: dict = Body(...)) -> Response:
    case = cases.get(case_id)
    user_checks.update_check(case, nid, check_id, body)
    return state_response(case)


@router.delete(C + "/nodes/{nid}/user-checks/{check_id}")
def delete_user_check(case_id: str, nid: str, check_id: str) -> Response:
    case = cases.get(case_id)
    user_checks.delete_check(case, nid, check_id)
    return state_response(case)


# ---------------------------------------------------------------- copying steps, saved steps


@router.post(C + "/nodes/{nid}/steps/copy")
def copy_steps(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """{"from": table id, "steps": [step ids], "at": position, "dry": bool} -> the state plus "copied", "step_ids", "report"."""
    case = cases.get(case_id)
    return state_response(case, **copies.copy_steps(case, nid, body.get("from"), body.get("steps"), body.get("at"), body.get("dry")))


@router.post(C + "/nodes/{nid}/steps/apply")
def apply_steps(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """{"name": saved steps, "map": {their column: column here}, "at", "dry"} -> as steps/copy."""
    case = cases.get(case_id)
    return state_response(case, **copies.apply_saved(case, nid, body.get("name"), body.get("map"), body.get("at"), body.get("dry")))


@router.get(C + "/saved-steps")
def get_saved_steps(case_id: str) -> Response:
    """{"saved": [{"name", "table", "columns", "steps": [{"op", "sentence"}]}]}."""
    return json_response({"saved": copies.saved(cases.get(case_id).recipe)})


@router.post(C + "/saved-steps")
def save_steps(case_id: str, body: dict = Body(...)) -> Response:
    """{"name", "node": table id, "steps": [step ids]}: keep those steps under the name."""
    case = cases.get(case_id)
    return state_response(case, name=copies.save_steps(case, body.get("name"), body.get("node"), body.get("steps")))


@router.delete(C + "/saved-steps/{name}")
def delete_saved_steps(case_id: str, name: str) -> Response:
    case = cases.get(case_id)
    copies.delete_saved(case, name)
    return state_response(case)
