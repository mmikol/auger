"""SQL for every step and every kind of table (.build/code-contract.md 3, SPEC 35): what the Map view shows
when its switch says SQL, the SQL step and SQL table edited there, and the whole path as one DuckDB script.

A step's SQL is one query over `input`, the table just before the step: its columns plus the two hidden
columns of SPEC 1.3, `__rid` (the row's identity) and `__ord` (its place). The query is the engine's own
SELECT for the step (so it gives exactly the engine's rows, identities and order), written with `*`
where it keeps columns, ending in `ORDER BY __ord`, on several lines, under a `-- From <formal name>`
comment. A table's SQL names its inputs by their table names, as an SQL table reads them.

Public API:

    lang_of(value) -> "pandas" | "sql"           the `lang` of a request; left out: "pandas"; else 400
    pretty(query, indent="") -> str              a statement on several lines (only white space changes)
    step_sql(step, columns, table, recipe=None, source="input") -> (code, how)
    base_sql(case, cur, node, inputs, base, refs=None) -> (code, how)
    edit_step(case, nid, sid, code) -> None      the step becomes (or stays) op "sql"; a form step is kept
                                                 under "from"; one undo step; errors `sql_error` with the line
    edit_table(case, nid, code) -> None          the table becomes (or stays) kind "sql", keeping "from"
    reset_table(case, nid) -> None               the form table back from kind "sql" (or "python")
    dry_run(case, nid, code, at, step_id, limit) -> dict   as pyrun.dry_run, run inside the engine
    script(case, nid) -> str                     script.sql (app/codegen_sql_script.py)
"""

from __future__ import annotations

import re
import time
from typing import Any

import duckdb

from app import catalog, engine, nodes, pyrun, sqlcarry, sqlplain, sqlstep, steps
from app.case import Case, validate_graph
from app.config import limit_said, limits
from app.errors import UserError
from app.ops_base import StepCtx
from app.sqlutil import ORD, RID, cells, columns_of, lit, norm, qi, table_names, time_limit

LANGS = ("pandas", "sql")
INPUT = sqlstep.INPUT
_IN = " " * 4
_WIDE = 80  # a SELECT list longer than this is written one item per line
_GROUP = re.compile(r"\x01(\d+)\x02")
_QUOTE = re.compile(r"\x03(\d+)\x04")
_CLAUSE = re.compile(
    r"(?<![\w\"\x02\x04])(?<!DISTINCT )(?<!IS )(?<!NOT )"
    r"(?:FROM|WHERE|GROUP BY|HAVING|QUALIFY|WINDOW|ORDER BY|LIMIT|OFFSET|USING SAMPLE|"
    r"UNION ALL BY NAME|UNION BY NAME|UNION ALL|UNION|EXCEPT ALL|EXCEPT|INTERSECT ALL|INTERSECT|"
    r"(?:ASOF |POSITIONAL |NATURAL )?(?:LEFT |RIGHT |FULL |INNER |CROSS |SEMI |ANTI )?(?:OUTER )?JOIN)"
    r"(?=[\s\x01]|$)"
)
_SET = re.compile(r"^(?:UNION|EXCEPT|INTERSECT)\b")
_SUB = re.compile(r"^\s*(?:SELECT|WITH|FROM|VALUES|PIVOT|UNPIVOT)\b")
_STORED = re.compile(r"\bx\.(?:m|raw|py)_\w+")


def lang_of(value: Any) -> str:
    """The language a request asks for: "pandas" when it names none."""
    if value is None or value == "":
        return "pandas"
    if value not in LANGS:
        raise UserError(f'The language is "pandas" or "sql", not {str(value)[:40]!r}.')
    return value


# ---------------------------------------------------------------- a statement on several lines


def _lex(query: str) -> tuple[str, list[str], list[str]] | None:
    """(the statement with every quoted piece as \\x03n\\x04 and every bracketed part as \\x01n\\x02, the
    quoted pieces, the bracketed parts - each in the same form). None when it holds a comment or
    dollar quotes, which are left as they are."""
    quoted: list[str] = []
    groups: list[str] = []
    stack: list[list[str]] = [[]]
    at, size = 0, len(query)
    while at < size:
        char = query[at]
        if char in "'\"":
            end = at + 1
            while end < size:
                if query[end] == char:
                    if query[end + 1 : end + 2] == char:
                        end += 2
                        continue
                    break
                end += 1
            if end >= size:
                return None
            quoted.append(query[at : end + 1])
            stack[-1].append(f"\x03{len(quoted) - 1}\x04")
            at = end + 1
            continue
        if query.startswith(("--", "/*", "$$"), at) or char in "\x01\x02\x03\x04\x05\x06":
            return None
        if char == "(":
            stack.append([])
        elif char == ")":
            if len(stack) == 1:
                return None
            inner = "".join(stack.pop())
            groups.append(inner)
            stack[-1].append(f"\x01{len(groups) - 1}\x02")
        else:
            stack[-1].append(char)
        at += 1
    if len(stack) != 1:
        return None
    return "".join(stack[0]), quoted, groups


def _top_items(flat: str) -> list[str]:
    """A flat list cut at its commas (brackets and quotes are already out of the way)."""
    return [item.strip() for item in flat.split(",")]


def _statement(flat: str, indent: str) -> list[tuple[str, str]]:
    """A flat statement as (indent, line) pairs: one clause per line, a long SELECT list one item per line."""
    flat = " ".join(flat.split())
    with_ = re.match(r"^WITH (RECURSIVE )?", flat)
    if with_:
        rest = flat[with_.end() :]
        defined = re.match(r"^((?:[^,\x01]+? AS (?:NOT )?(?:MATERIALIZED )?\x01\d+\x02)(?:, [^,\x01]+? AS (?:NOT )?(?:MATERIALIZED )?\x01\d+\x02)*) (.*)$", rest)
        if defined:
            parts = re.findall(r"([^,\x01]+? AS (?:NOT )?(?:MATERIALIZED )?)(\x01\d+\x02)", defined[1])
            lines = [(indent, f"WITH {with_[1] or ''}".rstrip())]
            for number, (head, group) in enumerate(parts):
                comma = "," if number < len(parts) - 1 else ""
                lines.append((indent, f"{head.strip()} {group}{comma}"))
            return lines + _statement(defined[2], indent)
    cuts = [match.start() for match in _CLAUSE.finditer(flat) if match.start() > 0 and flat[match.start() - 1] == " "]
    pieces = [flat[start:end].strip() for start, end in zip([0, *cuts], [*cuts, len(flat)])]
    lines: list[tuple[str, str]] = []
    for piece in pieces:
        head = re.match(r"^SELECT (DISTINCT (?:ON \x01\d+\x02 )?)?", piece)
        if head and len(piece) > _WIDE and "," in piece:
            lines.append((indent, head[0].rstrip()))
            items = _top_items(piece[head.end() :])
            lines += [(indent + _IN, item + ("," if number < len(items) - 1 else "")) for number, item in enumerate(items)]
            continue
        found = _SET.match(piece)
        if found:
            keyword = _CLAUSE.match(piece)
            word = keyword[0] if keyword else found[0]
            lines.append((indent, word))
            rest = piece[len(word) :].strip()
            if rest:
                lines += _statement(rest, indent)
            continue
        lines.append((indent, piece))
    return lines


def _fill(text: str, indent: str, quoted: list[str], groups: list[str]) -> str:
    """The pieces put back into one line of `_statement`: a bracketed subquery on lines of its own."""

    def group(match: re.Match) -> str:
        inner = groups[int(match[1])]
        if _SUB.match(inner) and not _GROUP.fullmatch(inner.strip()):
            body = "\n".join(f"{at}{_fill(line, at, quoted, groups)}" for at, line in _statement(inner, indent + _IN))
            return f"(\n{body}\n{indent})"
        return f"({_fill(inner, indent, quoted, groups)})"

    def listed(match: re.Match) -> str:  # a long REPLACE (...) list: one item per line
        inner = groups[int(match[2])]
        items = _top_items(" ".join(inner.split()))
        if len(items) < 2 or len(_fill(inner, indent, quoted, groups)) <= _WIDE:
            return match[0]
        body = ",\n".join(f"{indent}{_IN}{_fill(item, indent + _IN, quoted, groups)}" for item in items)
        held.append(f"(\n{body}\n{indent})")
        return f"{match[1]}\x05{len(held) - 1}\x06"

    held: list[str] = []
    text = re.sub(r"((?:REPLACE|EXCLUDE) )\x01(\d+)\x02", listed, text)
    text = _GROUP.sub(group, text)
    text = re.sub(r"\x05(\d+)\x06", lambda match: held[int(match[1])], text)
    return _QUOTE.sub(lambda match: quoted[int(match[1])], text)


def _squeezed(text: str) -> str | None:
    """The statement without white space outside quotes, for telling that only white space changed."""
    lexed = _lex(text)
    if lexed is None:
        return None
    flat, quoted, groups = lexed

    def put(part: str) -> str:
        part = re.sub(r"\s+", "", part)
        part = _GROUP.sub(lambda match: "(" + put(groups[int(match[1])]) + ")", part)
        return _QUOTE.sub(lambda match: quoted[int(match[1])], part)

    return put(flat)


_UNSEEN = re.compile(r"[^\S ]|[\u00ad\u200b-\u200f\u2028-\u202f\u2060-\u206f\ufeff\u00a0\u2000-\u200a\u1680\u3000\x00-\x1f\x7f-\x9f]")
_TYPED = re.compile(r"(?:\b(?:DATE|TIME|TIMESTAMP|TIMESTAMPTZ|INTERVAL|ESCAPE|ENUM|COLLATE)\s*|[\w\"])$", re.I)


def _spelled(piece: str) -> str:
    """A quoted text that holds characters one cannot see (tabs, line breaks, no-break and zero-width
    spaces) as the same text with those written as chr(n): ('x' || chr(9) || 'y'). Kept whole in an
    editor, and read the same by DuckDB."""
    text = piece[1:-1].replace("''", "'")
    parts, run = [], ""
    for char in text:
        if _UNSEEN.fullmatch(char):
            if run:
                parts.append("'" + run.replace("'", "''") + "'")
                run = ""
            parts.append(f"chr({ord(char)})")
        else:
            run += char
    if run:
        parts.append("'" + run.replace("'", "''") + "'")
    return "(" + " || ".join(parts) + ")"


def _visible(flat: str, quoted: list[str], groups: list[str]) -> list[str]:
    """The quoted pieces, a text that holds unseen characters spelled out (`_spelled`) where a text may
    stand as an expression (not after DATE, INTERVAL, ESCAPE ... or a letter: E'...')."""
    out = list(quoted)
    for text in (flat, *groups):
        for match in _QUOTE.finditer(text):
            piece = quoted[int(match[1])]
            if piece.startswith("'") and _UNSEEN.search(piece[1:-1]) and not _TYPED.search(text[: match.start()]):
                out[int(match[1])] = _spelled(piece)
    return out


def pretty(query: str, indent: str = "") -> str:
    """A statement on several lines: one clause per line, a long SELECT list one item per line,
    subqueries indented under their bracket, texts with unseen characters spelled out with chr(n).
    Otherwise only white space outside quotes changes (checked); a statement that cannot be read so
    is given back as it was."""
    lexed = _lex(query.strip())
    if lexed is None:
        return query.strip()
    flat, quoted, groups = lexed
    lines = _statement(flat, indent)
    shown = "\n".join(f"{at}{_fill(line, at, quoted, groups)}" for at, line in lines)
    before = _squeezed(query)
    if before is None or _squeezed(shown) != before:
        return query.strip()
    visible = _visible(flat, quoted, groups)
    return shown if visible == quoted else "\n".join(f"{at}{_fill(line, at, visible, groups)}" for at, line in lines)


def _ordered(select: str) -> str:
    """The SELECT with its rows in the table's order: `ORDER BY __ord` at the end, or around it when
    it has an order or a limit of its own."""
    lexed = _lex(select)
    flat = lexed[0] if lexed else select
    words = [match[0] for match in _CLAUSE.finditer(" ".join(flat.split()))]
    if any(word in ("ORDER BY", "LIMIT", "OFFSET", "USING SAMPLE") for word in words) or lexed is None:
        return f"SELECT *\nFROM (\n{select}\n)\nORDER BY {ORD}"
    return f"{select} ORDER BY {ORD}"


def _one_line(text: Any) -> str:
    return " ".join(str(text).split())


# ---------------------------------------------------------------- one step


def _formulas(recipe: dict | None, params: Any, listed: list[dict]) -> list[str]:
    """Comment lines naming the saved formulas a query calls (Auger defines them where the query runs)."""
    from app import functions

    used = functions.used(recipe or {}, params, listed)
    return [f"-- saved formula {name}({', '.join(args)}) = {_one_line(body)}" for name, (args, body) in used.items()]


def step_sql(
    step: dict, columns: list[dict], table: str, recipe: dict | None = None, source: str = INPUT, places: Any = None
) -> tuple[str, str]:
    """(the SQL of one step, how it is written: "sql", "user_sql" or "view"), for a step that reads a
    table with these columns, named `source`. UserError when the step does not fit them. Plain SQL
    (agent sqlclean, app/sqlplain.py, SPEC 35.8): no hidden or internal name. `places(rids) ->
    {rid: place}`: where the rows a Delete rows or Edit cells step names stand among the rows it reads."""
    from app import codegen  # it imports this module

    op, params = step.get("op"), step.get("params") or {}
    if op == sqlstep.OP:
        return str(params.get("sql") or ""), "user_sql"
    if op == steps.VIEW and params.get("type") == "metric":  # agent metric: one SELECT of its aggregates (app/metrics_code.py)
        from app import metrics_code

        return metrics_code.step_sql(step, columns, table, recipe, source)
    if op == steps.VIEW:
        said = _one_line(steps.describe(step))
        return f"-- {said}: shows the table as it is here and changes nothing\nSELECT *\nFROM {source}\n", "view"
    ctx = StepCtx(source, columns, table)
    select = steps.compile_step(step, ctx)  # it also refuses settings that do not fit
    plain = sqlplain.by_place(step, columns, source, places)
    if plain is None:
        plain = sqlplain.written(lambda: sqlplain.plain(codegen.starred(select, columns, source), [source], [column["name"] for column in columns]))
    notes = []
    if op in sqlplain.PLACED and places is not None:
        notes.append("-- the rows by their place here (1 is the first row), as the table stands now")
    if sqlplain.drawn(step):
        notes.append("-- drawn from each row's place here; the form draws from the row's identity, which SQL does not see")
    lines = [f"-- {_one_line(codegen.origin(step))}", *notes, *_formulas(recipe, {}, [step]), pretty(plain)]
    return "\n".join(lines) + "\n", "sql"


def places(case: Case, plan: Any, count: int) -> Any:
    """A function: row identities -> {identity: its place (1, 2 ...)} among the rows of the table
    after `count` of its steps that run (where a step that names rows reads them). Asked only when
    such a step is written (agent sqlclean)."""

    def find(rids: list[str]) -> dict[str, int]:
        if not rids:
            return {}
        wanted = ", ".join(f"({lit(rid)})" for rid in dict.fromkeys(rids))
        query = (
            f"SELECT {RID}, place FROM (SELECT {RID}, row_number() OVER (ORDER BY {ORD}) AS place FROM ({plan.sql(count)})) "
            f"WHERE {RID} IN (SELECT * FROM (VALUES {wanted}))"
        )
        with case.db() as cur:
            return {str(rid): int(place) for rid, place in cur.execute(query).fetchall()}

    return find


# ---------------------------------------------------------------- the start of a table


def _reference(source: nodes.Input) -> str:
    return qi(source.name)


def base_sql(
    case: Case, cur: duckdb.DuckDBPyConnection, node: dict, inputs: list[nodes.Input], base: str, refs: list[str] | None = None
) -> tuple[str, str]:
    """(the SQL that makes a table before its steps, how it is written). The inputs are named by their
    table names (`refs`: other names, in the order of the inputs, as script.sql has them)."""
    kind = node["kind"]
    if kind == sqlstep.KIND:
        return str(node["params"].get("sql") or ""), "user_sql"
    said = f"-- {_one_line(nodes.describe(node, case.recipe, case.files))}"
    if kind == "source":
        from app import codegen_sql_script

        return codegen_sql_script.source_cell(case, cur, node, base, said)
    from app import branches  # agent page: a table read at a step is named as script.sql names the query holding it there

    spots = node.get("at") or [None] * len(inputs)
    named = refs or [qi(branches.at_reference(case.recipe, source.id, spot)) if spot else _reference(source) for source, spot in zip(inputs, spots)]
    notes: list[str] = []
    query = base
    for source, name in sorted(zip(inputs, named), key=lambda pair: -len(pair[0].table)):
        query = query.replace(source.table, name)
    if _STORED.search(query):
        reason = "This table reads data Auger keeps for itself, which SQL here cannot name."
        return f"{said}\n-- No SQL: {reason}\n", "none"
    names = sorted({column["name"] for source in inputs for column in source.columns})
    plain = sqlplain.written(lambda: sqlplain.plain(query, named, names))  # agent sqlclean: no hidden or internal name (SPEC 35.8)
    return "\n".join([said, *notes, *_formulas(case.recipe, node["params"], []), pretty(plain)]) + "\n", "sql"


# ---------------------------------------------------------------- checking and running SQL the user wrote


def check_text(sql: Any, typed: bool = False) -> str:
    """The text of a query from the page: there, and within AUGER_CODE_CHARS when the user typed it."""
    if not isinstance(sql, str) or not sql.strip():
        raise UserError("Write the SQL.", f"Start it with: SELECT * FROM {INPUT}")
    if typed and len(sql) > limits.CODE_CHARS:
        raise UserError(f"The SQL has {len(sql):,} characters; code typed into one node may have {limit_said('CODE_CHARS')}.")
    return sql


def _plan_to(case: Case, nid: str, before: list[dict]) -> tuple[dict, Any, str, list[dict]]:
    """(the node, its plan, the SQL of the table after the steps of `before` that run, its columns)."""
    raw = nodes.get_node(case.recipe, nid)
    node, _, plan = engine.planned(case, nid)
    if plan is None or plan.base is None:
        raise UserError(plan.problem.sentence() if plan is not None else f"{raw['name']} is built from a table that has a problem. Fix that table first.")
    ran = {step["id"] for step, _ in plan.steps}
    count = sum(step["id"] in ran for step in before)
    return node, plan, plan.sql(count), plan.columns[count]


def _before(raw: dict, at: str | None, step_id: str | None) -> list[dict]:
    listed = raw["steps"]
    if step_id is not None:
        return listed[: listed.index(steps.get_step(raw, step_id))]
    if at in (None, nodes.START):
        return listed if at is None else []
    return listed[: listed.index(steps.get_step(raw, at)) + 1]


def _select(query: str, source: str, columns: list[dict], table: str) -> str:
    """The SELECT the engine runs for a step that holds `query`, on the table `source` (a SELECT)."""
    return sqlcarry.wrap(sqlstep.check_query(query), StepCtx(f"({source})", columns, table))


def _checks(query: str, source: str, columns: list[dict], table: str) -> list[str]:
    """What a step's query is tried as before it runs: as written over `input` (so an error names the
    line of the query), then as the engine runs it (agent sqlclean, app/sqlcarry.py)."""
    text = sqlstep.check_query(query)
    ctx = StepCtx(f"({source})", columns, table)
    return [sqlcarry.wrap(text, ctx)] if sqlcarry.legacy(text) else [sqlcarry.plain_check(text, ctx), sqlcarry.wrap(text, ctx)]


def _failed(exc: duckdb.Error, select: str, query: str) -> UserError:
    return sqlstep.sql_error(sqlstep.reason(exc), sqlstep.line_of(exc, select, query))


def _try(case: Case, query: str, source: str, columns: list[dict], table: str) -> None:
    """UserError `sql_error` (with the line) when the query does not bind on the table there."""
    with case.db() as cur:
        for select in _checks(query, source, columns, table):
            try:
                cur.execute(f"DESCRIBE {select}").fetchall()
            except duckdb.Error as exc:
                raise _failed(exc, select, query) from None


def _generated(case: Case, nid: str, code: str) -> bool:
    """Whether SQL is the app's own: the generated SQL of the table or of one of its steps."""
    from app import codegen

    listing = codegen.node_code(case, nid, "sql")
    return any(code.strip() == entry["code"].strip() for entry in (listing["base"], *listing["steps"]) if entry["how"] == "sql")


def dry_run(case: Case, nid: str, code: Any, at: str | None = None, step_id: str | None = None, limit: int = pyrun.ROWS) -> dict:
    """Run a step's SQL on the table as it leaves the step `at` (None: as it is now, "start": before its
    first step) or, with `step_id`, as it stands just before that step. Nothing is saved. The answer
    of pyrun.dry_run: {"ok": True, "columns", "rows", "total", "printed": [], "seconds"} or
    {"ok": False, "error", "line", "printed": []}."""
    code = check_text(code)
    if len(code) > limits.CODE_CHARS and not _generated(case, nid, code):
        check_text(code, typed=True)
    with case.lock:
        raw = nodes.get_node(case.recipe, nid)
        node, _, source, columns = _plan_to(case, nid, _before(raw, at, step_id))
        try:
            checks = _checks(code, source, columns, node["name"])
        except UserError as exc:
            return {"ok": False, "error": exc.sentence(), "line": None, "printed": []}
        select = checks[-1]
        started = time.monotonic()
        with case.db() as cur:
            try:
                for check in checks[:-1]:  # as written over `input`: an error names its line
                    try:
                        cur.execute(f"DESCRIBE {check}").fetchall()
                    except duckdb.Error as exc:
                        error = _failed(exc, check, code)
                        return {"ok": False, "error": error.message, "line": error.extra.get("line"), "printed": []}
                # agent memory (G10): no copy of the answer. Its first rows are taken from the sorted stream (DuckDB's
                # top-n of a wide row holds about 1 GB at 3,000 columns, a sort about what building the step holds),
                # and its count is read from the query itself
                with time_limit(cur):
                    shown = columns_of(cur, select)
                    listed = ", ".join(qi(column["name"]) for column in shown)
                    cur.execute(f"SELECT {RID}{', ' if listed else ''}{listed} FROM ({select}) ORDER BY {ORD}")
                    rows = cur.fetchmany(int(limit))
                    total = cur.execute(f"SELECT count(*) FROM ({select})").fetchone()[0]
            except duckdb.Error as exc:
                error = _failed(exc, select, code)
                return {"ok": False, "error": error.message, "line": error.extra.get("line"), "printed": []}
        return {"ok": True, "columns": shown, "rows": cells(rows), "total": total, "printed": [], "seconds": round(time.monotonic() - started, 3)}


# ---------------------------------------------------------------- editing a step


def edit_step(case: Case, nid: str, sid: str, code: Any) -> None:
    """Put SQL in the place of a step. A form step becomes an SQL step that remembers what it was
    ("from": {"op", "params"}); a python step made from a form hands its "from" on; an SQL step gets
    the new query. SQL that is the generated SQL of the form step changes nothing. Refused, with the
    reason and the line, when the query does not run on the table as it stands there. One undo step."""
    from app import codegen

    code = check_text(code)
    with case.lock:
        node = nodes.get_node(case.recipe, nid)
        step = steps.get_step(node, sid)
        if step["op"] == steps.VIEW:
            raise UserError("A view has no code to change.", "Add an SQL step next to it.")
        if step["op"] == sqlstep.OP and code == step["params"].get("sql"):
            return
        if step["op"] not in (sqlstep.OP, pyrun.OP) and code.strip() == codegen.step_code(case, nid, sid, "sql")["code"].strip():
            return
        check_text(code, typed=True)
        target_node, _, source, columns = _plan_to(case, nid, _before(node, None, sid))
        _try(case, code, source, columns, target_node["name"])

        def mutate(recipe: dict) -> None:
            target = steps.get_step(recipe["nodes"][nid], sid)
            if target["op"] not in (sqlstep.OP, pyrun.OP):
                target["from"] = {"op": target["op"], "params": target["params"]}
                target.pop("renamed", None)
            elif target["op"] == pyrun.OP and not isinstance(target.get("from"), dict):
                target.pop("from", None)
            target.update(op=sqlstep.OP, params={"sql": code}, auto=False)
            engine.check_step(case, recipe, nid, sid)

        case.commit(f"{node['name']}: Changed the SQL of a step - {steps.describe(step)}", mutate)


# ---------------------------------------------------------------- editing a table


def _inputs_named(case: Case, query: str) -> list[str]:
    named = {norm(name) for name in table_names(query)}
    return [nid for nid, node in case.recipe["nodes"].items() if norm(node["name"]) in named]


def _try_table(case: Case, nid: str, query: str) -> None:
    """UserError `sql_error` (with the line) when an SQL table's query does not bind on the tables it names."""
    from app.sqlutil import check_select, prefixed_tables

    text = check_select(query)
    prefixed = prefixed_tables(text)
    if prefixed:
        raise UserError(f"The SQL names a table as {prefixed[0]}.", "Use the table's name, quoted if it has spaces or dots.")
    known = {norm(node["name"]): other for other, node in case.recipe["nodes"].items()}
    reads = []
    for name in sorted(table_names(text)):
        other = known.get(norm(name))
        if other is None:
            raise UserError(f'The SQL does not work: there is no table called "{name}".')
        if other == nid or other in nodes.dependents(case.recipe, nid):
            raise UserError(f'The SQL reads "{name}", which is built from this table.', "A table cannot read itself.")
        table = engine.ensure(case, other)
        shown = ", ".join(qi(column["name"]) for column in engine.columns(case, other))
        reads.append(f"{qi(case.recipe['nodes'][other]['name'])} AS (SELECT {shown}{', ' if shown else ''}{RID}, {ORD} FROM {table})")
    select = sqlstep.keep_identity(text, f"WITH {', '.join(reads)} " if reads else "")
    with case.db() as cur:
        try:
            cur.execute(f"DESCRIBE {select}").fetchall()
        except duckdb.Error as exc:
            raise _failed(exc, select, text) from None


def edit_table(case: Case, nid: str, code: Any) -> None:
    """The table becomes (or stays) an SQL table with that query; a table made by a form remembers it
    ("from": {"kind", "params", "inputs", "at"}), a python table made from a form hands its "from" on.
    SQL that is the generated SQL of the form changes nothing. One undo step."""
    from app import codegen

    code = check_text(code)
    with case.lock:
        node = nodes.get_node(case.recipe, nid)
        if node["kind"] == "source":
            raise UserError("A file's table has no SQL to change.", "Add an SQL step after it.")
        if node["kind"] == sqlstep.KIND:
            if code == node["params"].get("sql"):
                return
        elif node["kind"] != pyrun.KIND and code.strip() == codegen.node_code(case, nid, "sql")["base"]["code"].strip():
            return
        if node["kind"] not in (sqlstep.KIND, pyrun.KIND) and any(spot is not None for spot in node.get("at") or []):
            raise UserError(
                f"{node['name']} reads a table at a step; an SQL table reads whole tables.",
                "Read a Branch at that step.",
            )
        check_text(code, typed=True)
        _try_table(case, nid, code)

        def mutate(recipe: dict) -> None:
            target = recipe["nodes"][nid]
            if target["kind"] not in (sqlstep.KIND, pyrun.KIND):
                target["from"] = {"kind": target["kind"], "params": target["params"], "inputs": list(target["inputs"]), "at": target.get("at")}
                target.pop("renamed", None)
            elif target["kind"] == pyrun.KIND and isinstance(target.get("from"), dict):
                target["from"].setdefault("inputs", list(target["inputs"]))
                target["from"].setdefault("at", target.get("at"))
            target.update(kind=sqlstep.KIND, params={"sql": code})
            target.pop("at", None)
            nodes.relink_queries(recipe)
            validate_graph(recipe)
            engine.check_node(case, recipe, nid)

        case.commit(f"{node['name']}: Changed the SQL of the table", mutate)


def reset_table(case: Case, nid: str) -> None:
    """The form table back from an SQL table (or a python table) that remembers one: its kind, settings,
    inputs and the steps they are read at, when those are still there. One undo step."""
    with case.lock:
        node = nodes.get_node(case.recipe, nid)
        origin = node.get("from") if node["kind"] in (sqlstep.KIND, pyrun.KIND) else None
        if not isinstance(origin, dict) or origin.get("kind") not in nodes.KINDS or origin.get("kind") in ("source", pyrun.KIND, sqlstep.KIND):
            raise UserError("Written as code: no form to go back to.")
        kept = origin.get("inputs")
        given = kept if isinstance(kept, list) and all(one in case.recipe["nodes"] for one in kept) else list(node["inputs"])
        spots = origin.get("at") if given is kept and isinstance(origin.get("at"), list) and len(origin["at"]) == len(given) else None
        if spots:  # a step an input was read at that is gone: that input is read whole
            spots = [
                spot if spot in (None, nodes.START) or any(step["id"] == spot for step in case.recipe["nodes"][one]["steps"]) else None
                for one, spot in zip(given, spots)
            ]
        inputs, params = nodes.clean_params(case, case.recipe, origin["kind"], list(given), origin.get("params") or {})

        def mutate(recipe: dict) -> None:
            target = recipe["nodes"][nid]
            target.update(kind=origin["kind"], params=params, inputs=inputs)
            if spots and len(spots) == len(inputs) and any(spot is not None for spot in spots):
                target["at"] = list(spots)
            else:
                target.pop("at", None)
            target.pop("from", None)
            nodes.relink_queries(recipe)
            validate_graph(recipe)
            engine.check_node(case, recipe, nid)

        case.commit(f"{node['name']}: Went back from code to the form", mutate)


def script(case: Case, nid: str, at: str | None = None) -> str:
    from app import codegen_sql_script

    return codegen_sql_script.script(case, nid, at)  # at: a Metric view the script ends on (agent metric)


def label_of(op: str) -> str:
    return catalog.step(op)["label"] if op in steps.OPS else op
