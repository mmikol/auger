"""Routes for getting files in: dropped files, pasted cells, the raw rows of a sheet and the
import settings of a table read from a file."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, File, Response, UploadFile

from app import cases, ingest
from app.api import request_lane, state_response
from app.errors import UserError
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}")


def _whole(text: str | None, what: str, default: int | None) -> int | None:
    """A whole number from the address (?sheet=1); `default` when it is left out or empty."""
    if text is None or not text.strip():
        return default
    if not text.strip().isascii() or not text.strip().isdigit():
        raise UserError(f"The {what} in the address must be a whole number.")
    return int(text)


def _name(upload: UploadFile) -> str:
    """The name of an uploaded file as it is on the user's disk: a browser writes a double quote
    and a line break in a file name as %22, %0A and %0D when it sends the file."""
    return (upload.filename or "").replace("%22", '"').replace("%0A", "\n").replace("%0D", "\r")


@router.post("/files")
def add_files(case_id: str, files: list[UploadFile] | None = File(None)) -> Response:
    """One drop of one or more files (multipart field "files"): the state plus "added", "notes" and "failed"."""
    case = cases.get(case_id)
    return state_response(case, **ingest.add_files(case, [(_name(upload), upload.file) for upload in files or []]))


@router.post("/paste")
def add_paste(case_id: str, body: dict = Body(...)) -> Response:
    """Cells copied in a spreadsheet as a new table: the state plus "added", "notes" and "failed"."""
    case = cases.get(case_id)
    return state_response(case, **ingest.add_paste(case, body.get("text"), body.get("name")))


@router.get("/files/{fid}/raw")
def raw_rows(
    case_id: str,
    fid: str,
    sheet: str | None = None,
    limit: str | None = None,
    tail: str | None = None,
    encoding: str | None = None,
    lane: str | None = Depends(request_lane),
) -> Response:
    """The first (and last) raw rows of a sheet with the reader's guess, for the import settings dialog; a text file
    read in `encoding` (?encoding=Windows-1250, one of the answer's "encodings") when it is given."""
    numbers = _whole(sheet, "sheet", None), _whole(limit, "limit", 60), _whole(tail, "tail", 20)
    return json_response(ingest.raw_preview(cases.get(case_id), fid, *numbers, lane=lane, encoding=encoding or None))


@router.post("/nodes/{nid}/layout")
def set_layout(case_id: str, nid: str, body: dict = Body(...)) -> Response:
    """Another sheet, header row, first row, last row or encoding for a table read from a file: the state plus "notes"."""
    case = cases.get(case_id)
    return state_response(case, **ingest.set_layout(case, nid, body))
