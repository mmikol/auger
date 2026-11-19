"""The route for the catalog of steps and kinds of table (SPEC 13)."""

from __future__ import annotations

from fastapi import APIRouter, Response

from app import catalog
from app.sqlutil import json_response

router = APIRouter(prefix="/api")


@router.get("/catalog")
def get_catalog() -> Response:
    return json_response(catalog.catalog())
