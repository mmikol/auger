"""Failures the user can cause, and the quiet end of a request that a newer one replaced.
Anything else that goes wrong is a bug and becomes a 500."""

from __future__ import annotations

from typing import Any


class UserError(Exception):
    """Something the user asked for cannot be done.

    The message says what happened in plain words; the hint says what to do next. Extra keyword
    arguments travel in the error object of the response (for example the ids of dependents).
    """

    def __init__(
        self, message: str, hint: str | None = None, code: str = "bad_request", status: int = 400, **extra: Any
    ) -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code
        self.status = status
        self.extra = extra

    def payload(self) -> dict:
        """The response body of SPEC 3.1."""
        return {"error": {"message": self.message, "hint": self.hint, "code": self.code, **self.extra}}

    def sentence(self) -> str:
        """Message and hint as one text, for places that show a single line (a node's status)."""
        return f"{self.message} {self.hint}" if self.hint else self.message


class NotFound(UserError):
    """The case, table, step or document asked for does not exist (any more)."""

    def __init__(self, message: str = "That no longer exists.", hint: str | None = None) -> None:
        super().__init__(message, hint, code="not_found", status=404)


class Cancelled(Exception):
    """A newer call on the same lane took the place of this one (`Case.query(..., lane=...)`).

    Nothing went wrong and nobody is waiting for the answer any more, so the API ends the request
    with status 499 and a quiet body, and nothing is shown to the user. Deliberately not a
    UserError: code that catches UserError to word a message must let this one pass.
    """

    def __init__(self, lane: str | None = None) -> None:
        super().__init__("A newer request took the place of this one.")
        self.lane = lane

    def payload(self) -> dict:
        return {"error": {"message": str(self), "hint": None, "code": "cancelled"}}
