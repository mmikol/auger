"""Routes for a case as a whole: its state, undo and redo, the change history and the documents.

A document that was never saved reads as {}, except the deck: it reads as the five-slide skeleton
it will start from (`deck.deck_doc`; reading saves nothing), so its slides can be named at once."""

from __future__ import annotations

from fastapi import APIRouter, Body, Response

from app import cases, deck
from app.api import state_response
from app.sqlutil import json_response

router = APIRouter(prefix="/api/cases/{case_id}")


@router.get("/state")
def get_state(case_id: str, wait: int = 0) -> Response:
    return state_response(cases.get(case_id), wait=bool(wait))


@router.post("/undo")
def undo(case_id: str) -> Response:
    case = cases.get(case_id)
    return state_response(case, label=case.undo())


@router.post("/redo")
def redo(case_id: str) -> Response:
    case = cases.get(case_id)
    return state_response(case, label=case.redo())


@router.get("/log")
def get_log(case_id: str) -> Response:
    return json_response({"log": cases.get(case_id).log()})


@router.get("/docs/{name}")
def get_doc(case_id: str, name: str) -> Response:
    case = cases.get(case_id)
    return json_response(deck.deck_doc(case) if name == "deck" else case.get_doc(name))


@router.put("/docs/{name}")
def put_doc(case_id: str, name: str, body: dict = Body(...)) -> Response:
    cases.get(case_id).put_doc(name, body)
    return json_response(body)
