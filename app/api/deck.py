"""Routes of the Deck view (SPEC 10, 14): the automatic appendix, the readout check, everything
the view needs in one call, the boxes of a slide being edited, and the PowerPoint export.
The Deck page asks for the view, the boxes and the export with "plain" set: the slides as they
were typed, with no appendix, check or notes written by the app.

The export answers with the file itself, named "<case name>_<yyyymmdd_hhmm>.pptx" (send "stamp",
the browser's own "yyyymmdd_hhmm", so the name carries the user's clock). Its X-Deck-Missing
header lists the chart ids, comma separated, that went out without a picture.
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, Response

from app import cases, deck
from app.api import request_lane
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}/deck")
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


@router.get("/auto")
def get_auto(case_id: str, lane: str | None = Depends(request_lane)) -> Response:
    return json_response({"slides": deck.auto_appendix(cases.get(case_id), lane)})


@router.get("/check")
def get_check(case_id: str, lane: str | None = Depends(request_lane)) -> Response:
    return json_response(deck.readout_check(cases.get(case_id), lane))


@router.get("/view")
def get_view(case_id: str, plain: bool = False, lane: str | None = Depends(request_lane)) -> Response:
    case = cases.get(case_id)
    return json_response(deck.plain_view(case) if plain else deck.view(case, lane))


@router.post("/boxes")
def post_boxes(case_id: str, body: dict = Body(...)) -> Response:
    case = cases.get(case_id)
    return json_response(deck.plain_boxes(case, body.get("slide")) if body.get("plain") is True else deck.boxes(case, body.get("slide")))


@router.post("/export.pptx")
def post_export(case_id: str, body: dict = Body(default_factory=dict), lane: str | None = Depends(request_lane)) -> Response:
    export = deck.plain_export if body.get("plain") is True else deck.export_pptx
    made = export(cases.get(case_id), body.get("images"), lane, body.get("stamp"))
    plain = made.filename.encode("ascii", "replace").decode().replace("?", "_").replace('"', "_").replace("\\", "_")
    headers = {
        "Content-Disposition": f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(made.filename, safe='')}",
        "Cache-Control": "no-store",
        "X-Deck-Missing": ",".join(quote(cid, safe="") for cid in made.missing),
    }
    return Response(made.data, media_type=PPTX, headers=headers)
