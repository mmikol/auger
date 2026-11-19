"""Routes for the Issues of a table (SPEC 6, 14): the checks, leaving one as it is or bringing it
back, and the counts behind the badges on the canvas.

A check id holds column names, so it can hold any character, a slash included: it is the whole
of the address between "checks/" and the last "/dismiss" or "/restore"."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from app import cases, rows
from app.api import request_lane
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}")


@router.get("/checks/summary")
def summary(case_id: str) -> Response:
    return json_response(rows.checks_summary(cases.get(case_id)))


@router.get("/nodes/{nid}/checks")
def get_checks(case_id: str, nid: str, lane: str | None = Depends(request_lane)) -> Response:
    return json_response(rows.table_checks(cases.get(case_id), nid, lane))


@router.post("/nodes/{nid}/checks/{check_id:path}/dismiss")
def dismiss(case_id: str, nid: str, check_id: str) -> Response:
    return json_response(rows.set_dismissed(cases.get(case_id), nid, check_id, True))


@router.post("/nodes/{nid}/checks/{check_id:path}/restore")
def restore(case_id: str, nid: str, check_id: str) -> Response:
    return json_response(rows.set_dismissed(cases.get(case_id), nid, check_id, False))
