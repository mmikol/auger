"""The web app: routers, the local-only checks, the revision check, error answers and the static
frontend.

Run with `uvicorn app.main:app`. Every module under app/api/ that has a `router` is included at
start-up, so nothing here needs editing to add one.

X-Rev (SPEC 13) is enforced here, once, for every route under /api/cases/{case_id} - also the
ones other modules add later, without any help from them. A request that is not a GET may send
`X-Rev: <the rev of the state it has seen>`; when the case has moved on it is answered 409 with
`{"error": {"code": "stale", "rev": <current>, ...}}` before any handler runs, so nothing changes.
`Case` checks again, under its lock, at the moment it saves, so of two changes made at once
against the same revision only one lands. GET ignores the header. Saving a document
(PUT .../docs/{name}: notes, charts, deck, ui) is exempt: it never moves the revision, so it
cannot make a window stale, and it is not refused for an old one.

Errors (SPEC 3.1): a `UserError` answers with its own status; a query replaced by a newer one on
its lane (`Cancelled`) with a quiet 499; a database error that no module put into words
(`duckdb.Error`) like a user error, 400 in plain words through `sqlutil.db_error`; a disk that is
full or a data folder that cannot be written (`OSError`, `DISK_PROBLEMS`) with a 507 that says so
and that nothing saved before is lost; anything else, and the database's own faults
(`DATABASE_FAULTS`), with a 500 that carries a reference to the log.
"""

from __future__ import annotations

import errno
import importlib
import logging
import pkgutil
import re
import secrets
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import duckdb
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, HTMLResponse
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import __version__, cases, setting_names
from app.case import Seen, damaged_error, seen_rev, stale_error
from app.config import settings
from app.errors import Cancelled, UserError
from app.sqlutil import damaged, db_error, json_response

log = logging.getLogger("auger")

STATIC_DIR = Path(__file__).parent / "static"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]")
API_DIR = Path(__file__).parent / "api"
CORE_ROUTERS = ("cases", "state", "nodes", "steps")
OPTIONAL_ROUTERS = (  # tried by name even when no file is found (a module may come from elsewhere)
    "files", "rows", "profile", "checks", "joins", "sql", "explore", "charts", "deck", "exports", "catalog", "selfcheck", "tools", "code",
)  # fmt: skip
CASE_PATH = re.compile(r"/api/cases/(c_[a-z0-9]{8})(/.*)?")
DOCUMENT_PATH = re.compile(r"/docs/[^/]+/?")  # under a case: saving a document is exempt from X-Rev
PAGE_HEADERS = (b"x-auger", b"x-crossdock")  # the page's mark; X-Crossdock is its name before the rename, still accepted
CANCELLED_STATUS = 499  # "the client no longer waits for this": a newer request on the lane replaced it
DATABASE_FAULTS = (duckdb.InternalException, duckdb.FatalException)  # the database itself broke: nothing the user did
_FULL = ("The disk is full, so this could not be saved.", "Nothing saved before is lost. Free some space on the disk, then do it again.")
_LOCKED = (
    "Auger cannot write to its data folder, so this could not be saved.",
    "Nothing saved before is lost. Check that the folder {folder} can be written to, then do it again.",
)
DISK_PROBLEMS = {errno.ENOSPC: _FULL, errno.EDQUOT: _FULL, errno.EROFS: _LOCKED, errno.EACCES: _LOCKED, errno.EPERM: _LOCKED}
PLACEHOLDER = "<!doctype html><title>Auger</title><p>Auger is running. Its pages are not installed yet.</p>"
HTTP_MESSAGES = {
    404: ("That address does not exist.", "not_found"),
    405: ("That address does not take this kind of request.", "method_not_allowed"),
}


def error_response(status: int, message: str, code: str, hint: str | None = None, **extra: Any) -> Response:
    """An error in the shape every client expects (SPEC 3.1)."""
    return json_response({"error": {"message": message, "hint": hint, "code": code, **extra}}, status)


def router_names() -> list[str]:
    """The modules under app/api/ to include: the core ones, the expected ones, then whatever else
    is found there, each once."""
    found = sorted(module.name for module in pkgutil.iter_modules([str(API_DIR)]) if not module.name.startswith("_"))
    return list(dict.fromkeys([*CORE_ROUTERS, *OPTIONAL_ROUTERS, *found]))


def _seen(scope: Scope) -> tuple[Seen | None, Response | None]:
    """(the revision a changing request says it has seen, the refusal when the case has moved on).
    Both None when the request does not say, is a GET, saves a document or names no case there is."""
    if scope["method"] in ("GET", "HEAD"):
        return None, None
    path = CASE_PATH.fullmatch(scope["path"])
    claims = [value for key, value in scope["headers"] if key == b"x-rev"]
    if path is None or not claims or (path[2] and DOCUMENT_PATH.fullmatch(path[2])):
        return None, None
    current = cases.rev_of(path[1])
    if current is None:
        return None, None  # no such case: the handler says so
    text = claims[0].decode("latin-1").strip()
    if len(claims) > 1 or not text.isascii() or not text.isdigit() or int(text) != current:
        error = stale_error(current)
        return None, json_response(error.payload(), error.status)
    return Seen(path[1], current), None


def _is_local(host: bytes) -> bool:
    """True for localhost, 127.0.0.1 and [::1], with any port."""
    name = host.decode("latin-1").strip().lower()
    name = name[: name.index("]") + 1] if name.startswith("[") and "]" in name else name.split(":", 1)[0]
    return name in LOCAL_HOSTS


class Guard:
    """The checks in front of every request, and the last line of defence behind every handler.

    The app has no login, so it only answers requests addressed to this computer (a page elsewhere
    cannot reach it by pointing its own domain here) and only changes things for callers that send
    the X-Auger header (or X-Crossdock, its name before the rename; a form on another site cannot; and since no CORS headers are ever sent,
    a script on another site cannot either). A change made against an older revision of a case
    (X-Rev, see the module docstring) is refused here. An error that escapes the handlers becomes
    a 500 with a reference that is also written to the log with the traceback.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        hosts = [value for key, value in scope["headers"] if key == b"host"]
        marked = any(key in PAGE_HEADERS and value == b"1" for key, value in scope["headers"])
        refusal = None
        if not hosts or not all(_is_local(host) for host in hosts):
            hint = "Open it as http://localhost and its port."
            refusal = error_response(403, "Auger only answers requests made to this computer.", "forbidden", hint)
        elif scope["method"] not in ("GET", "HEAD") and not marked:
            refusal = error_response(403, "That request did not come from the Auger page.", "forbidden")
        seen = None
        if refusal is None:
            seen, refusal = _seen(scope)
        if refusal is not None:
            await refusal(scope, receive, send)
            return
        started = False

        async def relay(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        token = seen_rev.set(seen)  # Case checks it again at the moment it saves
        try:
            await self.app(scope, receive, relay)
        except Exception:
            ref = secrets.token_hex(4)
            log.exception("unexpected error [%s] on %s %s", ref, scope["method"], scope["path"])
            if started:
                raise
            failure = error_response(500, "Something went wrong on our side. Your work is safe.", "internal", ref=ref)
            await failure(scope, receive, send)
        finally:
            seen_rev.reset(token)


class Frontend(StaticFiles):
    """The static frontend at "/": never cached, with index.html behind every address that is not
    a file, and plain JSON 404s under /api."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        if scope["path"] == "/api" or scope["path"].startswith("/api/"):
            raise HTTPException(404)
        try:
            response = await super().get_response(path, scope)
        except HTTPException as exc:
            if exc.status_code != 404 or "." in path.rsplit("/", 1)[-1].strip("."):
                raise  # a missing file is a real 404; an address of the app gets the page
            index = STATIC_DIR / "index.html"
            response = FileResponse(index) if index.is_file() else HTMLResponse(PLACEHOLDER)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        notice = setting_names.old_names_line()  # one line when a setting still has its name from before the rename
        if notice:
            sys.stderr.write(notice + "\n")
            sys.stderr.flush()
        yield
        cases.close_all()  # flush every open database before the process ends

    app = FastAPI(title="Auger", version=__version__, docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.add_middleware(Guard)

    @app.exception_handler(UserError)
    async def user_error(request: Request, exc: UserError) -> Response:
        return json_response(exc.payload(), exc.status)

    @app.exception_handler(Cancelled)
    async def cancelled(request: Request, exc: Cancelled) -> Response:
        return json_response(exc.payload(), CANCELLED_STATUS)  # quiet: nobody waits for this answer

    @app.exception_handler(duckdb.Error)
    async def database_error(request: Request, exc: duckdb.Error) -> Response:
        """A database error that no module put into words: a value, a filter or SQL of the user's
        that went wrong while running, or a query that ran out of time. It is answered like any
        other mistake, in plain words. (A query stopped by a newer one on its lane arrives here as
        `Cancelled`, never as a database error.) The database's own faults stay unexpected: they
        are passed on and become the 500 with a reference."""
        if damaged(exc):  # outside every `Case.db` block: the cache of the case is thrown away here
            named = CASE_PATH.fullmatch(request.url.path)
            if named is not None:
                cases.get(named[1]).discard_cache()
            error = damaged_error()
            return json_response(error.payload(), error.status)
        if isinstance(exc, DATABASE_FAULTS):
            raise exc
        log.warning("database error on %s %s", request.method, request.url.path, exc_info=exc)
        error = db_error(exc)
        return json_response(error.payload(), error.status)

    @app.exception_handler(OSError)
    async def disk_error(request: Request, exc: OSError) -> Response:
        """A disk that is full or a data folder that cannot be written. Every save writes the new
        file in full before it takes the place of the old one, so nothing that was saved is lost."""
        if exc.errno not in DISK_PROBLEMS:
            raise exc
        log.warning("disk problem on %s %s", request.method, request.url.path, exc_info=exc)
        message, hint = DISK_PROBLEMS[exc.errno]
        return error_response(507, message, "disk", hint.format(folder=settings.DATA_DIR))

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> Response:
        message, code = HTTP_MESSAGES.get(exc.status_code, (str(exc.detail), "bad_request"))
        return error_response(exc.status_code, message, code)

    @app.exception_handler(RequestValidationError)
    async def unreadable(request: Request, exc: RequestValidationError) -> Response:
        return error_response(400, "That request cannot be read.", "bad_request")

    @app.get("/api/health")
    def health() -> Response:
        return json_response({"ok": True, "version": __version__})

    for name in router_names():
        try:
            module = importlib.import_module(f"app.api.{name}")
        except ModuleNotFoundError as exc:
            if exc.name != f"app.api.{name}" or name in CORE_ROUTERS:
                raise  # the router exists but something it needs does not: a real error
            continue
        router = getattr(module, "router", None)
        if router is not None:  # a module without one holds helpers for the others
            app.include_router(router)
    app.mount("/", Frontend(directory=STATIC_DIR, html=True, check_dir=False), name="frontend")
    return app


app = create_app()
