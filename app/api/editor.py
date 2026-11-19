"""The route of the code editors (SPEC 50): the words they complete, colour and explain."""

from __future__ import annotations

from fastapi import APIRouter, Response

from app import editor_words
from app.sqlutil import json_response

router = APIRouter(prefix="/api")


@router.get("/editor/words")
def get_words() -> Response:
    """{"python", "pandas", "duckdb", "versions"} (app/editor_words.py): read from the libraries themselves."""
    return json_response(editor_words.words())
