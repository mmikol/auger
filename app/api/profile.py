"""Route for the profile of a table (SPEC 5, 14): what each column holds, what one row is, and how
wide the grid should draw each column. A POST takes the same names in a JSON body, for a filter
too long for an address. And the route for round split points of a number column (profile.bins),
which a summary uses to group a number in ranges."""

from __future__ import annotations

import duckdb
from fastapi import APIRouter, Body, Depends, Query, Response

from app import cases, engine, nodes, profile, rows
from app.api import json_arg, request_lane
from app.api.rows import asked
from app.errors import UserError
from app.sqlutil import db_error, find_column, json_response, missing_column, time_limit

router = APIRouter(prefix="/api/cases/{case_id}/nodes/{nid}")


@router.get("/profile")
def get_profile(
    case_id: str,
    nid: str,
    where: str | None = Query(None, alias="filter"),
    q: str | None = None,
    at: str | None = None,
    lane: str | None = Depends(request_lane),
) -> Response:
    return json_response(rows.table_profile(cases.get(case_id), nid, json_arg(where, "filter"), q, at, lane))


@router.post("/profile")
def post_profile(case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    settings = asked(body, "filter", "q", "at")
    return json_response(rows.table_profile(cases.get(case_id), nid, **settings, lane=lane))


@router.get("/bins")
def get_bins(
    case_id: str,
    nid: str,
    col: str | None = None,
    n: str | None = None,
    at: str | None = None,
    lane: str | None = Depends(request_lane),
) -> Response:
    """Round split points that cut a number column into about `n` ranges with the same number of
    rows each (5 when `n` is left out; see profile.bins): {"col", "edges": [...]}, ready to be the
    "bins" of a Dim. The edges are empty when the column holds no value, or one value only."""
    case = cases.get(case_id)
    ranges = 5 if n is None or not n.strip() else int(n) if n.strip().isdigit() else 0
    if not 2 <= ranges <= profile.BINS_MAX:
        raise UserError(f"The number of ranges must be a whole number from 2 to {profile.BINS_MAX} (AUGER_PROFILE_BINS_MAX).")
    with case.db(lane) as cur:
        table, name = engine.ensure_at(case, nid, at or None), nodes.get_node(case.recipe, nid)["name"]
        column = find_column(engine.columns_at(case, nid, at or None), col)
        if column is None:
            raise missing_column(col, name) if col else UserError("Pick a column.")
        if column["family"] not in ("int", "decimal"):
            raise UserError(f'"{column["name"]}" is not a number, so it cannot be cut into ranges.')
        try:
            with time_limit(cur):
                edges = profile.bins(cur, table, column["name"], ranges)
        except duckdb.Error as exc:
            raise db_error(exc) from None
    return json_response({"col": column["name"], "edges": edges})
