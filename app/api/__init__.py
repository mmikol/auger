"""HTTP routers. Each is thin: read the request, call a module, answer with JSON.

Shared by all of them:

    case_state(case, wait=False), state_response(case, wait=False, **extra)
        the state object that every mutating call on a case returns
    json_arg(text, what)
        a query parameter that carries JSON (sort, filter)
    request_lane
        the lane of a read request, from its X-Lane header (SPEC 13). Use it as a dependency,
        enter the lane FIRST and do the rest inside it, so that a newer request on the lane stops
        the older one at once:

            @router.get("/rows")
            def rows(case_id: str, nid: str, lane: str | None = Depends(request_lane)) -> Response:
                case = cases.get(case_id)
                with case.db(lane) as cur:                        # here the older request is stopped
                    table = engine.ensure(case, nid)              # inside: the engine builds on a cursor of
                    found = cur.execute(sql, params).fetchall()   # its own (never stopped); `cur` is the lane's

        Never the other way round. `engine.ensure` (like every engine call) waits for the case
        lock, which the older request holds for as long as its statement runs: called before the
        lane is entered, it makes the newer request wait until the older one has finished, and
        nothing is stopped. A read of one statement that needs nothing from the engine can be
        `case.query(sql, params, lane=lane)` on its own, which enters the lane the same way.

        The older call raises errors.Cancelled; leave it alone (do not catch Exception around the
        block): app.main answers it with status 499 and a quiet body. The lane is stamped with
        the moment the request arrived, so pass on the value you were given rather than its name.
        One lane is one stream: two parts of a page that share a lane stop each other.

Nothing is needed for X-Rev: app.main checks it for every route under /api/cases/{case_id}.
"""

from __future__ import annotations

from typing import Any

import orjson
from fastapi import Header, Response

from app import engine
from app.nodes import describe as describe_node  # not `nodes`: app.api.nodes (a router) takes that name in this package
from app.case import LANES, Case, Lane
from app.config import limits
from app.errors import UserError
from app.sqlutil import json_response

MUTATION_BUDGET_S = limits.BUILD_WAIT_SECONDS  # how long a call keeps starting builds before it answers (AUGER_BUILD_WAIT_SECONDS)


def case_state(case: Case, wait: bool = False) -> dict:
    """The state object of SPEC 4. With `wait`, every table is built before the answer."""
    with case.lock:
        try:
            statuses = engine.statuses(case, None if wait else MUTATION_BUDGET_S)
        except UserError as error:
            if error.code != "damaged":
                raise
            statuses = engine.statuses(case, None if wait else MUTATION_BUDGET_S)  # the cache was thrown away: build it again
        if all(status["status"] != "pending" for status in statuses.values()):
            sources = [nid for nid, node in case.recipe["nodes"].items() if node["kind"] == "source"]
            case.set_size(len(statuses), sum(statuses[nid]["rows"] or 0 for nid in sources))
        for nid, node in case.recipe["nodes"].items():  # where each table comes from, in the words of its kind (SPEC 22.4)
            if nid in statuses:
                statuses[nid]["sentence"] = describe_node(node, case.recipe, case.files)
        return {
            "case": case.summary(),
            "recipe": case.recipe,
            "nodes": statuses,
            "files": case.files,
            "history": case.history_info(),
            "rev": case.rev,
        }


def state_response(case: Case, wait: bool = False, **extra: Any) -> Response:
    """The state plus the fields a call adds to it ("id", "step_id", "added", "label", ...)."""
    return json_response({**case_state(case, wait), **extra})


def json_arg(text: str | None, what: str) -> Any:
    """A query parameter that carries JSON (sort, filter); None when it is absent or empty."""
    if text is None or not text.strip():
        return None
    try:
        return orjson.loads(text)
    except orjson.JSONDecodeError:
        raise UserError(f"The {what} in the address cannot be read.") from None


def request_lane(x_lane: str | None = Header(None)) -> Lane | None:
    """The lane named by a request's X-Lane header, or None when it has none (nothing is cancelled
    then). It is the lane's name (a str) stamped with the moment the request arrived, which is
    what decides which of two requests on the lane is the newer one - however long each then
    waits before it reaches the database. The older request is only stopped when the newer one
    enters the lane (`with case.db(lane) as cur:`), so a handler enters it before anything that
    waits for the case lock, the engine included (the module docstring shows the pattern). A name
    that is not a lane is refused, so a typing mistake cannot switch cancelling off unnoticed."""
    name = (x_lane or "").strip().lower()
    if not name:
        return None
    if name not in LANES:
        raise UserError(f'"{x_lane}" is not a lane. Use one of: {", ".join(LANES)}.')
    return Lane.stamp(name)
