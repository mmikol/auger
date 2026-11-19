"""Routes for saving a table as a file (SPEC 4, 14): GET C/nodes/{nid}/export?format=csv|xlsx&filter=
answers with the download "<table>_<yyyymmdd_hhmm>.<ext>" (app.exports says what the file holds).

Also read from the address: `at` (a step id: the table as it was after that step) and `stamp`
(the browser's own "yyyymmdd_hhmm" for the file name; the server's clock when it is left out). A
POST takes the same names in a JSON body ("filter" as a JSON value), for a filter too long for an
address. What cannot be saved is an ordinary error answer, never half a file.
"""

from __future__ import annotations

from fastapi import APIRouter, Body, Query
from starlette.background import BackgroundTask
from starlette.responses import FileResponse

from app import cases, exports
from app.api import json_arg

router = APIRouter(prefix="/api/cases/{case_id}/nodes/{nid}")


def _download(made: exports.Export) -> FileResponse:
    """The finished file as a download; it is removed once it is sent."""
    remove = BackgroundTask(made.path.unlink, missing_ok=True)
    headers = {"Cache-Control": "no-store"}
    return FileResponse(made.path, media_type=made.media_type, filename=made.filename, headers=headers, background=remove)


@router.get("/export")
def get_export(
    case_id: str,
    nid: str,
    fmt: str = Query("csv", alias="format"),
    where: str | None = Query(None, alias="filter"),
    at: str | None = None,
    stamp: str | None = None,
) -> FileResponse:
    return _download(exports.export(cases.get(case_id), nid, fmt, json_arg(where, "filter"), at, stamp))


@router.post("/export")
def post_export(case_id: str, nid: str, body: dict = Body(...)) -> FileResponse:
    made = exports.export(cases.get(case_id), nid, body.get("format", "csv"), body.get("filter"), body.get("at"), body.get("stamp"))
    return _download(made)
