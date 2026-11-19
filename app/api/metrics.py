"""The route of the Metric view (SPEC 45, agent metric): the values of its metrics over the rows as they leave a step.
Nothing is saved; the read takes its lane from X-Lane."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Response

from app import cases, metrics
from app.api import request_lane
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}/nodes/{nid}")


@router.post("/metric")
def post_metric(case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    """{"spec": {"metrics": [...]}, "at"} -> {"rows", "metrics": [{"id", "name", "value", "type", "family", "col",
    "error"}]} (metrics.compute): one query; a metric that cannot be worked out has its error, the others their values."""
    return json_response(metrics.compute(cases.get(case_id), nid, body.get("spec"), body.get("at") or None, lane))
