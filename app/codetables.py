"""The code of a whole table changed by hand (SPEC 24.4): a table made by a form (join, group by, pivot,
union ...) becomes a python table that remembers what it was, and reset brings the form back.

    edit_table(case, nid, code)   the table becomes (or stays) kind "python" with that code; a table of
                                  another kind keeps {"kind", "params"} under "from". Code that is the
                                  generated code of the form changes nothing. One undo step.
    reset_table(case, nid)        kind and params back from "from"; one undo step. UserError for a table
                                  that was code from the start.

The inputs (and the step each is read at, SPEC 16.4) stay as they are: the code gets one argument per
input, as the generated code has (`codegen_pandas_tables._Ctx.header`). "from" is no part of the table's hash
(`engine._hash` reads kind, params, steps and inputs only), so a reset finds the old build again.
"""

from __future__ import annotations

from typing import Any

from app import codegen, engine, nodes, pyrun
from app.case import Case, validate_graph
from app.errors import UserError

FILE = "source"  # a file's table reads the file; its code is shown, not changed


def edit_table(case: Case, nid: str, code: Any) -> None:
    code = pyrun.check_code(code)
    with case.lock:
        node = nodes.get_node(case.recipe, nid)
        if node["kind"] == FILE:
            raise UserError("A file's table has no code to change.", "Add a Python step after it.")
        if node["kind"] == pyrun.KIND:
            if code == node["params"].get("code"):
                return
        elif code.strip() == codegen.node_code(case, nid)["base"]["code"].strip():
            return
        pyrun.check_code(code, typed=True)  # not the app's own code: held to AUGER_CODE_CHARS

        def mutate(recipe: dict) -> None:
            target = recipe["nodes"][nid]
            if target["kind"] == "sql" and isinstance(target.get("from"), dict):
                pass  # a form table turned into SQL (app/codegen_sql.py) hands its form on
            elif target["kind"] != pyrun.KIND:
                target["from"] = {"kind": target["kind"], "params": target["params"]}
                target.pop("renamed", None)
            target.update(kind=pyrun.KIND, params={"code": code})
            nodes.relink_queries(recipe)
            validate_graph(recipe)
            engine.check_node(case, recipe, nid)

        case.commit(f"{node['name']}: Changed the code of the table", mutate)


def reset_table(case: Case, nid: str) -> None:
    if nodes.get_node(case.recipe, nid)["kind"] == "sql" or isinstance((nodes.get_node(case.recipe, nid).get("from") or {}).get("inputs"), list):
        from app import codegen_sql  # an SQL table (agent sqlmode): it also brings back the inputs and the steps they are read at

        return codegen_sql.reset_table(case, nid)
    with case.lock:
        node = nodes.get_node(case.recipe, nid)
        origin = node.get("from") if node["kind"] == pyrun.KIND else None
        if not isinstance(origin, dict) or origin.get("kind") not in nodes.KINDS or origin.get("kind") in (FILE, pyrun.KIND):
            raise UserError("Written as code: no form to go back to.")
        inputs, params = nodes.clean_params(case, case.recipe, origin["kind"], list(node["inputs"]), origin.get("params") or {})

        def mutate(recipe: dict) -> None:
            target = recipe["nodes"][nid]
            target.update(kind=origin["kind"], params=params)
            if origin["kind"] != "sql":  # a query names its own inputs (relink_queries)
                target["inputs"] = inputs
            target.pop("from", None)
            nodes.relink_queries(recipe)
            validate_graph(recipe)
            engine.check_node(case, recipe, nid)

        case.commit(f"{node['name']}: Went back from code to the form", mutate)
