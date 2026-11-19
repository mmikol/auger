"""docs/SPEC.md section 22.1 is what tools/spec_ops.py prints from the catalog, and it names every operation."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from app import catalog, nodes, steps

ROOT = Path(__file__).resolve().parents[3]


def _tool():
    spec = importlib.util.spec_from_file_location("spec_ops", ROOT / "tools" / "spec_ops.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_list_of_operations_in_the_spec_is_the_catalog():
    tool = _tool()
    body = (ROOT / "docs" / "SPEC.md").read_text(encoding="utf-8")
    start, end = body.index(tool.BEGIN), body.index(tool.END) + len(tool.END)
    assert body[start:end] == tool.section(), "run: .venv/bin/python tools/spec_ops.py --write"


def test_the_list_names_every_step_kind_board_and_check():
    text = _tool().section()
    cat = catalog.catalog()
    listed = {entry["op"] for entry in cat["steps"]}
    assert listed == set(steps.OPS) - {"view"}   # a view is listed as its boards
    for op in listed:
        assert f"| `{op}` |" in text, op
    kinds = {entry["kind"] for entry in cat["nodes"]}
    assert kinds == set(nodes.KINDS)
    for kind in kinds | {check["kind"] for check in cat["checks"]}:
        assert f"| `{kind}` |" in text, kind
    for view in cat["views"]:
        assert f"{view['label']} (`{view['params']['type']}`)" in text
    assert f"{len(cat['steps'])} steps, {len(cat['nodes'])} kinds of table" in text
