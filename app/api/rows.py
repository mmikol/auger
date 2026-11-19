"""Routes for reading a table: a page of rows, the values of a column, the footer numbers, the rows
like an edited one, and finding a typed value anywhere in the case (SPEC 4, 13, 14).

Every read takes its lane from X-Lane, so a newer request on the lane stops the older one. The
reads that take a filter also answer a POST with the same names in a JSON body ("sort" and
"filter" as JSON values, not text): a filter that lists thousands of rows - the "Show rows" of a
check - does not fit in an address.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Response

from app import cases, rows
from app.api import json_arg, request_lane
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}")


def asked(body: dict, *names: str) -> dict[str, Any]:
    """The named settings of a request body, for the function that reads them."""
    return {name: body.get(name) for name in names}


@router.get("/nodes/{nid}/rows")
def get_rows(
    case_id: str,
    nid: str,
    offset: int = 0,
    limit: int = rows.PAGE_ROWS,
    sort: str | None = None,
    where: str | None = Query(None, alias="filter"),
    q: str | None = None,
    at: str | None = None,
    lane: str | None = Depends(request_lane),
) -> Response:
    found = rows.page(
        cases.get(case_id), nid, offset, limit, json_arg(sort, "sort order"), json_arg(where, "filter"), q, at, lane
    )
    return json_response(found)


@router.post("/nodes/{nid}/rows")
def post_rows(case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    settings = asked(body, "offset", "limit", "sort", "filter", "q", "at")
    return json_response(rows.page(cases.get(case_id), nid, **settings, lane=lane))


@router.get("/nodes/{nid}/values")
def get_values(
    case_id: str,
    nid: str,
    col: str | None = None,
    where: str | None = Query(None, alias="filter"),
    q: str | None = None,
    limit: int = rows.PAGE_ROWS,
    at: str | None = None,
    lane: str | None = Depends(request_lane),
) -> Response:
    return json_response(rows.values(cases.get(case_id), nid, col, json_arg(where, "filter"), q, limit, at, lane))


@router.post("/nodes/{nid}/values")
def post_values(case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    settings = asked(body, "col", "filter", "q", "limit", "at")
    return json_response(rows.values(cases.get(case_id), nid, **settings, lane=lane))


@router.get("/nodes/{nid}/aggregates")
def get_aggregates(
    case_id: str,
    nid: str,
    col: str | None = None,
    where: str | None = Query(None, alias="filter"),
    q: str | None = None,
    at: str | None = None,
    lane: str | None = Depends(request_lane),
) -> Response:
    return json_response(rows.aggregates(cases.get(case_id), nid, col, json_arg(where, "filter"), q, at, lane))


@router.post("/nodes/{nid}/aggregates")
def post_aggregates(
    case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)
) -> Response:
    settings = asked(body, "col", "filter", "q", "at")
    return json_response(rows.aggregates(cases.get(case_id), nid, **settings, lane=lane))


@router.get("/nodes/{nid}/similar")
def get_similar(
    case_id: str,
    nid: str,
    col: str | None = None,
    value: str | None = None,
    rid: str | None = None,
    at: str | None = None,
    lane: str | None = Depends(request_lane),
) -> Response:
    return json_response(rows.similar(cases.get(case_id), nid, col, value, rid, at, lane))


@router.get("/search")
def search(
    case_id: str, q: str | None = None, limit: int = rows.SEARCH_HITS, lane: str | None = Depends(request_lane)
) -> Response:
    return json_response(rows.search(cases.get(case_id), q, limit, lane))
