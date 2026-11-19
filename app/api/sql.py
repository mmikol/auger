"""Route of the SQL console (SPEC 4): POST C/sql {"sql", "limit"?} -> {"columns", "rows", "total", "ms"}.

The query is one SELECT over the tables of the case, named as the user sees them. It is read the
way a SQL table is built (`app.api.joins.trial` with kind "sql": every table the query names
stands for that table as it is right now, built first if needed; any other name, a schema in
front of a name and every table function that reads something else are refused), so the answer
is what "Save as table" would store:

    columns   [{"name", "type", "family"}], named as the saved table would name them
    rows      the first `limit` rows (200 unless given, 1,000 at most), each [rid, value, ...]
              like a page of rows; the rid of a query row is its row number as text
    total     how many rows the query gives in all
    ms        how long the answer took

A query that runs longer than QUERY_LIMIT_S is stopped ("That took too long. Narrow it down with a
filter first."); every other failure says in plain words what is wrong with the query. Sent with
X-Lane, a newer query on the lane stops this one.
"""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Body, Depends, Response

from app import cases
from app.api import request_lane
from app.api.joins import reading, rows_and_total, trial
from app.case import Case
from app.config import limits
from app.errors import UserError
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}")

ROWS = limits.SQL_ROWS  # rows returned when the request does not say (AUGER_SQL_ROWS)
ROWS_MAX = limits.SQL_ROWS_MAX  # AUGER_SQL_ROWS_MAX
QUERY_LIMIT_S = limits.READ_SECONDS  # a query may run this long before it is stopped (AUGER_READ_SECONDS)


def _limit(value: Any) -> int:
    if value is None:
        return ROWS
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise UserError("The limit must be a whole number, 0 or higher.")
    return min(value, ROWS_MAX)


def run(case: Case, sql: Any, limit: Any = None, lane: str | None = None) -> dict:
    """Run one SELECT over the tables of the case (see the module docstring)."""
    started, wanted = time.monotonic(), _limit(limit)
    with case.db(lane) as cur:
        table = trial(case, cur, "sql", [], {"sql": sql}, "the SQL cannot read it")
        with reading(cur, "The SQL", QUERY_LIMIT_S):
            rows, total = rows_and_total(cur, table, wanted)
    return {"columns": table.columns, "rows": rows, "total": total, "ms": round(1000 * (time.monotonic() - started))}


@router.post("/sql")
def post_sql(case_id: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    return json_response(run(cases.get(case_id), body.get("sql"), body.get("limit"), lane))
