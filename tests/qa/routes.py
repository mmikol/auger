"""The routes docs/SPEC.md names and the routes the running app has, in one comparable form:
"POST /api/cases/{}/nodes/{}/steps" (every {name} becomes {}, C stands for /api/cases/{case_id},
what follows a ? is left out)."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SPEC = REPO / "docs" / "SPEC.md"
ADDITIONS = REPO / "docs" / "API_ADDITIONS.md"
METHODS = "GET|POST|PUT|PATCH|DELETE"
_MENTION = re.compile(rf"\b((?:{METHODS})(?:/(?:{METHODS}))*) `?((?:C\b|/api)[^\s`|,)]*)`?((?:, `C/[^\s`|,)]+`)*)")


def normal(method: str, path: str) -> str:
    path = path.split("?")[0].rstrip("`.:;\\")
    if path == "C" or path.startswith("C/"):
        path = "/api/cases/{case_id}" + path[1:]
    return f"{method} {re.sub(r'{[^}]*}', '{}', path).rstrip('/')}"


def mentioned(text: str) -> set[str]:
    """Every route a text names as `METHOD path`, also "GET/PUT `C/docs/{name}`" and "POST `C/undo`, `C/redo`"."""
    found = set()
    for methods, path, more in _MENTION.findall(text):
        paths = [path, *re.findall(r"`(C/[^\s`|,)]+)`", more)]
        found |= {normal(method, each) for method in methods.split("/") for each in paths}
    return found


def spec_sections(*numbers: int) -> str:
    """The text of the numbered sections of SPEC.md ("## 4. HTTP API" up to the next "## ")."""
    parts = re.split(r"(?m)^## ", SPEC.read_text(encoding="utf-8"))
    wanted = [part for part in parts if re.match(rf"({'|'.join(str(n) for n in numbers)})\. ", part)]
    assert len(wanted) == len(numbers), f"SPEC.md no longer has the sections {numbers}"
    return "\n".join(wanted)


def app_routes() -> set[str]:
    from app.main import app

    return {normal(method.upper(), path) for path, item in app.openapi()["paths"].items() for method in item if path.startswith("/api")}
