"""Prints the table of docs/SETTINGS.md (every AUGER_* limit, as app/config.py has it).

    .venv/bin/python tools/settings_doc.py            # prints the table
    .venv/bin/python tools/settings_doc.py --write    # replaces it in docs/SETTINGS.md (between its two marker lines)
                                                      # and writes auger.env.example: every setting, commented out,
                                                      # with its default and a short label (agent settings)

tests/qa/test_settings_doc.py fails when either is not what this writes, so a limit added to app/config.py is written
down by running this. The launcher (./auger) reads the names and defaults of auger.env.example.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import LIMITS  # noqa: E402
from app.settings_table import PLAIN  # noqa: E402

DOC = ROOT / "docs" / "SETTINGS.md"
BEGIN = "<!-- limits:begin (tools/settings_doc.py --write) -->"
END = "<!-- limits:end -->"
EXAMPLE = ROOT / "auger.env.example"
EXAMPLE_HEAD = (
    "# Auger's settings. Copy this file to auger.env, remove the # before a setting and change its value.",
    "# ./auger reads auger.env (every command but test); a variable set in the shell wins over the file.",
    "# ./auger settings prints what is in force and where each value came from; docs/SETTINGS.md has each range.",
    "# Written by tools/settings_doc.py --write from app/config.py and app/settings_table.py.",
)


def _number(value: int | float) -> str:
    """As written in the docs: 5,000,000, 60 (a whole float), 0.05 (every decimal kept: one place would say 0.1)."""
    if isinstance(value, float) and value.is_integer():
        return f"{int(value):,}"
    return f"{value:,}"


def table() -> str:
    lines = ["| setting | default | range | unit | what it bounds |", "|---|---|---|---|---|"]
    for limit in LIMITS:
        bounds = limit.bounds.replace("|", "\\|") + (" (the page reads it too)" if limit.page else "")
        lines.append(f"| `{limit.setting}` | {_number(limit.default)} | {_number(limit.low)} to {_number(limit.high)} | {limit.unit} | {bounds} |")
    return "\n".join(lines)


def _label(limit) -> str:
    """A limit's short label: what it bounds up to the first ";", without the parts in brackets, after its unit unless
    it starts with it ("rows a step's preview shows", "seconds: one build of a table before it is stopped")."""
    short = re.sub(r"\s*\([^)]*\)", "", limit.bounds.split(";")[0]).strip()
    first = short.split()[0].lower() if short else ""
    return short if first in (limit.unit.lower(), limit.unit.lower().rstrip("s")) else f"{limit.unit}: {short}"


def example() -> str:
    """auger.env.example: every setting, commented out, with its default ("" when it depends on the computer: the
    label says how) and one short label. Groups: the settings of docs/SETTINGS.md's first table, then the limits."""
    lines = [*EXAMPLE_HEAD, "", "# Where things are and how much the app may use"]
    pairs = [(f"AUGER_{plain.key}={plain.default}", plain.label) for plain in PLAIN]
    pairs += [("", "")]
    pairs += [(f"{limit.setting}={_number(limit.default).replace(',', '')}", _label(limit)) for limit in LIMITS]
    width = max(len(left) for left, _ in pairs) + 2
    for left, label in pairs:
        lines.append("" if not left else f"# {left:<{width}}# {label}")
        if not left:
            lines.append("# Limits (docs/SETTINGS.md \"Limits\")")
    return "\n".join(lines) + "\n"


def written(path: Path = DOC, begin: str = BEGIN, end: str = END) -> str:
    text = path.read_text(encoding="utf-8")
    return text[text.index(begin) + len(begin) : text.index(end)].strip("\n")


def _replace(path: Path, begin: str, end: str, body: str) -> None:
    text = path.read_text(encoding="utf-8")
    start, stop = text.index(begin) + len(begin), text.index(end)
    path.write_text(text[:start] + "\n" + body + "\n" + text[stop:], encoding="utf-8")


def main(argv: list[str]) -> int:
    if argv[1:] == ["--write"]:
        _replace(DOC, BEGIN, END, table())
        EXAMPLE.write_text(example(), encoding="utf-8")
        return 0
    print(table())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
