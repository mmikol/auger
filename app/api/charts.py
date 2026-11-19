"""Routes of charts and pins: the data a chart draws, pinning a chart to the deck, and what has
become of the pins since."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Response

from app import cases, charts
from app.api import request_lane
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}")


@router.post("/charts/data")
def post_data(case_id: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    """{"spec", "at"?}: with "at", a step id of the spec's table, the rows as they leave that step."""
    return json_response(charts.chart_data(cases.get(case_id), body.get("spec"), lane, body.get("at")))


@router.get("/charts/status")
def get_status(case_id: str, lane: str | None = Depends(request_lane)) -> Response:
    return json_response(charts.status(cases.get(case_id), lane))


@router.post("/charts/{chart_id}/refresh")
def post_refresh(case_id: str, chart_id: str) -> Response:
    return json_response(charts.refresh(cases.get(case_id), chart_id))


@router.delete("/charts/{chart_id}")
def delete_chart(case_id: str, chart_id: str) -> Response:
    return json_response(charts.delete(cases.get(case_id), chart_id))


@router.post("/pin")
def post_pin(case_id: str, body: dict = Body(...)) -> Response:
    return json_response(charts.pin(cases.get(case_id), body))
