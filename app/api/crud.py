"""Routes for several things at once, the copies that were missing and the trash of EDAs (agent crud,
SPEC 38). Inside an EDA every call is ONE undo step and answers the state, like a single change;
X-Rev is checked by app.main. The list of EDAs and the trash answer plain JSON."""

from __future__ import annotations

from fastapi import APIRouter, Body, Response

from app import cases, crud, trash
from app.api import state_response
from app.config import limits
from app.sqlutil import json_response

router = APIRouter(prefix="/api")
C = "/cases/{case_id}"


# ---------------------------------------------------------------- EDAs and the trash


@router.post("/cases/delete")
def delete_cases(body: dict = Body(...)) -> Response:
    """{"ids"}: move the EDAs to the trash -> {"deleted": [{"id", "name", "deleted"}]}."""
    return json_response({"deleted": trash.delete(body.get("ids"))})


@router.post("/cases/duplicate")
def duplicate_cases(body: dict = Body(...)) -> Response:
    """{"ids"}: a full copy of each, "<name> copy" -> {"cases": [{"id", "name", "updated"}]}."""
    return json_response({"cases": [case.summary() for case in trash.duplicate(body.get("ids"))]})


@router.get("/trash")
def list_trash() -> Response:
    """{"cases": [{"id", "name", "updated", "tables", "rows", "deleted", "until"}], "days"}: what Deleted lists."""
    return json_response({"cases": trash.listing(), "days": limits.TRASH_DAYS})


@router.post("/trash/restore")
def restore_cases(body: dict = Body(...)) -> Response:
    """{"ids"}: back in the list under the same ids -> {"cases": [{"id", "name", "updated"}]}."""
    return json_response({"cases": [case.summary() for case in trash.restore(body.get("ids"))]})


@router.post("/trash/delete")
def delete_forever(body: dict = Body(...)) -> Response:
    """{"ids"}: removed for good -> {"deleted": n}."""
    return json_response({"deleted": trash.delete_forever(body.get("ids"))})


# ---------------------------------------------------------------- tables


@router.post(C + "/nodes/delete")
def delete_nodes(case_id: str, body: dict = Body(...)) -> Response:
    """{"ids", "cascade"?}: the state plus "removed"; 409 has_dependents (with "dependents") without cascade."""
    case = cases.get(case_id)
    return state_response(case, removed=crud.delete_nodes(case, body.get("ids"), bool(body.get("cascade"))))


@router.post(C + "/nodes/duplicate")
def duplicate_nodes(case_id: str, body: dict = Body(...)) -> Response:
    """{"ids"}: the state plus "ids" (the copies, in the order given)."""
    case = cases.get(case_id)
    return state_response(case, ids=crud.duplicate_nodes(case, body.get("ids")))


# ---------------------------------------------------------------- steps


@router.post(C + "/nodes/{nid}/steps/delete")
def delete_steps(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """{"steps": [step ids]}: the state."""
    case = cases.get(case_id)
    crud.delete_steps(case, nid, body.get("steps"))
    return state_response(case)


@router.post(C + "/nodes/{nid}/steps/duplicate")
def duplicate_steps(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """{"steps": [step ids]}: the state plus "copied", "step_ids", "report" (as steps/copy)."""
    case = cases.get(case_id)
    return state_response(case, **crud.duplicate_steps(case, nid, body.get("steps")))


# ---------------------------------------------------------------- named values, saved formulas, saved steps, checks


@router.post(C + "/values/delete")
def delete_values(case_id: str, body: dict = Body(...)) -> Response:
    """{"names"}: the state."""
    case = cases.get(case_id)
    crud.delete_values(case, body.get("names"))
    return state_response(case)


@router.post(C + "/values/duplicate")
def duplicate_values(case_id: str, body: dict = Body(...)) -> Response:
    """{"names"}: the state plus "names" (the copies, in the order given)."""
    case = cases.get(case_id)
    return state_response(case, names=crud.duplicate_values(case, body.get("names")))


@router.post(C + "/values/{name}/duplicate")
def duplicate_value(case_id: str, name: str) -> Response:
    """The state plus "name", the copy's."""
    case = cases.get(case_id)
    return state_response(case, name=crud.duplicate_values(case, [name])[0])


@router.post(C + "/functions/delete")
def delete_functions(case_id: str, body: dict = Body(...)) -> Response:
    """{"names"}: the state."""
    case = cases.get(case_id)
    crud.delete_functions(case, body.get("names"))
    return state_response(case)


@router.post(C + "/functions/duplicate")
def duplicate_functions(case_id: str, body: dict = Body(...)) -> Response:
    """{"names"}: the state plus "names" (the copies, in the order given)."""
    case = cases.get(case_id)
    return state_response(case, names=crud.duplicate_functions(case, body.get("names")))


@router.post(C + "/functions/{name}/duplicate")
def duplicate_function(case_id: str, name: str) -> Response:
    """The state plus "name", the copy's."""
    case = cases.get(case_id)
    return state_response(case, name=crud.duplicate_functions(case, [name])[0])


@router.patch(C + "/functions/{name}")
def rename_function(case_id: str, name: str, body: dict = Body(...)) -> Response:
    """{"name"}: every call moves to the new name."""
    case = cases.get(case_id)
    return state_response(case, name=crud.rename_function(case, name, body.get("name")))


@router.post(C + "/saved-steps/delete")
def delete_saved(case_id: str, body: dict = Body(...)) -> Response:
    """{"names"}: the state."""
    case = cases.get(case_id)
    crud.delete_saved(case, body.get("names"))
    return state_response(case)


@router.post(C + "/saved-steps/duplicate")
def duplicate_saved_many(case_id: str, body: dict = Body(...)) -> Response:
    """{"names"}: the state plus "names" (the copies, in the order given)."""
    case = cases.get(case_id)
    return state_response(case, names=crud.duplicate_saved(case, body.get("names")))


@router.post(C + "/saved-steps/{name}/duplicate")
def duplicate_saved(case_id: str, name: str) -> Response:
    """The state plus "name", the copy's."""
    case = cases.get(case_id)
    return state_response(case, name=crud.duplicate_saved(case, [name])[0])


@router.patch(C + "/saved-steps/{name}")
def rename_saved(case_id: str, name: str, body: dict = Body(...)) -> Response:
    """{"name"}."""
    case = cases.get(case_id)
    return state_response(case, name=crud.rename_saved(case, name, body.get("name")))


@router.post(C + "/nodes/{nid}/user-checks/delete")
def delete_checks(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """{"ids"}: the state."""
    case = cases.get(case_id)
    crud.delete_checks(case, nid, body.get("ids"))
    return state_response(case)


@router.post(C + "/nodes/{nid}/user-checks/duplicate")
def duplicate_checks(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """{"ids"}: the state plus "ids" (the copies, in the order given)."""
    case = cases.get(case_id)
    return state_response(case, ids=crud.duplicate_checks(case, nid, body.get("ids")))


@router.post(C + "/nodes/{nid}/user-checks/{check_id}/duplicate")
def duplicate_check(case_id: str, nid: str, check_id: str) -> Response:
    """The state plus "check_id", the copy's."""
    case = cases.get(case_id)
    return state_response(case, check_id=crud.duplicate_checks(case, nid, [check_id])[0])
