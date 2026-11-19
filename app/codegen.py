"""Python for every step and every kind of table (SPEC 21): what the Map view shows and edits.

A node's code is a function, `def node(df): ... return df` for a step and one argument per input
for a table (`def node(left, right)`, `def node(*tables)`, `def node()`). The frames are the ones
`app/pyframes.py` describes: exact types, the row identity as the index.

The rule: generated code gives exactly what the engine gives (tests/verification/code compares
the two on awkward tables). Every step and every kind of table is plain pandas
(app/codegen_pandas*.py, SPEC 33 / 36; its helpers after the operation, app/codegen_tidy.py, SPEC
46) or, with lang "sql", one DuckDB query (app/codegen_sql.py, SPEC 35). A step that shows the
table (a view) is a comment and `return df`. A file is read with `read_cells` only after that
reading was run and compared with the table the app holds; a file that cannot be read the same
way says so instead of reading something else.

Public API:

    node_code(case, nid) -> {"id", "name", "base": entry, "steps": [entry...], "script": str}
        entry = {"id", "op", "label", "sentence", "code", "edited", "can_reset", "enabled", "runs",
                 "how": "pandas" | "sql" | "python" | "view" | "none", "error", "printed"}
        ("base": id "base", "op" is the kind of table). "script" is the table's own path as one
        script: its start and each step that runs, a commented block each.
    step_code(case, nid, sid) -> entry
    edit_step(case, nid, sid, code) -> None   the step becomes (or stays) a python step holding `code`; a form
                                              step is remembered under "from", one undo step
    reset_step(case, nid, sid) -> None        the form step comes back
    script(case, nid) -> str                  a file that runs on its own: every table the path is built from,
                                              from the files of the case to this table
    step_source(step, columns, table, recipe) -> (code, how)    one step's code, given the columns it reads
"""

from __future__ import annotations

import ast
import re
import tempfile
from pathlib import Path
from typing import Any, Callable

import duckdb

from app import catalog, engine, nodes, pyrun, steps
from app.case import Case
from app.config import limits, settings
from app.errors import UserError
from app.sqlutil import ORD, RID, norm, qi

FRAMES = Path(__file__).with_name("pyframes.py")
_IN = " " * 4


# ---------------------------------------------------------------- a statement cut at its quotes and brackets


def _pieces(query: str) -> list[tuple[str, bool]] | None:
    """A statement cut into (text, it is plain SQL outside quotes and brackets). White space may be
    added to the plain pieces without changing what the statement means. None when the statement
    holds a comment or dollar quotes outside brackets, which are left exactly as they are."""
    pieces: list[tuple[str, bool]] = []
    start, at, depth, size = 0, 0, 0, len(query)

    def cut(end: int, plain: bool) -> None:
        if end > start:
            pieces.append((query[start:end], plain))

    while at < size:
        char = query[at]
        if char in "'\"":
            if depth == 0:
                cut(at, True)
                start = at
            at += 1
            while at < size:
                if query[at] == char:
                    if query[at + 1 : at + 2] == char:
                        at += 1
                    else:
                        break
                at += 1
            at += 1
            if depth == 0:
                cut(at, False)
                start = at
            continue
        if query.startswith(("--", "/*", "$$"), at):
            if depth == 0:
                return None
            end = query.find("\n" if query.startswith("--", at) else "*/" if query.startswith("/*", at) else "$$", at + 2)
            at = size if end < 0 else end + 1
            continue
        if char in "([{":
            if depth == 0:
                cut(at, True)
                start = at
            depth += 1
        elif char in ")]}" and depth:
            depth -= 1
            if depth == 0:
                at += 1
                cut(at, False)
                start = at
                continue
        at += 1
    cut(size, depth == 0)
    return pieces


# ---------------------------------------------------------------- a step that keeps its columns, without listing them

_ALIAS = re.compile(r'^(?P<expr>.+?) AS (?P<name>"(?:[^"]|"")*"|[A-Za-z_][A-Za-z0-9_]*)$', re.S)
_WRAPPED = re.compile(r"^\(\n(?P<inner>[^\n]*)\n\)$")  # an expression the engine put on lines of its own


def _items(listed: str) -> list[str] | None:
    """A SELECT list cut at its commas outside quotes and brackets; None when it cannot be cut."""
    pieces = _pieces(listed)
    if pieces is None:
        return None
    items, current = [], ""
    for text, plain in pieces:
        if not plain:
            current += text
            continue
        parts = text.split(",")
        current += parts[0]
        for part in parts[1:]:
            items.append(current.strip())
            current = part
    items.append(current.strip())
    return items if all(items) else None


def _unquoted(name: str) -> str:
    return name[1:-1].replace('""', '"') if name.startswith('"') else name


def _tidy(expr: str) -> str:
    """`(\\n x + y\\n)` as `(x + y)` when the inside is one line and holds no comment."""
    wrapped = _WRAPPED.match(expr)
    return f"({wrapped['inner'].strip()})" if wrapped and "--" not in wrapped["inner"] else expr


def starred(select: str, columns: list[dict], source: str = "df") -> str:
    """The SELECT of a step over `df` written with `*`: columns passed on as they are are not listed;
    the ones it leaves out are `EXCLUDE (...)`, the ones it writes anew in their place
    `REPLACE (... AS name)`, new ones follow the star. The same rows, columns, order and types: the
    star of `df` is its columns in order, then __rid and __ord, and a new column after __ord comes
    out where it stood, last of the visible ones. Anything else (columns moved, a new column in the
    middle, DISTINCT, a list that cannot be read) is given back as it was, and so is a SELECT the
    star would not make shorter."""
    if not select.startswith("SELECT ") or select.startswith("SELECT DISTINCT"):
        return select
    pieces = _pieces(select)
    if pieces is None:
        return select
    at = 0
    for text, plain in pieces:
        found = text.find(" FROM ") if plain else -1
        if found >= 0:
            at += found
            break
        at += len(text)
    else:
        return select
    if not re.match(rf" FROM {re.escape(source)}(?:\s|$)", select[at:]):  # source: what the step reads ("df"; "input" in SQL, app/codegen_sql.py)
        return select  # it reads a relation of its own (a subquery with more columns, a join): its star is not df's columns
    items = _items(select[len("SELECT ") : at])
    if items is None:
        return select
    star = [column["name"] for column in columns] + [RID, ORD]
    exact = {qi(name): name for name in star} | {RID: RID, ORD: ORD}
    passed, replaced, fresh, order = set(), {}, [], []
    for item in items:
        if item in exact:
            name = exact[item]
            passed.add(name)
        else:
            alias = _ALIAS.match(item)
            if alias is None:
                return select
            name = _unquoted(alias["name"])
            if name in star:
                replaced[name] = _tidy(alias["expr"].strip())
            elif any(norm(name) == norm(other) for other in star):
                return select  # the same name with other capitals: leave it to the listing
            else:
                fresh.append((name, _tidy(alias["expr"].strip())))
                order.append(None)
                continue
        if name in order:
            return select
        order.append(name)
    named = [name for name in order if name is not None]
    if named != [name for name in star if name in named] or RID not in named or ORD not in named:
        return select  # columns moved, or the row identity or order is not handed on
    visible = [place for place, name in enumerate(order) if name is not None and name not in (RID, ORD)]
    if fresh and visible and min(place for place, name in enumerate(order) if name is None) < visible[-1]:
        return select  # a new column in the middle cannot follow a star
    excluded = [name for name in star if name not in named]
    if len(excluded) + len(replaced) + len(fresh) >= len([item for item in items if item not in (RID, ORD)]):
        return select  # the star would not list fewer columns
    head = "SELECT *"
    if excluded:
        head += f" EXCLUDE ({', '.join(qi(name) for name in excluded)})"
    if replaced:
        head += f" REPLACE ({', '.join(f'{expr} AS {qi(name)}' for name, expr in replaced.items())})"
    head += "".join(f", {expr} AS {qi(name)}" for name, expr in fresh)
    return head + select[at:]


# ---------------------------------------------------------------- one step


def _comment(text: Any) -> str:
    return "# " + " ".join(str(text).split())


def origin(step: dict) -> str:
    """The first comment of a step's generated code: where the code comes from, "From Filter: where
    x is more than 1". It stays the code's first comment when the code is changed, so the python
    step it becomes reads "Python: From Filter: ..." - the form it was made from, not what it does now."""
    said = steps.describe(step)
    label = catalog.step(step["op"])["label"] if step.get("op") in steps.OPS else ""
    if label and said.startswith(label):
        rest = said[len(label) :].lstrip(" :")
        return f"From {label}: {rest}" if rest else f"From {label}"
    return f"From {label}: {said}" if label else said


def step_source(step: dict, columns: list[dict], table: str, recipe: dict | None = None, lang: str = "pandas", places: Any = None) -> tuple[str, str]:
    """(the code of one step, how it is written: "pandas", "sql", "python" or "view"), for a step
    that reads a table with these columns. UserError when the step does not fit them.
    `lang` (.build/code-contract.md): "pandas" is app/codegen_pandas.py; "sql" is agent sqlmode's."""
    op, params = step.get("op"), step.get("params") or {}
    if op == pyrun.OP:
        return str(params.get("code") or ""), "python"
    if op == "sql" or lang == "sql":  # SQL (agent sqlmode, app/codegen_sql.py): a step edited in SQL stays SQL whatever `lang` says
        from app import codegen_sql

        return codegen_sql.step_sql(step, columns, table, recipe, places=places)  # places: agent sqlclean (rows named by their place)
    if op == steps.VIEW and params.get("type") == "metric":  # agent metric: its metrics as a pd.Series (app/metrics_code.py)
        from app import metrics_code

        return metrics_code.step_pandas(step, columns, table, recipe)
    if op == steps.VIEW:
        said = steps.describe(step)
        return f"def node(df):\n{_IN}{_comment(said + ': shows the table as it is here and changes nothing')}\n{_IN}return df\n", "view"
    from app import codegen_pandas  # lang "pandas" (codegen_sql.lang_of allows no other)

    return codegen_pandas.step_pandas(step, columns, table, recipe)


# ---------------------------------------------------------------- the start of a table


def _same_places(cur: duckdb.DuckDBPyConnection, ours: str, theirs: str, names: list[str]) -> bool:
    """Whether two sets of rows numbered by `__place` hold the same rows, place by place, AUGER_PROFILE_COLUMNS columns at
    a time (agent memory: one EXCEPT ALL of the rows of 1,000 columns held 920 MB outside AUGER_MEMORY). The rows carry
    their place, so this is what comparing them whole said: the same places, and at each place the same cells."""
    size = max(1, int(limits.PROFILE_COLUMNS))
    for at in range(0, max(1, len(names)), size):
        part = names[at : at + size]
        listed = "".join(f", {qi(name)}" for name in part)
        differs = " OR ".join(["a.__side IS NULL", "b.__side IS NULL", *(f"a.{qi(name)} IS DISTINCT FROM b.{qi(name)}" for name in part)])
        query = (
            f"SELECT count(*) FROM (SELECT __place, 1 AS __side{listed} FROM {ours}) a "
            f"FULL JOIN (SELECT __place, 1 AS __side{listed} FROM ({theirs})) b ON a.__place = b.__place WHERE {differs}"
        )
        try:
            if cur.execute(query).fetchone()[0]:
                return False
        except (duckdb.BinderException, duckdb.ConversionException):  # cells of two types that do not compare as they are: the rows whole, as before
            whole = f"SELECT count(*) FROM ((FROM {ours} EXCEPT ALL {theirs}) UNION ALL ({theirs} EXCEPT ALL FROM {ours}))"
            return cur.execute(whole).fetchone()[0] == 0
    return True


def _verified(case: Case, cur: duckdb.DuckDBPyConnection, code: str, base: str) -> str | None:
    """Whether code that reads a file gives the very table the app holds: None when it does, else
    why not. It is run on the first rows of the file (AUGER_SCRIPT_SAMPLE_ROWS; the columns are
    still worked out from the whole file) and compared row by row with as many first rows of the
    table. Remembered for the file and the code."""
    known = case.memo.setdefault("read_checks", {})
    sample = limits.SCRIPT_SAMPLE_ROWS
    key = pyrun._key("read", code, base, case.files, sample)
    if key not in known:
        with tempfile.TemporaryDirectory(prefix="auger-py-") as scratch:
            folder = Path(scratch)
            why: str | None = "differs"
            try:
                outcome = pyrun.run(code, [], folder, pyrun._files(case), sample_rows=sample)
                if not outcome.ok:
                    why = f"too big: {outcome.error}" if "AUGER_PY_" in (outcome.error or "") or "out of memory" in (outcome.error or "") else "differs"
                else:
                    names = [row[0] for row in cur.execute(f"DESCRIBE {base}").fetchall() if row[0] != ORD]
                    listed = ", ".join(qi(name) for name in names) + f", row_number() OVER (ORDER BY {ORD}) AS __place"
                    with pyrun.answer(cur, folder) as select:  # an answer is read once: into a table, then compared both ways
                        cur.execute(f"CREATE OR REPLACE TEMP TABLE __read_check AS SELECT {listed} FROM ({select})")
                    # as many first rows of the table as the sample reached: up to the last row the code gave
                    last = f"(SELECT max(t.{ORD}) FROM ({base}) t WHERE t.{RID} IN (SELECT {RID} FROM __read_check))"
                    theirs = f"SELECT {listed} FROM (SELECT * FROM ({base}) WHERE {ORD} <= {last})"
                    given, held = cur.execute(f"SELECT (SELECT count(*) FROM __read_check), (SELECT count(*) FROM ({base}))").fetchone()
                    same = _same_places(cur, "__read_check", theirs, names) and (given > 0 or held == 0)
                    why = None if same else "differs"
                    cur.execute("DROP TABLE IF EXISTS __read_check")
            except (duckdb.Error, UserError, OSError) as exc:
                # a comparison the database had no memory for is no difference: say which limit stopped it (finish,
                # 2026-11-18: a 1,000-column file under memory pressure was said to be read "in a way this code cannot repeat")
                memory = isinstance(exc, duckdb.Error) and "Out of Memory" in str(exc)
                why = f"too big: The check needs more memory than the {settings.MEMORY} Auger may use (AUGER_MEMORY)." if memory else "differs"
        known[key] = why
    return known[key]


def base_source(case: Case, cur: duckdb.DuckDBPyConnection, node: dict, inputs: list[nodes.Input], base: str, lang: str = "pandas") -> tuple[str, str]:
    """(the code that makes a table before its steps, how it is written). `lang`: code-contract 4."""
    kind = node["kind"]
    if kind == pyrun.KIND:
        return str(node["params"].get("code") or ""), "python"
    if kind == "sql" or lang == "sql":  # SQL (agent sqlmode, app/codegen_sql.py): an SQL table stays SQL whatever `lang` says
        from app import codegen_sql

        return codegen_sql.base_sql(case, cur, node, inputs, base)
    said = _comment(nodes.describe(node, case.recipe, case.files))  # lang "pandas" from here (codegen_sql.lang_of allows no other)
    if kind == "branch":
        return f"def node(df):\n{_IN}{said}\n{_IN}return df\n", "pandas"
    if kind == "source":  # read with app/pyread.py, no DuckDB (agent formulas, app/codegen_pandas_script.py)
        from app import codegen_pandas_script

        return codegen_pandas_script.source_pandas(case, cur, node, base, said)
    from app import codegen_pandas_tables  # every kind as pandas (agent formulas)

    return codegen_pandas_tables.base_pandas(case, cur, node, inputs, base)


# ---------------------------------------------------------------- a table's code


def _entry(step: dict, code: str, how: str, runs: bool, error: str | None, lang: str = "pandas") -> dict:
    python = step["op"] in (pyrun.OP, "sql")  # code the user wrote, in pandas or in SQL (op "sql": agent sqlmode)
    if step["op"] == steps.VIEW:
        label = steps.VIEW_TYPES.get((step.get("params") or {}).get("type"), "View")
    else:
        label = catalog.step(step["op"])["label"] if step["op"] in steps.OPS else str(step["op"])
    return {
        "id": step["id"], "op": step["op"], "label": label, "sentence": steps.describe(step), "code": code,
        "edited": python, "can_reset": python and isinstance(step.get("from"), dict), "enabled": bool(step.get("enabled", True)),
        "runs": runs, "how": how, "error": error, "printed": [],
        "lang": "sql" if step["op"] == "sql" or how == "user_sql" else "pandas" if python else lang,  # the language `code` is written in (code-contract 2)
    }  # fmt: skip


def _walk(case: Case, nid: str, lang: str = "pandas") -> tuple[dict, dict, list[dict], list[nodes.Input] | None]:
    """(the table as the engine reads it, the entry of its start, the entries of its steps, its inputs)."""
    with case.lock:
        node, inputs, plan = engine.planned(case, nid)
        raw = case.recipe["nodes"][nid]
        label = catalog.node(node["kind"])["label"]
        base = {
            "id": "base", "op": node["kind"], "label": label, "sentence": nodes.describe(raw, case.recipe, case.files), "code": "",
            "edited": node["kind"] in (pyrun.KIND, "sql"), "can_reset": node["kind"] in (pyrun.KIND, "sql") and isinstance(raw.get("from"), dict),  # SPEC 24.4; kind sql: code-contract 2
            "enabled": True, "runs": False, "how": "none", "error": None, "printed": [],
            "lang": "pandas" if node["kind"] == pyrun.KIND else "sql" if node["kind"] == "sql" else lang,  # code-contract 2
        }  # fmt: skip
        if node["kind"] == pyrun.KIND:
            base.update(code=str(node["params"].get("code") or ""), how="python")
        if plan is None:
            base["error"] = "A table this one is built from has a problem, so there is no code to show yet."
        elif plan.base is None:
            base["error"] = plan.problem.sentence()
        else:
            with case.db() as cur:
                code, how = base_source(case, cur, node, inputs, plan.base, lang)
            base.update(code=code, how=how, runs=how != "none")
        ran = {step["id"]: place for place, (step, _) in enumerate(plan.steps)} if plan is not None and plan.base is not None else {}
        entries, place = [], 0  # place: how many steps that run come before this one
        for step in node["steps"]:
            columns = plan.columns[min(place, len(plan.columns) - 1)] if plan is not None and plan.columns else None
            runs = step["id"] in ran
            error = plan.problem.sentence() if plan is not None and plan.problem is not None and plan.problem_step == step["id"] else None
            try:
                if columns is None and step["op"] not in (pyrun.OP, "sql", steps.VIEW):
                    raise UserError(base["error"] or "The table has a problem, so this step has no code yet.")
                places = _places(case, plan, place) if lang == "sql" and plan is not None and plan.base is not None else None  # agent sqlclean
                code, how = step_source(step, columns or [], node["name"], case.recipe, lang, places)
                if how == "none" and "raise NotImplementedError(" in code:  # no form in this language: the reason is the error
                    error = error or ast.literal_eval(code.split("raise NotImplementedError(", 1)[1].rstrip().removesuffix(")"))
            except UserError as exc:
                code, how = f"def node(df):\n{_IN}{_comment(steps.describe(step))}\n{_IN}{_comment('No code: ' + exc.sentence())}\n{_IN}return df\n", "none"
                error = error or exc.sentence()
            entries.append(_entry(step, code, how, runs or (step["op"] == steps.VIEW and columns is not None), error, lang))
            place += runs
        went = pyrun.outcomes(case, nid) if any(entry["op"] == pyrun.OP for entry in (base, *entries)) else {}
        for entry in (base, *entries):
            if entry["id"] in went:
                entry["printed"] = went[entry["id"]]["printed"]
        return node, base, entries, inputs


def _places(case: Case, plan: Any, count: int) -> Callable[[list[str]], dict[str, int]]:
    """For the SQL of a step that names rows (agent sqlclean): their places among the rows it reads."""
    from app import codegen_sql

    return codegen_sql.places(case, plan, count)


def _call(arguments: list[str]) -> str:
    return f"node({', '.join(arguments)})"


def _blocks(name: str, variable: str, base: dict, entries: list[dict], arguments: list[str], marks: dict[str, str]) -> list[str]:
    """The script of one table: its start and every step that runs, each a commented block that
    defines `node` and applies it. `marks`: {step id | "start": variable} for the tables that are
    read from this one at a step."""
    blocks = [f"# ---- {name}: {base['label']}\n{base['code'].rstrip()}\n{variable} = {_call(arguments)}\n"]
    if nodes.START in marks:
        blocks.append(f"{marks[nodes.START]} = {variable}.copy()\n")
    number = 0
    for entry in entries:
        if entry["op"] != steps.VIEW and entry["enabled"]:
            number += 1
            if entry["runs"]:
                blocks.append(f"# ---- {name}, step {number}: {entry['label']}\n{entry['code'].rstrip()}\n{variable} = {entry.get('fn') or 'node'}({variable})\n")  # fn: a step's own name (app/arrange.py)
            else:
                blocks.append(f"# ---- {name}, step {number}: {entry['label']} - not run, as in Auger: {' '.join(str(entry['error'] or 'a step before it does not work').split())}\n")
        if entry["id"] in marks:
            blocks.append(f"{marks[entry['id']]} = {variable}.copy()\n")
    return blocks


def node_code(case: Case, nid: str, lang: str = "pandas") -> dict:
    """The code of a table: its start, each of its steps, and its own path as one script."""
    with case.lock:
        node, base, entries, inputs = _walk(case, nid, lang)
        taken = {"df"}
        arguments = [_variable(case.recipe["nodes"][source]["name"], taken) for source in node["inputs"]]
        text = "\n".join(_blocks(node["name"], "df", base, entries, arguments, {}))
        if lang == "sql":  # agent sqlmode: the cells one after the other (the file that runs is script.sql)
            text = "\n".join(f"-- ---- {node['name']}: {entry['label']}\n{entry['code'].rstrip()}\n" for entry in (base, *entries) if entry["op"] != steps.VIEW and entry["enabled"])
        return {"id": nid, "name": node["name"], "lang": lang, "base": base, "steps": entries, "script": text}


def step_code(case: Case, nid: str, sid: str, lang: str = "pandas") -> dict:
    with case.lock:
        steps.get_step(nodes.get_node(case.recipe, nid), sid)
        return next(entry for entry in _walk(case, nid, lang)[2] if entry["id"] == sid)


# ---------------------------------------------------------------- editing


def edit_step(case: Case, nid: str, sid: str, code: Any) -> None:
    """Put code in the place of a step. A form step becomes a python step that remembers what it
    was ("from": {"op", "params"}); a python step gets the new code. Code that is the generated
    code of the form step changes nothing. Refused, with the reason, when the code does not run
    on the table as it stands there. One undo step."""
    code = pyrun.check_code(code)
    with case.lock:
        node = nodes.get_node(case.recipe, nid)
        step = steps.get_step(node, sid)
        if step["op"] == steps.VIEW:
            raise UserError("A view has no code to change.", "Add a Python step next to it.")
        if step["op"] != pyrun.OP and code.strip() == step_code(case, nid, sid)["code"].strip():
            return
        if step["op"] != pyrun.OP or code != step["params"].get("code"):
            pyrun.check_code(code, typed=True)  # the app's own code came back above: this is code the user typed

        def mutate(recipe: dict) -> None:
            target = steps.get_step(recipe["nodes"][nid], sid)
            if target["op"] == "sql" and isinstance(target.get("from"), dict):
                pass  # an SQL step made from a form hands its form on (agent sqlmode)
            elif target["op"] != pyrun.OP:
                target["from"] = {"op": target["op"], "params": target["params"]}
                target.pop("renamed", None)
            target.update(op=pyrun.OP, params={"code": code}, auto=False)
            engine.check_step(case, recipe, nid, sid)

        case.commit(f"{node['name']}: Changed the code of a step - {steps.describe(step)}", mutate)


def reset_step(case: Case, nid: str, sid: str) -> None:
    """Bring back the form step a python step was made from. One undo step."""
    with case.lock:
        node = nodes.get_node(case.recipe, nid)
        step = steps.get_step(node, sid)
        origin = step.get("from") if step["op"] in (pyrun.OP, "sql") else None  # op "sql": a step edited in SQL (app/codegen_sql.py)
        if not isinstance(origin, dict) or origin.get("op") not in steps.OPS:
            raise UserError("Written as code: no form to go back to.")

        def mutate(recipe: dict) -> None:
            target = steps.get_step(recipe["nodes"][nid], sid)
            target.update(op=origin["op"], params=origin["params"])
            target.pop("from", None)
            engine.check_step(case, recipe, nid, sid)

        case.commit(f"{node['name']}: Went back from code to the step - {steps.describe(origin)}", mutate)


# ---------------------------------------------------------------- the whole path as a file


def _variable(name: str, taken: set[str]) -> str:
    base = re.sub(r"\W+", "_", name).strip("_").lower() or "table"
    base = f"t_{base}" if base[0].isdigit() or base in ("df", "node", "sql", "frame", "pd", "np", "pa", "duckdb", "result", "left", "right", "tables") else base
    name, number = base, 2
    while name in taken or not name.isidentifier():
        name, number = f"{base}_{number}", number + 1
    taken.add(name)
    return name


def script(case: Case, nid: str, at: str | None = None) -> str:
    """A Python file that builds the table on its own: every table its path goes through, from
    the files of the case, in the order they are needed. UserError when a table on the way has
    no table to show. `at`: a Metric view of the table, which the file then ends on (agent metric)."""
    from app import codegen_pandas_script  # pure pandas, no DuckDB (agent formulas, code phase)

    return codegen_pandas_script.script(case, nid, at)


def _prelude() -> str:
    """The text of app/pyframes.py without its opening description."""
    text = FRAMES.read_text(encoding="utf-8")
    tree = ast.parse(text)
    first = tree.body[0]
    if isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant):
        text = "\n".join(text.splitlines()[first.end_lineno :])
    return text.strip("\n")


