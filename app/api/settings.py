"""GET /api/settings: the limits the app runs with (app/config.py, docs/SETTINGS.md), for the page.

    {"values": {name: value},                       every limit, by the name app/static/js/limits.js reads
     "limits": [{"name", "setting", "value", "default", "low", "high", "unit", "bounds", "page"}...],
     "settings": [{"name", "setting", "value"}...], the settings that are not limits but bound a run
                                                    (upload size, memory, threads, Python time and memory)
     "table": [{"setting", "value", "source", "default"}...]}   every setting with where its value came from
                                                    (app/settings_table.py; the start page's Settings view)
"""

from __future__ import annotations

from fastapi import APIRouter, Response

from app import setting_names, settings_table
from app.config import LIMITS, limits, settings
from app.sqlutil import json_response

router = APIRouter(prefix="/api")

PLAIN = ("MAX_UPLOAD_MB", "MEMORY", "THREADS", "PY_SECONDS", "PY_MB")


def listing() -> dict:
    listed = [
        {"name": item.name, "setting": item.setting, "value": getattr(limits, item.name), "default": item.default,
         "low": item.low, "high": item.high, "unit": item.unit, "bounds": item.bounds, "page": item.page}
        for item in LIMITS
    ]  # fmt: skip
    plain = [{"name": name, "setting": setting_names.name(name), "value": getattr(settings, name)} for name in PLAIN]
    values = {entry["name"]: entry["value"] for entry in listed + plain}
    return {"values": values, "limits": listed, "settings": plain, "table": settings_table.rows()}


@router.get("/settings")
def get_settings() -> Response:
    return json_response(listing())
