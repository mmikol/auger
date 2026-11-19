"""Routes for the boards that show a table where it stands (the step "view"): what a pivot, the
stats and a histogram hold for the rows as they leave a step. Nothing is saved; every read takes
its lane from X-Lane. A chart board reads `POST C/charts/data` with "at", a table board the rows
(`GET C/nodes/{nid}/rows?at=`)."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Response

from app import cases, charts, rows
from app.api import request_lane
from app.api.rows import asked
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}/nodes/{nid}")


@router.post("/pivot")
def post_pivot(case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    """{"spec": {"rows", "across", "values", "show", "total_row", "total_col"}, "at", "limit"} -> rows.pivot_at."""
    return json_response(rows.pivot_at(cases.get(case_id), nid, **asked(body, "spec", "at", "limit"), lane=lane))


@router.post("/stats")
def post_stats(case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    """{"columns": [names] | null, "at"} -> rows.stats_at."""
    return json_response(rows.stats_at(cases.get(case_id), nid, **asked(body, "columns", "at"), lane=lane))


@router.post("/histogram")
def post_histogram(case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    """{"col", "at", "bins", "top", "grain", "how"} -> charts.histogram."""
    settings = asked(body, "col", "at", "bins", "top", "grain", "how")
    return json_response(charts.histogram(cases.get(case_id), nid, **settings, lane=lane))
