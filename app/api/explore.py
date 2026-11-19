"""Routes of the Explore view: one request returns the number, its trend, every card and what
stands out; a second one sizes what closing a gap would be worth."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Response

from app import cases, explore, explore_size
from app.api import request_lane
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}")


@router.post("/explore")
def post_explore(case_id: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    return json_response(explore.explore(cases.get(case_id), body, lane))


@router.post("/explore/size")
def post_size(case_id: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    return json_response(explore_size.size(cases.get(case_id), body, lane))
