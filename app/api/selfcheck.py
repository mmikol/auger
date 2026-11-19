"""Route of the self-check: GET /api/selfcheck -> the health report of `app.selfcheck.run`
(database settings, the data folder, a small round trip on a table made in code, timings and a
plain verdict per line). It always answers 200: "ok" says whether every line passed. It changes
no case; its own throwaway case is gone when it answers."""

from __future__ import annotations

from fastapi import APIRouter, Response

from app import selfcheck
from app.sqlutil import json_response

router = APIRouter(prefix="/api")


@router.get("/selfcheck")
def get_selfcheck() -> Response:
    return json_response(selfcheck.run())
