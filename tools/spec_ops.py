"""Prints section 22 of docs/SPEC.md (every operation, as GET /api/catalog lists it) from app/catalog.py.

    .venv/bin/python tools/spec_ops.py            # prints the section
    .venv/bin/python tools/spec_ops.py --write    # replaces it in docs/SPEC.md, between the two marker lines

tests/verification/parity/test_close_docs.py fails when the section in SPEC.md is not what this prints.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import catalog  # noqa: E402

BEGIN = "<!-- catalog:begin (tools/spec_ops.py --write) -->"
END = "<!-- catalog:end -->"


def _cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _field(field: dict) -> str:
    """`name` kind: the choices; "?" = optional, "(when ...)" = shown only then."""
    text = f"`{field['name']}`{'?' if field.get('optional') else ''} {field['kind']}"
    if field.get("options"):
        text += ": " + " \\| ".join(str(option["value"]) for option in field["options"][:24]) + (" ..." if len(field["options"]) > 24 else "")
    if field.get("ops"):
        text += " (" + ", ".join(option["value"] for option in field["ops"]) + ")"
    if "default" in field and field["default"] not in (None, ""):
        text += f" = {str(field['default']).lower() if isinstance(field['default'], bool) else field['default']}"
    if field.get("when"):
        text += " (when " + ", ".join(f"{key} " + ("/".join(map(str, value)) if isinstance(value, list) else str(value)) for key, value in field["when"].items()) + ")"
    return _cell(text) if not field.get("options") else text.replace("\n", " ")


def _table(entries: list[dict], key: str) -> list[str]:
    lines = [f"| {'Kind' if key == 'kind' else 'Op'} | Label | Other names | Fields |", "|---|---|---|---|"]
    for entry in entries:
        lines.append(f"| `{entry[key]}` | {_cell(entry['label'])} | {_cell(', '.join(entry.get('synonyms') or []))} | {'; '.join(_field(field) for field in entry['fields']) or '-'} |")
    return lines


def section() -> str:
    cat = catalog.catalog()
    out = [BEGIN, "", f"{len(cat['steps'])} steps, {len(cat['nodes'])} kinds of table, {len(cat['views'])} display boards, {len(cat['checks'])} kinds of check."]
    for group in cat["groups"]:
        steps = [entry for entry in cat["steps"] if entry["group"] == group]
        nodes = [entry for entry in cat["nodes"] if entry["group"] == group]
        views = [entry for entry in cat["views"] if entry["group"] == group]
        out += ["", f"**{group}**", ""]
        if steps:
            out += _table(steps, "op") + [""]
        if nodes:
            out += _table(nodes, "kind") + [""]
        if views:
            out += ["Boards (step `view`): " + ", ".join(f"{view['label']} (`{view['params']['type']}`)" for view in views) + ".", ""]
    out += ["**Checks**", "", "| Kind | Label | Other names | Fields |", "|---|---|---|---|"]
    for check in cat["checks"]:
        out.append(f"| `{check['kind']}` | {_cell(check['label'])} | {_cell(', '.join(check.get('synonyms') or []))} | {'; '.join(_field(field) for field in check['fields']) or '-'} |")
    out += ["", "Named values: " + ", ".join(f"{kind['label']} (`{kind['value']}`)" for kind in cat["value_kinds"]) + ".", "", END]
    return "\n".join(out)


def main() -> None:
    text = section()
    if "--write" not in sys.argv:
        print(text)
        return
    spec = ROOT / "docs" / "SPEC.md"
    body = spec.read_text(encoding="utf-8")
    start, end = body.index(BEGIN), body.index(END) + len(END)
    spec.write_text(body[:start] + text + body[end:], encoding="utf-8")


if __name__ == "__main__":
    main()
