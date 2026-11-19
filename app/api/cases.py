"""Routes for the list of cases: create, rename, delete, duplicate, export and import."""

from __future__ import annotations

import re

from fastapi import APIRouter, Body, File, Response, UploadFile
from starlette.background import BackgroundTask
from starlette.responses import FileResponse

from app import cases
from app.errors import UserError
from app.sqlutil import json_response

router = APIRouter(prefix="/api")


@router.get("/cases")
def list_cases() -> Response:
    return json_response({"cases": cases.list_cases()})


@router.post("/cases")
def create_case(body: dict | None = Body(None)) -> Response:
    name = (body or {}).get("name")
    return json_response({"case": cases.create("Untitled EDA" if name in (None, "") else name).summary()})


@router.post("/cases/import")
def import_case(file: UploadFile | None = File(None), files: list[UploadFile] | None = File(None)) -> Response:
    upload = file or (files[0] if files else None)
    if upload is None:
        raise UserError("Pick the zip file of an exported EDA.")
    return json_response({"case": cases.import_zip(upload.file).summary()})


@router.patch("/cases/{case_id}")
def rename_case(case_id: str, body: dict = Body(...)) -> Response:
    return json_response({"case": cases.rename(case_id, body.get("name")).summary()})


@router.delete("/cases/{case_id}")
def delete_case(case_id: str) -> Response:
    cases.delete(case_id)
    return json_response({"ok": True})


@router.post("/cases/{case_id}/duplicate")
def duplicate_case(case_id: str) -> Response:
    return json_response({"case": cases.duplicate(case_id).summary()})


@router.get("/cases/{case_id}/export.zip")
def export_case(case_id: str) -> FileResponse:
    name = re.sub(r"[^\w .-]+", "_", cases.get(case_id).name).strip(" .") or "eda"
    path = cases.export_zip(case_id)
    remove = BackgroundTask(path.unlink, missing_ok=True)
    return FileResponse(path, media_type="application/zip", filename=f"{name}.auger.zip", background=remove)
