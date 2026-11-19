"""Routes for the reshape operations: what can be pulled out of a column of JSON cells, read from
the rows as they leave a step. Nothing is saved; the read takes its lane from X-Lane."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, Response

from app import cases, ops_reshape, rows
from app.api import request_lane
from app.case import Case
from app.config import cut_note
from app.sqlutil import ORD, blank_sql, json_response, qi

router = APIRouter(prefix="/api/cases/{case_id}/nodes/{nid}")


def json_keys(case: Case, nid: str, col: Any, at: str | None = None, lane: str | None = None) -> dict:
    """The keys found in the first ops_reshape.KEYS_ROWS filled cells of a column, each a path the
    step `json_fields` takes: {"col", "rows": cells read, "keys": [{"path", "kind", "rows", "items"?}],
    "note": "First 1,000 of 5,230 cells (AUGER_JSON_SAMPLE_CELLS)" when not every cell was read, or
    "First 500 keys (AUGER_JSON_KEYS)" when more keys were found than are listed; else None}."""
    with rows._open(case, nid, lane, at) as (cur, view):
        column = view.col(col)
        ref = qi(column["name"])
        text = ref if column["family"] == "text" else f"CAST(to_json({ref}) AS VARCHAR)"
        filled = f"NOT {blank_sql(ref, 'text')}" if column["family"] == "text" else f"{ref} IS NOT NULL"
        found = cur.execute(f"SELECT {text} FROM {view.table} WHERE {filled} ORDER BY {ORD} LIMIT {ops_reshape.KEYS_ROWS}").fetchall()
        total = cur.execute(f"SELECT count(*) FROM {view.table} WHERE {filled}").fetchone()[0] if len(found) >= ops_reshape.KEYS_ROWS else len(found)
    keys = ops_reshape.keys_of([row[0] for row in found])
    note = cut_note("JSON_SAMPLE_CELLS", len(found), total)
    if note is None and len(keys) >= ops_reshape.KEYS_MAX:
        note = f"First {ops_reshape.KEYS_MAX:,} keys (AUGER_JSON_KEYS)"
    return {"col": column["name"], "rows": len(found), "keys": keys, "note": note}


@router.post("/json_keys")
def post_json_keys(case_id: str, nid: str, body: dict = Body(...), lane: str | None = Depends(request_lane)) -> Response:
    """{"col", "at"} -> the values inside the JSON cells of a column, as paths for the step json_fields."""
    return json_response(json_keys(cases.get(case_id), nid, body.get("col"), body.get("at"), lane))
